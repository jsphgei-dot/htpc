# Paths and small helpers shared by the suite modules on Linux and Windows
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

WINDOWS = sys.platform == "win32"
HOME = Path.home()
LOCALAPPDATA = Path(os.environ.get("LOCALAPPDATA") or HOME / "AppData/Local")
SHARE = LOCALAPPDATA / "htpc-suite" if WINDOWS else HOME / ".local/share/htpc-suite"
CONFIG = HOME / ".config/htpc-suite"
# The suite's own copies of programs, which updates replace whole, and the data each keeps apart from any copy the owner
# has, which updates never touch. Keeping both inside the suite's folder is what lets it come out without a trace
PROGRAMS = SHARE / "programs"
PROGRAM_DATA = SHARE / "program-data"
# The Windows YouTube TV kiosk, its data in the suite's folder, and where older suites and the kiosk itself kept them
KIOSK_DIR = PROGRAMS / "youtube-tv-kiosk"
KIOSK_DATA = PROGRAM_DATA / "youtube-tv-kiosk"
KIOSK_OLD_DIR = LOCALAPPDATA / "Programs/youtube-tv-kiosk"
KIOSK_OLD_DATA = LOCALAPPDATA / "YouTubeTVKiosk"


# The launch option that keeps the kiosk's data in the suite's folder. Only once the kiosk takes -DataRoot (kiosk v1.10
# and later), since an older one stops at an option it doesn't know, and only once the data has moved there, since
# the kiosk would otherwise start with an empty profile and lose the YouTube login
def kiosk_data_option():
    try:
        takes_it = "$DataRoot" in (KIOSK_DIR / "youtube-tv-kiosk.ps1").read_text(encoding="utf-8-sig")
    except OSError:
        return ""
    return f'-DataRoot "{KIOSK_DATA}" ' if takes_it and (KIOSK_DATA.exists() or not KIOSK_OLD_DATA.exists()) else ""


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


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True))
    os.replace(tmp, path)


# Downloads to a partial file first so a failed download never leaves a broken file in place
def fetch_json(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "htpc-suite"})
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


def which(name):
    return shutil.which(name) or (shutil.which(name, path=saved_path()) if WINDOWS else None)


def installed_flatpaks():
    if not shutil.which("flatpak"):
        return set()
    out = subprocess.run(["flatpak", "list", "--app", "--columns=application"], capture_output=True, text=True)
    return set(out.stdout.split())
