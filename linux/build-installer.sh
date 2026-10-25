#!/bin/bash
# Packs the suite, the YouTube TV kiosk and uBlock Origin into one self extracting installer
# Usage: linux/build-installer.sh [--kiosk DIR] [--kiosk-zip FILE] [--out FILE]
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)
kiosk_dir=$repo/../youtube-tv-kiosk
kiosk_zip=""
out=$repo/dist/htpc-suite-setup.run
while [ $# -gt 0 ]; do
    case "$1" in
        --kiosk) kiosk_dir=$2; shift ;;
        --kiosk-zip) kiosk_zip=$(realpath "$2"); shift ;;
        --out) out=$(realpath -m "$2"); shift ;;
        *) echo "usage: $0 [--kiosk DIR] [--kiosk-zip FILE] [--out FILE]" >&2; exit 2 ;;
    esac
    shift
done

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/htpc" "$work/youtube-tv-kiosk"
tar -C "$repo" --exclude=__pycache__ --exclude=tests --exclude=node_modules --exclude="*.map" -cf - linux shared | tar -C "$work/htpc" -xf -
git -C "$repo" describe --always --dirty > "$work/htpc/VERSION" 2>/dev/null || echo unknown > "$work/htpc/VERSION"

# The kiosk comes from its checkout so unreleased fixes ship, and uBlock Origin from its release zip
[ -f "$kiosk_dir/linux/youtube-tv-kiosk.sh" ] || { echo "no youtube-tv-kiosk checkout at $kiosk_dir (use --kiosk DIR)" >&2; exit 1; }
tar -C "$kiosk_dir" -cf - linux shared | tar -C "$work/youtube-tv-kiosk" -xf -
if [ -z "$kiosk_zip" ]; then
    kiosk_zip=$work/kiosk.zip
    gh release download --repo jsphgei-dot/youtube-tv-kiosk --pattern youtube-tv-kiosk-linux.zip --output "$kiosk_zip" \
        || { echo "could not download the kiosk release for uBlock Origin (log in with gh auth login or pass --kiosk-zip)" >&2; exit 1; }
fi
unzip -q "$kiosk_zip" -d "$work/release"
cp -r "$work/release/youtube-tv-kiosk-linux/ublock-origin" "$work/youtube-tv-kiosk/"
rm -rf "$work/release" "$work/kiosk.zip"

mkdir -p "$(dirname "$out")"
cat > "$out" <<'EOF'
#!/bin/bash
# HTPC Suite installer: unpacks itself, installs the suite and opens its window
# Pass any linux/install.sh option, for example --uninstall or --list
set -euo pipefail
if [ ! -t 0 ] && [ -n "${WAYLAND_DISPLAY:-}${DISPLAY:-}" ]; then
    # started by a double click, so open a terminal for the password prompt
    for term in konsole kgx gnome-terminal xterm; do
        if command -v "$term" >/dev/null; then
            case "$term" in
                konsole) exec konsole --hold -e "$0" "$@" ;;
                gnome-terminal|kgx) exec "$term" -- "$0" "$@" ;;
                *) exec "$term" -hold -e "$0" "$@" ;;
            esac
        fi
    done
fi
dir=$(mktemp -d)
trap 'rm -rf "$dir"' EXIT
sed '1,/^__PAYLOAD__$/d' "$0" | base64 -d | tar -xz -C "$dir"
"$dir/htpc/linux/install.sh" "$@"
if [ $# -eq 0 ] && [ -n "${WAYLAND_DISPLAY:-}${DISPLAY:-}" ] && [ -x "$HOME/.local/bin/htpc-suite" ]; then
    echo "Opening HTPC Suite. Tick the parts you want; each one sets itself up."
    setsid -f "$HOME/.local/bin/htpc-suite" >/dev/null 2>&1
fi
exit 0
__PAYLOAD__
EOF
tar -C "$work" -czf - htpc youtube-tv-kiosk | base64 >> "$out"
chmod +x "$out"
echo "built $out ($(du -h "$out" | cut -f1))"
