#!/usr/bin/env python3
# Writes Steam shortcuts and their art from a pinned manifest so titles and art never depend on fuzzy matching
import argparse
import base64
import contextlib
import functools
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path
from typing import Any

import text_vdf
import vdf
from suite_common import (
    CONFIG,
    HOME,
    LOCALAPPDATA,
    NO_WINDOW,
    PROGRAMS,
    SHARE,
    WINDOWS,
    download,
    durable_replace,
    each,
    expand,
    installed_flatpaks,
    read_json,
    read_link,
    toml_string,
    which,
    write_json,
)

MANIFEST = CONFIG / "steam-games.toml"
# The list as HTPC Suite ships it, which the installers stage for this PC's own copy
SHIPPED = SHARE / "files/config/steam-games.toml"
KEY_FILE = CONFIG / "steamgriddb.key"
RECORD = SHARE / "steam-games.json"
PENDING = SHARE / "steam-games-pending.json"
# The files that can't get a shortcut the tray already warned about
WARNED = SHARE / "steam-games-warned.json"
# The games someone chose to leave out of Steam on this PC, by account and appid
LEFT_OUT = CONFIG / "steam-games-left-out.json"
# Why a game has no shortcut, by the short word the code uses
WHY = {
    "program": "its emulator isn't installed on this PC",
    "console": "this PC has no way to start this console's games",
    "azahar": "it's a .cia file, which needs the newest Azahar from HTPC Suite",
    "unlinked": "it's on the shared folder but isn't linked on this PC",
    "offline": "the shared folder isn't connected",
    "gone": "its file is gone from the shared folder",
    "absent": "the shared folder doesn't have it",
    "left out": "you left it out on this PC",
    "deleted": "it was deleted in Steam",
    "waiting": "its shortcut hasn't been written yet",
    "collection": "it's missing from its Steam collection, which the next game scan with Steam closed fills again",
}
# Reasons that are someone's choice or leave nothing to fix here
QUIET = ("absent", "left out")
# Seconds Steam's collections file has to stay unchanged before games missing from it count as lost
COLLECTIONS_SETTLE = 60
# Present when new games are only looked for with the Manual scan button
NO_AUTO_SCAN = SHARE / "steam-games-no-auto-scan"
# A short hash of the key SteamGridDB last turned down, so the tray asks for a new key until the key changes
REJECTED = SHARE / "steamgriddb-rejected"
REJECTED_TEXT = (
    "SteamGridDB turned down the API key, so no new art was downloaded. Get a new key at "
    "steamgriddb.com/profile/preferences/api and add it in HTPC Suite"
)
CONSOLES = {
    "nes": "NES",
    "snes": "SNES",
    "n64": "N64",
    "gba": "GBA",
    "gb": "Game Boy",
    "gbc": "Game Boy Color",
    "nds": "DS",
    "n3ds": "3DS",
    "gc": "GameCube",
    "wii": "Wii",
    "wiiu": "Wii U",
    "ps2": "PS2",
    "psx": "PS1",
    "psp": "PSP",
    "switch": "Switch",
}
BACKUP = SHARE / "steam-games-backup"
# The Steam library collection every shortcut that isn't a console game goes in
APPS = "Apps"
# The Steam library collection each console's games go in
COLLECTIONS = {
    "nes": "NES",
    "snes": "SNES",
    "n64": "Nintendo 64",
    "gb": "Game Boy",
    "gbc": "Game Boy Color",
    "gba": "Game Boy Advance",
    "nds": "Nintendo DS",
    "n3ds": "Nintendo 3DS",
    "gc": "GameCube",
    "wii": "Wii",
    "wiiu": "Wii U",
    "switch": "Switch",
    "psx": "PlayStation",
    "ps2": "PlayStation 2",
    "psp": "PSP",
}
PLATFORM = "windows" if WINDOWS else "linux"
SGDB = os.environ.get("HTPC_SUITE_SGDB", "https://www.steamgriddb.com/api/v2")
ART = {
    "tall": ("p", "grids", "600x900,342x482,660x930"),
    "long": ("", "grids", "460x215,920x430"),
    "hero": ("_hero", "heroes", ""),
    "logo": ("_logo", "logos", ""),
    "icon": ("_icon", "icons", ""),
}
# winget's Links folders come first since portable programs keep the same path there across updates
WINDOWS_DIRS = [
    str(LOCALAPPDATA / "Microsoft/WinGet/Links"),
    "C:/Program Files/WinGet/Links",
    "C:/RetroArch-Win64",
    "C:/Program Files",
    "C:/Program Files (x86)",
    str(LOCALAPPDATA / "Programs"),
]


def steam_root():
    if WINDOWS:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            return Path(winreg.QueryValueEx(k, "SteamPath")[0])
    for p in (HOME / ".local/share/Steam", HOME / ".steam/steam", HOME / ".var/app/com.valvesoftware.Steam/data/Steam"):
        if (p / "userdata").is_dir():
            return p
    return HOME / ".local/share/Steam"


def accounts():
    return sorted(d for d in (steam_root() / "userdata").glob("*") if d.name.isdigit() and d.name != "0" and (d / "config").is_dir())


# An update can leave the old copy behind next to the new one, so the newest copy wins
# which also looks through the PATH Windows has saved now, since winget adds portable programs to it later
@functools.cache
def find_exe(name, suite=True):
    # The suite's own copy wins over the PATH and every shared install folder, so couch games never run the owner's
    # copy. Folders set aside during an update (.old, .remove) don't count. suite=False finds the shared copy, whose
    # data the suite's copy starts from
    if WINDOWS and suite:
        # AntiMicroX keeps its exe in a bin folder
        found = glob.glob(os.path.join(str(PROGRAMS), "*", name)) + glob.glob(os.path.join(str(PROGRAMS), "*", "bin", name))
        hits = [h for h in found if "." not in Path(h).relative_to(PROGRAMS).parts[0]]
        if hits:
            return max(hits, key=os.path.getmtime).replace("/", "\\")
    found = which(name)
    if found:
        return found
    for base in WINDOWS_DIRS:
        hits = glob.glob(os.path.join(base, "*", name)) + glob.glob(os.path.join(base, "*", "bin", name)) + glob.glob(os.path.join(base, name))
        if hits:
            return max(hits, key=os.path.getmtime).replace("/", "\\")
    return None


# Fills a launch template and returns None when a program it names is not installed
# A program named with exe? is optional, so the template is left out instead
def fill(template, values):
    missing, optional = [], []

    def sub(m):
        key = m.group(1)
        if key.startswith(("exe:", "exe?:")):
            name = key.split(":", 1)[1]
            exe = find_exe(name)
            if not exe:
                (optional if key.startswith("exe?") else missing).append(name)
            return exe or ""
        # A shortcut left behind by an add-on that is gone asks for values nobody has, so it is skipped
        if key not in values:
            missing.append(key)
        return values.get(key, "")

    out = re.sub(r"\{([^}]+)\}", sub, template)
    return None if missing else "" if optional else out


def template_values(m):
    values = {"launchers": m["launchers"], "home": str(HOME), "localappdata": str(LOCALAPPDATA)}
    import suite_core

    for a in suite_core.add_ons.ADD_ONS:
        values.update(a.template_values())
    return values


def load_manifest(path=MANIFEST):
    with open(path, "rb") as f:
        m = tomllib.load(f)
    m.setdefault("systems", {})
    m.setdefault("game", [])
    m.setdefault("app", [])
    m["roms"] = expand(m.get("roms", "~/Emulation/roms"))
    m["launchers"] = expand(m.get("launchers", "~/Emulation/tools/launchers"))
    # A console the suite learned after this PC's list was made still gets its shortcuts
    if Path(path) == MANIFEST:
        m["systems"] = {**shipped_systems(), **m["systems"]}
    return m


def shipped_systems():
    try:
        return tomllib.loads(SHIPPED.read_text(encoding="utf-8")).get("systems", {})
    except (OSError, ValueError):
        return {}


# The id a shortcut has on this machine. Steam Remote Play merges in the shortcuts of another PC signed in to the same
# account, and when one of them has the same id as a shortcut here, whichever Steam loads first takes the id. The other PC's
# shortcut then answers Play, so an app or a game tries to start on that PC. So Linux shortcuts get ids of their own,
# made from the manifest's id so every Linux machine agrees on them, and Windows keeps the manifest's ids
def local_id(appid):
    return appid if WINDOWS else linux_id(appid)


def linux_id(appid):
    return (zlib.crc32(f"linux:{appid}".encode()) & 0xFFFFFFFF) | 0x80000000


# The id the same game or app has on a PC with the other system
def twin_id(appid):
    return linux_id(appid) if WINDOWS else appid


OWN_INSTALLATION = "--installation=htpc-suite"
OWN_CONF = Path("/etc/flatpak/installations.d/htpc-suite.conf")


# The links in paths whose file is confirmed gone. A share that is away or fails to answer says nothing about its games
def dead_files(paths):
    import rom_links

    links = {p: read_link(p) for p in paths if os.path.islink(p)}
    try:
        conf = rom_links.load(rom_links.DEFAULT_CONFIG)
    except (OSError, ValueError):
        conf = None
    share = conf["share"] + os.sep if conf else ""
    mirrors = tuple(expand(d) + os.sep for d in (rom_links.STREAM, "~/Emulation/roms-share"))
    online = bool(conf) and rom_links.share_ready(conf["share"])

    def dead(path):
        target = links[path]
        mirror = next((x for x in (share, *mirrors) if x and target.startswith(x)), None)
        if mirror:
            if not online:
                return False
            target = share + target[len(mirror) :]
        try:
            os.stat(target)
        except (FileNotFoundError, NotADirectoryError):
            return True
        except OSError:
            return False
        return False

    return {p for p, gone in zip(links, each(dead, links)) if gone}


