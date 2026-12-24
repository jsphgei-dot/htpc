#!/bin/bash
# Updates a released version to a channel's build in a container and runs the release's checks before and after
# Usage: update-from.sh [v0.7.0] [nightly] [stuck], where stuck tests a release that can't turn RetroArch on
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../../.." && pwd)
from=${1:-$(git -C "$repo" tag --merged origin/stable --list 'v[0-9]*' | sort -V | tail -1)}
channel=${2:-nightly}
stuck=${3:-}
name=htpc-suite-update${stuck:+-stuck}
image=htpc-suite-e2e-fedora
releases=https://github.com/jsphgei-dot/htpc-suite/releases/download
cache=${XDG_CACHE_HOME:-$HOME/.cache}/htpc-suite-e2e
work=$(mktemp -d)
# KEEP=1 leaves the container up when a check fails
trap 'code=$?; [ "$code" != 0 ] && [ -n "${KEEP:-}" ] || podman rm -f "$name" >/dev/null 2>&1 || true; rm -rf "${work:?}"' EXIT

podman build -q -t "$image" -f "$here/Containerfile" "$here" >/dev/null
podman rm -f "$name" >/dev/null 2>&1 || true
mkdir -p "$cache"
chmod 0777 "$cache"
podman run -d --name "$name" --systemd=always \
    --mount type=tmpfs,destination=/home/tester/fake-share,tmpfs-mode=1777 \
    -v "$cache:/var/cache/htpc-e2e:z" -e PIP_CACHE_DIR=/var/cache/htpc-e2e/pip -e HTPC_RUNTIME_CACHE=/var/cache/htpc-e2e/runtime \
    "$image" >/dev/null

# The published build goes in build, which the update swaps, and the release's own checks in checks
mkdir "$work/build" "$work/checks"
curl -fsSL "$releases/$from/htpc-suite.tar.gz" | tar -xzf - -C "$work/build"
git -C "$repo" archive "$from" linux/tests/e2e | tar -xf - -C "$work/checks" --strip-components=3
# Adds emulator_settings.py to the release's list of files to install when it isn't there
if [ -z "$stuck" ] && ! grep -q '^SUITE_PY=.*emulator_settings.py' "$work/build/linux/install.sh"; then
    sed -i 's/^SUITE_PY=(/&emulator_settings.py /' "$work/build/linux/install.sh"
fi
cp "$here/update_check.py" "$repo/tools/hash_tree.py" "$work/checks/"
sed -i -e 's#/src/linux/tests/e2e#/home/tester/checks#g' -e 's#"/src#"/home/tester/build#g' -e 's#SRC / "tests/e2e/#Path("/home/tester/checks") / "#g' "$work/checks/check.py"
# Moves the password window aside while a check has pkexec refuse, in releases whose check doesn't
if ! grep -q 'htpc-suite-askpass' "$work/checks/check.py"; then
    sed -i -e 's#^    DENY.touch()$#&\n    os.rename(HOME / ".local/bin/htpc-suite-askpass", HOME / "askpass.off")#' \
        -e 's#^    DENY.unlink()$#    os.rename(HOME / "askpass.off", HOME / ".local/bin/htpc-suite-askpass")\n&#' "$work/checks/check.py"
fi
tar -C "$work" -cf - build checks | podman exec -i "$name" tar -C /home/tester --no-same-owner -xf -
podman exec "$name" chown -R tester:tester /home/tester/build /home/tester/checks

as_tester() {
    local uid
    uid=$(podman exec "$name" id -u tester)
    podman exec -u tester -w /home/tester -e USER=tester -e HOME=/home/tester -e XDG_RUNTIME_DIR="/run/user/$uid" \
        -e DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" "$name" "$@"
}

wait_boot() {
    for _ in $(seq 60); do
        if podman exec "$name" test -S "/run/user/$(podman exec "$name" id -u tester)/bus" 2>/dev/null; then return; fi
        sleep 1
    done
    echo "container did not finish booting" >&2
    exit 1
}

# Runs a check script on the installed suite's Python, with the X11 modules of the system's
check() {
    local py
    py=$(as_tester sed -n 's/^exec "\([^"]*\)".*/\1/p' /home/tester/.local/bin/htpc-suite 2>/dev/null || true)
    as_tester sh -c 'mkdir -p /tmp/e2e-modules && python3 -c "import Xlib, six; print(Xlib.__path__[0], six.__file__)" | xargs ln -sft /tmp/e2e-modules'
    as_tester env PYTHONPATH=/tmp/e2e-modules "${py:-python3}" "/home/tester/checks/$1" "${@:2}"
}

wait_boot
echo "installing $from"
as_tester python3 /home/tester/checks/check.py install
if [ -n "$stuck" ]; then
    if as_tester /home/tester/.local/bin/htpc-suite --enable dolphin,retroarch --confirmed; then
        echo "$from turned RetroArch on, so there is nothing to test" >&2
        exit 1
    fi
    check update_check.py "$releases" "$channel"
    as_tester /home/tester/.local/bin/htpc-suite --enable retroarch,emulator-settings --confirmed
    as_tester /home/tester/.local/bin/htpc-suite --list | grep -E '^ *on +(dolphin|retroarch|emulator-settings) '
    [ "$(as_tester /home/tester/.local/bin/htpc-suite --list | grep -cE '^ *on +(dolphin|retroarch|emulator-settings) ')" = 3 ]
    echo "update passed"
    exit 0
fi
check check.py cli
check check.py gui
echo "updating to $channel"
check update_check.py "$releases" "$channel"
# The release's checks compare the installed files with build, so it gets the new version
as_tester sh -c 'rm -rf ~/build && cp -a ~/.local/share/htpc-suite/source ~/build'
echo "rebooting the container"
podman restart -t 5 "$name" >/dev/null
wait_boot
check check.py after-reboot
check check.py uninstall
echo "update passed"
