import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
INSTALL = (REPO / "linux/install.sh").read_text(encoding="utf-8")


def function(name):
    return re.search(rf"^{name}\(\) {{\n.*?^}}\n", INSTALL, re.S | re.M).group(0)


@unittest.skipUnless(shutil.which("bash") and shutil.which("git") and os.name != "nt", "needs bash and git on Linux")
class OwnClone(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.remote = self.tmp / "remote.git"
        work = self.tmp / "work"
        (work / "linux").mkdir(parents=True)
        (work / "linux/install.sh").write_text('echo "ran from $(dirname "$0") with $*"\n')
        (work / "linux/install.sh").chmod(0o755)
        self.git("init", "-q", "-b", "stable", str(work))
        self.git("-C", str(work), "add", ".")
        self.git("-C", str(work), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "first")
        self.git("clone", "-q", "--bare", str(work), str(self.remote))
        (self.tmp / "unpacked/linux").mkdir(parents=True)

    def git(self, *args):
        subprocess.run(["git", *args], check=True, env=self.env, capture_output=True)

    def run_clone(self, url):
        script = "\n".join(
            [
                "set -euo pipefail",
                'say() { echo "say: $*"; }',
                'warn() { echo "warn: $*"; }',
                f"here={self.tmp}/unpacked/linux",
                f"SHARE={self.tmp}/share",
                f"HTPC_SUITE_GIT={url}",
                function("source_record"),
                re.search(r"^SUITE_GIT=.*?\n", INSTALL, re.M).group(0),
                function("use_own_clone"),
                "use_own_clone --list",
                'echo "installed from the unpacked copy"',
            ]
        )
        return subprocess.run(["bash", "-c", script], env=self.env, capture_output=True, text=True, timeout=20).stdout

    def test_clones_then_hands_over_to_the_clone(self):
        out = self.run_clone(f"file://{self.remote}")
        self.assertIn(f"ran from {self.tmp}/share/source/linux with --list", out)
        out = self.run_clone(f"file://{self.remote}")
        self.assertIn("Updating the suite's own copy", out)
        self.assertIn("ran from", out)

    def test_offline_installs_from_the_unpacked_copy_and_leaves_no_partial_clone(self):
        out = self.run_clone(f"file://{self.tmp}/missing.git")
        self.assertIn("installed from the unpacked copy", out)
        self.assertFalse((self.tmp / "share/source").exists())
        self.assertFalse((self.tmp / "share/source.new").exists())


if __name__ == "__main__":
    unittest.main()
