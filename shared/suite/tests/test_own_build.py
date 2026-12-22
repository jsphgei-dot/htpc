import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
INSTALL = (REPO / "linux/install.sh").read_text(encoding="utf-8")


def function(name):
    return re.search(rf"^{name}\(\) {{\n.*?^}}\n", INSTALL, re.S | re.M).group(0)


@unittest.skipUnless(all(shutil.which(t) for t in ("bash", "git", "curl", "ssh-keygen", "python3")) and os.name != "nt", "needs Linux tools")
class OwnBuild(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        build = self.tmp / "build"
        self.suite(build)
        (build / "BUILD.json").write_text(json.dumps({"commit": "abc", "count": 5}))
        releases = self.tmp / "releases/latest/download"
        releases.mkdir(parents=True)
        self.archive = releases / "htpc-suite.tar.gz"
        with tarfile.open(self.archive, "w:gz") as out:
            for item in build.iterdir():
                out.add(item, item.name)
        for name in ("trusted", "other"):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.tmp / name)], check=True)
        self.signers = self.tmp / "release-signers"
        self.signers.write_text("htpc-ci-release " + (self.tmp / "trusted.pub").read_text())
        self.sign("trusted")
        self.unpacked = self.tmp / "unpacked"
        self.suite(self.unpacked)

    def suite(self, folder):
        (folder / "linux").mkdir(parents=True)
        (folder / "linux/install.sh").write_text('echo "ran from $(dirname "$0") with $*"\n')
        (folder / "linux/install.sh").chmod(0o755)

    def sign(self, key):
        Path(f"{self.archive}.sig").unlink(missing_ok=True)
        subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(self.tmp / key), "-n", "htpc-suite", str(self.archive)], check=True)

    def run_installer(self, here=None):
        script = "\n".join(
            [
                "set -euo pipefail",
                'say() { echo "say: $*"; }',
                'warn() { echo "warn: $*"; }',
                f"here={here or self.unpacked / 'linux'}",
                f"shared={self.tmp}/shared",
                f"SHARE={self.tmp}/share",
                f"HTPC_SUITE_BUILDS=file://{self.tmp}/releases",
                re.search(r"^SUITE_BUILDS=.*?\n", INSTALL, re.M).group(0),
                function("source_record"),
                function("build_url"),
                function("download_build"),
                function("use_own_build"),
                "use_own_build --list",
                'echo "installed from where it is"',
            ]
        )
        (self.tmp / "shared/suite").mkdir(parents=True, exist_ok=True)
        shutil.copy(self.signers, self.tmp / "shared/suite/release-signers")
        return subprocess.run(["bash", "-c", script], env=self.env, capture_output=True, text=True, timeout=20).stdout

    def test_the_installer_downloads_the_signed_build_and_hands_over_to_it(self):
        out = self.run_installer()
        self.assertIn(f"ran from {self.tmp}/share/source/linux with --list", out)
        self.assertEqual(json.loads((self.tmp / "share/source/BUILD.json").read_text())["commit"], "abc")

    def test_a_build_signed_by_another_key_is_never_unpacked(self):
        self.sign("other")
        out = self.run_installer()
        self.assertIn("installed from where it is", out)
        self.assertFalse((self.tmp / "share/source").exists())
        self.assertFalse((self.tmp / "share/source.new").exists())

    def test_a_package_is_copied_without_its_runtime_or_the_network(self):
        package = self.tmp / "package"
        self.suite(package)
        (package / "BUILD.json").write_text('{"commit": "pkg", "count": 7}')
        (package / "runtime").mkdir()
        shutil.rmtree(self.tmp / "releases")
        out = self.run_installer(package / "linux")
        self.assertIn(f"ran from {self.tmp}/share/source/linux", out)
        self.assertEqual(json.loads((self.tmp / "share/source/BUILD.json").read_text())["commit"], "pkg")
        self.assertFalse((self.tmp / "share/source/runtime").exists())

    def test_a_build_kept_in_a_git_folder_is_copied_without_it(self):
        build = self.tmp / "tracked"
        self.suite(build)
        (build / "BUILD.json").write_text('{"commit": "tracked", "count": 7}')
        subprocess.run(["git", "init", "-q", str(build)], check=True, env=self.env)
        self.assertIn(f"ran from {self.tmp}/share/source/linux", self.run_installer(build / "linux"))
        self.assertFalse((self.tmp / "share/source/.git").exists())

    def test_the_suites_old_git_copy_becomes_a_build_and_other_checkouts_stay(self):
        own = self.tmp / "share/source"
        self.suite(own)
        subprocess.run(["git", "init", "-q", str(own)], check=True, env=self.env)
        self.assertIn(f"ran from {own}/linux", self.run_installer(own / "linux"))
        self.assertFalse((own / ".git").exists())
        checkout = self.tmp / "checkout"
        self.suite(checkout)
        for args in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "first"]):
            subprocess.run(["git", "-C", str(checkout), *args], check=True, env=self.env)
        self.assertIn("installed from where it is", self.run_installer(checkout / "linux"))


if __name__ == "__main__":
    unittest.main()
