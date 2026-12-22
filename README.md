# steam-bt-pad-off

[![build](https://github.com/alessandrorebosio/steam-bt-pad-off/actions/workflows/build.yml/badge.svg)](https://github.com/alessandrorebosio/steam-bt-pad-off/actions/workflows/build.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Makes Steam's **"Turn off controller"** work for Bluetooth gamepads on Linux, in Gaming Mode (gamescope-session) and on the desktop. A small background service, in Python, with nothing to compile.

> **This is an unofficial workaround.** The menu entry relies on Steam's internal interface: a Steam update can break it. The shortcut does not depend on it.

| | Without | With steam-bt-pad-off |
|---|---|---|
| Hold Guide/PS, then "Turn off controller" | the menu closes, the pad stays on | the pad turns off |
| Guide+Y (Xbox), PS+Triangle (PlayStation) | nothing happens | the pad turns off |

## The problem

With a gamepad connected over Bluetooth, Steam offers to turn it off but the pad stays on, and Steam logs no error. It has been reported since 2022 for Xbox and PlayStation pads, on several distributions: [ValveSoftware/steam-for-linux#8678](https://github.com/ValveSoftware/steam-for-linux/issues/8678).

### Reproduce it

By hand: connect the pad over Bluetooth, hold the Guide button and choose "Turn off controller". The pad stays on.

Or with a script, which asks Steam exactly as the menu does. Steam must be running with [remote debugging](#the-menu-entry) on:

```bash
make reproduce
```

```
Connected: Xbox Wireless Controller
Asked Steam to turn off its controllers. Waiting 8 s...
  Xbox Wireless Controller: STILL ON (this is the bug)
```

`python3 -B tests/reproduce.py --disconnect` then disconnects the pad through BlueZ, and it turns off.

## How it works

Disconnecting the pad through BlueZ (`org.bluez.Device1.Disconnect`) turns it off. The service does that in two cases:

```
 "Turn off controller" in the menu          Guide+Y / PS+Triangle
      |                                          |
 SteamClient.Input.TurnOffController()      /dev/input/event*
      |  hooked in Steam's interface             |  read only, not grabbed
      |  through its debugging port              |
      +-------------------+----------------------+
                          v
          org.bluez.Device1.Disconnect (busctl)
                          v
                   the pad turns off
```

- **No Steam file is changed.** The hook lives in the memory of the running interface; the service adds it again when Steam restarts, normally within a few seconds.
- Steam's own function is still called, so controllers that Steam can turn off keep working.
- Steam says which controller the entry was chosen for, and only that one is turned off. If two pads of the same model cannot be told apart, it is the one used in the last 10 seconds; when in doubt, nothing is disconnected.
- Guide+Y is the shortcut Steam already assigns to "turn off controller" for Xbox pads.

## Requirements

- A gamepad by Microsoft or Sony connected over **Bluetooth**. USB cables and wireless dongles are not handled.
- Steam as a native package. The Flatpak version is not supported: only the shortcut may work.
- BlueZ, systemd (`busctl` and user services) and Python 3.10 or later. No Python packages.
- Read access to the gamepad's `/dev/input/event*`, which systemd gives to the logged-in user.

### Tested on

| | |
|---|---|
| Gamepad | Xbox Series X\|S controller (`045e:0b13`, firmware 5.23) |
| Distribution | CachyOS, kernel 7.3.9 |
| BlueZ | 5.88 |
| Steam | 1797911173, native install, with Decky Loader |
| Gaming Mode (gamescope 3.17.0) | menu entry and shortcut |
| Desktop (KDE Plasma, Wayland) | shortcut |

**PlayStation pads are not tested yet**: they are supported from the kernel's documented button codes. [Reports](https://github.com/alessandrorebosio/steam-bt-pad-off/issues) are welcome.

## Install

Everything goes into your home directory. Nothing needs root.

```bash
git clone https://github.com/alessandrorebosio/steam-bt-pad-off.git
cd steam-bt-pad-off
make install
```

It starts at once, and at every login. The shortcut works right away.

This installs:
- `~/.local/lib/steam-bt-pad-off/`, the program
- `~/.config/systemd/user/steam-bt-pad-off.service`, which runs it

To update: `git pull && make install`.

### The menu entry

The menu entry needs Steam's remote debugging. If you use Decky Loader it is already on. The installer tells you if it is off; to turn it on:

```bash
touch ~/.steam/steam/.cef-enable-remote-debugging
```

Then restart Steam.

> **Warning.** This opens a debugging port on `127.0.0.1:8080`. It cannot be reached from the network, but any program running on your computer can use it to control Steam's interface. If you do not want that, use the shortcut only.

To turn it off again, delete that file and restart Steam. Decky Loader stops working without it.

### Check that it works

```bash
journalctl --user -u steam-bt-pad-off -f
```

You should see `watching <your gamepad>`, and `menu entry hooked` each time Steam or the service starts. Turning the pad off prints `menu: turning off ...: done` or `shortcut: turning off ...: done`.

## Uninstall

```bash
make uninstall
```

Steam's remote debugging is left as it is.

## Troubleshooting

| Log | Meaning |
|---|---|
| no `watching ...` line | No supported pad found: it is not by Microsoft or Sony, or not connected over Bluetooth. |
| no `menu entry hooked` line | Steam is not running, or remote debugging is off. |
| `menu entry: Steam's function is not there` | A Steam update changed its interface: only the shortcut works. Please open an issue. |
| `cannot open /dev/input/...` | Your user cannot read the gamepad. The service keeps trying. |
| `menu: not a Bluetooth pad handled here, or not clear which one` | The entry was chosen for another controller, or two pads of the same model could not be told apart. |

To see what the pad sends, stop the service and run it by hand. `--verbose` prints every button press, `--dry-run` turns nothing off:

```bash
systemctl --user stop steam-bt-pad-off
python3 -B src/pad_off.py --verbose --dry-run
```

**Without this workaround**, holding the Guide button for about 6 seconds, or PS for about 10, normally turns the pad off.

## Known limits

- **A Steam update can break the menu entry**, because it uses an internal function. The shortcut keeps working.
- **Steam's automatic turn-off of idle controllers** is not handled.
- **It is not the real fix.** Steam could do the same BlueZ call itself. Remove this workaround once it does.

## Repository layout

```
src/pad_off.py          the service: gamepads, shortcut, menu entry, BlueZ
src/cdp.py              minimal client for Steam's debugging port
systemd/                the user service (template)
install.sh, uninstall.sh
paths.sh                install locations, shared by the two
tests/                  unit tests, installer test, and the script that reproduces the bug
```

## Contributing

[CONTRIBUTING](CONTRIBUTING.md) (setup reports are the most useful), [CHANGELOG](CHANGELOG.md), [SECURITY](SECURITY.md).

## Credits

- **bvdwalt** reported in [steam-for-linux#8678](https://github.com/ValveSoftware/steam-for-linux/issues/8678) that a BlueZ disconnect turns off an Xbox pad, and suggested it as the fix for Steam.
- **thekk1** wrote an earlier workaround for PS4 and PS5 pads with the PS+Triangle shortcut: [bluetooth-ds4-ds5-workaround](https://github.com/thekk1/bluetooth-ds4-ds5-workaround). No code is taken from it.

## License

MIT, see [LICENSE](LICENSE).
