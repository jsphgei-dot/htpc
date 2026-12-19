#!/usr/bin/env python3
# Releases the newest release candidate to Stable once it has spent 3 days on Nightly with no bug reported against it.
# Run daily by .github/workflows/stable-release.yml, from a full clone with tags. A candidate is a candidate/X.Y.Z-N
# tag that a release signer (not the CI key) signed on nightly, which says the release checklist's live tests passed.
# A bug is a GitHub issue labeled bug opened since the candidate, or a BUG row in nightly's TESTING.md that the
# candidate's TESTING.md doesn't have and whose Holds back column names the candidate's version (a row without one counts).
# Without a TESTING.md in the repo only issues count.
# When it's clear, this dates the changelog in a commit on top of the candidate, tags it vX.Y.Z signed with the CI
# key, moves stable there and merges stable into nightly.
#   tools/promote_candidate.py [--dry-run]
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WAIT = 3 * 24 * 3600
CANDIDATE = re.compile(r"^candidate/(\d+)\.(\d+)\.(\d+)-(\d+)$")
CHANGELOG = "shared/suite/CHANGELOG.md"
SIGNERS = "shared/suite/release-signers"
# The CI key may tag releases but never nominate one, so a candidate always comes from a person
CI_SIGNER = "htpc-ci-release"
PENDING = "In testing on the `nightly` branch. The date and commit are added when it's released."


def git(*args, check=True):
    return subprocess.run(["git", *args], cwd=REPO, check=check, capture_output=True, text=True)


def version_of(tag):
    m = CANDIDATE.match(tag)
    return tuple(int(x) for x in m.groups()) if m else None


def released(version):
    return git("rev-parse", "-q", "--verify", f"refs/tags/v{version[0]}.{version[1]}.{version[2]}", check=False).returncode == 0


def newest_candidate():
    tags = [t for t in git("tag", "-l", "candidate/*").stdout.split() if version_of(t)]
    open_ = [t for t in tags if not released(version_of(t))]
    return max(open_, key=version_of) if open_ else None


# The signer's name when a release signer listed in the candidate's own commit signed the tag
def candidate_signer(tag):
    with tempfile.NamedTemporaryFile("w", suffix=".signers", delete=False) as f:
        f.write(git("show", f"{tag}^{{commit}}:{SIGNERS}").stdout)
    try:
        out = git("-c", "gpg.format=ssh", "-c", f"gpg.ssh.allowedSignersFile={f.name}", "verify-tag", tag, check=False)
    finally:
        os.unlink(f.name)
    m = re.search(r'Good "git" signature for (\S+)', out.stderr)
    return m[1] if out.returncode == 0 and m else None


def bug_ids(text):
    return set(re.findall(r"(?m)^\| `(BUG-\d+)` \|", text))


# Bug rows that hold this version back, read from the bug table's Holds back column
def holding_back(text, version):
    header = re.search(r"(?m)^\| Id \|.*\| Holds back \|.*$", text)
    at = [c.strip() for c in header[0].strip(" |").split("|")].index("Holds back") if header else None
    ids = set()
    for m in re.finditer(r"(?m)^\| `(BUG-\d+)` \|.*$", text):
        cells = [c.strip() for c in m[0].strip(" |").split("|")]
        if at is None or at >= len(cells) or cells[at] in ("", version):
            ids.add(m[1])
    return ids


def new_testing_bugs(tag, version):
    then = bug_ids(git("show", f"{tag}^{{commit}}:TESTING.md", check=False).stdout)
    now = holding_back(git("show", "origin/nightly:TESTING.md", check=False).stdout, version)
    return sorted(now - then, key=lambda b: int(b.split("-")[1]))


