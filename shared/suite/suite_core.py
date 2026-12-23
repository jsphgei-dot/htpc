# Components of the htpc suite and how to switch each one on or off on Linux and Windows
import configparser
import functools
import getpass
import base64
import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import socket
import ssl
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

import add_ons
import restart
from suite_common import (
    CONFIG,
    HOME,
    LOCALAPPDATA,
    NO_WINDOW,
    PAST_SAFE_POINT,
    PROFILE,
    PROGRAM_DATA,
    SHARE,
    WINDOWS,
    download,
    each,
    fetch_json,
    installed_flatpaks,
    read_json,
    read_link,
    which,
    write_json,
)

FILES = SHARE / "files"
OWNED = SHARE / "owned"
# The settings files as the suite placed them last, which a newer suite's settings merge against
SETTINGS_BASE = SHARE / "settings-base"
LEDGER = SHARE / "ledger.json"
HELPER = str(SHARE / "htpc-suite-helper.ps1") if WINDOWS else "/usr/local/libexec/htpc-suite-helper"
BACKUP = ".htpc-suite.bak"
FLATHUB = "https://dl.flathub.org/repo/flathub.flatpakrepo"
# The suite's own Flatpak installation, which the root helper sets up, so the suite never updates, overrides or removes
# a copy the owner installs (TODO.md, Keep the suite separable)
SUITE_FLATPAK = "--installation=htpc-suite"
SUITE_FLATPAK_CONF = Path("/etc/flatpak/installations.d/htpc-suite.conf")
# The folder access each program in it gets, passed by htpc-emu on every launch instead of a lasting override
FLATPAK_ACCESS = SHARE / "flatpak-access"
BIOS_NOTE = "Needs USB wake from sleep (S3) turned on in your PC's firmware settings (BIOS or UEFI)"
# What an older suite placed to hook EmuDeck's launchers, taken away on update
OLD_HOOK_LINE = '[ -f "$HOME/.config/EmuDeck/htpc-couch.sh" ] && . "$HOME/.config/EmuDeck/htpc-couch.sh"  # htpc-suite'
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
ROM_SHARE_LINK = HOME / "Emulation/roms-share"
# The share details without the password, which stays in the root only login file or Windows Credential Manager
SHARE_DETAILS = CONFIG / "rom-share.json"
SETTINGS_BACKUPS = SHARE / "settings-backups"
CONTROLLERS = r"controller|xbox|gamepad|xinput|game pad"
USER_RELOAD = ("systemctl", "--user", "daemon-reload")
# The phone bottom screen's settings, which ds-bottom-screen and the Steam panel read too: turned off for games with
# Use the phone, and the laptop panel kept at full resolution
PHONE_SETTINGS = CONFIG / "phone-screen"
PHONE_OFF = PHONE_SETTINGS / "off"
FULL_PANEL = PHONE_SETTINGS / "full-panel"
# What DS and 3DS games show on the phone: both screens in portrait while this file is there, otherwise the bottom
# screen alone, and each game's own choice over that, as lines of "both NAME" or "bottom NAME" by ROM file name
BOTH_SCREENS = PHONE_SETTINGS / "both-screens"
NO_PAIR_CODE = PHONE_SETTINGS / "no-pair-code"
PHONE_GAMES = PHONE_SETTINGS / "games"
PHONE_CHOICES = ("both", "bottom")
# Moonlight HTPC, the suite's Moonlight for Android, streams both screens upright
MOONLIGHT_HTPC = "github.com/jsphgei-dot/moonlight-htpc/releases"
# Where an older suite kept them, with the switch as a placed file that every update put back
OLD_PHONE_SETTINGS = HOME / ".config/ds-bottom-screen"
# The phone bottom screen streams with the suite's own Sunshine, a patched AppImage from sunshine-htpc that the suite
# unpacks here, with its settings and pairings beside it, so switching the part off or uninstalling removes all of it.
# On Windows it's the fork's zip, unpacked the same way
SUNSHINE_REPO = "jsphgei-dot/sunshine-htpc"
SUNSHINE = SHARE / "sunshine"
SUNSHINE_APP = SUNSHINE / ("app/sunshine.exe" if WINDOWS else "app/AppRun")
SUNSHINE_ASSET = "sunshine-htpc-windows-x64.zip" if WINDOWS else "sunshine-htpc.AppImage"
SUNSHINE_CONFIG = SUNSHINE / "config"
# The releases this suite version installs, as name and tag lines, and the Sunshine release installed
RELEASE_PINS = SHARE / "release-pins"
SUNSHINE_INSTALLED = SUNSHINE / "release"
# Settings that worked on the laptop: KWin's capture (no prompt), H.264 only, no pointer, and the sound sent along, which
# Moonlight HTPC plays only with Play sound on this phone on. ds-phone-screen adds the screen to capture for each game.
# Windows uses Sunshine's own capture, and no tray icon, since the suite starts and stops it (play.py on Windows)
SUNSHINE_SETTINGS = (
    ("system_tray = disabled\n" if WINDOWS else "capture = kwin\n")
    + """stream_audio = enabled
capture_cursor = disabled
hevc_mode = 1
av1_mode = 1
"""
)
# Sunshine's own page, where pairing happens, and the sign in the suite makes for it so nobody has to set one up
SUNSHINE_WEB = "https://localhost:47990"
SUNSHINE_LOGIN = SUNSHINE / "config/web-login.json"
# How long pairing waits for Sunshine to start, and for Moonlight to ask
PAIR_START_WAIT = 20
PAIR_ASK_WAIT = 30
# How long Sunshine stays on for its page when no game runs
SUNSHINE_PAGE_MINUTES = 30
# How long the pairing QR code shown over a game waits for a phone to scan it
PAIR_CODE_WAIT = 180
# Where the Flatpak Sunshine the phone may already be paired with keeps its pairings
FLATPAK_SUNSHINE = HOME / ".var/app/dev.lizardbyte.app.Sunshine/config/sunshine"
# What an older suite placed for the phone bottom screen over VNC, taken away on update
OLD_VNC_FILES = (
    HOME / ".local/bin/ds-phone-vnc",
    HOME / ".local/bin/ds-phone-tap-relay",
    HOME / ".local/bin/ds-phone-adb",
    HOME / ".config/systemd/user/ds-phone-vnc.service",
    HOME / ".config/ds-bottom-screen/x11vnc.pass",
)
VNC_BOX = "vnc-box"


@dataclass(frozen=True)
class Param:
    name: str
    prompt: str
    secret: bool = False
    required: bool = True
    unless_exists: Path = None
    example: str = ""
    choices: object = None

    def wanted(self):
        return not (self.unless_exists and self.unless_exists.exists())


SHARE_PARAMS = (
    Param("server", "Server name or IP address", example="For example, 192.168.1.20 or mynas", choices=lambda: share_servers()),
    Param("share", "Share name", example="For example, ROMs (the folder name after the server)"),
    Param("username", "User name", example="For example, sam, or PCNAME\\sam for a Windows PC"),
    Param("password", "Password", secret=True, example="The password for that user name"),
)
SGDB_KEY = Param(
    "sgdb_key",
    "SteamGridDB API key (optional, get one at steamgriddb.com/profile/preferences/api)",
    secret=True,
    required=False,
    unless_exists=CONFIG / "steamgriddb.key",
)


WINLOGON = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon"
AUTOLOGIN_PASSWORD = Param(
    "password",
    "Your Windows password",
    secret=True,
    required=False,
    example="The password you sign in with, which for a Microsoft account is that account's password, not your PIN. Leave it "
    "empty if the account has none.",
)


# Settings style files are placed once, judged by ownership and put back straight away when switched off
@dataclass(frozen=True)
class Spec:
    kind: str
    target: str = ""
    files: tuple = ()
    overrides: tuple = ()
    settings: bool = False
    reload: tuple = ()
    params: tuple = ()
    asset: str = ""
    dest: str = ""
    command: str = ""
    stamp: tuple = ()
    # A program's portable mode: the marker file that turns it on ("" when the data folder itself is the marker), the
    # folder next to the exe it then keeps its data in, which the suite links to its own data folder so updates never
    # touch it, and optionally the text the marker holds. A tuple of folders instead links each one to a folder of the
    # same name in the data folder, for programs that keep their data in several folders next to the exe
    portable: tuple = ()
    # Data files a program keeps next to its exe, carried from the old copy to the new one on update and kept in the
    # data folder while the program is off
    keep: tuple = ()
    # The winget package an older suite installed this program as, removed once the suite's own copy is in place if the
    # suite installed it, and never touched if the owner had it first
    legacy_winget: str = ""
    # Where an older suite installed this program, moved from on the next update
    legacy: str = ""
    # Where a release kind finds its latest release (a key of RELEASE_SOURCES) and the program's exe in it
    source: str = "dolphin"
    exe: str = ""
    # The release publishes a .sha256 file beside each download, which the download has to match
    checksum: bool = False


@dataclass(frozen=True)
class Component:
    key: str
    name: str
    description: str
    group: str
    linux: Spec = None
    windows: Spec = None
    note: str = ""
    needs: tuple = ()
    tools: tuple = ()
    # The open program, as a restart.Target, that new files for this part close and start again
    restarts: object = None

    @property
    def spec(self):
        return self.windows if WINDOWS else self.linux

    @property
    def program(self):
        return self.group == "Programs"

    # What the suite window shows under the description
    @property
    def full_note(self):
        own = (
            f"HTPC Suite runs its own copy, so one you install yourself is never updated or removed. Both use the data in ~/.var/app/{self.spec.target}."
            if self.spec and self.spec.kind == "flatpak"
            else ""
        )
        return " ".join(n for n in (self.note, own) if n)

    @property
    def params(self):
        return [p for p in self.spec.params if p.wanted()]


def flatpak(app, *overrides):
    return Spec("flatpak", app, overrides=("--filesystem=~/Emulation",) + overrides)


# Steam drops a game's controller layout when a native Wayland window opens, so these run through XWayland
XWAYLAND = ("--nosocket=wayland", "--socket=x11")


def winget(app):
    return Spec("winget", app)


# The folders a portable RetroArch keeps what it makes and downloads in. Its own folders (assets, autoconfig, info,
# shaders, overlays, database) come with each release instead
RETROARCH_DATA = ("saves", "states", "system", "cores", "config", "playlists", "thumbnails", "remaps", "screenshots", "downloads")


# The suite's own portable copy of an emulator on Windows, from the project's GitHub releases, kept apart from any copy
# the owner installs and replacing the winget copy older suites installed (TODO.md, Keep the suite separable)
def own_copy(key, repo, asset, portable, exe="", legacy_winget="", source="github", keep=(), checksum=False):
    return Spec(
        "release",
        repo,
        source=source,
        asset=asset,
        dest=f"{{share}}/programs/{key}",
        portable=portable,
        exe=exe,
        keep=keep,
        legacy_winget=legacy_winget,
        checksum=checksum,
    )


DOLPHIN = ".var/app/org.DolphinEmu.dolphin-emu/config/dolphin-emu"
RETROARCH = ".var/app/org.libretro.RetroArch/config/retroarch"
# Couch settings go in each emulator's own profile, so they never change the configs the owner uses on the desktop.
# Saves, BIOS and cores stay in the shared folders the settings name
DOLPHIN_PROFILE = PROFILE.format("org.DolphinEmu.dolphin-emu") + "/dolphin-emu"
# Dolphin reads its settings for one game from its data folder, not from the profile
DOLPHIN_GAMES = ".var/app/org.DolphinEmu.dolphin-emu/data/dolphin-emu/GameSettings"
RETROARCH_PROFILE = PROFILE.format("org.libretro.RetroArch") + "/retroarch"
CEMU_PROFILE = PROFILE.format("info.cemu.Cemu") + "/Cemu"
# The folders the emulator settings name, which EmuDeck made before the suite did
EMULATION_FOLDERS = ("roms", "bios", "saves/retroarch/saves", "saves/retroarch/states", "saves/melonds/saves", "saves/melonds/states", "storage")
LINUX_CORES = "https://buildbot.libretro.com/nightly/linux/x86_64/latest/{}.so.zip"
SETTINGS_FILES = (
    ("Dolphin.ini", f"{DOLPHIN_PROFILE}/Dolphin.ini", 0o644),
    ("GCPadNew.ini", f"{DOLPHIN_PROFILE}/GCPadNew.ini", 0o644),
    ("Hotkeys.ini", f"{DOLPHIN_PROFILE}/Hotkeys.ini", 0o644),
    ("WiimoteNew.ini", f"{DOLPHIN_PROFILE}/WiimoteNew.ini", 0o644),
    # Wii games played with the Wii Remote on its side name these profiles in a file for each game
    ("htpc-sideways-1.ini", f"{DOLPHIN_PROFILE}/Profiles/Wiimote/htpc-sideways-1.ini", 0o644),
    ("htpc-sideways-2.ini", f"{DOLPHIN_PROFILE}/Profiles/Wiimote/htpc-sideways-2.ini", 0o644),
    ("RK5.ini", f"{DOLPHIN_GAMES}/RK5.ini", 0o644),
    ("melonDS.toml", f"{PROFILE.format('net.kuribo64.melonDS')}/melonDS/melonDS.toml", 0o644),
    ("PCSX2.ini", f"{PROFILE.format('net.pcsx2.PCSX2')}/PCSX2/inis/PCSX2.ini", 0o600),
    ("qt-config.ini", f"{PROFILE.format('org.azahar_emu.Azahar')}/azahar-emu/qt-config.ini", 0o644),
    ("settings.xml", f"{CEMU_PROFILE}/settings.xml", 0o644),
    ("controller0.xml", f"{CEMU_PROFILE}/controllerProfiles/controller0.xml", 0o644),
    # Full screen with the bezels on the black bars, tuned by hand on the laptop past EmuDeck's own setup
    ("retroarch.cfg", f"{RETROARCH_PROFILE}/retroarch.cfg", 0o644),
    ("retroarch-snes.cfg", f"{RETROARCH_PROFILE}/config/Snes9x/snes.cfg", 0o644),
    ("retroarch-snesna.cfg", f"{RETROARCH_PROFILE}/config/Snes9x/snesna.cfg", 0o644),
    ("retroarch-nes.cfg", f"{RETROARCH_PROFILE}/config/Mesen/nes.cfg", 0o644),
    ("retroarch-gba.cfg", f"{RETROARCH_PROFILE}/config/mGBA/gba.cfg", 0o644),
    ("retroarch-gb.cfg", f"{RETROARCH_PROFILE}/config/mGBA/gb.cfg", 0o644),
    ("retroarch-gbc.cfg", f"{RETROARCH_PROFILE}/config/mGBA/gbc.cfg", 0o644),
    ("retroarch-n64.cfg", f"{RETROARCH_PROFILE}/config/Mupen64Plus-Next/n64.cfg", 0o644),
    ("Snes9x.opt", f"{RETROARCH_PROFILE}/config/Snes9x/Snes9x.opt", 0o644),
    ("Mesen.opt", f"{RETROARCH_PROFILE}/config/Mesen/Mesen.opt", 0o644),
    ("mGBA.opt", f"{RETROARCH_PROFILE}/config/mGBA/mGBA.opt", 0o644),
    ("mGBA-gb.opt", f"{RETROARCH_PROFILE}/config/mGBA/gb.opt", 0o644),
    ("Mupen64Plus-Next.opt", f"{RETROARCH_PROFILE}/config/Mupen64Plus-Next/Mupen64Plus-Next.opt", 0o644),
    # Core overrides that read the pad through SDL so Steam hides the real controller behind its virtual one
    ("retroarch-core.cfg", f"{RETROARCH_PROFILE}/config/Mesen/Mesen.cfg", 0o644),
    ("retroarch-core.cfg", f"{RETROARCH_PROFILE}/config/Snes9x/Snes9x.cfg", 0o644),
    ("retroarch-core.cfg", f"{RETROARCH_PROFILE}/config/Mupen64Plus-Next/Mupen64Plus-Next.cfg", 0o644),
    ("retroarch-core.cfg", f"{RETROARCH_PROFILE}/config/mGBA/mGBA.cfg", 0o644),
    (None, "Applications/pcsx2-Qt.AppImage", 0o755),
    (None, "Applications/azahar.AppImage", 0o755),
    (None, "Applications/Cemu.AppImage", 0o755),
)
# Where an older suite placed each settings file, in the configs the owner uses. Azahar and Cemu read ~/.config itself
HOST_CONFIG = (PROFILE.format("org.azahar_emu.Azahar"), PROFILE.format("info.cemu.Cemu"))
OLD_SETTINGS = {
    rel: next((rel.replace(p, ".config") for p in HOST_CONFIG if rel.startswith(p)), rel.replace("/htpc/config/", "/config/"))
    for _, rel, _ in SETTINGS_FILES
    if "/htpc/config/" in rel
}
# The program each settings file belongs to, since a running emulator writes its settings back over a merge, and
# every other one is RetroArch's
SETTINGS_EMULATOR = {
    "Dolphin.ini": "dolphin-emu",
    "GCPadNew.ini": "dolphin-emu",
    "Hotkeys.ini": "dolphin-emu",
    "WiimoteNew.ini": "dolphin-emu",
    "htpc-sideways-1.ini": "dolphin-emu",
    "htpc-sideways-2.ini": "dolphin-emu",
    "RK5.ini": "dolphin-emu",
    "melonDS.toml": "melonds",
    "PCSX2.ini": "pcsx2",
    "qt-config.ini": "azahar",
    "settings.xml": "cemu",
    "controller0.xml": "cemu",
}

