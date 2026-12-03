# Restarts programs that an update changed while they were open, so they run the new version straight away
# A program Steam started is started again through Steam, which gives it back its session and controller layout
# Programs are only asked to close, never killed, so one that won't close keeps running the old version
import contextlib
import json
import ntpath
import os
import signal
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from suite_common import HOME, NO_WINDOW, WINDOWS, start_outside_job

# How long a program gets to close before it is left running
CLOSE_WAIT = 30
# Steam needs a moment after a game ends before it starts that game again
STEAM_SETTLE = 2
SHELLS = ("bash", "sh")
# A script there is one of the suite's launchers, like the kiosk, so starting it again starts the whole program
LAUNCHERS = HOME / ".local/bin"
# Windows programs that start the one an update changed, so they are what gets started again
WINDOWS_LAUNCHERS = ("youtube-tv-kiosk.exe",)
# The names Windows programs run under, by part key or winget id, since the package ids don't say
WINDOWS_EXES = {
    "switchfin": ("switchfin.exe",),
    "retroarch": ("retroarch.exe",),
    "dolphin": ("dolphin.exe",),
    "melonds": ("melonds.exe",),
    "azahar": ("azahar.exe",),
    "pcsx2": ("pcsx2-qt.exe", "pcsx2.exe"),
    "cemu": ("cemu.exe",),
    "Brave.Brave": ("brave.exe",),
    "AntiMicroX.antimicrox": ("antimicrox.exe",),
}
NAMES = {"com.brave.Browser": "Brave", "Brave.Brave": "Brave", "io.github.antimicrox.antimicrox": "AntiMicroX", "AntiMicroX.antimicrox": "AntiMicroX"}


# What an update changes: a flatpak app or a launcher script on Linux, or program names on Windows
@dataclass(frozen=True)
class Target:
    name: str
    flatpak: str = ""
    script: str = ""
    exes: tuple = ()
    # Only processes running from this folder, for the suite's own copy of a program, so an update never closes the
    # copy the owner runs from somewhere else
    folder: str = ""


@dataclass
class Proc:
    pid: int
    ppid: int
    name: str
    argv: list = field(default_factory=list)
    command: str = ""
    path: str = ""


# One open copy of a program: root is the process whose end means it closed, and close lists what is asked to close
@dataclass
class Running:
    name: str
    root: int
    close: list
    game: int = 0
    argv: list = None
    env: dict = None
    cwd: str = None
    command: str = ""


def package_target(key, name, package, folder=""):
    if WINDOWS:
        exes = WINDOWS_EXES.get(key) or WINDOWS_EXES.get(package)
        return Target(name, exes=exes, folder=str(folder) if folder else "") if exes else None
    return Target(name, flatpak=package)


def need_target(package, folder=""):
    return package_target(package, NAMES.get(package, package), package, folder)


def kiosk_target():
    if WINDOWS:
        return Target("YouTube TV kiosk", exes=("youtube-tv-kiosk.exe",))
    return Target("YouTube TV kiosk", script=str(LAUNCHERS / "youtube-tv-kiosk.sh"))


def linux_table():
    table = {}
    for d in Path("/proc").glob("[0-9]*"):
        try:
            # The name in stat can hold spaces and brackets, so the fields after it are found from the last bracket
            fields = (d / "stat").read_text().rsplit(")", 1)[1].split()
            name = (d / "comm").read_text().strip()
            argv = [a.decode(errors="replace") for a in (d / "cmdline").read_bytes().split(b"\0")[:-1]]
        except (OSError, IndexError):
            continue
        if fields[0] != "Z":
            table[int(d.name)] = Proc(int(d.name), int(fields[1]), name, argv)
    return table


def windows_table():
    out = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "Get-CimInstance Win32_Process | Select-Object Name,ProcessId,ParentProcessId,CommandLine,ExecutablePath | ConvertTo-Json -Compress",
        ],
        capture_output=True,
        text=True,
        **NO_WINDOW,
    ).stdout
    rows = json.loads(out or "[]")
    rows = [rows] if isinstance(rows, dict) else rows
    return {
        r["ProcessId"]: Proc(
            r["ProcessId"],
            r["ParentProcessId"],
            (r.get("Name") or "").lower(),
            command=r.get("CommandLine") or "",
            path=r.get("ExecutablePath") or "",
        )
        for r in rows
    }


