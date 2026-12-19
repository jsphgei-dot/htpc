import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CHECK = Path(__file__).resolve().parents[3] / "tools/private_check.py"


# Runs the pre-push check in throwaway repos with a made up word list
class PrivateCheck(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name) / "repo"
        words = Path(folder.name) / ".config/git/private-words"
        words.parent.mkdir(parents=True)
        words.write_text("# made up\nsecret-pc\nsam@example\\.com\n", encoding="utf-8")
        clean = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        self.env = dict(clean, HOME=folder.name, USERPROFILE=folder.name, GIT_CONFIG_GLOBAL=os.devnull)
        self.git("init", "-q", str(self.repo), cwd=folder.name)

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.repo, env=self.env, check=True, capture_output=True, text=True).stdout.strip()

    def push(self, path="notes.txt", text="plain\n", message="add notes", email="1+sam@users.noreply.github.com"):
        (self.repo / path).write_text(text, encoding="utf-8")
        self.git("add", path)
        self.git("-c", "user.name=sam", "-c", f"user.email={email}", "commit", "-q", "-m", message)
        sha = self.git("rev-parse", "HEAD")
        out = subprocess.run(
            [sys.executable, CHECK, "origin"],
            input=f"refs/heads/main {sha} refs/heads/main {'0' * 40}\n",
            cwd=self.repo,
            env=self.env,
            capture_output=True,
            text=True,
        )
        return out.returncode, out.stderr

    def test_a_clean_push_goes_through(self):
        self.assertEqual(self.push(text="the network is 100.64.0.0/10\n"), (0, ""))

    def test_each_place_a_detail_can_hide_stops_the_push_without_repeating_it(self):
        for part, where in (
            ({"text": "ssh Secret-PC\n"}, "notes.txt"),
            ({"text": "at " + ".".join(["100", "101", "102", "103"]) + "\n"}, "notes.txt"),
            ({"path": "secret-pc.txt"}, "secret-pc.txt"),
            ({"message": "works on secret-pc"}, "the commit message"),
            ({"email": "sam@example.com"}, "the author or committer"),
        ):
            with self.subTest(part):
                self.setUp()
                code, said = self.push(**part)
                self.assertEqual(code, 1)
                self.assertIn(where, said)
                self.assertNotIn("100.101", said)

    def test_a_detail_removed_again_later_still_stops_the_push(self):
        self.push(text="secret-pc\n")
        self.assertEqual(self.push(text="plain\n")[0], 1)

    def test_a_private_repo_may_keep_them_in_its_private_files_only(self):
        self.git("config", "privacy.private", "true")
        self.assertEqual(self.push(path="CLAUDE.md", text="secret-pc\n", email="sam@example.com")[0], 0)
        self.assertEqual(self.push(path="README.md", text="secret-pc\n")[0], 1)


if __name__ == "__main__":
    unittest.main()
