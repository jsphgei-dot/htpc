# Components of the htpc suite and how to switch each one on or off on Linux and Windows
import configparser
import functools
import getpass
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from suite_common import CONFIG, HOME, LOCALAPPDATA, SHARE, WINDOWS, download, installed_flatpaks, read_json, write_json

FILES = SHARE / "files"
OWNED = SHARE / "owned"
LEDGER = SHARE / "ledger.json"
HELPER = str(SHARE / "htpc-suite-helper.ps1") if WINDOWS else "/usr/local/libexec/htpc-suite-helper"
BACKUP = ".htpc-suite.bak"
FLATHUB = "https://dl.flathub.org/repo/flathub.flatpakrepo"
GITHUB_API = os.environ.get("HTPC_SUITE_GITHUB_API", "https://api.github.com")
BIOS_NOTE = "Needs USB wake from S3 sleep enabled in the BIOS or UEFI setup"
EMUDECK_NOTE = "Needs EmuDeck for its launchers in ~/Emulation/tools/launchers"
HOOK_LINE = '[ -f "$HOME/.config/EmuDeck/htpc-couch.sh" ] && . "$HOME/.config/EmuDeck/htpc-couch.sh"  # htpc-suite'
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
ROM_SHARE_LINK = HOME / "Emulation/roms-share"
CONTROLLERS = r"controller|xbox|gamepad|xinput|game pad"
USER_RELOAD = ("systemctl", "--user", "daemon-reload")


@dataclass(frozen=True)
class Param:
    name: str
    prompt: str
    secret: bool = False
    required: bool = True
    unless_exists: Path = None

    def wanted(self):
        return not (self.unless_exists and self.unless_exists.exists())


SHARE_PARAMS = (
    Param("server", "Server name or IP address"),
    Param("share", "Share name"),
    Param("username", "User name"),
    Param("password", "Password", secret=True),
)
SGDB_KEY = Param("sgdb_key", "SteamGridDB API key (optional, from steamgriddb.com/profile/preferences/api)",
                 secret=True, required=False, unless_exists=CONFIG / "steamgriddb.key")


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

    @property
    def spec(self):
        return self.windows if WINDOWS else self.linux

    @property
    def program(self):
        return self.group == "Programs"

    @property
    def params(self):
        return [p for p in self.spec.params if p.wanted()]


def flatpak(app, *overrides):
    return Spec("flatpak", app, overrides=("--filesystem=~/Emulation",) + overrides)


# Steam drops a game's controller layout when a native Wayland window opens, so these run through XWayland
XWAYLAND = ("--nosocket=wayland", "--socket=x11")


def winget(app):
    return Spec("winget", app)


DOLPHIN = ".var/app/org.DolphinEmu.dolphin-emu/config/dolphin-emu"
SETTINGS_FILES = (
    ("Dolphin.ini", f"{DOLPHIN}/Dolphin.ini", 0o644),
    ("GCPadNew.ini", f"{DOLPHIN}/GCPadNew.ini", 0o644),
    ("Hotkeys.ini", f"{DOLPHIN}/Hotkeys.ini", 0o644),
    ("WiimoteNew.ini", f"{DOLPHIN}/WiimoteNew.ini", 0o644),
    ("melonDS.toml", ".var/app/net.kuribo64.melonDS/config/melonDS/melonDS.toml", 0o644),
    ("PCSX2.ini", ".var/app/net.pcsx2.PCSX2/config/PCSX2/inis/PCSX2.ini", 0o600),
    ("qt-config.ini", ".config/azahar-emu/qt-config.ini", 0o644),
    ("settings.xml", ".config/Cemu/settings.xml", 0o644),
    ("controller0.xml", ".config/Cemu/controllerProfiles/controller0.xml", 0o644),
    (None, "Applications/pcsx2-Qt.AppImage", 0o755),
    (None, "Applications/azahar.AppImage", 0o755),
    (None, "Applications/Cemu.AppImage", 0o755),
)

