#!/bin/bash
# install.sh and uninstall.sh in a temporary home, with a stand-in systemctl:
# the real home is never touched. Run through "make test-install".
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
[[ $EUID -ne 0 ]] || { echo "FAIL  run this as a normal user: install.sh refuses root" >&2; exit 1; }
tmp=$(mktemp -d) || exit 1
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/bin" "$tmp/home"
# shellcheck disable=SC2016
printf '#!/bin/sh\necho "$*" >> "%s"\n' "$tmp/calls" > "$tmp/bin/systemctl"
chmod +x "$tmp/bin/systemctl"
unit=$tmp/home/.config/systemd/user/steam-bt-pad-off.service
lib=$tmp/home/.local/lib/steam-bt-pad-off
fail=0

run() { # script [args...]: prints its output
    env -u PREFIX -u LIBDIR -u UNITDIR HOME="$tmp/home" PATH="$tmp/bin:$PATH" "$@" 2>&1
}
check() { # name expected actual
    if [[ $2 == "$3" ]]; then echo "ok    $1"; else echo "FAIL  $1: expected '$2', got '$3'"; fail=1; fi
}
files() { find "$tmp/home/.local" "$tmp/home/.config" -type f ! -name '.cef*' | wc -l; }

check "explains the menu entry when debugging is off" 1 "$(run ./install.sh | grep -c 'remote debugging is off')"
check "installs three files" 3 "$(files)"
check "service runs the installed program" 1 "$(grep -cF "\"$lib/pad_off.py\"" "$unit")"
check "service enabled" 1 "$(grep -c '^--user enable steam-bt-pad-off.service$' "$tmp/calls")"
check "installed program starts" 1 "$(python3 -B "$lib/pad_off.py" --help | grep -c '^usage:')"
mkdir -p "$tmp/home/.local/share/Steam"
touch "$tmp/home/.local/share/Steam/.cef-enable-remote-debugging"
check "says nothing when debugging is on" 0 "$(run ./install.sh | grep -c 'remote debugging is off')"
run ./uninstall.sh >/dev/null
check "uninstall removes every file" 0 "$(files)"
check "uninstall leaves Steam's setting alone" 1 "$(find "$tmp/home/.local/share/Steam" -type f | wc -l)"
exit $fail