# Builds the shortcuts this machine can run as appid to shortcut fields plus the art pins
# With skipped, a dict, it also gets the reason of every game left out and links to missing files are left out
def wanted(m, skipped=None):
    values = template_values(m)
    specs = [x.get(PLATFORM, {}) for x in [*m["app"], *m["systems"].values()]]
    flatpaks = installed_flatpaks(strict=True) if any(s.get("flatpak") for s in specs) else set()
    runnable = lambda spec: spec and spec.get("flatpak", "") in flatpaks | {""}
    named = OWN_CONF.exists() and any(OWN_INSTALLATION in s.get("options", "") for s in specs)
    own = installed_flatpaks(OWN_INSTALLATION, strict=True) if named else set()

    # A shortcut naming the suite's copy runs the owner's until the suite has its own, so it never points at nothing
    def own_or_owners(spec):
        if OWN_INSTALLATION in spec.get("options", "") and spec.get("flatpak") not in own:
            return {**spec, "options": spec["options"].replace(f'"{OWN_INSTALLATION}" ', "")}
        return spec

    out = {}
    dead = dead_files([rom_path(m, g) for g in m["game"]]) if skipped is not None else set()
    for g in m["game"]:
        system = m["systems"].get(g["system"], {})
        spec = system.get(PLATFORM)
        rom = rom_path(m, g)
        why = "console" if not spec else "" if os.path.lexists(rom) and rom not in dead else "gone" if rom in dead else "unlinked"
        why = why or ("" if runnable(spec) else "program")
        if why:
            if skipped is not None:
                skipped[local_id(g["appid"])] = why
            continue
        entry = shortcut(g, spec, dict(values, rom=rom), system.get("category", ""))
        if entry:
            entry["collection"] = COLLECTIONS.get(g["system"], CONSOLES.get(g["system"], g["system"]))
            entry["steam_input"] = "2"
            entry["nintendo_pad"] = True
            if WINDOWS:
                through_play(entry["fields"])
            entry["manifest_id"] = g["appid"]
            entry["aliases"] = [local_id(a) for a in g.get("aliases", [])]
            out[local_id(g["appid"])] = entry
        elif skipped is not None:
            skipped[local_id(g["appid"])] = "program"
    for a in m["app"]:
        spec = a.get(PLATFORM)
        if not runnable(spec):
            continue
        entry = shortcut(a, own_or_owners(spec), values, a.get("category", ""))
        if entry:
            # AntiMicroX only sees the controller while Steam Input leaves it alone
            if "-AntiMicroX" in entry["fields"]["LaunchOptions"]:
                entry["steam_input"] = "0"
            entry["collection"] = APPS
            entry["manifest_id"] = a["appid"]
            out[local_id(a["appid"])] = entry
    return out


def rom_path(m, g):
    return os.path.join(m["roms"], *m["systems"].get(g["system"], {}).get("folder", g["system"]).split("/"), g["rom"])


# On Windows games start through play.py, which puts the emulator fullscreen and splits off the bottom screen onto a second screen
PLAY = SHARE / "play.py"
PYTHONW = SHARE / "venv/Scripts/pythonw.exe"


def through_play(fields):
    fields["LaunchOptions"] = f'"{PLAY}" {fields["exe"]} {fields["LaunchOptions"]}'.strip()
    fields["exe"] = f'"{PYTHONW}"'


def shortcut(item, spec, values, category):
    exe = fill(spec["exe"], values)
    options = fill(spec.get("options", ""), values)
    start = fill(spec.get("start", ""), values)
    if exe is None or options is None or start is None:
        return None
    program = exe.split('"')[1] if exe.startswith('"') else exe.split()[0]
    if os.path.isabs(program) and not os.path.exists(program):
        return None
    if not start:
        start = os.path.dirname(program)
    fields = {"appname": item["title"], "exe": exe, "StartDir": start, "LaunchOptions": options}
    return {"fields": fields, "category": category, "art": item.get("art", {}), "sgdb": item.get("sgdb"), "art_files": item.get("art_files")}


def new_entry(appid, w):
    return {
        "appid": vdf.signed(appid),
        "appname": "",
        "exe": "",
        "StartDir": "",
        "icon": "",
        "ShortcutPath": "",
        "LaunchOptions": "",
        "IsHidden": 0,
        "AllowDesktopConfig": 1,
        "AllowOverlay": 1,
        "OpenVR": 0,
        "Devkit": 0,
        "DevkitGameID": "",
        "DevkitOverrideAppID": 0,
        "LastPlayTime": 0,
        "FlatpakAppID": "",
        "sortas": "",
        "tags": {"0": w["category"]} if w["category"] else {},
    }


def key_of(entry, name):
    return next((k for k in entry if k.lower() == name.lower()), name)


def read_shortcuts(account):
    path = account / "config/shortcuts.vdf"
    data = vdf.loads(path.read_bytes()) if path.exists() else {}
    return path, data.get("shortcuts", {})


def write_shortcuts(path, shortcuts):
    ordered = {str(i): s for i, s in enumerate(shortcuts.values())}
    raw = vdf.dumps({"shortcuts": ordered})
    # Steam uploads any rewritten file to Steam Cloud and other PCs then see it as a conflict
    if path.exists() and path.read_bytes() == raw:
        return
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(raw)
    durable_replace(tmp, path)


def by_appid(shortcuts):
    return {vdf.unsigned(s["appid"]): k for k, s in shortcuts.items()}


# The label a duplicate name gets which is HTPC Suite for every app
def label(w):
    collection = w.get("collection")
    return collection if collection and collection != APPS else "HTPC Suite"


# A suite shortcut named like a shortcut of the owner's on the same account gets its collection after its name, as in
# "Wipeout 3 (Nintendo 3DS)", so the two tell apart in Steam. Steam keys a shortcut's layouts by its name, so everything
# placed for an account uses these names, and the label goes again once the owner's shortcut does
def for_account(want, shortcuts, mine):
    taken = {
        (s.get(key_of(s, "appname")) or "").lower()
        for appid, s in ((vdf.unsigned(s["appid"]), s) for s in shortcuts.values())
        if str(appid) not in mine and appid not in want
    }
    out = {}
    for appid, w in want.items():
        name = w["fields"]["appname"]
        if name.lower() in taken:
            w = dict(w, fields=dict(w["fields"], appname=f"{name} ({label(w)})"), title=name)
        out[appid] = w
    return out


# Lists a grid folder once and keys each art file by its name without the extension
class Grid:
    def __init__(self, path):
        self.path = path
        path.mkdir(parents=True, exist_ok=True)
        self.files = {}
        for f in path.iterdir():
            self.files.setdefault(f.name.rsplit(".", 1)[0], []).append(f)

    def get(self, stem):
        return sorted(self.files.get(stem, []))

    def replace(self, stem, new):
        self.files[stem] = [new]


def steam_running():
    if WINDOWS:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq steam.exe"], capture_output=True, text=True, **NO_WINDOW).stdout
        return "steam.exe" in out.lower()
    return subprocess.run(["pgrep", "-x", "steam"], capture_output=True).returncode == 0


def steam_command():
    if WINDOWS:
        return [str(steam_root() / "steam.exe")]
    return ["steam"] if shutil.which("steam") else ["flatpak", "run", "com.valvesoftware.Steam"]


# The HTPC Settings shortcut in steam-games.toml, as the game id Steam gives what it starts
UPDATE_APPID = 2840515135


def in_update_shortcut():
    appid = local_id(UPDATE_APPID)
    return os.environ.get("SteamGameId", "") in {str((appid << 32) | 0x02000000), str(appid)}


# A game Steam started, which closing Steam would end: on Linux its reaper wrapper stays open for the whole game
def game_running():
    import save_sync

    if save_sync.emulator_running():
        return True
    if WINDOWS:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                return bool(winreg.QueryValueEx(k, "RunningAppID")[0])
        except OSError:
            return False
    for cmdline in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            if b"\0SteamLaunch\0" in cmdline.read_bytes():
                return True
        except OSError:
            continue
    return False


# Whether HTPC Settings is the only thing Steam has running, since its shortcut looks like a game to Steam
def only_settings_open():
    import power_saving
    import save_sync

    return power_saving.running_ids() == {local_id(UPDATE_APPID)} and not save_sync.emulator_running()


# Closes Steam for the write and starts it again in Big Picture if it was running, never while a game is open
# The reason finishes the line saying why Steam is closing
class SteamClosed:
    def __init__(self, reason="the shortcuts are written"):
        self.reason = reason

    def __enter__(self):
        self.was_running = False
        self.close()
        return self

    # Closes Steam if it is open, which someone may have done again since the last write
    def close(self):
        running = steam_running()
        if running and game_running():
            if only_settings_open():
                raise RuntimeError("HTPC Settings is open in Steam, so nothing more was changed. Close HTPC Settings and try again")
            raise RuntimeError("a game is open, so Steam was left running and nothing more was changed. Close the game and try again")
        self.was_running |= running
        if running:
            print(f"closing Steam while {self.reason}")
            subprocess.run(steam_command() + ["-shutdown"], capture_output=True, **NO_WINDOW)
            for _ in range(120):
                if not steam_running():
                    break
                time.sleep(0.5)
            else:
                raise RuntimeError("Steam did not close so nothing more was changed")

    def __exit__(self, *exc):
        if self.was_running:
            flags: dict[str, Any] = {"creationflags": 0x00000008} if WINDOWS else {"start_new_session": True}
            subprocess.Popen(
                steam_command() + ["-silent", "-bigpicture"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **flags
            )


def api_key():
    key = os.environ.get("STEAMGRIDDB_API_KEY", "").strip()
    if not key and KEY_FILE.exists():
        key = KEY_FILE.read_text().strip()
    return key


def require_key():
    key = api_key()
    if not key:
        sys.exit(f"needs a SteamGridDB API key in {KEY_FILE} or STEAMGRIDDB_API_KEY")
    return key


# Not an OSError, so the per game art errors that are skipped never swallow it and every caller stops asking SteamGridDB
class KeyRejected(RuntimeError):
    pass


def fingerprint(key):
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def key_rejected():
    key = api_key()
    try:
        return bool(key) and REJECTED.read_text(encoding="utf-8").strip() == fingerprint(key)
    except OSError:
        return False


def sgdb_get(path, key, params=None):
    url = f"{SGDB}/{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}", "User-Agent": "htpc-suite"})
    for wait in (2, 5, 10, None):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.load(r)
            break
        except urllib.error.HTTPError as e:
            # SteamGridDB asks clients that send too much at once to slow down
            if e.code == 429 and wait:
                time.sleep(float(e.headers.get("Retry-After") or wait))
                continue
            if e.code != 401:
                raise
            REJECTED.parent.mkdir(parents=True, exist_ok=True)
            REJECTED.write_text(fingerprint(key), encoding="utf-8")
            raise KeyRejected(REJECTED_TEXT) from None
    REJECTED.unlink(missing_ok=True)
    return data


