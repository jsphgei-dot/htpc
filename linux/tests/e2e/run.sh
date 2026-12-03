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
# DISTRO=mint runs the same checks on Linux Mint 22 instead of plain Fedora
distro=${DISTRO:-fedora}
containerfile=$here/Containerfile
[ "$distro" = fedora ] || containerfile=$here/Containerfile.$distro
image=$image-$distro
podman build -q -t "$image" -f "$containerfile" "$here" >/dev/null
podman rm -f "$name" >/dev/null 2>&1 || true
kiosk=${KIOSK_REPO:-$repo/../youtube-tv-kiosk}
[ -f "$kiosk/linux/youtube-tv-kiosk.sh" ] || { echo "needs the youtube-tv-kiosk checkout at $kiosk" >&2; exit 1; }
if [ -n "${KIOSK_ZIP:-}" ]; then
    cp "$KIOSK_ZIP" "$release/youtube-tv-kiosk-linux.zip"
else
    gh release download --repo jsphgei-dot/youtube-tv-kiosk --pattern youtube-tv-kiosk-linux.zip --dir "$release"
fi
# The suite's pinned Python and pip's downloads are kept on the host between runs, since fetching PySide6 again each
# time was most of a run. The folder is open to everyone because the container's tester maps to another host user
cache=${XDG_CACHE_HOME:-$HOME/.cache}/htpc-suite-e2e
mkdir -p "$cache"
chmod 0777 "$cache"
podman run -d --name "$name" --systemd=always \
    --mount type=tmpfs,destination=/home/tester/fake-share,tmpfs-mode=1777 \
    -v "$cache:/var/cache/htpc-e2e:z" -e PIP_CACHE_DIR=/var/cache/htpc-e2e/pip -e HTPC_RUNTIME_CACHE=/var/cache/htpc-e2e/runtime \
    "$image" >/dev/null

# Copies a host folder into the container without its git and node folders
copy_in() {
    podman exec "$name" mkdir -p "$2"
    tar -C "$1" --exclude=.git --exclude=node_modules -cf - . | podman exec -i "$name" tar -C "$2" --no-same-owner -xf -
    podman exec "$name" chmod -R a+rX "$2"
}
copy_in "$repo" /src
copy_in "$kiosk" /youtube-tv-kiosk
podman cp "$release/youtube-tv-kiosk-linux.zip" "$name:/kiosk-release.zip"
podman exec "$name" chmod a+r /kiosk-release.zip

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

# The checks run on the same Python as the installed suite, which is its own runtime unless the install fell back
check() {
    local py
    py=$(as_tester sed -n 's/^exec "\([^"]*\)".*/\1/p' /home/tester/.local/bin/htpc-suite 2>/dev/null || true)
    if [ -z "$py" ]; then py=python3; fi
    # The checks send X11 events through python-xlib, which the suite's own Python doesn't install, so they borrow it and
    # six from the system Python. Both are pure Python, so they work on any Python version
    as_tester sh -c 'mkdir -p /tmp/e2e-modules && python3 -c "import Xlib, six; print(Xlib.__path__[0], six.__file__)" | xargs ln -sft /tmp/e2e-modules'
    as_tester env PYTHONPATH=/tmp/e2e-modules "$py" /src/linux/tests/e2e/check.py "$@"
}

wait_boot
as_tester python3 /src/linux/tests/e2e/check.py install
check cli
check gui
echo "rebooting the container"
podman restart -t 5 "$name" >/dev/null
wait_boot
check after-reboot
check update-safety
check uninstall
echo "e2e passed"
