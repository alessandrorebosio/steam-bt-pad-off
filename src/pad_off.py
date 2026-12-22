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
import fcntl
import glob
import json
import os
import queue
import re
import select
import struct
import subprocess
import sys
import threading
import time

from cdp import Cdp, Closed, NotRunning

EVENT = struct.Struct("llHHi")              # struct input_event
EV_SYN, EV_KEY = 0, 1
SYN_DROPPED = 3                             # the kernel discarded events we were too slow to read
EVIOCGKEY = 0x80604518                      # the keys held now, as a 96-byte bitmap
GUIDE = {316, 172}                          # BTN_MODE; KEY_HOMEPAGE with old Xbox firmware
# Second button of Steam's shortcut, by vendor: Y (BTN_Y) and Triangle (BTN_NORTH).
SECOND = {"045e": 308, "054c": 307}
BUS_BLUETOOTH = "0005"
SCAN_EVERY = 2.0                            # s, to notice new pads
HOOK_EVERY = 5.0                            # s, to hook again after Steam restarts
RETRY_MAX = 60.0                            # s, when another program answers on Steam's port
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
    """(event node, vendor, product, Bluetooth address, name) of each supported gamepad."""
    for device in sorted(glob.glob(f"{SYS_INPUT}/event*/device")):
        vendor, mac = read(f"{device}/id/vendor"), read(f"{device}/uniq").upper()
        if (read(f"{device}/id/bustype") == BUS_BLUETOOTH and vendor in SECOND
                and re.fullmatch(r"([0-9A-F]{2}:){5}[0-9A-F]{2}", mac)
                and has_key(device, SECOND[vendor]) and any(has_key(device, k) for k in GUIDE)):
            node = os.path.basename(os.path.dirname(device))
            yield f"/dev/input/{node}", vendor, read(f"{device}/id/product"), mac, read(f"{device}/name")


class Pad:
    def __init__(self, vendor, product, mac, name):
        self.vendor, self.product, self.mac, self.name = vendor, product, mac, name
        self.second = SECOND[vendor]
        self.guide = False
        self.used = float("-inf")           # time of the last button press
        self.job = None                     # the thread turning it off

    def feed(self, kind, code, value, now):
        """One input event. True when it completes the shortcut."""
        if kind != EV_KEY:
            return False
        if value == 1:
            self.used = now
        if code in GUIDE:
            self.guide = value != 0
        return self.guide and code == self.second and value == 1