COMPONENTS = [
    Component(
        "switchfin", "Switchfin", "Jellyfin client built for controllers", "Programs",
        Spec("flatpak", "fun.dragonfly.switchfin"), winget("dragonflylee.switchfin"),
    ),
    Component(
        "retroarch", "RetroArch", "NES, SNES, N64 and Game Boy Advance cores", "Programs",
        flatpak("org.libretro.RetroArch", *XWAYLAND), winget("Libretro.RetroArch"),
    ),
    Component(
        "dolphin", "Dolphin", "GameCube and Wii", "Programs",
        flatpak("org.DolphinEmu.dolphin-emu"), winget("DolphinEmulator.Dolphin"),
    ),
    Component(
        "melonds", "melonDS", "Nintendo DS", "Programs",
        flatpak("net.kuribo64.melonDS", *XWAYLAND), winget("melonDS.melonDS"),
    ),
    Component(
        "azahar", "Azahar", "Nintendo 3DS", "Programs",
        flatpak("org.azahar_emu.Azahar", "--filesystem=xdg-config/azahar-emu", "--filesystem=xdg-data/azahar-emu", *XWAYLAND),
        winget("AzaharEmu.Azahar"),
    ),
    Component(
        "pcsx2", "PCSX2", "PlayStation 2", "Programs",
        flatpak("net.pcsx2.PCSX2", "--nofilesystem=xdg-config/PCSX2", *XWAYLAND), winget("PCSX2Team.PCSX2"),
    ),
    Component(
        "cemu", "Cemu", "Wii U", "Programs",
        flatpak("info.cemu.Cemu", "--filesystem=xdg-config/Cemu", "--filesystem=xdg-data/Cemu", "--filesystem=xdg-cache/Cemu", *XWAYLAND),
        winget("Cemu.Cemu"),
    ),
    Component(
        "srm", "Steam ROM Manager", "Adds games to Steam by scanning the roms folders", "Programs",
        Spec("appimage", "SteamGridDB/steam-rom-manager", asset=r"^Steam-ROM-Manager-[0-9.]+\.AppImage$",
             dest="Emulation/tools/Steam-ROM-Manager.AppImage"),
        winget("SteamGridDB.RomManager"),
        note="Optional since Steam game shortcuts does the same from a pinned list",
    ),
    Component(
        "rom-share", "Shared ROM folder", "Mounts a network share at ~/Emulation/roms-share whenever it is used", "Games",
        Spec("rom-share-mount", params=SHARE_PARAMS), Spec("rom-share-link", params=SHARE_PARAMS),
        note="Asks for the server, share name and login" + (" and needs Developer Mode for the folder link" if WINDOWS else ""),
    ),
    Component(
        "rom-links", "ROM library links", "Links games on the shared folder into the EmuDeck roms folders every 15 minutes", "Games",
        Spec("user-unit", "rom-links.timer"),
        Spec("user-task", "HTPC ROM links", command='"{pythonw}" "{share}/rom_links.py"'),
        note="Rules live in ~/.config/htpc-suite/rom-links.toml" + (" and links need Developer Mode" if WINDOWS else ""),
    ),
    Component(
        "steam-games", "Steam game shortcuts", "Adds every linked game to Steam with pinned titles and art", "Games",
        Spec("steam-games", params=(SGDB_KEY,)), Spec("steam-games", params=(SGDB_KEY,)),
        note="Closes Steam while it writes. Art downloads need a free SteamGridDB API key",
    ),
    Component(
        "emulator-settings", "Emulator settings", "Controller, display and path settings for the six emulators", "Games",
        Spec("user-files", files=SETTINGS_FILES, settings=True),
        note="Moves EmuDeck AppImages of PCSX2, Azahar and Cemu aside so their flatpaks run",
    ),
    Component(
        "window-rules", "Emulator window rules", "Puts games fullscreen on the TV and DS, 3DS and GamePad bottom screens on the laptop panel", "Games",
        Spec("kwin-rules", ".config/kwinrulesrc", asset="htpc-window-rules.kwinrules"),
        note="KDE Plasma only. The laptop panel sits to the right of the TV at 1920,0",
    ),
    Component(
        "emudeck-couch", "EmuDeck couch fixes", "Keeps Steam controller layouts in emulators and runs the phone bottom screen", "Games",
        Spec("emudeck-hook", ".config/EmuDeck/settings.sh", files=(("htpc-couch.sh", ".config/EmuDeck/htpc-couch.sh", 0o644),)),
        note=EMUDECK_NOTE,
    ),
    Component(
        "phone-screen", "Phone bottom screen", "Shows the DS, 3DS and GamePad bottom screen on a phone over VNC", "Games",
        Spec("user-files", files=(
            ("ds-bottom-screen", ".local/bin/ds-bottom-screen", 0o755),
            ("ds-phone-vnc", ".local/bin/ds-phone-vnc", 0o755),
            ("ds-phone-tap-relay", ".local/bin/ds-phone-tap-relay", 0o755),
            ("ds-phone-adb", ".local/bin/ds-phone-adb", 0o755),
            ("ds-phone-vnc.service", ".config/systemd/user/ds-phone-vnc.service", 0o644),
            ("enabled", ".config/ds-bottom-screen/enabled", 0o644),
        ), reload=USER_RELOAD),
        note="Needs the vnc-box distrobox and a VNC password from install.sh --vnc-box",
    ),
    Component(
        "srm-parsers", "Steam ROM Manager parsers", "The ten parsers that match the shared folder systems", "Games",
        Spec("user-files", files=(
            ("userConfigurations.json", ".config/steam-rom-manager/userData/userConfigurations.json", 0o644),
            ("userSettings.json", ".config/steam-rom-manager/userData/userSettings.json", 0o644),
        ), settings=True),
        note=EMUDECK_NOTE,
    ),
    Component(
        "es-de", "ES-DE emulator rules", "Custom ES-DE systems and the RetroArch wrapper that keeps ES-DE waiting", "Games",
        Spec("user-files", files=(
            ("es_systems.xml", "ES-DE/custom_systems/es_systems.xml", 0o644),
            ("es_find_rules.xml", "ES-DE/custom_systems/es_find_rules.xml", 0o644),
            ("retroarch-xcb-wrapper.sh", "bin/retroarch-xcb-wrapper.sh", 0o755),
        )),
    ),
    Component(
        "l3r3-quit", "L3 + R3 quit", "Pressing both sticks closes the focused window", "System",
        Spec("user-unit", "l3r3-quit.service"), Spec("task", "L3R3 Quit"),
    ),
    Component(
        "steam-autostart", "Steam Big Picture at login", "Starts Steam straight into Big Picture", "System",
        Spec("user-files", files=(("steam.desktop", ".config/autostart/steam.desktop", 0o644),)), Spec("run-key", "Steam"),
    ),
    Component(
        "youtube-tv-kiosk", "YouTube TV kiosk", "Lets the Steam shortcut start youtube.com/tv in kiosk mode Brave", "System",
        Spec("user-files", files=(
            ("youtube-tv-kiosk.sh", ".local/bin/youtube-tv-kiosk.sh", 0o755),
            ("youtube-tv-adlog", ".local/bin/youtube-tv-adlog", 0o755),
            ("inject.js", ".local/bin/inject.js", 0o644),
            ("sponsorblock-bridge.js", ".local/bin/sponsorblock-bridge.js", 0o644),
            ("sponsorblock-background.js", ".local/bin/sponsorblock-background.js", 0o644),
            ("youtube-tv.gamecontroller.amgp", "youtube-tv.gamecontroller.amgp", 0o644),
            ("ublock-origin", ".var/app/com.brave.Browser/data/ublock-origin", 0o755),
        )),
        Spec("user-files", files=(("youtube-tv-kiosk", "{localappdata}/Programs/youtube-tv-kiosk", 0o755),)),
        note="Needs Brave" + ("" if WINDOWS else " and AntiMicroX from Flathub"),
        needs=("Brave.Brave",) if WINDOWS else ("com.brave.Browser", "io.github.antimicrox.antimicrox"),
    ),
    Component(
        "autologin", "Autologin", "Logs straight into Plasma at boot", "System", Spec("autologin", "/etc/plasmalogin.conf"),
    ),
    Component(
        "usb-wake", "USB wake", "Lets USB devices wake this machine from sleep", "System",
        Spec("system-unit", "usb-wake.service"), note=BIOS_NOTE,
    ),
    Component(
        "controller-wake", "Controller wake rule", "Lets the wired controller wake this machine from sleep", "System",
        Spec("system-file", "/etc/udev/rules.d/99-controller-wakeup.rules"), Spec("elevated", CONTROLLERS), note=BIOS_NOTE,
    ),
    Component(
        "ballin-symlink", "Emulation drive link", "Links the external emulation drive to the path EmuDeck expects", "System",
        Spec("system-unit", "ballin-symlink.path"),
    ),
    Component(
        "powercap", "CPU power readings", "Lets performance overlays read CPU energy without root", "System",
        Spec("system-file", "/etc/udev/rules.d/99-powercap.rules"),
    ),
]

