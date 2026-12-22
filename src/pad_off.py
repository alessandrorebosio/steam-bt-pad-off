#!/usr/bin/env python3
"""Make Steam's "Turn off controller" work for Bluetooth gamepads on Linux.

Steam accepts the request but the pad stays on (ValveSoftware/steam-for-linux#8678).
Disconnecting the pad through BlueZ turns it off, so this service does that when

  - the menu entry is chosen (hold Guide/PS): the call is hooked in Steam's
    interface, which needs Steam's remote debugging (see README.md);
  - the shortcut is pressed (Guide+Y, PS+Triangle): read from the input device.

Only the Python standard library, plus busctl (systemd) and BlueZ.
"""
import argparse
import glob
import os
import re
import select
import struct
import subprocess
import sys
import threading
import time

from cdp import Cdp, Closed

EVENT = struct.Struct("llHHi")              # struct input_event
EV_KEY = 1
GUIDE = {316, 172}                          # BTN_MODE; KEY_HOMEPAGE with old Xbox firmware
# Second button of Steam's shortcut, by vendor: Y (BTN_Y) and Triangle (BTN_NORTH).
SECOND = {"045e": 308, "054c": 307}
BUS_BLUETOOTH = "0005"
SCAN_EVERY = 2.0                            # s, to notice new pads
HOOK_EVERY = 5.0                            # s, to hook again after Steam restarts
RECENT = 10.0                               # s; the pad that chose the menu entry was just used

SYS_INPUT = "/sys/class/input"
SYS_BLUETOOTH = "/sys/class/bluetooth"


def log(message):
    print(message, flush=True)


# ---------------- gamepads ----------------

def read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def has_key(device, code):
    """Look a key up in the capability bitmap: 64-bit words, highest first."""
    words = read(f"{device}/capabilities/key").split()
    i = len(words) - 1 - code // 64
    return i >= 0 and bool(int(words[i], 16) >> code % 64 & 1)


def find_pads():
    """(event node, vendor, Bluetooth address, name) of each supported gamepad."""
    for device in sorted(glob.glob(f"{SYS_INPUT}/event*/device")):
        vendor, mac = read(f"{device}/id/vendor"), read(f"{device}/uniq").upper()
        if (read(f"{device}/id/bustype") == BUS_BLUETOOTH and vendor in SECOND
                and re.fullmatch(r"([0-9A-F]{2}:){5}[0-9A-F]{2}", mac)
                and has_key(device, SECOND[vendor]) and any(has_key(device, k) for k in GUIDE)):
            node = os.path.basename(os.path.dirname(device))
            yield f"/dev/input/{node}", vendor, mac, read(f"{device}/name")


class Pad:
    def __init__(self, vendor, mac, name):
        self.second, self.mac, self.name = SECOND[vendor], mac, name
        self.guide = False
        self.used = float("-inf")           # time of the last button press

    def feed(self, kind, code, value, now):
        """One input event. True when it completes the shortcut."""
        if kind != EV_KEY:
            return False
        if value == 1:
            self.used = now
        if code in GUIDE:
            self.guide = value != 0
        return self.guide and code == self.second and value == 1


def used_last(pads, now):
    """The pad that chose the menu entry, or None: it may be one we do not handle."""
    pad = max(pads, key=lambda p: p.used, default=None)
    return pad if pad and now - pad.used <= RECENT else None


def power_off(mac):
    """Disconnect through BlueZ. An empty string, or what went wrong."""
    error = "no Bluetooth adapter"
    for adapter in sorted(glob.glob(f"{SYS_BLUETOOTH}/hci*")):
        adapter = os.path.basename(adapter)
        if ":" in adapter:                  # a connection, not an adapter
            continue
        path = f"/org/bluez/{adapter}/dev_{mac.replace(':', '_')}"
        try:
            r = subprocess.run(["busctl", "--system", "call", "org.bluez", path, "org.bluez.Device1", "Disconnect"],
                               capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired) as e:
            error = str(e)
            continue
        if r.returncode == 0:
            return ""
        error = r.stderr.strip()
    return error


# ---------------- the menu entry ----------------

