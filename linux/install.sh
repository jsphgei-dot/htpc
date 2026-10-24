#!/bin/bash
# Installs or updates the htpc suite and its tray app for the current user
# Nothing is switched on here since every script is opt in from the tray app
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
shared=$here/../shared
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
USER_UNIT_FILES=(l3r3-quit.service rom-links.service rom-links.timer)
SUITE_PY=(htpc_suite.py suite_common.py suite_core.py suite_gui.py rom_links.py steam_games.py vdf.py)
declare -A COMMANDS=([htpc-suite]=htpc_suite.py [htpc-rom-links]=rom_links.py [htpc-steam-games]=steam_games.py)
BACKUP=.htpc-suite.bak
KIOSK_REPO=jsphgei-dot/youtube-tv-kiosk
KIOSK_URL=https://github.com/$KIOSK_REPO/releases/latest/download/youtube-tv-kiosk-linux.zip
VNC_BOX=vnc-box

usage() {
    cat <<EOF
Usage: $0 [options]

  (no options)      install or update the suite and the HTPC Suite tray app
                    with every part left as it is
  --list            show every part and whether it is on
  --enable A,B      also install or switch on these parts (names from --list)
  --disable A,B     uninstall or switch off these parts
  --all             install and switch on every part
  --rom-share //SERVER/SHARE
                    switch on the shared ROM folder for this share and ask
                    for its login
  --sgdb-key KEY    save a SteamGridDB API key for the Steam game art
  --vnc-box         set up the vnc-box distrobox and VNC password the phone
                    bottom screen needs
  --kiosk DIR       take the YouTube TV kiosk from this checkout instead of
                    ../youtube-tv-kiosk or the latest GitHub release
  --kiosk-zip FILE  use a downloaded youtube-tv-kiosk-linux.zip release
  --switchfin       same as --enable switchfin
  --kargs           also add the kernel arguments from linux/README.md
  --uninstall       remove the suite and put back everything it changed,
                    including programs it installed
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
    # SponsorBlock lookups run in the extension since the 2026-10-23 kiosk fix; older releases have no such files
    local f
    for f in sponsorblock-bridge.js sponsorblock-background.js; do
        if [ -f "$(dirname "$js")/$f" ]; then cp "$(dirname "$js")/$f" "$dest.new/"; fi
    done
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

stage_all() {
    stage steam-autostart "$here/steam-autostart.desktop" steam.desktop
    stage es-de "$here/bin/retroarch-xcb-wrapper.sh"
    stage window-rules "$here/kwin/htpc-window-rules.kwinrules"
    for f in "$here"/es-de/custom_systems/*.xml; do stage es-de "$f"; done
    for f in "$here"/emulators/*; do stage emulator-settings "$f"; done
    for f in "$here"/srm/*.json; do stage srm-parsers "$f"; done
    stage emudeck-couch "$here/emudeck/htpc-couch.sh"
    for f in "$here"/bin/ds-*; do stage phone-screen "$f"; done
    stage phone-screen "$here/systemd-user/ds-phone-vnc.service"
    : > "$FILES/phone-screen/enabled"
    stage config "$shared/suite/rom-links.toml"
    stage config "$shared/suite/steam-games.toml"
    stage_kiosk
    if [ -n "$release_dir" ]; then rm -rf "$release_dir"; fi
}

# Runs the suite command line with sudo for the system parts
suite() { HTPC_SUITE_SUDO=1 "$BIN/htpc-suite" "$@"; }

setup_vnc_box() {
    command -v distrobox >/dev/null || die "--vnc-box needs distrobox"
    if ! distrobox list 2>/dev/null | grep -qw "$VNC_BOX"; then
        say "Creating the $VNC_BOX distrobox with x11vnc and adb"
        distrobox create --yes --name "$VNC_BOX" --image registry.fedoraproject.org/fedora:44 \
            --additional-packages "x11vnc android-tools"
        touch "$SHARE/vnc-box-created"
    fi
    local pass=$HOME/.config/ds-bottom-screen/x11vnc.pass
    if [ ! -s "$pass" ]; then
        mkdir -p "$(dirname "$pass")"
        say "Pick the password the phone VNC app will use"
        distrobox enter "$VNC_BOX" -- x11vnc -storepasswd "$pass"
    fi
    command -v xdotool >/dev/null || warn "xdotool is missing so the phone bottom screen cannot find the emulator window"
}

# Asks for the login of the share named by --rom-share and switches it on
switch_on_rom_share() {
    local spec=${rom_share#//} server share username password
    server=${spec%%/*}
    share=${spec#*/}
    [ -n "$server" ] && [ -n "$share" ] && [ "$share" != "$spec" ] || die "--rom-share wants //SERVER/SHARE"
    read -rp "User name for //$server/$share: " username
    read -rsp "Password: " password
    echo
    say "Switching on the shared ROM folder"
    SHARE_SERVER=$server SHARE_NAME=$share SHARE_USER=$username SHARE_PASSWORD=$password python3 -c '
import json, os
keys = {"server": "SHARE_SERVER", "share": "SHARE_NAME", "username": "SHARE_USER", "password": "SHARE_PASSWORD"}
print(json.dumps({k: os.environ[v] for k, v in keys.items()}))' | suite --enable rom-share --params-stdin
}

