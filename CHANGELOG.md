# Changelog

## [0.1.1] - 2026-12-22

### Fixed
- The menu entry turns off the controller it was chosen for, not the Bluetooth pad used last.
- Y or Triangle alone could turn the pad off after the kernel dropped the release of Guide.
- An unexpected reply on Steam's debugging port stopped the menu entry until the service was restarted.
- Updating replaces the hook of the previous version without restarting Steam.
- Other pads are read while one is being turned off.

### Changed
- The log always says when the menu entry is hooked, and when Steam's function is missing.
- Less memory and fewer messages from Steam; fewer attempts when another program uses the port.
- `make reproduce` no longer needs `bluetoothctl`.

## [0.1.0] - 2026-12-22

First release.

- "Turn off controller" in Steam's menu turns off Bluetooth gamepads, through BlueZ.
- So does the shortcut Guide+Y (Xbox) or PS+Triangle (PlayStation, not tested yet), without Steam's remote debugging.
- Runs as a systemd user service, in Gaming Mode and on the desktop.
- `make reproduce` shows the bug in Steam.

[0.1.1]: https://github.com/alessandrorebosio/steam-bt-pad-off/releases/tag/v0.1.1
[0.1.0]: https://github.com/alessandrorebosio/steam-bt-pad-off/releases/tag/v0.1.0