# Runs in Steam's interface: report the call, then let Steam do its part.
HOOK = """(() => {
  const input = window.SteamClient && SteamClient.Input;
  if (!input || !input.TurnOffController) return "missing";
  if (input.TurnOffController.btPadOff) return "present";
  const original = input.TurnOffController;
  const hook = function (index) {
    try { btPadOff(String(index)); } catch (e) {}
    return original.apply(this, arguments);
  };
  hook.btPadOff = original;
  input.TurnOffController = hook;
  return "added";
})()"""


def watch_menu(wake):
    """Write a byte to wake each time the menu entry is chosen."""
    while True:
        try:
            steam = Cdp()
            try:
                steam.call("Runtime.enable")
                steam.call("Runtime.addBinding", name="btPadOff")
                while True:
                    if steam.eval(HOOK) == "added":     # again if the interface was reloaded
                        log("menu entry hooked")
                    end = time.monotonic() + HOOK_EVERY
                    while (left := end - time.monotonic()) > 0:
                        event = steam.events.pop(0) if steam.events else steam.recv(left)
                        if (event and event.get("method") == "Runtime.bindingCalled"
                                and event["params"]["name"] == "btPadOff"):
                            os.write(wake, b"x")
            finally:
                steam.close()
        except (OSError, Closed, ValueError):
            time.sleep(HOOK_EVERY)


# ---------------- main loop ----------------

class Service:
    def __init__(self, dry_run=False, verbose=False):
        self.dry_run, self.verbose = dry_run, verbose
        self.pads = {}                      # fd -> Pad
        self.nodes = {}                     # fd -> event node
        self.refused = set()                # nodes we could not open, reported once
        self.poller = select.poll()

    def scan(self):
        found = list(find_pads())
        self.refused &= {node for node, *_ in found}
        for node, vendor, mac, name in found:
            if node in self.nodes.values():
                continue
            try:
                fd = os.open(node, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
            except OSError as e:
                if node not in self.refused:
                    self.refused.add(node)
                    log(f"cannot open {node}: {e.strerror}; trying again")
                continue
            self.pads[fd], self.nodes[fd] = Pad(vendor, mac, name), node
            self.poller.register(fd, select.POLLIN)
            log(f"watching {name} ({node})")

    def forget(self, fd):
        log(f"gone: {self.pads.pop(fd).name}")
        del self.nodes[fd]
        self.poller.unregister(fd)
        os.close(fd)

    def turn_off(self, pad, why):
        result = "dry run" if self.dry_run else power_off(pad.mac) or "done"
        log(f"{why}: turning off {pad.name}: {result}")

    def read_pad(self, fd):
        try:
            data = os.read(fd, EVENT.size * 64)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self.forget(fd)
            return
        pad = self.pads[fd]
        for _, _, kind, code, value in EVENT.iter_unpack(data):
            if self.verbose and kind == EV_KEY:
                log(f"button {code}: {value}")
            if pad.feed(kind, code, value, time.monotonic()):
                self.turn_off(pad, "shortcut")

    def run(self):
        menu, wake = os.pipe()
        self.poller.register(menu, select.POLLIN)
        threading.Thread(target=watch_menu, args=(wake,), daemon=True).start()
        next_scan = 0.0
        while True:
            if time.monotonic() >= next_scan:
                self.scan()
                next_scan = time.monotonic() + SCAN_EVERY
            ready = {fd for fd, _ in self.poller.poll(SCAN_EVERY * 1000)}
            for fd in ready - {menu}:       # first, so that the press that chose the entry counts
                self.read_pad(fd)
            if menu in ready:
                os.read(menu, 64)
                pad = used_last(self.pads.values(), time.monotonic())
                if pad:
                    self.turn_off(pad, "menu")
                else:
                    log("menu: the controller is not a Bluetooth pad handled here")


def main():
    p = argparse.ArgumentParser(description="Turn off Bluetooth gamepads from Steam's menu and shortcut.")
    p.add_argument("--dry-run", action="store_true", help="only say what would be turned off")
    p.add_argument("--verbose", action="store_true", help="log every button press")
    args = p.parse_args()
    try:
        Service(args.dry_run, args.verbose).run()
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
