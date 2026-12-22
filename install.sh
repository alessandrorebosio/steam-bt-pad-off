#!/bin/bash
# Install steam-bt-pad-off into the current user's home. Safe to run more than once.
set -euo pipefail

# shellcheck source=paths.sh
source "$(dirname "$0")/paths.sh"
cd "$(dirname "$0")"

if [[ $LIBDIR == *[\"\\\$%]* || $LIBDIR == *$'\n'* ]]; then
    echo "The library directory must not contain any of \" \\ \$ %: $LIBDIR" >&2
    exit 1
fi
for cmd in python3 busctl; do
    command -v "$cmd" >/dev/null || { echo "Missing $cmd: install it first." >&2; exit 1; }
done
python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || { echo "Python 3.10 or later is needed." >&2; exit 1; }

for f in "${FILES[@]}"; do
    install -Dm644 "src/$f" "$LIBDIR/$f"
done
mkdir -p "$UNITDIR"
text=$(<"systemd/$SERVICE")
printf '%s\n' "${text//"@LIBDIR@"/"$LIBDIR"}" > "$UNIT"

systemctl --user daemon-reload
systemctl --user enable "$SERVICE"
systemctl --user restart "$SERVICE"

echo "Installed and started:"
printf '  %s\n' "${FILES[@]/#/$LIBDIR/}" "$UNIT"

flag=.cef-enable-remote-debugging
if [[ ! -e $HOME/.local/share/Steam/$flag && ! -e $HOME/.steam/steam/$flag ]]; then
    echo
    echo "Steam's remote debugging is off: only the shortcut (Guide+Y, PS+Triangle) will work."
    echo "For the menu entry too, see \"The menu entry\" in README.md. Read its warning first."
fi