install_suite() {
    local first=0 old new python
    [ -e "$SHARE/.installed" ] || first=1
    old=$(cat "$SHARE/.installed" 2>/dev/null || true)
    new=$(git -C "$here" describe --always --dirty 2>/dev/null || cat "$here/../VERSION" 2>/dev/null || echo unknown)
    if [ "$first" = 1 ]; then
        say "Installing the htpc suite ($new)"
    else
        say "Updating the htpc suite (${old:-unknown} to $new)"
    fi
    sudo -v
    mkdir -p "$SHARE"

    say "Checking dependencies"
    command -v python3 >/dev/null || die "python3 is missing"
    python3 -c 'import tomllib' 2>/dev/null || die "python3 is older than 3.11"
    python3 -c 'import evdev' 2>/dev/null || warn "python3-evdev is missing, so L3 + R3 quit will not run"
    python=$(pick_python)

    say "Staging the opt in parts"
    stage_all

    say "Installing L3 + R3 quit and the ROM link timer (off until switched on)"
    put "$here/bin/l3r3-quit.py" "$BIN/l3r3-quit.py" 0755
    for u in "${USER_UNIT_FILES[@]}"; do
        put "$here/systemd-user/$u" "$USER_UNITS/$u" 0644
    done

    say "Installing the HTPC Suite tray app and commands"
    for f in "${SUITE_PY[@]}"; do install -D -m 0644 "$shared/suite/$f" "$SHARE/$f"; done
    for cmd in "${!COMMANDS[@]}"; do
        printf '#!/bin/sh\nexec "%s" "%s" "$@"\n' "$python" "$SHARE/${COMMANDS[$cmd]}" | install -D -m 0755 /dev/stdin "$BIN/$cmd"
    done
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

    say "Refreshing the parts that are switched on"
    "$BIN/htpc-suite" --refresh-files
    sudo "$HELPER" refresh
    systemctl --user try-restart l3r3-quit.service
    sudo systemctl try-restart "${SWITCHABLE_UNITS[@]}"
    echo "$new" > "$SHARE/.installed"

    if [ -n "$sgdb_key" ]; then
        printf '%s\n' "$sgdb_key" | "$BIN/htpc-suite" --save-sgdb-key
        say "Saved the SteamGridDB API key"
    fi
    if [ "$vnc_box" = 1 ]; then setup_vnc_box; fi
    local failed=0
    if [ -n "$rom_share" ]; then switch_on_rom_share || failed=1; fi
    if [ "$all" = 1 ]; then
        say "Switching on every part"
        suite --all || failed=1
    elif [ -n "$enable" ]; then
        say "Switching on $enable"
        suite --enable "$enable" || failed=1
    fi
    if [ -n "$disable" ]; then
        say "Switching off $disable"
        suite --disable "$disable" || failed=1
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

    if stop_tray_app; then
        say "Restarting the running tray app"
    fi
    if [ -n "${WAYLAND_DISPLAY:-}${DISPLAY:-}" ]; then
        setsid -f "$BIN/htpc-suite" --hidden >/dev/null 2>&1
    fi
    if [ "$failed" = 1 ]; then
        warn "some parts could not be changed, see above"
    elif [ "$first" = 1 ] && [ -z "$enable$rom_share" ] && [ "$all" = 0 ]; then
        say "Done. Everything starts off, so open HTPC Suite or run $0 --list to pick what to switch on"
    else
        say "Done. Your on and off choices were kept"
    fi
    return "$failed"
}

