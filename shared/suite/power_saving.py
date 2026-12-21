# Sets the PC's power state all the time, or one state while a game runs, one while a media app runs and one while
# neither does, and puts back the PC's own state afterwards.
# The tray app calls tick() with its game check, so it follows whatever Steam says is running
import re
import subprocess
from pathlib import Path

from suite_common import CONFIG, SHARE, WINDOWS, read_json, write_json

ON = SHARE / "power-saving-on"
PREFS = CONFIG / "power-saving.json"
# What the suite changed, so the profile from before goes back even after the tray app was closed or crashed
STATE = SHARE / "power-saving-state.json"
# What the PC can be doing, each with its own power state. "" leaves the PC's own state alone
ACTIVITIES = {"gaming": "While gaming", "watching": "While watching", "idle": "While idle"}
KEEP = ""
DEFAULTS = {
    "always": False,
    "states": {"always": "saver", "gaming": "saver", "watching": KEEP, "idle": KEEP},
    "steam_games": False,
    "apps": {},
}
# What an app can be marked as, by the id Steam runs it under. "none" never changes the power mode
APP_KINDS = {"game": "Game", "media": "Media", "none": "Neither"}

# What Steam is running, as the suite sorts it
IDLE, GAMING, WATCHING, STEAM = "idle", "gaming", "watching", "steam"

# Linux: the power profile service, which power-profiles-daemon and TuneD's tuned-ppd both offer under these names
PPD = (
    ("org.freedesktop.UPower.PowerProfiles", "/org/freedesktop/UPower/PowerProfiles"),
    ("net.hadess.PowerProfiles", "/net/hadess/PowerProfiles"),
)
PROFILES = {"saver": "power-saver", "balanced": "balanced", "performance": "performance"}
# Windows: the Power saver plan, or where a PC has only Balanced (most laptops with modern standby), Windows 11's
# "Best power efficiency" power mode on top of it
SAVER_SCHEME = "a1841308-3541-4fab-bc81-f71556f20b4a"
BALANCED_SCHEME = "381b4222-f694-41f0-9685-ff5bb260df2e"
EFFICIENCY_OVERLAY = "961cc777-2547-4f9d-8174-7d86181b8a7a"
# Balanced with no power mode on top, and Best performance
NO_OVERLAY = "00000000-0000-0000-0000-000000000000"
PERFORMANCE_OVERLAY = "ded574b5-45a0-4f42-8737-46345c09c238"
OVERLAYS = ((EFFICIENCY_OVERLAY, "Best power efficiency"), (NO_OVERLAY, "Balanced"), (PERFORMANCE_OVERLAY, "Best performance"))
PROFILE_NAMES = {"power-saver": "Power saver", "balanced": "Balanced", "performance": "Performance"}
NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}


# Settings from before each activity had its own state: one mode that saved power, or a state for idle only
def _old_states(saved):
    mode = saved.get("mode")
    if mode == "always":
        return True, {}
    if mode in ("watching", "gaming"):
        return False, {"gaming": KEEP, mode: "saver"}
    if mode == "idle":
        old = saved.get("idle_state")
        return False, {"gaming": KEEP, "idle": old if old in ("saver", "balanced", "performance") else "saver"}
    return False, {}


def read_prefs():
    saved = read_json(PREFS, {}) or {}
    if not isinstance(saved, dict):
        saved = {}
    prefs = {**DEFAULTS, "states": dict(DEFAULTS["states"])}
    always, states = _old_states(saved) if "states" not in saved else (bool(saved.get("always")), saved.get("states"))
    prefs["always"] = always
    if isinstance(states, dict):
        prefs["states"].update({k: v for k, v in states.items() if k in prefs["states"] and isinstance(v, str)})
    prefs["steam_games"] = bool(saved.get("steam_games", prefs["steam_games"]))
    apps = saved.get("apps")
    prefs["apps"] = {str(k): v for k, v in apps.items() if v in APP_KINDS and str(k).isdigit()} if isinstance(apps, dict) else {}
    return prefs