# Per user values that keep Game Bar and game capture from taking the Xbox button and Win+G
# Windows still opens the Game Bar links on the Xbox button with Game Bar uninstalled, so they go to systray.exe, which quits at once
NO_OP = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "systray.exe")
GAME_BAR_VALUES = (
    (r"Software\Microsoft\GameBar", "UseNexusForGameBarEnabled", 0),
    (r"Software\Microsoft\GameBar", "ShowStartupPanel", 0),
    (r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled", 0),
    (r"System\GameConfigStore", "GameDVR_Enabled", 0),
    *(
        (path, name, value)
        for link in ("ms-gamingoverlay", "ms-gamebar")
        for path, name, value in (
            (rf"Software\Classes\{link}", "URL Protocol", ""),
            (rf"Software\Classes\{link}\shell\open\command", "", f'"{NO_OP}"'),
        )
    ),
)
# Plasma power settings on mains power that keep the TV from dimming and going dark when no keyboard or mouse is touched
SCREEN_ON_VALUES = (
    ("powerdevilrc", ("AC", "Display"), "DimDisplayWhenIdle", "false"),
    ("powerdevilrc", ("AC", "Display"), "TurnOffDisplayWhenIdle", "false"),
)

COMPONENTS = [
    Component(
        "steam",
        "Steam",
        "Big Picture mode is where you use the suite from the couch",
        "Programs",
        Spec("steam"),
        winget("Valve.Steam"),
        note=""
        if WINDOWS
        else "Comes with Bazzite. Fedora gets it from RPM Fusion. "
        "Flatpak Steam can't see emulators outside its sandbox, so your controller layouts don't reach them. "
        "Update replaces it with native Steam and moves your games and account over.",
        tools=(("/usr/lib/udev/rules.d/60-steam-input.rules", "steam-devices"),),
    ),
    Component(
        "sunshine",
        "Sunshine",
        "The suite's own build of the game streaming host, which streams the bottom screen to the phone",
        "Programs",
        Spec("sunshine"),
        Spec("sunshine"),
        note="Kept apart from any Sunshine you have yourself. Turning it off also turns off Phone bottom screen.",
    ),
    Component(
        "switchfin",
        "Switchfin",
        "Jellyfin client built for controllers",
        "Programs",
        Spec("flatpak", "fun.dragonfly.switchfin"),
        # The suite's own copy of the program. Switchfin has no portable mode and always keeps its settings in
        # %LOCALAPPDATA%\Switchfin, so that one folder is the one thing it can't keep apart (TODO.md)
        own_copy(
            "switchfin", "dragonflylee/switchfin", r"Switchfin-windows-x64\.zip", (), exe="Switchfin.exe", legacy_winget="dragonflylee.switchfin"
        ),
        note="On Windows its settings and Jellyfin account are kept in %LOCALAPPDATA%\\Switchfin, which a Switchfin you install "
        "yourself shares, since Switchfin has no portable mode."
        if WINDOWS
        else "",
    ),
    Component(
        "retroarch",
        "RetroArch",
        "NES, SNES, N64 and Game Boy Advance cores",
        "Programs",
        flatpak("org.libretro.RetroArch", *XWAYLAND),
        # RetroArch uses the retroarch.cfg next to its exe, or one in %APPDATA% when that is missing, so the suite's copy
        # always keeps its own cfg there and links the folders it fills to the suite's data folder
        own_copy(
            "retroarch",
            "libretro/RetroArch",
            "RetroArch.7z",
            ("", RETROARCH_DATA),
            exe="retroarch.exe",
            legacy_winget="Libretro.RetroArch",
            source="retroarch",
            keep=("retroarch.cfg",),
        ),
    ),
    # winget only has Dolphin 5.0 from 2016 and its download is gone, so Windows takes Dolphin's own releases
    Component(
        "dolphin",
        "Dolphin",
        "GameCube and Wii",
        "Programs",
        flatpak("org.DolphinEmu.dolphin-emu"),
        # The suite's own portable Dolphin, so it never shares settings or saves with a Dolphin the owner runs
        Spec(
            "release",
            "https://dolphin-emu.org/update/latest/beta/",
            asset="Windows x64",
            dest="{share}/programs/dolphin",
            portable=("portable.txt", "User"),
            legacy="{localappdata}/Programs/Dolphin-x64",
        ),
    ),
    Component(
        "melonds",
        "melonDS",
        "Nintendo DS",
        "Programs",
        flatpak("net.kuribo64.melonDS", *XWAYLAND),
        # The patched build (melonds-htpc), which takes the phone's microphone. It's portable, and a portable folder next
        # to the exe holds all of its data
        own_copy(
            "melonds",
            "jsphgei-dot/melonds-htpc",
            "melonds-htpc-windows-x64.zip",
            ("", "portable"),
            exe="melonDS.exe",
            legacy_winget="melonDS.melonDS",
            source="pinned",
        ),
    ),
    Component(
        "azahar",
        "Azahar",
        "Nintendo 3DS",
        "Programs",
        flatpak("org.azahar_emu.Azahar", "--filesystem=xdg-config/azahar-emu", "--filesystem=xdg-data/azahar-emu", *XWAYLAND),
        # A user folder next to the exe holds all of its data
        own_copy(
            "azahar",
            "jsphgei-dot/azahar-htpc",
            "azahar-htpc-windows-x64.zip",
            ("", "user"),
            exe="azahar.exe",
            legacy_winget="AzaharEmu.Azahar",
            source="pinned",
        ),
    ),
    Component(
        "pcsx2",
        "PCSX2",
        "PlayStation 2",
        "Programs",
        flatpak("net.pcsx2.PCSX2", "--nofilesystem=xdg-config/PCSX2", *XWAYLAND),
        # portable.txt turns portable mode on and names the folder next to the exe that holds all of its data
        own_copy(
            "pcsx2",
            "PCSX2/pcsx2",
            r"pcsx2-v[\w.]+-windows-x64-Qt\.7z",
            ("portable.txt", "data", "data"),
            exe="pcsx2-qt.exe",
            legacy_winget="PCSX2Team.PCSX2",
        ),
    ),
    Component(
        "cemu",
        "Cemu",
        "Wii U",
        "Programs",
        flatpak("info.cemu.Cemu", "--filesystem=xdg-config/Cemu", "--filesystem=xdg-data/Cemu", "--filesystem=xdg-cache/Cemu", *XWAYLAND),
        # The patched build (cemu-htpc), which takes the phone's microphone for the GamePad. A portable folder next to the
        # exe holds all of its data
        own_copy(
            "cemu",
            "jsphgei-dot/cemu-htpc",
            "cemu-htpc-windows-x64.zip",
            ("", "portable"),
            exe="Cemu.exe",
            legacy_winget="Cemu.Cemu",
            source="pinned",
        ),
    ),
    Component(
        "vigembus",
        "Virtual test controller",
        "A virtual Xbox 360 pad for automated controller tests through Steam Input (steam_input_check.py pad)",
        "Programs",
        None,
        Spec("test-controller", "ViGEm.ViGEmBus"),
        note="Windows only. Installs the ViGEmBus driver, which asks for administrator rights and may want a restart. The "
        "virtual pad only exists while a test runs, so games never see it otherwise.",
    ),
    Component(
        "rom-share",
        "Shared ROM folder",
        "Connects a network folder of game files (ROMs) at ~/Emulation/roms-share whenever it's used",
        "Games",
        Spec("rom-share-mount", params=SHARE_PARAMS),
        Spec("rom-share-link", params=SHARE_PARAMS),
        note="Asks for the server, share name, user name and password" + (", and needs Developer Mode for the folder link" if WINDOWS else ""),
        tools=(("mount.cifs", "cifs-utils"),),
    ),
    Component(
        "rom-links",
        "ROM library links",
        "Links games on the shared folder into the ~/Emulation/roms folders every 15 minutes",
        "Games",
        Spec("user-unit", "rom-links.timer"),
        Spec("user-task", "HTPC ROM links", command='"{pythonw}" "{share}/rom_links.py"'),
        note="Rules live in ~/.config/htpc-suite/rom-links.toml" + (" and links need Developer Mode" if WINDOWS else ""),
    ),
    Component(
        "steam-games",
        "Steam game shortcuts",
        "Adds every linked game to Steam with pinned titles and art",
        "Games",
        Spec("steam-games", params=(SGDB_KEY,)),
        Spec("steam-games", params=(SGDB_KEY,)),
        note="Closes Steam while it adds the shortcuts. Downloading art needs a free SteamGridDB API key.",
    ),
    Component(
        "rom-stream",
        "Game streaming cache",
        "Starts a game from the shared folder right away and copies it to this PC while "
        "you play, so it then runs from disk and a dropped network doesn't stop it. Recent games stay copied up to the cache limit.",
        "Games",
        Spec("rom-stream", "htpc-stream.service"),
        Spec("rom-stream-windows", "HTPC game streaming"),
        note=(
            "Installs WinFsp, a free file system driver, which asks for administrator permission. "
            "Games you kept with Keep games on this PC move into the cache. "
            if WINDOWS
            else ""
        )
        + "Games link through ~/Emulation/roms-stream, and a game is copied only when you actually play it, "
        "never when an emulator lists your games. Close any running games before you turn it on or off.",
        tools=(("fusermount3", "fuse3"),),
    ),
    Component(
        "save-sync",
        "Save sync",
        "Keeps game saves the same on every PC through a Saves folder in the shared folder",
        "Games",
        Spec("save-sync"),
        Spec("save-sync"),
        note="Works like Steam Cloud. Saves sync before and after each game and play from this PC, so a dropped network never "
        "stops a game. When two PCs both change a save, HTPC Suite asks which one to keep. Save states stay on each PC.",
    ),
    Component(
        "emulator-settings",
        "Emulator settings",
        "Controller, display and path settings for the six emulators",
        "Games",
        Spec("user-files", files=SETTINGS_FILES, settings=True),
        Spec("emulator-settings"),
        note=(
            "Sets Steam Input controllers as players 1 to 4 (1 and 2 on PS2), full screen and no first-run prompts. Only "
            "those settings change, and turning it off restores what they were."
            if WINDOWS
            else "Couch games get their own settings in each emulator's ~/.var/app/<app>/htpc folder, so the settings you use on "
            "the desktop never change, and a setting changed on the desktop doesn't reach the couch. Turning it off deletes those folders. Moves EmuDeck AppImages of PCSX2, Azahar and Cemu aside so "
            "their flatpaks run"
        ),
    ),
    Component(
        "window-rules",
        "Emulator window rules",
        "Puts games full screen on the TV, and DS, 3DS and GamePad bottom screens on the laptop panel",
        "Games",
        Spec("kwin-rules", ".config/kwinrulesrc", asset="htpc-window-rules.kwinrules"),
        note="KDE Plasma only. Expects the laptop panel to the right of the TV, starting at 1920,0.",
    ),
    Component(
        "motion",
        "Motion controls",
        "Passes the gyro of a Switch Pro, Joy-Con, DualShock 4 or DualSense pad to Azahar and Cemu",
        "Games",
        Spec(
            "motion", "htpc-motion.service", files=(("htpc-motion.service", ".config/systemd/user/htpc-motion.service", 0o644),), reload=USER_RELOAD
        ),
        Spec("motion-windows", "HTPC motion"),
        note=(
            "Downloads SDL, the controller library many emulators use, and runs the suite's motion server whenever you sign in. "
            if WINDOWS
            else "Downloads the evdevhook2 motion server and lets your account read controller motion sensors. "
        )
        + "It pauses while a game shows its bottom screen on a phone, which then sends its own motion. "
        "Controllers that pair as an Xbox controller have no motion, so pair them over Bluetooth in Switch mode.",
    ),
    Component(
        "phone-screen",
        "Phone bottom screen",
        "Shows the DS, 3DS and GamePad bottom screen on a phone with Moonlight (game streaming), touch included",
        "Games",
        Spec(
            "phone-screen",
            files=(
                ("ds-bottom-screen", ".local/bin/ds-bottom-screen", 0o755),
                ("ds-phone-screen", ".local/bin/ds-phone-screen", 0o755),
                ("ds-phone-screen.service", ".config/systemd/user/ds-phone-screen.service", 0o644),
            ),
            reload=USER_RELOAD,
        ),
        Spec("phone-screen-windows"),
        note="Turns on Sunshine under Programs too. In Moonlight HTPC on the phone, add this PC "
        "by its address, pair it with Pair a phone, and turn off Use touchscreen as a trackpad. "
        + (
            "It streams the second screen, where a DS or 3DS game's bottom screen goes. A PC with one screen uses the virtual "
            "screen under Sunshine, or shows that one screen on the phone without it. Show both screens puts both screens of a "
            "DS or 3DS game on the phone, held upright, by default or for chosen games. It needs the virtual screen."
            if WINDOWS
            else "Show both screens puts both screens of a DS or 3DS game on the phone, held upright, by default or for "
            "chosen games. KDE Plasma only. Without the laptop panel beside the TV, it uses a virtual screen from krfb."
        ),
        tools=(("xdotool", "xdotool"), ("krfb-virtualmonitor", "krfb"), ("busctl", "systemd")),
    ),
    Component(
        "l3r3-quit",
        "L3 + R3 close",
        "Pressing both sticks closes the focused window",
        "System",
        Spec("user-unit", "l3r3-quit.service"),
        Spec("task", "L3R3 Quit", stamp=("l3r3-quit/l3r3-quit", "{localappdata}/Programs/l3r3-quit/source.sha256")),
        # Alt+F4 on X11 desktops other than KDE
        tools=(("xdotool", "xdotool"),),
    ),
    Component(
        "steam-autostart",
        "Steam Big Picture at sign in",
        "Starts Steam straight into Big Picture",
        "System",
        Spec("user-files", files=(("steam.desktop", ".config/autostart/steam.desktop", 0o644),)),
        Spec("run-key", "Steam"),
    ),
    Component(
        "game-bar-off",
        "Xbox Game Bar off",
        "Leaves the controller's Xbox button to Steam instead of opening Game Bar",
        "System",
        None,
        Spec("registry", files=GAME_BAR_VALUES),
        note='Also stops the "find an app to open ms-gamingoverlay" prompt once Game Bar is uninstalled',
    ),
    Component(
        "remote-play-off",
        "Steam Remote Play off",
        "Games always run on this PC, so Steam never offers to stream them from another PC instead",
        "System",
        Spec("remote-play-off"),
        Spec("remote-play-off"),
        note="Applies to every Steam account here, including ones that sign in later. Steam closes for a moment while it's "
        "changed, and this PC can't be streamed to a phone or Steam Link while it's on",
    ),
    Component(
        "screen-on",
        "Screen stays on",
        "Keeps the TV from dimming or turning off while the controller is the only thing in use",
        "System",
        Spec("kde-config", files=SCREEN_ON_VALUES, reload=("systemctl", "--user", "restart", "plasma-powerdevil.service")),
        Spec("screen-timeout"),
        note="Applies while the laptop is plugged in",
    ),
    Component(
        "power-saving",
        "Set power state",
        "Sets this PC's power state all the time, or one each for gaming, watching and idle",
        "System",
        Spec("power-saving"),
        Spec("power-saving"),
        note="Follows what Steam is running while the HTPC Suite tray app is open. Watching means Switchfin "
        "or any app marked Media in Choose apps, gaming means the games HTPC Suite added to Steam, plus your other Steam games when you choose, and "
        "idle means neither. Don't change leaves the PC's own state, which also comes back when the part is turned off."
        + (
            " Offers this PC's power plans, or its power modes where Balanced is the only plan."
            if WINDOWS
            else " Offers the profiles of power-profiles-daemon or TuneD's tuned-ppd, which Bazzite and Fedora have."
        ),
    ),
    Component(
        "autologin",
        "Automatic sign in",
        "Signs you in to the desktop at startup",
        "System",
        Spec("autologin", "/etc/plasmalogin.conf"),
        Spec("autologin-windows", WINLOGON, params=(AUTOLOGIN_PASSWORD,)),
        note="Anyone who can turn on this PC gets into your account, so use it only on a PC that stays at home. "
        + (
            "Windows keeps the password as a protected system secret, the way its own automatic sign in does. Works with "
            "local, Microsoft and domain accounts, and turns off Windows Hello only sign in while it's on. Work or school "
            "accounts can't sign in automatically. Hold Shift while Windows starts to sign in as someone else."
            if WINDOWS
            else "Works with the Plasma sign in screen, SDDM and LightDM. GNOME's GDM is new and untested"
        ),
    ),
    Component(
        "developer-mode",
        "Developer Mode",
        "Lets the suite make the shared ROM folder link and ROM library links",
        "System",
        None,
        Spec("developer-mode", r"SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock"),
    ),
    Component(
        "usb-wake",
        "USB wake",
        "Lets USB devices wake this PC from sleep",
        "System",
        Spec("system-unit", "usb-wake.service"),
        note=BIOS_NOTE,
    ),
    Component(
        "controller-wake",
        "Controller wake rule",
        "Lets the wired controller wake this PC from sleep",
        "System",
        Spec("system-file", "/etc/udev/rules.d/99-controller-wakeup.rules"),
        Spec("elevated", CONTROLLERS),
        note=BIOS_NOTE,
    ),
    Component(
        "tailscale-startup",
        "Tailscale at startup",
        "Connects Tailscale whenever this PC starts, so a shared folder reached through it is there for your first game",
        "System",
        Spec("system-unit", "tailscaled.service"),
        note="Optional. Needs Tailscale installed and signed in.",
    ),
]

AVAILABLE = [c for c in COMPONENTS if c.spec]
BY_KEY = {c.key: c for c in AVAILABLE}

# Programs a part needs that the suite keeps its own portable copies of on Windows, by the winget id older suites used.
# Each comes and goes with the part, and a winget copy is never upgraded or removed, since the owner may use it and the
# suite never recorded whether it installed it
OWN_NEEDS = {}
SCRIPTS = [c for c in AVAILABLE if not c.program]
GROUPS = [g for g in ("Programs", "Games", "System") if any(c.group == g for c in AVAILABLE)]


class SuiteError(Exception):
    pass


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **NO_WINDOW, **kw)


def check(cmd, what, ok=(), **kw):
    out = run(cmd, **kw)
    if out.returncode != 0 and out.returncode not in ok:
        lines = (out.stderr or out.stdout).strip().splitlines()
        raise SuiteError(f"{what} failed: {lines[-1] if lines else f'exit {out.returncode}'}")
    return out


def dest_path(rel):
    if rel.startswith("{share}"):
        return Path(rel.replace("{share}", str(SHARE)))
    return Path(rel.replace("{localappdata}", str(LOCALAPPDATA))) if rel.startswith("{") else HOME / rel


def unit_states(units, user=False):
    if not units:
        return {}
    lines = run(["systemctl"] + (["--user"] if user else []) + ["is-enabled", *units]).stdout.splitlines()
    return {u: s.strip() for u, s in zip(units, lines)}


# The kinds check at the same time and every export writes the same file, so one runs at a time
WINGET_EXPORT = threading.Lock()