AVAILABLE = [c for c in COMPONENTS if c.spec]
BY_KEY = {c.key: c for c in AVAILABLE}
SCRIPTS = [c for c in AVAILABLE if not c.program]
GROUPS = [g for g in ("Programs", "Games", "System") if any(c.group == g for c in AVAILABLE)]


class SuiteError(Exception):
    pass


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def check(cmd, what, **kw):
    out = run(cmd, **kw)
    if out.returncode != 0:
        lines = (out.stderr or out.stdout).strip().splitlines()
        raise SuiteError(f"{what} failed: {lines[-1] if lines else f'exit {out.returncode}'}")
    return out


def dest_path(rel):
    return Path(rel.replace("{localappdata}", str(LOCALAPPDATA))) if rel.startswith("{") else HOME / rel


def unit_states(units, user=False):
    if not units:
        return {}
    lines = run(["systemctl"] + (["--user"] if user else []) + ["is-enabled", *units]).stdout.splitlines()
    return {u: s.strip() for u, s in zip(units, lines)}


def installed_winget():
    if not shutil.which("winget"):
        return set()
    out = SHARE / "winget-export.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    run(["winget", "export", "-o", str(out), "--accept-source-agreements", "--disable-interactivity"])
    try:
        data = json.loads(out.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return set()
    return {p["PackageIdentifier"] for s in data.get("Sources", []) for p in s.get("Packages", [])}


def installed_packages():
    return installed_winget() if WINDOWS else installed_flatpaks()


# Each kind answers for its own components and may batch them into one probe
class Kind:
    released = False

    @classmethod
    def states(cls, components):
        return {c.key: cls.state(c) for c in components}


def all_states(components=None):
    groups = {}
    for c in components or AVAILABLE:
        groups.setdefault(c.spec.kind, []).append(c)
    out = {}
    for kind, members in groups.items():
        out.update(KINDS[kind].states(members))
    return out


def is_enabled(c):
    return all_states([c])[c.key]


# Records the state a component had before the suite first changed it
def remember(c, before):
    ledger = read_json(LEDGER)
    if c.key not in ledger.setdefault("before", {}):
        ledger["before"][c.key] = before
        write_json(LEDGER, ledger)


def set_state(c, enable, params=None, before=None):
    before = is_enabled(c) if before is None else before
    if before == enable and not (enable and params):
        return
    remember(c, before)
    kind = KINDS[c.spec.kind]
    if enable:
        kind.enable(c, params or {})
    else:
        kind.disable(c)
    if is_enabled(c) != enable:
        raise SuiteError(f"{c.name} did not switch {'on' if enable else 'off'}")


def missing_needs(c):
    return sorted(set(c.needs) - installed_packages()) if c.needs else []


def _owned():
    try:
        return set(OWNED.read_text().splitlines())
    except OSError:
        return set()


def _save_owned(owned):
    OWNED.parent.mkdir(parents=True, exist_ok=True)
    OWNED.write_text("".join(f"{p}\n" for p in sorted(owned)))


def _remove(path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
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
        if c.spec.reload:
            run(list(c.spec.reload))

    @classmethod
    def enable(cls, c, params):
        cls.place(c, True)

    @classmethod
    def disable(cls, c):
        cls.place(c, False)


def file_components():
    return [c for c in SCRIPTS if c.spec.files and c.spec.kind in ("user-files", "emudeck-hook")]


def refresh_user_files():
    owned = _owned()
    for c in file_components():
        if c.spec.settings:
            continue
        for src, dest, mode in _files(c):
            if src is not None and (str(dest) in owned or _same(src, dest)):
                _remove(dest)
                _copy(src, dest, mode)
                owned.add(str(dest))
    _save_owned(owned)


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


class EmuDeckHook(Kind):
    @staticmethod
    def settings(c):
        return HOME / c.spec.target

    @classmethod
    def state(cls, c):
        try:
            return HOOK_LINE in cls.settings(c).read_text().splitlines()
        except OSError:
            return False

    @classmethod
    def enable(cls, c, params):
        settings = cls.settings(c)
        if not settings.exists():
            raise SuiteError("EmuDeck is not set up yet so there is no settings.sh to hook into")
        UserFiles.place(c, True)
        text = settings.read_text()
        settings.write_text(text + ("" if text.endswith("\n") else "\n") + HOOK_LINE + "\n")

    @classmethod
    def disable(cls, c):
        settings = cls.settings(c)
        if settings.exists():
            lines = [l for l in settings.read_text().splitlines() if l != HOOK_LINE]
            settings.write_text("\n".join(lines) + "\n")
        UserFiles.place(c, False)


class Package(Kind):
    @staticmethod
    def states(components):
        installed = installed_packages()
        return {c.key: c.spec.target in installed for c in components}


class Flatpak(Package):
    @staticmethod
    def enable(c, params):
        s = c.spec
        check(["flatpak", "remote-add", "--user", "--if-not-exists", "flathub", FLATHUB], "adding Flathub")
        check(["flatpak", "install", "--user", "-y", "--noninteractive", "flathub", s.target], f"installing {c.name}")
        if s.overrides:
            check(["flatpak", "override", "--user", *s.overrides, s.target], f"setting {c.name} folder access")

    @staticmethod
    def disable(c):
        for scope in ("--user", "--system"):
            if run(["flatpak", "uninstall", scope, "-y", "--noninteractive", c.spec.target]).returncode == 0:
                return
        raise SuiteError(f"uninstalling {c.name} failed")


class Winget(Package):
    @staticmethod
    def enable(c, params):
        check(["winget", "install", "--id", c.spec.target, "-e", "--silent", "--accept-package-agreements",
               "--accept-source-agreements", "--disable-interactivity"], f"installing {c.name}")

    @staticmethod
    def disable(c):
        check(["winget", "uninstall", "--id", c.spec.target, "-e", "--silent", "--disable-interactivity"], f"uninstalling {c.name}")


class AppImage(Kind):
    @staticmethod
    def state(c):
        return (HOME / c.spec.dest).exists()

    @staticmethod
    def enable(c, params):
        with urllib.request.urlopen(f"{GITHUB_API}/repos/{c.spec.target}/releases/latest", timeout=30) as r:
            assets = json.load(r).get("assets", [])
        asset = next((a for a in assets if re.match(c.spec.asset, a["name"])), None)
        if not asset:
            raise SuiteError(f"no {c.name} AppImage in its latest release")
        download(asset["browser_download_url"], HOME / c.spec.dest, mode=0o755)

    @staticmethod
    def disable(c):
        (HOME / c.spec.dest).unlink(missing_ok=True)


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


# Runs the root helper through pkexec or sudo on Linux and through a UAC prompt on Windows
def elevate(args, stdin=None):
    if WINDOWS:
        arglist = ",".join(f"'{a}'" for a in ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", f'"{HELPER}"', *args])
        script = f"$p = Start-Process powershell -Verb RunAs -Wait -PassThru -WindowStyle Hidden -ArgumentList {arglist}; exit $p.ExitCode"
        return check(["powershell", "-NoProfile", "-Command", script], "the elevated helper")
    graphical = os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")
    sudo = os.environ.get("HTPC_SUITE_SUDO") == "1" or not graphical or os.environ.get("SSH_CONNECTION")
    return check((["sudo"] if sudo else ["pkexec"]) + [HELPER, *args], "the system helper", input=stdin)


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
        return re.search(c.spec.target, run(["powercfg", "/devicequery", "wake_armed"]).stdout, re.I) is not None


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


class Autologin(SystemFile):
    @staticmethod
    def state(c):
        try:
            lines = Path(c.spec.target).read_text().splitlines()
        except OSError:
            return False
        section = None
        for line in (l.strip() for l in lines):
            if line.startswith("["):
                section = line
            elif section == "[Autologin]" and line.startswith("User="):
                return line.split("=", 1)[1] == getpass.getuser()
        return False


@functools.cache
def rom_share_units():
    escaped = run(["systemd-escape", "--path", os.path.realpath(ROM_SHARE_LINK)]).stdout.strip()
    return f"{escaped}.mount", f"{escaped}.automount"


def tailscale_peer(name):
    """Tailscale address of the device called name, ignoring case and dashes"""
    if not shutil.which("tailscale"):
        return None
    try:
        peers = json.loads(run(["tailscale", "status", "--json"]).stdout or "{}").get("Peer") or {}
    except ValueError:
        return None
    want = re.sub(r"[^a-z0-9]", "", name.lower())
    for p in peers.values():
        names = (p.get("HostName", ""), p.get("DNSName", "").split(".")[0])
        if any(re.sub(r"[^a-z0-9]", "", n.lower()) == want for n in names) and p.get("TailscaleIPs"):
            return p["TailscaleIPs"][0]
    return None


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
    print(f"{server} does not answer for file sharing right now, so the share opens once it does.{devices}", file=sys.stderr)
    return server


class RomShareMount(SystemFile):
    @staticmethod
    def state(c):
        automount = rom_share_units()[1]
        return unit_states([automount]).get(automount) in ("enabled", "generated")

    @staticmethod
    def enable(c, params):
        params = dict(params)
        params["server"] = find_share_host(params.get("server", "").strip().lstrip("/\\"))
        Elevated.enable(c, params)


# Merges the suite's KWin window rules into kwinrulesrc and takes only those back out
class KwinRules(Kind):
    @staticmethod
    def _load(path):
        cp = configparser.ConfigParser(interpolation=None, strict=False, delimiters=("=",))
        cp.optionxform = str
        if path.exists():
            cp.read(path)
        return cp

    @staticmethod
    def _rules(cp):
        names = cp.get("General", "rules", fallback="")
        return [n for n in (x.strip() for x in names.split(",")) if n]

    @classmethod
    def _ours(cls, c):
        return cls._load(FILES / c.key / c.spec.asset)

    @classmethod
    def state(cls, c):
        ours = [g for g in cls._ours(c).sections()]
        return bool(ours) and set(ours) <= set(cls._rules(cls._load(HOME / c.spec.target)))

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
        if not cp.has_section("General"):
            cp.add_section("General")
        cp["General"]["count"] = str(len(rules))
        cp["General"]["rules"] = ",".join(rules)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w") as f:
            cp.write(f, space_around_delimiters=False)
        for cmd in (["qdbus", "org.kde.KWin", "/KWin", "reconfigure"],
                    ["dbus-send", "--session", "--type=method_call", "--dest=org.kde.KWin", "/KWin", "org.kde.KWin.reconfigure"]):
            if shutil.which(cmd[0]) and run(cmd).returncode == 0:
                break

    @classmethod
    def enable(cls, c, params):
        if not (FILES / c.key / c.spec.asset).exists():
            raise SuiteError("nothing staged for it so rerun the installer")
        cls._write(c, True)

    @classmethod
    def disable(cls, c):
        cls._write(c, False)


class Task(Elevated):
    @staticmethod
    def state(c):
        return run(["schtasks", "/Query", "/TN", c.spec.target]).returncode == 0


class UserTask(Task):
    @staticmethod
    def enable(c, params):
        command = c.spec.command.format(pythonw=Path(sys.executable).with_name("pythonw.exe"), share=SHARE)
        check(["schtasks", "/Create", "/F", "/SC", "MINUTE", "/MO", "15", "/TN", c.spec.target, "/TR", command], f"scheduling {c.name}")

    @staticmethod
    def disable(c):
        check(["schtasks", "/Delete", "/F", "/TN", c.spec.target], f"removing {c.name}")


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
        import steam_games
        import winreg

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


class RomShareLink(Kind):
    @staticmethod
    def state(c):
        return ROM_SHARE_LINK.is_symlink() and os.readlink(ROM_SHARE_LINK).startswith("\\\\")

    @staticmethod
    def enable(c, params):
        server, share, user, password = (params.get(p.name, "") for p in SHARE_PARAMS)
        if not valid_share(server, share):
            raise SuiteError("the server or share name has characters a share path cannot have")
        check(["cmdkey", f"/add:{server}", f"/user:{user}", f"/pass:{password}"], "saving the share login")
        if os.path.lexists(ROM_SHARE_LINK):
            if not ROM_SHARE_LINK.is_symlink():
                raise SuiteError(f"{ROM_SHARE_LINK} already exists and is not a link")
            ROM_SHARE_LINK.unlink()
        ROM_SHARE_LINK.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(f"\\\\{server}\\{share}", ROM_SHARE_LINK, target_is_directory=True)
        except OSError as e:
            raise SuiteError(f"making the folder link failed so turn on Developer Mode ({e})")

    @staticmethod
    def disable(c):
        if ROM_SHARE_LINK.is_symlink():
            server = os.readlink(ROM_SHARE_LINK).lstrip("\\").split("\\")[0]
            ROM_SHARE_LINK.unlink()
            run(["cmdkey", f"/delete:{server}"])


def save_secret(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text.strip() + "\n")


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
            steam_games.apply(str(steam_games.MANIFEST))
        except RuntimeError as e:
            raise SuiteError(str(e))

    @staticmethod
    def disable(c):
        import steam_games

        try:
            steam_games.remove()
        except RuntimeError as e:
            raise SuiteError(str(e))


KINDS = {
    "user-files": UserFiles,
    "emudeck-hook": EmuDeckHook,
    "flatpak": Flatpak,
    "winget": Winget,
    "appimage": AppImage,
    "user-unit": UserUnit,
    "system-unit": SystemUnit,
    "system-file": SystemFile,
    "autologin": Autologin,
    "rom-share-mount": RomShareMount,
    "kwin-rules": KwinRules,
    "elevated": Elevated,
    "task": Task,
    "user-task": UserTask,
    "run-key": RunKey,
    "rom-share-link": RomShareLink,
    "steam-games": SteamGames,
}


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


# Places each editable config once and leaves it alone on later updates
def place_configs():
    ledger = read_json(LEDGER)
    placed = ledger.setdefault("configs", {})
    for src in sorted((FILES / "config").glob("*")):
        dest = CONFIG / src.name
        if not dest.exists():
            _copy(src, dest, 0o644)
            placed[str(dest)] = _digest(dest)
    write_json(LEDGER, ledger)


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
            if before:
                KINDS[c.spec.kind].enable(c, {})
            else:
                KINDS[c.spec.kind].disable(c)
        except (SuiteError, OSError) as e:
            problems.append(f"{c.name}: {e}")
    release_user_files()
    release_configs()
    return problems
