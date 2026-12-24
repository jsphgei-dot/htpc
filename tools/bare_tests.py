#!/usr/bin/env python3
# Runs the unit tests as GitHub's test PCs do, with an empty home folder and none of the desktop's programs
# Arguments go to unittest in place of the whole suite of tests
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Starts of the names of programs that a TV PC has and GitHub's test PCs don't
DESKTOP = (
    *("flatpak", "steam", "gamescope", "sunshine", "rclone", "tailscale", "krfb", "kscreen", "kwin", "kwallet", "kdialog"),
    *("kreadconfig", "kwriteconfig", "plasma", "qdbus", "notify-send", "zenity", "wpctl", "pactl", "pw-", "xdotool"),
    *("rpm", "dnf", "bootc", "mount.cifs", "smbclient"),
)
KEEP = ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "PROGRAMDATA", "NUMBER_OF_PROCESSORS", "LANG", "TEMP", "TMP", "USERNAME", "USER")


# Fills FOLDER with links to this PC's programs, apart from the desktop's
def programs(folder):
    folder.mkdir()
    for place in ("/usr/sbin", "/usr/bin"):
        for name in os.listdir(place):
            link = folder / name
            if not name.startswith(DESKTOP) and not link.is_symlink():
                link.symlink_to(os.path.join(place, name))
    return str(folder)


def main():
    with tempfile.TemporaryDirectory(prefix="htpc-bare-", ignore_cleanup_errors=True) as tmp:
        home = Path(tmp) / "home"
        env = {k: v for k, v in os.environ.items() if k.upper() in KEEP}
        env |= {"HOME": str(home), "QT_QPA_PLATFORM": "offscreen", "PYTHONDONTWRITEBYTECODE": "1"}
        if sys.platform == "win32":
            local, roaming = home / "AppData/Local", home / "AppData/Roaming"
            env |= {"USERPROFILE": str(home), "LOCALAPPDATA": str(local), "APPDATA": str(roaming)}
            local.mkdir(parents=True)
            roaming.mkdir()
            system = os.path.join(os.environ["SYSTEMROOT"], "System32")
            git = [str(p) for p in (Path(os.environ["PROGRAMFILES"]) / "Git").glob("cmd")]
            env["PATH"] = os.pathsep.join([system, os.path.join(system, "WindowsPowerShell", "v1.0"), *git])
        else:
            home.mkdir()
            env["PATH"] = programs(Path(tmp) / "bin")
        tests = sys.argv[1:] or ["discover", "-s", "shared/suite/tests", "-q"]
        return subprocess.run([sys.executable, "-m", "unittest", *tests], cwd=ROOT, env=env).returncode


if __name__ == "__main__":
    sys.exit(main())