# Saves the choices from the suite window: all the time or not, the state for each, and whether Steam games count
def save_prefs(always, states, steam_games):
    prefs = read_prefs()
    prefs.update(always=bool(always), steam_games=bool(steam_games))
    prefs["states"].update({k: v for k, v in states.items() if k in prefs["states"] and isinstance(v, str)})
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


# Windows' names for a power plan's display settings: turning the display off and dimming it
DISPLAY_GROUP = "7516b95f-f776-4464-8c53-06167f40cc99"
DISPLAY_OFF = "3c0bc021-c8a8-4e07-a973-6b14cbcb2b7e"
DISPLAY_DIM = "17aaa29b-8b43-4b94-aafe-35f64daaf1ee"


# The state wanted for what is running, as the setting holds it, or "" to leave the PC's own state
def wanted(prefs, now):
    if prefs["always"]:
        return prefs["states"]["always"]
    if now == GAMING or (prefs["steam_games"] and now == STEAM):
        return prefs["states"]["gaming"]
    return prefs["states"]["watching" if now == WATCHING else "idle"]


def ppd_service():
    for name, path in PPD:
        out = run(
            ["busctl", "--system", "get-property", name, path, "net.hadess.PowerProfiles" if name.startswith("net.") else name, "ActiveProfile"]
        )
        if out.returncode == 0:
            return name, path
    return None


def ppd_profiles(service):
    name, path = service
    iface = "net.hadess.PowerProfiles" if name.startswith("net.") else name
    out = run(["busctl", "--system", "get-property", name, path, iface, "Profiles"])
    return re.findall(r'"Profile" s "([^"]+)"', out.stdout) if out.returncode == 0 else []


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


# The power plans this PC has, as GUID and name. Windows' power API gives the names as they are, while powercfg's
# output goes through the console code page, which turns a vendor plan's trademark sign into a T
def schemes():
    try:
        found = plan_names() if WINDOWS else []
    except OSError:
        found = []
    if found:
        return found
    guid = r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
    found = re.findall(guid + r"\s+\(([^)]*)\)", run(["powercfg", "/list"]).stdout, re.IGNORECASE)
    return [(g.lower(), name.strip()) for g, name in found]


def plan_names():
    import ctypes
    import uuid

    powrprof = ctypes.windll.powrprof
    access_scheme = 16
    plans = []
    for index in range(64):
        g = _guid("00000000-0000-0000-0000-000000000000")
        size = ctypes.c_ulong(16)
        if powrprof.PowerEnumerate(None, None, None, access_scheme, index, ctypes.byref(g), ctypes.byref(size)) != 0:
            break
        length = ctypes.c_ulong(0)
        powrprof.PowerReadFriendlyName(None, ctypes.byref(g), None, None, None, ctypes.byref(length))
        name = ctypes.create_string_buffer(length.value or 2)
        if powrprof.PowerReadFriendlyName(None, ctypes.byref(g), None, None, name, ctypes.byref(length)) != 0:
            continue
        text = name.raw[: length.value].decode("utf-16-le", errors="replace").rstrip("\0")
        plans.append((str(uuid.UUID(bytes_le=bytes(g.bytes))), text))
    return plans


# A display timeout of a power plan while plugged in, in seconds, or None when this PC has no such setting. 0 is never
def display_timeout(plan, setting):
    import ctypes

    value = ctypes.c_ulong(0)
    where = [ctypes.byref(_guid(g)) for g in (plan, DISPLAY_GROUP, setting)]
    return None if ctypes.windll.powrprof.PowerReadACValueIndex(None, *where, ctypes.byref(value)) else value.value


def set_display_timeout(plan, setting, seconds):
    import ctypes

    where = [ctypes.byref(_guid(g)) for g in (plan, DISPLAY_GROUP, setting)]
    code = ctypes.windll.powrprof.PowerWriteACValueIndex(None, *where, seconds)
    if code:
        raise OSError(f"Windows refused the display timeout with error {code}")


