# Adding a feature

The questions to answer, in order, when the suite takes on a new feature. They come from building the phone bottom
screen over Sunshine and Moonlight (December 2026), where each one was a step that cost time when it was skipped or
answered late. Write the answers down as you go: the plan in `TODO.md`, findings in `CLAUDE.md`'s shared memory, test
runs in `TESTING.md`.

## 1. Before building anything

1. **Does the suite already do this, or part of it?** Read `FEATURESET.md`, `TODO.md` and `ROADMAP.md`, then grep the
   repo for the program's name. A plan may already exist with decisions in it.
2. **Does something public already do this?** Search for an existing project or setting before writing one. If one
   exists, say why the suite still needs its own (or use it).
3. **What exactly does the owner want to happen, on which PCs?** Name the PCs and situations (TV only, laptop panel,
   virtual screen, WiFi, Tailscale, USB). The answer decides what "done" means and which environments need a test.
4. **What should it look like on the other platform?** Decide this for every feature while planning, not after it
   ships on one (the owner asked, 2026-12-15). A feature built on Linux needs its Windows form, and one built on Windows
   needs its Linux form. Name the program, setting or driver that does the same job there, what differs (paths,
   services, admin rights, drivers), and any piece that can't work there and why. Put a missing piece in `TODO.md` and
   `ROADMAP.md` as its own item rather than leaving it unsaid.
5. **Is this the owner's decision?** Choices with a conventional default get the default and a note. Real decisions
   (what counts as a bug, which key signs) get one question each.
6. **Should the HTPC Suite control it, and how?** Discuss this with the owner for every feature (the owner asked,
   2026-12-15). Decide whether it becomes a part or a setting in the suite window, a row in the Steam panel, a tray
   action, or something started for each game, and what stays outside the suite. Settle the switches, their wording and
   their defaults before building, so the feature can be turned on, off and set up without a terminal.

## 2. Will it work here at all

7. **Can the program do this on this desktop?** Check the hard limits first: sandboxing (a Flatpak can't use KWin's
   screen capture on Plasma 6.8, so Sunshine had to run unsandboxed), permissions, missing libraries, ports.
8. **Prove it by hand before writing suite code.** Install it the quickest way, configure it in a scratch folder (never
   the owner's own config), and run it with the owner on the real device. Back up any config you touch first.
9. **What settings made it work?** Write down every setting that mattered and every one that didn't, and why. These
   become the suite's defaults.
10. **What does the owner notice that you can't?** Feel (latency, taps, cursor, sound) comes only from the owner. Ask
   about each one, and fix what they report before moving on.

## 3. If the program needs a change

11. **Is it a setting or a patch?** Exhaust settings first. If a patch is needed, read the source to find where.
12. **Where does the patched build live?** A public fork under the owner's account, its default branch named `htpc`,
    a README listing every change, and the footnote "this code was made using ai assistance". No personal details.
13. **Where does it build?** The Windows build PC first (the shared build lock keeps builds one at a time), GitHub's runners as
    the fallback. Every build runs in the background with a watcher.
14. **How is it signed and pinned?** A release signed with the suite's key, its tag pinned in a file in this repo, so
    every suite version installs exactly the build it was tested with.

## 4. Building it into the suite

15. **Which part does it belong to, and is it a new part?** Prefer extending the part that already owns the job.
16. **What does turning the part on install, and from where?** Downloads are checked (signature or checksum) before
    use. No GitHub sign in, no password unless the install truly needs root (then through the root helper).
17. **What does the suite write, and what stays the owner's?** The suite writes its own config in its own folder, and
    never overwrites what the owner changed (three way merge for settings files).
18. **What carries over from the old way?** Pairings, passwords and saves from what the owner used before are imported,
    so nothing has to be set up again.
19. **When does it start and stop?** Tie it to the game's life (start with the window, stop when it closes), and never
    leave a process behind.
20. **What happens when it fails?** Keep the old way as a fallback until the new one has passed on every PC, and say
    on screen which one is in use.
21. **What changes in the Steam panel, the suite window and the docs?** Every place that names the old way.

## 5. Testing and recording

22. **Which environments has it run on, and which not?** A `TESTING.md` run row per test, naming each environment it
    has not been tested on.
23. **Which bugs did it find or fix?** Register rows: Unconfirmed or Open when found, Fixed only after a live run where
    it was found.
24. **Do the unit tests cover the new code?** Stub every network call and every restart. Run them with the suite's own
    Python. A new kind of window, page, popup or dialog, not one reused from an existing one, also gets a pass from
    the `gui-qa` agent, which screenshots every state off screen and reports what looks wrong.
25. **What changed for the owner?** A `CHANGELOG.md` line in plain words, `FEATURESET.md` for new or removed
    capabilities, and the docs page for the part.
26. **What was learned that will be reused?** Into `CLAUDE.md`'s shared memory. One off details stay out.

## 6. Shipping

27. **Is it on Nightly, and tested there?** Commit in lowercase logical commits, push, install with
    `install.sh --from-tray`, and run the live test on the installed suite.
28. **Does it apply to Stable?** Fixes that apply to the current Stable become patch releases.
29. **Does the other platform match the plan from step 4?** Before calling it done, check that its side was built and
    tested as planned, or that each missing piece is a `TODO.md` item and a `TESTING.md` gap.
30. **Is everything cleaned up?** Test processes stopped by PID, scratch configs removed or noted, background shells and
    watchers stopped, the laptop panel off after dual screen tests.
