# Paths and small helpers shared by the suite modules on Linux and Windows
import errno
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

WINDOWS = sys.platform == "win32"
HOME = Path.home()
LOCALAPPDATA = Path(os.environ.get("LOCALAPPDATA") or HOME / "AppData/Local")
SHARE = LOCALAPPDATA / "htpc-suite" if WINDOWS else HOME / ".local/share/htpc-suite"
# Printed once an update can no longer stop safely, so the Steam update window greys out its Cancel button
PAST_SAFE_POINT = "Installing now, this step can't be canceled"
CONFIG = HOME / ".config/htpc-suite"
# The suite's own copies of programs, which updates replace whole, and the data each keeps apart from any copy the owner
# has, which updates never touch. Keeping both inside the suite's folder is what lets it come out without a trace
PROGRAMS = SHARE / "programs"
PROGRAM_DATA = SHARE / "program-data"
# The suite's own MinGit, which setup.ps1 downloads on a Windows PC without Git. A Git of the PC's own comes first
MINGIT = PROGRAMS / "mingit" / "cmd"
if WINDOWS and MINGIT.is_dir():
    os.environ["PATH"] += os.pathsep + str(MINGIT)
# The tray app has no console, so without this every console program it starts opens a window of its own
NO_WINDOW: dict[str, Any] = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}


def expand(path):
    return os.path.normpath(os.path.expandvars(os.path.expanduser(path)))


# Windows reads a link back as \\?\C:\... or \\?\UNC\SERVER\SHARE, so the prefix comes off to compare it with plain paths
def read_link(path):
    target = os.readlink(path)
    if target.upper().startswith("\\\\?\\UNC\\"):
        return "\\\\" + target[8:]
    return target[4:] if target.startswith("\\\\?\\") else target


def toml_string(s):
    return json.dumps(s, ensure_ascii=False)


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {} if default is None else default


# Puts a finished temporary file in place so a power cut leaves either the old file or the whole new one. Its data and
# then its folder entry are flushed to disk, since a rename alone can reach the disk before the data does
def durable_replace(tmp, path):
    with open(tmp, "rb+") as f:
        try:
            os.fsync(f.fileno())
        except OSError as e:
            if e.errno not in (errno.EINVAL, errno.ENOTSUP):
                raise
    if os.name == "nt":
        # Windows refuses the replace while another program has the file open for a moment, as the suite does reading it
        for _ in range(20):
            try:
                return os.replace(tmp, path)
            except PermissionError:
                time.sleep(0.025)
        return os.replace(tmp, path)
    os.replace(tmp, path)
    folder = os.open(os.path.dirname(os.path.abspath(path)), os.O_RDONLY)
    try:
        os.fsync(folder)
    except OSError as e:
        if e.errno not in (errno.EINVAL, errno.ENOTSUP):
            raise
    finally:
        os.close(folder)


# Runs work on each item, up to `most` at once, and gives the results in order. Each request to a network share or
# web service waits a round trip, so they overlap instead of queueing
def each(work, items, most=16):
    items = list(items)
    if len(items) < 2 or most < 2:
        return [work(i) for i in items]
    with ThreadPoolExecutor(min(most, len(items))) as pool:
        return list(pool.map(work, items))


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True))
    durable_replace(tmp, path)


# Downloads to a partial file first so a failed download never leaves a broken file in place
def fetch_json(url, timeout=30, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": "htpc-suite", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def download(url, dest, mode=None, timeout=300):
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "htpc-suite"})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    if mode is not None:
        tmp.chmod(mode)
    os.replace(tmp, dest)


# The PATH Windows has saved now, since installers add to it after this process started
def saved_path():
    import winreg

    parts = []
    for root, key in (
        (winreg.HKEY_CURRENT_USER, "Environment"),
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
    ):
        try:
            with winreg.OpenKey(root, key) as k:
                parts.append(os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]))
        except OSError:
            pass
    return os.pathsep.join(parts)


# Starts a long running program outside the session of the Steam shortcut that led here. Steam shows a shortcut as playing
# while anything it started runs, so a program an update from the Update HTPC Suite shortcut started again kept it playing
# for days (BUG-21). Steam still tracked a child that left its job on 20 November 2026, so WMI's Win32_Process.Create
# starts it, which a system service carries out. Returns the new process id
def start_outside_job(command, cwd=None, env=None):
    if not WINDOWS:
        # Steam's reaper adopts a detached child the same way, so under Steam the user manager starts it instead
        if os.environ.get("SteamGameId") and shutil.which("systemd-run"):
            where = [f"--working-directory={cwd}"] if cwd else []
            command = [
                "systemd-run",
                "--user",
                "--collect",
                "--quiet",
                # A Steam the command opens again outlives the command
                "--property=KillMode=process",
                *where,
                *(f"--setenv={k}={v}" for k, v in (env or {}).items()),
                "--",
                *command,
            ]
            env = None
        return subprocess.Popen(
            command, cwd=cwd, env=env, start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        ).pid
    line = command if isinstance(command, str) else subprocess.list2cmdline(command)
    quote = lambda text: "'" + str(text).replace("'", "''") + "'"  # noqa: E731
    script = (
        f"$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{{ CommandLine = {quote(line)}; "
        f"CurrentDirectory = {quote(cwd or os.getcwd())} }}; if ($r.ReturnValue -ne 0) {{ exit 1 }}; $r.ProcessId"
    )
    out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True, **NO_WINDOW)
    if out.returncode != 0 or not out.stdout.strip().isdigit():
        raise OSError(f"Windows could not start {line}")
    return int(out.stdout.strip())


def which(name):
    return shutil.which(name) or (shutil.which(name, path=saved_path()) if WINDOWS else None)


# Every installation, or only the one a scope flag like --user or --installation=NAME names
# The suite's own settings profile of an emulator flatpak, which htpc-emu points the emulator's config folder at
PROFILE = ".var/app/{}/htpc/config"


# With strict, a list flatpak couldn't give raises OSError, since it would look like nothing is installed
def installed_flatpaks(scope=None, strict=False):
    if not shutil.which("flatpak"):
        return set()
    out = subprocess.run(["flatpak", "list", *([scope] if scope else []), "--app", "--columns=application"], capture_output=True, text=True)
    if strict and out.returncode != 0:
        raise OSError(f"Flatpak couldn't list the installed programs: {out.stderr.strip() or f'exit code {out.returncode}'}")
    return set(out.stdout.split())
