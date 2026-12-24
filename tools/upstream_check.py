#!/usr/bin/env python3
# Opens a GitHub issue when a program the suite pins or patches has a newer version, once for each version
# --dry-run prints what it would open. Azahar, Moonlight HTPC and Sunshine have daily jobs of their own for their upstream
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

PINS = Path(__file__).resolve().parents[1] / "shared/suite/release-pins"
OWNER = "jsphgei-dot"
SUITE = f"{OWNER}/htpc-suite"
# Each pinned program's upstream repo, and our patched repo when its patches are checked here too
UPSTREAM = {
    "melonds": ("melonDS-emu/melonDS", f"{OWNER}/melonds-htpc"),
    "cemu": ("cemu-project/Cemu", f"{OWNER}/cemu-htpc"),
    "virtual-screen": ("VirtualDrivers/Virtual-Display-Driver", ""),
    "sdl3": ("libsdl-org/SDL", ""),
    "winfsp": ("winfsp/winfsp", ""),
}
# Our builds the suite installs, and whether alphas and release candidates count
OURS = {
    "azahar": (f"{OWNER}/azahar-htpc", True),
    "sunshine": (f"{OWNER}/sunshine-htpc", False),
    "melonds": (f"{OWNER}/melonds-htpc", False),
    "cemu": (f"{OWNER}/cemu-htpc", False),
    "virtual-screen": (f"{OWNER}/virtual-display-htpc", False),
}
# The daily jobs that have to stay on, since GitHub turns them off in a repo with no activity for 60 days
JOBS = (
    (f"{OWNER}/azahar-htpc", "update.yml"),
    (f"{OWNER}/moonlight-htpc", "htpc-release.yml"),
    (f"{OWNER}/sunshine-htpc", "htpc-upstream.yml"),
    (SUITE, "stable-release.yml"),
    (SUITE, "suite-build.yml"),
)


def run(*cmd, cwd=None):
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True, encoding="utf-8").stdout


def api(path):
    return json.loads(run("gh", "api", path))


def pins():
    lines = [line.split() for line in PINS.read_text(encoding="utf-8").splitlines()]
    return {p[0]: p[1] for p in lines if len(p) > 1 and not p[0].startswith("#")}


# The numbers of a tag such as release-3.4.22, v2.6 or 2.6-htpc2, without our own build number
def version(tag):
    return tuple(int(n) for n in re.findall(r"\d+", re.sub(r"-htpc\d+$", "", tag)))


# The newest release of a repo that isn't a draft, by date
def newest(repo, prereleases):
    found = [r for r in api(f"repos/{repo}/releases?per_page=30") if not r["draft"] and (prereleases or not r["prerelease"])]
    return max(found, key=lambda r: r["published_at"])["tag_name"] if found else ""


# Whether our patches fit an upstream version, as a sentence for the issue
def patches(upstream, ours, tag):
    with tempfile.TemporaryDirectory() as tmp:
        source, fork = Path(tmp) / "source", Path(tmp) / "fork"
        run("git", "clone", "-q", "--depth", "1", "--branch", tag, f"https://github.com/{upstream}", str(source))
        run("git", "clone", "-q", "--depth", "1", f"https://github.com/{ours}", str(fork))
        broken = []
        for patch in sorted((fork / "patches/htpc").glob("*.patch")):
            try:
                run("git", "apply", str(patch), cwd=source)
            except subprocess.CalledProcessError:
                broken.append(patch.name)
    if broken:
        return "These patches don't apply and need reworking: " + ", ".join(f"`{name}`" for name in broken) + "."
    return "All of our patches apply to it."


# Every issue there is reason for, as title and text
def findings():
    pinned = pins()
    for name, (upstream, ours) in UPSTREAM.items():
        tag = api(f"repos/{upstream}/releases/latest")["tag_name"]
        if version(tag) > version(pinned[name]):
            fit = f" {patches(upstream, ours, tag)}" if ours else ""
            link = f"https://github.com/{upstream}/releases/tag/{tag}"
            yield f"New version of {name}: {tag}", f"The suite pins {name} {pinned[name]}. [{tag}]({link}) is out.{fit}"
    for name, (repo, prereleases) in OURS.items():
        tag = newest(repo, prereleases)
        if tag and tag != pinned[name]:
            link = f"https://github.com/{repo}/releases/tag/{tag}"
            text = (
                f"The suite installs {name} {pinned[name]}. Our build [{tag}]({link}) is newer. Test it live, then move `shared/suite/release-pins`."
            )
            yield f"Our newer build of {name} isn't in the suite: {tag}", text
    for repo, job in JOBS:
        state = api(f"repos/{repo}/actions/workflows/{job}")["state"]
        if state != "active":
            yield f"The daily job {job} in {repo} is off", f"Its state is `{state}`. Turn it on again: `gh workflow enable {job} -R {repo}`"


def main():
    dry = "--dry-run" in sys.argv[1:]
    # Closed ones count too, except for a job that went off again, so an issue closed without an update doesn't come back
    listed = json.loads(run("gh", "issue", "list", "-R", SUITE, "--state", "all", "--limit", "1000", "--json", "title,state"))
    seen = {i["title"] for i in listed if i["state"] == "OPEN" or not i["title"].startswith("The daily job")}
    for title, text in findings():
        if title in seen:
            print(f"already reported: {title}")
        elif dry:
            print(f"would open: {title}\n  {text}")
        else:
            print(run("gh", "issue", "create", "-R", SUITE, "--title", title, "--body", text).strip())


if __name__ == "__main__":
    main()
