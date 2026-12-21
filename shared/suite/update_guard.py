# Runs a tray started update's installer and puts the previous version back when it fails or the new version won't start.
# It only uses the standard library and stays in memory, since the installer replaces the suite's files around it
import json
import os
import shutil
import subprocess
import sys
import time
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
# has moved since the update isn't touched. A build swapped in goes back to the folder kept beside it
def move_back(plan):
    skipped = {}
    for r in plan["repos"]:
        if git(r["repo"], "rev-parse", "HEAD") != r["to"]:
            continue
        if r["branch"]:
            git(r["repo"], "switch", "--quiet", r["branch"])
        git(r["repo"], "reset", "--hard", "--quiet", r["from"])
        skipped[r["repo"]] = r["to"]
    swap = plan.get("swap")
    if swap and os.path.isdir(swap["old"]):
        shutil.rmtree(swap["dir"], ignore_errors=True)
        os.replace(swap["old"], swap["dir"])
        skipped[swap["dir"]] = swap["to"]
    return skipped


# Exit codes from install.sh for an update that stopped before its system files, which the next try can finish
RETRY_REASONS = {
    75: "HTPC Suite didn't get your password, so it went back to the previous version. Update again to finish it",
    76: "HTPC Suite needs the PC restarted before this update, so it went back to the previous version. Restart, then update again",
}


def main(plan_path):
    plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    log, result = plan["log"], Path(plan["result"])
    code = install(plan["command"], log)
    if code == 0 and starts(plan["health"]):
        if plan.get("swap"):
            shutil.rmtree(plan["swap"]["old"], ignore_errors=True)
        Path(plan_path).unlink(missing_ok=True)
        return 0
    retry = RETRY_REASONS.get(code)
    try:
        skipped = move_back(plan)
        if not retry:
            Path(plan["skip"]).write_text(json.dumps(skipped), encoding="utf-8")
        restored = install(plan["command"], log) == 0 and starts(plan["health"])
    except (OSError, subprocess.SubprocessError):
        restored = False
    if restored and retry:
        text = retry
    elif restored:
        text = f"The update didn't work, so HTPC Suite went back to the previous version. See {log}"
    else:
        text = f"The update didn't work and HTPC Suite couldn't go back to the previous version. See {log}"
    result.write_text(text + "\n", encoding="utf-8")
    alert(plan["events"], text)
    Path(plan_path).unlink(missing_ok=True)
    return 1


# Adds a tray banner line and on Linux a desktop notification
def alert(events, text):
    event = {"time": int(time.time()), "session": None, "title": "HTPC Suite couldn't update", "detail": text, "steps": []}
    try:
        with open(events, "a", encoding="utf-8") as f:
            f.write(json.dumps(event) + "\n")
    except OSError:
        pass
    if os.name != "nt" and shutil.which("notify-send"):
        subprocess.run(["notify-send", "--urgency=critical", "-a", "HTPC Suite", event["title"], text], check=False)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