def installed_winget():
    if not shutil.which("winget"):
        return set()
    out = SHARE / "winget-export.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    with WINGET_EXPORT:
        run(["winget", "export", "-o", str(out), "--accept-source-agreements", "--disable-interactivity"], timeout=120)
        try:
            data = json.loads(out.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return set()
    return {p["PackageIdentifier"] for s in data.get("Sources", []) for p in s.get("Packages", [])}


# On Linux only the suite's own Flatpak installation counts, whatever the owner has installed
def installed_packages():
    return installed_winget() if WINDOWS else installed_flatpaks(SUITE_FLATPAK)


# winget has no machine readable upgrade list, so an id counts when it shows up as a whole word in the table
def upgradable_winget():
    if not shutil.which("winget"):
        return set()
    out = run(["winget", "upgrade", "--source", "winget", "--accept-source-agreements", "--disable-interactivity"], timeout=180).stdout
    return {word for line in out.splitlines() for word in line.split()}


# Each kind answers for its own components and may batch them into one probe
# Kinds that can go out of date also name which of their switched on components are behind and update them
class Kind:
    released = False
    # Its Start menu entry names programs the suite installs, so it is written again whenever they may have moved
    launcher_names_programs = False

    @classmethod
    def states(cls, components):
        return {c.key: cls.state(c) for c in components}

    @staticmethod
    def outdated(components):
        return set()

    # What an action would change about a program or files that were on this PC before HTPC Suite, or None
    @staticmethod
    def change(c, action):
        if action == "disable" and c.program and existed_before(c):
            return f"{c.name} was installed before HTPC Suite. Uninstalling it removes it from this PC for every app that uses it."
        return None


def existed_before(c):
    return read_json(LEDGER).get("before", {}).get(c.key, True)


# What turning off each part of the shared ROM folder setup takes apart
SHARE_SETUP_LOSS = {
    "rom-share": "This disconnects the shared ROM folder and forgets its server and password. ROM library links, Steam game shortcuts and the game streaming cache stop working until you set it up again.",
    "rom-links": "New games on the shared folder stop showing up in the emulator folders, so they won't reach Steam either.",
    "steam-games": "This removes the suite's game shortcuts from Steam, so your shared games no longer show up in your library.",
    "rom-stream": "Games play straight from the shared folder again, so a dropped network stops a game, and copied games are no longer kept.",
}


def existing_change(c, action):
    if action == "disable" and c.key in SHARE_SETUP_LOSS:
        return SHARE_SETUP_LOSS[c.key]
    return KINDS[c.spec.kind].change(c, action)


def all_states(components=None):
    groups = {}
    for c in components or AVAILABLE:
        groups.setdefault(c.spec.kind, []).append(c)
    out = {}
    for states in each(lambda g: timed_check(f"checking {g[0]} parts", lambda: KINDS[g[0]].states(g[1])), groups.items()):
        out.update(states)
    return out


# A check slower than this leaves a line in the parts log, so a slow or stuck start can be traced
SLOW_CHECK = 5


def timed_check(what, work):
    start = time.monotonic()
    try:
        return work()
    finally:
        took = time.monotonic() - start
        if took >= SLOW_CHECK:
            log_part(f"{what}: took {took:.0f} s")


def is_enabled(c):
    return all_states([c])[c.key]


# Records the state a component had before the suite first changed it
def remember(c, before):
    ledger = read_json(LEDGER)
    if c.key not in ledger.setdefault("before", {}):
        ledger["before"][c.key] = before
        write_json(LEDGER, ledger)


# Where every part turned on or off is logged. The unit tests name another file
def parts_log():
    return Path(os.environ.get("HTPC_SUITE_PARTS_LOG") or SHARE / "parts.log")


# Windows appends by seeking to the end and then writing, so lines written at once by two threads can overwrite each other
PARTS_LOG_LOCK = threading.Lock()


def log_part(line):
    try:
        with PARTS_LOG_LOCK, open(parts_log(), "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
    except OSError:
        pass


# Logs a part's change as it starts and how it ended, with who asked for it and never a password
@contextlib.contextmanager
def logged_change(c, enable, params=None):
    what = f"{c.key} {'on' if enable else 'off'}"
    log_part(f"{what}: started from {os.environ.get('HTPC_SUITE_ASKED_BY') or 'a command'}")
    try:
        yield
    except BaseException as e:
        said = str(e)
        for p in c.params:
            if p.secret and (params or {}).get(p.name):
                said = said.replace(params[p.name], "(hidden)")
        log_part(f"{what}: failed, {type(e).__name__}: {' '.join(said.split())}")
        raise
    log_part(f"{what}: done")


def set_state(c, enable, params=None, before=None):
    before = is_enabled(c) if before is None else before
    if before == enable and not (enable and params):
        return
    remember(c, before)
    kind = KINDS[c.spec.kind]
    with logged_change(c, enable, params):
        if enable:
            install_needs(c)
            kind.enable(c, params or {})
        else:
            kind.disable(c)
            remove_own_needs(c)
        if is_enabled(c) != enable:
            raise SuiteError("the change didn't take effect, so try again")


def missing_needs(c, installed=None):
    if not c.needs:
        return []
    # The suite's own copy is what counts, whatever the owner has installed
    own = [app for app in c.needs if app in OWN_NEEDS and not Release.installed(OWN_NEEDS[app])]
    shared = [app for app in c.needs if app not in OWN_NEEDS]
    if not shared:
        return sorted(own)
    missing = sorted(set(shared) - (installed_packages() if installed is None else installed))
    # winget export leaves out a program it can't match to a source ("Installed package is not available from any
    # source: Firefox"), which made a part look behind forever and its update fail. winget list has the last word
    return sorted(own + [app for app in missing if not (WINDOWS and winget_listed(app))])


def winget_listed(app):
    if not shutil.which("winget"):
        return False
    return run(["winget", "list", "--id", app, "-e", "--accept-source-agreements", "--disable-interactivity"]).returncode == 0


# A command on the path or in sbin or a file a package places like udev rules
def has_tool(tool):
    return os.path.exists(tool) if os.path.isabs(tool) else bool(shutil.which(tool) or shutil.which(tool, path="/usr/sbin:/sbin"))


# Distribution packages a Linux part needs, by the command or file each one provides
def missing_tools(c):
    if WINDOWS:
        return []
    return [pkg for tool, pkg in c.tools if not has_tool(tool)]


# Turning everything on leaves out Tailscale at startup on a PC without Tailscale
def every_part():
    return [c.key for c in AVAILABLE if c.key != "tailscale-startup" or shutil.which("tailscale")]


def install_tools(c):
    if missing := missing_tools(c):
        elevate(["packages", *missing])


def install_needs(c):
    for app in missing_needs(c):
        if app in OWN_NEEDS:
            Release.enable(OWN_NEEDS[app], {})
        elif WINDOWS:
            Winget.install(app, app)
        else:
            Flatpak.install(app, app, SUITE_FLATPAK)
    install_tools(c)


# The suite's own copies a part needs go with it, keeping their data like any own copy
def remove_own_needs(c):
    if not WINDOWS:
        own = installed_flatpaks(SUITE_FLATPAK)
        for app in set(c.needs) & own:
            change_suite_flatpak("uninstall", app, f"uninstalling {app}")
        drop_empty_installation()
        return
    for app in c.needs:
        if app in OWN_NEEDS and Release.state(OWN_NEEDS[app]):
            Release.disable(OWN_NEEDS[app])


def _owned():
    try:
        return set(OWNED.read_text().splitlines())
    except OSError:
        return set()


def _save_owned(owned):
    OWNED.parent.mkdir(parents=True, exist_ok=True)
    OWNED.write_text("".join(f"{p}\n" for p in sorted(owned)))


# A folder is moved aside first, since Windows refuses that while a program in it runs and deleting would get halfway
def _remove(path):
    if path.is_dir() and not path.is_symlink():
        old = path.with_name(path.name + ".old")
        shutil.rmtree(old, ignore_errors=True)
        try:
            path.rename(old)
        except OSError:
            raise SuiteError(f"close any program running from {path} and try again, since Windows can't replace a running program")
        shutil.rmtree(old, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


def _copy(src, dest, mode):
    dest.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        shutil.copytree(src, dest)
    else:
        shutil.copyfile(src, dest)
        dest.chmod(mode)


def _same(src, dest):
    if src.is_dir() or not dest.is_file() or dest.is_symlink():
        return False
    return src.read_bytes() == dest.read_bytes()


# Yields staged source and destination pairs where a missing source means the file is only moved aside
def _files(c):
    for name, rel, mode in c.spec.files:
        src = FILES / c.key / name if name else None
        if src is None or src.exists():
            yield src, dest_path(rel), mode


class UserFiles(Kind):
    released = True

    @classmethod
    def change(cls, c, action):
        if action == "enable":
            owned = _owned()
            if any(os.path.lexists(dest) and str(dest) not in owned for _, dest, _ in _files(c)):
                return f"{c.name} replaces files that are already on this PC. Your current files are kept, with {BACKUP} added to their names."
        return super().change(c, action)

    @staticmethod
    def state(c):
        for src, dest, _ in _files(c):
            if src is not None:
                return str(dest) in _owned() or _same(src, dest) if c.spec.settings else os.path.lexists(dest)
        return False

    # Anything already there that the suite does not own is kept as a backup
    @staticmethod
    def place(c, enable):
        if enable and not any(s for s, _, _ in _files(c)):
            raise SuiteError("nothing staged for it so rerun the installer")
        profiles = {HOME / rel.split("/htpc/config/")[0] / "htpc" for _, rel, _ in c.spec.files if "/htpc/config/" in rel}
        if c.spec.settings and not enable and profiles:
            import save_sync

            if save_sync.emulator_running():
                raise SuiteError("an emulator is open and would write its settings back as it closes, so close it and try again")
            kept = SETTINGS_BACKUPS / time.strftime("%Y-%m-%d %H%M%S")
            for profile in profiles:
                if profile.is_dir():
                    shutil.copytree(profile, kept / profile.parent.name, symlinks=True)
        owned = _owned()
        for src, dest, mode in _files(c):
            backup = Path(f"{dest}{BACKUP}")
            if os.path.lexists(dest):
                if str(dest) not in owned and not os.path.lexists(backup):
                    dest.rename(backup)
                else:
                    _remove(dest)
            owned.discard(str(dest))
            if enable and src is not None:
                _copy(src, dest, mode)
                owned.add(str(dest))
            elif not enable and c.spec.settings and os.path.lexists(backup):
                backup.rename(dest)
        _save_owned(owned)
        if c.spec.settings and not enable:
            for profile in profiles:
                shutil.rmtree(profile, ignore_errors=True)
        if c.spec.settings:
            _save_base(c, enable)
            if enable:
                emulation_files()
                apply_bezels()
        if c.spec.reload:
            run(list(c.spec.reload))

    @classmethod
    def enable(cls, c, params):
        cls.place(c, True)

    @classmethod
    def disable(cls, c):
        cls.place(c, False)


def _save_base(c, enable):
    shutil.rmtree(SETTINGS_BASE / c.key, ignore_errors=True)
    if enable and (FILES / c.key).is_dir():
        shutil.copytree(FILES / c.key, SETTINGS_BASE / c.key)


# Makes the Emulation folders and fetches the bezels the RetroArch settings name and the cores the Steam shortcuts load.
# One that is already there is left alone, and a failed download is tried again with the next update
def emulation_files():
    if WINDOWS:
        return
    import emulator_settings as es

    for rel in EMULATION_FOLDERS:
        (HOME / "Emulation" / rel).mkdir(parents=True, exist_ok=True)
    retroarch = HOME / RETROARCH
    overlays = retroarch / "overlays/pegasus"
    overlays.mkdir(parents=True, exist_ok=True)
    try:
        shortcuts = (FILES / "config/steam-games.toml").read_text(encoding="utf-8")
    except OSError:
        shortcuts = ""
    for name in es.BEZEL_FILES:
        if not (overlays / name).exists():
            try:
                es.fetch_bezel(name, overlays, {})
            except (OSError, ValueError) as e:
                print(f"Couldn't fetch the RetroArch bezel {name} ({e}), so it is tried again with the next update", file=sys.stderr)
    for name in sorted(set(re.findall(r"cores/(\w+_libretro)\.so", shortcuts))):
        if (retroarch / "cores" / f"{name}.so").exists():
            continue
        archive = SHARE / "downloads" / f"{name}.so.zip"
        try:
            download(LINUX_CORES.format(name), archive)
            with zipfile.ZipFile(archive) as z:
                z.extract(f"{name}.so", retroarch / "cores")
        except (OSError, KeyError, zipfile.BadZipFile) as e:
            print(f"Couldn't fetch the RetroArch core {name} ({e}), so it is tried again with the next update", file=sys.stderr)
        archive.unlink(missing_ok=True)


# On Linux the settings files already hold the American art, so a hand tuned file is only touched for another choice
def apply_bezels(force=False):
    import bezels

    if WINDOWS:
        import emulator_settings

        emulator_settings.apply_bezels()
        return
    part = BY_KEY.get("emulator-settings")
    prefs = bezels.read_prefs()
    if part is None or not UserFiles.state(part) or (bezels.is_default(prefs) and not force):
        return
    for key in bezels.ART:
        for path in bezels.overrides(HOME / RETROARCH_PROFILE / "config" / key[0], key[1]):
            bezels.write_keys(path, bezels.wanted(key, prefs, f"~/{RETROARCH}/overlays/pegasus"))


# Saves the bezel choice from the suite window and applies it for the next game
def set_bezels(on, region):
    import bezels

    with bezels.LOCK:
        try:
            bezels.save_prefs(on, region)
            apply_bezels(force=True)
        except OSError as e:
            raise SuiteError(f"changing the bezels failed ({e})")


def file_components():
    return [c for c in SCRIPTS if c.spec.files and issubclass(KINDS[c.spec.kind], UserFiles)]


# A part set up by hand with links, like one run from its own checkout, is left as it is
def linked(c, owned=None):
    owned = _owned() if owned is None else owned
    return any(os.path.islink(dest_path(rel)) and str(dest_path(rel)) not in owned for _, rel, _ in c.spec.files)


def _same_tree(src, dest):
    if not src.is_dir():
        return _same(src, dest)
    if not dest.is_dir() or dest.is_symlink():
        return False
    mine = sorted(p.relative_to(src) for p in src.rglob("*"))
    if mine != sorted(p.relative_to(dest) for p in dest.rglob("*")):
        return False
    return all(_same(src / rel, dest / rel) for rel in mine if (src / rel).is_file())


# The open programs a part's new files change
def file_targets(c):
    return [c.restarts] if c.restarts else []


def refresh_user_files():
    moved = [a for a in add_ons.ADD_ONS if a.before_refresh()]
    owned = _owned()
    for c in file_components():
        if c.spec.settings:
            continue
        on = UserFiles.state(c) and not linked(c, owned)
        # A file a newer suite added to a part that is already on gets placed too
        files = [
            (src, dest, mode)
            for src, dest, mode in _files(c)
            if src is not None and (str(dest) in owned or _same(src, dest) or on and not os.path.lexists(dest))
        ]
        # Only what changed is replaced, since Windows can't replace the files of an open program that has no reason to
        # close (BUG-32)
        changed = [(src, dest, mode) for src, dest, mode in files if not _same_tree(src, dest)]
        with restart.restarting(file_targets(c) if changed else []):
            for src, dest, mode in changed:
                _remove(dest)
                _copy(src, dest, mode)
        owned.update(str(dest) for _, dest, _ in files)
    _save_owned(owned)
    # The Start menu entries and Steam shortcuts follow a part to its new place
    parts = [BY_KEY[key] for a in moved for key in a.parts if key in BY_KEY]
    parts = [c for c in parts if KINDS[c.spec.kind].state(c)]
    if parts:
        for c in parts:
            if KINDS[c.spec.kind].launcher_names_programs:
                KINDS[c.spec.kind].add_launcher(c)
        for problem in repoint_steam():
            print(f"Couldn't update {problem}")


# Moves the settings an older suite placed in the owner's configs into the suite's profiles, keeping what was changed
# in them since, and gives the owner's configs back what they had before. A file the suite made where there was none
# stays as it is, since it may be what the owner's desktop runs on now. Each file waits while its emulator runs
def move_settings(owned):
    import save_sync

    if WINDOWS:
        return owned
    for src_name, rel, mode in SETTINGS_FILES:
        old = HOME / OLD_SETTINGS.get(rel, rel)
        if old == HOME / rel or str(old) not in owned or save_sync.emulator_running((SETTINGS_EMULATOR.get(src_name, "retroarch"),)):
            continue
        new = HOME / rel
        if old.is_file() and not new.exists():
            _copy(old, new, mode)
        owned.add(str(new))
        backup = Path(f"{old}{BACKUP}")
        if os.path.lexists(backup):
            _remove(old)
            backup.rename(old)
        owned.discard(str(old))
        _save_owned(owned)
    return owned


# Brings a newer suite's settings into settings files that are on, keeping whatever people changed since
def refresh_settings():
    import save_sync
    import settings_merge

    owned = move_settings(_owned())
    if any(c.spec.settings and UserFiles.state(c) for c in file_components()):
        emulation_files()
    for c in file_components():
        if not c.spec.settings:
            continue
        on = UserFiles.state(c)
        for src, dest, mode in _files(c):
            running = src is not None and save_sync.emulator_running((SETTINGS_EMULATOR.get(src.name, "retroarch"),))
            if src is not None and str(dest) not in owned and on and not running:
                # A file a newer suite added to a part that is on replaces what was there, which is kept as a backup
                backup = Path(f"{dest}{BACKUP}")
                if os.path.lexists(dest) and not os.path.lexists(backup):
                    dest.rename(backup)
                _remove(dest)
                _copy(src, dest, mode)
                owned.add(str(dest))
                _save_owned(owned)
                (SETTINGS_BASE / c.key).mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, SETTINGS_BASE / c.key / src.name)
                continue
            if src is None or str(dest) not in owned:
                continue
            base = SETTINGS_BASE / c.key / src.name
            if not dest.exists():
                _copy(src, dest, mode)
            elif not base.exists():
                # Nothing to merge against, so only a file still as the suite placed it counts as the suite's
                if not _same(src, dest):
                    continue
            elif _same(src, base):
                continue
            elif running:
                print(f"{src.name} gets this update's settings once its emulator is closed", file=sys.stderr)
                continue
            else:
                try:
                    merged = settings_merge.merge(
                        src.name, base.read_text(encoding="utf-8-sig"), src.read_text(encoding="utf-8-sig"), dest.read_text(encoding="utf-8-sig")
                    )
                except (ValueError, SyntaxError) as e:
                    print(f"Couldn't bring this update's settings into {dest}: {e}", file=sys.stderr)
                    continue
                dest.write_text(merged, encoding="utf-8")
            base.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, base)
    if not WINDOWS:
        apply_bezels()
    for c in AVAILABLE:
        if c.spec.kind == "kwin-rules":
            KwinRules.refresh(c)


# Adds the menu entries and Start menu shortcuts that programs which are on are missing, so a suite update repairs them
def place_launchers():
    for c in AVAILABLE:
        kind = KINDS[c.spec.kind]
        if not hasattr(kind, "launcher"):
            continue
        if (kind.launcher_names_programs or not kind.launcher(c).exists()) and kind.state(c):
            try:
                kind.add_launcher(c)
            except (SuiteError, OSError) as e:
                print(f"Couldn't add {c.name} to the app menu: {e}", file=sys.stderr)


def release_user_files():
    owned = _owned()
    for c in file_components():
        for _, rel, _ in c.spec.files:
            dest = dest_path(rel)
            backup = Path(f"{dest}{BACKUP}")
            if str(dest) in owned:
                _remove(dest)
            if os.path.lexists(backup) and not os.path.lexists(dest):
                backup.rename(dest)
    OWNED.unlink(missing_ok=True)


class Package(Kind):
    @staticmethod
    def states(components):
        installed = installed_packages()
        return {c.key: c.spec.target in installed for c in components}


# The apps in the suite's own installation with an update. Updates of the owner's copies are theirs to take
def flatpak_updates():
    if not shutil.which("flatpak"):
        return set()
    return set(run(["flatpak", "remote-ls", SUITE_FLATPAK, "--updates", "--app", "--columns=application"]).stdout.split())


def access_file(spec):
    return FLATPAK_ACCESS / spec.target


def access_text(spec):
    return "".join(f"{flag}\n" for flag in spec.overrides)


def access_current(spec):
    try:
        return access_file(spec).read_text() == access_text(spec)
    except OSError:
        return False


def write_access(spec):
    FLATPAK_ACCESS.mkdir(parents=True, exist_ok=True)
    access_file(spec).write_text(access_text(spec))


# Programs an older suite installed into the user installation before it had its own. Worked out once, before any part
# is switched on with this suite, so a copy the owner installs later is never taken for one
def legacy_flatpaks():
    ledger = read_json(LEDGER)
    if "flatpak-legacy" not in ledger:
        user = installed_flatpaks("--user")
        before = ledger.get("before", {})
        ledger["flatpak-legacy"] = sorted(
            c.key for c in AVAILABLE if c.spec.kind == "flatpak" and before.get(c.key) is False and c.spec.target in user
        )
        write_json(LEDGER, ledger)
    return set(ledger["flatpak-legacy"])


# The user copy an older suite installed goes, with the access it gave it, once the suite's own copy is in place. Its
# data in ~/.var/app stays, since both copies use that folder
def release_legacy(c):
    ledger = read_json(LEDGER)
    if c.key not in ledger.get("flatpak-legacy", []):
        return
    run(["flatpak", "uninstall", "--user", "-y", "--noninteractive", *flatpak_copies(c.spec.target, "--user")])
    run(["flatpak", "override", "--user", "--reset", c.spec.target])
    ledger["flatpak-legacy"].remove(c.key)
    write_json(LEDGER, ledger)


AZAHAR_APP = "org.azahar_emu.Azahar"
AZAHAR_RELEASES = "https://github.com/jsphgei-dot/azahar-htpc/releases/download"
AZAHAR_INSTALLED = SHARE / "azahar-release"


# Installs the pinned patched Azahar next to the suite's Flathub copy. The root helper checks its signature
def install_patched_azahar():
    if WINDOWS or AZAHAR_APP not in installed_flatpaks(SUITE_FLATPAK):
        return
    tag = release_pin("azahar")
    patched = run(["flatpak", "info", SUITE_FLATPAK, AZAHAR_APP, "master"]).returncode == 0
    if not tag or patched and _read_text(AZAHAR_INSTALLED).strip() == tag:
        return
    print(f"Installing patched Azahar {tag}")
    with tempfile.TemporaryDirectory() as tmp:
        bundle = Path(tmp) / "azahar-htpc.flatpak"
        try:
            for path in (bundle, bundle.with_name(bundle.name + ".sig")):
                download(f"{AZAHAR_RELEASES}/{tag}/{path.name}", path)
            with flatpak_turn():
                elevate(["flatpak-bundle", str(bundle), f"{bundle}.sig"])
        except (SuiteError, OSError) as e:
            print(f"Couldn't install the patched Azahar, so Azahar stays as it is: {e}")
            return
    AZAHAR_INSTALLED.write_text(tag + "\n", encoding="utf-8")


# The release of the patched Azahar on this PC, such as 2127.1.1-htpc8, or "" without one
def azahar_release():
    if WINDOWS:
        return Release.installed(next(c for c in COMPONENTS if c.key == "azahar"))
    return _read_text(AZAHAR_INSTALLED).strip()


FLATPAK_LOCK = SHARE / "flatpak.lock"
# Printed while a program waits for another one and once its turn comes, and read by the window
TURN_WAITING = "Waiting for another program to finish"
TURN_STARTED = "The other program is done, so this one starts now"


# Holds a lock across processes, so only one of them changes the suite's Flatpak installation at a time
@contextlib.contextmanager
def flatpak_turn():
    if WINDOWS:
        yield
        return
    import fcntl

    FLATPAK_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with open(FLATPAK_LOCK, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(TURN_WAITING, flush=True)
            fcntl.flock(lock, fcntl.LOCK_EX)
            print(TURN_STARTED, flush=True)
        yield


# Whether a command's output so far ends with it waiting for its turn
def waits_for_turn(output):
    return output.strip().endswith(TURN_WAITING)


def without_turns(output):
    return "\n".join(l for l in output.splitlines() if l not in (TURN_WAITING, TURN_STARTED))


# Every installed copy of an app by its branch, since Flatpak won't uninstall by name while there are two of them
def flatpak_copies(app, scope):
    rows = [line.split() for line in run(["flatpak", "list", scope, "--app", "--columns=application,branch"]).stdout.splitlines()]
    return [f"{app}//{row[1]}" for row in rows if len(row) == 2 and row[0] == app] or [app]


# Updates or uninstalls one app in the suite's installation
def change_suite_flatpak(verb, app, what):
    with flatpak_turn():
        check(["flatpak", verb, SUITE_FLATPAK, "-y", "--noninteractive", *flatpak_copies(app, SUITE_FLATPAK)], what)


# The installation goes with the last program in it, runtimes and all
def drop_empty_installation():
    with flatpak_turn():
        if SUITE_FLATPAK_CONF.exists() and not installed_flatpaks(SUITE_FLATPAK):
            elevate(["disable", "flatpak-installation"])


class Flatpak(Package):
    @staticmethod
    def install(app, name, scope="--user"):
        if scope == SUITE_FLATPAK:
            with flatpak_turn():
                # The root helper adds Flathub to the installation when it makes it
                if not SUITE_FLATPAK_CONF.exists():
                    elevate(["enable", "flatpak-installation"])
                check(["flatpak", "install", scope, "-y", "--noninteractive", "flathub", app], f"installing {name}")
            return
        check(["flatpak", "remote-add", scope, "--if-not-exists", "flathub", FLATHUB], "adding Flathub")
        check(["flatpak", "install", scope, "-y", "--noninteractive", "flathub", app], f"installing {name}")

    # A part counts as on while an older suite's copy is all there is, so the next update gives it its own copy
    @staticmethod
    def states(components):
        own = installed_flatpaks(SUITE_FLATPAK)
        legacy = legacy_flatpaks()
        return {c.key: c.spec.target in own or c.key in legacy for c in components}

    @classmethod
    def enable(cls, c, params):
        s = c.spec
        cls.install(s.target, c.name, SUITE_FLATPAK)
        write_access(s)
        release_legacy(c)
        if s.target == "org.libretro.RetroArch":
            emulation_files()
        if s.target == AZAHAR_APP:
            install_patched_azahar()

    # An installed program counts as behind while it has an update, its access settings changed or it is still an older
    # suite's copy
    @classmethod
    def outdated(cls, components):
        updates, own = flatpak_updates(), installed_flatpaks(SUITE_FLATPAK)
        legacy = legacy_flatpaks()
        return {c.key for c in components if c.key in legacy or c.spec.target in own and (c.spec.target in updates or not access_current(c.spec))}

    # Only the suite's own copy is ever uninstalled, so a copy the owner has stays whatever happens here
    @staticmethod
    def change(c, action):
        return None

    @classmethod
    def update(cls, c):
        if c.spec.target not in installed_flatpaks(SUITE_FLATPAK):
            cls.enable(c, {})
            return
        if c.spec.target in flatpak_updates():
            change_suite_flatpak("update", c.spec.target, f"updating {c.name}")
        write_access(c.spec)

    @staticmethod
    def disable(c):
        if c.spec.target in installed_flatpaks(SUITE_FLATPAK):
            change_suite_flatpak("uninstall", c.spec.target, f"uninstalling {c.name}")
        release_legacy(c)
        access_file(c.spec).unlink(missing_ok=True)
        drop_empty_installation()


class Winget(Package):
    # winget install exits with these when the program is already there and current, which is what was asked for
    ALREADY = {0x8A15002B, 0x8A150061}  # no newer version, already installed
    BUSY = {0x8A150102}  # another installation is in progress
    WAIT = 600

    # Runs a winget change, trying again while Windows is busy with another installation
    @classmethod
    def change(cls, cmd, what, ok=()):
        end = time.monotonic() + cls.WAIT
        waited = False
        while True:
            out = run(cmd)
            # Windows gives the code as an unsigned number and some shells as a negative one
            code = out.returncode & 0xFFFFFFFF
            if code not in cls.BUSY or time.monotonic() >= end:
                break
            if not waited:
                print(TURN_WAITING, flush=True)
                waited = True
            time.sleep(3)
        if waited and code not in cls.BUSY:
            print(TURN_STARTED, flush=True)
        if code and code not in ok:
            lines = (out.stderr or out.stdout).strip().splitlines()
            raise SuiteError(f"{what} failed: {lines[-1] if lines else f'exit {out.returncode}'}")

    @classmethod
    def install(cls, app, name):
        cls.change(
            [
                "winget",
                "install",
                "--id",
                app,
                "-e",
                "--silent",
                "--accept-package-agreements",
                "--accept-source-agreements",
                "--disable-interactivity",
            ],
            f"installing {name}",
            ok=cls.ALREADY,
        )

    @classmethod
    def enable(cls, c, params):
        cls.install(c.spec.target, c.name)

    @staticmethod
    def disable(c):
        Winget.change(["winget", "uninstall", "--id", c.spec.target, "-e", "--silent", "--disable-interactivity"], f"uninstalling {c.name}")

    @staticmethod
    def outdated(components):
        behind = upgradable_winget()
        return {c.key for c in components if c.spec.target in behind}

    @staticmethod
    def update(c):
        Winget.change(
            [
                "winget",
                "upgrade",
                "--id",
                c.spec.target,
                "-e",
                "--silent",
                "--accept-package-agreements",
                "--accept-source-agreements",
                "--disable-interactivity",
            ],
            f"updating {c.name}",
        )


# The Virtual test controller: the ViGEmBus driver through winget, then vgamepad in the suite's own Python, which the
# pad tests drive it with. Updates add vgamepad only where this part is on (install.ps1 checks for the driver), so
# turning it on installs it here. vgamepad's own setup would add an older ViGEmBus driver, so that's skipped
class TestController(Winget):
    @classmethod
    def enable(cls, c, params):
        super().enable(c, params)
        reqs = Path(source()["repo"]) / "shared/requirements-windows-tests.txt"
        pip = [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--require-hashes", "-r", str(reqs)]
        check(pip, "installing vgamepad for the virtual test controller", env={**os.environ, "VGAMEPAD_SKIP_VIGEMBUS_INSTALL": "true"})


def start_menu(name):
    return Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs" / f"{name}.lnk"


def add_to_start_menu(name, target, args=""):
    lnk, exe, args = (str(v).replace("'", "''") for v in (start_menu(name), target, args))
    check(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            f"$l = (New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}'); $l.TargetPath = '{exe}'; $l.Arguments = '{args}'; $l.Save()",
        ],
        f"adding {name} to the Start menu",
    )


# A junction on Windows or a symlink elsewhere. Both are found without following them, so code that deletes a program
# folder never walks into the data a link points at
def _is_link(path):
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1)


def make_link(target, link):
    if WINDOWS:
        import _winapi

        # A junction needs no Developer Mode or admin rights, unlike a symlink
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


# Removes only the link, never what it points at
def _drop_link(path):
    if _is_link(path):
        os.rmdir(path) if WINDOWS else os.unlink(path)
    elif path.is_dir():
        shutil.rmtree(path)


def _clear_program(folder):
    if not folder.is_dir():
        return
    for child in folder.iterdir():
        if _is_link(child):
            _drop_link(child)
    shutil.rmtree(folder, ignore_errors=True)


# Windows' tar exits with an error on a zip entry whose name it can't convert, and Cemu 2.6's zip has one (an Arabic
# translation with invisible marks in its name), so zips unpack with Python. tar stays for the 7z releases
def _unpack(archive, dest, name):
    if archive.suffix.lower() != ".zip":
        tar = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/tar.exe"
        check([str(tar), "-xf", str(archive), "-C", str(dest)], f"unpacking {name}")
        return
    try:
        with zipfile.ZipFile(archive) as z:
            z.extractall(dest)
    except (zipfile.BadZipFile, OSError) as e:
        raise SuiteError(f"unpacking {name} failed: {e}")


# Moves the folder aside first, which fails while a program in it runs, then drops its data links before deleting, so a
# running program never loses its data and the data itself is never deleted with the program
def _remove_program(folder, strict=False):
    if not folder.exists():
        return
    aside = folder.with_name(folder.name + ".remove")
    _clear_program(aside)
    try:
        folder.rename(aside)
    except OSError:
        if strict:
            raise
        return
    _clear_program(aside)


# Dolphin's update feed names each build's downloads by system
def _dolphin_release(c, timeout):
    info = fetch_json(c.spec.target, timeout)
    url = next((a["url"] for a in info.get("artifacts", []) if a.get("system") == c.spec.asset), None)
    return info.get("shortrev"), url


# A GitHub project's latest release, with the download whose file name matches the spec's asset pattern
def _github_release(c, timeout):
    info = fetch_json(f"https://api.github.com/repos/{c.spec.target}/releases/latest", timeout)
    url = next((a["browser_download_url"] for a in info.get("assets", []) if re.fullmatch(c.spec.asset, a.get("name", ""))), None)
    return info.get("tag_name"), url


# RetroArch's GitHub releases carry only source, so the version comes from there and the Windows build from libretro's
# buildbot, where stable builds sit in a folder per version
def _retroarch_release(c, timeout):
    tag = fetch_json(f"https://api.github.com/repos/{c.spec.target}/releases/latest", timeout).get("tag_name", "")
    version = tag.lstrip("v")
    return tag, f"https://buildbot.libretro.com/stable/{version}/windows/x86_64/{c.spec.asset}" if version else None


# The patched build this suite version names, which Release.enable keeps only when the suite's key signed it
def _pinned_release(c, timeout):
    tag = release_pin(c.key)
    return tag, f"https://github.com/{c.spec.target}/releases/download/{tag}/{c.spec.asset}" if tag else None


RELEASE_SOURCES = {"dolphin": _dolphin_release, "github": _github_release, "pinned": _pinned_release, "retroarch": _retroarch_release}


def _merge_missing(source, dest):
    for path in source.rglob("*"):
        target = dest / path.relative_to(source)
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)


# Caches, logs and dumps the program makes again by itself, and the suite's own backups
SEED_SKIP = ("Cache", "cache", "Logs", "logs", "log", "Dump", "dump", "ScreenShots", "shaderCache", "shaders", "*.htpc-suite.bak")


# Copies the data the shared copy of a program had into the suite's copy, never the program itself. ONLY limits it to
# these names, for a shared copy that keeps its data among its program files
def _seed_copy(source, data, only=None):
    if not source or not Path(source).is_dir():
        return
    source = Path(source)
    for entry in source.iterdir():
        if (only is not None and entry.name not in only) or any(Path(entry.name).match(p) for p in SEED_SKIP):
            continue
        if entry.is_dir() and not _is_link(entry):
            shutil.copytree(entry, data / entry.name, ignore=shutil.ignore_patterns(*SEED_SKIP), dirs_exist_ok=True)
        elif entry.is_file():
            shutil.copy2(entry, data / entry.name)


def _seed_dolphin(data):
    import emulator_settings as es

    _seed_copy(es.dolphin_shared_dir(), data, DOLPHIN_DATA)


def _shared_exe(name):
    import steam_games

    return steam_games.find_exe(name, suite=False)


# A portable melonDS keeps its data in a portable folder or among its program files
def _seed_melonds(data):
    exe = _shared_exe("melonDS.exe")
    if exe:
        folder = Path(os.path.realpath(exe)).parent
        portable = folder / "portable"
        _seed_copy(portable if portable.is_dir() else folder, data, MELONDS_DATA)


# What games need. The owner's settings stay with their own copy, so the suite's starts from Azahar's defaults
AZAHAR_DATA = ("cheats", "load", "nand", "play_time", "sdmc", "states", "sysdata")


def _seed_azahar(data):
    import emulator_settings as es

    _seed_copy(es.azahar_ini(shared=True).parent.parent, data, AZAHAR_DATA)


def _seed_pcsx2(data):
    import emulator_settings as es

    source = es.pcsx2_dir(shared=True)
    _seed_copy(source, data, PCSX2_DATA)


def _shared_cemu_dir():
    import emulator_settings as es

    exe = _shared_exe("Cemu.exe")
    return es.cemu_dir(exe) if exe else es.APPDATA / "Cemu"


# An mlc folder the owner moved elsewhere is copied in as the copy's own, which holds the saves and installed games
def _seed_cemu(data):
    import emulator_settings as es

    source = _shared_cemu_dir()
    _seed_copy(source, data, CEMU_DATA)
    try:
        mlc = es.xml_get((source / "settings.xml").read_text(encoding="utf-8-sig", errors="replace"), "mlc_path")
    except OSError:
        mlc = None
    if mlc and Path(mlc).is_dir() and not (data / "mlc01").exists() and not _inside(mlc, source):
        shutil.copytree(mlc, data / "mlc01", ignore=shutil.ignore_patterns(*SEED_SKIP))


def _seed_retroarch(data):
    import emulator_settings as es

    _seed_copy(es.retroarch_dir(shared=True), data, RETROARCH_SEED)


# What each emulator's games need from the owner's copy: saves, system files, keys and cheats. Their settings, controller
# setups and per game options stay with their own copy, so the suite's starts from the emulator's defaults plus its own
# Dolphin keeps cheats in GameSettings, beside any per game options
DOLPHIN_DATA = ("GC", "Wii", "StateSaves", "Load", "ResourcePacks", "GameSettings")
MELONDS_DATA = ("rtc.bin", "wfcsettings.bin")
PCSX2_DATA = ("bios", "memcards", "sstates", "cheats", "patches", "covers", "textures")
CEMU_DATA = ("mlc01", "sdcard", "keys.txt", "otp.bin", "seeprom.bin", "graphicPacks")
# RetroArch's config and remaps folders hold per core and per game options and controller remaps
RETROARCH_SEED = tuple(name for name in RETROARCH_DATA if name not in ("config", "remaps"))


def _fix_retroarch(folder):
    import emulator_settings as es

    es.own_retroarch_dirs(folder / "retroarch.cfg")


def _inside(path, folder):
    path, folder = (os.path.normcase(os.path.realpath(p)) for p in (path, folder))
    try:
        return os.path.commonpath([path, folder]) == folder
    except ValueError:
        return False


# The settings.xml seeded from the owner's Cemu names that Cemu's mlc folder, so the suite's copy kept its saves and
# games there and save sync followed it. It moves to the copy's own mlc folder, filled from the old one if the seed
# didn't bring it. An mlc folder chosen anywhere else is left alone
def _fix_cemu(folder):
    import emulator_settings as es

    data = folder / "portable"
    path = data / "settings.xml"
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8-sig")
    mlc = es.xml_get(text, "mlc_path")
    if not mlc or _inside(mlc, data):
        return
    shared = _shared_cemu_dir()
    owners = [shared]
    if (shared / "settings.xml").is_file():
        theirs = es.xml_get((shared / "settings.xml").read_text(encoding="utf-8-sig", errors="replace"), "mlc_path")
        owners += [theirs] if theirs else []
    if not any(_inside(mlc, o) for o in owners):
        return
    own = data / "mlc01"
    if not own.exists() and Path(mlc).is_dir():
        shutil.copytree(mlc, own, ignore=shutil.ignore_patterns(*SEED_SKIP))
    own.mkdir(parents=True, exist_ok=True)
    path.write_text(es.xml_set(text, "mlc_path", str(own)), encoding="utf-8")


