#!/bin/bash
# Installs or updates the htpc suite and its tray app for the current user
# Nothing is switched on here since every script is opt in from the tray app
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
SHARE=$HOME/.local/share/htpc-suite
FILES=$SHARE/files
KEPT=$SHARE/kept
SYS_SHARE=/usr/local/share/htpc-suite
HELPER=/usr/local/libexec/htpc-suite-helper
POLKIT_RULE=/etc/polkit-1/rules.d/49-htpc-suite.rules
BIN=$HOME/.local/bin
USER_UNITS=$HOME/.config/systemd/user
AUTOSTART=$HOME/.config/autostart
SYSTEM_UNITS=(usb-wake.service ballin-symlink.service ballin-symlink.path)
SWITCHABLE_UNITS=(usb-wake.service ballin-symlink.path)
UDEV_RULES=(99-controller-wakeup.rules 99-powercap.rules)
BACKUP=.htpc-suite.bak
KIOSK_REPO=jsphgei-dot/youtube-tv-kiosk
KIOSK_URL=https://github.com/$KIOSK_REPO/releases/latest/download/youtube-tv-kiosk-linux.zip

usage() {
    cat <<EOF
Usage: $0 [--kiosk DIR] [--kiosk-zip FILE] [--switchfin] [--kargs] [--uninstall]

  (no flags)   install or update the suite and the HTPC Suite tray app
  --kiosk DIR  take the YouTube TV kiosk from this checkout instead of
               ../youtube-tv-kiosk or the latest GitHub release
  --kiosk-zip FILE
               use a downloaded youtube-tv-kiosk-linux.zip release
  --switchfin  also install the Switchfin flatpak
  --kargs      also add the kernel arguments from linux/README.md
  --uninstall  remove the suite and put back whatever it replaced
EOF
}

say() { printf '\033[1m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[33mwarning:\033[0m %s\n' "$*" >&2; }
die() { printf '\033[31merror:\033[0m %s\n' "$*" >&2; exit 1; }

render() {
    sed -e "s#/home/user#$HOME#g" \
        -e "s#/run/media/redacted#/run/media/$USER#g" \
        -e "s#@BIN@#$BIN#g" "$1"
}

# Copies SRC to DEST with MODE through render
# A first install backs up a different file it replaces and remembers an identical one as kept
put() {
    local src=$1 dest=$2 mode=$3 as=${4:-}
    local tmp
    tmp=$(mktemp)
    render "$src" > "$tmp"
    if [ "$first" = 1 ] && $as test -e "$dest"; then
        if $as cmp -s "$tmp" "$dest"; then
            echo "$dest" >> "$KEPT"
        elif ! $as test -e "$dest$BACKUP"; then
            $as cp -a "$dest" "$dest$BACKUP"
        fi
    fi
    $as install -D -m "$mode" "$tmp" "$dest"
    rm -f "$tmp"
}

kept() { grep -qxF "$1" "$KEPT" 2>/dev/null; }

# Puts back what a first install replaced and leaves kept files alone
restore() {
    local dest=$1 as=${2:-}
    if kept "$dest"; then
        return
    elif $as test -e "$dest$BACKUP"; then
        $as mv -f "$dest$BACKUP" "$dest"
    else
        $as rm -f "$dest"
    fi
}

created() { ! kept "$1" && ! sudo test -e "$1$BACKUP"; }

pick_python() {
    if [ -x "$SHARE/venv/bin/python3" ]; then
        "$SHARE/venv/bin/python3" -c 'import PySide6' 2>/dev/null || "$SHARE/venv/bin/pip" install --quiet PySide6 >&2
        echo "$SHARE/venv/bin/python3"
    elif python3 -c 'import PySide6' 2>/dev/null; then
        command -v python3
    elif ! command -v rpm-ostree >/dev/null && command -v dnf >/dev/null; then
        sudo dnf install -y python3-pyside6 >&2
        command -v python3
    else
        say "Installing PySide6 into $SHARE/venv (no layered packages)" >&2
        python3 -m venv --system-site-packages "$SHARE/venv"
        "$SHARE/venv/bin/pip" install --quiet PySide6
        echo "$SHARE/venv/bin/python3"
    fi
}

stop_tray_app() {
    local pids
    pids=$(pgrep -u "$USER" -f 'htpc_suite[.]py') || return 1
    kill $pids
    for _ in $(seq 20); do
        pgrep -u "$USER" -f 'htpc_suite[.]py' >/dev/null || return 0
        sleep 0.25
    done
}

stage() {
    local key=$1 src=$2 name=${3:-$(basename "$2")}
    mkdir -p "$FILES/$key"
    render "$src" > "$FILES/$key/$name"
}

