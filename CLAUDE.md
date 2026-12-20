# HTPC Suite: notes for Claude

`README.md`, `FEATURESET.md` and `docs/` describe the suite. The checklist for a new part or capability is `adding-a-feature.md` in the private notes repo below.

* Format Python with `ruff format` (settings in `ruff.toml`). `shared/suite/mfusepy.py` is vendored and left as it is.
* Each clone runs `git config core.hooksPath .githooks` once, so commits run the unit tests and the format check, and pushes run the private details check. Never skip them.
* Commit messages follow Conventional Commits in lowercase (`tools/commit_msg_check.py` checks them).

The maintainer's private notes (house rules, the plan and the test register) are in the private `htpc-notes` repo, cloned beside this checkout. When it is there, its `CLAUDE.md` is imported here and its rules apply:

@../htpc-notes/CLAUDE.md