# The settings an older suite copied in from the owner's copy along with its data, by data folder. They go once, so the
# copy starts from the emulator's defaults plus the suite's own settings, and the marker says it's done
SEEDED_SETTINGS = {
    "dolphin": ("Config",),
    "melonds": ("melonDS.toml", "melonDS.ini"),
    "azahar": ("config",),
    "pcsx2": ("inis", "inputprofiles", "gamesettings"),
    "cemu": ("settings.xml", "network_services.xml", "controllerProfiles"),
    "retroarch": ("retroarch.cfg", "config", "remaps"),
}
OWN_SETTINGS = ".htpc-own-settings"


def settings_to_reset(c):
    return c.key in SEEDED_SETTINGS and Release.own(c) and Release.data(c).is_dir() and not (Release.data(c) / OWN_SETTINGS).exists()


# Saves, system files and cheats stay. An mlc folder named for the suite's Cemu stays named, since its games are there
def reset_seeded_settings(c):
    import emulator_settings as es

    data = Release.data(c)
    mlc = None
    if c.key == "cemu":
        try:
            mlc = es.xml_get((data / "settings.xml").read_text(encoding="utf-8-sig", errors="replace"), "mlc_path")
        except OSError:
            pass
    for name in SEEDED_SETTINGS[c.key]:
        path = data / name
        # A folder stays, emptied, since the program's folder may link to it
        if path.is_dir() and not _is_link(path):
            shutil.rmtree(path)
            path.mkdir()
        elif path.exists():
            path.unlink()
    # RetroArch with no retroarch.cfg next to it would read the owner's from %APPDATA%
    for name in c.spec.keep:
        for path in (data / name, Release.folder(c) / name):
            if path.parent.is_dir():
                path.write_text("")
    if mlc and not _inside(mlc, data):
        (data / "settings.xml").write_text(
            f'<?xml version="1.0" encoding="UTF-8"?>\n<content>\n    <mlc_path>{mlc}</mlc_path>\n    <Audio>\n'
            "        <TVDevice>default</TVDevice>\n        <TVVolume>50</TVVolume>\n    </Audio>\n</content>\n",
            encoding="utf-8",
        )
    # What the suite recorded as these files' old values were the owner's, so switching the settings off mustn't bring them back
    record = read_json(es.RECORD)
    stale = [path for path, saved in record.items() if isinstance(saved, dict) and "style" in saved and _inside(path, data)]
    for path in stale:
        del record[path]
    if stale:
        write_json(es.RECORD, record)
    (data / OWN_SETTINGS).write_text("")
    # RetroArch's new cfg names the suite's own save and system folders again
    fix = PORTABLE_FIXES.get(c.key)
    if fix and Release.folder(c).is_dir():
        fix(Release.folder(c))
    print(f"{c.name} starts from its own settings now, with your saves kept")


# Changes a program's own copy needs after every install so it stays apart from the owner's copy, and what switching
# it off takes back out
PORTABLE_FIXES = {"retroarch": _fix_retroarch, "cemu": _fix_cemu}
PORTABLE_CLEANUPS = {}
# Where a program's data was before it got its own, copied in the first time so its saves carry over
PORTABLE_SEEDS = {
    "dolphin": _seed_dolphin,
    "melonds": _seed_melonds,
    "azahar": _seed_azahar,
    "pcsx2": _seed_pcsx2,
    "cemu": _seed_cemu,
    "retroarch": _seed_retroarch,
}


# A program unpacked from its project's own latest release into one folder that keeps its path across updates
# The folder notes which release it holds, and the program keeps its settings outside it
class Release(Kind):
    VERSION = ".htpc-suite-release"

    @staticmethod
    def folder(c):
        return dest_path(c.spec.dest)

    @classmethod
    def installed(cls, c):
        try:
            return (cls.folder(c) / cls.VERSION).read_text().strip()
        except OSError:
            return ""

    # A copy an older suite put in the shared Programs folder, which still counts as on until an update moves it
    @classmethod
    def legacy(cls, c):
        folder = dest_path(c.spec.legacy) if c.spec.legacy else None
        return folder if folder and (folder / cls.VERSION).exists() else None

    # A part counts as on while an older suite's copy is all there is, so the next update gives it its own copy. A
    # winget copy the owner had before the suite is theirs, not the part's
    @classmethod
    def legacy_winget(cls, c, packages):
        return bool(c.spec.legacy_winget) and c.spec.legacy_winget in packages and not existed_before(c)

    @classmethod
    def states(cls, components):
        packages = installed_packages() if any(c.spec.legacy_winget for c in components) else set()
        return {c.key: bool(cls.installed(c) or cls.legacy(c) or cls.legacy_winget(c, packages)) for c in components}

    @classmethod
    def state(cls, c):
        return cls.states([c])[c.key]

    # Switching off the suite's own copy never touches a copy the owner has, so there is nothing to warn about
    @staticmethod
    def change(c, action):
        return None if Release.own(c) else Kind.change(c, action)

    @staticmethod
    def data(c):
        return PROGRAM_DATA / c.key

    # Turns on the program's portable mode and links its data folder to the suite's, copying in the data the shared
    # copy had the first time, so saves carry over and the owner's own copy keeps its files untouched
    # The suite's own copy of a program, kept in the suite's folder apart from any copy the owner has
    @staticmethod
    def own(c):
        return c.spec.dest.startswith("{share}/programs/")

    @classmethod
    def make_portable(cls, c, folder, old=None):
        if not cls.own(c):
            return
        data = cls.data(c)
        if not data.exists():
            data.mkdir(parents=True)
            seed = PORTABLE_SEEDS.get(c.key)
            if seed:
                seed(data)
            (data / OWN_SETTINGS).write_text("")
        elif settings_to_reset(c):
            reset_seeded_settings(c)
        marker, sub, *text = c.spec.portable or ("", ())
        if marker:
            (folder / marker).write_text(text[0] if text else "")
        links = [(folder / sub, data)] if isinstance(sub, str) else [(folder / s, data / s) for s in sub]
        for link, target in links:
            target.mkdir(parents=True, exist_ok=True)
            # A folder the release ships (RetroArch's system files, say) adds what the data folder lacks, never more
            if link.is_dir() and not _is_link(link):
                _merge_missing(link, target)
            if link.exists() or _is_link(link):
                _drop_link(link)
            make_link(target, link)
        for name in c.spec.keep:
            (data / name).parent.mkdir(parents=True, exist_ok=True)
            if old is not None and (old / name).is_file():
                shutil.copy2(old / name, data / name)
            if (data / name).is_file():
                shutil.copy2(data / name, folder / name)
            else:
                # RetroArch with no retroarch.cfg next to it would read the owner's from %APPDATA%
                (folder / name).write_text("")
        fix = PORTABLE_FIXES.get(c.key)
        if fix:
            fix(folder)

    # Files the program changed next to its exe go back to the data folder before the program folder goes
    @classmethod
    def save_kept(cls, c, folder):
        for name in c.spec.keep:
            if (folder / name).is_file():
                (cls.data(c) / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(folder / name, cls.data(c) / name)

    # The latest version and its download, from wherever the project publishes its releases
    @staticmethod
    def latest(c, timeout=30):
        try:
            version, url = RELEASE_SOURCES[c.spec.source](c, timeout)
        except (OSError, ValueError, KeyError) as e:
            raise SuiteError(f"couldn't reach the {c.name} releases ({e}), so check your network and try again")
        if not version or not url:
            raise SuiteError(f"the latest {c.name} release has no {c.spec.asset} download yet, so try again later")
        return version, url

    @classmethod
    def enable(cls, c, params):
        version, url = cls.latest(c)
        work = SHARE / "downloads" / c.key
        shutil.rmtree(work, ignore_errors=True)
        archive = work / url.rsplit("/", 1)[-1]
        try:
            download(url, archive)
            if c.spec.checksum:
                download(url + ".sha256", work / "sha256")
            if c.spec.source == "pinned":
                download(url + ".sig", work / "sig")
        except OSError as e:
            raise SuiteError(f"downloading {c.name} {version} failed ({e})")
        if c.spec.checksum:
            wanted = (work / "sha256").read_text().split()
            (work / "sha256").unlink()
            if not wanted or wanted[0].lower() != _digest(archive):
                shutil.rmtree(work, ignore_errors=True)
                raise SuiteError(f"the {c.name} {version} download didn't match its published checksum, so nothing was changed")
        if c.spec.source == "pinned":
            genuine = signed_build(archive, work / "sig", f"{c.key}-htpc")
            (work / "sig").unlink()
            if not genuine:
                shutil.rmtree(work, ignore_errors=True)
                raise SuiteError(f"the {c.name} {version} download wasn't signed by the suite's key, so nothing was changed")
        _unpack(archive, work, c.name)
        archive.unlink(missing_ok=True)
        # Some projects put the program in one top folder of the archive, others put its files at the top
        entries = list(work.iterdir())
        source = entries[0] if len(entries) == 1 and entries[0].is_dir() else work
        if not (source / cls.exe(c)).exists():
            raise SuiteError(f"the {c.name} download has no {cls.exe(c)}, so try again later")
        folder = cls.folder(c)
        old = folder.with_name(folder.name + ".old")
        _remove_program(old)
        folder.parent.mkdir(parents=True, exist_ok=True)
        legacy = cls.legacy(c)
        if legacy:
            _clear_program(legacy.with_name(legacy.name + ".old"))
        try:
            # Moving the older suite's copy aside first also proves nothing runs from it
            if legacy:
                legacy.rename(legacy.with_name(legacy.name + ".old"))
            if folder.exists():
                try:
                    folder.rename(old)
                except OSError:
                    if legacy:
                        legacy.with_name(legacy.name + ".old").rename(legacy)
                    raise
        except OSError:
            raise SuiteError(f"close {c.name} and try again, since Windows can't move a running program")
        source.rename(folder)
        cls.make_portable(c, folder, old if old.exists() else None)
        (folder / cls.VERSION).write_text(version + "\n")
        _remove_program(old)
        if work.exists():
            shutil.rmtree(work, ignore_errors=True)
        if legacy:
            _remove_program(legacy.with_name(legacy.name + ".old"))
            # The older suite's Start menu entry, which used the plain program name
            start_menu(c.name).unlink(missing_ok=True)
        cls.add_launcher(c)
        cls.release_winget(c)

    # The copy an older suite installed through winget goes once the suite's own copy is in place. A copy the owner had
    # before the suite is theirs and stays
    @classmethod
    def release_winget(cls, c):
        app = c.spec.legacy_winget
        if app and not existed_before(c) and winget_listed(app):
            Winget.change(["winget", "uninstall", "--id", app, "-e", "--silent", "--disable-interactivity"], f"removing the older {c.name}")

    # Named for the suite, so it never replaces or removes a Start menu entry the owner's own copy has
    @staticmethod
    def launcher(c):
        return start_menu(f"{c.name} (HTPC Suite)" if Release.own(c) else c.name)

    @staticmethod
    def exe(c):
        return c.spec.exe or f"{c.name}.exe"

    # A program only a part needs, starts with that part, not from the Start menu
    @classmethod
    def add_launcher(cls, c):
        if c.group != "Needs":
            add_to_start_menu(cls.launcher(c).stem, cls.folder(c) / cls.exe(c))

    # The program goes and its data stays in the suite's data folder, so switching it back on keeps the saves.
    # Uninstalling the suite removes both
    @classmethod
    def disable(cls, c):
        cls.launcher(c).unlink(missing_ok=True)
        if cls.legacy(c):
            start_menu(c.name).unlink(missing_ok=True)
        cls.save_kept(c, cls.folder(c))
        for folder in (cls.folder(c), cls.legacy(c)):
            if folder is None:
                continue
            try:
                _remove_program(folder, strict=True)
            except OSError:
                raise SuiteError(f"close {c.name} and try again, since Windows can't remove a running program")
        cleanup = PORTABLE_CLEANUPS.get(c.key)
        if cleanup:
            cleanup()
        cls.release_winget(c)

    # An unreachable release server only means no update is known right now. A copy still in the older suite's place is
    # behind, so the next update moves it into the suite's own folder
    @classmethod
    def outdated(cls, components):
        behind = set()
        packages = installed_packages() if any(c.spec.legacy_winget for c in components) else set()
        for c in components:
            have = cls.installed(c)
            if not have:
                if cls.legacy(c) or cls.legacy_winget(c, packages):
                    # Moving needs the release too, so it waits while the release server can't be reached
                    try:
                        cls.latest(c, timeout=5)
                        behind.add(c.key)
                    except SuiteError:
                        pass
                continue
            try:
                if cls.latest(c, timeout=5)[0] != have:
                    behind.add(c.key)
            except SuiteError:
                pass
        return behind

    @classmethod
    def update(cls, c):
        cls.enable(c, {})


# Turning the ROM links off also takes out the games an earlier version had installed into Azahar
def remove_titles(c):
    if getattr(c, "key", "") == "rom-links":
        import rom_links

        rom_links.drop_installs(force=True)


class UserUnit(Kind):
    @staticmethod
    def states(components):
        found = unit_states([c.spec.target for c in components], user=True)
        return {c.key: found.get(c.spec.target) == "enabled" for c in components}

    @staticmethod
    def enable(c, params):
        check(["systemctl", "--user", "enable", "--now", c.spec.target], f"enabling {c.name}")

    @staticmethod
    def disable(c):
        check(["systemctl", "--user", "disable", "--now", c.spec.target], f"disabling {c.name}")
        remove_titles(c)


# Runs the root helper through pkexec or sudo on Linux and through a UAC prompt on Windows
ELEVATOR = "/run/htpc-suite/elevator.sock"
ELEVATOR_LOCK = SHARE / "elevator.lock"
# The controller password window sudo opens, with the desktop password dialog through pkexec when it is missing
ASKPASS = HOME / ".local/bin/htpc-suite-askpass"


def as_root(args, note=None):
    if ASKPASS.exists():
        return ["env", f"SUDO_ASKPASS={ASKPASS}", *([f"HTPC_SUITE_ASKPASS_NOTE={note}"] if note else []), "sudo", "-A", *args]
    return ["pkexec", *args]


# Sudo gives up after three wrong passwords. The password window notes each answer, so this tells that from a cancel
def out_of_tries(note):
    try:
        answers = Path(note).read_text().split()
    except OSError:
        return False
    return bool(answers) and len(answers) % 3 == 0 and answers[-1] == "answered"


def ask_elevator(args, stdin=None):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.connect(ELEVATOR)
        s.sendall((json.dumps({"args": list(args), "stdin": stdin or ""}) + "\n").encode())
        data = b""
        while not data.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
    try:
        reply = json.loads(data)
    except ValueError:
        raise SuiteError("the elevator closed without an answer")
    return subprocess.CompletedProcess([HELPER, *args], reply["rc"], reply["stdout"], reply["stderr"])


# Runs a helper action through the elevator, so one password covers every system change for a while. The first
# action starts it through sudo or pkexec, which asks for the password. Later ones reach the running one without asking
def through_elevator(args, stdin=None):
    import fcntl

    try:
        return ask_elevator(args, stdin)
    except OSError:
        pass
    ELEVATOR_LOCK.parent.mkdir(parents=True, exist_ok=True)
    # Parts switched on together start only one elevator, so only one password prompt shows
    with open(ELEVATOR_LOCK, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            return ask_elevator(args, stdin)
        except OSError:
            pass
        with tempfile.TemporaryDirectory(prefix="htpc-suite-askpass-") as folder:
            note = Path(folder) / "answers"
            while True:
                starter = subprocess.Popen(
                    as_root([HELPER, "serve"], note),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    start_new_session=True,
                )
                ready = starter.stdout.readline().strip() == "ready"
                starter.stdout.close()
                if ready or not out_of_tries(note):
                    break
                starter.wait()
        if not ready:
            # A helper from before the elevator doesn't know serve, so the action runs through pkexec on its own
            if starter.wait() == 2:
                return run(as_root([HELPER, *args]), input=stdin)
            raise SuiteError("the password prompt for system changes was canceled or failed")
    return ask_elevator(args, stdin)


def elevate(args, stdin=None):
    if WINDOWS:
        # Start-Process joins its arguments with spaces, so one with a space is quoted, and PowerShell doubles a quote mark
        words = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(HELPER), *args]
        arglist = ",".join("'{}'".format((f'"{a}"' if " " in a else a).replace("'", "''")) for a in words)
        script = f"try {{ $p = Start-Process powershell -Verb RunAs -Wait -PassThru -WindowStyle Hidden -ErrorAction Stop -ArgumentList {arglist} }} catch {{ [Console]::Error.WriteLine($_); exit 1 }}; exit $p.ExitCode"
        return check(["powershell", "-NoProfile", "-Command", script], "the elevated helper")
    graphical = os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")
    sudo = os.environ.get("HTPC_SUITE_SUDO") == "1" or not graphical or os.environ.get("SSH_CONNECTION")
    if sudo:
        return check(["sudo", HELPER, *args], "the system helper", input=stdin)
    out = through_elevator(args, stdin)
    if out.returncode != 0:
        lines = (out.stderr or out.stdout).strip().splitlines()
        raise SuiteError(f"the system helper failed: {lines[-1] if lines else f'exit {out.returncode}'}")
    return out


class Elevated(Kind):
    @staticmethod
    def enable(c, params):
        stdin = "".join(f"{params.get(p.name, '')}\n" for p in c.spec.params) if c.spec.params else None
        elevate(["enable", c.key], stdin)

    @staticmethod
    def disable(c):
        elevate(["disable", c.key])

    @staticmethod
    def state(c):
        return re.search(c.spec.target, run(["powercfg", "/devicequery", "wake_armed"], timeout=30).stdout, re.I) is not None


class SystemUnit(Elevated):
    @staticmethod
    def states(components):
        found = unit_states([c.spec.target for c in components])
        return {c.key: found.get(c.spec.target) == "enabled" for c in components}


# Root owned files are put back by the helper purge on uninstall
class SystemFile(Elevated):
    released = True

    @staticmethod
    def state(c):
        return Path(c.spec.target).exists()


# The login screen this machine starts and where autologin goes for it, the same way the root helper finds it
def login_config():
    dm = Path(os.path.realpath("/etc/systemd/system/display-manager.service")).name.removesuffix(".service")
    dm = "gdm" if dm == "gdm3" else dm
    if dm not in ("plasmalogin", "sddm", "lightdm", "gdm"):
        dm = (
            "plasmalogin"
            if Path("/etc/plasmalogin.conf").exists()
            else "lightdm"
            if Path("/etc/lightdm").is_dir()
            else "sddm"
            if Path("/etc/sddm.conf.d").is_dir() or Path("/etc/sddm.conf").exists()
            else "gdm"
            if Path("/etc/gdm").is_dir() or Path("/etc/gdm3").is_dir()
            else None
        )
    if dm == "gdm":
        gdm = (
            "/etc/gdm/custom.conf"
            if Path("/etc/gdm").is_dir()
            else "/etc/gdm3/daemon.conf"
            if Path("/etc/gdm3/daemon.conf").exists()
            else "/etc/gdm3/custom.conf"
        )
        return gdm, "[daemon]", "AutomaticLogin"
    return {
        "plasmalogin": ("/etc/plasmalogin.conf", "[Autologin]", "User"),
        "sddm": ("/etc/sddm.conf.d/zz-htpc-suite-autologin.conf", "[Autologin]", "User"),
        "lightdm": ("/etc/lightdm/lightdm.conf.d/90-htpc-suite-autologin.conf", "[Seat:*]", "autologin-user"),
    }.get(dm)


class Autologin(SystemFile):
    @staticmethod
    def state(c):
        config = login_config()
        if not config:
            return False
        path, want_section, key = config
        try:
            lines = Path(path).read_text().splitlines()
        except OSError:
            return False
        section = None
        for line in (l.strip() for l in lines):
            if line.startswith("["):
                section = line
            elif section == want_section and line.startswith(f"{key}="):
                return line.split("=", 1)[1].strip() == getpass.getuser()
        return False


@functools.cache
def rom_share_units():
    escaped = run(["systemd-escape", "--path", os.path.realpath(ROM_SHARE_LINK)]).stdout.strip()
    return f"{escaped}.mount", f"{escaped}.automount"


def tailscale_peer(name):
    """Tailscale address of the device called name, ignoring case and dashes"""
    peers = tailscale_peers()
    want = re.sub(r"[^a-z0-9]", "", name.lower())
    for p in peers.values():
        names = (p.get("HostName", ""), p.get("DNSName", "").split(".")[0])
        if any(re.sub(r"[^a-z0-9]", "", n.lower()) == want for n in names) and p.get("TailscaleIPs"):
            return p["TailscaleIPs"][0]
    return None


# The parts a new PC sets up first, in order, for the checklist at the top of the window
SETUP_STEPS = ("rom-share", "rom-links", "steam-games", "l3r3-quit")


def setup_steps(states):
    return [(BY_KEY[key], bool(states.get(key))) for key in SETUP_STEPS if key in BY_KEY]


def tailscale_peers():
    if not shutil.which("tailscale"):
        return {}
    try:
        return json.loads(run(["tailscale", "status", "--json"], timeout=5).stdout or "{}").get("Peer") or {}
    except (ValueError, subprocess.TimeoutExpired):
        return {}


# Names of the PCs on Tailscale that are online now, for the server box to offer
def share_servers():
    names = {
        p.get("DNSName", "").split(".")[0] for p in tailscale_peers().values() if p.get("Online") and p.get("OS") in ("windows", "linux", "macOS")
    }
    return sorted(name for name in names if name)


def smb_open(address, timeout=4):
    try:
        with socket.create_connection((address, 445), timeout=timeout):
            return True
    except OSError:
        return False


# Picks the address to mount the share from
# A Tailscale device with that name wins even while it sleeps, since home routers often answer any name
# with their own address. Otherwise an address that answers for file sharing, otherwise the name as typed
def find_share_host(server):
    peer = tailscale_peer(server)
    if peer:
        return peer
    if re.fullmatch(r"[0-9.]+", server):
        return server
    try:
        address = socket.gethostbyname(server)
    except OSError:
        address = None
    if address and smb_open(address):
        return address
    devices = ""
    if shutil.which("tailscale"):
        names = [l.split()[1] for l in run(["tailscale", "status"]).stdout.splitlines() if l.startswith("100.")]
        if names:
            devices = f" Devices on Tailscale: {', '.join(names)}"
    print(f"{server} isn't answering for file sharing right now. The share opens once it does.{devices}", file=sys.stderr)
    return server


class RomShareMount(SystemFile):
    @staticmethod
    def state(c):
        automount = rom_share_units()[1]
        return unit_states([automount]).get(automount) in ("enabled", "generated")

    @staticmethod
    def enable(c, params):
        server, share, user, password = clean_share(params)
        params = split_share(params)
        host = find_share_host(server)
        check_share_sign_in(host, share, user, password)
        Elevated.enable(c, {**params, "server": host})
        save_share_details(params)

    @staticmethod
    def disable(c):
        Elevated.disable(c)
        SHARE_DETAILS.unlink(missing_ok=True)


# Merges the suite's KWin window rules into kwinrulesrc and takes only those back out
class KwinRules(Kind):
    @staticmethod
    def _load(path):
        cp = configparser.ConfigParser(interpolation=None, strict=False, delimiters=("=",))
        cp.optionxform = str
        if path.exists():
            cp.read(path)
        return cp

    # KWin 6.8 keeps the list as Order and drops rules and count, older KWin only reads rules
    @staticmethod
    def _rules(cp):
        names = cp.get("General", "Order", fallback="") or cp.get("General", "rules", fallback="")
        return [n for n in (x.strip() for x in names.split(",")) if n]

    @classmethod
    def _ours(cls, c):
        return cls._load(FILES / c.key / c.spec.asset)

    @staticmethod
    def _base(c):
        return SETTINGS_BASE / c.key / c.spec.asset

    # The rules as the suite placed them last count, since a newer suite's rules are only added by the refresh
    @classmethod
    def state(cls, c):
        ours = cls._load(cls._base(c)) if cls._base(c).exists() else cls._ours(c)
        return bool(ours.sections()) and set(ours.sections()) <= set(cls._rules(cls._load(HOME / c.spec.target)))

    @classmethod
    def _save(cls, path, cp, rules):
        if not cp.has_section("General"):
            cp.add_section("General")
        cp["General"]["Order"] = ",".join(rules)
        cp["General"]["count"] = str(len(rules))
        cp["General"]["rules"] = ",".join(rules)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w") as f:
            cp.write(f, space_around_delimiters=False)
        for cmd in (
            ["qdbus", "org.kde.KWin", "/KWin", "reconfigure"],
            ["dbus-send", "--session", "--type=method_call", "--dest=org.kde.KWin", "/KWin", "org.kde.KWin.reconfigure"],
        ):
            if shutil.which(cmd[0]) and run(cmd).returncode == 0:
                break

    # A newer suite's rules replace the ones people left as they were, and rules it dropped go if unchanged
    @classmethod
    def refresh(cls, c):
        staged, base, path = FILES / c.key / c.spec.asset, cls._base(c), HOME / c.spec.target
        if not staged.exists() or not cls.state(c):
            return
        new, cp = cls._ours(c), cls._load(path)
        if not base.exists():
            if all(cp.has_section(g) and dict(cp[g]) == dict(new[g]) for g in new.sections()):
                base.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(staged, base)
            return
        if _same(staged, base):
            return
        old, rules = cls._load(base), cls._rules(cp)
        unchanged = {g for g in old.sections() if cp.has_section(g) and dict(cp[g]) == dict(old[g])}
        for g in unchanged - set(new.sections()):
            cp.remove_section(g)
            rules = [r for r in rules if r != g]
        added = []
        for g in new.sections():
            if g in unchanged or g not in old.sections() and not cp.has_section(g):
                cp[g] = dict(new[g])
                added += [] if g in rules else [g]
        cls._save(path, cp, added + rules)
        shutil.copyfile(staged, base)

    @classmethod
    def _write(cls, c, change):
        path = HOME / c.spec.target
        if path.exists() and not Path(f"{path}{BACKUP}").exists() and not cls.state(c):
            shutil.copy2(path, f"{path}{BACKUP}")
        cp = cls._load(path)
        ours = cls._ours(c)
        rules = [r for r in cls._rules(cp) if r not in ours.sections()]
        for g in ours.sections():
            cp.remove_section(g)
        if change:
            # the suite's rules go first so they win over older rules for the same windows
            for g in ours.sections():
                cp[g] = dict(ours[g])
            rules = ours.sections() + rules
        cls._save(path, cp, rules)
        cls._base(c).unlink(missing_ok=True)
        if change:
            cls._base(c).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(FILES / c.key / c.spec.asset, cls._base(c))
        else:
            Path(f"{path}{BACKUP}").unlink(missing_ok=True)  # the file is back to how it was without the backup

    @classmethod
    def enable(cls, c, params):
        if not (FILES / c.key / c.spec.asset).exists():
            raise SuiteError("nothing staged for it so rerun the installer")
        cls._write(c, True)

    @classmethod
    def disable(cls, c):
        cls._write(c, False)


def source_digest(folder):
    return hashlib.sha256("".join(_digest(p) for p in sorted(folder.glob("*.cs"))).encode()).hexdigest()


# A task built from staged source is behind when the stamp its installer wrote names other source
class Task(Elevated):
    @staticmethod
    def state(c):
        return run(["schtasks", "/Query", "/TN", c.spec.target]).returncode == 0

    @classmethod
    def outdated(cls, components):
        behind = set()
        for c in components:
            if not c.spec.stamp or not cls.state(c):
                continue
            source, stamp = FILES / c.spec.stamp[0], dest_path(c.spec.stamp[1])
            try:
                installed = stamp.read_text(encoding="utf-8-sig").strip()
            except OSError:
                installed = ""
            if any(source.glob("*.cs")) and installed != source_digest(source):
                behind.add(c.key)
        return behind

    @staticmethod
    def update(c):
        Elevated.enable(c, {})


class UserTask(Task):
    @staticmethod
    def enable(c, params):
        command = c.spec.command.format(pythonw=Path(sys.executable).with_name("pythonw.exe"), share=SHARE)
        check(["schtasks", "/Create", "/F", "/SC", "MINUTE", "/MO", "15", "/TN", c.spec.target, "/TR", command], f"scheduling {c.name}")

    @staticmethod
    def disable(c):
        check(["schtasks", "/Delete", "/F", "/TN", c.spec.target], f"removing {c.name}")
        remove_titles(c)


class RunKey(Kind):
    @staticmethod
    def read(name):
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                return winreg.QueryValueEx(k, name)[0]
        except OSError:
            return None

    @classmethod
    def state(cls, c):
        return "-bigpicture" in (cls.read(c.spec.target) or "")

    @classmethod
    def enable(cls, c, params):
        import winreg

        import steam_games

        ledger = read_json(LEDGER)
        ledger.setdefault("run-key", {}).setdefault(c.spec.target, cls.read(c.spec.target))
        write_json(LEDGER, ledger)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, c.spec.target, 0, winreg.REG_SZ, f'"{steam_games.steam_command()[0]}" -silent -bigpicture')

    @classmethod
    def disable(cls, c):
        import winreg

        before = read_json(LEDGER).get("run-key", {}).get(c.spec.target)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if before and "-bigpicture" not in before:
                winreg.SetValueEx(k, c.spec.target, 0, winreg.REG_SZ, before)
            else:
                try:
                    winreg.DeleteValue(k, c.spec.target)
                except OSError:
                    pass