def sgdb_search(term, key):
    return sgdb_get(f"search/autocomplete/{urllib.parse.quote(term)}", key).get("data") or []


# Finds the download URL of a pinned artwork or the top ranked one for the game when none is pinned
def art_url(kind, game, pinned, key):
    _, endpoint, dims = ART[kind]
    first = None
    for page in range(20):
        params = {"page": page, "nsfw": "any", "humor": "any", "types": "static,animated"}
        if dims:
            params["dimensions"] = dims
        items = sgdb_get(f"{endpoint}/game/{game}", key, params).get("data") or []
        for item in items:
            first = first or item
            if not pinned or item["id"] == pinned:
                return item["id"], item["url"]
        if not items or not pinned:
            break
    if pinned:
        print(f"  artwork {pinned} is gone from SteamGridDB so the top {kind} art for game {game} is used")
    return (first["id"], first["url"]) if first else (None, None)


def backup(account, path):
    dest = BACKUP / account.name / path.name
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)


# The same art another Steam account here already has, so an account that logs in later gets it without SteamGridDB
# Without a SteamGridDB game to match, as with no API key, the other account's art counts when the pinned artwork agrees
def art_elsewhere(account, stem, appid, kind, pin, record):
    for name, games in record.get("art", {}).items():
        got = games.get(str(appid), {}).get(kind) if name != account.name else None
        if not got or got.get("pin") != pin["pin"] or (pin["game"] and got.get("game") != pin["game"]):
            continue
        grid = steam_root() / "userdata" / name / "config/grid"
        files = [grid / got["file"]] if got.get("file") else sorted(grid.glob(f"{stem}.*"))
        if files and files[0].is_file():
            return got, files[0]
    return None, None


# Art HTPC Suite ships for its own shortcuts, one folder per shortcut with a png for each kind of art
ART_FILES = SHARE / "files" / "steam-art"


def shipped_art(w, kind):
    path = ART_FILES / w["art_files"] / f"{kind}.png" if w.get("art_files") else None
    return path if path and path.is_file() else None


# Backs up and removes the art files already there, puts the new one in through fill, and says which files it replaced
def swap_art(account, grid, stem, present, dest, fill, before):
    for old in present:
        backup(account, old)
        old.unlink()
    fill(dest)
    grid.replace(stem, dest)
    return before.get("replaced", []) if before.get("file") else [p.name for p in present]


# Places the shipped art files of a shortcut and replaces any that changed since the last run
def place_files(account, grid, appid, w, record):
    placed = record.setdefault("art", {}).setdefault(account.name, {}).setdefault(str(appid), {})
    for kind, (suffix, _, _) in ART.items():
        src = shipped_art(w, kind)
        if src is None:
            continue
        pin = "file:" + hashlib.sha256(src.read_bytes()).hexdigest()[:16]
        stem = f"{appid}{suffix}"
        present = grid.get(stem)
        if present and placed.get(kind, {}).get("pin") == pin:
            continue
        dest = grid.path / f"{stem}.png"
        replaced = swap_art(account, grid, stem, present, dest, lambda to, src=src: shutil.copy2(src, to), placed.get(kind, {}))
        placed[kind] = {"game": None, "pin": pin, "file": dest.name, "replaced": replaced}
        print(f"  {kind} art for {w['fields']['appname']}")


# Places each pinned art file and skips ones already in place from an earlier run
# Art placing holds `lock` but lets go of it while it waits on SteamGridDB, so other games' art downloads meanwhile
@contextlib.contextmanager
def outside(lock):
    if lock is None:
        yield
        return
    lock.release()
    try:
        yield
    finally:
        lock.acquire()


def place_art(account, grid, appid, w, record, key, lock=None):
    placed = record.setdefault("art", {}).setdefault(account.name, {}).setdefault(str(appid), {})
    for kind, (suffix, _, _) in ART.items():
        if shipped_art(w, kind):
            continue
        stem = f"{appid}{suffix}"
        present = grid.get(stem)
        pin = {"game": w["sgdb"], "pin": w["art"].get(kind)}
        if present and (kind not in placed or {k: placed[kind].get(k) for k in pin} == pin):
            placed.setdefault(kind, dict(pin, file=None))
            continue
        # Without a SteamGridDB game the art already here stays, as it would without a copy to take
        got, src = art_elsewhere(account, stem, appid, kind, pin, record) if pin["game"] or not present else (None, None)
        if src:
            art_id, url = got.get("id"), None
        elif not w["sgdb"] or not key:
            continue
        else:
            with outside(lock):
                art_id, url = art_url(kind, w["sgdb"], pin["pin"], key)
            if not url:
                continue
        ext = src.suffix if src else os.path.splitext(urllib.parse.urlparse(url).path)[1] or ".png"
        dest = grid.path / f"{stem}{ext}"
        if src:
            pin = {k: got.get(k) for k in pin}
            fill = lambda to, src=src: shutil.copy2(src, to)
        else:

            def fill(to, url=url):
                with outside(lock):
                    download(url, to, timeout=60)

        replaced = swap_art(account, grid, stem, present, dest, fill, placed.get(kind, {}))
        placed[kind] = dict(pin, id=art_id, file=dest.name, replaced=replaced)
        print(f"  {kind} art for {w['fields']['appname']}" + (f", copied from Steam account {src.parents[2].name}" if src else ""))


# Steam Input layouts the installer stages from shared/steam-controller-layouts, one folder per shortcut title
LAYOUTS = SHARE / "files" / "steam-layouts"


def controller_configs(account):
    return steam_root() / "steamapps/common/Steam Controller Configs" / account.name / "config"


# Steam files a shortcut's layout under its title in lower case with only letters, digits, dashes and underscores
def layout_folder(title):
    return re.sub(r"[^a-z0-9_-]", "", title.lower())


# Sets the path in a layout to its folder and file name, which are the same on every PC
def shared_layout(text, folder, name):
    return re.sub(r'(?m)^(\t"url"\t\t)".*"$', lambda m: f'{m.group(1)}"autosave://{folder}/{name}"', text)


# True when a layout file says the same as text apart from the path in it
def same_layout(file, text):
    if not file.exists():
        return False
    bare = lambda s: re.sub(r'(?m)^\t"url"\t\t".*"$', "", s)
    return bare(file.read_text(encoding="utf-8", errors="replace")) == bare(text)


def configset_entry(folder):
    return f'\t"{folder}"\n\t{{\n\t\t"autosave"\t\t"1"\n\t}}\n'


# Places the shipped layout for a shortcut that has none yet, so a layout changed in Steam's own settings is never replaced
def place_layout(account, folder, record, shipped=None):
    src = LAYOUTS / (shipped or folder)
    dest = controller_configs(account) / folder
    if not src.is_dir() or dest.exists():
        return
    dest.mkdir(parents=True)
    for f in sorted(src.glob("controller_*.vdf")):
        text = shared_layout(f.read_text(encoding="utf-8"), folder, f.name)
        (dest / f.name).write_text(text, encoding="utf-8", newline="\n")
        configset = controller_configs(account) / f"configset_{f.stem}.vdf"
        current = configset.read_text(encoding="utf-8") if configset.exists() else '"controller_config"\n{\n}\n'
        if f'"{folder}"' not in current:
            configset.write_text(current[: current.rstrip().rfind("}")] + configset_entry(folder) + "}\n", encoding="utf-8", newline="\n")
    placed = record.setdefault("layouts", {}).setdefault(account.name, [])
    if folder not in placed:
        placed.append(folder)
    print(f"  Steam Input layout for {folder}")


# Steam passes a Nintendo pad's A and B by label but X and Y by position, while every emulator maps the Xbox pad by position,
# so each game gets a Switch Pro layout that swaps both pairs and a Nintendo pad then lands on the same buttons as an Xbox pad
NINTENDO_PAD = LAYOUTS / "nintendo-pad" / "controller_switch_pro.vdf"
NINTENDO_TITLE = "HTPC Suite Nintendo pad by position"
PRO_CONFIGSET = "configset_controller_switch_pro.vdf"


# Steam names a game's layout after its title the way Steam ROM Manager does: lower case without / \ ? % * : | " < > or dots
def configset_key(title):
    return re.sub(r'[/\\?%*:|"<>.]', "", title.lower())


def layout_title(path):
    try:
        m = re.search(r'^\t"title"\t\t"([^"]*)"', path.read_text(encoding="utf-8", errors="replace"), re.M)
    except OSError:
        return ""
    return m.group(1) if m else ""


# A layout EmuDeck or the suite set can be replaced, while one picked or edited in Steam stays
def replaceable(entry, file):
    if not entry:
        return True
    if "template" in entry:
        return entry["template"].startswith("emudeck_")
    title = layout_title(file)
    return not file.exists() or title == NINTENDO_TITLE or title.startswith("EmuDeck")


