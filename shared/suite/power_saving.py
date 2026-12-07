# Puts the PC in its power saver profile all the time, while a game runs or while a media app runs, and back afterwards.
# The tray app calls tick() with its game check, so it follows whatever Steam says is running
import re
import subprocess
from pathlib import Path

from suite_common import CONFIG, SHARE, WINDOWS, read_json, write_json

ON = SHARE / "power-saving-on"
PREFS = CONFIG / "power-saving.json"
# What the suite changed, so the profile from before goes back even after the tray app was closed or crashed
STATE = SHARE / "power-saving-state.json"
MODES = {"always": "All the time", "gaming": "While gaming", "watching": "While watching"}
DEFAULTS = {"mode": "gaming", "steam_games": False, "apps": {}}
# What an app can be marked as, by the id Steam runs it under. "none" never changes the power mode
APP_KINDS = {"game": "Game", "media": "Media", "none": "Neither"}

# What Steam is running, as the suite sorts it
IDLE, GAMING, WATCHING, STEAM = "idle", "gaming", "watching", "steam"

# Linux: the power profile service, which power-profiles-daemon and TuneD's tuned-ppd both offer under these names
PPD = (
    ("org.freedesktop.UPower.PowerProfiles", "/org/freedesktop/UPower/PowerProfiles"),
    ("net.hadess.PowerProfiles", "/net/hadess/PowerProfiles"),
)
SAVER = "power-saver"
# Windows: the Power saver plan, or where a PC has only Balanced (most laptops with modern standby), Windows 11's
# "Best power efficiency" power mode on top of it
SAVER_SCHEME = "a1841308-3541-4fab-bc81-f71556f20b4a"
EFFICIENCY_OVERLAY = "961cc777-2547-4f9d-8174-7d86181b8a7a"
NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}


def read_prefs():
    prefs = dict(DEFAULTS)
    saved = read_json(PREFS, {}) or {}
    if saved.get("mode") in MODES:
        prefs["mode"] = saved["mode"]
    prefs["steam_games"] = bool(saved.get("steam_games", prefs["steam_games"]))
    apps = saved.get("apps")
    prefs["apps"] = {str(k): v for k, v in apps.items() if v in APP_KINDS and str(k).isdigit()} if isinstance(apps, dict) else {}
    return prefs


def save_prefs(mode, steam_games):
    prefs = read_prefs()
    prefs.update(mode=mode if mode in MODES else DEFAULTS["mode"], steam_games=bool(steam_games))
    write_json(PREFS, prefs)


# Marks one app, any Steam game or shortcut, as a game, media or neither, or with kind None goes back to the default
def set_app_kind(appid, kind):
    prefs = read_prefs()
    prefs["apps"].pop(str(appid), None)
    if kind in APP_KINDS:
        prefs["apps"][str(appid)] = kind
    write_json(PREFS, prefs)


# The suite's own sorting with the owner's marks on top
def all_kinds(prefs=None):
    kinds = dict(suite_kinds())
    marks = {"game": GAMING, "media": WATCHING, "none": IDLE}
    kinds.update({int(k): marks[v] for k, v in (prefs or read_prefs())["apps"].items()})
    return kinds


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=False, **NO_WINDOW)


# The app ids Steam has running: from the registry on Windows, and on Linux from the reaper wrapper Steam starts
# every game and shortcut in, whose command line holds AppId=
def running_ids():
    if WINDOWS:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                appid = int(winreg.QueryValueEx(k, "RunningAppID")[0])
        except (OSError, ValueError):
            return set()
        return {appid} if appid else set()
    ids = set()
    for cmdline in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            args = cmdline.read_bytes().split(b"\0")
        except OSError:
            continue
        if b"SteamLaunch" not in args:
            continue
        for arg in args:
            if arg.startswith(b"AppId="):
                try:
                    ids.add(int(arg[6:]))
                except ValueError:
                    pass
    return ids


_kinds = {"key": None, "map": {}}