# Where the suite's own Flatpak installation keeps its apps, which tells its copies from the owner's
SUITE_FLATPAK_DIR = "/var/lib/htpc-suite/flatpak/"


def suite_instance(instance):
    try:
        info = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"), ".flatpak", instance, "info").read_text()
    except OSError:
        return False
    return any(line.startswith("app-path=" + SUITE_FLATPAK_DIR) for line in info.splitlines())


# The bwrap process of each flatpak app instance, the app it runs and whether it is the suite's own copy
def flatpak_instances():
    out = subprocess.run(["flatpak", "ps", "--columns=instance,pid,application"], capture_output=True, text=True).stdout
    found = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[1].isdigit():
            found.append((int(parts[1]), parts[2], suite_instance(parts[0])))
    return found


def ancestors(table, pid):
    seen = set()
    while pid in table and pid not in seen and pid > 1:
        seen.add(pid)
        yield table[pid]
        pid = table[pid].ppid


def children(table):
    kids = {}
    for p in table.values():
        kids.setdefault(p.ppid, []).append(p.pid)
    return kids


# The app itself, below the bwrap sandbox processes that hold it
def app_process(table, kids, pid):
    while table[pid].name == "bwrap" and kids.get(pid):
        pid = min(kids[pid])
    return pid


# Steam starts a game under its reaper with the app id on the command line, and shortcuts have the top bit set
def steam_game(proc):
    if proc.name != "reaper" or "SteamLaunch" not in proc.argv:
        return 0
    for arg in proc.argv:
        if arg.startswith("AppId=") and arg[6:].isdigit():
            return game_id(int(arg[6:]))
    return 0


def game_id(appid):
    return (appid << 32) | 0x02000000 if appid & 0x80000000 else appid


def same_file(a, b):
    return os.path.realpath(a) == os.path.realpath(b)


def is_launcher(proc, script=""):
    if proc.name not in SHELLS or len(proc.argv) < 2:
        return False
    if script:
        return same_file(proc.argv[1], script)
    return os.path.dirname(os.path.abspath(proc.argv[1])) == str(LAUNCHERS)


def environ(pid):
    try:
        raw = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return None
    return dict(item.split("=", 1) for item in raw.decode(errors="replace").split("\0") if "=" in item)


def cwd(pid):
    try:
        return os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        return None


# Works out how a Linux program was started, so it can be started the same way again
def linux_origin(name, table, start, app):
    chain = list(ancestors(table, start))
    for p in chain:
        game = steam_game(p)
        if game:
            return Running(name, p.pid, [], game=game)
    for i, p in enumerate(chain):
        if not is_launcher(p):
            continue
        # A launcher that runs itself again through a wrapper like systemd-inhibit started above the wrapper
        top = i
        while top + 1 < len(chain) and any(same_file(a, p.argv[1]) for a in chain[top + 1].argv[1:] if a.startswith("/")):
            top += 1
        parent = chain[top + 1].pid if top + 1 < len(chain) else 0
        return Running(name, chain[top].pid, [], argv=p.argv[1:], env=environ(parent), cwd=cwd(p.pid))
    inner = table[start].argv
    inner = inner[inner.index("--") + 1 :] if "--" in inner else []
    if not app or not inner:
        return None
    argv = ["flatpak", "run", "--installation=htpc-suite", f"--command={inner[0]}", app, *inner[1:]]
    return Running(name, start, [], argv=argv, env=environ(table[start].ppid), cwd=cwd(start))


def find_linux(target, table, instances):
    portal = {pid for pid, p in table.items() if p.name == "flatpak-portal"}
    # Sandboxes a program opens for its own helpers, like Brave's, belong to the program and close with it
    instances = [(pid, app, own) for pid, app, own in instances if pid in table and table[pid].ppid not in portal]
    # Only the suite's own copy restarts after its update, never a copy the owner runs
    starts = [(pid, app) for pid, app, own in instances if own and app == target.flatpak] if target.flatpak else []
    if target.script:
        starts += [(p.pid, "") for p in table.values() if is_launcher(p, target.script)]
    kids = children(table)
    found = {}
    for pid, app in starts:
        r = linux_origin(target.name, table, pid, app)
        if not r or r.root in found:
            continue
        inside = [i for i, _, _ in instances if any(a.pid == r.root for a in ancestors(table, i))]
        r.close = [app_process(table, kids, i) for i in inside] or [pid]
        found[r.root] = r
    return list(found.values())