def place_nintendo_pads(account, want, record):
    if not NINTENDO_PAD.exists():
        return
    configs = controller_configs(account)
    path = configs / PRO_CONFIGSET
    data = text_vdf.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    sets = data.setdefault("controller_config", {})
    before = dict(sets)
    mine = record.setdefault("nintendo_pads", {}).setdefault(account.name, {})
    layout = NINTENDO_PAD.read_text(encoding="utf-8")
    placed = kept = 0
    for w in want.values():
        if not w.get("nintendo_pad"):
            continue
        key = configset_key(w["fields"]["appname"])
        file = configs / key / "controller_switch_pro.vdf"
        entry = sets.get(key)
        how = mine.get(key)
        # A game that keeps its own layout is noted too, so it never counts as missing one and is checked again each time
        if how is None or how.get("kept"):
            if not replaceable(entry, file):
                mine[key] = {"kept": True}
                kept += 1
                continue
            saved = None
            if file.exists() and layout_title(file) != NINTENDO_TITLE:
                saved = f"{account.name}-{key}.vdf"
                (BACKUP / "layouts").mkdir(parents=True, exist_ok=True)
                shutil.copy2(file, BACKUP / "layouts" / saved)
            mine[key] = {"entry": entry, "file": saved, "folder": not file.parent.exists()}
        elif entry != {"autosave": "1"} and not replaceable(entry, file):
            kept += 1
            continue
        text = shared_layout(layout, key, file.name)
        if not same_layout(file, text):
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding="utf-8", newline="\n")
        sets[key] = {"autosave": "1"}
        placed += 1
    if placed:
        # The list is sorted by name before it is written
        if sets != before:
            configs.mkdir(parents=True, exist_ok=True)
            write_text_vdf(path, dict(data, controller_config=dict(sorted(sets.items()))))
        print(f"  Nintendo pad layout on {placed} games" + (f", {kept} kept their own" if kept else ""))


def remove_nintendo_pads(account, record):
    configs = controller_configs(account)
    path = configs / PRO_CONFIGSET
    mine = record.get("nintendo_pads", {}).get(account.name, {})
    if not mine or not path.exists():
        return
    data = text_vdf.loads(path.read_text(encoding="utf-8"))
    sets = data.setdefault("controller_config", {})
    for key, how in mine.items():
        file = configs / key / "controller_switch_pro.vdf"
        if layout_title(file) == NINTENDO_TITLE:
            if how.get("file") and (BACKUP / "layouts" / how["file"]).exists():
                shutil.copy2(BACKUP / "layouts" / how["file"], file)
            else:
                file.unlink(missing_ok=True)
                if how.get("folder") and file.parent.is_dir() and not any(file.parent.iterdir()):
                    file.parent.rmdir()
            if how.get("entry"):
                sets[key] = how["entry"]
            else:
                sets.pop(key, None)
    write_text_vdf(path, data)


# Games that should have the Nintendo pad layout but do not, so an update can place it
def pads_missing(manifest=MANIFEST):
    if not NINTENDO_PAD.exists():
        return False
    record = read_json(RECORD)
    want = wanted(load_manifest(manifest))
    for account in accounts():
        mine = record.get("nintendo_pads", {}).get(account.name, {})
        named = for_account(want, read_shortcuts(account)[1], record.get("shortcuts", {}).get(account.name, {}))
        for w in named.values():
            if w.get("nintendo_pad") and configset_key(w["fields"]["appname"]) not in mine:
                return True
    return False


def remove_layouts(account, record):
    for folder in record.get("layouts", {}).get(account.name, []):
        shutil.rmtree(controller_configs(account) / folder, ignore_errors=True)
        for configset in controller_configs(account).glob("configset_*.vdf"):
            text = configset.read_text(encoding="utf-8")
            if configset_entry(folder) in text:
                configset.write_text(text.replace(configset_entry(folder), ""), encoding="utf-8")


# Steam keeps library collections in its cloud storage file, which it reads at start, so these are written with Steam
# closed. It uploads only the keys its modified list names, and rebuilds the file from the server when it can't read it
def cloud_storage(account):
    folder = account / "config/cloudstorage"
    active = 1
    try:
        counters = json.loads((folder / "cloud-storage-namespaces.json").read_text(encoding="utf-8"))
        top = max(counters, key=lambda c: int(c[1]))
        if top[1] != "0":
            active = top[0]
    except (OSError, ValueError):
        pass
    return folder / f"cloud-storage-namespace-{active}.json"


def collection_key(name):
    return "htpc-" + base64.urlsafe_b64encode(name.encode()).decode().rstrip("=")


def collection_name(key):
    code = key.rsplit(".htpc-", 1)[-1] if ".htpc-" in key else ""
    try:
        return base64.urlsafe_b64decode(code + "=" * (-len(code) % 4)).decode() if code else key
    except ValueError:
        return key


