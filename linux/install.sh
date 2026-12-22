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
SYSTEM_UNITS=(usb-wake.service htpc-phone-hotspot.service)
# Units an older suite installed, removed on update and uninstall
OLD_SYSTEM_UNITS=(htpc-phone-cameras.service)
SWITCHABLE_UNITS=(usb-wake.service)
UDEV_RULES=(99-controller-wakeup.rules 70-htpc-motion.rules)
USER_UNIT_FILES=(l3r3-quit.service rom-links.service rom-links.timer htpc-stream.service)
SUITE_PY=(htpc_suite.py password_pad.py add_ons.py bezels.py emulator_settings.py power_saving.py suite_common.py suite_core.py suite_gui.py rom_links.py steam_games.py vdf.py text_vdf.py save_sync.py share_priority.py rom_stream.py mfusepy.py ps2_cards.py settings_merge.py rom_keep.py steam_input_check.py restart.py update_guard.py steam_update.py settings_tv.py phone_hotspot.py virtual_screen.py motion_server.py)
declare -A COMMANDS=([htpc-suite]=htpc_suite.py [htpc-rom-links]=rom_links.py [htpc-steam-games]=steam_games.py [htpc-save-sync]=save_sync.py [htpc-rom-stream]=rom_stream.py [htpc-suite-update]=steam_update.py [htpc-settings]=settings_tv.py [htpc-suite-askpass]=password_pad.py)
BACKUP=.htpc-suite.bak
# The distrobox an older suite made for the phone bottom screen over VNC, removed on uninstall
VNC_BOX=vnc-box
# Flathub Azahar with the suite patches, built and released from its own private repo
AZAHAR_REPO=jsphgei-dot/azahar-htpc
AZAHAR_APP=org.azahar_emu.Azahar
# The suite's own Python, so an OS update that moves the system Python to a new version can't take PySide6 or evdev away
# Changing the version, the build or shared/requirements.txt installs a new runtime next to the old one
RUNTIMES=$SHARE/runtime
RUNTIME_PY=3.14.10
RUNTIME_BUILD=20261110
RUNTIME_SHA256=c2ff2e97422f5d3896a16e0317fd212ba977bbf2688d93a6f7a03d817506bd30
RUNTIME_URL=https://github.com/astral-sh/python-build-standalone/releases/download/$RUNTIME_BUILD/cpython-$RUNTIME_PY+$RUNTIME_BUILD-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz
RUNTIME_CHECK='import tomllib, ctypes, tkinter, PySide6.QtWidgets, PySide6.QtNetwork, evdev'

usage() {
    cat <<EOF
Usage: $0 [options]

  (no options)      install or update the suite and the HTPC Suite tray app
                    with every part left as it is
  --list            show every part and whether it is on
  --enable A,B      also install or turn on these parts (names from --list)
  --disable A,B     uninstall or turn off these parts
  --all             install and turn on every part
  --rom-share //SERVER/SHARE
                    turn on the shared ROM folder for this share and ask
                    for its user name and password
  --sgdb-key KEY    save a SteamGridDB API key for the Steam game art
                    A first install with none of these options turns on the
                    parts in ~/.config/htpc-suite/provision.toml, with the
                    details there and in credentials.toml
                    distrobox and VNC password it needs
  --switchfin       same as --enable switchfin
  --kargs           also add the kernel arguments from linux/README.md
  --confirmed       allow parts to change programs and files that were on
                    this PC before the suite, without asking
  --uninstall       remove the suite and put back everything it changed,
                    including programs it installed
  --from-tray       update with no terminal, as the tray app's Update now
                    does; asks for a password only if system files changed
EOF
}

say() { printf '\033[1m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[33mwarning:\033[0m %s\n' "$*" >&2; }
die() { printf '\033[31merror:\033[0m %s\n' "$*" >&2; exit 1; }

