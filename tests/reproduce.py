#!/usr/bin/env python3
"""Show the bug and the way around it on this computer (run it with "make reproduce").

1. Ask Steam to turn off its controllers, exactly as its menu does, and check
   whether the Bluetooth gamepads are still connected.
2. With --disconnect, disconnect them through BlueZ: they turn off.

Needs a Bluetooth gamepad, and Steam running with remote debugging (see README.md).
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "../src"))
import pad_off
from cdp import Cdp, Closed

WAIT = 8    # s


def connected(mac):
    ok, text = pad_off.bluez(mac, "get-property", "Connected")
    return ok and text == "b true"


pads = {mac: name for *_, mac, name in pad_off.find_pads()}
if not pads:
    sys.exit("No supported Bluetooth gamepad is connected.")
print("Connected:", ", ".join(pads.values()))

try:
    steam = Cdp()
    # the original function, also when the service has hooked it
    answer = steam.eval("""(() => {
      const f = SteamClient.Input.TurnOffController;
      const original = f.steamBtPadOff ? f.steamBtPadOff.original : f;
      for (let i = 0; i < 4; i++) original.call(SteamClient.Input, i);
      return "asked";
    })()""")
    steam.close()
    if answer != "asked":
        sys.exit(f"Could not ask Steam: {answer}")
except (Closed, OSError) as e:
    sys.exit(f"{e}. Is Steam running with remote debugging on?")

print(f"Asked Steam to turn off its controllers. Waiting {WAIT} s...")
time.sleep(WAIT)
still_on = [mac for mac in pads if connected(mac)]
for mac, name in pads.items():
    print(f"  {name}: {'STILL ON (this is the bug)' if mac in still_on else 'off'}")

if still_on and "--disconnect" in sys.argv:
    print("Disconnecting through BlueZ...")
    for mac in still_on:
        print(f"  {pads[mac]}: {pad_off.power_off(mac) or 'disconnected, its light should go out'}")