def guide_held(fd):
    """Whether Guide is down now, asked to the kernel."""
    keys = fcntl.ioctl(fd, EVIOCGKEY, bytes(96))
    return any(keys[k // 8] >> k % 8 & 1 for k in GUIDE)


def chosen(pads, controller, now):
    """The pad the menu entry was chosen for, or None when it is not certain.

    controller is what Steam says about it: vendor, product, bluetooth and macs.
    None if Steam's interface no longer tells.
    """
    pads = list(pads)
    if controller:
        if not controller["bluetooth"]:
            return None
        macs = {re.sub("[^0-9A-F]", "", str(m).upper()) for m in controller["macs"]}
        exact = [p for p in pads if p.mac.replace(":", "") in macs]
        if exact:
            return exact[0]
        pads = [p for p in pads if (int(p.vendor, 16), int(p.product, 16)) ==
                (controller["vendor"], controller["product"])]
        if len(pads) == 1:
            return pads[0]
    # Several alike, or no details: the entry was chosen with a button just now.
    pad = max(pads, key=lambda p: p.used, default=None)
    return pad if pad and now - pad.used <= RECENT else None


def bluez(mac, verb, member):
    """Run busctl on the pad's BlueZ object. (True, output) or (False, error)."""
    error = "no Bluetooth adapter"
    for adapter in sorted(glob.glob(f"{SYS_BLUETOOTH}/hci*")):
        adapter = os.path.basename(adapter)
        if ":" in adapter:                  # a connection, not an adapter
            continue
        path = f"/org/bluez/{adapter}/dev_{mac.replace(':', '_')}"
        try:
            r = subprocess.run(["busctl", "--system", verb, "org.bluez", path, "org.bluez.Device1", member],
                               capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired) as e:
            error = str(e)
            continue
        if r.returncode == 0:
            return True, r.stdout.strip()
        error = r.stderr.strip()
    return False, error


def power_off(mac):
    """Disconnect through BlueZ. An empty string, or what went wrong."""
    ok, text = bluez(mac, "call", "Disconnect")
    return "" if ok else text or "BlueZ refused"


# ---------------- the menu entry ----------------

BINDING = "steamBtPadOff"

# Runs in Steam's interface: report which controller, then let Steam do its part.
# The mark on the hook holds its version, so that an update replaces an older one,
# and Steam's own function (v0.1.0 kept it in btPadOff).
HOOK = """(() => {
  const VERSION = 2, input = window.SteamClient && SteamClient.Input;
  if (!input || typeof input.TurnOffController !== "function") return "missing";
  if (typeof steamBtPadOff !== "function") return "unbound";
  const now = input.TurnOffController, mark = now.steamBtPadOff;
  if (mark && mark.version === VERSION) return "present";
  const original = mark ? mark.original : typeof now.btPadOff === "function" ? now.btPadOff : now;
  const hook = function (index) {
    let info = null;
    try {
      const c = ControllerStore.GetController(index);
      if (c && typeof c.bBluetooth === "boolean")
        info = {vendor: c.unVendorID, product: c.unProductID, bluetooth: c.bBluetooth,
                macs: Array.from(c.vecMacAddrs || [])};
    } catch (e) {}
    try { steamBtPadOff(JSON.stringify(info)); } catch (e) {}
    return original.apply(this, arguments);
  };
  hook.steamBtPadOff = {version: VERSION, original};
  input.TurnOffController = hook;
  return "added";
})()"""


def serve_menu(steam, chose):
    """Keep the hook in place and call chose(controller) for each choice, until Steam goes away."""
    steam.call("Runtime.addBinding", name=BINDING)
    told, missing = False, 0
    while True:
        state = steam.eval(HOOK)            # again and again: the interface can be reloaded
        if state == "added" or state == "present" and not told:
            log("menu entry hooked")
            told, missing = True, 0
        elif state == "missing":            # normal for a moment while Steam starts
            missing += 1
            if missing == 6:
                log("menu entry: Steam's function is not there, only the shortcut works")
        elif state != "present":
            raise RuntimeError(f"cannot hook the menu entry: {state}")
        end = time.monotonic() + HOOK_EVERY
        while (left := end - time.monotonic()) > 0:
            event = steam.events.pop(0) if steam.events else steam.recv(left)
            if (event and event.get("method") == "Runtime.bindingCalled"
                    and event["params"]["name"] == BINDING):
                chose(json.loads(event["params"]["payload"]))


def watch_menu(chose):
    """Call chose(controller) each time the menu entry is chosen. Never ends."""
    wait, last = HOOK_EVERY, ""
    while True:
        try:
            steam = Cdp()
            wait = HOOK_EVERY
            try:
                serve_menu(steam, chose)
            finally:
                steam.close()
        except NotRunning:
            wait = HOOK_EVERY
        except (OSError, Closed):           # Steam is starting or closing, or it is another program
            time.sleep(wait)
            wait = min(wait * 2, RETRY_MAX)
            continue
        except Exception as e:              # whatever it is, the menu entry must come back
            if repr(e) != last:
                last = repr(e)
                log(f"menu entry: {last}; trying again")
        time.sleep(wait)


# ---------------- main loop ----------------

class Service:
    def __init__(self, dry_run=False, verbose=False):
        self.dry_run, self.verbose = dry_run, verbose
        self.pads = {}                      # fd -> Pad
        self.nodes = {}                     # fd -> event node
        self.refused = set()                # nodes we could not open, reported once
        self.next_scan = 0.0
        self.choices = queue.SimpleQueue()  # from the menu thread, which writes to wake
        self.menu, self.wake = os.pipe()
        self.poller = select.poll()
        self.poller.register(self.menu, select.POLLIN)

    def scan(self):
        found = list(find_pads())
        self.refused &= {node for node, *_ in found}
        for node, *details in found:
            if node in self.nodes.values():
                continue
            try:
                fd = os.open(node, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
            except OSError as e:
                if node not in self.refused:
                    self.refused.add(node)
                    log(f"cannot open {node}: {e.strerror}; trying again")
                continue
            self.pads[fd], self.nodes[fd] = Pad(*details), node
            self.poller.register(fd, select.POLLIN)
            log(f"watching {self.pads[fd].name} ({node})")

    def forget(self, fd):
        log(f"gone: {self.pads.pop(fd).name}")
        del self.nodes[fd]
        self.poller.unregister(fd)
        os.close(fd)

    def turn_off(self, pad, why):
        """In a thread: BlueZ takes about 2 seconds, and the other pads must still be read."""
        def job():
            result = "dry run" if self.dry_run else power_off(pad.mac) or "done"
            log(f"{why}: turning off {pad.name}: {result}")
        if not (pad.job and pad.job.is_alive()):
            pad.job = threading.Thread(target=job)
            pad.job.start()

    def read_pad(self, fd):
        pad = self.pads[fd]
        try:
            data = os.read(fd, EVENT.size * 64)
            for _, _, kind, code, value in EVENT.iter_unpack(data):
                if kind == EV_SYN and code == SYN_DROPPED:
                    pad.guide = guide_held(fd)      # its release may be among the lost events
                    break                           # the rest is older than this answer
                if self.verbose and kind == EV_KEY:
                    log(f"button {code}: {value}")
                if pad.feed(kind, code, value, time.monotonic()):
                    self.turn_off(pad, "shortcut")
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self.forget(fd)

    def menu_chosen(self, controller):
        """Called by the menu thread."""
        self.choices.put(controller)
        os.write(self.wake, b"x")

    def step(self):
        if time.monotonic() >= self.next_scan:
            self.scan()
            self.next_scan = time.monotonic() + SCAN_EVERY
        ready = {fd for fd, _ in self.poller.poll(SCAN_EVERY * 1000)}
        for fd in ready - {self.menu}:      # first, so that the press that chose the entry counts
            self.read_pad(fd)
        if self.menu in ready:
            os.read(self.menu, 1)
            pad = chosen(self.pads.values(), self.choices.get(), time.monotonic())
            if pad:
                self.turn_off(pad, "menu")
            else:
                log("menu: not a Bluetooth pad handled here, or not clear which one")

    def run(self):
        threading.Thread(target=watch_menu, args=(self.menu_chosen,), daemon=True).start()
        while True:
            self.step()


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
