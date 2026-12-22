# Contributing

This is a workaround for a Steam bug on Linux; see the README for what it does and its [known limits](README.md#known-limits).

## Reports are the most useful contribution

Only one gamepad has been tested. If it works (or does not) for you, open an issue with the **Setup report** or **Bug report** template. PlayStation pads and other Xbox models are especially useful. Include the log:

```bash
journalctl --user -u steam-bt-pad-off -n 30
```

The log contains no Bluetooth addresses. With `--verbose` it lists every button you press.

## Code changes

```bash
make test           # no gamepad, Bluetooth or Steam needed
make test-install   # the installer in a temporary home
ruff check          # settings in ruff.toml
shellcheck -x install.sh uninstall.sh tests/install.sh
```

1. All of them must pass; CI runs them.
2. Standard library only: the service must run on immutable distributions without installing anything.
3. Do not grab the input device and do not change Steam's files.
4. The shortcut must keep working without Steam's remote debugging.
5. Update the README and the changelog when behaviour changes.
6. Say in the pull request which gamepad you tested. Do not claim support for hardware you did not test.