def new_issue_bugs(since):
    day = datetime.fromtimestamp(since, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = subprocess.run(
        ["gh", "issue", "list", "--state", "all", "--label", "bug", "--search", f"created:>={day}", "--json", "number,title"],
        cwd=REPO,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(out.stdout)


# The changelog with the version's pending line replaced by its date and the candidate's commit
def stamp(text, version, day, commit):
    head = f"## Version {version}\n"
    at = text.find(head)
    if at < 0:
        raise SystemExit(f"{CHANGELOG} has no section for {version}")
    end = text.find("\n## ", at + len(head))
    section = text[at : end if end >= 0 else len(text)]
    if PENDING not in section:
        raise SystemExit(f"{CHANGELOG} section {version} has no pending line to date")
    return text[:at] + section.replace(PENDING, f"Released {day}, from commit {commit}.") + text[at + len(section) :]


# Whether every check GitHub ran on the commit passed, the checklist's first rule
def checks_passed(sha):
    out = subprocess.run(
        ["gh", "api", f"repos/{{owner}}/{{repo}}/commits/{sha}/check-runs", "--jq", "[.check_runs[] | .conclusion]"],
        cwd=REPO,
        check=True,
        capture_output=True,
        text=True,
    )
    results = json.loads(out.stdout)
    # A job that doesn't apply to the branch, like the stable checks on nightly, shows as skipped
    return "success" in results and all(r in ("success", "skipped", "neutral") for r in results)


def report(title, body):
    found = subprocess.run(
        ["gh", "issue", "list", "--state", "open", "--search", f'in:title "{title}"', "--json", "number"],
        cwd=REPO,
        capture_output=True,
        text=True,
    )
    if found.returncode == 0 and json.loads(found.stdout or "[]"):
        return
    subprocess.run(["gh", "issue", "create", "--title", title, "--body", body], cwd=REPO, check=False)


def main():
    dry = "--dry-run" in sys.argv
    git("fetch", "--force", "--tags", "origin", "nightly", "stable")
    tag = newest_candidate()
    if not tag:
        print("no candidate waiting")
        return
    major, minor, patch, _ = version_of(tag)
    version = f"{major}.{minor}.{patch}"
    signer = candidate_signer(tag)
    if not signer or signer == CI_SIGNER:
        report(
            f"Release candidate {tag} isn't signed by a release signer",
            f"`{tag}` needs a tag signed with a key in `{SIGNERS}` other than the CI key.",
        )
        print(f"{tag}: not signed by a release signer")
        return
    when = int(git("for-each-ref", "--format=%(taggerdate:unix)", f"refs/tags/{tag}").stdout.strip() or 0)
    if time.time() - when < WAIT:
        print(f"{tag}: on Nightly for {(time.time() - when) / 3600:.0f} of 72 hours")
        return
    bugs = [f"`{b}` in TESTING.md" for b in new_testing_bugs(tag, version)] + [f"#{i['number']} {i['title']}" for i in new_issue_bugs(when)]
    if bugs:
        report(
            f"Release candidate {tag} has bugs reported",
            "Stable waits for a new candidate with these fixed:\n\n" + "\n".join(f"* {b}" for b in bugs),
        )
        print(f"{tag}: bugs reported: {', '.join(bugs)}")
        return
    if git("merge-base", "--is-ancestor", "origin/stable", tag, check=False).returncode != 0:
        report(f"Release candidate {tag} doesn't contain stable", "Merge `stable` into `nightly` and tag a new candidate.")
        print(f"{tag}: doesn't contain stable")
        return

    if not checks_passed(git("rev-parse", f"{tag}^{{commit}}").stdout.strip()):
        report(f"Release candidate {tag} didn't pass CI", "Fix the failing checks and tag a new candidate.")
        print(f"{tag}: CI didn't pass on it")
        return
    commit = git("rev-parse", "--short", f"{tag}^{{commit}}").stdout.strip()
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    git("checkout", "-q", "--detach", tag)
    path = REPO / CHANGELOG
    path.write_text(stamp(path.read_text(encoding="utf-8"), version, day, commit), encoding="utf-8")
    git("commit", "-q", "-am", f"docs: date the {version} release")
    release = f"v{version}"
    git("tag", "-s", release, "-m", f"htpc suite {version}")
    if dry:
        print(f"would release {release} at {git('rev-parse', '--short', 'HEAD').stdout.strip()}")
        return
    git("push", "--atomic", "origin", release, f"{release}^{{commit}}:refs/heads/stable")
    git("checkout", "-q", "-B", "nightly", "origin/nightly")
    merged = git("merge", "--no-edit", "-m", f"merge stable {version} into nightly", release, check=False)
    if merged.returncode != 0:
        git("merge", "--abort", check=False)
        report(f"Merge {release} into nightly by hand", f"Released {release}, but merging `stable` into `nightly` conflicted.")
        print(f"released {release}; merging into nightly needs a hand")
        return
    git("push", "origin", "nightly")
    print(f"released {release}")


if __name__ == "__main__":
    main()
