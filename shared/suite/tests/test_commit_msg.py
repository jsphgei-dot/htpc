import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))
import commit_msg_check  # noqa: E402


# Holds commit messages to the commit style in CLAUDE.md
class CommitMessage(unittest.TestCase):
    def test_good_messages_pass(self):
        for message in (
            "fix: keep the panel off after a game\n\nthe launcher cleanup now runs on every exit\n",
            "feat!: move the kiosk into an add-on\n\nbreaking change: the kiosk part is gone\n",
            "Merge branch 'stable' into nightly\n",
            "fixup! fix: keep the panel off\n",
            "docs: note the hook\n# Please enter the commit message\n# ------------------------ >8 ------------------------\nDiff With Capitals\n",
        ):
            self.assertEqual(commit_msg_check.problems(message), [], message)

    def test_bad_messages_say_why(self):
        cases = {
            "keep the panel off": "starts with a type",
            "fix(gui): keep the panel off": "starts with a type",
            "fix: Keep the panel off": "lowercase",
            "fix: keep the panel off.": "trailing period",
            "fix: " + "a" * 100: "at most 100",
            "fix: keep it\n\nco-authored-by: claude <noreply@anthropic.com>": "attribution",
        }
        for message, reason in cases.items():
            found = commit_msg_check.problems(message)
            self.assertTrue(any(reason in problem for problem in found), (message, found))


if __name__ == "__main__":
    unittest.main()