# Puts the suite's games in their console's collection, made or already there, and out of ones they left, except games in kept
# False when the account has games for a collection but Steam hasn't made its cloud storage file yet
def place_collections(account, want, record, kept=()):
    path = cloud_storage(account)
    if not path.exists():
        return not any(w.get("collection") for w in want.values())
    data = json.loads(path.read_text(encoding="utf-8"))
    where = {item[0]: i for i, item in enumerate(data)}
    live = {
        item[0]: json.loads(item[1]["value"])
        for item in data
        if item[0].startswith("user-collections.") and not item[1].get("is_deleted") and item[1].get("value")
    }
    by_name = {c["name"].upper(): key for key, c in live.items()}
    mine = record.setdefault("collections", {}).setdefault(account.name, {})
    # The other system's ids this PC put in, which leave with the collection's last game here
    given = record.setdefault("collection_twins", {}).setdefault(account.name, {})
    groups = {}
    for appid, w in want.items():
        if w.get("collection"):
            groups.setdefault(w["collection"], set()).add(appid)
    targets = {by_name.get(name.upper(), f"user-collections.{collection_key(name)}"): (name, ids) for name, ids in groups.items()}
    for key in list(mine):
        if key not in targets and key in live:
            targets[key] = (live[key]["name"], set())
        elif key not in targets:
            del mine[key]
    written = []
    for key, (name, ids) in targets.items():
        coll = live.get(key, {"id": key.split(".", 1)[1], "name": name, "added": [], "removed": []})
        before = set(mine.get(key, []))
        ids = ids | (before & set(kept) - set(want))
        # A game taken out of the collection in Steam after the suite put it there stays out
        now = ids - (set(coll.get("removed") or []) & before)
        had, out = set(coll.get("added") or []), set(coll.get("removed") or [])
        # Each game goes in with its id on Linux and on Windows
        twins = {twin_id(want[a]["manifest_id"]) for a in now if want.get(a, {}).get("manifest_id")} - out - had
        gone = before - now | (set(given.get(key, [])) if not now else set())
        added = [a for a in coll.get("added") or [] if a not in gone] + sorted((now | twins) - had)
        removed = [a for a in coll.get("removed") or [] if a not in now]
        if now:
            mine[key] = sorted(now)
            if twins:
                given[key] = sorted(twins | set(given.get(key, [])))
        else:
            mine.pop(key, None)
            given.pop(key, None)
        if key in live and added == coll.get("added") and removed == coll.get("removed"):
            continue
        written.append(key)
        coll.update(added=added, removed=removed)
        stamp = int(time.time())
        entry = [
            key,
            {
                "key": key,
                "timestamp": stamp,
                "value": json.dumps(coll, separators=(",", ":")),
                "version": str(stamp),
                "conflictResolutionMethod": "custom",
                "strMethodId": "union-collections",
            },
        ]
        if not added and key.startswith("user-collections.htpc-"):
            entry[1]["is_deleted"] = True
        if key in where:
            data[where[key]] = entry
        else:
            where[key] = len(data)
            data.append(entry)
        print(f"  {name} collection now has {len(now)} of this PC's games")
    if not written:
        return True
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)
    dirty = path.with_name(path.stem + ".modified.json")
    try:
        keys = json.loads(dirty.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        keys = []
    keys = list(dict.fromkeys([*(keys if isinstance(keys, list) else []), *written]))
    tmp = dirty.with_suffix(".tmp")
    tmp.write_text(json.dumps(keys, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, dirty)
    return True


# Names of the suite's collections on an account that Steam holds without games the suite put there and nobody took out,
# or no longer holds at all, as after Steam rebuilt the file from the server. A collection deleted in Steam is left alone
def emptied_collections(account, record):
    path = cloud_storage(account)
    mine = record.get("collections", {}).get(account.name, {})
    if not mine or not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        held = {item[0]: item[1] for item in data if item[0] in mine}
        out = []
        for key, ids in mine.items():
            entry = held.get(key)
            if entry is None:
                out.append(collection_name(key))
                continue
            if entry.get("is_deleted") or not entry.get("value"):
                continue
            coll = json.loads(entry["value"])
            if set(ids) - set(coll.get("added") or []) - set(coll.get("removed") or []):
                out.append(coll.get("name") or key)
        return sorted(out)
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        return []


# Steam accounts whose suite collections lost games when Steam Cloud hands down an empty copy from another PC
# Checked only with Steam closed and its collections file settled
def drifted():
    if steam_running():
        return []
    record = read_json(RECORD)
    return [a.name for a in accounts() if collections_settled(a) and emptied_collections(a, record)]


def collections_settled(account):
    try:
        return abs(time.time() - cloud_storage(account).stat().st_mtime) > COLLECTIONS_SETTLE
    except OSError:
        return False


# Steam keeps each game's Steam Input choice in localconfig.vdf under its unsigned appid: "0" forced off, "2" enabled
# False when a game has a Steam Input choice but Steam hasn't made the account's localconfig.vdf yet
def place_steam_input(account, want, record):
    path = account / "config/localconfig.vdf"
    if not path.exists():
        return all(w.get("steam_input") is None for w in want.values())
    data = text_vdf.loads(path.read_text(encoding="utf-8"))
    apps = data.setdefault("UserLocalConfigStore", {}).setdefault("apps", {})
    before = record.setdefault("steam_input", {}).setdefault(account.name, {})
    changed = False
    for appid, w in want.items():
        value = w.get("steam_input")
        app = apps.get(str(appid), {})
        if value is None or app.get("UseSteamControllerConfig") == value:
            continue
        before.setdefault(str(appid), app.get("UseSteamControllerConfig"))
        apps.setdefault(str(appid), {})["UseSteamControllerConfig"] = value
        changed = True
    if changed:
        write_text_vdf(path, data)
    return True


def remove_steam_input(account, record):
    path = account / "config/localconfig.vdf"
    saved = record.get("steam_input", {}).get(account.name, {})
    if not saved or not path.exists():
        return
    data = text_vdf.loads(path.read_text(encoding="utf-8"))
    apps = data.get("UserLocalConfigStore", {}).get("apps", {})
    for appid, old in saved.items():
        app = apps.get(appid)
        if app is None:
            continue
        if old is None:
            app.pop("UseSteamControllerConfig", None)
        else:
            app["UseSteamControllerConfig"] = old
    write_text_vdf(path, data)


# Moves the suite's shortcuts that still have the manifest's id to this machine's own id, along with what Steam and the
# suite keep under that id: the art files, the Steam Input choice and play time, and the suite's record. Collections follow
# on their own, since place_collections takes the old id out and puts the new one in
# A shortcut the suite placed under any other id for the same title moves too, so a changed id never adds a second copy
def move_to_local_ids(account, shortcuts, want, record):
    index = by_appid(shortcuts)
    mine = record.get("shortcuts", {}).get(account.name, {})
    strays = {}
    for appid, slot in index.items():
        if str(appid) in mine and appid not in want:
            entry = shortcuts[slot]
            strays.setdefault((entry.get(key_of(entry, "appname")) or "").lower(), appid)
    moves, dropped = {}, 0
    for appid, w in want.items():
        old = w.get("manifest_id", appid)
        name = w["fields"]["appname"].lower()
        # A stray may carry the collection label for_account gives a duplicate name
        name = next((n for n in (name, f"{name} ({label(w).lower()})") if n in strays), name)
        if appid in index:
            # A second shortcut of a game whose entries were merged goes, since both start the same file
            for a in w.get("aliases", []):
                if a in index and mine.get(str(a), {}).get("how") == "added":
                    del shortcuts[index[a]], mine[str(a)]
                    dropped += 1
            continue
        known = next((a for a in w.get("aliases", []) if str(a) in mine and a in index), None)
        if old != appid and str(old) in mine and old in index:
            moves[old] = appid
        elif known is not None:
            moves[known] = appid
        elif name in strays and strays[name] not in moves:
            moves[strays.pop(name)] = appid
    if not moves:
        return dropped
    grid = account / "config/grid"
    names = sorted(f.name for f in grid.iterdir()) if grid.is_dir() else []
    for old, new in moves.items():
        entry = shortcuts[index[old]]
        entry["appid"] = vdf.signed(new)
        for name in names:
            rest = name[len(str(old)) :]
            if name.startswith(str(old)) and not rest[:1].isdigit():
                target = grid / f"{new}{rest}"
                if not target.exists():
                    os.replace(grid / name, target)
        icon = key_of(entry, "icon")
        if entry.get(icon):
            folder, name = os.path.split(entry[icon])
            if name.startswith(f"{old}_"):
                entry[icon] = os.path.join(folder, f"{new}{name[len(str(old)) :]}")
        mine[str(new)] = mine.pop(str(old))
        for part in ("art", "steam_input"):
            kept = record.get(part, {}).get(account.name, {})
            if str(old) in kept:
                kept[str(new)] = kept.pop(str(old))
        for placed in record.get("art", {}).get(account.name, {}).get(str(new), {}).values():
            if (placed.get("file") or "").startswith(str(old)):
                placed["file"] = f"{new}{placed['file'][len(str(old)) :]}"
    # Steam keeps a shortcut's Steam Input choice under its unsigned id and its play time under its signed one
    path = account / "config/localconfig.vdf"
    if path.exists():
        data = text_vdf.loads(path.read_text(encoding="utf-8"))
        apps = data.get("UserLocalConfigStore", {}).get("apps", {})
        changed = False
        for old, new in moves.items():
            for convert in (vdf.unsigned, vdf.signed):
                if str(convert(old)) in apps and str(convert(new)) not in apps:
                    apps[str(convert(new))] = apps.pop(str(convert(old)))
                    changed = True
        if changed:
            write_text_vdf(path, data)
    print(f"  moved {len(moves)} shortcuts to this PC's own ids, so another PC's shortcuts can't take them over")
    return len(moves) + dropped


def write_text_vdf(path, data):
    text = text_vdf.dumps(data)
    if path.exists() and path.read_text(encoding="utf-8", errors="replace") == text:
        return
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


# With only, just those shortcuts are written and given art, except in accounts new here, which get every one
# A shortcut someone deleted in Steam isn't written again until they ask for it with put_back
def apply(manifest, art=True, only=None):
    if not accounts():
        waiting = [w["fields"]["appname"] for w in wanted(load_manifest(manifest)).values()]
        write_json(PENDING, {"games": waiting})
        raise RuntimeError("Nobody has used Steam with an account on this PC yet, so no shortcuts were written. They're added once someone does")
    follow_shared(manifest)
    if art:
        follow_shipped(manifest)
    skipped, earlier = {}, set(pending())
    want = wanted(load_manifest(manifest), skipped)
    picked = want if only is None else {appid: w for appid, w in want.items() if appid in only}
    fresh = set(new_accounts()) if only is not None else set()
    key = api_key() if art else ""
    if art and not key:
        print("no SteamGridDB API key so only art already on this PC is used")
    # A turned down key only costs the art, so the shortcuts still go in with the art already on this machine
    if key:
        try:
            for appid, game in resolve(manifest, key, want if fresh else picked).items():
                want[appid]["sgdb"] = game
        except KeyRejected as e:
            print(e)
            key = ""
    record = read_json(RECORD)
    lost, written = [], set()
    with SteamClosed() as steam:
        for account in accounts():
            path, shortcuts = read_shortcuts(account)
            if move_to_local_ids(account, shortcuts, want, record):
                write_shortcuts(path, shortcuts)
                write_json(RECORD, record)
            index = by_appid(shortcuts)
            mine = record.setdefault("shortcuts", {}).setdefault(account.name, {})
            out = {int(a) for a in left_out(account)} | set(deleted(mine, index))
            chosen = {appid: w for appid, w in (want if account.name in fresh else picked).items() if appid not in out}
            todo = for_account(chosen, shortcuts, mine)
            # Put on record first, so a write that is cut off never makes these look like someone else's shortcuts
            for appid, w in todo.items():
                slot = index.get(appid)
                if slot is None:
                    mine[str(appid)] = {"how": "added", "writing": True}
                elif str(appid) not in mine:
                    old = {key_of(shortcuts[slot], k): shortcuts[slot].get(key_of(shortcuts[slot], k)) for k in w["fields"]}
                    mine[str(appid)] = {"how": "kept", "before": old}
            write_json(RECORD, record)
            write_games(account, todo, steam)
            place_everything(account, todo, record, key, art, steam)
            write_games(account, todo, steam)
            present = set(by_appid(read_shortcuts(account)[1]))
            for appid in todo:
                if appid in present:
                    mine[str(appid)].pop("writing", None)
            missed = [w["fields"]["appname"] for appid, w in todo.items() if appid not in present]
            lost += missed
            written |= {w.get("title", w["fields"]["appname"]) for appid, w in todo.items() if appid in present}
            # Collections take every game since a game left out would be taken out of its collection
            grouped = {appid: w for appid, w in want.items() if appid in present}
            missing = [
                what
                for what, done in (
                    ("collections", place_collections(account, grouped, record, present)),
                    ("Steam Input choices", place_steam_input(account, todo, record)),
                )
                if not done
            ]
            if missing:
                record.setdefault("unfinished", {})[account.name] = missing
                print(f"Steam hasn't set up the {' and '.join(missing)} for Steam account {account.name} yet, so they're added later")
            else:
                record.get("unfinished", {}).pop(account.name, None)
            write_json(RECORD, record)
            print(f"{len(todo) - len(missed)} of {len(todo)} shortcuts are in Steam for account {account.name}")
    say_skipped(manifest, skipped)
    # A game a scan linked while the shortcuts were written waits for the next time
    known = {w["fields"]["appname"] for w in want.values()} - declined()
    waiting = [t for t in pending() if t not in written and (t in known or t not in earlier)]
    if waiting:
        write_json(PENDING, {"games": waiting})
    else:
        PENDING.unlink(missing_ok=True)
    if lost:
        raise RuntimeError(f"Steam's file doesn't have {len(lost)} of the shortcuts just written: {', '.join(lost[:5])}. Try again")


# Writes the fields of each game's shortcut into the file as it is right now, with Steam closed
def write_games(account, todo, steam):
    steam.close()
    path, shortcuts = read_shortcuts(account)
    index = by_appid(shortcuts)
    grid = Grid(account / "config/grid")
    for appid, w in todo.items():
        slot = index.get(appid)
        if slot is None:
            slot = str(max((int(k) for k in shortcuts), default=-1) + 1)
            shortcuts[slot] = new_entry(appid, w)
        entry = shortcuts[slot]
        for k, v in w["fields"].items():
            entry[key_of(entry, k)] = v
        if w["category"]:
            entry["tags"] = entry.get("tags") or {"0": w["category"]}
    for entry in shortcuts.values():
        icons = grid.get(f"{vdf.unsigned(entry['appid'])}_icon")
        if icons and not entry.get("icon"):
            entry["icon"] = str(icons[0])
    write_shortcuts(path, shortcuts)


# Gives the games of an account their art, controller layouts and Nintendo pads
def place_everything(account, todo, record, key, art, steam):
    grid = Grid(account / "config/grid")
    for appid, w in todo.items():
        if w.get("art_files"):
            try:
                place_files(account, grid, appid, w, record)
            except OSError as e:
                print(f"  art for {w['fields']['appname']} failed: {e}")
    # An account new here takes the other accounts' art even when SteamGridDB isn't asked
    if art or account.name not in record.get("art", {}):
        lock = threading.Lock()

        # Four games at a time, which SteamGridDB allows
        def one(item):
            nonlocal key
            n, (appid, w) = item
            with lock:
                print(f"Art {n} of {len(todo)}: {w['fields']['appname']}")
                try:
                    try:
                        place_art(account, grid, appid, w, record, key, lock)
                    except KeyRejected as e:
                        if key:
                            print(e)
                        key = ""
                        place_art(account, grid, appid, w, record, key, lock)
                except OSError as e:
                    print(f"  art for {w['fields']['appname']} failed: {e}")

        each(one, enumerate(todo.items(), 1), most=4)
    steam.close()
    for w in todo.values():
        place_layout(account, layout_folder(w["fields"]["appname"]), record, layout_folder(w.get("title", w["fields"]["appname"])))
    place_nintendo_pads(account, todo, record)


# The appids on record for an account that Steam no longer has, leaving out ones a cut off write never put there
def deleted(mine, index):
    return [int(a) for a, how in mine.items() if int(a) not in index and not how.get("writing")]


def left_out(account):
    return read_json(LEFT_OUT).get(account.name, {})


# Titles left out on every account the suite set up
def declined():
    done = read_json(RECORD).get("shortcuts", {})
    sets = [set(left_out(a).values()) for a in accounts() if done.get(a.name)]
    return set.intersection(*sets) if sets else set()


# Titles of games deleted in Steam that nobody has said to put back or leave out yet, by account and appid
def gone(manifest=MANIFEST):
    done = read_json(RECORD).get("shortcuts", {})
    if not any(done.values()):
        return {}
    lost_by = {a: deleted(done.get(a.name, {}), by_appid(read_shortcuts(a)[1])) for a in accounts()}
    if not any(lost_by.values()):
        return {}
    want, out = wanted(load_manifest(manifest)), {}
    for account, lost in lost_by.items():
        moved = {a for w in want.values() for a in w.get("aliases", [])}
        ask = {a: want[a]["fields"]["appname"] for a in lost if a in want and a not in moved and str(a) not in left_out(account)}
        if ask:
            out[account.name] = ask
    return out


# Remembers on this PC that these deleted games stay out of Steam
def leave_out(manifest=MANIFEST):
    data = read_json(LEFT_OUT)
    for account, games in gone(manifest).items():
        data.setdefault(account, {}).update({str(a): t for a, t in games.items()})
    write_json(LEFT_OUT, data)


# Lets the next apply write these games again, whether they were deleted or left out. No titles means every deleted game
def put_back(manifest, titles=None):
    want = wanted(load_manifest(manifest))
    record, data = read_json(RECORD), read_json(LEFT_OUT)
    for account in accounts():
        mine = record.get("shortcuts", {}).get(account.name, {})
        out = data.get(account.name, {})
        for appid in deleted(mine, by_appid(read_shortcuts(account)[1])):
            if appid in want and (want[appid]["fields"]["appname"] in titles if titles is not None else str(appid) not in out):
                del mine[str(appid)]
        for appid in [a for a, t in out.items() if titles is not None and t in titles]:
            del out[appid]
    write_json(RECORD, record)
    if data or LEFT_OUT.exists():
        write_json(LEFT_OUT, {a: games for a, games in data.items() if games})


# Every game on this PC's list and what became of it, as title, system and "" or a word from WHY
def results(manifest=MANIFEST):
    import game_list
    import rom_links

    m = load_manifest(manifest)
    skipped, record = {}, read_json(RECORD)
    want = wanted(m, skipped)
    shared = game_list.local()
    listed = {g["id"]: g for g in game_list.active(shared)}
    online = share_online()
    states = []
    for account in accounts():
        mine = record.get("shortcuts", {}).get(account.name)
        if mine:
            index = by_appid(read_shortcuts(account)[1])
            states.append((mine, index, left_out(account), grouped_games(account)))
    out = []
    for g in m["game"]:
        appid = local_id(g["appid"])
        why = skipped.get(appid, "")
        if why in ("unlinked", "gone") and shared and g["appid"] not in listed:
            why = "absent"
        elif why in ("unlinked", "gone") and game_list.is_cia(listed.get(g["appid"], {})) and not rom_links.runs_cia():
            why = "azahar"
        elif why in ("unlinked", "gone") and g.get("title_id") and g["appid"] not in listed:
            why = "absent"
        elif why == "unlinked":
            why = "offline" if not online else "unlinked" if shared else "absent"
        elif not why:
            why = "" if states else "waiting"
            for mine, index, out_here, grouped in states:
                if appid not in index:
                    left = str(appid) in out_here
                    how = mine.get(str(appid))
                    why = "left out" if left else "deleted" if how and not how.get("writing") else "waiting"
                    break
                if want[appid]["collection"] and grouped is not None and appid not in grouped:
                    why = "collection"
        out.append((g["title"], g["system"], why))
    return out


def share_online():
    import rom_links

    try:
        return rom_links.share_ready(rom_links.load(rom_links.DEFAULT_CONFIG)["share"])
    except (OSError, ValueError):
        return False


# Every appid in any of an account's Steam collections, or None before Steam has made its file
def grouped_games(account):
    try:
        data = json.loads(cloud_storage(account).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    live = [e for k, e in data if k.startswith("user-collections.") and not e.get("is_deleted") and e.get("value")]
    return {a for e in live for a in json.loads(e["value"]).get("added") or []}


# Says which games got no shortcut and why, so none is ever left out in silence
def say_skipped(manifest, skipped):
    import game_list

    try:
        rows = [(t, why) for t, _, why in results(manifest) if why and why not in QUIET] if skipped else []
    except (OSError, ValueError) as e:
        print(f"Couldn't check which games have no shortcut: {e}")
        return
    lines = skipped_lines(rows) + game_list.problem_lines()
    print(*lines, sep="\n", end="\n" if lines else "")


def skipped_lines(rows):
    out = []
    for why in dict.fromkeys(w for _, w in rows):
        names = [t for t, w in rows if w == why]
        out.append(f"{len(names)} without a complete shortcut, since {WHY[why]}: {', '.join(names)}")
    return out


# Takes back every shortcut and art file the suite placed and puts back what it replaced
def remove():
    record = read_json(RECORD)
    with SteamClosed("the shortcuts are taken back"):
        for account in accounts():
            path, shortcuts = read_shortcuts(account)
            index = by_appid(shortcuts)
            for appid, how in record.get("shortcuts", {}).get(account.name, {}).items():
                slot = index.get(int(appid))
                if slot is None:
                    continue
                if how["how"] == "added":
                    del shortcuts[slot]
                else:
                    shortcuts[slot].update(how.get("before", {}))
            if path.exists():
                write_shortcuts(path, shortcuts)
            remove_layouts(account, record)
            remove_nintendo_pads(account, record)
            place_collections(account, {}, record)
            remove_steam_input(account, record)
            grid = account / "config/grid"
            for appid, kinds in record.get("art", {}).get(account.name, {}).items():
                for placed in kinds.values():
                    if placed.get("file"):
                        (grid / placed["file"]).unlink(missing_ok=True)
                    for name in placed.get("replaced", []):
                        saved = BACKUP / account.name / name
                        if saved.exists():
                            shutil.move(saved, grid / name)
    RECORD.unlink(missing_ok=True)
    PENDING.unlink(missing_ok=True)
    shutil.rmtree(BACKUP, ignore_errors=True)


# Titles of shortcuts the suite placed whose launch lines differ from what this machine has now, like after an update moved a program
def stale(manifest=MANIFEST):
    want = wanted(load_manifest(manifest))
    record = read_json(RECORD).get("shortcuts", {})
    out = set()
    for account in accounts():
        mine = record.get(account.name, {})
        shortcuts = read_shortcuts(account)[1]
        named = for_account(want, shortcuts, mine)
        for appid, slot in by_appid(shortcuts).items():
            entry, w = shortcuts[slot], named.get(appid)
            if w and str(appid) in mine and any(entry.get(key_of(entry, k)) != v for k, v in w["fields"].items()):
                out.add(w["fields"]["appname"])
        for appid, w in want.items():
            old = w.get("manifest_id", appid)
            if old != appid and str(old) in mine:
                out.add(w["fields"]["appname"])
    return sorted(out)


# Apps never placed on an account the suite already wrote. One the owner deleted stays in the record so it stays gone
def new_apps(manifest=MANIFEST):
    want = wanted(load_manifest(manifest))
    record = read_json(RECORD).get("shortcuts", {})
    out = set()
    for account in accounts():
        mine = record.get(account.name, {})
        if mine:
            out.update(w["fields"]["appname"] for appid, w in want.items() if w.get("collection") == APPS and str(appid) not in mine)
    return sorted(out)


# On while Steam has any of the shortcuts. Ones deleted there are asked about on their own
def is_applied():
    record = read_json(RECORD).get("shortcuts", {})
    return any(set(map(int, record.get(a.name) or {})) & set(by_appid(read_shortcuts(a)[1])) for a in accounts() if record.get(a.name))


def template_regex(template, values):
    parts = re.split(r"(\{[^}]+\})", template)
    out = ""
    for p in parts:
        if p == "{rom}":
            out += "(?P<rom>.+)"
        elif p.startswith("{"):
            out += re.escape(values[p[1:-1]])
        else:
            out += re.escape(p)
    return re.compile(out + "$")


# Prints manifest entries for the shortcuts Steam ROM Manager made with the art it picked
def capture(manifest):
    m = load_manifest(manifest)
    values = template_values(m)
    srm = HOME / ".config/steam-rom-manager/userData/artworkCache.json"
    pins = {}
    for kind, games in read_json(srm).get("sgdbToArt", {}).items():
        for game, v in games.items():
            appid = int(v["appId"]) >> 32
            pins.setdefault(appid, {"sgdb": int(game), "art": {}})["art"][kind] = int(v["artworkId"])
    systems = []
    for name, system in m["systems"].items():
        spec = system.get("linux", {})
        folder = os.path.join(m["roms"], *system.get("folder", name).split("/"))
        systems.append((name, folder, template_regex(spec.get("exe", ""), values), template_regex(spec.get("options", ""), values)))
    known = {e["appid"] for e in m["game"] + m["app"]}
    known |= {local_id(a) for a in known}
    seen = set()
    for account in accounts():
        for entry in read_shortcuts(account)[1].values():
            appid = vdf.unsigned(entry["appid"])
            if appid in seen or appid in known:
                continue
            seen.add(appid)
            exe, options, title = (entry.get(key_of(entry, k), "") for k in ("exe", "LaunchOptions", "appname"))
            if m["launchers"] not in exe and appid not in pins:
                continue
            found = None
            for name, folder, exe_regex, options_regex in systems:
                on_exe, on_options = exe_regex.match(exe), options_regex.match(options)
                if not (on_exe and on_options):
                    continue
                path = on_exe.groupdict().get("rom") or on_options.groupdict().get("rom") or ""
                if path.startswith(folder + os.sep):
                    found = (name, path[len(folder) + 1 :])
                    break
            pin = pins.get(appid, {})
            if found:
                print(f"[[game]]\ntitle = {toml_string(title)}\nsystem = {toml_string(found[0])}\nrom = {toml_string(found[1])}")
            else:
                tidy = lambda t: t.replace(m["launchers"], "{launchers}").replace(str(HOME), "{home}")
                print(f"[[app]]\ntitle = {toml_string(title)}")
                print(f"linux = {{ exe = {toml_string(tidy(exe))}, options = {toml_string(tidy(options))} }}")
            print(f"appid = {appid}")
            if pin:
                art = ", ".join(f"{k} = {v}" for k, v in sorted(pin["art"].items()))
                print(f"sgdb = {pin['sgdb']}\nart = {{ {art} }}")
            print()


# Pins every linked game the manifest doesn't list yet as a new entry and returns their titles
# Linked games the manifest does not have yet as title and manifest entry
def new_games(manifest):
    m = load_manifest(manifest)
    values = template_values(m)
    known = {(g["system"], g["rom"]) for g in m["game"]}
    taken = {clean_title(e["title"]).lower() for e in m["game"] + m["app"]}
    found = []
    for key, system in m["systems"].items():
        spec = system.get(PLATFORM)
        folder = os.path.join(m["roms"], *system.get("folder", key).split("/"))
        if not spec or not os.path.isdir(folder):
            continue
        for entry in sorted(os.scandir(folder), key=lambda e: e.name.lower()):
            # only links count as games, so notes and settings files in the roms folders are left out
            if not entry.is_symlink() or (key, entry.name) in known:
                continue
            title = clean_title(entry.name if entry.is_dir() else os.path.splitext(entry.name)[0])
            if title.lower() in taken:
                title = f"{title} ({CONSOLES.get(key.split('/')[0], key)})"  # the same game on another console
            exe = fill(spec["exe"], dict(values, rom=entry.path))
            if not title or exe is None:
                continue
            taken.add(title.lower())
            found.append(
                (
                    title,
                    f"[[game]]\ntitle = {toml_string(title)}\nsystem = {toml_string(key)}\n"
                    f"rom = {toml_string(entry.name)}\nappid = {vdf.shortcut_id(exe, title)}\n",
                )
            )
    return found


# Pins new linked games in the manifest, or only the picked ones
def add_new_games(manifest, pick=None):
    found = [(t, b) for t, b in new_games(manifest) if pick is None or t in pick]
    added, blocks = [t for t, _ in found], [b for _, b in found]
    if blocks:
        text = Path(manifest).read_text()
        Path(manifest).write_text(text.rstrip("\n") + "\n\n# Added when the game showed up on the shared folder\n" + "\n".join(blocks))
    return added


# Games and apps without a shortcut in a Steam account the suite set up, as title and whether it is new to the manifest
# Ones that can't have a shortcut yet aren't here, since results says why
def missing(manifest=MANIFEST):
    done = read_json(RECORD).get("shortcuts", {})
    have = [set(by_appid(read_shortcuts(a)[1])) for a in accounts() if done.get(a.name)]
    if not have:
        return []
    out = [(w["fields"]["appname"], False) for appid, w in wanted(load_manifest(manifest)).items() if any(appid not in ids for ids in have)]
    return sorted(out + [(t, True) for t, _ in new_games(manifest)], key=lambda g: g[0].lower())


# Titles by appid of the suite's shortcuts in Steam that have no art file of any kind on some account
def artless(manifest=MANIFEST):
    want = wanted(load_manifest(manifest))
    done = read_json(RECORD).get("shortcuts", {})
    out = {}
    for account in accounts():
        mine = done.get(account.name, {})
        if not mine:
            continue
        placed = by_appid(read_shortcuts(account)[1])
        grid = account / "config/grid"
        stems = {f.name.rsplit(".", 1)[0] for f in grid.iterdir()} if grid.is_dir() else set()
        for appid, w in want.items():
            if appid in placed and str(appid) in mine and not w.get("art_files"):
                if not any(f"{appid}{suffix}" in stems for suffix, _, _ in ART.values()):
                    out[appid] = w["fields"]["appname"]
    return out


# Pins the picked new games in the manifest and writes the shortcuts and art of the picked games and of shortcuts with no art
def add(manifest, titles):
    if titles:
        add_new_games(manifest, pick=set(titles))
        put_back(manifest, set(titles))
    want = wanted(load_manifest(manifest))
    only = {appid for appid, w in want.items() if w["fields"]["appname"] in titles} | set(artless(manifest))
    if not only:
        print("no games to add and no missing art")
        return
    apply(manifest, only=only)


def pending():
    return read_json(PENDING).get("games", [])


# Games already in the manifest whose link just appeared, which wait with the new games for their shortcuts
def add_pending(titles):
    games = pending()
    write_json(PENDING, {"games": games + [t for t in titles if t not in games]})


# Steam accounts that signed in here after the shortcuts went in, which get them the same way the first account did
def new_accounts():
    done = read_json(RECORD).get("shortcuts", {})
    if not any(done.values()):
        return []
    return [a.name for a in accounts() if not done.get(a.name)]


# Accounts whose collections or Steam Input choices waited for Steam to make their files
def unfinished():
    return sorted(read_json(RECORD).get("unfinished", {}))


# Titles of runnable games never written for an account the suite set up, as when their emulator or file came later
def late_games(manifest):
    record = read_json(RECORD).get("shortcuts", {})
    if not any(record.values()):
        return []
    m = load_manifest(manifest)
    games = {local_id(g["appid"]) for g in m["game"]}
    want = {appid: w for appid, w in wanted(m).items() if appid in games}
    out = set()
    for account in accounts():
        mine = record.get(account.name)
        if mine:
            done = {a for a, how in mine.items() if not how.get("writing")} | set(left_out(account))
            known = lambda appid, w, done=done: any(str(a) in done for a in (appid, w.get("manifest_id"), *w.get("aliases", [])))
            out.update(w["fields"]["appname"] for appid, w in want.items() if not known(appid, w))
    return sorted(out)


# Adds new linked games to the manifest and writes their shortcuts now when Steam is closed, along with any new Steam account
# With Steam open they wait in PENDING for the tray app's button since writing means closing Steam
def sync(manifest, art=True, scan=None):
    if scan is None:
        scan = not NO_AUTO_SCAN.exists()
    if not accounts():
        print("no Steam account has signed in yet")
        return pending()
    added = add_new_games(manifest) if scan else []
    late = late_games(manifest) if scan else []
    waiting = list(dict.fromkeys([*pending(), *added, *late]))
    fresh, redo, lost = new_accounts(), unfinished(), drifted()
    if not waiting and not fresh and not redo and not lost:
        print("no new games")
        return []
    if steam_running():
        if waiting:
            write_json(PENDING, {"games": waiting})
            print(f"{len(waiting)} new games wait for Steam to close or for the tray app's button")
        if fresh:
            print(f"Steam account {', '.join(fresh)} waits for Steam to close or for the tray app's button")
        return waiting
    if lost:
        print(f"Putting the games back in their collections on Steam account {', '.join(lost)}")
    # Finishing an account only places what's on this machine, so SteamGridDB is asked only for new games or accounts
    apply(manifest, art=art and bool(waiting or fresh))
    return waiting


def clean_title(title):
    title = re.sub(r"\s*[\[(][^\])]*[\])]", "", title)
    return re.sub(r"^(.*), The( - |$)", r"The \1\2", title).strip()


# Sets the SteamGridDB game of manifest entries by appid and drops their art pins so fresh art is fetched
def pin_games(manifest, games):
    if not games:
        return
    parts = re.split(r"(?m)^(?=\[\[(?:game|app)\]\])", Path(manifest).read_text())
    for i, block in enumerate(parts):
        hit = re.search(r"(?m)^appid = (\d+)$", block)
        if hit and int(hit.group(1)) in games:
            block = re.sub(r"(?m)^(sgdb|art) = .*\n", "", block)
            parts[i] = block.rstrip("\n") + f"\nsgdb = {games[int(hit.group(1))]}\n\n"
    Path(manifest).write_text("".join(parts))


def _pins(block):
    return re.findall(r"(?m)^(?:sgdb|art) = .*$", block)


# Takes the shared game list into the manifest: its IDs and file names, and any title or art this PC has none of its own for
# An entry this PC made by itself for a listed file becomes that game's entry, and its old ID is kept as an alias
def follow_shared(manifest, renames=None):
    import game_list

    games = game_list.active(game_list.local())
    if not games:
        return
    text = Path(manifest).read_text(encoding="utf-8")
    parts = re.split(r"(?m)^(?=\[)", text)
    entries = {}
    for i, part in enumerate(parts):
        if part.startswith("[[game]]"):
            g = tomllib.loads(part)["game"][0]
            entries[g["appid"]] = (i, g)
    by_rom = {(g["system"], g["rom"]): appid for appid, (_, g) in entries.items()}
    added = []
    for g in games:
        rom = (renames or {}).get(g["file"]) or g["rom"]
        same = {a for a in (*g.get("aliases", []), by_rom.get((g["system"], rom))) if a and a != g["id"]}
        mine = entries.get(g["id"], (None, {}))
        aliases = sorted({*mine[1].get("aliases", []), *g.get("aliases", []), *same})
        new = {
            "title": mine[1].get("title") or g["title"],
            "system": g["system"],
            "rom": rom,
            "title_id": g.get("title_id"),
            "appid": g["id"],
            "aliases": aliases,
        }
        source = next((entries[a][1] for a in (g["id"], *sorted(same)) if a in entries and entries[a][1].get("sgdb")), g)
        new |= {k: source.get(k) for k in ("sgdb", "art")}
        new = {k: v for k, v in new.items() if v}
        for a in same & set(entries):
            if entries[a][0] is not None:
                parts[entries[a][0]] = after_entry(parts[entries[a][0]])
        if mine[0] is None:
            added.append(game_block(new))
        elif any(mine[1].get(k) != v for k, v in new.items()):
            parts[mine[0]] = game_block({**mine[1], **new}) + after_entry(parts[mine[0]])
    out = "".join(parts)
    if added:
        out = out.rstrip("\n") + "\n\n" + "\n".join(added)
    if out != text:
        tmp = Path(manifest).with_suffix(".tmp")
        tmp.write_text(out, encoding="utf-8")
        os.replace(tmp, manifest)


# What follows an entry's own lines, such as a comment above the next entry
def after_entry(part):
    lines = part.splitlines(keepends=True)
    last = max(i for i, line in enumerate(lines) if i == 0 or re.match(r"[A-Za-z0-9_.-]+\s*=", line))
    return "".join(lines[last + 1 :])


def game_block(g):
    def value(v):
        if isinstance(v, dict):
            return "{ " + ", ".join(f"{k} = {value(x)}" for k, x in v.items()) + " }"
        return (
            "[" + ", ".join(map(value, v)) + "]"
            if isinstance(v, list)
            else str(v).lower()
            if isinstance(v, bool)
            else str(v)
            if isinstance(v, int)
            else toml_string(v)
        )

    return "[[game]]\n" + "".join(f"{k} = {value(v)}\n" for k, v in g.items())


# The SteamGridDB game and art HTPC Suite ships for an entry win over a pick made on this PC, so a wrong match is fixed
def follow_shipped(manifest, shipped=None):
    try:
        text = Path(shipped or SHIPPED).read_text(encoding="utf-8")
    except OSError:
        return
    pins = {}
    for block in re.split(r"(?m)^(?=\[\[(?:game|app)\]\])", text):
        hit = re.search(r"(?m)^appid = (\d+)$", block)
        if hit and any(line.startswith("sgdb") for line in _pins(block)):
            pins[int(hit.group(1))] = _pins(block)
    parts = re.split(r"(?m)^(?=\[\[(?:game|app)\]\])", Path(manifest).read_text(encoding="utf-8"))
    changed = False
    for i, block in enumerate(parts):
        hit = re.search(r"(?m)^appid = (\d+)$", block)
        if hit and int(hit.group(1)) in pins and sorted(_pins(block)) != sorted(pins[int(hit.group(1))]):
            block = re.sub(r"(?m)^(sgdb|art) = .*\n?", "", block)
            parts[i] = block.rstrip("\n") + "\n" + "\n".join(pins[int(hit.group(1))]) + "\n\n"
            title = re.search(r'(?m)^title = "(.*)"$', block)
            print(f"{title.group(1) if title else hit.group(1)} now uses the SteamGridDB game HTPC Suite ships for it")
            changed = True
    if changed:
        Path(manifest).write_text("".join(parts), encoding="utf-8")


def fix(manifest, title, game):
    m = load_manifest(manifest)
    hits = [e["appid"] for e in m["game"] + m["app"] if e["title"] == title]
    if not hits:
        sys.exit(f"no entry titled {title} in {manifest}")
    pin_games(manifest, {appid: game for appid in hits})
    print(f"{title} now uses SteamGridDB game {game} so run apply to fetch its art")


# Looks up a SteamGridDB game for each wanted entry without one and records the picks in the manifest
def resolve(manifest, key, want):
    picks = {}
    missing = {appid: w for appid, w in want.items() if not w["sgdb"] and not w.get("art_files")}

    def look(item):
        try:
            return sgdb_search(clean_title(item[1]["fields"]["appname"]), key), None
        except KeyRejected as e:
            return None, e

    try:
        found = each(look, missing.items(), most=4)
        for n, ((appid, w), (hits, rejected)) in enumerate(zip(missing.items(), found), 1):
            print(f"Looking up {n} of {len(missing)} on SteamGridDB: {w['fields']['appname']}")
            if rejected:
                raise rejected
            if hits:
                picks[appid] = hits[0]["id"]
                print(f"  matched {w['fields']['appname']} to {hits[0]['name']} ({hits[0]['id']})")
    finally:
        # Matches found before a turned down key are kept, under the manifest's ids
        pin_games(manifest, {want[appid].get("manifest_id", appid): game for appid, game in picks.items()})
    return picks


# Lists each title next to the SteamGridDB game it uses with the least alike names first
def review(manifest):
    import difflib

    key = require_key()
    rows = []
    for e in (m := load_manifest(manifest))["game"] + m["app"]:
        if not e.get("sgdb"):
            rows.append((0.0, e["title"], "no game selected yet"))
            continue
        name = sgdb_get(f"games/id/{e['sgdb']}", key).get("data", {}).get("name", "?")
        score = difflib.SequenceMatcher(None, clean_title(e["title"]).lower(), name.lower()).ratio()
        rows.append((score, e["title"], f"{name} ({e['sgdb']})"))
    for score, title, name in sorted(rows):
        print(f"{score:.2f}  {title}  ->  {name}")


def search(term):
    for g in sgdb_search(term, require_key())[:10]:
        print(f"{g['id']}\t{g['name']}")


# Prints the count of each console's games in Steam and every game that isn't there with its reason
def show_results(manifest):
    import game_list

    rows, broken = results(manifest), game_list.problem_lines()
    for system in dict.fromkeys(s for _, s, _ in rows):
        here = [(t, why) for t, s, why in rows if s == system and why != "absent"]
        if here:
            # A game missing only from its collection still has its shortcut
            print(f"{CONSOLES.get(system, system)}: {sum(why in ('', 'collection') for _, why in here)} of {len(here)} in Steam")
            for title, why in here:
                if why:
                    print(f"  {title}: {WHY[why]}")
    print(*broken, sep="\n", end="\n" if broken else "")
    return 1 if broken or any(why and why not in QUIET for _, _, why in rows) else 0


def main():
    parser = argparse.ArgumentParser(description="Manage the Steam shortcuts and art for the htpc suite")
    parser.add_argument("--manifest", default=str(MANIFEST))
    sub = parser.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("apply", help="write the shortcuts and fetch any missing art")
    a.add_argument("--no-art", action="store_true")
    sub.add_parser("remove", help="take back every shortcut and art file the suite placed")
    sub.add_parser("status", help="exit 0 when the shortcuts are in place")
    sub.add_parser("new-accounts", help="list Steam accounts that signed in here after the shortcuts went in")
    sub.add_parser("drifted", help="list Steam accounts whose suite collections lost games")
    sub.add_parser("stale", help="list shortcuts whose programs moved, and exit 1 when there are any")
    y = sub.add_parser("sync", help="pin newly linked games and write their shortcuts when Steam is closed")
    y.add_argument("--no-art", action="store_true")
    sub.add_parser("capture", help="print manifest entries for shortcuts not in the manifest yet")
    sub.add_parser("missing", help="list games without a Steam shortcut, with new ones marked")
    sub.add_parser("check", help="list every game with no shortcut and why, and exit 1 when one needs attention")
    sub.add_parser("deleted", help="list games someone deleted in Steam")
    sub.add_parser("put-back", help="write the shortcuts of games deleted in Steam again")
    sub.add_parser("leave-out", help="keep the games deleted in Steam out of it on this PC")
    d = sub.add_parser("add", help="add only these games to Steam with their art, and fill in shortcuts that have no art")
    d.add_argument("titles", nargs="*")
    f = sub.add_parser("fix", help="point a title at a different SteamGridDB game")
    f.add_argument("title")
    f.add_argument("game", type=int)
    sub.add_parser("review", help="list each title next to the SteamGridDB game it uses")
    s = sub.add_parser("search", help="look up SteamGridDB game ids by name")
    s.add_argument("term")
    args = parser.parse_args()
    if args.cmd == "apply":
        apply(args.manifest, art=not args.no_art)
    elif args.cmd == "remove":
        remove()
    elif args.cmd == "status":
        return 0 if is_applied() else 1
    elif args.cmd == "new-accounts":
        for name in new_accounts():
            print(name)
    elif args.cmd == "drifted":
        for name in drifted():
            print(name)
    elif args.cmd == "stale":
        moved = stale(args.manifest)
        for title in moved:
            print(title)
        return 1 if moved else 0
    elif args.cmd == "sync":
        sync(args.manifest, art=not args.no_art)
    elif args.cmd == "missing":
        for title, new in missing(args.manifest):
            print(f"{title} (new)" if new else title)
    elif args.cmd == "check":
        return show_results(args.manifest)
    elif args.cmd == "deleted":
        for title in sorted({t for games in gone(args.manifest).values() for t in games.values()}):
            print(title)
    elif args.cmd == "put-back":
        put_back(args.manifest)
        apply(args.manifest)
    elif args.cmd == "leave-out":
        leave_out(args.manifest)
    elif args.cmd == "add":
        add(args.manifest, args.titles)
    elif args.cmd == "capture":
        capture(args.manifest)
    elif args.cmd == "fix":
        fix(args.manifest, args.title, args.game)
    elif args.cmd == "review":
        review(args.manifest)
    elif args.cmd == "search":
        search(args.term)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyRejected as e:
        sys.exit(str(e))
