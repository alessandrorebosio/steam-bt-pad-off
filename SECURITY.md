# Security

## What this is

A background service that runs as your user, installs into your home and needs no root. It talks to BlueZ through the system bus and to Steam on `127.0.0.1:8080`; it opens no port and does not use the network.

Two things matter for security:

- **It reads the buttons of supported gamepads** to notice the shortcut. Nothing is stored; button presses are logged only with `--verbose`. It does not read keyboards or mice.
- **The menu entry needs Steam's remote debugging**, which lets any program on your computer control Steam's interface. The installer never turns it on. See the [warning in the README](README.md#the-menu-entry).

## Reporting a vulnerability

Please do not open a public issue for a security problem. Use **Security -> Report a vulnerability** on the repository page (GitHub private reporting). If it is not available, open an issue that says only that you have a security report, without details.

Supported version: the latest release and `main`.
