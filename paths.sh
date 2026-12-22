# Sourced by install.sh and uninstall.sh: where things are installed.
# Override with PREFIX, LIBDIR or UNITDIR.
# shellcheck shell=bash disable=SC2034

if [[ $EUID -eq 0 ]]; then
    echo "Do not run this as root: everything goes into your home directory." >&2
    exit 1
fi

# Absolute path, also when the shell left a leading ~/ alone.
abspath() { realpath -ms -- "${1/#\~\//$HOME/}"; }

PREFIX=$(abspath "${PREFIX:-$HOME/.local}")
LIBDIR=$(abspath "${LIBDIR:-$PREFIX/lib/steam-bt-pad-off}")
UNITDIR=$(abspath "${UNITDIR:-$HOME/.config/systemd/user}")

SERVICE=steam-bt-pad-off.service
UNIT=$UNITDIR/$SERVICE
FILES=(pad_off.py cdp.py)