def valid_share(server, share):
    return re.fullmatch(r"[A-Za-z0-9.\-]+", server or "") and re.fullmatch(r"[A-Za-z0-9._$\-]+", share or "")


SHARE_INTRO = "Enter the network folder that holds your games.\nYou can also paste its whole path, like \\\\mynas\\ROMs, into the first box."


# A whole path pasted into the server box, as \\server\share, //server/share or smb://server/share, fills both boxes
def split_share(params):
    found = re.fullmatch(r"(?:smb:)?[\\/]{2}([^\\/]+)[\\/]+([^\\/]+)[\\/]*", params.get("server", "").strip())
    if not found:
        return params
    return {**params, "server": found[1], "share": found[2]}


# What's wrong with the shared folder details, or None. The Linux helper checks the same rules again as root
def share_problem(params):
    params = split_share(params)
    server, share, user = (params.get(name, "").strip().lstrip("/\\") for name in ("server", "share", "username"))
    if not server or not share or not user:
        return "Enter the server, the share name and the user name."
    if not valid_share(server, share):
        return "The server or share name has characters a network path can't use. Use letters, numbers, dots and hyphens."
    if not re.fullmatch(r"[A-Za-z0-9._@\\-]+", user):
        return "The user name can only have letters, numbers and the characters . _ @ \\ -"
    return None


# The share details in the htpc-share.zip that share-setup writes, unlocked with the password it showed
def read_share_file(path, password):
    try:
        with zipfile.ZipFile(path) as z:
            details = json.loads(z.read("htpc-share.json", pwd=password.strip().encode()))
        if not isinstance(details, dict):
            raise ValueError
    except RuntimeError:
        raise SuiteError("That password doesn't open the share file. Check it and try again.")
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        raise SuiteError("That isn't a share file from share-setup. Choose the htpc-share.zip it made.")
    return {p.name: str(details.get(p.name, "")) for p in SHARE_PARAMS}


# The shared folder details split, checked and trimmed, as server, share, user and password
def clean_share(params):
    problem = share_problem(params)
    if problem:
        raise SuiteError(problem)
    params = split_share(params)
    server, share, user = (params.get(name, "").strip().lstrip("/\\") for name in ("server", "share", "username"))
    return server, share, user, params.get("password", "")


SIGN_IN_REFUSED = "The server turned down that user name and password. Check them and try again."
NO_SHARE = "The server has no shared folder by that name. Check the share name and try again."
NO_SERVER = "Couldn't reach that server. Check its name or IP address, and that it's on."
SMBCLIENT_REPLIES = {
    "LOGON_FAILURE": SIGN_IN_REFUSED,
    "ACCESS_DENIED": SIGN_IN_REFUSED,
    "ACCOUNT_": SIGN_IN_REFUSED,
    "BAD_NETWORK_NAME": NO_SHARE,
    "CONNECTION_REFUSED": NO_SERVER,
    "HOST_UNREACHABLE": NO_SERVER,
    "IO_TIMEOUT": NO_SERVER,
    "Connection to": NO_SERVER,
}


# Signs in to the shared folder once and leaves again before anything is saved
# Linux uses smbclient and skips the test without it
def check_share_sign_in(server, share, user, password):
    if WINDOWS:
        import ctypes
        from ctypes import wintypes

        class NetResource(ctypes.Structure):
            _fields_ = [(name, wintypes.DWORD) for name in ("scope", "type", "display_type", "usage")] + [
                (name, wintypes.LPWSTR) for name in ("local_name", "remote_name", "comment", "provider")
            ]

        if not smb_open(server):
            raise SuiteError(NO_SERVER)
        remote = f"\\\\{server}\\{share}"
        resource = NetResource(type=1, remote_name=remote)
        mpr = ctypes.WinDLL("mpr")
        error = mpr.WNetAddConnection2W(ctypes.byref(resource), password, user, 0)
        if error == 0:
            mpr.WNetCancelConnection2W(remote, 0, True)
        elif error in (86, 1272, 1326):
            raise SuiteError(SIGN_IN_REFUSED)
        elif error == 67:
            raise SuiteError(NO_SHARE)
        elif error in (53, 1231):
            raise SuiteError(NO_SERVER)
        return
    if not shutil.which("smbclient"):
        return
    import tempfile

    with tempfile.NamedTemporaryFile("w", prefix="htpc-share-", suffix=".auth") as auth:
        auth.write(f"username={user}\npassword={password}\n")
        auth.flush()
        try:
            out = run(["smbclient", f"//{server}/{share}", "-A", auth.name, "-t", "10", "-c", "ls"], stdin=subprocess.DEVNULL, timeout=30)
        except subprocess.TimeoutExpired:
            raise SuiteError(NO_SERVER)
    if out.returncode == 0:
        return
    for marker, message in SMBCLIENT_REPLIES.items():
        if marker in out.stdout + out.stderr:
            raise SuiteError(message)


# Text above a part's details dialog and the check its details must pass, by the details the part asks for
PARAM_FORMS = {SHARE_PARAMS: (SHARE_INTRO, share_problem)}


# Why a part can't be turned on yet, as the part that has to be on first, or None
def needed_first(c):
    if WINDOWS and c.key in ("rom-share", "rom-links"):
        dev = BY_KEY.get("developer-mode")
        if dev and not is_enabled(dev):
            return dev
    return None


def share_target():
    return read_link(ROM_SHARE_LINK)


def save_share_details(params):
    write_json(SHARE_DETAILS, {p.name: params.get(p.name, "").strip().lstrip("/\\") for p in SHARE_PARAMS if not p.secret})


# The share as entered, or else what the mount unit or folder link points to and the user name of a live mount
def share_where():
    d = read_json(SHARE_DETAILS)
    if not d and WINDOWS:
        target = share_target() if ROM_SHARE_LINK.is_symlink() else ""
        d = dict(zip(("server", "share"), target.lstrip("\\").split("\\"))) if target else {}
    elif not d:
        unit = Path("/etc/systemd/system") / rom_share_units()[0]
        found = re.search(r"^What=//([^/\s]+)/(\S+)", unit.read_text() if unit.exists() else "", re.M)
        mounted = re.search(rf" {re.escape(os.path.realpath(ROM_SHARE_LINK))} cifs \S*username=([^,\s]+)", Path("/proc/mounts").read_text())
        d = {"server": found and found[1], "share": found and found[2], "username": mounted and mounted[1]}
    return f"Server {d.get('server') or 'unknown'}, share {d.get('share') or 'unknown'}, user name {d.get('username') or 'unknown'}"


class RomShareLink(Kind):
    @staticmethod
    def state(c):
        return ROM_SHARE_LINK.is_symlink() and share_target().startswith("\\\\")

    @staticmethod
    def enable(c, params):
        server, share, user, password = clean_share(params)
        params = split_share(params)
        if os.path.lexists(ROM_SHARE_LINK) and not ROM_SHARE_LINK.is_symlink():
            raise SuiteError(f"{ROM_SHARE_LINK} already exists and isn't a link, so move it somewhere else and try again")
        ROM_SHARE_LINK.parent.mkdir(parents=True, exist_ok=True)
        # A link that works now stays until the new details pass
        new = ROM_SHARE_LINK.with_name(ROM_SHARE_LINK.name + ".new")
        if new.is_symlink():
            new.unlink()
        # The link comes first since it fails without Developer Mode and a saved login would then be left behind
        try:
            os.symlink(f"\\\\{server}\\{share}", new, target_is_directory=True)
        except OSError as e:
            if getattr(e, "winerror", None) == 1314:
                raise SuiteError(
                    "Windows only lets programs make folder links with Developer Mode on, so turn it on in "
                    "Settings > System > For developers and try again"
                )
            raise SuiteError(f"making the folder link failed ({e})")
        try:
            check_share_sign_in(server, share, user, password)
            check(["cmdkey", f"/add:{server}", f"/user:{user}", f"/pass:{password}"], "saving the share user name and password")
            RomShareLink.replace(new)
        except (SuiteError, OSError):
            if new.is_symlink():
                new.unlink()
            raise
        save_share_details(params)

    # Windows can't rename over a folder link, so the old one goes first and comes back if the rename fails
    @staticmethod
    def replace(new):
        old = share_target() if ROM_SHARE_LINK.is_symlink() else None
        if old:
            ROM_SHARE_LINK.unlink()
        try:
            os.rename(new, ROM_SHARE_LINK)
        except OSError:
            if old:
                os.symlink(old, ROM_SHARE_LINK, target_is_directory=True)
            raise

    @staticmethod
    def disable(c):
        if ROM_SHARE_LINK.is_symlink():
            server = share_target().lstrip("\\").split("\\")[0]
            ROM_SHARE_LINK.unlink()
            run(["cmdkey", f"/delete:{server}"])
        SHARE_DETAILS.unlink(missing_ok=True)


def save_secret(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text.strip() + "\n")


# A setup profile kept outside the public repo, so a new PC needs nothing typed in
PROVISION = CONFIG / "provision.toml"
CREDENTIALS = CONFIG / "credentials.toml"
# shortcut: icacls prints these names in the PC's language, so a non English Windows passes unchecked
OPEN_TO_OTHERS = ("Everyone", "BUILTIN\\Users", "Authenticated Users")


# Refuses a credential file that other users of the PC can read
def check_private(path):
    if WINDOWS:
        listing = subprocess.run(["icacls", str(path)], capture_output=True, text=True, timeout=10).stdout
        if any(name in listing for name in OPEN_TO_OTHERS):
            fix = f'icacls "{path}" /inheritance:r /grant:r "{getpass.getuser()}:F"'
            raise SuiteError(f"Other users of this PC can read {path}. Run {fix} and try again")
    elif path.stat().st_mode & 0o077:
        raise SuiteError(f"Other users of this PC can read {path}. Run chmod 600 {path} and try again")


# Choices that aren't parts, as the file that is there while each one is on
def profile_choices():
    import steam_games

    return {"pause-updates": UPDATES_PAUSED, "no-new-game-scan": steam_games.NO_AUTO_SCAN}


def apply_profile_choices(profile=PROVISION):
    import tomllib

    for name, on in tomllib.loads(profile.read_text(encoding="utf-8")).get("choices", {}).items():
        path = profile_choices()[name]
        if on:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        else:
            path.unlink(missing_ok=True)


# Writes the parts that are on, their details and the choices as a setup profile, keeping secrets already in the
# credentials file. Returns the part and name of each required detail it has no value for
def save_profile(profile=PROVISION, credentials=CREDENTIALS):
    import tomllib

    states = all_states()
    on = [c for c in AVAILABLE if states[c.key]]
    choices = {name: path.exists() for name, path in profile_choices().items()}
    quote = lambda text: json.dumps(text, ensure_ascii=False)  # noqa: E731 a JSON string is a TOML string too
    lines = ["# This PC's setup, written by htpc-suite --save-profile", f"channel = {quote(update_channel())}", "parts = ["]
    lines += [f"    {quote(c.key)}," for c in on]
    lines += ["]", "", "[choices]", *(f"{name} = {str(value).lower()}" for name, value in choices.items())]
    private = {}
    if credentials.exists():
        check_private(credentials)
        private = tomllib.loads(credentials.read_text(encoding="utf-8"))
    saved, missing = {}, []
    for c in on:
        known = {k: v for k, v in (read_json(SHARE_DETAILS) if c.key == "rom-share" else {}).items() if v}
        details = {p.name: known[p.name] for p in c.spec.params if not p.secret and p.name in known}
        if details:
            lines += ["", f"[{c.key}]", *(f"{name} = {quote(value)}" for name, value in details.items())]
        for p in c.spec.params:
            if not p.secret:
                if p.required and p.name not in details:
                    missing.append((c.key, p.name))
                continue
            value = private.get(c.key, {}).get(p.name)
            if p.unless_exists and p.unless_exists.exists():
                value = p.unless_exists.read_text(encoding="utf-8").strip()
            if value:
                saved.setdefault(c.key, {})[p.name] = value
            elif p.required:
                missing.append((c.key, p.name))
    if saved or credentials.exists():
        text = "\n\n".join(f"[{key}]\n" + "\n".join(f"{n} = {quote(v)}" for n, v in table.items()) for key, table in saved.items())
        save_secret(credentials, text)
    profile.parent.mkdir(parents=True, exist_ok=True)
    tmp = profile.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(tmp, profile)
    return missing


# The update channel and the parts a profile turns on in its order, each with its details from both files
def provision_plan(profile=PROVISION, credentials=CREDENTIALS):
    import tomllib

    plan = tomllib.loads(profile.read_text(encoding="utf-8"))
    private = {}
    if credentials.exists():
        check_private(credentials)
        private = tomllib.loads(credentials.read_text(encoding="utf-8"))
    keys = plan.get("parts", [])
    unknown = sorted(set(plan.get("choices", {})) - set(profile_choices()))
    if unknown:
        raise SuiteError(f"{profile} has no choice called {', '.join(unknown)}")
    for source, tables in ((profile, set(plan) - {"channel", "parts", "choices"}), (credentials, set(private))):
        stray = sorted(tables - set(keys))
        if stray:
            raise SuiteError(f"{source} has details for {', '.join(stray)}, which isn't in the profile's parts list")
    steps = []
    for key in keys:
        c = BY_KEY.get(key)
        if not c:
            raise SuiteError(f"{profile} names {key}, which isn't a part on this platform")
        params = {**plan.get(key, {}), **private.get(key, {})}
        unknown = sorted(set(params) - {p.name for p in c.spec.params})
        if unknown:
            raise SuiteError(f"{c.name} has no detail called {', '.join(unknown)}")
        steps.append((c, params))
    return plan.get("channel"), steps


# Runs a whole pass of the ROM links and waits for it to end, when that part is on
def finish_rom_links():
    c = BY_KEY.get("rom-links")
    if not c or not is_enabled(c):
        return
    if WINDOWS:
        cmd = [sys.executable, str(Path(__file__).with_name("rom_links.py")), "--scan"]
    else:
        # systemd joins a pass that is already running
        cmd = ["systemctl", "--user", "start", "rom-links.service"]
    try:
        out = run(cmd, timeout=600)
    except subprocess.TimeoutExpired:
        raise SuiteError("linking the games on the shared folder took too long, so no shortcuts were written. Try again")
    if out.returncode != 0:
        print("Couldn't link every game on the shared folder first, so some games may get their shortcuts later")
    import steam_games

    if not steam_games.share_online():
        print("The shared folder isn't connected, so its games get their shortcuts once it's back")


class SteamGames(Kind):
    @staticmethod
    def state(c):
        import steam_games

        try:
            return steam_games.is_applied()
        except (OSError, ValueError):
            return False

    @staticmethod
    def enable(c, params):
        import steam_games

        if params.get(SGDB_KEY.name, "").strip():
            save_secret(steam_games.KEY_FILE, params[SGDB_KEY.name])
        try:
            finish_rom_links()
            if not steam_games.NO_AUTO_SCAN.exists():
                steam_games.add_new_games(str(steam_games.MANIFEST))
            steam_games.apply(str(steam_games.MANIFEST))
        except (RuntimeError, OSError) as e:
            raise SuiteError(str(e))

    @staticmethod
    def disable(c):
        import steam_games

        try:
            steam_games.remove()
        except RuntimeError as e:
            raise SuiteError(str(e))


# The mirror service plus a switch that makes the ROM links go through it, put back on the share before it stops
class RomStream(UserUnit):
    @staticmethod
    def states(components):
        import rom_links

        units = UserUnit.states(components)
        return {c.key: units[c.key] and rom_links.STREAM_ON.exists() for c in components}

    @staticmethod
    def relink():
        import rom_links

        conf = rom_links.load(rom_links.DEFAULT_CONFIG)
        if rom_links.share_ready(conf["share"]):
            rom_links.apply(conf)

    @classmethod
    def enable(cls, c, params):
        import rom_links
        import rom_stream

        if not is_enabled(BY_KEY["rom-share"]):
            raise SuiteError("turn on the shared ROM folder first, since games stream from it")
        if not ((shutil.which("fusermount") or shutil.which("fusermount3")) and os.path.exists("/dev/fuse")):
            raise SuiteError("this PC doesn't have FUSE (Filesystem in Userspace), which the cache needs")
        UserUnit.enable(c, params)
        for _ in range(40):
            if os.path.ismount(rom_stream.MOUNT):
                break
            time.sleep(0.25)
        else:
            UserUnit.disable(c)
            raise SuiteError(f"the cache didn't start, so check {rom_stream.LOG} for details")
        rom_links.STREAM_ON.parent.mkdir(parents=True, exist_ok=True)
        rom_links.STREAM_ON.touch()
        cls.relink()

    @classmethod
    def disable(cls, c):
        import rom_links

        rom_links.STREAM_ON.unlink(missing_ok=True)
        cls.relink()
        UserUnit.disable(c)


WINFSP_KEY = r"SOFTWARE\WOW6432Node\WinFsp"
# Notes that the suite installed WinFsp, so turning the cache off removes it, and leaves one that was there before
WINFSP_OURS = SHARE / "winfsp-installed-by-suite"


def winfsp_pin():
    for line in _read_text(RELEASE_PINS).splitlines():
        words = line.split()
        if len(words) == 4 and words[0] == "winfsp":
            return words[1], words[2], words[3].lower()
    return "", "", ""


def winfsp_installed():
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, WINFSP_KEY) as k:
            folder = winreg.QueryValueEx(k, "InstallDir")[0]
    except OSError:
        return False
    return (Path(folder) / "bin" / "winfsp-x64.dll").exists()


# The elevated helper checks the MSI's checksum and signature again before it installs it
def install_winfsp():
    version, name, digest = winfsp_pin()
    if not version:
        raise SuiteError("this suite version names no WinFsp release, so reinstall the suite")
    msi = SHARE / "downloads" / "winfsp.msi"
    try:
        download(f"https://github.com/winfsp/winfsp/releases/download/v{version}/{name}", msi)
        if _digest(msi) != digest:
            raise SuiteError("the WinFsp download didn't match its checksum, so try again")
        elevate(["enable", "winfsp"])
    except OSError as e:
        raise SuiteError(f"couldn't download WinFsp ({e}), so check your network and try again")
    finally:
        msi.unlink(missing_ok=True)
    if not winfsp_installed():
        raise SuiteError("WinFsp didn't install, so try again")
    WINFSP_OURS.touch()


# The cache server starts at each sign in from the Run key, and now, by Windows, so nothing the suite ends takes it along.
# It mounts the share's mirror through WinFsp at ~/Emulation/roms-stream
class RomStreamWindows(Kind):
    @staticmethod
    def command():
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        return f'"{pythonw if pythonw.exists() else sys.executable}" "{SHARE / "rom_stream.py"}"'

    @staticmethod
    def state(c):
        import rom_links

        return bool(RunKey.read(c.spec.target)) and rom_links.STREAM_ON.exists()

    @classmethod
    def enable(cls, c, params):
        import winreg

        import rom_keep
        import rom_links
        import rom_stream

        if not is_enabled(BY_KEY["rom-share"]):
            raise SuiteError("turn on the shared ROM folder first, since games stream from it")
        if not winfsp_installed():
            install_winfsp()
        rom_stream.stop()
        if rom_keep.ON.exists() or rom_keep.KEPT.exists():
            rom_stream.CACHE.mkdir(parents=True, exist_ok=True)
            rom_keep.move_into(rom_stream.CACHE)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, c.spec.target, 0, winreg.REG_SZ, cls.command())
        subprocess.Popen(cls.command(), cwd=SHARE, creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW)
        for _ in range(60):
            if rom_stream.mounted():
                break
            time.sleep(0.25)
        else:
            cls.disable(c)
            raise SuiteError(f"the cache didn't start, so check {rom_stream.LOG} for details")
        rom_links.STREAM_ON.parent.mkdir(parents=True, exist_ok=True)
        rom_links.STREAM_ON.touch()
        RomStream.relink()

    @staticmethod
    def disable(c):
        import winreg

        import rom_links
        import rom_stream

        rom_links.STREAM_ON.unlink(missing_ok=True)
        RomStream.relink()
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, c.spec.target)
        except OSError:
            pass
        rom_stream.stop()
        if WINFSP_OURS.exists():
            elevate(["disable", "winfsp"])
            WINFSP_OURS.unlink(missing_ok=True)


STEAM_FLATPAK = "com.valvesoftware.Steam"
FLATPAK_STEAM_APP = HOME / ".var/app/com.valvesoftware.Steam"
FLATPAK_STEAM_ROOT = FLATPAK_STEAM_APP / ".local/share/Steam"


# Shortcut icons are saved as full paths into the flatpak folder
def repoint_shortcuts(native):
    for f in native.glob("userdata/*/config/shortcuts.vdf"):
        data = new = f.read_bytes()
        for old in (FLATPAK_STEAM_ROOT, FLATPAK_STEAM_APP / "data/Steam"):
            new = new.replace(f"{old}/".encode(), f"{native}/".encode())
        if new != data:
            tmp = f.with_suffix(".tmp")
            tmp.write_bytes(new)
            tmp.replace(f)