uninstall_suite() {
    sudo -v
    say "Stopping the tray app"
    stop_tray_app || true
    if [ -x "$BIN/htpc-suite" ]; then
        say "Putting back everything the suite changed"
        suite --reset || warn "some parts could not be put back, see above"
    fi
    if created "$USER_UNITS/l3r3-quit.service"; then
        systemctl --user disable --now l3r3-quit.service 2>/dev/null || true
    fi
    systemctl --user disable --now rom-links.timer 2>/dev/null || true
    for u in "${SWITCHABLE_UNITS[@]}"; do
        if created "/etc/systemd/system/$u"; then
            sudo systemctl disable --now "$u" 2>/dev/null || true
        fi
    done

    say "Removing files and putting back what they replaced"
    if [ -x "$HELPER" ]; then sudo "$HELPER" purge; fi
    restore "$BIN/l3r3-quit.py"
    for u in "${USER_UNIT_FILES[@]}"; do restore "$USER_UNITS/$u"; done
    for u in "${SYSTEM_UNITS[@]}"; do restore "/etc/systemd/system/$u" sudo; done
    if [ -e "$SHARE/vnc-box-created" ] && command -v distrobox >/dev/null; then
        say "Removing the $VNC_BOX distrobox the suite created"
        distrobox rm --force "$VNC_BOX" >/dev/null 2>&1 || warn "could not remove the $VNC_BOX distrobox"
    fi
    for c in "${!COMMANDS[@]}"; do rm -f "$BIN/$c"; done
    rm -f "$AUTOSTART/htpc-suite.desktop" "$HOME/.local/share/applications/htpc-suite.desktop"
    rm -rf "$SHARE"
    sudo rm -rf "$HELPER" "$SYS_SHARE" "$POLKIT_RULE"
    sudo systemctl daemon-reload
    systemctl --user daemon-reload
    say "Done. Programs you had before the suite were left installed"
}

mode=install
kargs=0
all=0
vnc_box=0
enable=""
disable=""
rom_share=""
sgdb_key=""
kiosk_dir=""
kiosk_zip=""
add() { if [ -n "$1" ]; then echo "$1,$2"; else echo "$2"; fi; }
while [ $# -gt 0 ]; do
    case "$1" in
        --uninstall) mode=uninstall ;;
        --list) mode=list ;;
        --kargs) kargs=1 ;;
        --all) all=1 ;;
        --vnc-box) vnc_box=1 ;;
        --switchfin) enable=$(add "$enable" switchfin) ;;
        --enable) [ $# -ge 2 ] || die "--enable needs part names"; enable=$(add "$enable" "$2"); shift ;;
        --disable) [ $# -ge 2 ] || die "--disable needs part names"; disable=$(add "$disable" "$2"); shift ;;
        --rom-share) [ $# -ge 2 ] || die "--rom-share needs //SERVER/SHARE"; rom_share=$2; shift ;;
        --sgdb-key) [ $# -ge 2 ] || die "--sgdb-key needs a key"; sgdb_key=$2; shift ;;
        --kiosk) [ $# -ge 2 ] || die "--kiosk needs a folder"; kiosk_dir=$2; shift ;;
        --kiosk-zip) [ $# -ge 2 ] || die "--kiosk-zip needs a file"; kiosk_zip=$(realpath "$2"); shift ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
    shift
done
[ "$(id -u)" -ne 0 ] || die "run this as your normal user, not root"

case "$mode" in
    install) install_suite ;;
    uninstall) uninstall_suite ;;
    list) [ -x "$BIN/htpc-suite" ] || die "the suite is not installed yet so run $0 first"; "$BIN/htpc-suite" --list ;;
esac
