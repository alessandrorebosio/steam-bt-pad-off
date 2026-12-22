#!/bin/bash
# Remove steam-bt-pad-off from the current user's home. Safe to run more than once.
# If you installed with PREFIX (or LIBDIR, UNITDIR), pass the same here.
set -euo pipefail

# shellcheck source=paths.sh
source "$(dirname "$0")/paths.sh"

systemctl --user disable --now "$SERVICE" 2>/dev/null || true
rm -f "$UNIT" "${FILES[@]/#/$LIBDIR/}"
rmdir "$LIBDIR" 2>/dev/null || true
systemctl --user daemon-reload || echo "Warning: could not reload systemd; log out and back in." >&2

echo "Removed. Steam's remote debugging was left as it is: other tools, such as Decky Loader, use it."