# A system package on Linux and also counted when Bazzite or the Steam flatpak brought it
class Steam(Elevated):
    @staticmethod
    def state(c):
        return bool(shutil.which("steam") or shutil.which("bazzite-steam")) or STEAM_FLATPAK in installed_flatpaks()

    @staticmethod
    def outdated(components):
        if shutil.which("rpm-ostree") or STEAM_FLATPAK not in installed_flatpaks():
            return set()
        return {c.key for c in components}

    # Uninstalling the flatpak keeps its data so the Steam folder can move over
    @classmethod
    def change(cls, c, action):
        if action == "update" and cls.outdated([c]):
            return (
                "Steam is installed as a Flatpak, which can't pass controller layouts to emulators. Updating replaces it "
                "with the Steam package for this Linux system, moves your games, account and shortcuts to "
                "~/.local/share/Steam, and removes the Flatpak. Steam closes while this happens."
            )
        return super().change(c, action)

    @staticmethod
    def update(c):
        import steam_games

        native = HOME / ".local/share/Steam"
        with steam_games.SteamClosed("it moves to the Steam package for this system"):
            elevate(["enable", c.key])
            if STEAM_FLATPAK in installed_flatpaks():
                check(["flatpak", "uninstall", "-y", STEAM_FLATPAK], "removing flatpak Steam")
            if FLATPAK_STEAM_ROOT.is_dir() and not (native / "userdata").is_dir():
                try:
                    native.parent.mkdir(parents=True, exist_ok=True)
                    FLATPAK_STEAM_ROOT.rename(native)
                except OSError as e:
                    raise SuiteError(
                        f"native Steam is installed, but your Steam folder couldn't move, so move "
                        f"{FLATPAK_STEAM_ROOT} to {native} yourself ({e.strerror})"
                    ) from e
            repoint_shortcuts(native)
            exe = shutil.which("steam") or "steam"
            for desktop in (FILES / "steam-autostart/steam.desktop", HOME / ".config/autostart/steam.desktop"):
                if desktop.exists():
                    desktop.write_text(desktop.read_text().replace(f"flatpak run {STEAM_FLATPAK}", exe))


class DeveloperMode(Elevated):
    @staticmethod
    def state(c):
        return Registry.read(c.spec.target, "AllowDevelopmentWithoutDevLicense", "HKEY_LOCAL_MACHINE") == 1


# Who Windows signs in at startup: a Microsoft account by its email, a domain account in its domain, a local one on this PC
def sign_in_account():
    import ctypes
    from ctypes import wintypes as w

    size = w.ULONG(512)
    name = ctypes.create_unicode_buffer(size.value)
    # NameSamCompatible, like PC\\sam or DOMAIN\\sam
    if not ctypes.WinDLL("secur32").GetUserNameExW(2, name, ctypes.byref(size)):
        raise SuiteError("couldn't read the name of this Windows account")
    return sign_in_name(name.value, microsoft_account)


# The user name and domain Winlogon wants for an account named like PC\\sam, given how to find a linked Microsoft account
def sign_in_name(sam, email_of):
    domain, user = sam.split("\\", 1)
    if domain.lower() == "azuread":
        raise SuiteError("Windows can't sign in to a work or school account automatically, so Automatic sign in needs a local or Microsoft account")
    email = email_of(user)
    # Winlogon takes an email sign in name with no domain
    return (email, "") if email else (user, domain)


# The email of the Microsoft account a local account is linked to, or None
def microsoft_account(user):
    import ctypes

    class UserInfo24(ctypes.Structure):
        _fields_ = [
            ("internet_identity", ctypes.c_int),
            ("flags", ctypes.c_ulong),
            ("provider", ctypes.c_wchar_p),
            ("principal", ctypes.c_wchar_p),
            ("sid", ctypes.c_void_p),
        ]

    netapi = ctypes.WinDLL("netapi32")
    info = ctypes.POINTER(UserInfo24)()
    if netapi.NetUserGetInfo(None, user, 24, ctypes.byref(info)) != 0:
        return None
    try:
        return info.contents.principal if info.contents.internet_identity else None
    finally:
        netapi.NetApiBufferFree(info)


WRONG_PASSWORD = 1326
# A blank password, which Windows refuses for this check but not for signing in
BLANK_PASSWORD = 1327


# Checks the password before Windows is told to use it, so a typo can't leave the PC stuck at the sign in screen
def check_sign_in(user, domain, password):
    import ctypes
    from ctypes import wintypes as w

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    token = w.HANDLE()
    # LOGON32_LOGON_INTERACTIVE with the default provider
    if advapi.LogonUserW(user, domain or None, password, 2, 0, ctypes.byref(token)):
        ctypes.windll.kernel32.CloseHandle(token)
        return
    error = ctypes.get_last_error()
    if error == WRONG_PASSWORD:
        raise SuiteError("that password didn't work for this account, so try again. A Microsoft account needs its password, not your PIN")
    if error not in (BLANK_PASSWORD,):
        print(f"Windows couldn't check the password (error {error}), so it's saved as typed")


# Encrypts text so only this Windows account can read it back, for the elevated helper
def protect_for_me(text):
    import ctypes
    from ctypes import wintypes as w

    class Blob(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]

    raw = text.encode("utf-8")
    source, out = Blob(len(raw), ctypes.cast(ctypes.create_string_buffer(raw, len(raw)), ctypes.POINTER(ctypes.c_char))), Blob()
    # CRYPTPROTECT_UI_FORBIDDEN
    if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(source), None, None, None, None, 0x1, ctypes.byref(out)):
        raise SuiteError("couldn't protect the password for the elevated helper")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(out.data)


# Winlogon signs the account in at startup with the password kept as an LSA secret, as Windows' own setting does
class AutologinWindows(Kind):
    @staticmethod
    def state(c):
        if str(Registry.read(c.spec.target, "AutoAdminLogon", "HKEY_LOCAL_MACHINE")) != "1":
            return False
        try:
            user, _ = sign_in_account()
        except SuiteError:
            return False
        return str(Registry.read(c.spec.target, "DefaultUserName", "HKEY_LOCAL_MACHINE") or "").lower() == user.lower()

    @staticmethod
    def enable(c, params):
        user, domain = sign_in_account()
        password = params.get("password") or ""
        check_sign_in(user, domain, password)
        SHARE.mkdir(parents=True, exist_ok=True)
        secret = SHARE / f"autologin-{os.getpid()}.bin"
        try:
            secret.write_bytes(protect_for_me(json.dumps({"user": user, "domain": domain, "password": password})))
            elevate(["enable", c.key, str(secret)])
        finally:
            secret.unlink(missing_ok=True)

    @staticmethod
    def disable(c):
        elevate(["disable", c.key])


def _read_text(path):
    try:
        return path.read_text(encoding="utf-8-sig")
    except OSError:
        return ""


MOTION_RELEASES = "https://api.github.com/repos/v1993/evdevhook2/releases/latest"
MOTION_SERVER = SHARE / "evdevhook2.AppImage"


# Fetches the latest evdevhook2 AppImage and keeps it only when it matches the sha256 published with it
def fetch_motion_server():
    work = SHARE / "downloads" / "motion"
    shutil.rmtree(work, ignore_errors=True)
    try:
        assets = {a["name"]: a["browser_download_url"] for a in fetch_json(MOTION_RELEASES).get("assets", [])}
        app = next(n for n in assets if n.endswith("-x86_64.AppImage"))
        download(assets[app], work / app, 0o755)
        download(assets[app + ".sha256"], work / "sha256")
        if (work / "sha256").read_text().split()[0] != _digest(work / app):
            raise SuiteError("the Motion controls download didn't match its checksum, so try again")
        (work / app).replace(MOTION_SERVER)
    except (OSError, ValueError, KeyError, StopIteration) as e:
        raise SuiteError(f"couldn't download Motion controls ({e}), so check your network and try again")
    finally:
        shutil.rmtree(work, ignore_errors=True)


class Motion(UserFiles):
    @classmethod
    def enable(cls, c, params):
        fetch_motion_server()
        elevate(["enable", c.key])
        super().enable(c, params)
        UserUnit.enable(c, params)

    @classmethod
    def disable(cls, c):
        run(["systemctl", "--user", "disable", "--now", c.spec.target])
        super().disable(c)
        elevate(["disable", c.key])
        MOTION_SERVER.unlink(missing_ok=True)


# The SDL release the Windows motion server reads pads with, and the SHA-256 of its zip
def sdl_pin():
    for line in _read_text(RELEASE_PINS).splitlines():
        words = line.split()
        if len(words) == 3 and words[0] == "sdl3":
            return words[1], words[2].lower()
    return "", ""


def fetch_sdl():
    import motion_server
    import zipfile

    version, digest = sdl_pin()
    if not version:
        raise SuiteError("this suite version names no SDL release, so reinstall the suite")
    work = SHARE / "downloads" / "sdl"
    shutil.rmtree(work, ignore_errors=True)
    try:
        zip_path = work / "sdl.zip"
        download(f"https://github.com/libsdl-org/SDL/releases/download/release-{version}/SDL3-{version}-win32-x64.zip", zip_path)
        if _digest(zip_path) != digest:
            raise SuiteError("the SDL download didn't match its checksum, so try again")
        with zipfile.ZipFile(zip_path) as z:
            z.extract("SDL3.dll", work)
        motion_server.SDL_DLL.parent.mkdir(parents=True, exist_ok=True)
        (work / "SDL3.dll").replace(motion_server.SDL_DLL)
    except (OSError, KeyError, zipfile.BadZipFile) as e:
        raise SuiteError(f"couldn't download SDL for Motion controls ({e}), so check your network and try again")
    finally:
        shutil.rmtree(work, ignore_errors=True)


# The motion server starts at each sign in from the Run key, and now, by Windows, so nothing the suite ends takes it along
class MotionWindows(Kind):
    @staticmethod
    def command():
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        return f'"{pythonw if pythonw.exists() else sys.executable}" "{SHARE / "motion_server.py"}"'

    @classmethod
    def state(cls, c):
        import motion_server

        return bool(RunKey.read(c.spec.target)) and motion_server.SDL_DLL.exists()

    @classmethod
    def enable(cls, c, params):
        import winreg

        fetch_sdl()
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, c.spec.target, 0, winreg.REG_SZ, cls.command())
        subprocess.Popen(cls.command(), cwd=SHARE, creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW)

    @classmethod
    def disable(cls, c):
        import winreg

        import motion_server

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, c.spec.target)
        except OSError:
            pass
        motion_server.stop()
        shutil.rmtree(motion_server.SDL_DLL.parent, ignore_errors=True)


# This machine's address on its network, from the route a UDP socket would take (connecting one sends nothing)
def local_address():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
    except OSError:
        return None


# Where Moonlight on the phone finds this PC, which it can't discover by itself without Avahi
def phone_where():
    address = local_address() or "this PC's address"
    return f"In Moonlight HTPC on the phone ({MOONLIGHT_HTPC}), add {address}, then select Pair a phone here and enter the PIN it shows"


# Touch games show both screens on the phone unless a game has its own choice. The list is on the game share so every PC
# and Steam account reads the same one; the installed copy seeds it and stands in when the share is out of reach
TOUCH_GAMES_SHARED = ROM_SHARE_LINK / "HTPC Suite/touch-games.txt"
TOUCH_GAMES_SEED = SHARE / "touch-games.txt"


# A title as the touch list compares it, the same as touch_key in ds-bottom-screen: no file extension, (region) or
# [tags], & as "and", letters and digits only
def touch_key(name):
    name = re.sub(r"\.[A-Za-z0-9]{2,4}$", "", name)
    name = re.sub(r"\([^)]*\)|\[[^]]*\]", "", name).replace("&", "and")
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _touch_titles(text):
    return {touch_key(line) for line in text.splitlines() if line.strip() and not line.startswith("#")} - {""}