# The suite's shortcuts by the id Steam runs them under: every manifest game is a game, and an app counts by its kind.
# An app with no kind, like Update HTPC Suite, never changes the power profile
def suite_kinds():
    import steam_games

    path = steam_games.MANIFEST
    try:
        key = (str(path), path.stat().st_mtime_ns)
    except OSError:
        return {}
    if _kinds["key"] != key:
        m = steam_games.load_manifest(path)
        kinds = {steam_games.local_id(g["appid"]): GAMING for g in m["game"] if "appid" in g}
        for a in m["app"]:
            kind = {"game": GAMING, "media": WATCHING}.get(a.get("kind", ""), IDLE)
            if "appid" in a:
                kinds[steam_games.local_id(a["appid"])] = kind
        _kinds.update(key=key, map=kinds)
    return _kinds["map"]


# What is running, with a media app ahead of a game when both are, then the suite's games, then any other Steam game
def activity(ids=None, kinds=None):
    ids = running_ids() if ids is None else ids
    if not ids:
        return IDLE
    kinds = all_kinds() if kinds is None else kinds
    # A shortcut's id can come as its 64 bit game id, whose top half is the shortcut's app id
    found = set()
    for appid in ids:
        appid = appid >> 32 if appid > 0xFFFFFFFF else appid
        # Store games and shortcuts the suite didn't make count as Steam games
        found.add(kinds.get(appid, STEAM))
    for kind in (WATCHING, GAMING, STEAM):
        if kind in found:
            return kind
    return IDLE


# Tools Steam installs alongside games, which never run as a game or app of their own
TOOLS = re.compile(r"^(Proton|Steam Linux Runtime|Steamworks Common|SteamVR)", re.IGNORECASE)


# Installed Steam store apps as app id to name, from the app manifests in every Steam library folder
def store_apps(root):
    folders = {root}
    try:
        text = (root / "steamapps/libraryfolders.vdf").read_text(encoding="utf-8", errors="replace")
        folders |= {Path(m.replace("\\\\", "\\")) for m in re.findall(r'"path"\s+"([^"]+)"', text)}
    except OSError:
        pass
    apps = {}
    for folder in folders:
        for acf in (folder / "steamapps").glob("appmanifest_*.acf"):
            try:
                text = acf.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            appid, name = re.search(r'"appid"\s+"(\d+)"', text), re.search(r'"name"\s+"([^"]+)"', text)
            if appid and name and not TOOLS.match(name[1]):
                apps[int(appid[1])] = name[1]
    return apps


# Every app the owner can mark, as (app id, name, what it counts as unless marked): the shortcuts in each Steam account
# and the installed store apps. The suite's own game shortcuts are left out, since they are always games
def markable_apps():
    import steam_games
    import vdf

    suite = suite_kinds()
    games = {i for i, k in suite.items() if k == GAMING}
    found = {}
    for account in steam_games.accounts():
        try:
            shortcuts = steam_games.read_shortcuts(account)[1]
        except (OSError, ValueError):
            continue
        for sc in shortcuts.values():
            appid = vdf.unsigned(sc.get("appid", 0))
            name = sc.get("appname") or sc.get("AppName") or ""
            if appid and name and appid not in games:
                found[appid] = name
    try:
        found.update(store_apps(steam_games.steam_root()))
    except OSError:
        pass
    return sorted(((i, n, suite.get(i, STEAM)) for i, n in found.items()), key=lambda a: a[1].lower())


def wanted(prefs, now):
    if prefs["mode"] == "always":
        return True
    if prefs["mode"] == "watching":
        return now == WATCHING
    return now == GAMING or (prefs["steam_games"] and now == STEAM)


def ppd_service():
    for name, path in PPD:
        out = run(
            ["busctl", "--system", "get-property", name, path, "net.hadess.PowerProfiles" if name.startswith("net.") else name, "ActiveProfile"]
        )
        if out.returncode == 0:
            return name, path
    return None