release_dir=""
release=""
# Finds the kiosk release from --kiosk-zip or gh for the private repo or a public download
fetch_kiosk_release() {
    [ -n "$release" ] && return 0
    [ -n "$release_dir" ] && return 1
    release_dir=$(mktemp -d)
    local zip=$release_dir/kiosk.zip
    if [ -n "$kiosk_zip" ]; then
        cp "$kiosk_zip" "$zip"
    elif command -v gh >/dev/null && gh auth status >/dev/null 2>&1; then
        say "Downloading the latest YouTube TV kiosk release with gh"
        gh release download --repo "$KIOSK_REPO" --pattern "$(basename "$KIOSK_URL")" --output "$zip" >/dev/null 2>&1 || true
    else
        say "Downloading the latest YouTube TV kiosk release"
        curl -fsSL "$KIOSK_URL" -o "$zip" 2>/dev/null || true
    fi
    if [ -s "$zip" ] && unzip -q "$zip" -d "$release_dir" && [ -d "$release_dir/youtube-tv-kiosk-linux" ]; then
        release=$release_dir/youtube-tv-kiosk-linux
        return 0
    fi
    warn "could not get the YouTube TV kiosk release (log in with gh auth login or pass --kiosk-zip FILE)"
    return 1
}

stage_kiosk() {
    local src=${kiosk_dir:-$here/../../youtube-tv-kiosk}
    local dest=$FILES/youtube-tv-kiosk
    rm -rf "$dest.new"
    mkdir -p "$dest.new"
    local scripts js
    if [ -f "$src/linux/youtube-tv-kiosk.sh" ]; then
        say "Using the YouTube TV kiosk from $(cd "$src" && pwd)"
        scripts=$src/linux js=$src/shared/inject.js
    elif [ -n "$kiosk_dir" ]; then
        die "no YouTube TV kiosk checkout at $kiosk_dir"
    elif fetch_kiosk_release; then
        scripts=$release js=$release/inject.js
    else
        warn "keeping the YouTube TV kiosk files from the last install, if any"
        rm -rf "$dest.new"
        return
    fi
    cp "$scripts/youtube-tv-kiosk.sh" "$scripts/youtube-tv.gamecontroller.amgp" "$js" "$dest.new/"
    if [ -f "$scripts/youtube-tv-adlog" ]; then cp "$scripts/youtube-tv-adlog" "$dest.new/"; fi
    if [ -f "$src/ublock-origin/manifest.json" ]; then
        cp -r "$src/ublock-origin" "$dest.new/"
    elif [ -f "$dest/ublock-origin/manifest.json" ]; then
        mv "$dest/ublock-origin" "$dest.new/"
    elif fetch_kiosk_release; then
        cp -r "$release/ublock-origin" "$dest.new/"
    else
        warn "the kiosk will run without uBlock Origin"
    fi
    rm -rf "$dest"
    mv "$dest.new" "$dest"
}