# The share's copy of the list, or None when the share is out of reach. Read by cat with a timeout, since a share that's
# down can hang any read of it
def _shared_touch_list():
    if WINDOWS:
        found = []
        t = threading.Thread(target=lambda: found.append(TOUCH_GAMES_SHARED.read_text(encoding="utf-8")), daemon=True)
        t.start()
        t.join(3)
        return found[0] if found else None
    try:
        out = subprocess.run(["cat", str(TOUCH_GAMES_SHARED)], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout if out.returncode == 0 else None


# The touch list's titles, from the share, or the installed copy when the share has none. Puts the installed copy on
# the share when the share is connected and has no list yet, so there is one list to edit for every PC
def touch_games():
    text = _shared_touch_list()
    if text is None:
        text = _read_text(TOUCH_GAMES_SEED)
        if WINDOWS:
            return _touch_titles(text)
        try:
            share = subprocess.run(["test", "-d", str(ROM_SHARE_LINK) + "/"], timeout=3).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            share = False
        if share and text:
            try:
                TOUCH_GAMES_SHARED.parent.mkdir(exist_ok=True)
                with open(TOUCH_GAMES_SHARED, "x", encoding="utf-8") as f:
                    f.write(text)
            except OSError:
                pass
    return _touch_titles(text)


# Each DS and 3DS game's own choice, by ROM file name
def phone_game_choices():
    choices = {}
    for line in _read_text(PHONE_GAMES).splitlines():
        choice, _, name = line.partition(" ")
        if choice in PHONE_CHOICES and name:
            choices[name] = choice
    return choices


# Whether the phone shows both screens of a DS or 3DS game: its own choice, then the touch list, then the default. The same
# as wants_both in ds-bottom-screen
def wants_both(name):
    choice = phone_game_choices().get(name)
    if choice:
        return choice == "both"
    return touch_key(name) in touch_games() or BOTH_SCREENS.exists()


# Sets a game's own choice, or None to follow the default. Written in the order ds-bottom-screen reads, last line wins
def set_phone_game(name, choice):
    if not name or "/" in name or "\n" in name or (choice is not None and choice not in PHONE_CHOICES):
        raise SuiteError(f"not a game choice: {choice} {name}")
    choices = phone_game_choices()
    choices.pop(name, None)
    if choice:
        choices[name] = choice
    PHONE_SETTINGS.mkdir(parents=True, exist_ok=True)
    tmp = PHONE_GAMES.with_suffix(".new")
    tmp.write_text("".join(f"{c} {n}\n" for n, c in choices.items()), encoding="utf-8")
    tmp.replace(PHONE_GAMES)


# The DS and 3DS games in Steam, as (ROM file name, title), found by their ROM folder in the shortcut's launch options
def dual_screen_games():
    import steam_games

    found = {}
    for account in steam_games.accounts():
        try:
            entries = steam_games.read_shortcuts(account)[1].values()
        except (OSError, ValueError):
            continue
        for entry in entries:
            options = next((v for k, v in entry.items() if k.lower() == "launchoptions"), "")
            title = next((v for k, v in entry.items() if k.lower() == "appname"), "")
            # The ROM is quoted, and DS shortcuts put a flag after it
            for rom in map(Path, re.findall(r'"([^"]+)"', options or "")):
                if rom.parent.name in ("nds", "n3ds"):
                    found.setdefault(rom.name, title or rom.stem)
    for name in phone_game_choices():
        found.setdefault(name, Path(name).stem)
    return sorted(found.items(), key=lambda item: item[1].lower())


def release_pin(name):
    for line in _read_text(RELEASE_PINS).splitlines():
        words = line.split()
        if len(words) == 2 and words[0] == name:
            return words[1]
    return ""


# The key that signs the patched builds, read from the root helper, which keeps the only copy. Azahar and Sunshine each
# sign under their own namespace, so a signature for one can't pass for the other. Windows has no root helper, so its
# copy is here, and a unit test keeps it the same as the helper's
WINDOWS_BUILD_SIGNER = (
    "azahar-htpc,cemu-htpc,melonds-htpc,sunshine-htpc ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAILjHSNtZ8rGTQ+I+mkuDENRZZ52f9ruVXK7/UpTIEo0F"
)


def build_signer():
    if WINDOWS:
        return WINDOWS_BUILD_SIGNER
    found = re.search(r"^BUILD_SIGNER='([^']+)'$", _read_text(Path(HELPER)), re.M)
    if not found:
        raise SuiteError("the suite's system files are out of date, so update the suite and try again")
    return found[1]


# Windows' own ssh-keygen (its OpenSSH client), which checks the signatures there as on Linux
def ssh_keygen():
    if not WINDOWS:
        return "ssh-keygen"
    found = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/OpenSSH/ssh-keygen.exe"
    return str(found) if found.exists() else shutil.which("ssh-keygen") or "ssh-keygen"


# Whether the suite's key signed a download, under the name that kind of build is signed with
def signed_build(path, sig, name):
    signers = path.with_name("signers")
    signers.write_text(build_signer() + "\n", encoding="utf-8")
    with open(path, "rb") as f:
        command = [ssh_keygen(), "-Y", "verify", "-f", str(signers), "-I", name, "-n", name, "-s", str(sig)]
        verify = subprocess.run(command, stdin=f, capture_output=True)
    signers.unlink()
    return verify.returncode == 0


# Unpacks a checked Sunshine download into work/squashfs-root, where the AppImage puts itself. Only after the signature
# check, since unpacking an AppImage runs its own code. The Windows zip holds a Sunshine folder
def _unpack_sunshine(app, work):
    if WINDOWS:
        with zipfile.ZipFile(app) as z:
            z.extractall(work / "zip")
        if not (work / "zip/Sunshine/sunshine.exe").exists():
            return False
        (work / "zip/Sunshine").rename(work / "squashfs-root")
        return True
    return (
        subprocess.run([str(app), "--appimage-extract"], cwd=work, capture_output=True).returncode == 0 and (work / "squashfs-root/AppRun").exists()
    )


# Downloads the Sunshine release this suite version names, keeps it only when the suite's key signed it, and unpacks
# it, so it runs without FUSE. Returns whether it installed anything
def install_sunshine():
    tag = release_pin("sunshine")
    if not tag:
        raise SuiteError("this suite version names no Sunshine release, so update the suite and try again")
    if _read_text(SUNSHINE_INSTALLED).strip() == tag and SUNSHINE_APP.exists():
        return False
    work = SHARE / "downloads" / "sunshine"
    shutil.rmtree(work, ignore_errors=True)
    try:
        work.mkdir(parents=True)
        url = f"https://github.com/{SUNSHINE_REPO}/releases/download/{tag}/{SUNSHINE_ASSET}"
        app, sig = work / SUNSHINE_ASSET, work / f"{SUNSHINE_ASSET}.sig"
        download(url, app, 0o755)
        download(f"{url}.sig", sig)
        if not signed_build(app, sig, "sunshine-htpc"):
            raise SuiteError("the Sunshine download wasn't signed by the suite's key, so it wasn't installed")
        if not _unpack_sunshine(app, work):
            raise SuiteError("couldn't unpack the Sunshine download, so try again")
        shutil.rmtree(SUNSHINE / "app", ignore_errors=True)
        SUNSHINE.mkdir(parents=True, exist_ok=True)
        (work / "squashfs-root").rename(SUNSHINE / "app")
        SUNSHINE_INSTALLED.write_text(tag + "\n", encoding="utf-8")
    except (OSError, ValueError, RuntimeError) as e:
        raise SuiteError(f"couldn't download Sunshine ({e}), so check your network and try again")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return True


# Writes the suite's Sunshine settings, and brings over the pairings of a Flatpak Sunshine the phone already uses, so
# it doesn't need pairing again
def setup_sunshine():
    SUNSHINE_CONFIG.mkdir(parents=True, exist_ok=True)
    SUNSHINE_CONFIG.chmod(0o700)
    state, keys = SUNSHINE_CONFIG / "sunshine_state.json", SUNSHINE_CONFIG / "credentials"
    if not state.exists() and (FLATPAK_SUNSHINE / "sunshine_state.json").is_file():
        shutil.copy2(FLATPAK_SUNSHINE / "sunshine_state.json", state)
        if (FLATPAK_SUNSHINE / "credentials").is_dir() and not keys.exists():
            shutil.copytree(FLATPAK_SUNSHINE / "credentials", keys)
    paths = {
        "file_state": state,
        "credentials_file": state,
        "pkey": keys / "cakey.pem",
        "cert": keys / "cacert.pem",
        "log_path": SUNSHINE_CONFIG / "sunshine.log",
        "file_apps": SUNSHINE_CONFIG / "apps.json",
    }
    text = SUNSHINE_SETTINGS + "".join(f"{k} = {v}\n" for k, v in paths.items())
    (SUNSHINE_CONFIG / "sunshine.conf").write_text(text, encoding="utf-8")
    apps = SUNSHINE_CONFIG / "apps.json"
    if not apps.exists():
        apps.write_text(json.dumps({"env": {}, "apps": [{"name": "Bottom screen", "image-path": "desktop.png"}]}), encoding="utf-8")
    # Sunshine's page asks for a new user name and password on first use, so the suite makes its own, kept readable
    # only by this user. Pairings stay, since Sunshine changes only the sign in
    if not SUNSHINE_LOGIN.exists() and SUNSHINE_APP.exists():
        login = {"username": "htpc", "password": secrets.token_urlsafe(18)}
        try:
            done = run(
                [str(SUNSHINE_APP), str(SUNSHINE_CONFIG / "sunshine.conf"), "--creds", login["username"], login["password"]],
                timeout=30,
                cwd=SUNSHINE_APP.parent,
            )
        except subprocess.TimeoutExpired:
            done = None
        if done and done.returncode == 0:
            SUNSHINE_LOGIN.touch(0o600)
            SUNSHINE_LOGIN.write_text(json.dumps(login), encoding="utf-8")


# Calls Sunshine's own page on this PC, signed in as the suite. Its certificate is its own, and only localhost is asked
def sunshine_api(path, body=None):
    login = json.loads(_read_text(SUNSHINE_LOGIN) or "{}")
    if not login:
        raise SuiteError("turn Phone bottom screen off and on again to finish setting up Sunshine")
    req = urllib.request.Request(
        SUNSHINE_WEB + path,
        data=None if body is None else json.dumps(body).encode(),
        headers={
            "Authorization": "Basic " + base64.b64encode(f"{login['username']}:{login['password']}".encode()).decode(),
            "Content-Type": "application/json",
            # Sunshine takes a request from its own page without a separate token
            "Origin": SUNSHINE_WEB,
        },
    )
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with urllib.request.urlopen(req, timeout=10, context=context) as r:
        return json.loads(r.read() or b"{}")


# Pairs the phone that is showing PIN in Moonlight. Sunshine runs only while a game is open, so pairing starts it for a
# moment when no game is
def pair_phone(pin, name="Phone"):
    if not re.fullmatch(r"\d{4}", pin.strip()):
        raise SuiteError("the PIN is the 4 numbers Moonlight shows")
    started = None
    try:
        if not _sunshine_up():
            started = start_sunshine(SUNSHINE_CONFIG / "sunshine.conf")
            if not _wait(_sunshine_up, PAIR_START_WAIT):
                raise SuiteError("Sunshine didn't start, so try again")
        pending = []
        if not _wait(lambda: pending.extend(sunshine_api("/api/pin").get("pairings", [])) or pending, PAIR_ASK_WAIT):
            raise SuiteError("no phone asked to pair. In Moonlight, select this PC and keep its PIN showing, then try again")
        result = sunshine_api("/api/pin", {"pairing_id": pending[-1]["id"], "pin": pin.strip(), "name": name})
        if not result.get("status"):
            raise SuiteError("Sunshine didn't take that PIN, so check it and try again")
    except OSError as e:
        raise SuiteError(f"couldn't reach Sunshine ({e}), so try again")
    finally:
        if started:
            stop_sunshine(started)


# The link in the pairing QR code. The game's Sunshine makes it with a one time PIN, which it answers itself when the
# phone that scanned it asks to pair
def phone_pair_link():
    if not _wait(_sunshine_up, PAIR_START_WAIT):
        raise SuiteError("Sunshine isn't running for the game")
    try:
        link = sunshine_api("/api/pair-link").get("link")
    except OSError as e:
        raise SuiteError(f"couldn't reach Sunshine ({e})")
    if not link:
        raise SuiteError("this PC has no network address for the phone to reach")
    return link


def sunshine_env():
    return dict(os.environ) if WINDOWS else dict(os.environ, APPIMAGE_EXTRACT_AND_RUN="1")


# Opens Sunshine's page for its settings and paired phones, signed in as the suite. Sunshine runs only while a game is
# open, so with no game it starts for SUNSHINE_PAGE_MINUTES (ds-phone-screen stops it when a game starts). Returns the
# sign in for the page
def open_sunshine_page():
    if other_sunshine():
        raise SuiteError("another Sunshine is running, like the Flatpak one, so close it first")
    login = json.loads(_read_text(SUNSHINE_LOGIN) or "{}")
    if not login:
        raise SuiteError("turn Phone bottom screen off and on again to finish setting up Sunshine")
    up = _sunshine_up()
    if not up and WINDOWS:
        # The tray app stops it again, and play.py stops it when a game starts
        page = start_sunshine(SUNSHINE_CONFIG / "sunshine.conf")
        timer = threading.Timer(SUNSHINE_PAGE_MINUTES * 60, lambda: stop_sunshine(page))
        timer.daemon = True
        timer.start()
        if not _wait(_sunshine_up, PAIR_START_WAIT):
            raise SuiteError("Sunshine didn't start, so try again")
    elif not up:
        # timeout ends its whole process group, so the AppImage and Sunshine both stop
        subprocess.Popen(
            ["timeout", f"{SUNSHINE_PAGE_MINUTES}m", str(SUNSHINE_APP), str(SUNSHINE_CONFIG / "sunshine.conf")],
            env=sunshine_env(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        if not _wait(_sunshine_up, PAIR_START_WAIT):
            raise SuiteError("Sunshine didn't start, so try again")
    return login


# Starts the suite's Sunshine with a settings file. On Linux in its own session, so stopping it stops what the AppImage
# started too. On Windows with no console window, from its own folder, where it finds its web page files
def start_sunshine(conf):
    if WINDOWS:
        return subprocess.Popen(
            [str(SUNSHINE_APP), str(conf)],
            cwd=SUNSHINE_APP.parent,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    return subprocess.Popen(
        [str(SUNSHINE_APP), str(conf)], env=sunshine_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
    )


# Stops a Sunshine start_sunshine started, by its own process
def stop_sunshine(proc):
    if proc.poll() is not None:
        return
    if WINDOWS:
        proc.terminate()
    else:
        _signal_group(proc, signal.SIGTERM)
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        if WINDOWS:
            proc.kill()
        else:
            _signal_group(proc, signal.SIGKILL)


# Every Sunshine running on Windows as (pid, program path). The path is empty for one this user can't look into, like
# the official Sunshine's service
def windows_sunshines():
    try:
        out = run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                'Get-CimInstance Win32_Process -Filter "Name=\'sunshine.exe\'" | ForEach-Object { "$($_.ProcessId)|$($_.ExecutablePath)" }',
            ],
            timeout=15,
        ).stdout
    except subprocess.TimeoutExpired:
        return []
    found = []
    for line in (out or "").splitlines():
        pid, _, path = line.strip().partition("|")
        if pid.isdigit():
            found.append((int(pid), path))
    return found


def _own_sunshine_path(path):
    try:
        return bool(path) and Path(path).resolve().is_relative_to(SUNSHINE.resolve())
    except (OSError, ValueError):
        return False


def _signal_group(proc, sig):
    try:
        os.killpg(proc.pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


# Another Sunshine, like the Flatpak one, takes the ports the suite's own needs, so the phone can't reach the game
def other_sunshine():
    if WINDOWS:
        return any(not _own_sunshine_path(path) for _, path in windows_sunshines())
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if (proc / "comm").read_text().strip() != "sunshine":
                continue
            exe = os.readlink(proc / "exe")
        except OSError:
            continue
        if not exe.startswith(str(SUNSHINE)) and not exe.startswith("/var" + str(SUNSHINE)):
            return True
    return False


def _sunshine_up():
    try:
        with socket.create_connection(("127.0.0.1", 47990), timeout=1):
            return True
    except OSError:
        return False


def _wait(check, seconds):
    end = time.monotonic() + seconds
    while True:
        if check():
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(1)


# An update brings an installed Sunshine to the pinned release. A failed download leaves the old one and says why, and
# the next update tries again
def refresh_phone_screen():
    c = BY_KEY.get("phone-screen")
    if not (SUNSHINE_APP.exists() or (c and not WINDOWS and UserFiles.state(c))):
        return
    try:
        install_sunshine()
        setup_sunshine()
    except SuiteError as e:
        print(f"Couldn't update Sunshine: {e}", file=sys.stderr)


# Takes away what an older suite set up for the phone bottom screen over VNC: its unit, scripts, password and the
# vnc-box distrobox, when the suite made it
def retire_vnc():
    created = SHARE / "vnc-box-created"
    if WINDOWS or not (created.exists() or any(os.path.lexists(p) for p in OLD_VNC_FILES)):
        return
    run(["systemctl", "--user", "disable", "--now", "ds-phone-vnc.service"])
    owned = _owned()
    for p in OLD_VNC_FILES:
        if os.path.lexists(p) and (str(p) in owned or p.name == "x11vnc.pass"):
            _remove(p)
        owned.discard(str(p))
    _save_owned(owned)
    if created.exists() and shutil.which("distrobox") and run(["distrobox", "rm", "--force", VNC_BOX]).returncode == 0:
        created.unlink()
    run(list(USER_RELOAD))


# Takes away the hook an older suite added to EmuDeck's settings and the couch fixes it placed beside them. EmuDeck
# itself stays for anyone who uses it
def retire_emudeck_hook():
    settings = HOME / ".config/EmuDeck/settings.sh"
    try:
        lines = settings.read_text().splitlines()
    except OSError:
        lines = []
    if OLD_HOOK_LINE in lines:
        settings.write_text("".join(line + "\n" for line in lines if line != OLD_HOOK_LINE))
    couch = HOME / ".config/EmuDeck/htpc-couch.sh"
    owned = _owned()
    if str(couch) in owned:
        _remove(couch)
        owned.discard(str(couch))
        _save_owned(owned)
    shutil.rmtree(FILES / "emudeck-couch", ignore_errors=True)


# Moves the phone bottom screen's settings from where an older suite kept them. Its switch was a placed file there, so
# a missing file with the part on meant turned off
def move_phone_settings():
    old_switch, old_full = OLD_PHONE_SETTINGS / "enabled", OLD_PHONE_SETTINGS / "full-panel"
    owned = _owned()
    if WINDOWS or not (str(old_switch) in owned or old_full.exists()):
        return
    PHONE_SETTINGS.mkdir(parents=True, exist_ok=True)
    if str(old_switch) in owned and not old_switch.exists() and os.path.lexists(HOME / ".local/bin/ds-bottom-screen"):
        PHONE_OFF.touch()
    if old_full.exists():
        old_full.replace(FULL_PANEL)
    old_switch.unlink(missing_ok=True)
    owned.discard(str(old_switch))
    _save_owned(owned)


class PhoneScreen(UserFiles):
    @staticmethod
    def state(c):
        return UserFiles.state(c) and SUNSHINE_APP.exists()

    @classmethod
    def enable(cls, c, params):
        install_sunshine()
        setup_sunshine()
        PHONE_OFF.unlink(missing_ok=True)
        super().enable(c, params)
        # The phone's WiFi network is on by default with the phone screen, and its interface needs root once
        import phone_hotspot

        if phone_hotspot.wanted():
            set_phone_hotspot(True)

    @classmethod
    def disable(cls, c):
        run(["systemctl", "--user", "stop", "ds-phone-screen.service"])
        super().disable(c)
        import phone_hotspot

        if phone_hotspot.ready():
            phone_hotspot.remove()
            elevate(["disable", "phone-hotspot"])


# The suite's own Sunshine, which the phone bottom screen streams with
class SunshineOnly(Kind):
    released = True

    @staticmethod
    def state(c):
        return SUNSHINE_APP.exists()

    # The virtual screen comes with it. Without its driver a PC with one screen shows that screen on the phone, so a
    # refused password prompt keeps Sunshine
    @staticmethod
    def enable(c, params):
        import virtual_screen

        install_sunshine()
        setup_sunshine()
        if WINDOWS and virtual_screen.wanted():
            try:
                virtual_screen.turn(True)
            except SuiteError as e:
                print(f"Sunshine is installed, but not its virtual screen: {e}")

    @staticmethod
    def disable(c):
        import virtual_screen

        virtual_screen.remove()
        phone = BY_KEY.get("phone-screen")
        if phone and is_enabled(phone):
            KINDS[phone.spec.kind].disable(phone)
        for pid, path in windows_sunshines() if WINDOWS else ():
            if _own_sunshine_path(path):
                run(["taskkill", "/PID", str(pid), "/F"])
        shutil.rmtree(SUNSHINE, ignore_errors=True)


# The phone bottom screen on Windows, where play.py starts the suite's Sunshine for each DS, 3DS or Wii U game that has
# a second screen to put its bottom screen on
class PhoneScreenWindows(Kind):
    released = True

    @staticmethod
    def state(c):
        return SUNSHINE_APP.exists() and not PHONE_OFF.exists()

    @staticmethod
    def enable(c, params):
        SunshineOnly.enable(c, params)
        PHONE_OFF.unlink(missing_ok=True)
        import phone_hotspot

        # A refused administrator prompt leaves the phone on the home WiFi, with the network's checkbox clear
        if phone_hotspot.wanted() and not phone_hotspot.ready():
            try:
                set_phone_hotspot(True)
            except SuiteError:
                pass

    @staticmethod
    def disable(c):
        PHONE_SETTINGS.mkdir(parents=True, exist_ok=True)
        PHONE_OFF.touch()
        import phone_hotspot

        # Puts the owner's own Mobile hotspot back if a game left the suite's on
        if phone_hotspot.BEFORE.exists():
            phone_hotspot.remove()
        if phone_hotspot.ready():
            elevate(["disable", "phone-hotspot"])


# Use a WiFi network for the phone: on Linux turning it on sets the hotspot's switch and firewall zone through the
# helper, and off removes them; on Windows the helper adds and removes a firewall rule for the Mobile hotspot
def set_phone_hotspot(on):
    import phone_hotspot

    PHONE_SETTINGS.mkdir(parents=True, exist_ok=True)
    if on:
        if not WINDOWS or not phone_hotspot.ready():
            elevate(["enable", "phone-hotspot"])
        phone_hotspot.OFF.unlink(missing_ok=True)
    else:
        phone_hotspot.OFF.touch()
        phone_hotspot.remove()
        if phone_hotspot.ready():
            elevate(["disable", "phone-hotspot"])


# A switch the launch hooks and the tray app read, which needs the shared folder to sync with
# Set power state follows what Steam runs from the tray app, so the part itself is its on marker and the profile from before
class PowerSaving(Kind):
    @staticmethod
    def state(c):
        import power_saving

        return power_saving.ON.exists()

    @staticmethod
    def enable(c, params):
        import power_saving

        if not power_saving.method():
            raise SuiteError("this PC has no power profile service to switch, such as power-profiles-daemon or TuneD's tuned-ppd")
        power_saving.ON.parent.mkdir(parents=True, exist_ok=True)
        power_saving.ON.touch()
        try:
            power_saving.tick()
        except OSError as e:
            raise SuiteError(f"switching the power mode failed ({e})")

    @staticmethod
    def disable(c):
        import power_saving

        power_saving.ON.unlink(missing_ok=True)
        try:
            power_saving.release()
        except OSError as e:
            raise SuiteError(f"putting the power profile back failed ({e})")


# Saves the power state choices from the suite window and applies them straight away
def set_power_saving(always, states, steam_games):
    import power_saving

    power_saving.save_prefs(always, states, steam_games)
    try:
        power_saving.tick()
    except OSError as e:
        raise SuiteError(f"changing the power profile failed ({e})")


class SaveSync(Kind):
    @staticmethod
    def state(c):
        import save_sync

        return save_sync.ON.exists()

    @staticmethod
    def enable(c, params):
        import save_sync

        if not is_enabled(BY_KEY["rom-share"]):
            raise SuiteError("turn on the shared ROM folder first, since saves sync through it")
        save_sync.ON.parent.mkdir(parents=True, exist_ok=True)
        save_sync.ON.touch()

    @staticmethod
    def disable(c):
        import save_sync

        save_sync.ON.unlink(missing_ok=True)


# Sets HKCU DWORD or string values and keeps what each was, so switching off puts back the old value or removes one that wasn't there
# Keys it had to make are kept in the ledger too, and switching off removes them again once they're empty
class Registry(Kind):
    @staticmethod
    def read(path, name, hive="HKEY_CURRENT_USER"):
        import winreg

        try:
            with winreg.OpenKey(getattr(winreg, hive), path) as k:
                return winreg.QueryValueEx(k, name)[0]
        except OSError:
            return None

    @staticmethod
    def exists(path):
        import winreg

        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, path))
            return True
        except OSError:
            return False

    @staticmethod
    def write(k, name, value):
        import winreg

        winreg.SetValueEx(k, name, 0, winreg.REG_SZ if isinstance(value, str) else winreg.REG_DWORD, value)

    @classmethod
    def state(cls, c):
        return all(cls.read(path, name) == value for path, name, value in c.spec.files)

    @classmethod
    def enable(cls, c, params):
        import winreg

        ledger = read_json(LEDGER)
        before = ledger.setdefault("registry", {}).setdefault(c.key, {})
        made = ledger.setdefault("registry-keys", {}).setdefault(c.key, [])
        for path, name, value in c.spec.files:
            before.setdefault(f"{path}\t{name}", cls.read(path, name))
            parts = path.split("\\")
            for i in range(1, len(parts) + 1):
                sub = "\\".join(parts[:i])
                if sub not in made and not cls.exists(sub):
                    made.append(sub)
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as k:
                cls.write(k, name, value)
        write_json(LEDGER, ledger)

    @classmethod
    def disable(cls, c):
        import winreg

        ledger = read_json(LEDGER)
        before = ledger.get("registry", {}).pop(c.key, {})
        made = ledger.get("registry-keys", {}).pop(c.key, [])
        for path, name, value in c.spec.files:
            old = before.get(f"{path}\t{name}")
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as k:
                    if old is None:
                        winreg.DeleteValue(k, name)
                    else:
                        cls.write(k, name, old)
            except OSError:
                pass
        # Deepest first, and DeleteKey refuses a key that still has subkeys, so a key someone else filled in stays
        for path in sorted(made, key=lambda p: p.count("\\"), reverse=True):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
                    if winreg.QueryInfoKey(k)[1]:
                        continue
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
            except OSError:
                pass
        write_json(LEDGER, ledger)


# Turns off Steam Remote Play for every Steam account here, since with it on Steam's Play button can stream a game from another PC
# with the same shortcut instead of running the copy on this one. Steam writes localconfig.vdf as it closes, so the change is made
# with Steam closed, and what each account had comes back when switched off
class RemotePlayOff(Kind):
    @staticmethod
    def configs():
        import steam_games

        return [p for p in (a / "config/localconfig.vdf" for a in steam_games.accounts()) if p.exists()]

    @staticmethod
    def streaming(path):
        import text_vdf

        data = text_vdf.loads(path.read_text(encoding="utf-8"))
        return data, data.setdefault("UserLocalConfigStore", {}).setdefault("streaming_v2", {})

    @staticmethod
    def state(c):
        return "remote-play" in read_json(LEDGER)

    # An account that logged in later, or Remote Play switched back on in Steam, shows as an update that turns it off again
    @classmethod
    def outdated(cls, components):
        try:
            on = any(cls.streaming(p)[1].get("EnableStreaming") != "0" for p in cls.configs())
        except (OSError, ValueError):
            return set()
        return {c.key for c in components if on and cls.state(c)}

    @classmethod
    def enable(cls, c, params):
        import steam_games

        ledger = read_json(LEDGER)
        before = ledger.setdefault("remote-play", {})
        try:
            with steam_games.SteamClosed("Remote Play is turned off"):
                for path in cls.configs():
                    data, streaming = cls.streaming(path)
                    before.setdefault(path.parent.parent.name, streaming.get("EnableStreaming"))
                    write_json(LEDGER, ledger)
                    if streaming.get("EnableStreaming") != "0":
                        streaming["EnableStreaming"] = "0"
                        steam_games.write_text_vdf(path, data)
        except RuntimeError as e:
            raise SuiteError(str(e))
        write_json(LEDGER, ledger)

    @classmethod
    def disable(cls, c):
        import steam_games

        ledger = read_json(LEDGER)
        before = ledger.get("remote-play", {})
        try:
            with steam_games.SteamClosed("Remote Play is put back"):
                for path in cls.configs():
                    account = path.parent.parent.name
                    if account not in before:
                        continue
                    data, streaming = cls.streaming(path)
                    if before[account] is None:
                        streaming.pop("EnableStreaming", None)
                    else:
                        streaming["EnableStreaming"] = before[account]
                    steam_games.write_text_vdf(path, data)
        except RuntimeError as e:
            raise SuiteError(str(e))
        ledger.pop("remote-play", None)
        write_json(LEDGER, ledger)

    @classmethod
    def update(cls, c):
        cls.enable(c, {})


# What kreadconfig6 prints for a key that isn't set
UNSET = "<htpc-suite unset>"


# Sets KDE settings with kwriteconfig6 and keeps what each was, so switching off puts back the old value or removes one that
# wasn't there
class KdeConfig(Kind):
    @staticmethod
    def _where(file, groups):
        return ["--file", file] + [a for g in groups for a in ("--group", g)]

    # PCs without KDE Plasma don't have these tools, and listing the parts must still work there
    @staticmethod
    def _need_tools():
        missing = [t for t in ("kreadconfig6", "kwriteconfig6") if not shutil.which(t)]
        if missing:
            raise SuiteError(f"This part needs KDE Plasma ({', '.join(missing)} is missing)")

    @classmethod
    def read(cls, file, groups, key):
        if not shutil.which("kreadconfig6"):
            return None
        out = run(["kreadconfig6", *cls._where(file, groups), "--key", key, "--default", UNSET]).stdout.strip()
        return None if out == UNSET else out

    @classmethod
    def state(cls, c):
        return all(cls.read(*where) == value for *where, value in c.spec.files)

    @classmethod
    def _write(cls, c, values):
        for file, groups, key, value in values:
            run(["kwriteconfig6", *cls._where(file, groups), "--key", key, *(["--delete"] if value is None else [value])])
        if c.spec.reload:
            run(list(c.spec.reload))

    @classmethod
    def enable(cls, c, params):
        cls._need_tools()
        ledger = read_json(LEDGER)
        before = ledger.setdefault("kde-config", {}).setdefault(c.key, {})
        for file, groups, key, value in c.spec.files:
            before.setdefault("\t".join((file, *groups, key)), cls.read(file, groups, key))
        write_json(LEDGER, ledger)
        cls._write(c, c.spec.files)

    @classmethod
    def disable(cls, c):
        # Check first, so the old values stay in the ledger when nothing can be put back
        cls._need_tools()
        ledger = read_json(LEDGER)
        before = ledger.get("kde-config", {}).pop(c.key, {})
        write_json(LEDGER, ledger)
        cls._write(c, [(file, groups, key, before.get("\t".join((file, *groups, key)))) for file, groups, key, value in c.spec.files])


# Keeps the display from dimming and turning off while plugged in, on every power plan, since Set power state changes plans.
# Each plan's own timeouts come back when switched off
class ScreenTimeout(Kind):
    @staticmethod
    def state(c):
        import power_saving as ps

        plan = ps.scheme_get()
        return bool(plan) and all(ps.display_timeout(plan, s) in (0, None) for s in (ps.DISPLAY_OFF, ps.DISPLAY_DIM))

    @staticmethod
    def enable(c, params):
        import power_saving as ps

        ledger = read_json(LEDGER)
        before = ledger.setdefault("screen-timeout", {}).setdefault(c.key, {})
        found = [(plan, s, ps.display_timeout(plan, s)) for plan, _ in ps.schemes() for s in (ps.DISPLAY_OFF, ps.DISPLAY_DIM)]
        for plan, setting, seconds in found:
            if seconds is not None:
                before.setdefault(f"{plan}\t{setting}", seconds)
        write_json(LEDGER, ledger)
        try:
            for plan, setting, seconds in found:
                if seconds:
                    ps.set_display_timeout(plan, setting, 0)
        except OSError as e:
            raise SuiteError(str(e))
        finally:
            ps.reapply_scheme()

    @staticmethod
    def disable(c):
        import power_saving as ps

        ledger = read_json(LEDGER)
        before = ledger.get("screen-timeout", {}).pop(c.key, {})
        for where, seconds in before.items():
            plan, setting = where.split("\t")
            # A plan deleted since then has nothing to put back, and a timeout someone chose since then stays
            if ps.display_timeout(plan, setting) == 0:
                try:
                    ps.set_display_timeout(plan, setting, seconds)
                except OSError as e:
                    raise SuiteError(str(e))
        ps.reapply_scheme()
        write_json(LEDGER, ledger)


# The PS2 BIOS has to come from your own console, so a dump kept on the shared ROM folder is used where there is one
def ps2_bios():
    import rom_links

    folder = ROM_SHARE_LINK / rom_links.PS2_BIOS
    return folder if folder.is_dir() else None


# The suite's own emulator copies still holding settings an older suite copied from the owner's
def components_seeded():
    if not WINDOWS:
        return []
    return [c for c in COMPONENTS if c.spec and c.spec.kind == "release" and settings_to_reset(c)]


class EmulatorSettings(Kind):
    @staticmethod
    def state(c):
        import emulator_settings

        return emulator_settings.is_applied()

    @staticmethod
    def enable(c, params):
        import emulator_settings
        import steam_games

        for own in components_seeded():
            reset_seeded_settings(own)
        try:
            emulator_settings.apply(steam_games.find_exe, steam_games.load_manifest(), ps2_bios())
        except OSError as e:
            raise SuiteError(f"writing the emulator settings failed ({e})")

    @staticmethod
    def disable(c):
        import emulator_settings

        emulator_settings.remove()

    @staticmethod
    def outdated(components):
        import emulator_settings
        import steam_games

        stale = emulator_settings.missing(steam_games.find_exe) or (emulator_settings.is_applied() and components_seeded())
        return {c.key for c in components if stale}

    @classmethod
    def update(cls, c):
        cls.enable(c, {})


KINDS = {
    "registry": Registry,
    "remote-play-off": RemotePlayOff,
    "kde-config": KdeConfig,
    "screen-timeout": ScreenTimeout,
    "emulator-settings": EmulatorSettings,
    "user-files": UserFiles,
    "flatpak": Flatpak,
    "winget": Winget,
    "test-controller": TestController,
    "release": Release,
    "user-unit": UserUnit,
    "system-unit": SystemUnit,
    "system-file": SystemFile,
    "autologin": Autologin,
    "autologin-windows": AutologinWindows,
    "motion-windows": MotionWindows,
    "rom-share-mount": RomShareMount,
    "kwin-rules": KwinRules,
    "elevated": Elevated,
    "task": Task,
    "user-task": UserTask,
    "run-key": RunKey,
    "rom-share-link": RomShareLink,
    "steam-games": SteamGames,
    "save-sync": SaveSync,
    "power-saving": PowerSaving,
    "rom-stream": RomStream,
    "rom-stream-windows": RomStreamWindows,
    "steam": Steam,
    "developer-mode": DeveloperMode,
    "phone-screen": PhoneScreen,
    "sunshine": SunshineOnly,
    "phone-screen-windows": PhoneScreenWindows,
    "motion": Motion,
}


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


BASES = SHARE / "config-base"
# Configs the suite itself also writes to, which are merged with a new version instead of being kept as they are
MERGED = ("steam-games.toml",)


# Places each editable config once and on later updates only replaces copies nobody has changed since
# A merged config that was changed takes the new version's changes to entries it left alone
def place_configs():
    ledger = read_json(LEDGER)
    placed = ledger.setdefault("configs", {})
    for src in sorted((FILES / "config").glob("*")):
        dest = CONFIG / src.name
        base = BASES / src.name
        untouched = dest.exists() and placed.get(str(dest)) == _digest(dest)
        if not dest.exists() or (untouched and _digest(src) != placed[str(dest)]):
            if dest.exists():
                dest.unlink()
            _copy(src, dest, 0o644)
            placed[str(dest)] = _digest(dest)
        elif src.name in MERGED and base.exists() and _digest(base) != _digest(src):
            merged = merge_toml(base.read_text(encoding="utf-8"), dest.read_text(encoding="utf-8"), src.read_text(encoding="utf-8"))
            dest.write_text(merged, encoding="utf-8")
            print(f"Merged the new {src.name} into your copy")
        if src.name in MERGED:
            BASES.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, base)
    write_json(LEDGER, ledger)


# Splits TOML into blocks keyed by their table header, with array entries told apart by appid (or title, or position)
def toml_blocks(text):
    raw = [[]]
    for line in text.splitlines():
        if line.startswith("["):
            raw.append([])
        raw[-1].append(line)
    blocks, seen = {}, {}
    for lines in raw:
        head = lines[0].strip() if lines and lines[0].startswith("[") else ""
        key = head
        if head.startswith("[["):
            found = _keys(lines)
            ident = found.get("appid") or found.get("title")
            key = f"{head}\t{ident.split('=', 1)[1].strip()}" if ident else head
            seen[key] = seen.get(key, 0) + 1
            if seen[key] > 1:
                key = f"{key}\t{seen[key]}"
        if lines or key:
            blocks[key] = lines
    return blocks


def _keys(lines):
    return {m.group(1): line for line in lines if (m := re.match(r"([A-Za-z0-9_.-]+)\s*=", line))}


# Three way merge: keys changed in yours win, everything else follows the new version
def merge_block(base, mine, new):
    b, m = _keys(base), _keys(mine)
    out, done = [], set()
    for line in new:
        k = re.match(r"([A-Za-z0-9_.-]+)\s*=", line)
        k = k.group(1) if k else None
        if k is None:
            out.append(line)
        elif m.get(k) != b.get(k):
            if k in m:
                out.append(m[k])
            done.add(k)
        else:
            out.append(line)
            done.add(k)
    extra = [m[k] for k in m if k not in done and m.get(k) != b.get(k)]
    while out and not out[-1].strip():
        out.pop()
    return out + extra + [""]