render() {
    sed -e "s#@HOME@#$HOME#g" \
        -e "s#@BIN@#$BIN#g" \
        -e "s#@PYTHON@#${python:-/usr/bin/python3}#g" "$1"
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

# Installs what the suite itself needs from the distribution's packages on plain Fedora (dnf) and Linux Mint (apt):
# only what Qt needs on apt, and python3-evdev once the Python in use turns out to lack evdev. Each
# part's own tools (cifs-utils, fuse3, xdotool and the rest, its tools in suite_core.py) are installed when that part
# is turned on, so a PC never gets a package for a part it doesn't use
install_packages() {
    local want=("$@")
    if command -v rpm-ostree >/dev/null; then
        if ((${#want[@]})); then warn "missing ${want[*]}, which an image based system needs layered or in the image"; fi
        return 0
    elif command -v apt-get >/dev/null; then
        # A pip installed PySide6 needs its own Python environment and the X libraries of Qt's xcb plugin
        python3 -c 'import ensurepip' 2>/dev/null || want+=(python3-venv)
        local lib
        for lib in libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 \
            libxcb-shape0 libxcb-xinerama0 libxcb-xkb1 libxkbcommon-x11-0; do
            dpkg -s "$lib" >/dev/null 2>&1 || want+=("$lib")
        done
        if ((${#want[@]})); then
            say "Installing ${want[*]} with apt"
            sudo apt-get update >&2
            sudo DEBIAN_FRONTEND=noninteractive apt-get install -y "${want[@]}" >&2
        fi
    elif command -v dnf >/dev/null; then
        if ((${#want[@]})); then
            say "Installing ${want[*]} with dnf"
            sudo dnf install -y "${want[@]}" >&2
        fi
    elif ((${#want[@]})); then
        warn "missing ${want[*]}, so install them with your package manager"
    fi
}

# Bazzite starts Steam through its own wrapper, and elsewhere it is the steam command or the Steam flatpak
steam_command() {
    if command -v bazzite-steam >/dev/null; then
        echo /usr/bin/bazzite-steam
    elif command -v steam >/dev/null; then
        command -v steam
    elif flatpak info com.valvesoftware.Steam >/dev/null 2>&1; then
        echo "flatpak run com.valvesoftware.Steam"
    else
        echo steam
    fi
}

# The runtime folder for the pinned Python and packages, named so any change to them gets a new folder
runtime_dir() {
    echo "$RUNTIMES/cpython-$RUNTIME_PY+$RUNTIME_BUILD-$(sha256sum < "$shared/requirements.txt" | cut -c1-12)"
}

# Where an rpm or deb package keeps a ready built runtime for this one to copy instead of downloading
BUNDLED_RUNTIMES=${HTPC_BUNDLED_RUNTIMES:-/usr/share/htpc-suite/runtime}

# The downloaded runtime matches its pinned hash
runtime_ok() { echo "$RUNTIME_SHA256  $1" | sha256sum -c --quiet - >&2; }

runtime_works() { [ -x "$1/bin/python3" ] && "$1/bin/python3" -I -c "$RUNTIME_CHECK" 2>/dev/null; }

# Downloads the pinned standalone CPython, checks its hash and installs the hashed packages into it
# Prints its python3, or fails so pick_python can fall back
install_runtime() {
    [ "$(uname -m)" = x86_64 ] || return 1
    local dest part
    dest=$(runtime_dir)
    if runtime_works "$dest"; then
        echo "$dest/bin/python3"
        return 0
    fi
    say "Installing the suite's own Python $RUNTIME_PY with PySide6 and evdev" >&2
    mkdir -p "$RUNTIMES"
    rm -rf "$RUNTIMES"/.partial-*
    # Built inside the runtimes folder so the finished runtime moves into place without a copy
    part=$(mktemp -d "$RUNTIMES/.partial-XXXXXX")
    local tarball=$part/python.tar.gz
    # HTPC_RUNTIME_CACHE keeps the download between installs, which the container tests use so each run skips it
    if [ -n "${HTPC_RUNTIME_CACHE:-}" ] && mkdir -p "$HTPC_RUNTIME_CACHE"; then
        tarball=$HTPC_RUNTIME_CACHE/${RUNTIME_URL##*/}
    fi
    local bundled=$BUNDLED_RUNTIMES/${dest##*/}
    if { runtime_works "$bundled" && cp -a "$bundled" "$part/python"; } || {
        rm -rf "$part/python"
        { runtime_ok "$tarball" 2>/dev/null ||
            { curl -fsSL --retry 3 --connect-timeout 20 "$RUNTIME_URL" -o "$tarball" && runtime_ok "$tarball"; }; } &&
            tar -xzf "$tarball" -C "$part" &&
            "$part/python/bin/python3" -I -m pip install --quiet --disable-pip-version-check --no-warn-script-location \
                --only-binary=:all: --require-hashes -r "$shared/requirements.txt" >&2
    } && runtime_works "$part/python"; then
        rm -rf "$dest"
        mv "$part/python" "$dest"
        rm -rf "$part"
        echo "$dest/bin/python3"
        return 0
    fi
    rm -rf "$part"
    warn "could not install the suite's own Python from $RUNTIME_URL"
    return 1
}

# Removes runtimes other than KEEP that no running program uses, such as the game cache, which restarts on its own later
prune_runtimes() {
    local keep=$1 d exe busy
    for d in "$RUNTIMES"/cpython-*; do
        [ -d "$d" ] && [ "$d" != "$keep" ] || continue
        busy=0
        for exe in /proc/[0-9]*/exe; do
            case "$(readlink "$exe" 2>/dev/null)" in "$d"/*) busy=1 && break ;; esac
        done
        if [ "$busy" = 0 ]; then rm -rf "$d"; fi
    done
}

pick_python() {
    if install_runtime; then
        return 0
    fi
    # A runtime from an earlier install still beats the system Python, for example when this update runs offline
    local d
    for d in $(ls -1d "$RUNTIMES"/cpython-* 2>/dev/null | sort -rV); do
        if runtime_works "$d"; then
            warn "keeping the suite's Python from the last install"
            echo "$d/bin/python3"
            return 0
        fi
    done
    warn "using the system Python, so an OS update that changes its version can break the tray app"
    if [ -x "$SHARE/venv/bin/python3" ]; then
        "$SHARE/venv/bin/python3" -c 'import PySide6' 2>/dev/null || pinned_pyside "$SHARE/venv/bin/pip" >&2
        echo "$SHARE/venv/bin/python3"
    elif python3 -c 'import PySide6' 2>/dev/null; then
        command -v python3
    elif ! command -v rpm-ostree >/dev/null && command -v dnf >/dev/null; then
        sudo dnf install -y python3-pyside6 >&2
        command -v python3
    else
        say "Installing PySide6 into $SHARE/venv (no layered packages)" >&2
        python3 -m venv --system-site-packages "$SHARE/venv"
        pinned_pyside "$SHARE/venv/bin/pip"
        echo "$SHARE/venv/bin/python3"
    fi
}

# PySide6 with the same hashes as the suite's own Python, leaving out the evdev wheel that only fits that Python
pinned_pyside() {
    local pins
    pins=$(mktemp)
    sed '/^evdev-binary/,/[^\\]$/d' "$shared/requirements.txt" > "$pins"
    local code=0
    "$1" install --quiet --only-binary=:all: --require-hashes -r "$pins" || code=$?
    rm -f "$pins"
    return "$code"
}

# Steam's reaper adopts a detached tray and keeps the Update HTPC Suite shortcut playing, so under Steam the user
# manager starts it
start_tray() {
    if [ -n "${SteamGameId:-}" ] && command -v systemd-run >/dev/null && systemd-run --user --collect --quiet "$BIN/htpc-suite" --hidden 2>/dev/null; then
        return
    fi
    setsid -f "$BIN/htpc-suite" --hidden >/dev/null 2>&1
}

# Lists the tray app's PIDs without a running game's phone network and pairing code
tray_pids() { pgrep -u "$USER" -af 'htpc_suite[.]py' | grep -vE -- ' --(phone-hotspot|pair-code)$' | cut -d' ' -f1 | grep .; }

stop_tray_app() {
    local pids
    pids=$(tray_pids) || return 1
    kill $pids
    for _ in $(seq 20); do
        tray_pids >/dev/null || return 0
        sleep 0.25
    done
}

stage() {
    local key=$1 src=$2 name=${3:-$(basename "$2")}
    mkdir -p "$FILES/$key"
    render "$src" > "$FILES/$key/$name"
}

# From the tray this goes through the elevator, so it shares the one password prompt with every other system step
helper() {
    if [ "$from_tray" = 1 ]; then
        "$python" -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import suite_core; suite_core.elevate(sys.argv[2:])' "$SHARE" "$@"
    else
        sudo "$HELPER" "$@"
    fi
}

# Puts the latest patched Azahar release in place of Flathub Azahar once the Azahar part has installed it
install_azahar_release() {
    # Only the suite's own copy, never one the owner installed. Flatpak asks for a password for any bundle install into
    # a system wide installation, so the root helper installs it
    flatpak list --installation=htpc-suite --app --columns=application 2>/dev/null | grep -qxF "$AZAHAR_APP" || return 0
    local tag dir
    # The release this suite version uses. The helper installs it only when the suite's Azahar key signed it
    tag=$(awk '$1 == "azahar" { print $2 }' "$shared/suite/release-pins" 2>/dev/null)
    # The record alone isn't enough, since an older suite's patched build was in the user installation
    if [ -n "$tag" ] && [ "$tag" = "$(cat "$SHARE/azahar-release" 2>/dev/null)" ] &&
        flatpak info --installation=htpc-suite "$AZAHAR_APP" master >/dev/null 2>&1; then
        say "Patched Azahar $tag is up to date"
        return 0
    fi
    dir=$(mktemp -d)
    # The repo is public, so no GitHub sign in is needed. The signature, not the download, is what's trusted
    local url=https://github.com/$AZAHAR_REPO/releases/download/$tag/azahar-htpc.flatpak
    if [ -n "$tag" ] && say "Installing patched Azahar $tag" &&
        curl -fsSL --proto '=https' --retry 3 --connect-timeout 20 --speed-limit 10000 --speed-time 60 \
            -o "$dir/azahar-htpc.flatpak" "$url" &&
        curl -fsSL --proto '=https' --retry 3 --connect-timeout 20 -o "$dir/azahar-htpc.flatpak.sig" "$url.sig" &&
        helper flatpak-bundle "$dir/azahar-htpc.flatpak" "$dir/azahar-htpc.flatpak.sig" >/dev/null; then
        echo "$tag" > "$SHARE/azahar-release"
    else
        warn "could not get the patched Azahar release, keeping the current Azahar"
    fi
    rm -rf "$dir"
}

# Lets each add-on in the suite's add-ons folder bring in its files, and adds its Steam shortcuts to the suite's list
# Its stage.sh can use the functions here, such as render, say, warn and source_record
stage_add_ons() {
    local dir name
    # A part that became an add-on arrives as one on a PC that still has its files, and updates itself from then on
    for dir in "$shared"/moved-add-ons/*/; do
        name=$(basename "$dir")
        if [ -d "$FILES/$name" ] && [ ! -e "$SHARE/add-ons/$name" ]; then
            mkdir -p "$SHARE/add-ons"
            rm -rf "$SHARE/add-ons/.$name.new"
            cp -r "$dir" "$SHARE/add-ons/.$name.new" && mv "$SHARE/add-ons/.$name.new" "$SHARE/add-ons/$name"
        fi
    done
    for dir in "$SHARE"/add-ons/*/; do
        [ -f "$dir/stage.sh" ] || continue
        (. "$dir/stage.sh") || warn "couldn't update the add-on $(basename "$dir"), so its files from the last install stay"
        if [ -f "$dir/steam-games.toml" ]; then
            { echo; cat "$dir/steam-games.toml"; } >> "$FILES/config/steam-games.toml"
        fi
    done
}

# Prints where DIR's suite came from as JSON, a build with its BUILD.json or a git checkout and its commit, or nothing
source_record() {
    local top commit
    if [ -f "$1/../BUILD.json" ]; then
        top=$(cd "$1/.." && pwd)
        python3 -c 'import json, sys; b = json.load(open(sys.argv[2])); print(json.dumps({"repo": sys.argv[1], "commit": b["commit"], "build": b}))' "$top" "$top/BUILD.json"
        return
    fi
    top=$(git -C "$1" rev-parse --show-toplevel 2>/dev/null) || return 0
    commit=$(git -C "$top" rev-parse HEAD 2>/dev/null) || return 0
    python3 -c 'import json, sys; print(json.dumps({"repo": sys.argv[1], "commit": sys.argv[2]}))' "$top" "$commit"
}

# The signed builds CI publishes for each channel, which the suite keeps its own copy of to update from
SUITE_BUILDS=${HTPC_SUITE_BUILDS:-https://github.com/jsphgei-dot/htpc-suite/releases}
build_url() {
    case "$(cat "$SHARE/update-channel" 2>/dev/null)" in
        nightly) echo "$SUITE_BUILDS/download/nightly-build/$1" ;;
        *) echo "$SUITE_BUILDS/latest/download/$1" ;;
    esac
}

# Unpacks the channel's build into DEST only when a key in this copy's release-signers signed it
download_build() {
    local work status
    command -v ssh-keygen >/dev/null || { warn "ssh-keygen isn't installed, so the suite can't check its download"; return 1; }
    work=$(mktemp -d)
    curl -fsSL --retry 3 "$(build_url htpc-suite.tar.gz)" -o "$work/build" &&
        curl -fsSL --retry 3 "$(build_url htpc-suite.tar.gz.sig)" -o "$work/build.sig" &&
        ssh-keygen -Y verify -f "$shared/suite/release-signers" -I htpc-ci-release -n htpc-suite -s "$work/build.sig" < "$work/build" >/dev/null 2>&1 &&
        mkdir -p "$1" && tar -xzf "$work/build" -C "$1"
    status=$?
    rm -rf "$work"
    return $status
}

# How many commits a build is from the start, or 0 when it can't be read
build_count() {  # $1 = a build's BUILD.json
    python3 -c 'import json, sys; print(int(json.load(open(sys.argv[1])).get("count", 0)))' "$1" 2>/dev/null || echo 0
}

# Installs from the suite's own copy of a build. A package or build is copied there, and the installer or an older git
# copy downloads one. Any other git checkout installs from where it is. A package older than the copy, which updated
# itself since, leaves the copy as it is
use_own_build() {
    local own=$SHARE/source
    if [ "$here" = "$own/linux" ]; then
        [ -d "$own/.git" ] || return 0
    elif [ ! -f "$here/../BUILD.json" ] && [ -n "$(source_record "$here")" ]; then
        return 0
    elif [ -f "$here/../BUILD.json" ] && [ -f "$own/BUILD.json" ] && [ -x "$own/linux/install.sh" ] &&
        [ "$(build_count "$own/BUILD.json")" -gt "$(build_count "$here/../BUILD.json")" ]; then
        say "Keeping the newer HTPC Suite already in $own"
        exec "$own/linux/install.sh" "$@"
    fi
    mkdir -p "$SHARE"
    rm -rf "$own.new"
    if [ -f "$here/../BUILD.json" ]; then
        mkdir -p "$own.new" && tar -C "$here/.." --exclude=./runtime --exclude=./.git -cf - . | tar -C "$own.new" -xf -
    else
        say "Downloading HTPC Suite to $own so it can update itself"
        download_build "$own.new" ||
            { rm -rf "$own.new"; warn "couldn't download HTPC Suite, so this copy can't update itself until the installer runs again online"; return 0; }
    fi
    rm -rf "$own.old"
    if [ -e "$own" ]; then mv "$own" "$own.old"; fi
    mv "$own.new" "$own" && rm -rf "$own.old"
    exec "$own/linux/install.sh" "$@"
}

stage_all() {
    stage steam-autostart "$here/steam-autostart.desktop" steam.desktop
    sed -i "s#/usr/bin/bazzite-steam#$(steam_command)#" "$FILES/steam-autostart/steam.desktop"
    stage window-rules "$here/kwin/htpc-window-rules.kwinrules"
    for f in "$here"/emulators/*; do stage emulator-settings "$f"; done
    for f in "$here"/bin/ds-*; do stage phone-screen "$f"; done
    stage phone-screen "$here/systemd-user/ds-phone-screen.service"
    stage motion "$here/systemd-user/htpc-motion.service"
    stage config "$shared/suite/rom-links.toml"
    stage config "$shared/suite/steam-games.toml"
    # Only the Nintendo pad layout every game gets, since the other shipped layouts were made on Windows
    rm -rf "$FILES/steam-layouts"
    mkdir -p "$FILES/steam-layouts"
    cp -r "$shared/steam-controller-layouts/nintendo-pad" "$FILES/steam-layouts/"
    rm -rf "$FILES/steam-art"
    cp -r "$shared/steam-art" "$FILES/steam-art"
    stage_add_ons
}

# Each user unit file the suite places, with its checksum
unit_digests() {
    local f
    for f in "$USER_UNITS"/*.service; do
        [ -f "$f" ] && printf '%s %s\n' "$(basename "$f")" "$(sha256sum < "$f" | cut -c1-64)"
    done
    return 0
}

# Restarts running units whose files changed, except the game cache, which restarts by itself once no game is open
restart_changed_units() {
    local name
    while read -r name _; do
        case "$name" in htpc-stream.service | l3r3-quit.service) continue ;; esac
        if ! grep -qxF "$name $(sha256sum < "$USER_UNITS/$name" | cut -c1-64)" <<< "$1"; then
            systemctl --user try-restart "$name"
        fi
    done < <(unit_digests)
}

# Runs the suite command line with sudo for the system parts
suite() { HTPC_SUITE_SUDO=1 "$BIN/htpc-suite" "$@"; }

# Asks for the login of the share named by --rom-share and switches it on
switch_on_rom_share() {
    local spec=${rom_share#//} server share username password
    server=${spec%%/*}
    share=${spec#*/}
    [ -n "$server" ] && [ -n "$share" ] && [ "$share" != "$spec" ] || die "--rom-share wants //SERVER/SHARE"
    read -rp "User name for //$server/$share: " username
    read -rsp "Password: " password
    echo
    say "Turning on the shared ROM folder"
    SHARE_SERVER=$server SHARE_NAME=$share SHARE_USER=$username SHARE_PASSWORD=$password python3 -c '
import json, os
keys = {"server": "SHARE_SERVER", "share": "SHARE_NAME", "username": "SHARE_USER", "password": "SHARE_PASSWORD"}
print(json.dumps({k: os.environ[v] for k, v in keys.items()}))' | suite --enable rom-share --params-stdin
}

# Root owned files, run with sudo from a terminal or as root through pkexec for a tray update
install_system_files() {
    sudo install -D -m 0755 "$here/suite/htpc-suite-helper" "$HELPER"
    sudo install -D -m 0644 "$here/suite/htpc-suite-elevator.py" "$SYS_SHARE/elevator.py"
    sudo install -D -m 0644 "$here/suite/sunshine-hotspot" "$SYS_SHARE/sunshine-hotspot"
    sudo rm -f "$SYS_SHARE/phone-hotspot.py"
    sudo rm -f "$SYS_SHARE/udev/70-htpc-phone-hotspot.rules"
    for rule in "${UDEV_RULES[@]}"; do
        sudo install -D -m 0644 "$here/udev/$rule" "$SYS_SHARE/udev/$rule"
    done
    for f in plasmalogin.conf sddm-autologin.conf lightdm-autologin.conf htpc-phone.xml; do sudo install -D -m 0644 "$here/etc/$f" "$SYS_SHARE/$f"; done
    for u in "${SYSTEM_UNITS[@]}"; do
        put "$here/systemd-system/$u" "/etc/systemd/system/$u" 0644 sudo
    done
    sed "s/@USER@/$USER/" "$here/suite/49-htpc-suite.rules" | sudo install -D -m 0644 /dev/stdin "$POLKIT_RULE"
    sudo rm -rf "$SYS_SHARE/decky"
    remove_old_units
    sudo systemctl daemon-reload
    sudo systemctl try-restart "${SWITCHABLE_UNITS[@]}"
}

remove_old_units() {
    local u
    for u in "${OLD_SYSTEM_UNITS[@]}"; do
        [ -e "/etc/systemd/system/$u" ] || continue
        sudo systemctl stop "$u" || true
        sudo rm -f "/etc/systemd/system/$u"
    done
}

# Changes whenever a file install_system_files writes would change
system_digest() {
    {
        cat "$here/suite/htpc-suite-helper" "$here/suite/htpc-suite-elevator.py" "$here/suite/sunshine-hotspot" "${UDEV_RULES[@]/#/$here/udev/}" "$here/etc/plasmalogin.conf" "$here/suite/49-htpc-suite.rules" \
            "$here/etc/sddm-autologin.conf" "$here/etc/lightdm-autologin.conf" "$here/etc/htpc-phone.xml"
        for u in "${SYSTEM_UNITS[@]}"; do render "$here/systemd-system/$u"; done
        echo "$USER"
    } | sha256sum
}

# Exit codes update_guard.py reads to go back without skipping the new version
EXIT_NO_PASSWORD=75
EXIT_RESTART_FIRST=76

# True when a running password agent is older than a package install that replaced its libraries
stale_password_agent() {
    command -v rpm >/dev/null || return 1
    local pid exe age newest
    for pid in $(pgrep -u "$USER" -f 'polkit.*agent|lxpolkit'); do
        exe=$(command -v "$(tr '\0' '\n' < "/proc/$pid/cmdline" | head -1)") || continue
        age=$(ps -o etimes= -p "$pid") || continue
        newest=$({ echo "$exe"; ldd "$exe" 2>/dev/null | awk '$3 ~ /^\// {print $3}'; } |
            xargs -r rpm -qf --qf '%{INSTALLTIME}\n' 2>/dev/null | grep -E '^[0-9]+$' | sort -n | tail -1) || continue
        [ -n "$newest" ] && [ "$newest" -gt $(($(date +%s) - age)) ] && return 0
    done
    return 1
}

# A tray started update has no terminal, so it reports to the tray app through a file and never leaves the tray stopped
finish_from_tray() {
    local code=$?
    if [ "$code" = 0 ]; then
        echo "HTPC Suite updated" > "$SHARE/suite-update.result"
    else
        echo "HTPC Suite could not update, see $SHARE/suite-update.log" > "$SHARE/suite-update.result"
    fi
    if ! tray_pids >/dev/null && [ -x "$BIN/htpc-suite" ]; then
        start_tray
    fi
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
    if [ "$from_tray" = 0 ]; then sudo -v; fi
    mkdir -p "$SHARE"

    say "Checking dependencies"
    command -v python3 >/dev/null || die "python3 is missing"
    python3 -c 'import tomllib' 2>/dev/null || die "python3 is older than 3.11"
    if [ "$from_tray" = 0 ]; then install_packages; fi
    python=$(pick_python)
    # The suite's own Python has evdev from the pinned packages, so the distribution's copy is only for a fallback Python
    if ! "$python" -c 'import evdev' 2>/dev/null; then
        if [ "$from_tray" = 0 ]; then install_packages python3-evdev; fi
        "$python" -c 'import evdev' 2>/dev/null || warn "python3-evdev is missing, so L3 + R3 close will not run"
    fi

    say "Staging the opt in parts"
    # Settings staged before the suite kept a copy to merge against, so the refresh can merge into files people changed
    local part
    for part in emulator-settings window-rules; do
        if [ -d "$FILES/$part" ] && [ ! -e "$SHARE/settings-base/$part" ]; then
            mkdir -p "$SHARE/settings-base"
            cp -r "$FILES/$part" "$SHARE/settings-base/$part"
        fi
    done
    stage_all

    # The unit files as they were, so units that changed restart once the new files are in
    local units_before
    units_before=$(unit_digests)

    say "Installing L3 + R3 close and the ROM link timer (off until turned on)"
    put "$here/bin/l3r3-quit.py" "$BIN/l3r3-quit.py" 0755
    put "$here/bin/htpc-emu" "$BIN/htpc-emu" 0755
    put "$here/bin/htpc-couch.sh" "$BIN/htpc-couch.sh" 0644
    put "$here/bin/htpc-x11-relay" "$BIN/htpc-x11-relay" 0755
    put "$here/bin/htpc-steam-app" "$BIN/htpc-steam-app" 0755
    for u in "${USER_UNIT_FILES[@]}"; do
        put "$here/systemd-user/$u" "$USER_UNITS/$u" 0644
    done

    say "Installing the HTPC Suite tray app and commands"
    for f in "${SUITE_PY[@]}" CHANGELOG.md release-signers release-pins touch-games.txt; do install -D -m 0644 "$shared/suite/$f" "$SHARE/$f"; done
    for cmd in "${!COMMANDS[@]}"; do
        printf '#!/bin/sh\nexec "%s" "%s" "$@"\n' "$python" "$SHARE/${COMMANDS[$cmd]}" | install -D -m 0755 /dev/stdin "$BIN/$cmd"
    done
    render "$here/suite/htpc-suite.desktop" | install -D -m 0644 /dev/stdin "$HOME/.local/share/applications/htpc-suite.desktop"
    render "$here/suite/htpc-suite.desktop" | sed "s#^Exec=.*#& --hidden#" | install -D -m 0644 /dev/stdin "$AUTOSTART/htpc-suite.desktop"

    if [ "$from_tray" = 0 ]; then
        say "Installing system files (sudo)"
        install_system_files
        system_digest > "$SHARE/system.sha256"
    elif system_digest | cmp -s - "$SHARE/system.sha256"; then
        say "System files are unchanged"
    else
        if [ ! -x "$BIN/htpc-suite-askpass" ] && stale_password_agent; then
            say "Restart the PC to install the changed system files, since the password dialog runs on libraries an upgrade replaced"
            exit "$EXIT_RESTART_FIRST"
        fi
        say "Installing changed system files (asks for your password)"
        local code=0
        if [ -x "$BIN/htpc-suite-askpass" ]; then
            # Sudo exits 1 for a canceled or wrong password as well as a failed step, so the password is checked first
            SUDO_ASKPASS="$BIN/htpc-suite-askpass" sudo -A -v || exit "$EXIT_NO_PASSWORD"
            SUDO_ASKPASS="$BIN/htpc-suite-askpass" sudo -A env HOME="$HOME" USER="$USER" bash "$here/install.sh" --system-files || exit $?
        else
            pkexec env HOME="$HOME" USER="$USER" bash "$here/install.sh" --system-files || code=$?
            # Pkexec exits 126 when the dialog is closed and 127 when it could not ask at all
            case $code in
                0) ;;
                126 | 127) exit "$EXIT_NO_PASSWORD" ;;
                *) exit "$code" ;;
            esac
        fi
        system_digest > "$SHARE/system.sha256"
    fi

    say "Refreshing the parts that are turned on"
    "$BIN/htpc-suite" --refresh-files
    # After the refresh, since it also brings new unit files for parts that are on
    systemctl --user daemon-reload
    restart_changed_units "$units_before"
    helper refresh
    install_azahar_release
    systemctl --user try-restart l3r3-quit.service
    echo "$new" > "$SHARE/.installed"
    # The tray app checks this checkout for suite updates
    local record
    record=$(source_record "$here")
    if [ -n "$record" ]; then echo "$record" > "$SHARE/source.json"; fi

    if [ -n "$sgdb_key" ]; then
        printf '%s\n' "$sgdb_key" | "$BIN/htpc-suite" --save-sgdb-key
        say "Saved the SteamGridDB API key"
    fi
    local failed=0
    if [ -n "$rom_share" ]; then switch_on_rom_share || failed=1; fi
    if [ "$all" = 1 ]; then
        say "Turning on every part"
        suite --all "${confirmed[@]}" || failed=1
    elif [ -n "$enable" ]; then
        say "Turning on $enable"
        suite --enable "$enable" "${confirmed[@]}" || failed=1
    fi
    if [ -n "$disable" ]; then
        say "Turning off $disable"
        suite --disable "$disable" "${confirmed[@]}" || failed=1
    fi
    local provisioned=0
    if [ "$first" = 1 ] && [ -z "$enable$rom_share" ] && [ "$all" = 0 ] && [ -e "$HOME/.config/htpc-suite/provision.toml" ]; then
        say "Setting up from the profile in ~/.config/htpc-suite/provision.toml"
        suite --provision "${confirmed[@]}" || failed=1
        provisioned=1
    fi

    if [ "$kargs" = 1 ]; then
        say "Adding kernel arguments"
        if command -v rpm-ostree >/dev/null; then
            rpm-ostree kargs --append-if-missing=bluetooth.disable_ertm=1 --append-if-missing=pcie_pme=nomsi
            command -v ujust >/dev/null && ujust manage-pcie-power
        elif command -v grubby >/dev/null; then
            sudo grubby --update-kernel=ALL --args="bluetooth.disable_ertm=1 pcie_pme=nomsi pcie_port_pm=off"
        elif command -v update-grub >/dev/null && [ -f /etc/default/grub ]; then
            # Debian and Mint keep the kernel arguments in /etc/default/grub, so each one missing is added there
            local arg
            for arg in bluetooth.disable_ertm=1 pcie_pme=nomsi pcie_port_pm=off; do
                grep -q "^GRUB_CMDLINE_LINUX_DEFAULT=.*$arg" /etc/default/grub ||
                    sudo sed -i "s/^GRUB_CMDLINE_LINUX_DEFAULT=\"\(.*\)\"/GRUB_CMDLINE_LINUX_DEFAULT=\"\1 $arg\"/" /etc/default/grub
            done
            sudo update-grub
        else
            warn "no rpm-ostree, grubby or update-grub here, so add the kernel arguments by hand"
        fi
        warn "kernel arguments take effect after a reboot"
    fi

    if stop_tray_app; then
        say "Restarting the running tray app"
    fi
    if [ -n "${WAYLAND_DISPLAY:-}${DISPLAY:-}" ]; then
        start_tray
    fi
    # After the restarts above, so the tray app and L3 + R3 quit no longer hold an old runtime
    case "$python" in "$RUNTIMES"/*) prune_runtimes "${python%/bin/python3}" ;; esac
    if [ "$failed" = 1 ]; then
        warn "some parts could not be changed, see above"
    elif [ "$first" = 1 ] && [ -z "$enable$rom_share" ] && [ "$all" = 0 ] && [ "$provisioned" = 0 ]; then
        say "Done. Everything starts off, so open HTPC Suite or run $0 --list to choose what to turn on"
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
        suite --reset || die "some parts could not be put back, see above, so nothing was removed. Close any open games and emulators, then run the uninstall again"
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
    restore "$BIN/htpc-emu"
    restore "$BIN/htpc-couch.sh"
    restore "$BIN/htpc-x11-relay"
    restore "$BIN/htpc-steam-app"
    for u in "${USER_UNIT_FILES[@]}"; do restore "$USER_UNITS/$u"; done
    for u in "${SYSTEM_UNITS[@]}"; do restore "/etc/systemd/system/$u" sudo; done
    remove_old_units
    if [ -e "$SHARE/vnc-box-created" ] && command -v distrobox >/dev/null; then
        say "Removing the $VNC_BOX distrobox the suite created"
        distrobox rm --force "$VNC_BOX" >/dev/null 2>&1 || warn "could not remove the $VNC_BOX distrobox"
    fi
    for c in "${!COMMANDS[@]}"; do rm -f "$BIN/$c"; done
    rm -f "$AUTOSTART/htpc-suite.desktop" "$HOME/.local/share/applications/htpc-suite.desktop"
    # Copies the save and settings backups to Documents before the suite folder is removed
    kept="$(xdg-user-dir DOCUMENTS 2>/dev/null || echo "$HOME/Documents")/HTPC Suite saves $(date '+%F %H%M')"
    for name in save-backups settings-backups; do
        [ -d "$SHARE/$name" ] || continue
        mkdir -p "$kept" && cp -a "$SHARE/$name" "$kept/" ||
            die "couldn't copy $SHARE/$name to $kept, so the suite's folder was left in place"
    done
    [ -d "$kept" ] && say "Your save and settings backups are in $kept"
    rm -rf "$SHARE"
    sudo rm -rf "$HELPER" "$SYS_SHARE" "$POLKIT_RULE"
    sudo systemctl daemon-reload
    systemctl --user daemon-reload
    say "Done. Programs you had before the suite were left installed"
}

mode=install
kargs=0
all=0
enable=""
disable=""
rom_share=""
sgdb_key=""
from_tray=0
first=0
confirmed=()
add() { if [ -n "$1" ]; then echo "$1,$2"; else echo "$2"; fi; }
args=("$@")
while [ $# -gt 0 ]; do
    case "$1" in
        --uninstall) mode=uninstall ;;
        --list) mode=list ;;
        --kargs) kargs=1 ;;
        --confirmed) confirmed=(--confirmed) ;;
        --all) all=1 ;;
        --switchfin) enable=$(add "$enable" switchfin) ;;
        --enable) [ $# -ge 2 ] || die "--enable needs part names"; enable=$(add "$enable" "$2"); shift ;;
        --disable) [ $# -ge 2 ] || die "--disable needs part names"; disable=$(add "$disable" "$2"); shift ;;
        --rom-share) [ $# -ge 2 ] || die "--rom-share needs //SERVER/SHARE"; rom_share=$2; shift ;;
        --sgdb-key) [ $# -ge 2 ] || die "--sgdb-key needs a key"; sgdb_key=$2; shift ;;
        --from-tray) from_tray=1 ;;
        --system-files) mode=system ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
    shift
done
if [ "$mode" = system ]; then
    [ "$(id -u)" -eq 0 ] || die "--system-files is run as root by a tray update"
    install_system_files
    # This step already asked for the password, so it starts the elevator for the rest of the update, which would
    # otherwise ask a second time. The update waits a moment for it, and a slow start only means one more prompt
    if [ -n "${PKEXEC_UID:-${SUDO_UID:-}}" ]; then
        PKEXEC_UID=${PKEXEC_UID:-$SUDO_UID} setsid -f "$HELPER" serve </dev/null >/dev/null 2>&1
        for _ in $(seq 20); do
            [ -S /run/htpc-suite/elevator.sock ] && break
            sleep 0.25
        done
    fi
    exit 0
fi
[ "$(id -u)" -ne 0 ] || die "run this as your normal user, not root"
if [ "$mode" = install ]; then use_own_build "${args[@]}"; fi
if [ "$from_tray" = 1 ]; then trap finish_from_tray EXIT; fi

case "$mode" in
    install) install_suite ;;
    uninstall) uninstall_suite ;;
    list) [ -x "$BIN/htpc-suite" ] || die "the suite is not installed yet so run $0 first"; "$BIN/htpc-suite" --list ;;
esac
