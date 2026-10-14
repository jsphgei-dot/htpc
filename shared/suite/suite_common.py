# Paths and small helpers shared by the suite modules on Linux and Windows
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

WINDOWS = sys.platform == "win32"
HOME = Path.home()
LOCALAPPDATA = Path(os.environ.get("LOCALAPPDATA") or HOME / "AppData/Local")
SHARE = LOCALAPPDATA / "htpc-suite" if WINDOWS else HOME / ".local/share/htpc-suite"
CONFIG = HOME / ".config/htpc-suite"


def expand(path):
    return os.path.normpath(os.path.expandvars(os.path.expanduser(path)))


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


def installed_flatpaks():
    if not shutil.which("flatpak"):
        return set()
    out = subprocess.run(["flatpak", "list", "--app", "--columns=application"], capture_output=True, text=True)
    return set(out.stdout.split())
