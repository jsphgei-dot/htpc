#!/usr/bin/env python3
# Updates the installed suite to a channel's published build with its own updater, and checks what it kept
# Takes the address of the releases and the channel. Run as the tester user by update-from.sh
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HOME = Path.home()
SHARE, CONFIG = HOME / ".local/share/htpc-suite", HOME / ".config/htpc-suite"
KEPT = {"settings": CONFIG, "Steam": HOME / ".local/share/Steam/userdata"}


def suite(*args):
    out = subprocess.run([str(HOME / ".local/bin/htpc-suite"), *args], capture_output=True, text=True)
    print(f"$ htpc-suite {' '.join(args)}\n{out.stdout}{out.stderr}", flush=True)
    return out


# The parts that are on, by key
def on():
    lines = (line.split() for line in suite("--list").stdout.splitlines())
    return {words[1] for words in lines if len(words) > 1 and words[0] == "on"}


def source():
    return json.loads((SHARE / "source.json").read_text(encoding="utf-8"))["commit"]


def updating():
    return subprocess.run(["pgrep", "-f", "update_guard.py"], stdout=subprocess.DEVNULL).returncode == 0


# The hash of every file in the folders an update should leave alone, by tools/hash_tree.py
def digests(when):
    found = {}
    for name, folder in KEPT.items():
        out = Path(f"/tmp/{name}-{when}")
        subprocess.run([sys.executable, str(Path(__file__).with_name("hash_tree.py")), str(folder), str(out)], check=True)
        found |= {f"{name}/{path}": digest for digest, path in (line.split("\t", 1) for line in out.read_text().splitlines())}
    return found


def main():
    releases, channel = sys.argv[1:]
    base = f"{releases}/nightly-build" if channel == "nightly" else f"{releases.removesuffix('/download')}/latest/download"
    with urllib.request.urlopen(f"{base}/BUILD.json", timeout=30) as reply:
        want = json.load(reply)
    before, files, old = on(), digests("before"), source()
    if suite("--channel", channel).returncode or suite("--update-suite").returncode:
        sys.exit("the update didn't start")
    # The tray app deletes the result file once it has shown it, so the end of the update is when its guard has gone
    end = time.monotonic() + 420
    while time.monotonic() < end and (source() != want["commit"] or updating()):
        time.sleep(1)
    if updating():
        sys.exit("the update didn't end within 7 minutes")
    print((SHARE / "suite-update.log").read_text(encoding="utf-8")[-3000:], flush=True)
    after = on()
    now = digests("after")
    problems = sorted(p for p in files.keys() | now.keys() if files.get(p) != now.get(p))
    print(f"{old[:7]} to {source()[:7]}, wanted {want['commit'][:7]} ({want['version']})")
    print("parts turned off:", sorted(before - after), "turned on:", sorted(after - before), "still on:", len(before & after))
    print("changed files:", problems or "none")
    if source() != want["commit"] or before - after:
        sys.exit("the update didn't keep everything")


if __name__ == "__main__":
    main()