install_suite() {
    local first=0 old new python
    [ -e "$SHARE/.installed" ] || first=1
    old=$(cat "$SHARE/.installed" 2>/dev/null || true)
    new=$(git -C "$here" describe --always --dirty 2>/dev/null || echo unknown)
    if [ "$first" = 1 ]; then
        say "Installing the htpc suite ($new)"
    else
        say "Updating the htpc suite (${old:-unknown} to $new)"
    fi
    sudo -v
    mkdir -p "$SHARE"

    say "Checking dependencies"
    command -v python3 >/dev/null || die "python3 is missing"
    python3 -c 'import evdev' 2>/dev/null || warn "python3-evdev is missing, so L3 + R3 quit will not run"
    python=$(pick_python)

    say "Staging the opt in scripts"
    stage steam-autostart "$here/steam-autostart.desktop" steam.desktop
    stage es-de "$here/bin/retroarch-xcb-wrapper.sh"
    for f in "$here"/es-de/custom_systems/*.xml; do stage es-de "$f"; done
    stage_kiosk
    if [ -n "$release_dir" ]; then rm -rf "$release_dir"; fi

    say "Installing L3 + R3 quit (off until switched on)"
    put "$here/bin/l3r3-quit.py" "$BIN/l3r3-quit.py" 0755
    put "$here/systemd-user/l3r3-quit.service" "$USER_UNITS/l3r3-quit.service" 0644

    say "Installing the HTPC Suite tray app"
    install -D -m 0644 "$here/suite/htpc_suite.py" "$SHARE/htpc_suite.py"
    printf '#!/bin/sh\nexec "%s" "%s" "$@"\n' "$python" "$SHARE/htpc_suite.py" | install -D -m 0755 /dev/stdin "$BIN/htpc-suite"
    render "$here/suite/htpc-suite.desktop" | install -D -m 0644 /dev/stdin "$HOME/.local/share/applications/htpc-suite.desktop"
    render "$here/suite/htpc-suite.desktop" | sed "s#^Exec=.*#& --hidden#" | install -D -m 0644 /dev/stdin "$AUTOSTART/htpc-suite.desktop"

    say "Installing system files (sudo)"
    sudo install -D -m 0755 "$here/suite/htpc-suite-helper" "$HELPER"
    for rule in "${UDEV_RULES[@]}"; do
        sudo install -D -m 0644 "$here/udev/$rule" "$SYS_SHARE/udev/$rule"
    done
    sed 's/^User=.*/User=@USER@/' "$here/etc/plasmalogin.conf" | sudo install -D -m 0644 /dev/stdin "$SYS_SHARE/plasmalogin.conf"
    for u in "${SYSTEM_UNITS[@]}"; do
        put "$here/systemd-system/$u" "/etc/systemd/system/$u" 0644 sudo
    done
    sed "s/@USER@/$USER/" "$here/suite/49-htpc-suite.rules" | sudo install -D -m 0644 /dev/stdin "$POLKIT_RULE"
    sudo systemctl daemon-reload
    systemctl --user daemon-reload

    say "Refreshing the scripts that are switched on"
    "$BIN/htpc-suite" --refresh-files
    sudo "$HELPER" refresh
    systemctl --user try-restart l3r3-quit.service
    sudo systemctl try-restart "${SWITCHABLE_UNITS[@]}"

    if [ "$switchfin" = 1 ]; then
        say "Installing Switchfin"
        "$BIN/htpc-suite" --install switchfin
    fi

    if [ "$kargs" = 1 ]; then
        say "Adding kernel arguments"
        if command -v rpm-ostree >/dev/null; then
            rpm-ostree kargs --append-if-missing=bluetooth.disable_ertm=1 --append-if-missing=pcie_pme=nomsi
            command -v ujust >/dev/null && ujust manage-pcie-power
        else
            sudo grubby --update-kernel=ALL --args="bluetooth.disable_ertm=1 pcie_pme=nomsi pcie_port_pm=off"
        fi
        warn "kernel arguments take effect after a reboot"
    fi

    echo "$new" > "$SHARE/.installed"
    if stop_tray_app; then
        say "Restarting the running tray app"
    fi
    if [ -n "${WAYLAND_DISPLAY:-}${DISPLAY:-}" ]; then
        setsid -f "$BIN/htpc-suite" --hidden >/dev/null 2>&1
    fi
    if [ "$first" = 1 ]; then
        say "Done. Everything starts off, so open HTPC Suite from the app menu or tray to pick what to switch on"
    else
        say "Done. Your on and off choices were kept"
    fi
}

uninstall_suite() {
    sudo -v
    say "Stopping the tray app and the scripts it switched on"
    stop_tray_app || true
    if created "$USER_UNITS/l3r3-quit.service"; then
        systemctl --user disable --now l3r3-quit.service 2>/dev/null || true
    fi
    for u in "${SWITCHABLE_UNITS[@]}"; do
        if created "/etc/systemd/system/$u"; then
            sudo systemctl disable --now "$u" 2>/dev/null || true
        fi
    done

    say "Removing files and putting back what they replaced"
    if [ -x "$BIN/htpc-suite" ]; then "$BIN/htpc-suite" --release-files; fi
    if [ -x "$HELPER" ]; then sudo "$HELPER" purge; fi
    restore "$USER_UNITS/l3r3-quit.service"
    restore "$BIN/l3r3-quit.py"
    for u in "${SYSTEM_UNITS[@]}"; do restore "/etc/systemd/system/$u" sudo; done
    rm -f "$AUTOSTART/htpc-suite.desktop" "$HOME/.local/share/applications/htpc-suite.desktop" "$BIN/htpc-suite"
    rm -rf "$SHARE"
    sudo rm -rf "$HELPER" "$SYS_SHARE" "$POLKIT_RULE"
    sudo systemctl daemon-reload
    systemctl --user daemon-reload
    say "Done. Switchfin and other flatpaks were left installed"
}

mode=install
kargs=0
switchfin=0
kiosk_dir=""
kiosk_zip=""
while [ $# -gt 0 ]; do
    case "$1" in
        --uninstall) mode=uninstall ;;
        --kargs) kargs=1 ;;
        --switchfin) switchfin=1 ;;
        --kiosk) [ $# -ge 2 ] || die "--kiosk needs a folder"; kiosk_dir=$2; shift ;;
        --kiosk-zip) [ $# -ge 2 ] || die "--kiosk-zip needs a file"; kiosk_zip=$(realpath "$2"); shift ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
    shift
done
[ "$(id -u)" -ne 0 ] || die "run this as your normal user, not root"

if [ "$mode" = install ]; then install_suite; else uninstall_suite; fi
