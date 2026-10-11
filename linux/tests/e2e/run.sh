#!/bin/bash
# Runs the installer and tray app end to end in a throwaway systemd container
# A container restart stands in for a reboot between phases
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../../.." && pwd)
image=htpc-suite-e2e
name=htpc-suite-e2e

release=$(mktemp -d)
trap 'podman rm -f "$name" >/dev/null 2>&1 || true; rm -rf "$release"' EXIT
podman build -q -t "$image" -f "$here/Containerfile" "$here" >/dev/null
podman rm -f "$name" >/dev/null 2>&1 || true
kiosk=${KIOSK_REPO:-$repo/../youtube-tv-kiosk}
[ -f "$kiosk/linux/youtube-tv-kiosk.sh" ] || { echo "needs the youtube-tv-kiosk checkout at $kiosk" >&2; exit 1; }
gh release download --repo jsphgei-dot/youtube-tv-kiosk --pattern youtube-tv-kiosk-linux.zip --dir "$release"
podman run -d --name "$name" --systemd=always -v "$repo:/src:ro,Z" -v "$kiosk:/youtube-tv-kiosk:ro,Z" \
    -v "$release/youtube-tv-kiosk-linux.zip:/kiosk-release.zip:ro,Z" "$image" >/dev/null

as_tester() {
    local uid
    uid=$(podman exec "$name" id -u tester)
    podman exec -u tester -w /home/tester \
        -e USER=tester -e HOME=/home/tester \
        -e XDG_RUNTIME_DIR="/run/user/$uid" \
        -e DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
        "$name" "$@"
}

wait_boot() {
    for _ in $(seq 60); do
        if podman exec "$name" test -S "/run/user/$(podman exec "$name" id -u tester)/bus" 2>/dev/null; then
            return
        fi
        sleep 1
    done
    echo "container did not finish booting" >&2
    exit 1
}

wait_boot
as_tester python3 /src/linux/tests/e2e/check.py install
as_tester python3 /src/linux/tests/e2e/check.py gui
echo "rebooting the container"
podman restart -t 5 "$name" >/dev/null
wait_boot
as_tester python3 /src/linux/tests/e2e/check.py after-reboot
as_tester python3 /src/linux/tests/e2e/check.py uninstall
echo "e2e passed"