def running_app():
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            return int(winreg.QueryValueEx(k, "RunningAppID")[0])
    except (OSError, ValueError):
        return 0


def windows_origin(name, table, start, appid):
    chain = list(ancestors(table, start))
    for i, p in enumerate(chain):
        if p.name == "steam.exe" and i > 0 and appid:
            return Running(name, chain[i - 1].pid, [chain[i - 1].pid], game=game_id(appid))
    root = next((p for p in reversed(chain) if p.name in WINDOWS_LAUNCHERS), table[start])
    return Running(name, root.pid, [root.pid], command=root.command, cwd=ntpath.dirname(root.path) or None)


# The kiosk's launcher has no window, so asking it to close does nothing (BUG-32). Brave is what has the window, and the
# launcher ends by itself once Brave closes
def windows_close_list(table, r):
    if table[r.root].name not in WINDOWS_LAUNCHERS:
        return r.close
    browsers = [
        p.pid
        for p in table.values()
        if p.name == "brave.exe" and table.get(p.ppid, Proc(0, 0, "")).name != "brave.exe" and any(a.pid == r.root for a in ancestors(table, p.pid))
    ]
    return browsers or r.close


def find_windows(target, table, appid=0):
    found = {}
    inside = target.folder.rstrip("\\/").lower() + "\\" if target.folder else ""
    for p in table.values():
        parent = table.get(p.ppid)
        # A program whose path can't be read never counts as the suite's own copy
        if inside and not p.path.replace("/", "\\").lower().startswith(inside.replace("/", "\\")):
            continue
        if p.name in target.exes and not (parent and parent.name == p.name) and p.command:
            r = windows_origin(target.name, table, p.pid, appid)
            r.close = windows_close_list(table, r)
            found.setdefault(r.root, r)
    return list(found.values())


def find(targets):
    if WINDOWS:
        table, appid = windows_table(), running_app()
        return [r for t in targets for r in find_windows(t, table, appid)]
    table, instances = linux_table(), flatpak_instances()
    return [r for t in targets for r in find_linux(t, table, instances)]


def alive(pid):
    import save_sync

    return save_sync.pid_alive(pid)


# Sends the program's visible windows the close message. taskkill without /F left the full screen kiosk's Brave open on
# 20 November 2026 (BUG-32). True when it had a window to close
def close_windows(pid):
    import ctypes

    import screens

    handles = [hwnd for hwnd, _ in screens.windows({pid})]
    for hwnd in handles:
        ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    return bool(handles)


# Asks each program to close the way its window's close button would, and waits for it to finish
def close(found, wait=CLOSE_WAIT):
    for r in found:
        print(f"Closing {r.name} to start the new version")
        for pid in r.close:
            if WINDOWS:
                if not close_windows(pid):
                    subprocess.run(["taskkill", "/PID", str(pid), "/T"], capture_output=True, **NO_WINDOW)
            else:
                with contextlib.suppress(OSError):
                    os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + wait
    while any(alive(r.root) for r in found) and time.monotonic() < deadline:
        time.sleep(0.5)
    closed = []
    for r in found:
        if alive(r.root):
            print(f"{r.name} didn't close, so it runs the old version until you close it")
        else:
            closed.append(r)
    return closed


def start(r):
    if r.game:
        import steam_games

        time.sleep(STEAM_SETTLE)
        url = f"steam://rungameid/{r.game}"
        if WINDOWS:
            os.startfile(url)
        else:
            subprocess.Popen(
                steam_games.steam_command() + [url],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
    elif WINDOWS:
        # Outside Steam's job, or an update run from the Update HTPC Suite shortcut keeps it playing (BUG-21)
        start_outside_job(r.command, r.cwd)
    else:
        subprocess.Popen(
            r.argv, env=r.env, cwd=r.cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
        )
    print(f"Started {r.name} again")


# Restarts the targets that are open around an update. Windows can't replace a running program, so there they close
# first; Linux updates under a running program, so it stays open for the update and closes after
@contextlib.contextmanager
def restarting(targets):
    targets = [t for t in targets if t]
    found = []
    if targets:
        try:
            found = find(targets)
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            print(f"Couldn't check which programs are open ({e}), so they keep running until you close them")
    closed = close(found) if WINDOWS and found else []
    try:
        yield
    finally:
        if found and not WINDOWS:
            closed = close(found)
        for r in closed:
            try:
                start(r)
            except OSError as e:
                print(f"Couldn't start {r.name} again ({e}), so start it yourself")
