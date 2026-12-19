"""Checks a commit message against the commit style in CLAUDE.md and says what to fix."""

import re
import sys

TYPES = "feat|fix|refactor|chore|docs|style|test|perf|build|ci|revert"
SUBJECT = re.compile(rf"({TYPES})!?: \S")


def problems(message):
    message = message.split("# ------------------------ >8 ------------------------")[0]
    text = "\n".join(line for line in message.split("\n") if not line.startswith("#")).strip()
    if not text:
        return []
    subject = text.split("\n", 1)[0]
    # Messages git writes itself and fixups that a rebase folds away
    if re.match(r"(Merge |Revert \"|fixup! |squash! |amend! )", subject):
        return []
    found = []
    if not SUBJECT.match(subject):
        found.append(f"the subject starts with a type and a colon, one of {TYPES.replace('|', ', ')}, such as 'fix: keep the panel off'")
    if len(subject) > 100:
        found.append(f"the subject is {len(subject)} characters, at most 100")
    if subject.endswith("."):
        found.append("the subject has no trailing period")
    if text != text.lower():
        found.append("the subject and body are all lowercase")
    if re.search(r"co-authored-by: .*(claude|anthropic)", text, re.IGNORECASE):
        found.append("no ai attribution trailer")
    return found


def main():
    with open(sys.argv[1], encoding="utf-8") as file:
        found = problems(file.read())
    for problem in found:
        print("commit-msg: " + problem, file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
