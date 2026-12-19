# Stops a push that would publish the owner's personal details. Git runs it as a pre-push hook with the remote's name
# and the refs on stdin. It reads what the outgoing commits add: text, file names, messages and who made them
# The details themselves are never in this file. They come from this PC and from ~/.config/git/private-words, which holds
# one regular expression per line and stays out of every repo
# A repo with `git config privacy.private true` may hold them in PRIVATE_FILES and in who made each commit
import getpass
import re
import socket
import subprocess
import sys
from pathlib import Path

WORDS = Path.home() / ".config/git/private-words"
PRIVATE_FILES = ("CLAUDE.md", "TESTING.md", "TODO.md", "linux/inventory-snapshot.md")
# Addresses Tailscale gives to devices, leaving out the network's own 100.64.0.0 and the .0 and .1 ones used as examples
TAILSCALE = r"\b100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.(?!0\.[01]\b)\d{1,3}\.\d{1,3}\b"
NO_COMMIT = re.compile("0+$")


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, check=True).stdout.decode("utf-8", "replace")


def patterns():
    found = [TAILSCALE, re.escape(str(Path.home())) + r"\b", rf"\b{re.escape(getpass.getuser())}@"]
    host = socket.gethostname().split(".")[0]
    if host.lower() not in ("localhost", "fedora", "bazzite"):
        found.append(rf"\b{re.escape(host)}\b")
    if WORDS.exists():
        found += [line.strip() for line in WORDS.read_text(encoding="utf-8").splitlines() if line.strip() and not line.startswith("#")]
    else:
        print(f"pre-push: {WORDS} is missing, so names and email addresses aren't checked", file=sys.stderr)
    return re.compile("|".join(f"(?:{one})" for one in found), re.IGNORECASE)


# Yields where each problem in one commit is, without printing the detail itself
def problems(who, message, diff, wanted, private_repo):
    if not private_repo and wanted.search(who):
        yield "the author or committer"
    if wanted.search(message):
        yield "the commit message"
    path = ""
    reported = set()
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[4:].removeprefix("b/")
            if not (private_repo and path in PRIVATE_FILES) and wanted.search(path):
                reported.add(path)
                yield path
        elif line.startswith("+") and path not in reported and not (private_repo and path in PRIVATE_FILES) and wanted.search(line):
            reported.add(path)
            yield path


def main():
    remote = sys.argv[1] if len(sys.argv) > 1 else "origin"
    private_repo = subprocess.run(["git", "config", "--bool", "privacy.private"], capture_output=True, text=True).stdout.strip() == "true"
    wanted = patterns()
    bad = []
    pushed = []
    for line in sys.stdin:
        name, sha = line.split()[:2]
        if NO_COMMIT.match(sha):
            continue
        pushed.append(sha)
        if (
            not private_repo
            and name.startswith("refs/tags/")
            and git("cat-file", "-t", sha).strip() == "tag"
            and wanted.search(git("cat-file", "-p", sha))
        ):
            bad.append(f"{name}: the tag's message or tagger")
    if pushed:
        # One record per outgoing commit, each field after a NUL: hash, who made it, message, then its diff
        log = git(
            "log",
            "--format=%x00%H%x00%an <%ae> %cn <%ce>%x00%B%x00",
            "-p",
            "--diff-merges=first-parent",
            "--unified=0",
            "--no-ext-diff",
            "--no-color",
            *pushed,
            "--not",
            f"--remotes={remote}",
        )
        fields = log.split("\x00")[1:]
        for start in range(0, len(fields) - 3, 4):
            commit, who, message, diff = fields[start : start + 4]
            bad += [f"{commit[:9]}: {where}" for where in problems(who, message, diff, wanted, private_repo)]
    if bad:
        print("pre-push: these would publish personal details, so nothing was pushed:", *bad, sep="\n  ", file=sys.stderr)
        print("Take the detail out of the commit itself, since a later commit leaves it in the history", file=sys.stderr)
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
