# Runs one command as root through the suite's elevator, for working on the suite on a PC where the owner turned on
# the helper's any-command. The first call shows the password prompt if the elevator isn't running.
# Usage: <suite python> tools/root.py --on | --off | <command> [args...]
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared/suite"))
import suite_core  # noqa: E402

args = sys.argv[1:]
if not args:
    sys.exit("usage: root.py --on | --off | <command> [args...]")
if args[0] in ("--on", "--off"):
    args = ["any-command", args[0][2:]]
else:
    args = ["run", *args]
stdin = "" if sys.stdin.isatty() else sys.stdin.read()
out = suite_core.through_elevator(args, stdin)
sys.stdout.write(out.stdout or "")
sys.stderr.write(out.stderr or "")
sys.exit(out.returncode)
