#!/bin/bash
# Run as root by the deb and rpm packages after they install or upgrade. Each signed in user's HTPC Suite checks for
# updates right away, so the new version is offered then and not at its next timed check. Nothing here can fail the package
set -u
command -v loginctl >/dev/null || exit 0
command -v runuser >/dev/null || exit 0
while read -r uid user _; do
    [[ $uid =~ ^[0-9]+$ ]] && [ "$uid" -ge 1000 ] || continue
    home=$(getent passwd "$user" | cut -d: -f6)
    tray="$home/.local/bin/htpc-suite"
    runtime="/run/user/$uid"
    [ -n "$home" ] && [ -x "$tray" ] && [ -d "$runtime" ] || continue
    timeout 30 runuser -u "$user" -- env -u TMPDIR HOME="$home" XDG_RUNTIME_DIR="$runtime" \
        DBUS_SESSION_BUS_ADDRESS="unix:path=$runtime/bus" "$tray" --check-now </dev/null >/dev/null 2>&1 || true
done < <(loginctl list-users --no-legend 2>/dev/null)
exit 0