# Windows uses changed timeouts once the plan in use is set again
def reapply_scheme():
    import ctypes

    plan = scheme_get()
    if plan:
        ctypes.windll.powrprof.PowerSetActiveScheme(None, ctypes.byref(_guid(plan)))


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


# "at" starts empty, not 0: time.monotonic() counts from boot on Linux, so a tray started in the PC's first minute would
# otherwise keep an empty method for that minute and aim for a Windows power mode
_method = {"at": None, "how": ""}


# method() runs powercfg or busctl, so the 2 second check asks it at most once a minute
def cached_method():
    import time

    if _method["at"] is None or time.monotonic() - _method["at"] > 60:
        _method.update(at=time.monotonic(), how=method())
    return _method["how"]


def current(how):
    if how == "ppd":
        service = ppd_service()
        return ppd_get(service) if service else ""
    return scheme_get() if how == "scheme" else overlay_get()


# The profile, plan or power mode for a setting. "saver" and "balanced" stand for this PC's own, as the defaults and
# settings from before each activity had a state use them, and anything else is already a profile name or GUID
def target(how, state="saver"):
    if how == "ppd":
        return PROFILES.get(state, state)
    if state == "balanced":
        return BALANCED_SCHEME if how == "scheme" else NO_OVERLAY
    if state in ("saver", "performance"):
        return SAVER_SCHEME if how == "scheme" else EFFICIENCY_OVERLAY
    return state


# The states this PC offers, as value and name: the power profile service's profiles on Linux, and on Windows the power
# plans, or the power modes on a PC with only Balanced
def states(how=None):
    how = method() if how is None else how
    if how == "ppd":
        service = ppd_service()
        return [(p, PROFILE_NAMES.get(p, p.replace("-", " ").capitalize())) for p in (ppd_profiles(service) if service else [])]
    if how == "scheme":
        return schemes()
    return list(OVERLAYS) if how == "overlay" else []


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


# Switches to a state and remembers what it was. Already in that state, there is nothing to put back later.
# Moving from one held state to another keeps what the PC had before the first, and the record is written before the
# switch, so a second check running at the same moment finds it instead of taking the new state as the PC's own
def engage(state="saver"):
    how = method()
    if not how:
        raise OSError("this PC has no power profile service (power-profiles-daemon or tuned-ppd)")
    want = target(how, state)
    held_before = read_json(STATE, None) or {}
    now = current(how)
    if held_before.get("how") == how and now == held_before.get("target"):
        before = held_before.get("before", "")
    else:
        before = now if now != want else ""
    write_json(STATE, {"how": how, "target": want, "before": before if before != want else ""})
    if now != want:
        switch(how, want)


# Puts back the profile from before, unless someone changed it since, which then stays as they chose
def release():
    state = read_json(STATE, None)
    if not state:
        return
    how, before = state.get("how", ""), state.get("before", "")
    try:
        if before and current(how) == state.get("target", target(how)):
            switch(how, before)
    finally:
        STATE.unlink(missing_ok=True)


def engaged():
    return STATE.exists()


# The profile, plan or power mode the suite holds the PC in, or None while the PC keeps its own
def held():
    if not engaged():
        return None
    state = read_json(STATE, None) or {}
    return state.get("target") or target(state.get("how", ""))


# One check from the tray app's game timer. Only a change of what is wanted touches the power profile.
# Returns the state now held, or "" while the PC keeps its own
def tick():
    prefs = read_prefs()
    state = wanted(prefs, IDLE if prefs["always"] else activity()) if ON.exists() else KEEP
    want = target(cached_method(), state) if state else None
    if held() != want:
        if want:
            engage(want)
        else:
            release()
    return want or ""


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "status":
        print(f"on={ON.exists()} prefs={read_prefs()} activity={activity()} engaged={engaged()} method={method()}")
    else:
        print(tick())
    sys.exit(0)