def merge_toml(base, mine, new):
    b, m, n = toml_blocks(base), toml_blocks(mine), toml_blocks(new)
    out = []
    for key, lines in n.items():
        if key not in m:
            if key not in b:
                out.append(lines)
            continue
        out.append(m[key] if m[key] == lines else merge_block(b.get(key, []), m[key], lines))
    for key, lines in m.items():
        if key not in n and (key not in b or lines != b[key]):
            out.append(lines)
    text = "\n".join(line for block in out for line in block)
    return re.sub(r"\n{3,}", "\n\n", text).rstrip("\n") + "\n"


def kinds_outdated(components=None):
    groups = {}
    for c in components or AVAILABLE:
        groups.setdefault(c.spec.kind, []).append(c)
    out = set()
    for behind in each(lambda g: timed_check(f"checking {g[0]} updates", lambda: KINDS[g[0]].outdated(g[1])), groups.items()):
        out |= behind
    return out


# A switched on part also counts as behind when a program it needs has an update or is missing
def needs_outdated(components=None):
    components = components or AVAILABLE
    with_needs = [c for c in components if c.needs]
    installed = installed_packages() if with_needs else set()
    lacking = [c for c in components if missing_tools(c) or missing_needs(c, installed)]
    if not with_needs and not lacking:
        return set()
    newer = newer_packages() if with_needs else set()
    wanted = [c for c in with_needs if newer & set(c.needs)] + lacking
    states = all_states(wanted) if wanted else {}
    return {c.key for c in wanted if states[c.key]}


# Needs with an update: the suite's own copies with a newer release, and on Windows the winget programs it still uses
# through winget. A winget copy of a need the suite keeps its own copy of is never upgraded, since it may be the owner's
def newer_packages():
    if not WINDOWS:
        return flatpak_updates()
    own = {app for app, c in OWN_NEEDS.items() if Release.installed(c) and Release.outdated([c])}
    return own | (upgradable_winget() - set(OWN_NEEDS))


def update_needs(c, newer=None):
    install_needs(c)
    if not WINDOWS:
        newer = newer_packages() if newer is None else newer
        for app in set(c.needs) & newer:
            change_suite_flatpak("update", app, f"updating {app}")
        return
    newer = newer_packages() if newer is None else newer
    for app in c.needs:
        if app in OWN_NEEDS:
            if app in newer:
                Release.update(OWN_NEEDS[app])
            continue
        if app in newer:
            Winget.change(
                [
                    "winget",
                    "upgrade",
                    "--id",
                    app,
                    "-e",
                    "--silent",
                    "--accept-package-agreements",
                    "--accept-source-agreements",
                    "--disable-interactivity",
                ],
                f"updating {app}",
            )


# The open programs an update of a part changes: the program the part installs, and the programs it needs that have updates
def restart_targets(c, itself, newer):
    targets = [restart.need_target(app, own_folder(OWN_NEEDS.get(app))) for app in c.needs if app in newer]
    if itself and c.spec.kind in ("flatpak", "winget", "release"):
        targets.append(restart.package_target(c.key, c.name, c.spec.target, own_folder(c)))
    return targets


# The folder of the suite's own copy, so a restart only closes that copy and never the one the owner runs
def own_folder(c):
    return Release.folder(c) if c is not None and c.spec.kind == "release" and Release.own(c) else ""


def outdated(components=None):
    kinds, needs = each(
        lambda work: work(), (lambda: kinds_outdated(components), lambda: timed_check("checking package updates", lambda: needs_outdated(components)))
    )
    return kinds | needs


# Rewrites the suite's Steam shortcuts whose launch lines no longer match where the programs are now
def repoint_steam():
    c = BY_KEY.get("steam-games")
    if not c or not is_enabled(c):
        return []
    import steam_games

    # Where programs are was cached before the updates moved them, and with the old paths nothing looked stale
    steam_games.find_exe.cache_clear()
    try:
        moved = steam_games.stale()
        added = not moved and steam_games.new_apps()
        pads = not moved and not added and steam_games.pads_missing()
        if moved:
            print(f"Updating the Steam shortcuts for the new location of {', '.join(moved)}")
        elif added:
            print(f"Adding {', '.join(added)} to Steam")
        elif pads:
            print("Giving the games the Nintendo pad layout")
        if moved or added or pads:
            # Steam can't be closed from inside its own running shortcut (BUG-31), so this waits for that to end
            if steam_games.in_update_shortcut():
                start_repoint_later()
                print("The Steam shortcuts update once this window closes")
                return []
            steam_games.apply(str(steam_games.MANIFEST), art=bool(steam_games.pending()))
    except (RuntimeError, OSError, ValueError) as e:
        return [f"{c.name}: {e}"]
    return []


# Parts whose switch closes Steam for a moment
CLOSES_STEAM = ("steam-games", "remote-play-off")
REPOINT_PID = SHARE / "steam-repoint.pid"
REPOINT_WAIT = 15 * 60


def start_repoint_later():
    python = Path(sys.executable).with_name("pythonw.exe") if WINDOWS else Path(sys.executable)
    restart.start_outside_job([str(python), str(Path(__file__).with_name("htpc_suite.py")), "--repoint-steam"], str(SHARE))


def _repoint_note(text):
    try:
        with open(SHARE / "steam-update.log", "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")
    except OSError:
        pass


# Runs outside the update shortcut's session and rewrites the shortcuts once Steam has no game open. An update can ask
# for this more than once, and only the first one stays
def repoint_when_steam_is_free(wait=None):
    import steam_games

    # Inherited from the shortcut that started this, which has ended by the time the shortcuts are written
    os.environ.pop("SteamGameId", None)
    try:
        other = int(REPOINT_PID.read_text().strip())
        if other != os.getpid() and restart.alive(other):
            return 0
    except (OSError, ValueError):
        pass
    REPOINT_PID.write_text(str(os.getpid()))
    try:
        end = time.monotonic() + (REPOINT_WAIT if wait is None else wait)
        while steam_games.game_running():
            if time.monotonic() >= end:
                _repoint_note("A game stayed open, so the Steam shortcuts update with the next update")
                return 1
            time.sleep(2)
        time.sleep(restart.STEAM_SETTLE)
        problems = repoint_steam()
        for p in problems:
            _repoint_note(f"Couldn't update {p}")
        if not problems:
            _repoint_note("Steam shortcuts checked after the update")
        return 1 if problems else 0
    finally:
        REPOINT_PID.unlink(missing_ok=True)


# Hands a command that closes Steam to a process outside Steam's session, for HTPC Settings, which Steam runs as a game
def run_when_steam_is_free(argv, stdin=""):
    fd, job = tempfile.mkstemp(prefix="steam-job-", suffix=".json", dir=SHARE)
    with open(fd, "w", encoding="utf-8") as f:
        json.dump({"argv": argv, "stdin": stdin}, f)
    python = Path(sys.executable).with_name("pythonw.exe") if WINDOWS else Path(sys.executable)
    restart.start_outside_job([str(python), str(Path(__file__).with_name("htpc_suite.py")), "--steam-job", job], str(SHARE))


# Runs that command once Steam has no game open, and says so when it couldn't
def finish_steam_job(job, wait=None):
    import save_sync
    import steam_games

    os.environ.pop("SteamGameId", None)
    data = read_json(Path(job))
    Path(job).unlink(missing_ok=True)
    if not data.get("argv"):
        return 1
    end = time.monotonic() + (REPOINT_WAIT if wait is None else wait)
    while steam_games.game_running():
        if time.monotonic() >= end:
            error = "A game stayed open, so nothing was changed"
            break
        time.sleep(1)
    else:
        time.sleep(restart.STEAM_SETTLE)
        done = run([sys.executable, *data["argv"]], input=data["stdin"])
        lines = ((done.stdout or "") + (done.stderr or "")).strip().splitlines()
        error = "" if done.returncode == 0 else lines[-1] if lines else f"exit code {done.returncode}"
    _repoint_note(f"Couldn't finish the change from HTPC Settings: {error}" if error else "Finished the change from HTPC Settings")
    if error:
        save_sync.tell("The change from HTPC Settings didn't finish", error, ["Open HTPC Settings and try again."])
    return 1 if error else 0


# The installer notes the git checkout and commit it installed from so the suite can tell when it is behind
SOURCE = SHARE / "source.json"
# git must never stop to ask for a login while running in the background
GIT_QUIET = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}


def read_source():
    try:
        return json.loads(SOURCE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def source():
    src = read_source()
    if not src.get("repo") or not src.get("commit"):
        raise SuiteError("the installer didn't record a git checkout, so run it again from a git clone of the htpc repo")
    return src


# Git's own variables, which git sets for hooks, would point every command at that repo instead of the one given with -C.
# Unit tests run from the pre-commit hook in a linked worktree once committed into the real repo that way
GIT_CONTEXT = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR", "GIT_PREFIX")


def git(repo, *args, **kw):
    exe = which("git")
    if not exe:
        raise SuiteError("git isn't installed, so install it and try again")
    env = {k: v for k, v in os.environ.items() if k not in GIT_CONTEXT}
    return check([exe, "-C", repo, *args], f"git {args[0]}", env={**env, **GIT_QUIET}, **kw)


# Counts the commits in a checkout or on its upstream branch that the installed copy does not have yet
# A version that failed to install and was rolled back isn't offered again, and the next newer one is
UPDATE_SKIP = SHARE / "update-skip.json"


def update_skipped(repo, ref):
    commit = read_json(UPDATE_SKIP).get(repo)
    return bool(commit) and git(repo, "rev-parse", ref).stdout.strip() == commit


def commits_behind(src):
    try:
        timed_check("checking for a suite update", lambda: git(src["repo"], "fetch", "--quiet", "--tags", "--force", timeout=90))
    except subprocess.TimeoutExpired:
        raise SuiteError("checking for a suite update took over 90 seconds, so check the network and try again")
    if update_skipped(src["repo"], "@{u}"):
        return 0
    return int(git(src["repo"], "rev-list", "--count", "HEAD", "@{u}", f"^{src['commit']}").stdout.strip() or 0)


# Stable follows release tags through the stable branch, and Nightly follows the nightly branch. Stable is the default
CHANNELS = {"stable": "stable", "nightly": "nightly"}
# Versions before 0.5.1 followed main, so a checkout still there moves to its channel too
CHANNEL_BRANCHES = {*CHANNELS.values(), "main"}
CHANNEL_FILE = SHARE / "update-channel"
# While this file is there, the suite looks for updates only when someone asks it to
UPDATES_PAUSED = SHARE / "updates-paused"


# With no choice saved a build follows the channel it was built for, since a Nightly install can't update from Stable
def update_channel():
    try:
        name = CHANNEL_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        name = read_source().get("build", {}).get("channel", "stable")
    return name if name in CHANNELS else "stable"


def set_update_channel(name):
    if name not in CHANNELS:
        raise SuiteError(f"{name} isn't an update channel. Use {' or '.join(CHANNELS)}")
    CHANNEL_FILE.parent.mkdir(parents=True, exist_ok=True)
    CHANNEL_FILE.write_text(name + "\n", encoding="utf-8")


def updates_paused():
    return UPDATES_PAUSED.exists()


def pause_updates(on):
    if on:
        UPDATES_PAUSED.touch()
    else:
        UPDATES_PAUSED.unlink(missing_ok=True)


# The branch this checkout has to move to for its channel. A feature branch is someone's work, so it stays where it is
def channel_move(repo):
    branch = git(repo, "branch", "--show-current").stdout.strip()
    want = CHANNELS[update_channel()]
    return want if branch in CHANNEL_BRANCHES and branch != want else ""


# Builds CI publishes for each channel, signed with the CI release key. Stable is the newest release, Nightly a release
# its tag moves along
SUITE_BUILDS = os.environ.get("HTPC_SUITE_BUILDS", "https://github.com/jsphgei-dot/htpc-suite/releases")
BUILD_PATHS = {"stable": "latest/download", "nightly": "download/nightly-build"}
SUITE_ARCHIVE = "htpc-suite.tar.gz"


def build_url(name, channel=None):
    return f"{SUITE_BUILDS}/{BUILD_PATHS[channel or update_channel()]}/{name}"


# False when the channel has no build published yet, and None when that couldn't be checked
def channel_released(channel):
    try:
        fetch_json(build_url("BUILD.json", channel), timeout=10)
        return True
    except urllib.error.HTTPError as e:
        return False if e.code == 404 else None
    except (OSError, ValueError):
        return None


# The suite's own copy follows builds, and so does an older git copy there, which the next update turns into a build
def from_builds(src):
    return bool(src.get("build")) or Path(src["repo"]) == SHARE / "source"


# Commits the channel's build has past the installed one. A newer installed build stays until its channel catches up
def build_behind(src):
    try:
        info = fetch_json(build_url("BUILD.json"))
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise SuiteError(f"couldn't check for a suite update ({e}), so check the network and try again")
        raise SuiteError(f"no {update_channel().capitalize()} release is available yet, so choose another update channel in Settings")
    except (OSError, ValueError) as e:
        raise SuiteError(f"couldn't check for a suite update ({e}), so check the network and try again")
    if info.get("commit") in (src["commit"], read_json(UPDATE_SKIP).get(src["repo"])):
        return 0
    count = src["build"]["count"] if src.get("build") else int(git(src["repo"], "rev-list", "--count", "HEAD").stdout)
    return max(0, int(info.get("count", 0)) - int(count))


def signed_suite(path, sig):
    with open(path, "rb") as f:
        command = [ssh_keygen(), "-Y", "verify", "-f", str(RELEASE_SIGNERS), "-I", "htpc-ci-release", "-n", "htpc-suite", "-s", str(sig)]
        return subprocess.run(command, stdin=f, capture_output=True).returncode == 0


# Downloads the channel's build, checks its signature against the installed release keys and unpacks it beside FOLDER
def fetch_build(folder):
    work = SHARE / "downloads" / "suite"
    shutil.rmtree(work, ignore_errors=True)
    try:
        download(build_url(SUITE_ARCHIVE + ".sig"), work / "sig")
        download(build_url(SUITE_ARCHIVE), work / SUITE_ARCHIVE)
        if not signed_suite(work / SUITE_ARCHIVE, work / "sig"):
            raise SuiteError("the suite update isn't signed by a trusted key, so it wasn't installed")
        new = Path(folder).with_name(Path(folder).name + ".new")
        shutil.rmtree(new, ignore_errors=True)
        with tarfile.open(work / SUITE_ARCHIVE) as archive:
            archive.extractall(new, filter="data")
        return new
    except OSError as e:
        raise SuiteError(f"couldn't download the suite update ({e}), so check the network and try again")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def suite_behind():
    src = source()
    if from_builds(src):
        return build_behind(src)
    want = channel_move(src["repo"])
    if not want:
        return commits_behind(src)
    git(src["repo"], "fetch", "--quiet", "--tags", "--force")
    target = f"refs/remotes/origin/{want}"
    if not git(src["repo"], "for-each-ref", "--format=%(objectname)", target).stdout.strip():
        return 0
    if update_skipped(src["repo"], target):
        return 0
    # Anything here the channel doesn't have yet means this build is newer, and going back could break what it changed
    if int(git(src["repo"], "rev-list", "--count", "HEAD", f"^{target}").stdout.strip() or 0):
        return 0
    return int(git(src["repo"], "rev-list", "--count", target, f"^{src['commit']}").stdout.strip() or 0)


def move_to_channel(repo):
    want = channel_move(repo)
    if not want:
        return
    if git(repo, "for-each-ref", "--format=%(refname)", f"refs/heads/{want}").stdout.strip():
        git(repo, "switch", "--quiet", want)
    else:
        git(repo, "switch", "--quiet", "--track", f"origin/{want}")


# The installer writes how a tray started update went here, and the tray app shows it once
UPDATE_LOG = SHARE / "suite-update.log"
UPDATE_RESULT = SHARE / "suite-update.result"
# Parts that failed in the same Update now. The installer restarts the tray, so without this the new tray only showed
# "HTPC Suite updated" and the failure was lost
UPDATE_PROBLEMS = SHARE / "suite-update.problems"


# The Steam update window asks to stop through a file only its own update is told about. Parts are only checked between
# steps, so a cancel never leaves one half installed
def update_cancelled():
    path = os.environ.get("HTPC_UPDATE_CANCEL")
    return bool(path) and os.path.exists(path)


def save_update_problems(problems):
    if problems:
        UPDATE_PROBLEMS.write_text("".join(f"Couldn't update {p}\n" for p in problems), encoding="utf-8")
    else:
        UPDATE_PROBLEMS.unlink(missing_ok=True)


def take_update_result():
    try:
        text = UPDATE_RESULT.read_text(encoding="utf-8-sig").strip()
    except OSError:
        return None
    UPDATE_RESULT.unlink(missing_ok=True)
    try:
        problems = UPDATE_PROBLEMS.read_text(encoding="utf-8").strip()
    except OSError:
        problems = ""
    UPDATE_PROBLEMS.unlink(missing_ok=True)
    return f"{problems}\n{text}" if problems else text


# The keys allowed to sign Stable releases, from the version already installed so an update can't vouch for itself
RELEASE_SIGNERS = Path(__file__).with_name("release-signers")


def check_release_signature(repo):
    if update_channel() != "stable" or git(repo, "branch", "--show-current").stdout.strip() not in CHANNEL_BRANCHES:
        return
    try:
        lines = RELEASE_SIGNERS.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    if not any(line.strip() and not line.startswith("#") for line in lines):
        return
    tags = git(repo, "tag", "--points-at", "refs/remotes/origin/stable", "--list", "v[0-9]*.[0-9]*.[0-9]*").stdout.split()
    for tag in tags:
        args = ["git", "-C", repo, "-c", "gpg.format=ssh", "-c", f"gpg.ssh.allowedSignersFile={RELEASE_SIGNERS}", "verify-tag", tag]
        if run(args).returncode == 0:
            return
    raise SuiteError("The new Stable release isn't signed by a trusted key, so it wasn't installed")


# Starts the installer under a guard that goes back to the version in `before` if the update fails
def start_guarded(before, command, swap=None):
    repos = [{"repo": repo, "branch": branch, "from": old, "to": git(repo, "rev-parse", "HEAD").stdout.strip()} for repo, branch, old in before]
    health = (
        [str(SHARE / "venv/Scripts/python.exe"), str(SHARE / "htpc_suite.py"), "--list"]
        if WINDOWS
        else [str(HOME / ".local/bin/htpc-suite"), "--list"]
    )
    plan = UPDATE_LOG.with_name("suite-update-plan.json")
    write_json(
        plan,
        {
            "repos": repos,
            "swap": swap,
            "command": command,
            "health": health,
            "log": str(UPDATE_LOG),
            "result": str(UPDATE_RESULT),
            "skip": str(UPDATE_SKIP),
            "events": str(SHARE / "steam-input-events.jsonl"),
        },
    )
    UPDATE_LOG.write_text("", encoding="utf-8")
    guard = [sys.executable, str(Path(__file__).with_name("update_guard.py")), str(plan)]
    if WINDOWS:
        subprocess.Popen(
            guard,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    else:
        # Its own session keeps the update going when the installer stops the tray app that started it
        subprocess.Popen(guard, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


# Fast forwards main or moves its local commits to a wip branch and resets main to its upstream
# The branch is never pushed since the repo is public
def fast_forward(repo):
    if git(repo, "rev-list", "--count", "@{u}..HEAD").stdout.strip() == "0":
        git(repo, "merge", "--ff-only", "--quiet", "@{u}")
        return
    branch = time.strftime("wip/auto-%Y%m%d-%H%M%S")
    git(repo, "branch", branch)
    print(f"Saved the local commits in {repo} to its branch {branch}")
    git(repo, "reset", "--hard", "--quiet", "@{u}")


# What each add-on has that is newer than its installed files, by key, and why any couldn't be checked
def add_ons_behind():
    behind, problems = {}, []
    for a in add_ons.ADD_ONS:
        try:
            newer = a.behind()
        except (SuiteError, OSError) as e:
            problems.append(f"Couldn't check for {a.name} updates: {e}")
            continue
        if newer:
            behind[a.key] = f"{a.name} ({newer})"
    return behind, problems


# Pulls the checkouts that are behind and reruns the installer, which restarts the tray app on the new code
def update_suite():
    src = source()
    behind = suite_behind()
    newer, problems = add_ons_behind()
    for problem in problems:
        print(problem)
    if not behind and not newer:
        print("HTPC Suite is up to date")
        return False
    pulled = [a for a in add_ons.ADD_ONS if a.key in newer and a.repo()]
    build = behind and from_builds(src)
    repos = ([src["repo"]] if behind and not build else []) + [a.repo() for a in pulled]
    for repo in repos:
        if git(repo, "status", "--porcelain", "--untracked-files=no").stdout.strip():
            raise SuiteError(f"{repo} has uncommitted changes, so commit or put them aside and update again")
    # A part linked to its checkout changes as the checkout moves on, so it restarts here instead of in the installer
    moving = [BY_KEY[key] for a in pulled for key in a.parts if key in BY_KEY and linked(BY_KEY[key])]
    if behind and not build:
        check_release_signature(src["repo"])
    new = fetch_build(src["repo"]) if build else None
    before = [(repo, git(repo, "branch", "--show-current").stdout.strip(), git(repo, "rev-parse", "HEAD").stdout.strip()) for repo in repos]
    # The last safe place to stop, since the checkouts move and the installer starts after this
    if update_cancelled():
        print("Stopped before installing HTPC Suite")
        return False
    print(PAST_SAFE_POINT, flush=True)
    swap = None
    if new:
        swap = {"dir": src["repo"], "old": src["repo"] + ".old", "to": json.loads((new / "BUILD.json").read_text(encoding="utf-8"))["commit"]}
        shutil.rmtree(swap["old"], ignore_errors=True)
        os.replace(src["repo"], swap["old"])
        os.replace(new, src["repo"])
    with restart.restarting([t for c in moving for t in file_targets(c)]):
        for repo in repos:
            if repo == src["repo"]:
                move_to_channel(repo)
            fast_forward(repo)
    UPDATE_RESULT.unlink(missing_ok=True)
    if WINDOWS:
        command = [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-WindowStyle",
            "Hidden",
            "-File",
            str(Path(src["repo"]) / "windows/install.ps1"),
            "-NoUpdate",
            "-FromTray",
        ]
    else:
        command = ["bash", str(Path(src["repo"]) / "linux/install.sh"), "--from-tray"]
    start_guarded(before, command, swap)
    what = ([f"{behind} new HTPC Suite change{'s' if behind != 1 else ''}"] if behind else []) + list(newer.values())
    print(f"Installing {' and '.join(what)}, and HTPC Suite restarts in a moment")
    return True


# Updates every switched on part that is behind, or only the given keys, then keeps Steam pointed at them
def update(keys=None, confirmed=False):
    problems = []
    components = [BY_KEY[k] for k in keys if k in BY_KEY] if keys else None
    kinds, needs = kinds_outdated(components), needs_outdated(components)
    newer = newer_packages() if needs else set()
    for key in sorted(kinds | needs):
        if update_cancelled():
            print("Stopped before the next part")
            break
        c = BY_KEY[key]
        if not confirmed and key in kinds and existing_change(c, "update"):
            print(
                f"Skipped {c.name} because the update changes a program that was installed before HTPC Suite. "
                "Update it from HTPC Suite on the desktop."
            )
            continue
        try:
            with restart.restarting(restart_targets(c, key in kinds, newer if key in needs else ())):
                if key in needs:
                    update_needs(c, newer)
                if key in kinds:
                    KINDS[c.spec.kind].update(c)
            print(f"{c.name} updated")
        except (SuiteError, OSError, RuntimeError) as e:
            problems.append(f"{c.name}: {e}")
    # An update may have installed a program that a part's Start menu entry names (BUG-33)
    for key in sorted(kinds | needs):
        c = BY_KEY[key]
        kind = KINDS[c.spec.kind]
        if kind.launcher_names_programs and kind.state(c):
            try:
                kind.add_launcher(c)
            except (SuiteError, OSError) as e:
                problems.append(f"{c.name}: {e}")
    return problems + repoint_steam()


def release_configs():
    for dest, digest in read_json(LEDGER).get("configs", {}).items():
        p = Path(dest)
        if p.exists() and _digest(p) == digest:
            p.unlink()


# Puts every component back how it was before the suite first changed it
def reset():
    problems = []
    states = all_states()
    for key, before in read_json(LEDGER).get("before", {}).items():
        c = BY_KEY.get(key)
        if not c or KINDS[c.spec.kind].released or states[key] == before:
            continue
        try:
            with logged_change(c, before):
                if before:
                    KINDS[c.spec.kind].enable(c, {})
                else:
                    KINDS[c.spec.kind].disable(c)
                    remove_own_needs(c)
        except (SuiteError, OSError) as e:
            problems.append(f"{c.name}: {e}")
    import virtual_screen

    # Sunshine stays with a reset, but its display driver is part of Windows and goes
    try:
        virtual_screen.remove()
    except SuiteError as e:
        problems.append(f"Virtual screen: {e}")
    release_user_files()
    release_configs()
    return problems


# Adds an add-on's part, and the class that handles it when it brings its own
def add_part(c, kind=None):
    if kind:
        KINDS[c.spec.kind] = kind
    COMPONENTS.append(c)
    if not c.spec:
        return
    AVAILABLE.append(c)
    BY_KEY[c.key] = c
    if not c.program:
        SCRIPTS.append(c)
    if c.group not in GROUPS:
        GROUPS.append(c.group)


add_ons.load(sys.modules[__name__])