def ppd_get(service):
    name, path = service
    iface = "net.hadess.PowerProfiles" if name.startswith("net.") else name
    out = run(["busctl", "--system", "get-property", name, path, iface, "ActiveProfile"])
    match = re.match(r's "([^"]*)"', out.stdout.strip())
    return match[1] if out.returncode == 0 and match else ""


def ppd_set(service, profile):
    name, path = service
    iface = "net.hadess.PowerProfiles" if name.startswith("net.") else name
    out = run(["busctl", "--system", "set-property", name, path, iface, "ActiveProfile", "s", profile])
    if out.returncode != 0:
        raise OSError(out.stderr.strip() or f"busctl failed with {out.returncode}")


def scheme_get():
    out = run(["powercfg", "/getactivescheme"])
    match = re.search(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", out.stdout.lower())
    return match[1] if match else ""


def has_saver_scheme():
    return SAVER_SCHEME in run(["powercfg", "/list"]).stdout.lower()


def _guid(text):
    import ctypes
    import uuid

    class GUID(ctypes.Structure):
        _fields_ = [("bytes", ctypes.c_ubyte * 16)]

    g = GUID()
    ctypes.memmove(ctypes.byref(g), uuid.UUID(text).bytes_le, 16)
    return g


def overlay_get():
    import ctypes
    import uuid

    g = _guid("00000000-0000-0000-0000-000000000000")
    if ctypes.windll.powrprof.PowerGetEffectiveOverlayScheme(ctypes.byref(g)) != 0:
        return ""
    return str(uuid.UUID(bytes_le=bytes(g.bytes)))


def overlay_set(text):
    import ctypes

    if ctypes.windll.powrprof.PowerSetActiveOverlayScheme(_guid(text)) != 0:
        raise OSError("Windows refused the power mode change")


# Can this PC switch to power saving at all, and how
def method():
    if WINDOWS:
        return "scheme" if has_saver_scheme() else "overlay"
    return "ppd" if ppd_service() else ""


def current(how):
    if how == "ppd":
        service = ppd_service()
        return ppd_get(service) if service else ""
    return scheme_get() if how == "scheme" else overlay_get()


def target(how):
    return {"ppd": SAVER, "scheme": SAVER_SCHEME, "overlay": EFFICIENCY_OVERLAY}[how]


def switch(how, value):
    if how == "ppd":
        service = ppd_service()
        if not service:
            raise OSError("no power profile service is running")
        ppd_set(service, value)
    elif how == "scheme":
        out = run(["powercfg", "/setactive", value])
        if out.returncode != 0:
            raise OSError(out.stdout.strip() or out.stderr.strip() or "powercfg failed")
    else:
        overlay_set(value)


# Switches to power saving and remembers what it was. Already in power saving, there is nothing to put back later
def engage():
    how = method()
    if not how:
        raise OSError("this PC has no power profile service (power-profiles-daemon or tuned-ppd)")
    before = current(how)
    if before != target(how):
        switch(how, target(how))
    write_json(STATE, {"how": how, "before": before if before != target(how) else ""})


# Puts back the profile from before, unless someone changed it since, which then stays as they chose
def release():
    state = read_json(STATE, None)
    if not state:
        return
    how, before = state.get("how", ""), state.get("before", "")
    try:
        if before and current(how) == target(how):
            switch(how, before)
    finally:
        STATE.unlink(missing_ok=True)


def engaged():
    return STATE.exists()


# One check from the tray app's game timer. Only a change of what is wanted touches the power profile
def tick():
    prefs = read_prefs()
    want = ON.exists() and wanted(prefs, IDLE if prefs["mode"] == "always" else activity())
    if want and not engaged():
        engage()
    elif not want and engaged():
        release()
    return want


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "status":
        print(f"on={ON.exists()} prefs={read_prefs()} activity={activity()} engaged={engaged()} method={method()}")
    else:
        print(tick())
    sys.exit(0)
