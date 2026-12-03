# Runs a tray started update's installer and puts the previous version back when it fails or the new version won't start.
# It only uses the standard library and stays in memory, since the installer replaces the suite's files around it
import json
import os
import subprocess
import sys
from pathlib import Path

FLAGS = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True, text=True).stdout.strip()


def install(command, log):
    with open(log, "a", encoding="utf-8") as f:
        return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, creationflags=FLAGS).returncode


def starts(command):
    try:
        return subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=120, creationflags=FLAGS).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


# Update checks refuse uncommitted changes and save local commits first, so moving back loses nothing. A checkout someone
# has moved since the update isn't touched
def move_back(repos):
    skipped = {}
    for r in repos:
        if git(r["repo"], "rev-parse", "HEAD") != r["to"]:
            continue
        if r["branch"]:
            git(r["repo"], "switch", "--quiet", r["branch"])
        git(r["repo"], "reset", "--hard", "--quiet", r["from"])
        skipped[r["repo"]] = r["to"]
    return skipped


def main(plan_path):
    plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    log, result = plan["log"], Path(plan["result"])
    if install(plan["command"], log) == 0 and starts(plan["health"]):
        Path(plan_path).unlink(missing_ok=True)
        return 0
    try:
        skipped = move_back(plan["repos"])
        Path(plan["skip"]).write_text(json.dumps(skipped), encoding="utf-8")
        restored = install(plan["command"], log) == 0 and starts(plan["health"])
    except (OSError, subprocess.SubprocessError):
        restored = False
    if restored:
        text = f"The update didn't work, so HTPC Suite went back to the previous version. See {log}"
    else:
        text = f"The update didn't work and HTPC Suite couldn't go back to the previous version. See {log}"
    result.write_text(text + "\n", encoding="utf-8")
    Path(plan_path).unlink(missing_ok=True)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
