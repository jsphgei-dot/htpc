# Unit tests for the shared suite code that run on Linux or Windows with python -m unittest
import contextlib
import ctypes
import dataclasses
import hashlib
import importlib
import importlib.util
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import tomllib
import types
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
# Qt windows the tests make are drawn off screen, whichever test makes the first one
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import game_list  # noqa: E402
import restart  # noqa: E402
import rom_links  # noqa: E402
import save_sync  # noqa: E402
import share_priority  # noqa: E402
import steam_games  # noqa: E402
import steam_input_check  # noqa: E402
import vdf  # noqa: E402
import virtual_screen  # noqa: E402

# Tests never look for, close or start the programs really running on this PC
restart.find = lambda targets: []
# Parts a test turns on or off aren't logged as changes to this PC
os.environ["HTPC_SUITE_PARTS_LOG"] = os.devnull
# Tests never read or change this PC's own game list and choices
game_list.COPY = steam_games.LEFT_OUT = Path(tempfile.gettempdir()) / "htpc-tests-none" / "none.json"


# A made up part from an add-on, with files, programs it needs and a launcher an update restarts
TV_TARGET = restart.Target("Couch TV", script=str(restart.LAUNCHERS / "couch-tv.sh"))


def add_tv(core):
    files = (("couch-tv.sh", ".local/bin/couch-tv.sh", 0o755), ("couch-tv.desktop", ".local/share/applications/couch-tv.desktop", 0o644))
    spec = core.Spec("user-files", files=files)
    part = core.Component("couch-tv", "Couch TV", "", "System", spec, spec, needs=("org.example.Browser", "org.example.Mapper"), restarts=TV_TARGET)
    core.add_part(part)
    return part


# Every temporary folder a test makes goes in one folder removed after the run. Tests that left theirs behind filled
# the /tmp quota on 21 November 2026, with about 7,800 folders
_test_tmp = None
_saved_tmp = None


def setUpModule():
    global _test_tmp, _saved_tmp
    _saved_tmp = (tempfile.tempdir, os.environ.get("TMPDIR"))
    _test_tmp = tempfile.TemporaryDirectory(prefix="htpc-tests-", ignore_cleanup_errors=True)
    tempfile.tempdir = os.environ["TMPDIR"] = _test_tmp.name
    # Jobs on the share leave their notes here, away from the installed suite's
    share_priority.JOBS = Path(_test_tmp.name) / "share-jobs"
    # Messages and sync progress from a test stay out of the files the tray app shows them from
    steam_input_check.EVENTS = Path(_test_tmp.name) / "steam-input-events.jsonl"
    save_sync.PROGRESS = Path(_test_tmp.name) / "save-sync-progress.json"
    if sys.platform == "win32":
        laptop_panel.MARKER = Path(_test_tmp.name) / "laptop-panel"


def tearDownModule():
    tempfile.tempdir, saved = _saved_tmp
    if saved is None:
        os.environ.pop("TMPDIR", None)
    else:
        os.environ["TMPDIR"] = saved
    _test_tmp.cleanup()


# Tests never reach the network. On 20 November 2026 a test that didn't mock an update downloaded and installed a real
# RetroArch into the suite's folder on the PC running the tests, so an unmocked download now fails the test instead
def _no_network(*args, **kwargs):
    raise AssertionError("unit tests never use the network, so mock the download or the release lookup")


urllib.request.urlopen = _no_network


# Tests never reach the display driver, so no screen comes and goes on the PC running them
virtual_screen.PIPE = str(HERE / "no-such-pipe")


def _no_screen_changes(*args):
    raise AssertionError("unit tests never change this PC's screens, so mock user32")


if sys.platform == "win32":
    import laptop_panel
    import screens as real_screens

    real_screens.user32.SetDisplayConfig = _no_screen_changes

# Platform parity. A test that covers a fix or guard on one platform is marked @parity("<feature>", "linux") and the
# test of the same guard on the other platform @parity("<feature>", "windows"). Parity fails while a Linux feature has
# no Windows test, unless LINUX_ONLY names it with the reason it can't apply there.
# Marks register when the module loads, so the check works on either platform even when the marked tests skip
PARITY = {}
LINUX_ONLY = {}
# Parts and options only one platform has, each with why. Parity fails for one that isn't here, and for one here that both
# platforms have. "To port:" marks work still to do
ONE_PLATFORM = {
    "window-rules": "play.py places the emulator windows on Windows",
    "usb-wake": "Windows has controller-wake for this",
    "tailscale-startup": "Tailscale's installer makes its Windows service start with the PC",
    "vigembus": "A Windows driver that only the automated controller tests use",
    "game-bar-off": "Only Windows has Xbox Game Bar",
    "developer-mode": "Only Windows needs it to make links",
}
ONE_PLATFORM_OPTIONS = {}


def parity(feature, platform):
    if platform not in ("linux", "windows"):
        raise ValueError(f"parity platform must be linux or windows, not {platform}")

    def mark(obj):
        PARITY.setdefault(feature, set()).add(platform)
        return obj

    return mark


def touch(path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class RomLinks(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.share = self.tmp / "share"
        self.roms = self.tmp / "roms"
        for rel in (
            "NDS ROMs/Kart/KART_01.nds",
            "NDS ROMs/DSi_Bios/b.nds",
            "Wii U ROMs/Game A [Game] [1]/title.tmd",
            "Wii U ROMs/Game A [Update] [2]/title.tmd",
            "GBA ROMs/Zelda.gba",
            "GBA ROMs/readme.txt",
        ):
            touch(self.share / rel)

    def conf(self, **extra):
        conf = {
            "share": str(self.share),
            "roms": str(self.roms),
            "skip": [],
            "renames": {},
            "rule": [
                {"folder": "NDS ROMs", "system": "nds", "match": ["*.nds"], "recursive": True, "name": "folder", "exclude": ["DSi_Bios"]},
                {"folder": "Wii U ROMs", "system": "wiiu/roms", "dirs": "title.tmd", "match": ["*[[]Game]*"]},
                {"folder": "GBA ROMs", "system": "gba", "match": ["*.gba"]},
            ],
        }
        conf.update(extra)
        return conf

    def names(self, conf):
        return {os.path.relpath(link, self.roms).replace(os.sep, "/") for link in rom_links.plan(conf)}

    def test_rules_pick_games_and_clean_names(self):
        self.assertEqual(self.names(self.conf()), {"nds/Kart.nds", "wiiu/roms/Game A", "gba/Zelda.gba"})

    def test_ps2_bios_is_copied_with_its_main_image_as_bin(self):
        touch(self.share / "PS2 ROMs/ps2 bios/SCPH.ROM0", "main")
        touch(self.share / "PS2 ROMs/ps2 bios/SCPH.NVM", "share")
        touch(self.tmp / "bios/SCPH.NVM", "local")
        rom_links.copy_ps2_bios(str(self.share), str(self.tmp / "bios"))
        self.assertEqual((self.tmp / "bios/SCPH.bin").read_text(), "main")
        self.assertEqual((self.tmp / "bios/SCPH.NVM").read_text(), "local")

    def test_renames_and_skip(self):
        conf = self.conf(renames={"NDS ROMs/Kart/KART_01.nds": "Mario Kart DS.nds"}, skip=["GBA ROMs/Zelda.gba"])
        self.assertEqual(self.names(conf), {"nds/Mario Kart DS.nds", "wiiu/roms/Game A"})

    @unittest.skipIf(sys.platform == "win32", "symlinks need Developer Mode on Windows")
    def test_apply_only_touches_share_links(self):
        touch(self.roms / "gba/Hand.gba")
        conf = self.conf()
        rom_links.apply(conf)
        self.assertTrue((self.roms / "gba/Zelda.gba").is_symlink())
        (self.share / "GBA ROMs/Zelda.gba").unlink()
        removals = self.tmp / "removals.json"
        conf["removals"] = str(removals)
        rom_links.apply(conf)
        self.assertTrue(os.path.lexists(self.roms / "gba/Zelda.gba"))
        link = str(self.roms / "gba/Zelda.gba")
        self.assertEqual(rom_links.removals(removals), [link])
        self.assertEqual(rom_links.dead_link(conf, link), None)  # a temp folder isn't a mounted share
        with (
            mock.patch.object(rom_links, "REMOVED", self.tmp / "removed"),
            mock.patch("save_sync.save_sets", return_value=[("retroarch", str(self.saves()), [], [])]),
            mock.patch("steam_games.accounts", return_value=[]),
        ):
            self.assertEqual(rom_links.remove_links(conf, [link]), [link])
        self.assertFalse(os.path.lexists(link))
        self.assertEqual(rom_links.removals(removals), [])
        rom_links.write_json(removals, {"links": [link]})
        self.assertEqual(rom_links.removals(removals), [])
        backup = next((self.tmp / "removed").iterdir())
        self.assertEqual((backup / "saves/retroarch/Zelda.srm").read_text(), "save")
        self.assertEqual((self.saves() / "Zelda.srm").read_text(), "save")
        self.assertFalse((backup / "saves/retroarch/Other.srm").exists())
        self.assertEqual((self.roms / "gba/Hand.gba").read_text(), "x")

    def saves(self):
        folder = self.tmp / "saves"
        touch(folder / "Zelda.srm", "save")
        touch(folder / "Other.srm", "other")
        return folder

    @unittest.skipIf(sys.platform == "win32", "symlinks need Developer Mode on Windows")
    def test_a_share_that_fails_mid_scan_changes_no_links(self):
        conf = self.conf(removals=str(self.tmp / "removals.json"))
        rom_links.apply(conf)
        before = rom_links.existing(conf)
        real = os.scandir

        def failing(path="."):
            if str(path).startswith(str(self.share / "GBA ROMs")):
                raise OSError("the share stopped answering")
            return real(path)

        with mock.patch.object(rom_links.os, "scandir", failing):
            self.assertFalse(rom_links.apply(conf))
        self.assertEqual(rom_links.existing(conf), before)
        self.assertEqual(rom_links.removals(self.tmp / "removals.json"), [])

    @unittest.skipIf(sys.platform == "win32", "symlinks need Developer Mode on Windows")
    def test_a_game_that_comes_back_leaves_the_review_list_and_keeps_its_link(self):
        conf = self.conf(removals=str(self.tmp / "removals.json"))
        rom_links.apply(conf)
        game = self.share / "GBA ROMs/Zelda.gba"
        game.unlink()
        rom_links.apply(conf)
        touch(game)
        rom_links.apply(conf)
        self.assertEqual(rom_links.removals(self.tmp / "removals.json"), [])
        self.assertTrue((self.roms / "gba/Zelda.gba").exists())

    @unittest.skipIf(sys.platform == "win32", "symlinks need Developer Mode on Windows")
    def test_only_a_game_confirmed_gone_counts_as_a_dead_link(self):
        conf = self.conf()
        rom_links.apply(conf)
        link = str(self.roms / "gba/Zelda.gba")
        with mock.patch.object(rom_links, "share_ready", return_value=True):
            self.assertIsNone(rom_links.dead_link(conf, link))
            (self.share / "GBA ROMs/Zelda.gba").unlink()
            self.assertEqual(rom_links.dead_link(conf, link), link)
            with mock.patch.object(rom_links, "full_plan", side_effect=OSError("share failed")):
                self.assertIsNone(rom_links.dead_link(conf, link))
        with mock.patch.object(rom_links, "share_ready", return_value=False):
            self.assertIsNone(rom_links.dead_link(conf, link))


def disc(path, magic_at, magic, rvz=False):
    head = bytearray(0x100)
    base = 0x58 if rvz else 0
    if rvz:
        head[:4] = b"RVZ\x01"
    head[base + magic_at : base + magic_at + 4] = magic
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(head))


GC_MAGIC, WII_MAGIC = (0x1C, b"\xc2\x33\x9f\x3d"), (0x18, b"\x5d\x1c\x9e\xa3")


@unittest.skipIf(sys.platform == "win32", "symlinks need Developer Mode on Windows")
class TitleLinks(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.sdmc = self.tmp / "sdmc"
        self.roms = self.tmp / "roms"
        self.manifest = self.tmp / "steam-games.toml"
        self.manifest.write_text(
            f'roms = "{self.roms.as_posix()}"\n[systems.n3ds]\nlinux = {{ exe = "x", options = "y" }}\nwindows = {{ exe = "x", options = "y" }}\n'
            '[[game]]\ntitle = "Blue"\nsystem = "n3ds"\nrom = "Blue.app"\ntitle_id = "0004000000171100"\nappid = 1\n'
            '[[game]]\ntitle = "Gone"\nsystem = "n3ds"\nrom = "Gone.app"\ntitle_id = "0004000000999900"\nappid = 2\n'
            '[[game]]\ntitle = "Cart"\nsystem = "n3ds"\nrom = "Cart.cci"\nappid = 3\n'
        )
        self.content = self.title("00171100", [(1, 1), (3, 0)])

    # Writes an installed title whose TMD lists (content id, index) pairs and returns the folder of its contents
    def title(self, tid, chunks):
        content = self.sdmc.joinpath(*rom_links.TITLES, "00040000", tid, "content")
        content.mkdir(parents=True)
        head = 0x140
        data = bytearray(head + 0xC4 + 64 * 0x24 + 0x30 * len(chunks))
        data[:4] = (0x00010004).to_bytes(4, "big")
        data[head + 0x9E : head + 0xA0] = len(chunks).to_bytes(2, "big")
        for i, (cid, index) in enumerate(chunks):
            at = head + 0xC4 + 64 * 0x24 + i * 0x30
            data[at : at + 4] = cid.to_bytes(4, "big")
            data[at + 4 : at + 6] = index.to_bytes(2, "big")
            (content / f"{cid:08x}.app").write_text("x")
        (content / "00000000.tmd").write_bytes(bytes(data))
        return content

    def run_links(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return rom_links.link_titles(manifest=self.manifest, sdmc=str(self.sdmc))

    def test_an_installed_title_is_linked_to_its_index_0_content(self):
        self.assertEqual(self.run_links(), ["Blue"])
        link = self.roms / "n3ds/Blue.app"
        self.assertEqual(os.readlink(link), str(self.content / "00000003.app"))
        self.assertFalse((self.roms / "n3ds/Gone.app").exists())
        self.assertEqual(self.run_links(), [])

    def test_a_stale_title_link_is_repointed(self):
        link = self.roms / "n3ds/Blue.app"
        link.parent.mkdir(parents=True)
        link.symlink_to(self.content / "00000001.app")
        # A repointed link already had its shortcut, so it isn't new
        self.assertEqual(self.run_links(), [])
        self.assertEqual(os.readlink(link), str(self.content / "00000003.app"))

    def test_the_owners_files_and_other_links_are_left_alone(self):
        link = self.roms / "n3ds/Blue.app"
        touch(link, "mine")
        self.assertEqual(self.run_links(), [])
        self.assertEqual(link.read_text(), "mine")
        link.unlink()
        touch(self.tmp / "elsewhere.app")
        link.symlink_to(self.tmp / "elsewhere.app")
        self.assertEqual(self.run_links(), [])
        self.assertEqual(os.readlink(link), str(self.tmp / "elsewhere.app"))

    def test_a_broken_tmd_links_nothing(self):
        (self.content / "00000000.tmd").write_bytes(b"short")
        self.assertEqual(self.run_links(), [])

    def test_new_title_links_wait_for_their_shortcuts_with_the_new_games(self):
        pending = self.tmp / "pending.json"
        with mock.patch.object(steam_games, "PENDING", pending):
            steam_games.add_pending(["Old"])
            steam_games.add_pending(["Blue", "Old"])
            self.assertEqual(steam_games.pending(), ["Old", "Blue"])


class RomLinkGuesses(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.share = self.tmp / "share"
        disc(self.share / "Wii ROMs/Melee.iso", *GC_MAGIC)
        disc(self.share / "Wii ROMs/Pikmin.rvz", *GC_MAGIC, rvz=True)
        disc(self.share / "Wii ROMs/Wii Sports.iso", *WII_MAGIC)
        disc(self.share / "Wii ROMs/Galaxy.rvz", *WII_MAGIC, rvz=True)
        touch(self.share / "Wii ROMs/Unknown.iso")
        touch(self.share / "SNES ROMs/Mario World.sfc")
        touch(self.share / "SNES ROMs/bios/bios.sfc")
        touch(self.share / "Genesis ROMs/Sonic.md")
        touch(self.share / "Game Boy/Kirby.gb")
        touch(self.share / "Game Boy/Zelda DX.gbc")
        touch(self.share / "Game Boy/No-Intro.dat")

    # Every console the suite links games for can also start them from Steam, except Switch, which has no emulator here
    def test_every_linked_console_has_steam_shortcuts(self):
        folder = Path(steam_games.__file__).parent
        systems = tomllib.loads((folder / "steam-games.toml").read_text(encoding="utf-8"))["systems"]
        folders = {spec.get("folder", name) for name, spec in systems.items() if spec.get("linux") and spec.get("windows")}
        rules = tomllib.loads((folder / "rom-links.toml").read_text(encoding="utf-8"))["rule"]
        self.assertEqual({r["system"] for r in rules} - folders, {"switch"})

    def test_disc_headers(self):
        kinds = {p.name: rom_links.disc_kind(str(p)) for p in (self.share / "Wii ROMs").iterdir()}
        self.assertEqual(kinds, {"Melee.iso": "gc", "Pikmin.rvz": "gc", "Wii Sports.iso": "wii", "Galaxy.rvz": "wii", "Unknown.iso": None})

    def test_folders_without_rules_get_guessed_rules(self):
        conf = {"share": str(self.share), "roms": str(self.tmp / "roms"), "skip": [], "renames": {}, "rule": []}
        conf["rule"] = rom_links.guessed_rules(conf["share"], [])
        names = {os.path.relpath(l, conf["roms"]).replace(os.sep, "/") for l in rom_links.plan(conf)}
        self.assertEqual(
            names,
            {
                "gc/Melee.iso",
                "gc/Pikmin.rvz",
                "gc/Unknown.iso",
                "wii/Wii Sports.iso",
                "wii/Galaxy.rvz",
                "snes/Mario World.sfc",
                "gb/Kirby.gb",
                "gbc/Zelda DX.gbc",
            },
        )

    def test_a_disc_header_lost_to_the_network_keeps_the_game_where_it_was(self):
        conf = {"share": str(self.share), "roms": str(self.tmp / "roms"), "skip": [], "renames": {}, "rule": []}
        conf["rule"] = rom_links.guessed_rules(conf["share"], [])
        real = rom_links.disc_kind

        def flaky(path):
            if path.endswith("Wii Sports.iso"):
                raise OSError("network dropped")
            return real(path)

        link = os.path.join(conf["roms"], "wii", "Wii Sports.iso")
        with mock.patch.object(rom_links, "disc_kind", flaky):
            kept = rom_links.plan(conf, {link: str(self.share / "Wii ROMs/Wii Sports.iso")})
            fresh = rom_links.plan(conf)
        self.assertIn(link, kept)
        self.assertNotIn(os.path.join(conf["roms"], "gc", "Wii Sports.iso"), kept)
        self.assertFalse(any(l.endswith("Wii Sports.iso") for l in fresh))

    def test_folders_with_rules_are_not_guessed(self):
        rules = [{"folder": "SNES ROMs/Keep", "system": "snes"}]
        self.assertEqual({r["folder"] for r in rom_links.guessed_rules(str(self.share), rules)}, {"Wii ROMs", "Game Boy"})

    def test_shipped_rules_need_no_guesses_on_the_laptop_share(self):
        with open(HERE / "rom-links.toml", "rb") as f:
            rules = __import__("tomllib").load(f)["rule"]
        for folder in (
            "3DS ROMs",
            "Game Boy",
            "GBA ROMs",
            "N64 ROMs",
            "NDS ROMs",
            "NES ROMs",
            "PS2 ROMs",
            "SNES ROMs",
            "Switch ROMs",
            "Wii ROMs",
            "Wii U ROMs",
        ):
            (self.tmp / "laptop" / folder).mkdir(parents=True)
        self.assertEqual(rom_links.guessed_rules(str(self.tmp / "laptop"), rules), [])


@unittest.skipIf(sys.platform == "win32", "symlinks need Developer Mode on Windows")
class NewSteamGames(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.roms = self.tmp / "roms"
        (self.roms / "gc").mkdir(parents=True)
        touch(self.tmp / "share/Luigi's Mansion (USA).rvz")
        touch(self.tmp / "share/Melee.iso")
        os.symlink(self.tmp / "share/Luigi's Mansion (USA).rvz", self.roms / "gc/Luigi's Mansion (USA).rvz")
        os.symlink(self.tmp / "share/Melee.iso", self.roms / "gc/Melee.iso")
        touch(self.roms / "gc/metadata.txt")
        self.manifest = self.tmp / "steam-games.toml"
        self.manifest.write_text(f"""roms = "{self.roms}"
launchers = "/l"

[systems.gc]
category = "Nintendo GameCube"
linux = {{ exe = '"{{launchers}}/dolphin-emu.sh"', options = '-b -e "{{rom}}"' }}

[[app]]
title = "Luigi's Mansion"
linux = {{ exe = '"/bin/true"' }}
appid = 1

[[game]]
title = "Super Smash Bros. Melee"
system = "gc"
rom = "Melee.iso"
appid = 2
""")
        accounts = lambda: [self.tmp / "userdata/123"]
        for name, value in (("accounts", accounts), ("RECORD", self.tmp / "steam-record.json")):
            patch = mock.patch.object(steam_games, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_new_links_are_pinned_once(self):
        added = steam_games.add_new_games(str(self.manifest))
        self.assertEqual(added, ["Luigi's Mansion (GameCube)"])
        m = steam_games.load_manifest(self.manifest)
        new = [g for g in m["game"] if g["rom"] == "Luigi's Mansion (USA).rvz"]
        self.assertEqual(len(new), 1)
        self.assertEqual(new[0]["appid"], vdf.shortcut_id('"/l/dolphin-emu.sh"', new[0]["title"]))
        self.assertEqual(steam_games.add_new_games(str(self.manifest)), [])

    # A PC set up before the suite knew a console has none of its lines in its own list
    def test_a_console_added_later_gets_its_shortcuts(self):
        (self.roms / "wii").mkdir()
        os.symlink(self.tmp / "share/Melee.iso", self.roms / "wii/Epic Yarn.rvz")
        shipped = self.tmp / "shipped.toml"
        shipped.write_text("""[systems.wii]
category = "Nintendo Wii"
linux = { exe = '"/bin/wii"', options = '"{rom}"' }
[systems.gc]
category = "Not used"
linux = { exe = '"/bin/other"', options = '"{rom}"' }
""")
        titles = lambda: [t for t, _ in steam_games.new_games(str(self.manifest))]
        self.assertNotIn("Epic Yarn", titles())
        with mock.patch.object(steam_games, "MANIFEST", self.manifest), mock.patch.object(steam_games, "SHIPPED", shipped):
            self.assertIn("Epic Yarn", titles())
            self.assertEqual(steam_games.load_manifest(self.manifest)["systems"]["gc"]["category"], "Nintendo GameCube")

    def test_open_steam_leaves_them_pending(self):
        pending = self.tmp / "pending.json"
        with (
            mock.patch.object(steam_games, "PENDING", pending),
            mock.patch.object(steam_games, "steam_running", return_value=True),
            mock.patch.object(steam_games, "apply") as apply,
        ):
            self.assertEqual(steam_games.sync(str(self.manifest)), ["Luigi's Mansion (GameCube)"])
            apply.assert_not_called()
            self.assertEqual(steam_games.pending(), ["Luigi's Mansion (GameCube)"])
        with (
            mock.patch.object(steam_games, "PENDING", pending),
            mock.patch.object(steam_games, "steam_running", return_value=False),
            mock.patch.object(steam_games, "apply") as apply,
        ):
            steam_games.sync(str(self.manifest))
            apply.assert_called_once()

    def test_games_of_an_emulator_installed_later_wait_for_their_shortcuts(self):
        self.manifest.write_text(
            self.manifest.read_text()
            + """
[[game]]
title = "Luigi's Mansion GC"
system = "gc"
rom = "Luigi's Mansion (USA).rvz"
appid = 3
"""
        )
        melee, luigi, app = (steam_games.local_id(n) for n in (2, 3, 1))
        fields = lambda name: {"fields": {"appname": name}}  # noqa: E731
        want = {melee: fields("Melee"), luigi: fields("Luigi"), app: fields("App")}
        record = self.tmp / "record.json"
        off = self.tmp / "no-auto-scan"
        with (
            mock.patch.object(steam_games, "RECORD", record),
            mock.patch.object(steam_games, "PENDING", self.tmp / "pending.json"),
            mock.patch.object(steam_games, "NO_AUTO_SCAN", off),
            mock.patch.object(steam_games, "accounts", return_value=[self.tmp / "userdata/1", self.tmp / "userdata/2"]),
            mock.patch.object(steam_games, "wanted", return_value=want),
            mock.patch.object(steam_games, "steam_running", return_value=True),
        ):
            self.assertEqual(steam_games.late_games(str(self.manifest)), [])
            # Account 1 has no GameCube game on record, and account 2 has no record
            record.write_text(json.dumps({"shortcuts": {"1": {str(app): {"how": "added"}}, "2": {}}}))
            self.assertEqual(steam_games.late_games(str(self.manifest)), ["Luigi", "Melee"])
            touch(off)
            self.assertEqual(steam_games.sync(str(self.manifest)), [])
            off.unlink()
            with mock.patch.object(steam_games, "new_accounts", return_value=[]):
                self.assertEqual(steam_games.sync(str(self.manifest)), ["Luigi", "Melee"])
            self.assertEqual(steam_games.pending(), ["Luigi", "Melee"])
            # Each game counts for itself, so one of the console's games on record doesn't hide another
            record.write_text(json.dumps({"shortcuts": {"1": {str(melee): {"how": "added"}}}}))
            self.assertEqual(steam_games.late_games(str(self.manifest)), ["Luigi"])
            # A write that was cut off doesn't count as done
            record.write_text(json.dumps({"shortcuts": {"1": {str(melee): {"how": "added", "writing": True}, str(luigi): {"how": "added"}}}}))
            self.assertEqual(steam_games.late_games(str(self.manifest)), ["Melee"])

    def test_turning_the_shortcuts_on_pins_new_games_first(self):
        import suite_core

        off = self.tmp / "no-auto-scan"
        pinned = lambda: [g["rom"] for g in steam_games.load_manifest(self.manifest)["game"]]  # noqa: E731
        seen = []
        with (
            mock.patch.object(steam_games, "MANIFEST", self.manifest),
            mock.patch.object(steam_games, "NO_AUTO_SCAN", off),
            mock.patch.object(steam_games, "apply", side_effect=lambda *_a, **_k: seen.append(pinned())),
            mock.patch.object(suite_core, "finish_rom_links", side_effect=lambda: seen.append("links")),
        ):
            touch(off)
            suite_core.SteamGames.enable(None, {})
            off.unlink()
            suite_core.SteamGames.enable(None, {})
        self.assertEqual(seen, ["links", ["Melee.iso"], "links", ["Melee.iso", "Luigi's Mansion (USA).rvz"]])

    def test_automatic_detection_off_finds_nothing_by_itself(self):
        off = self.tmp / "no-auto-scan"
        touch(off)
        with (
            mock.patch.object(steam_games, "PENDING", self.tmp / "pending.json"),
            mock.patch.object(steam_games, "NO_AUTO_SCAN", off),
            mock.patch.object(steam_games, "steam_running", return_value=True),
        ):
            self.assertEqual(steam_games.sync(str(self.manifest)), [])
            self.assertEqual(steam_games.sync(str(self.manifest), scan=True), ["Luigi's Mansion (GameCube)"])

    def test_manual_scan_adds_only_the_picked_games(self):
        account = self.tmp / "userdata/5"
        touch(account / "config/shortcuts.vdf", "")
        touch(self.tmp / "l/dolphin-emu.sh")
        self.manifest.write_text(self.manifest.read_text().replace('launchers = "/l"', f'launchers = "{self.tmp / "l"}"'))
        app = steam_games.local_id(1)
        with (
            mock.patch.object(steam_games, "RECORD", self.tmp / "record.json"),
            mock.patch.object(steam_games, "accounts", return_value=[account]),
            mock.patch.object(steam_games, "read_shortcuts", return_value=(None, {"0": {"appid": app}})),
        ):
            steam_games.write_json(steam_games.RECORD, {"shortcuts": {"5": {str(app): {"how": "added"}}}})
            self.assertEqual(steam_games.missing(str(self.manifest)), [("Luigi's Mansion (GameCube)", True), ("Super Smash Bros. Melee", False)])
            with mock.patch.object(steam_games, "apply") as apply:
                steam_games.add(str(self.manifest), ["Luigi's Mansion (GameCube)"])
        m = steam_games.load_manifest(self.manifest)
        new = next(g for g in m["game"] if g["title"] == "Luigi's Mansion (GameCube)")
        self.assertEqual(apply.call_args.kwargs["only"], {steam_games.local_id(new["appid"]), app})

    def test_manual_scan_fills_in_shortcuts_that_have_no_art(self):
        account = self.tmp / "userdata/5"
        touch(account / "config/shortcuts.vdf", "")
        app = steam_games.local_id(1)
        with (
            mock.patch.object(steam_games, "RECORD", self.tmp / "record.json"),
            mock.patch.object(steam_games, "accounts", return_value=[account]),
            mock.patch.object(steam_games, "read_shortcuts", return_value=(None, {"0": {"appid": app}})),
        ):
            steam_games.write_json(steam_games.RECORD, {"shortcuts": {"5": {str(app): {"how": "added"}}}})
            self.assertEqual(steam_games.artless(str(self.manifest)), {app: "Luigi's Mansion"})
            with mock.patch.object(steam_games, "apply") as apply:
                steam_games.add(str(self.manifest), [])
            self.assertEqual(apply.call_args.kwargs["only"], {app})
            touch(account / f"config/grid/{app}_logo.png", "art")
            self.assertEqual(steam_games.artless(str(self.manifest)), {})
            with mock.patch.object(steam_games, "apply") as apply:
                steam_games.add(str(self.manifest), [])
            apply.assert_not_called()


class Provision(unittest.TestCase):
    def test_profile_and_credentials_combine_and_typos_or_open_files_are_refused(self):
        import suite_core

        with tempfile.TemporaryDirectory() as tmp:
            profile, credentials = Path(tmp) / "provision.toml", Path(tmp) / "credentials.toml"
            profile.write_text(
                'channel = "nightly"\nparts = ["rom-share", "steam-games"]\n[rom-share]\nserver = "mynas"\nshare = "ROMs"\nusername = "sam"\n'
            )
            credentials.write_text('[rom-share]\npassword = "hunter2"\n[steam-games]\nsgdb_key = "abc"\n')
            credentials.chmod(0o600)
            # The file mode check runs on Linux only
            private = mock.patch.object(suite_core, "check_private") if sys.platform == "win32" else contextlib.nullcontext()
            with mock.patch.object(suite_core, "WINDOWS", False), private:
                channel, steps = suite_core.provision_plan(profile, credentials)
                self.assertEqual(channel, "nightly")
                self.assertEqual([c.key for c, _ in steps], ["rom-share", "steam-games"])
                self.assertEqual(steps[0][1], {"server": "mynas", "share": "ROMs", "username": "sam", "password": "hunter2"})
                self.assertEqual(steps[1][1], {"sgdb_key": "abc"})

                if sys.platform != "win32":
                    credentials.chmod(0o644)
                    with self.assertRaisesRegex(suite_core.SuiteError, "chmod 600"):
                        suite_core.provision_plan(profile, credentials)
                    credentials.chmod(0o600)

                profile.write_text('parts = ["rom-share"]\n[rom-share]\nservr = "mynas"\n')
                with self.assertRaisesRegex(suite_core.SuiteError, "steam-games, which isn't in"):
                    suite_core.provision_plan(profile, credentials)
                credentials.unlink()
                with self.assertRaisesRegex(suite_core.SuiteError, "no detail called servr"):
                    suite_core.provision_plan(profile, credentials)

                profile.write_text('parts = ["no-such-part"]\n')
                with self.assertRaisesRegex(suite_core.SuiteError, "no-such-part, which isn't a part"):
                    suite_core.provision_plan(profile, credentials)

    def test_a_saved_profile_sets_up_the_same_parts_details_and_choices(self):
        import suite_core as core

        tmp = Path(tempfile.mkdtemp())
        profile, credentials, key = tmp / "provision.toml", tmp / "credentials.toml", tmp / "steamgriddb.key"
        key.write_text("abc\n")
        paused, no_scan = tmp / "paused", tmp / "no-scan"
        touch(no_scan)
        on = {"rom-share", "rom-links", "steam-games"}
        sgdb = dataclasses.replace(core.SGDB_KEY, unless_exists=key)
        games = core.BY_KEY["steam-games"]
        games = dataclasses.replace(
            games,
            **{f.name: dataclasses.replace(games.spec, params=(sgdb,)) for f in dataclasses.fields(games) if getattr(games, f.name) is games.spec},
        )
        parts = [games if c.key == games.key else c for c in core.AVAILABLE]
        with (
            mock.patch.object(core, "AVAILABLE", parts),
            mock.patch.dict(core.BY_KEY, {games.key: games}),
            mock.patch.object(core, "all_states", return_value={c.key: c.key in on for c in parts}),
            mock.patch.object(core, "SHARE_DETAILS", tmp / "rom-share.json"),
            mock.patch.object(core, "update_channel", return_value="nightly"),
            mock.patch.object(core, "UPDATES_PAUSED", paused),
            mock.patch.object(steam_games, "NO_AUTO_SCAN", no_scan),
            mock.patch.object(core, "check_private"),
        ):
            self.assertEqual([name for _, name in core.save_profile(profile, credentials)], ["server", "share", "username", "password"])
            core.save_share_details({"server": "mynas", "share": "ROMs", "username": 'PC\\sam "s"', "password": "hunter2"})
            self.assertEqual(core.save_profile(profile, credentials), [("rom-share", "password")])
            credentials.write_text(credentials.read_text() + '\n[rom-share]\npassword = "hunter2"\n[sunshine]\npassword = "old"\n')
            self.assertEqual(core.save_profile(profile, credentials), [])
            self.assertNotIn("hunter2", profile.read_text())
            if sys.platform != "win32":
                self.assertEqual(credentials.stat().st_mode & 0o777, 0o600)
            channel, steps = core.provision_plan(profile, credentials)
            self.assertEqual(channel, "nightly")
            self.assertEqual({c.key for c, _ in steps}, on)
            details = {c.key: params for c, params in steps}
            self.assertEqual(details["rom-share"], {"server": "mynas", "share": "ROMs", "username": 'PC\\sam "s"', "password": "hunter2"})
            self.assertEqual(details["steam-games"], {"sgdb_key": "abc"})
            no_scan.unlink()
            touch(paused)
            core.apply_profile_choices(profile)
            self.assertTrue(no_scan.exists())
            self.assertFalse(paused.exists())
            profile.write_text("parts = []\n[choices]\nno-such-choice = true\n")
            with self.assertRaisesRegex(core.SuiteError, "no choice called no-such-choice"):
                core.provision_plan(profile, tmp / "none.toml")

    def test_a_part_that_failed_once_is_tried_again(self):
        import htpc_suite
        import suite_core as core

        steps = [(core.BY_KEY[key], {}) for key in ("dolphin", "retroarch")]
        for failures, code in ((1, 0), (2, 1)):
            left, done = [failures], []

            def set_state(c, *_a):
                if c.key == "dolphin" and left[0]:
                    left[0] -= 1
                    raise core.SuiteError("the download stopped")
                done.append(c.key)

            with (
                mock.patch.object(core, "provision_plan", return_value=("", steps)),
                mock.patch.object(core, "apply_profile_choices"),
                mock.patch.object(core, "all_states", side_effect=lambda: {c.key: c.key in done for c, _ in steps}),
                mock.patch.object(core, "set_state", side_effect=set_state),
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(htpc_suite.cli_provision(True), code)
            self.assertEqual(done, ["retroarch"] + ["dolphin"] * (failures == 1))


class ShareFile(unittest.TestCase):
    # Runs the zip writer from share-setup.sh so the suite reads what the script really writes
    def write(self, folder, password, details):
        script = (HERE.parents[1] / "linux/share-setup.sh").read_text(encoding="utf-8")
        code = script.split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0].rsplit("\nmain()", 1)[0]
        setup = {}
        exec(code, setup)
        path = Path(folder) / "htpc-share.zip"
        setup["write_zip"](path, password, {"htpc-share.json": json.dumps(details).encode(), "HTPC share setup.txt": b"steps"})
        return path

    @unittest.skipUnless(sys.platform != "win32", "share-setup.sh is Linux only")
    def test_reads_the_details_with_the_password(self):
        import suite_core

        details = {"format": "htpc-share 1", "server": "sharepc", "share": "ROMs", "username": "htpc-share", "password": "Secret1"}
        with tempfile.TemporaryDirectory() as folder:
            path = self.write(folder, "abcd-2345", details)
            self.assertEqual(
                suite_core.read_share_file(path, " abcd-2345 "),
                {"server": "sharepc", "share": "ROMs", "username": "htpc-share", "password": "Secret1"},
            )
            # Wrong passwords that fail the zip's own check and ones that pass it
            for n in range(1500):
                with self.assertRaisesRegex(suite_core.SuiteError, "password"):
                    suite_core.read_share_file(path, f"wxyz-{n}")

    def test_other_files_are_refused(self):
        import suite_core

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "other.zip"
            path.write_text("not a zip")
            with self.assertRaisesRegex(suite_core.SuiteError, "share file"):
                suite_core.read_share_file(path, "abcd-2345")


class ShareHost(unittest.TestCase):
    def test_tailscale_name_wins_over_a_router_that_answers_every_name(self):
        import suite_core

        with (
            mock.patch.object(suite_core, "tailscale_peer", return_value="100.64.0.1"),
            mock.patch.object(suite_core.socket, "gethostbyname", return_value="192.168.1.1"),
            mock.patch.object(suite_core, "smb_open", side_effect=lambda a: a == "100.64.0.1"),
        ):
            self.assertEqual(suite_core.find_share_host("sharepc"), "100.64.0.1")

    def test_sleeping_tailscale_device_still_wins(self):
        import suite_core

        with (
            mock.patch.object(suite_core, "tailscale_peer", return_value="100.64.0.1"),
            mock.patch.object(suite_core, "smb_open", return_value=False),
        ):
            self.assertEqual(suite_core.find_share_host("sharepc"), "100.64.0.1")

    def test_unknown_server_keeps_its_name(self):
        import suite_core

        with (
            mock.patch.object(suite_core, "tailscale_peer", return_value=None),
            mock.patch.object(suite_core.socket, "gethostbyname", return_value="192.168.1.1"),
            mock.patch.object(suite_core, "smb_open", return_value=False),
            mock.patch.object(suite_core.shutil, "which", return_value=None),
        ):
            self.assertEqual(suite_core.find_share_host("fileserver"), "fileserver")


class PromoteCandidate(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("promote_candidate", HERE.parents[1] / "tools/promote_candidate.py")
        self.promote = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.promote)

    def test_dates_only_the_released_version(self):
        p = self.promote
        text = f"# Changelog\n\n## Version 0.7.0\n\n{p.PENDING}\n\n## Version 0.6.0\n\n{p.PENDING}\n\n### New\n\n* a\n\n## Version 0.5.1\n\nold\n"
        out = p.stamp(text, "0.6.0", "2026-12-18", "abc1234")
        self.assertIn("## Version 0.6.0\n\nReleased 2026-12-18, from commit abc1234.\n", out)
        self.assertIn(f"## Version 0.7.0\n\n{p.PENDING}", out)
        with self.assertRaises(SystemExit):
            p.stamp(out, "0.6.0", "2026-12-18", "abc1234")

    def test_ci_passes_with_jobs_skipped_on_nightly(self):
        def checks(results):
            done = subprocess.CompletedProcess([], 0, json.dumps(results), "")
            with mock.patch.object(self.promote.subprocess, "run", return_value=done):
                return self.promote.checks_passed("abc")

        self.assertTrue(checks(["success", "skipped", "success"]))
        self.assertFalse(checks(["success", "failure"]))
        self.assertFalse(checks(["success", None]))
        self.assertFalse(checks(["skipped"]))
        self.assertFalse(checks([]))

    def test_finds_bug_rows_and_candidate_versions(self):
        p = self.promote
        self.assertEqual(p.bug_ids("| `BUG-7` | `azahar` | x |\n| `BUG-12` | y |\n| `BUG-9 ` |\nsee `BUG-8`\n"), {"BUG-7", "BUG-12"})
        table = (
            "| Id | Part | Found in | Holds back | Found |\n|---|---|---|---|---|\n"
            "| `BUG-87` | `moonlight-htpc` | 12.2-htpc4 | N/A | x |\n| `BUG-88` | `save-sync` | 0.6.0 | 0.6.0 | y |\n"
            "| `BUG-90` | `installer` | 0.1.0 | 0.7.0 | z |\n| `BUG-91` | `rom-share` | 0.6.0 |  | w |\n"
        )
        self.assertEqual(p.holding_back(table, "0.6.0"), {"BUG-88", "BUG-91"})
        self.assertEqual(p.holding_back(table, "0.7.0"), {"BUG-90", "BUG-91"})
        # an older table without the column holds the release back with every new row
        self.assertEqual(p.holding_back("| Id | Part |\n| `BUG-5` | `rom-share` |\n", "0.6.0"), {"BUG-5"})
        self.assertEqual(p.version_of("candidate/0.6.0-2"), (0, 6, 0, 2))
        self.assertIsNone(p.version_of("v0.6.0"))
        self.assertGreater(p.version_of("candidate/0.10.0-1"), p.version_of("candidate/0.9.3-4"))


class UpstreamCheck(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("upstream_check", HERE.parents[1] / "tools/upstream_check.py")
        self.check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.check)
        self.latest = {"melonDS-emu/melonDS": "1.1", "cemu-project/Cemu": "v2.6", "VirtualDrivers/Virtual-Display-Driver": "26.12.3"}
        self.latest |= {"libsdl-org/SDL": "release-3.4.22", "winfsp/winfsp": "v2.2"}
        pinned = {"azahar": "2127.1.1-htpc9", "sunshine": "2026.9-htpc7", "melonds": "1.1-htpc1", "cemu": "2.6-htpc2"}
        pinned |= {"sdl3": "3.4.22", "winfsp": "2.2", "virtual-screen": "26.12.3-htpc1"}
        self.ours = {repo: pinned[name] for name, (repo, _) in self.check.OURS.items()}
        self.state = "active"
        for name, value in (
            ("pins", lambda: pinned),
            ("newest", lambda repo, prereleases: self.ours[repo]),
            ("patches", lambda upstream, ours, tag: "All of our patches apply to it."),
            ("api", lambda path: {"tag_name": self.latest.get("/".join(path.split("/")[1:3])), "state": self.state}),
        ):
            patch = mock.patch.object(self.check, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def titles(self):
        return [title for title, _ in self.check.findings()]

    def test_nothing_is_reported_while_everything_is_current(self):
        self.assertEqual(self.titles(), [])

    def test_a_newer_upstream_or_build_and_a_job_that_is_off_are_reported(self):
        self.latest["cemu-project/Cemu"] = "v2.10"
        self.ours["jsphgei-dot/azahar-htpc"] = "2128.0-alpha1-htpc1"
        self.assertEqual(self.titles(), ["New version of cemu: v2.10", "Our newer build of azahar isn't in the suite: 2128.0-alpha1-htpc1"])
        self.state = "disabled_inactivity"
        self.assertEqual(len(self.titles()), 2 + len(self.check.JOBS))

    def test_an_issue_is_opened_once_even_after_it_was_closed(self):
        self.latest["cemu-project/Cemu"] = "v2.7"
        for listed, opened in (([], 1), ([{"title": "New version of cemu: v2.7", "state": "CLOSED"}], 0)):
            calls = []

            def run(*cmd, cwd=None):
                calls.append(cmd)
                return json.dumps(listed) if cmd[2] == "list" else "url"

            with mock.patch.object(self.check, "run", run), mock.patch.object(sys, "argv", ["x"]), contextlib.redirect_stdout(io.StringIO()):
                self.check.main()
            self.assertEqual(sum(c[2] == "create" for c in calls), opened)

    def test_every_pinned_program_is_followed_somewhere(self):
        names = {line.split()[0] for line in self.check.PINS.read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")}
        self.assertEqual(names, set(self.check.UPSTREAM) | set(self.check.OURS))


@unittest.skipIf(sys.platform == "win32", "the phone bottom screen is Linux only")
class PhoneScreen(unittest.TestCase):
    def setUp(self):
        import suite_core

        self.core = suite_core
        self.tmp = Path(tempfile.mkdtemp())
        sun = self.tmp / "share/sunshine"
        self.patches = [
            mock.patch.object(suite_core, "SHARE", self.tmp / "share"),
            mock.patch.object(suite_core, "SUNSHINE", sun),
            mock.patch.object(suite_core, "SUNSHINE_APP", sun / "app/AppRun"),
            mock.patch.object(suite_core, "SUNSHINE_CONFIG", sun / "config"),
            mock.patch.object(suite_core, "SUNSHINE_INSTALLED", sun / "release"),
            mock.patch.object(suite_core, "RELEASE_PINS", self.tmp / "share/release-pins"),
            mock.patch.object(suite_core, "FLATPAK_SUNSHINE", self.tmp / "flatpak/sunshine"),
        ]
        import phone_hotspot

        self.hotspot = phone_hotspot
        settings = self.tmp / "home/.config/htpc-suite/phone-screen"
        # The real PC may have the hotspot set up, and its settings must never be read or written by a test
        self.patches += [
            mock.patch.object(phone_hotspot, "SETTINGS", settings / "hotspot.json"),
            mock.patch.object(phone_hotspot, "OFF", settings / "hotspot-off"),
            mock.patch.object(phone_hotspot, "BEFORE", settings / "hotspot.json.before"),
            mock.patch.object(phone_hotspot, "ready", return_value=False),
            mock.patch.object(suite_core, "PHONE_SETTINGS", settings),
            mock.patch.object(suite_core, "PHONE_OFF", settings / "off"),
        ]
        for p in self.patches:
            p.start()
        touch(self.tmp / "share/release-pins", "# pins\nazahar 2127.1.1-htpc2\nsunshine 2026.914.1-htpc1\n")

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_says_where_moonlight_finds_this_pc(self):
        with mock.patch.object(self.core, "local_address", return_value="192.168.1.20"):
            self.assertIn("add 192.168.1.20", self.core.phone_where())
            self.assertIn("Moonlight HTPC", self.core.phone_where())
        with mock.patch.object(self.core, "local_address", return_value=None):
            self.assertIn("this PC's address", self.core.phone_where())

    @unittest.skipUnless(shutil.which("openssl"), "needs openssl")
    def test_the_pairing_code_is_the_link_sunshine_makes(self):
        with (
            mock.patch.object(self.core, "_sunshine_up", return_value=True),
            mock.patch.object(self.core, "sunshine_api", return_value={"link": "https://example.invalid/pair/#p=1234"}) as api,
        ):
            self.assertEqual(self.core.phone_pair_link(), "https://example.invalid/pair/#p=1234")
        api.assert_called_once_with("/api/pair-link")
        with mock.patch.object(self.core, "_sunshine_up", return_value=True), mock.patch.object(self.core, "sunshine_api", return_value={"link": ""}):
            with self.assertRaisesRegex(self.core.SuiteError, "no network address"):
                self.core.phone_pair_link()
        with mock.patch.object(self.core, "_sunshine_up", return_value=False), mock.patch.object(self.core, "PAIR_START_WAIT", 0):
            with self.assertRaisesRegex(self.core.SuiteError, "isn't running for the game"):
                self.core.phone_pair_link()

    def test_the_hotspot_waits_for_a_download_in_progress(self):
        import rom_stream

        status = self.tmp / "rom-stream-status.json"
        with mock.patch.object(rom_stream, "STATUS", status):
            self.assertFalse(self.hotspot.downloading())
            status.write_text(json.dumps({"games": [{"game": "a.3ds", "copying": True}], "time": time.time()}))
            self.assertTrue(self.hotspot.downloading())
            # a cache that stopped long ago holds nothing up
            status.write_text(json.dumps({"games": [{"game": "a.3ds", "copying": True}], "time": time.time() - 600}))
            self.assertFalse(self.hotspot.downloading())
            status.write_text(json.dumps({"games": [{"game": "a.3ds", "copying": False}], "time": time.time()}))
            self.assertFalse(self.hotspot.downloading())
            # the cache lists a game that is fully on this PC as copying for as long as it is open
            cache = rom_stream.Stream(self.tmp / "share", self.tmp / "cache")
            game = cache.games["3DS ROMs/a.3ds"] = rom_stream.Game("3DS ROMs/a.3ds", self.tmp / "cache/1")
            game.started, game.done, game.opens = True, True, 1
            game.copies["a.3ds"] = mock.Mock(chunks=4, left=0, size=4)
            status.write_text(json.dumps(cache.status()))
            self.assertFalse(self.hotspot.downloading())
            game.done, game.copies["a.3ds"].left = False, 2
            status.write_text(json.dumps(cache.status()))
            self.assertTrue(self.hotspot.downloading())

    @unittest.skipIf(sys.platform == "win32", "the hotspot service is Linux only")
    def test_the_linux_hotspot_is_the_helpers_unit_and_keeps_its_name(self):
        self.hotspot.SETTINGS.parent.mkdir(parents=True)
        self.hotspot.SETTINGS.write_text(json.dumps({"ssid": "HTPC fedora", "password": "kept-password"}))
        calls = []

        def systemctl(action):
            calls.append(action)
            return subprocess.CompletedProcess([], 1 if action == "start" and len(calls) > 2 else 0, "", "failed")

        with mock.patch.object(self.hotspot, "systemctl", side_effect=systemctl):
            self.assertIn("isn't set up", self.hotspot.start())
            with mock.patch.object(self.hotspot, "ready", return_value=True), mock.patch.object(self.hotspot, "ERROR", self.tmp / "error"):
                self.assertIsNone(self.hotspot.start())
                self.hotspot.stop()
                (self.tmp / "error").write_text("wpa_supplicant said: busy\n")
                self.assertEqual(self.hotspot.start(), "couldn't start the hotspot: wpa_supplicant said: busy")
        self.assertEqual(calls, ["start", "stop", "start"])
        # A phone paired with an older version still finds the network
        self.assertEqual(self.hotspot.details(), {"ssid": "HTPC fedora", "password": "kept-password"})

    @unittest.skipIf(sys.platform == "win32", "the hotspot service is Linux only")
    def test_the_hotspots_root_side_checks_the_users_file_and_finds_the_home_channel(self):
        import importlib.machinery
        import importlib.util

        loader = importlib.machinery.SourceFileLoader("root_hotspot", str(HERE.parents[1] / "linux/suite/sunshine-hotspot"))
        root = importlib.util.module_from_spec(importlib.util.spec_from_loader("root_hotspot", loader))
        loader.exec_module(root)
        uid = os.getuid()
        settings = self.tmp / "home/.config/htpc-suite/phone-screen/hotspot.json"
        settings.parent.mkdir(parents=True)
        settings.write_text(json.dumps({"ssid": "HTPC fedora", "password": "a-good-password"}))
        self.assertEqual(root.settings(settings, uid), ("HTPC fedora", "a-good-password"))
        with self.assertRaises(root.Failure):
            root.settings(settings, uid + 1)
        for bad in ({"ssid": "two\nlines", "password": "a-good-password"}, {"ssid": "HTPC fedora", "password": "short"}):
            settings.write_text(json.dumps(bad))
            with self.assertRaises(root.Failure):
                root.settings(settings, uid)
        link = settings.with_name("link.json")
        link.symlink_to(settings)
        with self.assertRaises(OSError):
            root.settings(link, uid)
        iw = (
            "phy#0\n\tUnnamed/non-netdev interface\n\t\ttype P2P-device\n\tInterface p2p-wlp2s0-0\n\t\ttype P2P-GO\n"
            "\tInterface wlp2s0\n\t\ttype managed\n\t\tchannel 44 (5220 MHz), width: 80 MHz\n"
        )
        with mock.patch.object(root.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, iw, "")):
            self.assertEqual(root.home(), ("wlp2s0", 5220))
        with mock.patch.object(
            root.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "phy#0\n\tInterface wlp4s0\n\t\ttype managed\n", "")
        ):
            self.assertEqual(root.home(), ("wlp4s0", root.FALLBACK_FREQUENCY))
        # The network gets a wpa_supplicant of its own, which NetworkManager can't see, on an interface it is told to
        # leave alone before that exists
        settings.write_text(json.dumps({"ssid": "HTPC fedora", "password": "a-good-password"}))
        steps = []
        unmanaged = self.tmp / "conf.d/phone.conf"

        def run(args, **kwargs):
            steps.append((" ".join(args), unmanaged.exists()))
            return subprocess.CompletedProcess(args, 0, "", "")

        with (
            mock.patch.object(root.subprocess, "run", side_effect=run),
            mock.patch.object(root.subprocess, "Popen") as supplicant,
            mock.patch.object(root.shutil, "which", return_value="/usr/bin/x"),
            mock.patch.object(root, "home", return_value=("wlp2s0", 5220)) as home,
            mock.patch.object(root, "is_up", return_value=True),
            mock.patch.object(root, "CONFIG", self.tmp / "wpa.conf"),
            mock.patch.object(root, "UNMANAGED", unmanaged),
            mock.patch.object(root, "IFACE", "htpcap-test"),
        ):
            root.up(settings, uid, "htpc-phone")
            names = [step for step, _ in steps]
            added = names.index("iw dev wlp2s0 interface add htpcap-test type __ap")
            self.assertLess(names.index("nmcli general reload conf"), added)
            self.assertTrue(steps[added][1])
            self.assertNotIn("-u", supplicant.call_args[0][0])
            self.assertEqual(root.CONFIG.stat().st_mode & 0o777, 0o600)
            config = root.CONFIG.read_text()
            self.assertIn("frequency=5220\n", config)
            self.assertIn("ssid=" + b"HTPC fedora".hex() + "\n", config)
            self.assertNotIn("a-good-password", config)
            self.assertIn("firewall-cmd --zone=htpc-phone --change-interface=htpcap-test", names)
            root.down("htpc-phone")
            self.assertFalse(root.CONFIG.exists() or unmanaged.exists())
            # A home connection still on the old hotspot interface is never cut
            home.return_value = ("htpcap-test", 5220)
            steps.clear()
            with self.assertRaisesRegex(root.Failure, "restart this PC"):
                root.up(settings, uid, "htpc-phone")
            self.assertEqual(steps, [])

    def test_the_hotspot_starts_after_the_download_and_stops_with_the_game(self):
        stop = threading.Event()
        events = []
        downloads = iter([True, False])
        with (
            mock.patch.object(self.hotspot, "ready", return_value=True),
            mock.patch.object(self.hotspot, "downloading", side_effect=lambda: next(downloads)),
            mock.patch.object(self.hotspot, "start", side_effect=lambda: events.append("start")),
            mock.patch.object(self.hotspot, "stop", side_effect=lambda: events.append("stop")),
            mock.patch.object(stop, "wait", side_effect=lambda t=None: events.append("wait") and False),
        ):
            self.hotspot.run_for_game(stop, note=lambda line: None)
        self.assertEqual(events, ["wait", "start", "wait", "stop"])
        # turned off: nothing starts
        with mock.patch.object(self.hotspot, "ready", return_value=True), mock.patch.object(self.hotspot, "start") as start:
            self.hotspot.OFF.parent.mkdir(parents=True, exist_ok=True)
            self.hotspot.OFF.touch()
            self.hotspot.run_for_game(stop, note=lambda line: None)
        start.assert_not_called()

    # The phone gets no answer on the Mobile hotspot without the helper's firewall rule, so it is asked for once
    def test_the_windows_hotspot_adds_its_firewall_rule_once_and_removes_it(self):
        import suite_core

        self.hotspot.ready.side_effect = lambda: bool(rule)
        rule, asked, refuse = [], [], []

        def elevate(args):
            asked.append(args)
            if refuse:
                raise suite_core.SuiteError("refused")
            rule[:] = [1] if args[0] == "enable" else []

        c, part = suite_core.BY_KEY["phone-screen"], suite_core.PhoneScreenWindows
        with (
            mock.patch.object(suite_core, "WINDOWS", True),
            mock.patch.object(suite_core, "elevate", side_effect=elevate),
            mock.patch.object(suite_core.SunshineOnly, "enable"),
            mock.patch.object(self.hotspot, "remove"),
        ):
            part.enable(c, {})
            part.enable(c, {})
            self.assertEqual(asked, [["enable", "phone-hotspot"]])
            part.disable(c)
            self.assertEqual(asked[1:], [["disable", "phone-hotspot"]])
            # A refused prompt still turns the phone screen on
            refuse.append(1)
            part.enable(c, {})
            self.assertFalse(suite_core.PHONE_OFF.exists())
            self.assertFalse(self.hotspot.ready())
        said = []
        self.hotspot.run_for_game(threading.Event(), note=said.append)
        self.assertIn("isn't set up on this PC", said[0])
        helper = (HERE.parents[1] / "windows/suite/htpc-suite-helper.ps1").read_text(encoding="utf-8")
        self.assertIn(f"$rule = '{self.hotspot.FIREWALL_RULE}'", helper)

    def test_the_windows_mobile_hotspot_runs_sunshines_script_and_keeps_the_owners_settings(self):
        script = self.tmp / "scripts/sunshine-hotspot.ps1"
        with mock.patch.object(self.hotspot, "WINDOWS_SCRIPT", script):
            self.assertIn("no hotspot script", self.hotspot._windows_start())
            script.parent.mkdir(parents=True)
            script.touch()
            old = self.hotspot.BEFORE.with_name("hotspot-before.json")
            old.parent.mkdir(parents=True, exist_ok=True)
            old.write_text('{"on": true, "ssid": "Owner phone", "password": "owner-secret"}')
            done = subprocess.CompletedProcess([], 0, "", "")
            with mock.patch.object(self.hotspot, "OLD_BEFORE", old), mock.patch.object(self.hotspot.subprocess, "run", return_value=done) as run:
                self.assertIsNone(self.hotspot._windows_start())
                self.assertEqual(run.call_args[0][0][-3:], [str(script), "start", str(self.hotspot.SETTINGS)])
                self.assertIn("ssid", self.hotspot.details())
                self.assertFalse(old.exists())
                self.assertIn("Owner phone", self.hotspot.BEFORE.read_text())
                run.return_value = subprocess.CompletedProcess([], 1, "", "the Mobile hotspot didn't start: Busy\n")
                self.assertEqual(self.hotspot._windows_stop(), "couldn't stop the Mobile hotspot: the Mobile hotspot didn't start: Busy")

    def phone_settings(self):
        settings = self.tmp / "home/.config/htpc-suite/phone-screen"
        for name, value in (("PHONE_SETTINGS", settings), ("PHONE_GAMES", settings / "games"), ("BOTH_SCREENS", settings / "both-screens")):
            p = mock.patch.object(self.core, name, value)
            p.start()
            self.addCleanup(p.stop)
        return settings

    @unittest.skipUnless(sys.platform != "win32" and shutil.which("bash") and shutil.which("awk"), "the bottom screen script is Linux only")
    def test_game_choices_read_the_same_in_the_suite_and_the_script(self):
        settings = self.phone_settings()
        script = HERE.parents[1] / "linux/bin/ds-bottom-screen"
        env = {**os.environ, "HOME": str(self.tmp / "home")}

        def bottom(*args):
            return subprocess.run(["bash", str(script), *args], env=env, capture_output=True, text=True)

        self.core.set_phone_game("Miitopia (USA).3ds", "both")
        self.core.set_phone_game("Pokemon Y.3ds", "bottom")
        self.assertEqual(bottom("game", "both", "Kirby Mass Attack.nds").returncode, 0)
        self.assertEqual(bottom("game", "default", "Pokemon Y.3ds").returncode, 0)
        self.assertEqual(self.core.phone_game_choices(), {"Miitopia (USA).3ds": "both", "Kirby Mass Attack.nds": "both"})
        self.core.set_phone_game("Miitopia (USA).3ds", None)
        self.assertEqual((settings / "games").read_text(), "both Kirby Mass Attack.nds\n")
        self.assertNotEqual(bottom("game", "both", "../x").returncode, 0)
        with self.assertRaises(self.core.SuiteError):
            self.core.set_phone_game("x.nds", "sideways")

    @unittest.skipUnless(sys.platform != "win32" and shutil.which("bash"), "the bottom screen script is Linux only")
    def test_the_taskbar_screen_is_never_the_bottom_screen(self):
        script = (HERE.parents[1] / "linux/bin/ds-bottom-screen").read_text(encoding="utf-8")
        fn = re.search(r"^tv_home_args\(\) \{.*?^\}", script, re.M | re.S)[0]

        def home(tvs):
            run = f'tvs="$1"; tv_outputs() {{ printf "%s" "$tvs"; }}\n{fn}\ntv_home_args'
            return subprocess.run(["bash", "-c", run, "t", tvs], capture_output=True, text=True).stdout.split()

        self.assertEqual(home(""), ["output.eDP-1.priority.1"])
        self.assertEqual(home("HDMI-A-1\nDP-1\n"), ["output.HDMI-A-1.position.0,0", "output.HDMI-A-1.priority.1", "output.DP-1.position.0,0"])

    @unittest.skipUnless(sys.platform != "win32" and shutil.which("bash") and shutil.which("awk"), "the bottom screen script is Linux only")
    def test_a_games_own_choice_wins_over_the_default_and_wii_u_shows_one_screen(self):
        settings = self.phone_settings()
        script = (HERE.parents[1] / "linux/bin/ds-bottom-screen").read_text(encoding="utf-8")
        fn = re.search(r"^wants_both\(\) \{.*?^\}", script, re.M | re.S)[0]
        self.core.set_phone_game("Miitopia.3ds", "both")
        self.core.set_phone_game("Pokemon Y.3ds", "bottom")

        fns = "\n".join(re.search(rf"^{f}\(\) \{{.*?^\}}", script, re.M | re.S)[0] for f in ("touch_key", "touch_game", "gamepad_game"))
        (self.tmp / "touch-games.txt").write_text("# a comment\nKirby Mass Attack\n")

        def both(launch, game):
            run = f'games="$1"; both_default="$2"; touch_shared="$5"; touch_seed=/nowhere\n{fns}\n{fn}\nwants_both "$3" "$4"'
            args = ["bash", "-c", run, "t", str(settings / "games"), str(settings / "both-screens"), launch, game, str(self.tmp / "touch-games.txt")]
            return subprocess.run(args).returncode == 0

        self.assertTrue(both("htpc-emu org.azahar_emu.Azahar /r/n3ds/Miitopia.3ds", "Miitopia.3ds"))
        # the touch list shows both screens unless the game has its own choice
        self.assertTrue(both("htpc-emu net.kuribo64.melonDS /r/nds/x.nds -f", "Kirby Mass Attack (USA) [b].nds"))
        self.core.set_phone_game("Kirby Mass Attack.nds", "bottom")
        self.assertFalse(both("htpc-emu net.kuribo64.melonDS /r/nds/x.nds -f", "Kirby Mass Attack.nds"))
        self.assertFalse(both("htpc-emu net.kuribo64.melonDS /r/nds/Other.nds -f", "Other.nds"))
        settings.mkdir(parents=True, exist_ok=True)
        (settings / "both-screens").touch()
        self.assertTrue(both("htpc-emu net.kuribo64.melonDS /r/nds/Other.nds -f", "Other.nds"))
        self.assertFalse(both("htpc-emu org.azahar_emu.Azahar /r/n3ds/Pokemon Y.3ds", "Pokemon Y.3ds"))
        self.assertFalse(both("htpc-emu info.cemu.Cemu /r/wiiu/Game.wua", "Game.wua"))

    @unittest.skipUnless(sys.platform != "win32" and shutil.which("bash") and shutil.which("awk"), "the bottom screen script is Linux only")
    def test_the_bottom_screen_counts_only_beside_the_tv(self):
        script = (HERE.parents[1] / "linux/bin/ds-bottom-screen").read_text(encoding="utf-8")
        fn = re.search(r"^split_layout_ok\(\) \{.*?^\}", script, re.M | re.S)[0]

        def ok(bottom, screens, beside="1920"):
            listing = "".join(
                f"Output: {n} {name} id\n" + ("\tenabled\n" if on else "\tdisabled\n") + f"\tGeometry: {at} 1x1\n"
                for n, (name, on, at) in enumerate(screens, 1)
            )
            return (
                subprocess.run(["bash", "-c", f'{fn}\nbeside=$2\nsplit_layout_ok "$1"', "t", bottom, beside], input=listing, text=True).returncode
                == 0
            )

        # A 1080p TV at 150% is 1280 wide, so the bottom screen belongs at 1280 and not past a gap
        scaled = [("HDMI-A-1", True, "0,0"), ("eDP-1", True, "1280,0")]
        self.assertFalse(ok("eDP-1", scaled))
        self.assertTrue(ok("eDP-1", scaled, "1280"))
        # A new virtual screen moved the TV under it at 1920,0
        self.assertFalse(ok("Virtual-dsbottom", [("Virtual-dsbottom", False, "1920,0"), ("HDMI-A-1", True, "1920,0"), ("eDP-1", False, "0,0")]))
        self.assertTrue(ok("Virtual-dsbottom", [("Virtual-dsbottom", False, "1920,0"), ("HDMI-A-1", True, "0,0"), ("eDP-1", False, "0,0")]))
        self.assertTrue(ok("eDP-1", [("HDMI-A-1", True, "0,0"), ("eDP-1", True, "1920,0")]))
        self.assertFalse(ok("eDP-1", [("HDMI-A-1", True, "0,0"), ("eDP-1", False, "1920,0")]))
        self.assertFalse(ok("eDP-1", [("HDMI-A-1", True, "1920,0"), ("eDP-1", True, "1920,0")]))

    # The bottom screen was always at 1920, which left a gap beside a scaled TV and covered part of a 4K one at 100%
    @unittest.skipUnless(sys.platform != "win32" and shutil.which("bash") and shutil.which("awk"), "the bottom screen script is Linux only")
    def test_the_bottom_screen_starts_at_the_tvs_edge_at_any_scale(self):
        script = (HERE.parents[1] / "linux/bin/ds-bottom-screen").read_text(encoding="utf-8")
        fns = "\n".join(re.search(rf"^{f}\(\) \{{.*?^\}}", script, re.M | re.S)[0] for f in ("main_width", "measure", "move_rules"))

        def listing(*screens):
            return "".join(f"Output: 1 {n} id\n\t{'enabled' if on else 'disabled'}\n\tGeometry: 0,0 {size}\n" for n, on, size in screens)

        def width(*screens):
            return subprocess.run(["bash", "-c", f"{fns}\nmain_width"], input=listing(*screens), capture_output=True, text=True).stdout.strip()

        panel = ("eDP-1", True, "1536x864")
        self.assertEqual(width(("HDMI-A-1", True, "1920x1080"), panel), "1920")
        self.assertEqual(width(("HDMI-A-1", True, "1280x720"), panel), "1280")
        self.assertEqual(width(panel, ("HDMI-A-1", True, "3840x2160"), ("DP-1", False, "5120x1440"), ("Virtual-dsbottom", True, "9000x1")), "3840")
        self.assertEqual(width(("HDMI-A-1", False, "1280x720"), panel), "1536")
        self.assertEqual(width(), "1920")
        # The window rules follow for the game, one moved by hand stays, and all are back at 1920 after it
        tools = self.tmp / "bin"
        tools.mkdir(parents=True)
        rules = self.tmp / "rules"
        rules.mkdir()
        for name, at in (("melonds-bottom-screen", "1920,0"), ("azahar-bottom-screen", "1920,0"), ("cemu-gamepad-screen", "50,0")):
            (rules / name).write_text(at)
        for name, body in (
            ("kscreen-doctor", f"cat {self.tmp}/screens"),
            ("kreadconfig6", f'cat {rules}/"$4"'),
            ("kwriteconfig6", f'printf %s "$7" > {rules}/"$4"'),
            ("busctl", f"echo reconfigured >> {self.tmp}/calls"),
        ):
            (tools / name).write_text(f"#!/bin/sh\n{body}\n")
            (tools / name).chmod(0o755)
        (self.tmp / "screens").write_text(listing(("HDMI-A-1", True, "1280x720")))
        note = self.tmp / "notes/beside"
        run = f"{fns}\nbeside=1920; beside_file={note}\nmeasure && echo moved; measure || echo same; cat {note}; move_rules 1280 1920"
        env = {**os.environ, "PATH": f"{tools}:{os.environ['PATH']}"}
        during = subprocess.run(["bash", "-c", run.rsplit("; ", 1)[0]], env=env, capture_output=True, text=True).stdout.split()
        self.assertEqual(during, ["moved", "same", "1280"])
        self.assertEqual(
            [(rules / n).read_text() for n in ("melonds-bottom-screen", "azahar-bottom-screen", "cemu-gamepad-screen")], ["1280,0", "1280,0", "50,0"]
        )
        subprocess.run(["bash", "-c", f"{fns}\nmove_rules 1280 1920"], env=env, check=True)
        self.assertEqual((rules / "melonds-bottom-screen").read_text(), "1920,0")
        self.assertEqual((self.tmp / "calls").read_text().split(), ["reconfigured"] * 2)

    # At a scale KWin counts X11 windows' places in real pixels, so the desktop's own place put the window on the TV
    @unittest.skipUnless(sys.platform != "win32" and shutil.which("bash") and shutil.which("awk"), "the phone screen script is Linux only")
    def test_the_window_moves_to_where_x11_says_the_bottom_screen_is(self):
        script = (HERE.parents[1] / "linux/bin/ds-phone-screen").read_text(encoding="utf-8")
        fn = re.search(r"^x_start\(\) \{.*?^\}", script, re.M | re.S)[0]
        tools = self.tmp / "bin"
        tools.mkdir(parents=True)
        shown = "HDMI-1 connected primary 3840x2160+0+0 (normal)\neDP-1 connected 1024x768+3840+0 (normal)\nDP-1 disconnected\n"
        (tools / "xrandr").write_text(f"#!/bin/sh\nprintf '{shown}'\n")
        (tools / "xrandr").chmod(0o755)
        env = {**os.environ, "PATH": f"{tools}:{os.environ['PATH']}"}

        def start(name):
            return subprocess.run(["bash", "-c", f'auth=\n{fn}\nx_start "$1"', "t", name], env=env, capture_output=True, text=True).stdout.strip()

        self.assertEqual((start("eDP-1"), start("HDMI-1"), start("DP-1"), start("gone")), ("3840", "0", "", ""))

    @unittest.skipUnless(sys.platform != "win32" and shutil.which("bash"), "the bottom screen script is Linux only")
    def test_the_gamepad_window_turns_on_in_the_profile_cemu_reads(self):
        script = (HERE.parents[1] / "linux/bin/ds-bottom-screen").read_text(encoding="utf-8")
        lines = "\n".join(line for line in script.splitlines() if line.startswith(("cemu=", '[ -f "$cemu" ]', "set_cemu()")))
        tmp = Path(tempfile.mkdtemp())
        profile = tmp / ".var/app/info.cemu.Cemu/htpc/config/Cemu/settings.xml"
        owner = tmp / ".config/Cemu/settings.xml"
        touch(profile, "<open_pad>false</open_pad>")
        touch(owner, "<open_pad>false</open_pad>")
        subprocess.run(["bash", "-c", f"{lines}\nset_cemu true"], env={**os.environ, "HOME": str(tmp)}, check=True)
        self.assertEqual(profile.read_text(), "<open_pad>true</open_pad>")
        self.assertEqual(owner.read_text(), "<open_pad>false</open_pad>")

    @unittest.skipUnless(sys.platform != "win32" and shutil.which("bash"), "the bottom screen script is Linux only")
    def test_the_touch_list_matches_titles_the_same_in_the_suite_and_the_script(self):
        script = (HERE.parents[1] / "linux/bin/ds-bottom-screen").read_text(encoding="utf-8")
        fn = re.search(r"^touch_key\(\) \{.*?^\}", script, re.M | re.S)[0]
        names = [
            "Kirby Mass Attack (USA).nds",
            "New Super Mario Bros..nds",
            "Nintendogs + Cats (Europe) [b].cci",
            "Mario & Luigi - Dream Team.cci",
            "Miitopia.app",
            "Brain Age 2",
        ]
        for name in names:
            out = subprocess.run(["bash", "-c", f'{fn}\ntouch_key "$1"', "t", name], capture_output=True, text=True).stdout
            self.assertEqual(out, self.core.touch_key(name), name)
        self.assertEqual(self.core.touch_key("Kirby Mass Attack (USA).nds"), "kirbymassattack")
        self.assertEqual(self.core.touch_key("Mario & Luigi"), "marioandluigi")
        # the shipped list parses, keeps comments out and names the owner's examples
        titles = self.core._touch_titles((HERE / "touch-games.txt").read_text(encoding="utf-8"))
        self.assertTrue({"kirbymassattack", "miitopia", "thelegendofzeldaspirittracks"} <= titles)
        self.assertFalse(any(t.startswith("ds") and len(t) < 3 for t in titles))

    def test_the_touch_list_comes_from_the_share_and_seeds_it_once(self):
        seed, shared = self.tmp / "seed.txt", self.tmp / "roms-share/HTPC Suite/touch-games.txt"
        seed.write_text("Kirby Mass Attack\n")
        (self.tmp / "roms-share").mkdir()
        with (
            mock.patch.object(self.core, "TOUCH_GAMES_SEED", seed),
            mock.patch.object(self.core, "TOUCH_GAMES_SHARED", shared),
            mock.patch.object(self.core, "ROM_SHARE_LINK", self.tmp / "roms-share"),
        ):
            self.assertEqual(self.core.touch_games(), {"kirbymassattack"})
            self.assertEqual(shared.read_text(), "Kirby Mass Attack\n")
            # an edit on the share wins, and the seed never overwrites it
            shared.write_text("Miitopia\n")
            self.assertEqual(self.core.touch_games(), {"miitopia"})
            self.assertEqual(shared.read_text(), "Miitopia\n")
        with (
            mock.patch.object(self.core, "TOUCH_GAMES_SEED", seed),
            mock.patch.object(self.core, "TOUCH_GAMES_SHARED", self.tmp / "gone/HTPC Suite/touch-games.txt"),
            mock.patch.object(self.core, "ROM_SHARE_LINK", self.tmp / "gone"),
        ):
            self.assertEqual(self.core.touch_games(), {"kirbymassattack"})
            self.assertFalse((self.tmp / "gone").exists())

    def test_lists_the_ds_and_3ds_games_in_steam(self):
        self.phone_settings()
        import steam_games

        shortcuts = {
            "0": {"appname": "Kirby Mass Attack", "LaunchOptions": 'net.kuribo64.melonDS "/r/nds/Kirby Mass Attack.nds" -f'},
            "1": {"AppName": "Miitopia", "LaunchOptions": 'org.azahar_emu.Azahar "/r/n3ds/Miitopia.cci"'},
            "2": {"appname": "Melee", "LaunchOptions": 'org.DolphinEmu.dolphin-emu "/r/gc/Melee.iso"'},
        }
        self.core.set_phone_game("Gone.nds", "both")
        with (
            mock.patch.object(steam_games, "accounts", return_value=[self.tmp]),
            mock.patch.object(steam_games, "read_shortcuts", return_value=(None, shortcuts)),
        ):
            games = self.core.dual_screen_games()
        self.assertEqual(games, [("Gone.nds", "Gone"), ("Kirby Mass Attack.nds", "Kirby Mass Attack"), ("Miitopia.cci", "Miitopia")])

    # A stand in AppImage that unpacks itself the way a real one does, and a key that signs it
    def release(self, sign_with_own_key=True):
        keys = self.tmp / "keys"
        keys.mkdir()
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(keys / "k")], check=True)
        app = keys / "app"
        touch(app, "#!/bin/sh\n[ \"$1\" = --appimage-extract ] && mkdir -p squashfs-root && printf '#!/bin/sh\\n' > squashfs-root/AppRun\n")
        app.chmod(0o755)
        subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(keys / "k"), "-n", "sunshine-htpc", str(app)], check=True)
        signer = "sunshine-htpc " + " ".join((keys / "k.pub").read_text().split()[:2])
        if not sign_with_own_key:
            # The suite trusts another key, as it would a build signed by anyone else
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(keys / "other")], check=True)
            signer = "azahar-htpc,sunshine-htpc " + " ".join((keys / "other.pub").read_text().split()[:2])

        def fake_download(url, dest, mode=None):
            shutil.copyfile(keys / ("app.sig" if url.endswith(".sig") else "app"), dest)
            if mode:
                os.chmod(dest, mode)

        return signer, fake_download

    def test_installs_the_pinned_release_once_its_signature_checks(self):
        signer, fake = self.release()
        with (
            mock.patch.object(self.core, "build_signer", return_value=signer),
            mock.patch.object(self.core, "download", side_effect=fake) as download,
        ):
            self.assertTrue(self.core.install_sunshine())
            self.assertTrue(self.core.SUNSHINE_APP.exists())
            self.assertEqual(self.core.SUNSHINE_INSTALLED.read_text(), "2026.914.1-htpc1\n")
            self.assertIn("/releases/download/2026.914.1-htpc1/sunshine-htpc.AppImage", download.call_args_list[0].args[0])
            # The same release again downloads nothing
            self.assertFalse(self.core.install_sunshine())
        self.assertFalse((self.tmp / "share/downloads/sunshine").exists())

    def test_a_release_the_suite_key_did_not_sign_is_not_installed(self):
        signer, fake = self.release(sign_with_own_key=False)
        with mock.patch.object(self.core, "build_signer", return_value=signer), mock.patch.object(self.core, "download", side_effect=fake):
            with self.assertRaises(self.core.SuiteError):
                self.core.install_sunshine()
        self.assertFalse(self.core.SUNSHINE_APP.exists())
        self.assertFalse(self.core.SUNSHINE_INSTALLED.exists())

    def test_settings_bring_over_the_flatpak_pairings(self):
        touch(self.tmp / "flatpak/sunshine/sunshine_state.json", '{"root": {"named_devices": [{"name": "phone"}]}}')
        touch(self.tmp / "flatpak/sunshine/credentials/cacert.pem", "cert")
        self.core.setup_sunshine()
        config = self.core.SUNSHINE_CONFIG
        self.assertIn("phone", (config / "sunshine_state.json").read_text())
        self.assertEqual((config / "credentials/cacert.pem").read_text(), "cert")
        conf = (config / "sunshine.conf").read_text()
        for line in ("capture = kwin", "stream_audio = enabled", "capture_cursor = disabled", f"file_state = {config / 'sunshine_state.json'}"):
            self.assertIn(line, conf)
        self.assertNotIn("output_name", conf)
        self.assertEqual(json.loads((config / "apps.json").read_text())["apps"][0]["name"], "Bottom screen")
        # A pairing made with the suite's Sunshine since is never replaced
        touch(config / "sunshine_state.json", "ours")
        self.core.setup_sunshine()
        self.assertEqual((config / "sunshine_state.json").read_text(), "ours")

    def test_settings_make_a_sign_in_so_sunshine_never_asks(self):
        touch(self.core.SUNSHINE_APP, "#!/bin/sh\n")
        login = self.core.SUNSHINE / "config/web-login.json"
        with (
            mock.patch.object(self.core, "SUNSHINE_LOGIN", login),
            mock.patch.object(self.core, "run", return_value=subprocess.CompletedProcess([], 0, "", "")) as ran,
        ):
            self.core.setup_sunshine()
            self.core.setup_sunshine()
        cmd = ran.call_args_list[0].args[0]
        self.assertEqual(cmd[2:4], ["--creds", "htpc"])
        self.assertEqual(json.loads(login.read_text())["password"], cmd[4])
        self.assertEqual(oct(login.stat().st_mode & 0o777), "0o600")
        # Made once, so the sign in doesn't change under the pairing button
        self.assertEqual(ran.call_count, 1)

    def test_pairing_sends_the_pin_for_the_phone_that_asked(self):
        calls = []

        def api(path, body=None):
            calls.append((path, body))
            return {"pairings": [{"id": "ab" * 16, "name": "phone"}]} if body is None else {"status": True}

        with mock.patch.object(self.core, "_sunshine_up", return_value=True), mock.patch.object(self.core, "sunshine_api", side_effect=api):
            self.core.pair_phone(" 1234 ")
            with self.assertRaises(self.core.SuiteError):
                self.core.pair_phone("12a4")
        self.assertEqual(calls[-1], ("/api/pin", {"pairing_id": "ab" * 16, "pin": "1234", "name": "Phone"}))

    def test_the_sunshine_page_starts_sunshine_for_a_while_and_refuses_beside_another(self):
        touch(self.tmp / "share/sunshine/config/web-login.json", '{"username": "htpc", "password": "pw"}')
        with (
            mock.patch.object(self.core, "SUNSHINE_LOGIN", self.tmp / "share/sunshine/config/web-login.json"),
            mock.patch.object(self.core, "other_sunshine", return_value=False),
            mock.patch.object(self.core, "_sunshine_up", side_effect=[False, True]),
            mock.patch.object(self.core, "PAIR_START_WAIT", 1),
            mock.patch.object(self.core.subprocess, "Popen") as popen,
        ):
            self.assertEqual(self.core.open_sunshine_page(), {"username": "htpc", "password": "pw"})
        args = popen.call_args[0][0]
        self.assertEqual(args[:2], ["timeout", f"{self.core.SUNSHINE_PAGE_MINUTES}m"])
        self.assertTrue(args[-1].endswith("sunshine.conf"))
        with mock.patch.object(self.core, "other_sunshine", return_value=True), self.assertRaisesRegex(self.core.SuiteError, "Flatpak"):
            self.core.open_sunshine_page()

    def test_pairing_says_so_when_no_phone_asks(self):
        with (
            mock.patch.object(self.core, "_sunshine_up", return_value=True),
            mock.patch.object(self.core, "sunshine_api", return_value={"pairings": []}),
            mock.patch.object(self.core, "PAIR_ASK_WAIT", 0),
        ):
            with self.assertRaisesRegex(self.core.SuiteError, "no phone asked"):
                self.core.pair_phone("1234")

    def test_an_update_moves_the_old_settings_and_keeps_the_switch_off(self):
        home = self.tmp / "home"
        old = home / ".config/ds-bottom-screen"
        touch(old / "full-panel")
        touch(home / ".local/bin/ds-bottom-screen")
        owned = {str(old / "enabled")}
        settings = self.tmp / "config/phone-screen"
        with (
            mock.patch.object(self.core, "HOME", home),
            mock.patch.object(self.core, "OLD_PHONE_SETTINGS", old),
            mock.patch.object(self.core, "PHONE_SETTINGS", settings),
            mock.patch.object(self.core, "PHONE_OFF", settings / "off"),
            mock.patch.object(self.core, "FULL_PANEL", settings / "full-panel"),
            mock.patch.object(self.core, "_owned", return_value=owned),
            mock.patch.object(self.core, "_save_owned") as save,
        ):
            self.core.move_phone_settings()
        # The switch file was gone with the part on, so the phone was turned off for games
        self.assertTrue((settings / "off").exists())
        self.assertTrue((settings / "full-panel").exists())
        self.assertFalse((old / "full-panel").exists())
        save.assert_called_once_with(set())

    def test_an_update_takes_away_the_vnc_setup(self):
        home = self.tmp / "home"
        old = tuple(home / p.relative_to(self.core.HOME) for p in self.core.OLD_VNC_FILES)
        for p in old:
            touch(p)
        mine = home / ".local/bin/ds-phone-adb"
        touch(self.tmp / "share/vnc-box-created")
        calls = []
        with (
            mock.patch.object(self.core, "OLD_VNC_FILES", old),
            mock.patch.object(self.core, "_owned", return_value={str(p) for p in old if p != mine}),
            mock.patch.object(self.core, "_save_owned"),
            mock.patch.object(self.core.shutil, "which", return_value="/usr/bin/distrobox"),
            mock.patch.object(self.core, "run", side_effect=lambda cmd, *a, **k: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", "")),
        ):
            self.core.retire_vnc()
        # The owner's own file of the same name stays
        self.assertEqual([p for p in old if p.exists()], [mine])
        self.assertIn(["systemctl", "--user", "disable", "--now", "ds-phone-vnc.service"], calls)
        self.assertIn(["distrobox", "rm", "--force", "vnc-box"], calls)
        self.assertFalse((self.tmp / "share/vnc-box-created").exists())


class FlatpakOverrides(unittest.TestCase):
    # A fake flatpak with the apps in each installation, recording every command it runs
    def fake(self, installs):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            scope = cmd[2] if len(cmd) > 2 else ""
            if cmd[1] == "list":
                return mock.Mock(returncode=0, stdout="\n".join(sorted(installs.get(scope, ()))))
            if cmd[1] == "install":
                installs.setdefault(scope, set()).add(cmd[-1])
            if cmd[1] == "uninstall":
                installs.get(scope, set()).discard(cmd[-1])
            return mock.Mock(returncode=0, stdout="")

        return run, calls

    def patched(self, tmp, run, conf=True):
        import suite_core

        touch(tmp / "htpc-suite.conf")
        return (
            mock.patch.object(suite_core, "LEDGER", tmp / "ledger.json"),
            mock.patch.object(suite_core, "FLATPAK_ACCESS", tmp / "access"),
            mock.patch.object(suite_core, "FLATPAK_LOCK", tmp / "flatpak.lock"),
            mock.patch.object(suite_core, "SUITE_FLATPAK_CONF", tmp / ("htpc-suite.conf" if conf else "none.conf")),
            mock.patch.object(suite_core.shutil, "which", return_value="flatpak"),
            mock.patch.object(suite_core, "run", side_effect=run),
            mock.patch.object(
                suite_core, "installed_flatpaks", side_effect=lambda scope=None: set(run(["flatpak", "list", scope or ""]).stdout.split())
            ),
            mock.patch.object(suite_core, "check", side_effect=lambda cmd, what, **kw: run(cmd)),
            mock.patch.object(suite_core, "elevate"),
        )

    @unittest.skipIf(sys.platform == "win32", "The emulators are flatpaks only on Linux")
    def test_an_older_suites_user_copy_is_replaced_by_the_suites_own(self):
        import suite_core

        tmp = Path(tempfile.mkdtemp())
        touch(tmp / "ledger.json", json.dumps({"before": {"pcsx2": False, "cemu": True}}))
        installs = {"--user": {"net.pcsx2.PCSX2", "info.cemu.Cemu"}}
        run, calls = self.fake(installs)
        pcsx2, cemu = suite_core.BY_KEY["pcsx2"], suite_core.BY_KEY["cemu"]
        with contextlib.ExitStack() as stack:
            for p in self.patched(tmp, run):
                stack.enter_context(p)
            self.assertEqual(suite_core.Flatpak.states([pcsx2, cemu]), {"pcsx2": True, "cemu": False})
            self.assertEqual(suite_core.Flatpak.outdated([pcsx2, cemu]), {"pcsx2"})
            suite_core.Flatpak.update(pcsx2)
            self.assertEqual(installs[suite_core.SUITE_FLATPAK], {"net.pcsx2.PCSX2"})
            # The Cemu the owner had before the suite stays theirs
            self.assertEqual(installs["--user"], {"info.cemu.Cemu"})
            self.assertIn(["flatpak", "override", "--user", "--reset", "net.pcsx2.PCSX2"], calls)
            self.assertEqual((tmp / "access/net.pcsx2.PCSX2").read_text().splitlines(), list(pcsx2.spec.overrides))
            self.assertEqual(suite_core.Flatpak.outdated([pcsx2]), set())
            self.assertFalse(any(c[:2] == ["flatpak", "override"] and "--reset" not in c for c in calls))

    @unittest.skipIf(sys.platform == "win32", "The emulators are flatpaks only on Linux")
    def test_a_copy_the_owner_installs_later_is_never_touched(self):
        import suite_core

        tmp = Path(tempfile.mkdtemp())
        installs = {}
        run, calls = self.fake(installs)
        pcsx2 = suite_core.BY_KEY["pcsx2"]
        with contextlib.ExitStack() as stack:
            for p in self.patched(tmp, run, conf=False):
                stack.enter_context(p)
            suite_core.set_state(pcsx2, True)
            installs["--user"] = {"net.pcsx2.PCSX2"}
            suite_core.Flatpak.update(pcsx2)
            self.assertIsNone(suite_core.existing_change(pcsx2, "disable"))
            suite_core.set_state(pcsx2, False)
            elevate = suite_core.elevate
        self.assertEqual(installs, {suite_core.SUITE_FLATPAK: set(), "--user": {"net.pcsx2.PCSX2"}})
        self.assertFalse(any("--user" in c for c in calls if c[1] in ("install", "uninstall", "override")))
        # The installation is made for the first program and goes with the last
        self.assertEqual(elevate.call_args_list[0], mock.call(["enable", "flatpak-installation"]))

    @unittest.skipIf(sys.platform == "win32", "The emulators are flatpaks only on Linux")
    def test_turning_on_azahar_brings_the_patched_build(self):
        import suite_core

        tmp = Path(tempfile.mkdtemp())
        touch(tmp / "pins", "azahar 1.0-htpc1\n")
        installs = {suite_core.SUITE_FLATPAK: {suite_core.AZAHAR_APP}}
        fake, _ = self.fake(installs)
        run = lambda cmd, **kw: mock.Mock(returncode=1) if cmd[1] == "info" else fake(cmd, **kw)  # noqa: E731
        fetched = []
        with contextlib.ExitStack() as stack:
            for p in self.patched(tmp, run):
                stack.enter_context(p)
            stack.enter_context(mock.patch.object(suite_core, "RELEASE_PINS", tmp / "pins"))
            stack.enter_context(mock.patch.object(suite_core, "AZAHAR_INSTALLED", tmp / "azahar-release"))
            stack.enter_context(mock.patch.object(suite_core, "download", side_effect=lambda url, dest: fetched.append(url)))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            suite_core.elevate.side_effect = suite_core.SuiteError("not signed")
            suite_core.Flatpak.enable(suite_core.BY_KEY["azahar"], {})
            self.assertFalse((tmp / "azahar-release").exists())
            suite_core.elevate.side_effect = None
            suite_core.Flatpak.enable(suite_core.BY_KEY["azahar"], {})
            self.assertEqual(suite_core.elevate.call_args.args[0][0], "flatpak-bundle")
        self.assertEqual((tmp / "azahar-release").read_text(), "1.0-htpc1\n")
        self.assertTrue(all("/1.0-htpc1/azahar-htpc.flatpak" in url for url in fetched))

    @unittest.skipIf(sys.platform == "win32", "The root helper is Linux only")
    def test_the_helper_waits_for_another_package_install(self):
        text = (HERE.parents[1] / "linux/suite/htpc-suite-helper").read_text()
        code = "when_packages_free() {" + text.split("when_packages_free() {", 1)[1].split("\n}\n", 1)[0] + "\n}\n"
        tmp = Path(tempfile.mkdtemp())
        busy = """n=$(cat "$1"); echo $((n+1)) > "$1"; [ $n -ge 2 ] && exit 0; echo "can't create transaction lock on .rpm.lock" >&2; exit 1"""
        touch(tmp / "dnf", busy)
        for wait, tries, rc in ((60, 3, 0), (0, 1, 1)):
            (tmp / "n").write_text("0")
            script = f"set -euo pipefail\nPACKAGE_WAIT={wait}\nsleep() {{ :; }}\n{code}\nwhen_packages_free sh {tmp}/dnf {tmp}/n"
            out = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
            self.assertEqual((out.returncode, int((tmp / "n").read_text())), (rc, tries), out.stderr)
        self.assertIn("another program is still installing", out.stderr)

    @unittest.skipIf(sys.platform == "win32", "The root helper is Linux only")
    def test_the_helper_turns_tailscale_on_and_remembers_only_its_own_change(self):
        text = (HERE.parents[1] / "linux/suite/htpc-suite-helper").read_text()
        code = "".join(
            f"{name}() {{" + text.split(f"\n{name}() {{", 1)[1].split("\n}\n", 1)[0] + "\n}\n" for name in ("disown_path", "tailscale_startup")
        )
        code += "".join(line + "\n" for line in text.splitlines() if line.startswith(("owned() {", "own() {")))
        fake = """systemctl() {
            case "$1" in
                cat) [ "$HAS" = 1 ] ;;
                is-enabled) [ "$WAS" = 1 ] ;;
                *) echo "$*" ;;
            esac
        }"""
        owned = Path(tempfile.mkdtemp()) / "owned"

        def helper(action, has=1, was=0):
            script = f"set -euo pipefail\nOWNED={owned}\nHAS={has}\nWAS={was}\n{fake}\n{code}\ntailscale_startup {action}"
            return subprocess.run(["bash", "-c", script], capture_output=True, text=True)

        out = helper("enable", has=0)
        self.assertEqual((out.returncode, out.stdout, owned.exists()), (1, "", False))
        self.assertIn("isn't installed", out.stderr)
        self.assertEqual(helper("enable", was=1).stdout, "enable --now tailscaled.service\n")
        self.assertFalse(owned.exists())
        self.assertEqual(helper("enable").returncode, 0)
        self.assertEqual(owned.read_text(), "tailscaled.service\n")
        self.assertEqual(helper("disable", was=1).stdout, "disable tailscaled.service\n")
        self.assertEqual(owned.read_text(), "")

    @unittest.skipIf(sys.platform == "win32", "Tailscale at startup is Linux only")
    def test_everything_leaves_out_tailscale_where_it_is_not_installed(self):
        import suite_core

        for found, want in ((None, False), ("/usr/bin/tailscale", True)):
            with mock.patch.object(suite_core.shutil, "which", return_value=found):
                self.assertEqual("tailscale-startup" in suite_core.every_part(), want)

    @unittest.skipIf(sys.platform == "win32", "The emulators are flatpaks only on Linux")
    def test_changes_to_the_suites_installation_take_turns(self):
        import suite_core

        tmp = Path(tempfile.mkdtemp())
        fake, _ = self.fake({suite_core.SUITE_FLATPAK: {"info.cemu.Cemu"}})
        busy, most, guard = 0, 0, threading.Lock()

        def run(cmd, **kw):
            nonlocal busy, most
            if cmd[1] not in ("install", "update", "uninstall"):
                return fake(cmd, **kw)
            with guard:
                busy += 1
                most = max(most, busy)
            time.sleep(0.05)
            with guard:
                busy -= 1
            return fake(cmd, **kw)

        jobs = [(suite_core.Flatpak.install, (app, app, suite_core.SUITE_FLATPAK)) for app in ("org.a.A", "org.b.B", "org.c.C")]
        jobs.append((suite_core.change_suite_flatpak, ("uninstall", "info.cemu.Cemu", "uninstalling Cemu")))
        with contextlib.ExitStack() as stack:
            for p in self.patched(tmp, run):
                stack.enter_context(p)
            threads = [threading.Thread(target=work, args=args) for work, args in jobs]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(suite_core.installed_flatpaks(suite_core.SUITE_FLATPAK), {"org.a.A", "org.b.B", "org.c.C"})
        self.assertEqual(most, 1)

    @unittest.skipIf(sys.platform == "win32", "The emulators are flatpaks only on Linux")
    def test_uninstalling_azahar_names_its_plain_and_patched_copy(self):
        import suite_core

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        app, removed = suite_core.AZAHAR_APP, []

        def run(cmd, **kw):
            if cmd[1] == "list":
                return mock.Mock(returncode=0, stdout=f"{app}\tmaster\n{app}\tstable\ninfo.cemu.Cemu\tstable\n")
            removed.append(cmd[cmd.index("--noninteractive") + 1 :])
            return mock.Mock(returncode=0, stdout="", stderr="")

        with mock.patch.object(suite_core, "run", side_effect=run), mock.patch.object(suite_core, "FLATPAK_LOCK", tmp / "flatpak.lock"):
            suite_core.change_suite_flatpak("uninstall", app, "uninstalling Azahar")
            suite_core.change_suite_flatpak("uninstall", "org.a.A", "uninstalling A")
        self.assertEqual(removed, [[f"{app}//master", f"{app}//stable"], ["org.a.A"]])

    @unittest.skipIf(sys.platform == "win32", "The emulators are flatpaks only on Linux")
    def test_a_program_waiting_for_its_turn_says_so_on_its_button(self):
        import fcntl

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import suite_core as core
        import suite_gui as gui

        app = gui.QApplication.instance() or gui.QApplication([])
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        cli = tmp / "cli.py"
        cli.write_text(
            f"import sys, time; sys.path.insert(0, {str(Path(core.__file__).parent)!r})\n"
            f"import suite_core as core; core.FLATPAK_LOCK = core.Path({str(tmp / 'flatpak.lock')!r})\n"
            "with core.flatpak_turn():\n    time.sleep(0.5)\nprint('The program is ready')\n"
        )

        class Window(gui.QWidget):
            toggle, follow, done, show_state = gui.Window.toggle, gui.Window.follow, gui.Window.done, gui.Window.show_state
            all_output = staticmethod(gui.Window.all_output)
            refresh = mock.Mock()

        c = next(c for c in core.COMPONENTS if c.key == "cemu")
        for enable, waiting, doing, after in (
            (True, "Waiting to install...", "Installing...", "Installed"),
            (False, "Waiting to uninstall...", "Uninstalling...", "Install"),
        ):
            window = Window()
            window.busy, window.behind, window.tray_actions, window.states = {}, set(), {}, {c.key: not enable}
            window.show_status = mock.Mock()
            row = gui.ProgramRow(c, None)
            window.rows = {c.key: row}
            seen = []

            def see(done, app=app, row=row, seen=seen):
                end = time.monotonic() + 20
                while not done() and time.monotonic() < end:
                    app.processEvents()
                    if not seen or seen[-1] != row.button.text():
                        seen.append(row.button.text())
                    time.sleep(0.01)

            with (
                open(tmp / "flatpak.lock", "w") as lock,
                mock.patch.object(gui, "CLI", str(cli)),
                mock.patch.object(core, "existing_change", return_value=None),
                mock.patch.object(core, "needed_first", return_value=None),
                mock.patch.object(gui, "confirm", return_value=True),
            ):
                fcntl.flock(lock, fcntl.LOCK_EX)
                window.toggle(c, enable, {})
                see(lambda row=row, waiting=waiting: row.button.text() == waiting)
                self.assertFalse(row.button.isEnabled())
                fcntl.flock(lock, fcntl.LOCK_UN)
                see(lambda window=window: not window.busy)
            seen.append(row.button.text())
            self.assertEqual([t for i, t in enumerate(seen) if i == 0 or t != seen[i - 1]], [doing, waiting, doing, after])
            window.show_status.assert_called_with("The program is ready")
            row.deleteLater()
            window.deleteLater()
        app.sendPostedEvents(None, gui.QEvent.Type.DeferredDelete)

    @unittest.skipIf(sys.platform == "win32", "htpc-emu is Linux only")
    def test_htpc_emu_starts_the_suites_copy_with_its_access(self):
        tmp = Path(tempfile.mkdtemp())
        bin_dir = tmp / "bin"
        touch(bin_dir / "flatpak", '#!/bin/sh\n[ "$1" = info ] && exit 0\necho "$@"\n')
        (bin_dir / "flatpak").chmod(0o755)
        touch(tmp / ".local/share/htpc-suite/flatpak-access/net.pcsx2.PCSX2", "--filesystem=~/Emulation\n--socket=x11\n")
        emu = Path(__file__).resolve().parents[3] / "linux/bin/htpc-emu"
        env = {"HOME": str(tmp), "PATH": f"{bin_dir}:/usr/bin:/bin"}
        out = subprocess.run(["bash", str(emu), "--env=a=1", "net.pcsx2.PCSX2", "-batch"], capture_output=True, text=True, env=env)
        self.assertEqual(
            out.stdout.split(),
            ["run", "--installation=htpc-suite", "--filesystem=~/Emulation", "--socket=x11", "--env=a=1", "net.pcsx2.PCSX2", "-batch"],
        )
        out = subprocess.run(["bash", str(emu), "info.cemu.Cemu"], capture_output=True, text=True, env=env)
        self.assertEqual(out.stdout.split(), ["run", "info.cemu.Cemu"])
        # With the suite's settings profile the emulator's config folder moves to it inside the sandbox
        touch(bin_dir / "flatpak", '#!/bin/sh\n[ "$1" = info ] && { echo command=pcsx2-qt; exit 0; }\nfor a in "$@"; do echo "$a"; done\n')
        (tmp / ".var/app/net.pcsx2.PCSX2/htpc/config").mkdir(parents=True)
        out = subprocess.run(["bash", str(emu), "--env=a=1", "net.pcsx2.PCSX2", "-batch"], capture_output=True, text=True, env=env)
        argv = out.stdout.splitlines()
        self.assertEqual(
            argv[:7], ["run", "--installation=htpc-suite", "--filesystem=~/Emulation", "--socket=x11", "--env=a=1", "--command=sh", "net.pcsx2.PCSX2"]
        )
        self.assertIn("XDG_CONFIG_HOME", argv[8])
        self.assertEqual(argv[9:], ["sh", "pcsx2-qt", "-batch"])

    @unittest.skipIf(sys.platform == "win32", "htpc-emu is Linux only")
    def test_htpc_emu_names_the_branch_of_the_suites_copy(self):
        tmp = Path(tempfile.mkdtemp())
        bin_dir = tmp / "bin"
        stub = '#!/bin/sh\ncase "$1" in\n  list) printf "%b" "$BRANCHES"; exit 0 ;;\n  info) exit 0 ;;\nesac\necho "$@"\n'
        touch(bin_dir / "flatpak", stub)
        (bin_dir / "flatpak").chmod(0o755)
        touch(tmp / ".local/share/htpc-suite/flatpak-access/org.azahar_emu.Azahar", "--socket=x11\n")
        emu = Path(__file__).resolve().parents[3] / "linux/bin/htpc-emu"
        for listed, branch in (
            ("org.azahar_emu.Azahar\\tstable\\n", "stable"),
            ("org.azahar_emu.Azahar\\tmaster\\norg.azahar_emu.Azahar\\tstable\\n", "master"),
        ):
            env = {"HOME": str(tmp), "PATH": f"{bin_dir}:/usr/bin:/bin", "BRANCHES": listed}
            out = subprocess.run(["bash", str(emu), "org.azahar_emu.Azahar"], capture_output=True, text=True, env=env)
            self.assertEqual(out.stdout.split(), ["run", "--installation=htpc-suite", f"--branch={branch}", "--socket=x11", "org.azahar_emu.Azahar"])

    @unittest.skipIf(sys.platform == "win32", "htpc-emu is Linux only")
    def test_htpc_emu_runs_the_owners_copy_on_the_suites_profile(self):
        tmp = Path(tempfile.mkdtemp())
        bin_dir = tmp / "bin"
        stub = (
            '#!/bin/sh\ncase "$1" in\n'
            '  list) printf "org.azahar_emu.Azahar\\tstable\\tuser\\norg.azahar_emu.Azahar\\tmaster\\tuser\\n"; exit 0 ;;\n'
            '  info) [ "$2" = --installation=htpc-suite ] && exit 1; echo command=azahar-launcher; exit 0 ;;\n'
            'esac\nfor a in "$@"; do echo "$a"; done\n'
        )
        touch(bin_dir / "flatpak", stub)
        (bin_dir / "flatpak").chmod(0o755)
        (tmp / ".var/app/org.azahar_emu.Azahar/htpc/config").mkdir(parents=True)
        emu = Path(__file__).resolve().parents[3] / "linux/bin/htpc-emu"
        env = {"HOME": str(tmp), "PATH": f"{bin_dir}:/usr/bin:/bin"}
        argv = subprocess.run(["bash", str(emu), "org.azahar_emu.Azahar", "game.3ds"], capture_output=True, text=True, env=env).stdout.splitlines()
        self.assertEqual(argv[:5], ["run", "--user", "--branch=master", "--command=sh", "org.azahar_emu.Azahar"])
        self.assertIn("XDG_CONFIG_HOME", argv[6])
        self.assertEqual(argv[7:], ["sh", "azahar-launcher", "game.3ds"])

    def test_a_shortcut_for_the_suites_copy_falls_back_to_the_owners(self):
        import steam_games

        options = '"run" "--installation=htpc-suite" "--branch=stable" "fun.dragonfly.switchfin"'
        manifest = {
            "app": [
                {"title": "Switchfin", "appid": 1, steam_games.PLATFORM: {"exe": "flatpak", "options": options, "flatpak": "fun.dragonfly.switchfin"}}
            ],
            "systems": {},
            "game": [],
        }
        seen = []

        def shortcut(entry, spec, values, category):
            seen.append(spec["options"])
            return {"fields": {"LaunchOptions": spec["options"]}}

        for own, expected in ((set(), '"run" "--branch=stable" "fun.dragonfly.switchfin"'), ({"fun.dragonfly.switchfin"}, options)):
            with (
                mock.patch.object(steam_games, "template_values", return_value={}),
                mock.patch.object(steam_games, "shortcut", shortcut),
                mock.patch.object(
                    steam_games, "installed_flatpaks", side_effect=lambda scope=None, strict=False: own if scope else {"fun.dragonfly.switchfin"}
                ),
                mock.patch.object(steam_games, "OWN_CONF", Path(__file__)),
            ):
                steam_games.wanted(manifest)
            self.assertEqual(seen[-1], expected)

    @unittest.skipIf(sys.platform == "win32", "htpc-emu is Linux only")
    def test_htpc_emu_outlives_the_game_so_the_couch_cleanup_runs(self):
        tmp = Path(tempfile.mkdtemp())
        bin_dir = tmp / "bin"
        touch(bin_dir / "flatpak", '#!/bin/sh\n[ "$1" = info ] && { echo command=melonDS; exit 0; }\nexit 7\n')
        (bin_dir / "flatpak").chmod(0o755)
        touch(tmp / ".local/bin/htpc-couch.sh", "trap 'touch \"$HOME/cleaned\"' EXIT\n")
        emu = Path(__file__).resolve().parents[3] / "linux/bin/htpc-emu"
        env = {"HOME": str(tmp), "PATH": f"{bin_dir}:/usr/bin:/bin"}
        access = tmp / ".local/share/htpc-suite/flatpak-access/net.kuribo64.melonDS"
        profile = tmp / ".var/app/net.kuribo64.melonDS/htpc/config"
        for prepare in (lambda: None, lambda: touch(access, "--socket=x11\n"), lambda: profile.mkdir(parents=True)):
            prepare()
            (tmp / "cleaned").unlink(missing_ok=True)
            out = subprocess.run(["bash", str(emu), "net.kuribo64.melonDS"], capture_output=True, text=True, env=env)
            self.assertEqual(out.returncode, 7)
            self.assertTrue((tmp / "cleaned").exists())

    def test_motion_server_with_a_wrong_checksum_is_not_kept(self):
        import suite_core

        tmp = Path(tempfile.mkdtemp())
        release = {
            "assets": [
                {"name": "evdevhook2-v1-x86_64.AppImage", "browser_download_url": "app"},
                {"name": "evdevhook2-v1-x86_64.AppImage.sha256", "browser_download_url": "sum"},
            ]
        }

        def fake_download(url, dest, mode=None):
            touch(Path(dest), "program" if url == "app" else "0" * 64 + "  evdevhook2-v1-x86_64.AppImage\n")

        with (
            mock.patch.object(suite_core, "SHARE", tmp),
            mock.patch.object(suite_core, "MOTION_SERVER", tmp / "evdevhook2.AppImage"),
            mock.patch.object(suite_core, "fetch_json", return_value=release),
            mock.patch.object(suite_core, "download", side_effect=fake_download),
        ):
            with self.assertRaises(suite_core.SuiteError):
                suite_core.fetch_motion_server()
            self.assertFalse((tmp / "evdevhook2.AppImage").exists())

    def test_flatpak_steam_is_behind_until_native_steam_replaces_it(self):
        import suite_core

        steam = suite_core.BY_KEY["steam"]
        with mock.patch.object(suite_core.shutil, "which", return_value=None):
            with mock.patch.object(suite_core, "installed_flatpaks", return_value={"com.valvesoftware.Steam"}):
                self.assertEqual(suite_core.Steam.outdated([steam]), {"steam"})
            with mock.patch.object(suite_core, "installed_flatpaks", return_value=set()):
                self.assertEqual(suite_core.Steam.outdated([steam]), set())
        with (
            mock.patch.object(suite_core.shutil, "which", return_value="/usr/bin/rpm-ostree"),
            mock.patch.object(suite_core, "installed_flatpaks", return_value={"com.valvesoftware.Steam"}),
        ):
            self.assertEqual(suite_core.Steam.outdated([steam]), set())

    @unittest.skipIf(sys.platform == "win32", "Steam is a winget program on Windows, never a flatpak")
    def test_changes_to_programs_from_before_the_suite_are_described(self):
        import suite_core

        tmp = Path(tempfile.mkdtemp())
        pcsx2, steam = suite_core.BY_KEY["pcsx2"], suite_core.BY_KEY["steam"]
        with mock.patch.object(suite_core, "LEDGER", tmp / "ledger.json"):
            # The suite only ever removes its own Flatpak copy on Linux
            if sys.platform == "win32":
                self.assertIn("installed before HTPC Suite", suite_core.existing_change(pcsx2, "disable"))
            for key in ("rom-share", "rom-links", "steam-games", "rom-stream"):
                self.assertTrue(suite_core.existing_change(suite_core.BY_KEY[key], "disable"))
                self.assertIsNone(suite_core.existing_change(suite_core.BY_KEY[key], "enable"))
            suite_core.remember(pcsx2, False)
            self.assertIsNone(suite_core.existing_change(pcsx2, "disable"))
            with mock.patch.object(suite_core.Steam, "outdated", return_value={"steam"}):
                self.assertIn("Flatpak", suite_core.existing_change(steam, "update"))

    @unittest.skipIf(sys.platform == "win32", "Steam is a winget program on Windows, never a flatpak")
    def test_unconfirmed_updates_skip_programs_from_before_the_suite(self):
        import suite_core

        steam = suite_core.BY_KEY["steam"]
        with (
            mock.patch.object(suite_core, "kinds_outdated", return_value={"steam"}),
            mock.patch.object(suite_core, "needs_outdated", return_value=set()),
            mock.patch.object(suite_core, "existing_change", return_value="changes Steam"),
            mock.patch.object(suite_core, "repoint_steam", return_value=[]),
            mock.patch.object(suite_core.Steam, "update") as update,
        ):
            suite_core.update()
            update.assert_not_called()
            suite_core.update(confirmed=True)
            update.assert_called_once_with(steam)

    @unittest.skipIf(sys.platform == "win32", "Steam is a winget program on Windows, never a flatpak")
    def test_replacing_flatpak_steam_moves_its_folder_and_fixes_the_autostart(self):
        import suite_core

        tmp = Path(tempfile.mkdtemp())
        flatpak_root = tmp / ".var/app/com.valvesoftware.Steam/.local/share/Steam"
        touch(flatpak_root / "userdata/1/config/localconfig.vdf", "x")
        old_icon = tmp / ".var/app/com.valvesoftware.Steam/data/Steam/userdata/1/config/grid/7_icon.png"
        (flatpak_root / "userdata/1/config/shortcuts.vdf").write_bytes(b"\x01icon\x00" + str(old_icon).encode() + b"\x00\x08")
        touch(tmp / "files/steam-autostart/steam.desktop", "Exec=flatpak run com.valvesoftware.Steam steam://open/bigpicture\n")
        closed = mock.MagicMock()
        with (
            mock.patch.object(suite_core, "HOME", tmp),
            mock.patch.object(suite_core, "FILES", tmp / "files"),
            mock.patch.object(suite_core, "FLATPAK_STEAM_ROOT", flatpak_root),
            mock.patch.object(suite_core, "FLATPAK_STEAM_APP", tmp / ".var/app/com.valvesoftware.Steam"),
            mock.patch.object(suite_core, "elevate") as elevate,
            mock.patch.object(suite_core, "installed_flatpaks", return_value=set()),
            mock.patch.object(suite_core.shutil, "which", return_value="/usr/bin/steam"),
            mock.patch.dict(sys.modules, {"steam_games": mock.Mock(SteamClosed=closed)}),
        ):
            suite_core.Steam.update(suite_core.BY_KEY["steam"])
        elevate.assert_called_once_with(["enable", "steam"])
        closed.return_value.__enter__.assert_called_once()
        self.assertTrue((tmp / ".local/share/Steam/userdata/1/config/localconfig.vdf").exists())
        self.assertFalse(flatpak_root.exists())
        self.assertEqual(
            (tmp / ".local/share/Steam/userdata/1/config/shortcuts.vdf").read_bytes(),
            b"\x01icon\x00" + str(tmp / ".local/share/Steam/userdata/1/config/grid/7_icon.png").encode() + b"\x00\x08",
        )
        self.assertEqual((tmp / "files/steam-autostart/steam.desktop").read_text(), "Exec=/usr/bin/steam steam://open/bigpicture\n")

    @unittest.skipIf(sys.platform == "win32", "distribution packages are Linux only")
    def test_switching_on_installs_missing_tools(self):
        import suite_core

        phone = suite_core.BY_KEY["phone-screen"]
        with (
            mock.patch.object(suite_core.shutil, "which", side_effect=lambda cmd, path=None: None if cmd == "xdotool" else cmd),
            mock.patch.object(suite_core, "elevate") as elevate,
        ):
            suite_core.install_needs(phone)
            self.assertEqual(suite_core.missing_tools(phone), ["xdotool"])
        elevate.assert_called_once_with(["packages", "xdotool"])

    @unittest.skipIf(sys.platform == "win32", "distribution packages are Linux only")
    def test_part_that_is_on_without_its_tools_is_behind(self):
        import suite_core

        phone = suite_core.BY_KEY["phone-screen"]
        with (
            mock.patch.object(suite_core.shutil, "which", return_value=None),
            mock.patch.object(suite_core, "all_states", return_value={phone.key: True}),
        ):
            self.assertEqual(suite_core.needs_outdated([phone]), {phone.key})


@unittest.skipIf(sys.platform == "win32", "KWin is Linux only")
class WindowRules(unittest.TestCase):
    def test_merge_and_take_back(self):
        import suite_core

        tmp = Path(tempfile.mkdtemp())
        c = suite_core.BY_KEY["window-rules"]
        staged = tmp / "files" / c.key / c.spec.asset
        staged.parent.mkdir(parents=True)
        staged.write_text((HERE.parent.parent / "linux/kwin/htpc-window-rules.kwinrules").read_text())
        rc = tmp / "home/.config/kwinrulesrc"
        rc.parent.mkdir(parents=True)
        rc.write_text("[General]\ncount=2\nrules=mine,cemu-tv\n\n[mine]\nDescription=Mine\nwmclass=foo\n\n[cemu-tv]\nDescription=old\n")
        with (
            mock.patch.object(suite_core, "FILES", tmp / "files"),
            mock.patch.object(suite_core, "HOME", tmp / "home"),
            mock.patch.object(suite_core, "SETTINGS_BASE", tmp / "base"),
            mock.patch.object(suite_core, "run", return_value=mock.Mock(returncode=0, stdout="")),
        ):
            kind = suite_core.KwinRules
            self.assertFalse(kind.state(c))
            kind.enable(c, {})
            self.assertTrue(kind.state(c))
            self.assertTrue(Path(f"{rc}{suite_core.BACKUP}").exists())
            cp = kind._load(rc)
            self.assertEqual(
                kind._rules(cp),
                ["melonds-bottom-screen", "azahar-bottom-screen", "azahar-tv", "melonds-fullscreen", "cemu-gamepad-screen", "cemu-tv", "mine"],
            )
            self.assertEqual(cp["cemu-gamepad-screen"]["wmclass"], "(?i)Cemu")
            self.assertEqual(cp["General"]["count"], "7")
            kind.disable(c)
            cp = kind._load(rc)
            self.assertEqual(kind._rules(cp), ["mine"])
            self.assertEqual(cp["mine"]["Description"], "Mine")
            self.assertFalse(cp.has_section("cemu-tv"))
            self.assertFalse(Path(f"{rc}{suite_core.BACKUP}").exists())

    def test_a_newer_suite_changes_only_rules_left_as_they_were(self):
        import suite_core

        tmp = Path(tempfile.mkdtemp())
        c = suite_core.BY_KEY["window-rules"]
        staged = tmp / "files" / c.key / c.spec.asset
        old = "[a]\nDescription=A\nwmclass=a\n\n[b]\nDescription=B\nwmclass=b\n\n[gone]\nDescription=Gone\n"
        touch(staged, old)
        rc = tmp / "home/.config/kwinrulesrc"
        touch(rc, "[General]\ncount=1\nrules=mine\n\n[mine]\nDescription=Mine\n")
        with (
            mock.patch.object(suite_core, "FILES", tmp / "files"),
            mock.patch.object(suite_core, "HOME", tmp / "home"),
            mock.patch.object(suite_core, "SETTINGS_BASE", tmp / "base"),
            mock.patch.object(suite_core, "run", return_value=mock.Mock(returncode=0, stdout="")),
        ):
            kind = suite_core.KwinRules
            kind.enable(c, {})
            cp = kind._load(rc)
            cp["b"]["wmclass"] = "changed"
            with open(rc, "w") as f:
                cp.write(f, space_around_delimiters=False)
            staged.write_text("[new]\nDescription=New\n\n[a]\nDescription=A\nwmclass=a2\n\n[b]\nDescription=B\nwmclass=b2\n")
            kind.refresh(c)
            cp = kind._load(rc)
            self.assertEqual(kind._rules(cp), ["new", "a", "b", "mine"])
            self.assertEqual(cp["a"]["wmclass"], "a2")
            self.assertEqual(cp["b"]["wmclass"], "changed")
            self.assertFalse(cp.has_section("gone"))
            self.assertEqual(cp["General"]["count"], "4")
            self.assertEqual((tmp / "base" / c.key / c.spec.asset).read_text(), staged.read_text())

    # KWin 6.8 rewrites the file with Order and no rules or count
    def test_reads_the_order_list_kwin_68_writes(self):
        import suite_core

        tmp = Path(tempfile.mkdtemp())
        c = suite_core.BY_KEY["window-rules"]
        staged = tmp / "files" / c.key / c.spec.asset
        touch(staged, "[a]\nDescription=A\n\n[b]\nDescription=B\n")
        rc = tmp / "home/.config/kwinrulesrc"
        touch(rc, "[General]\nOrder=a,mine,b\n\n[a]\nDescription=A\n\n[b]\nDescription=B\n\n[mine]\nDescription=Mine\n")
        with (
            mock.patch.object(suite_core, "FILES", tmp / "files"),
            mock.patch.object(suite_core, "HOME", tmp / "home"),
            mock.patch.object(suite_core, "SETTINGS_BASE", tmp / "base"),
            mock.patch.object(suite_core, "run", return_value=mock.Mock(returncode=0, stdout="")),
        ):
            kind = suite_core.KwinRules
            self.assertTrue(kind.state(c))
            kind.disable(c)
            cp = kind._load(rc)
            self.assertEqual(cp["General"]["Order"], "mine")
            self.assertEqual(cp["General"]["rules"], "mine")
            kind.enable(c, {})
            self.assertEqual(kind._load(rc)["General"]["Order"], "a,b,mine")


class SettingsMerge(unittest.TestCase):
    def test_ini_takes_new_settings_and_keeps_changed_ones(self):
        import settings_merge

        base = "[Core]\nA = 1\nB = 1\nGone = 1\n\n[Other]\nX = 1\n"
        new = "[Core]\nA = 2\nB = 2\nAdded = 1\n\n[Other]\nX = 1\n\n[Fresh]\nY = 1\n"
        live = "[Core]\nA=1\nB = 5\nGone = 1\nMine = 3\n\n[Other]\nX = 1\n"
        self.assertEqual(
            settings_merge.merge("Dolphin.ini", base, new, live), "[Core]\nA = 2\nB = 5\nMine = 3\nAdded = 1\n\n[Other]\nX = 1\n\n[Fresh]\nY = 1\n"
        )

    def test_xml_takes_new_leaves_and_keeps_changed_ones(self):
        import settings_merge

        base = "<c><a>1</a><b>1</b><e><k>1</k><k>2</k></e></c>"
        new = "<c><a>2</a><b>2</b><e><k>1</k><k>3</k></e><n>1</n></c>"
        live = "<c><a>1</a><b>5</b><e><k>1</k><k>2</k></e><m>x</m></c>"
        merged = settings_merge.merge("settings.xml", base, new, live)
        root = __import__("xml.etree.ElementTree", fromlist=["x"]).fromstring(merged)
        self.assertEqual([root.findtext(t) for t in ("a", "b", "m", "n")], ["2", "5", "x", "1"])
        self.assertEqual([k.text for k in root.find("e")], ["1", "3"])


class ShippedPins(unittest.TestCase):
    def test_art_download_follows_the_shipped_steamgriddb_game(self):
        tmp = Path(tempfile.mkdtemp())
        shipped, local = tmp / "shipped.toml", tmp / "local.toml"
        touch(shipped, '[[app]]\ntitle = "Switchfin"\nappid = 1\nsgdb = 5\nart = { icon = 9 }\n\n[[game]]\ntitle = "Mine"\nappid = 2\n')
        touch(local, '[[app]]\ntitle = "Switchfin"\nappid = 1\nsgdb = 7\n\n[[game]]\ntitle = "Mine"\nappid = 2\nsgdb = 3\n')
        steam_games.follow_shipped(local, shipped)
        m = steam_games.load_manifest(local)
        self.assertEqual([(e["sgdb"], e.get("art")) for e in m["app"]], [(5, {"icon": 9})])
        self.assertEqual(m["game"][0]["sgdb"], 3)
        before = Path(local).read_text()
        steam_games.follow_shipped(local, shipped)
        self.assertEqual(Path(local).read_text(), before)

    def test_shipped_art_goes_in_once_and_wins_over_steamgriddb(self):
        import types

        tmp = Path(tempfile.mkdtemp())
        touch(tmp / "art/mine/tall.png", "first")
        touch(tmp / "grid/77p.jpg", "old")
        account = types.SimpleNamespace(name="1")
        w = {"fields": {"appname": "HTPC Settings"}, "sgdb": 5, "art": {}, "art_files": "mine"}
        record = {}
        with (
            mock.patch.object(steam_games, "ART_FILES", tmp / "art"),
            mock.patch.object(steam_games, "BACKUP", tmp / "backup"),
            mock.patch.object(steam_games, "art_url", side_effect=AssertionError("asked SteamGridDB")) as art_url,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            grid = steam_games.Grid(tmp / "grid")
            steam_games.place_files(account, grid, 77, w, record)
            self.assertEqual((tmp / "grid/77p.png").read_text(), "first")
            self.assertFalse((tmp / "grid/77p.jpg").exists())
            self.assertEqual((tmp / "backup/1/77p.jpg").read_text(), "old")
            placed = dict(record["art"]["1"]["77"]["tall"])
            steam_games.place_files(account, grid, 77, w, record)
            self.assertEqual(record["art"]["1"]["77"]["tall"], placed)
            touch(tmp / "art/mine/tall.png", "second")
            steam_games.place_files(account, grid, 77, w, record)
            self.assertEqual((tmp / "grid/77p.png").read_text(), "second")
            # The kinds it ships never reach SteamGridDB, and nothing looks it up there
            with mock.patch.object(steam_games, "ART", {"tall": steam_games.ART["tall"]}):
                steam_games.place_art(account, grid, 77, w, record, "key")
            art_url.assert_not_called()
            with mock.patch.object(steam_games, "sgdb_search") as search, mock.patch.object(steam_games, "pin_games"):
                steam_games.resolve(tmp / "m.toml", "key", {77: dict(w, sgdb=None)})
            search.assert_not_called()


class Vdf(unittest.TestCase):
    def test_round_trip(self):
        data = {"shortcuts": {"0": {"appid": vdf.signed(3000000000), "appname": "Game", "IsHidden": 0, "tags": {"0": "Fav"}}}}
        self.assertEqual(vdf.loads(vdf.dumps(data)), data)

    def test_shortcut_id_sets_the_top_bit(self):
        self.assertGreaterEqual(vdf.shortcut_id('"/bin/true"', "Game"), 0x80000000)


class SteamGames(unittest.TestCase):
    def test_template_matches_what_it_fills(self):
        values = {"launchers": "/l", "home": "/h", "localappdata": ""}
        template = 'vblank_mode=0 %command% -b -e "{rom}"'
        filled = steam_games.fill(template, dict(values, rom="/r/gc/A (USA).iso"))
        match = steam_games.template_regex(template, values).match(filled)
        self.assertEqual(match.group("rom"), "/r/gc/A (USA).iso")

    def test_missing_emulator_flatpak_skips_its_games(self):
        tmp = Path(tempfile.mkdtemp())
        touch(tmp / "gc/A.iso")
        touch(tmp / "nds/B.nds")
        spec = lambda app: {steam_games.PLATFORM: {"exe": "flatpak", "options": f'run {app} "{{rom}}"', "flatpak": app}}
        m = {
            "roms": str(tmp),
            "launchers": "",
            "app": [],
            "systems": {"gc": spec("org.DolphinEmu.dolphin-emu"), "nds": spec("net.kuribo64.melonDS")},
            "game": [{"title": "A", "system": "gc", "rom": "A.iso", "appid": 1}, {"title": "B", "system": "nds", "rom": "B.nds", "appid": 2}],
        }
        with mock.patch.object(steam_games, "installed_flatpaks", return_value={"net.kuribo64.melonDS"}):
            self.assertEqual(list(steam_games.wanted(m)), [steam_games.local_id(2)])

    def test_apps_go_in_their_own_collection_and_keep_their_duplicate_label(self):
        tmp = Path(tempfile.mkdtemp())
        touch(tmp / "gc/A.iso")
        m = {
            "roms": str(tmp),
            "launchers": "",
            "app": [{"title": "Switchfin", "appid": 3, steam_games.PLATFORM: {"exe": "switchfin"}}],
            "systems": {"gc": {steam_games.PLATFORM: {"exe": "dolphin", "options": '"{rom}"'}}},
            "game": [{"title": "A", "system": "gc", "rom": "A.iso", "appid": 1}],
        }
        want = steam_games.wanted(m)
        self.assertEqual(want[steam_games.local_id(1)]["collection"], "GameCube")
        app = want[steam_games.local_id(3)]
        self.assertEqual(app["collection"], steam_games.APPS)
        self.assertEqual(steam_games.label(app), "HTPC Suite")

    def test_missing_windows_program_skips_the_shortcut(self):
        with mock.patch.object(steam_games, "find_exe", return_value=None):
            self.assertIsNone(steam_games.fill('"{exe:Dolphin.exe}"', {}))

    def test_running_program_folder_is_left_whole(self):
        import suite_core

        tmp = Path(tempfile.mkdtemp())
        touch(tmp / "tv/inject.js")
        touch(tmp / "tv/couch-tv.exe")
        with mock.patch.object(Path, "rename", side_effect=PermissionError("in use")):
            with self.assertRaises(suite_core.SuiteError):
                suite_core._remove(tmp / "tv")
        self.assertTrue((tmp / "tv/inject.js").exists())
        suite_core._remove(tmp / "tv")
        self.assertFalse((tmp / "tv").exists())
        self.assertFalse((tmp / "tv.old").exists())

    def test_missing_optional_program_leaves_out_its_options(self):
        with mock.patch.object(steam_games, "find_exe", return_value=None):
            self.assertEqual(steam_games.fill('-Mapper "{exe?:mapper.exe}"', {}), "")
        with mock.patch.object(steam_games, "find_exe", return_value="C:\\A\\mapper.exe"):
            self.assertEqual(steam_games.fill('-Mapper "{exe?:mapper.exe}"', {}), '-Mapper "C:\\A\\mapper.exe"')

    def test_winget_links_are_found_without_path(self):
        tmp = Path(tempfile.mkdtemp())
        touch(tmp / "links/melonDS.exe")
        touch(tmp / "programs/melonDS/melonDS.exe")
        steam_games.find_exe.cache_clear()
        with (
            mock.patch.object(steam_games.shutil, "which", return_value=None),
            mock.patch.object(steam_games, "WINDOWS_DIRS", [str(tmp / "links"), str(tmp / "programs")]),
            # On a PC with the suite's own melonDS installed, that real copy would win over the test's
            mock.patch.object(steam_games, "PROGRAMS", tmp / "no-suite-programs"),
        ):
            found = steam_games.find_exe("melonDS.exe")
        steam_games.find_exe.cache_clear()
        self.assertEqual(Path(found.replace("\\", "/")).parent, tmp / "links")

    def test_clean_title_for_search(self):
        self.assertEqual(steam_games.clean_title("Legend of Zelda, The - Majora's Mask (U) [!]"), "The Legend of Zelda - Majora's Mask")

    def test_moved_program_makes_its_shortcut_stale(self):
        tmp = Path(tempfile.mkdtemp())
        account = tmp / "userdata/123"
        (account / "config").mkdir(parents=True)
        old = {"appid": vdf.signed(2), "appname": "Melee", "exe": '"C:\\Old\\Dolphin.exe"', "StartDir": "C:\\Old", "LaunchOptions": "-b"}
        steam_games.write_shortcuts(account / "config/shortcuts.vdf", {"0": old})
        record = tmp / "record.json"
        record.write_text('{"shortcuts": {"123": {"2": {"how": "added"}}}}')
        moved = {2: {"fields": {"appname": "Melee", "exe": '"C:\\New\\Dolphin.exe"', "StartDir": "C:\\New", "LaunchOptions": "-b"}}}
        with (
            mock.patch.object(steam_games, "RECORD", record),
            mock.patch.object(steam_games, "accounts", return_value=[account]),
            mock.patch.object(steam_games, "load_manifest"),
            mock.patch.object(steam_games, "wanted", return_value=moved),
        ):
            self.assertEqual(steam_games.stale(), ["Melee"])
            steam_games.write_shortcuts(account / "config/shortcuts.vdf", {"0": dict(old, **moved[2]["fields"])})
            self.assertEqual(steam_games.stale(), [])

    def test_nintendo_pad_layout_replaces_emudeck_ones_keeps_your_own_and_comes_back_off(self):
        tmp = Path(tempfile.mkdtemp())
        account = tmp / "userdata/123"
        configs = tmp / "steam/steamapps/common/Steam Controller Configs/123/config"
        touch(
            tmp / "layouts/nintendo-pad/controller_switch_pro.vdf",
            '"controller_mappings"\n{\n\t"title"\t\t"HTPC Suite Nintendo pad by position"\n\t"url"\t\t"autosave://x"\n}\n',
        )
        touch(configs / "kirby/controller_switch_pro.vdf", '"controller_mappings"\n{\n\t"title"\t\t"EmuDeck - Controller Hotkeys"\n}\n')
        touch(configs / "mine/controller_switch_pro.vdf", '"controller_mappings"\n{\n\t"title"\t\t"My layout"\n}\n')
        before = (
            '"controller_config"\n{\n\t"emu game"\n\t{\n\t\t"template"\t\t"emudeck_controller_switch_pro.vdf"\n\t}\n'
            '\t"kirby"\n\t{\n\t\t"autosave"\t\t"1"\n\t}\n\t"mine"\n\t{\n\t\t"autosave"\t\t"1"\n\t}\n}\n'
        )
        touch(configs / "configset_controller_switch_pro.vdf", before)
        game = lambda title: {"fields": {"appname": title}, "nintendo_pad": True}
        want = {1: game("Emu Game"), 2: game("Kirby"), 3: game("Mine"), 4: game("Super Smash Bros. for 3DS"), 5: {"fields": {"appname": "Switchfin"}}}
        record = {}
        layouts = tmp / "layouts"
        with (
            mock.patch.object(steam_games, "LAYOUTS", layouts),
            mock.patch.object(steam_games, "NINTENDO_PAD", layouts / "nintendo-pad/controller_switch_pro.vdf"),
            mock.patch.object(steam_games, "BACKUP", tmp / "backup"),
            mock.patch.object(steam_games, "steam_root", return_value=tmp / "steam"),
        ):
            steam_games.place_nintendo_pads(account, want, record)
            sets = steam_games.text_vdf.loads((configs / "configset_controller_switch_pro.vdf").read_text())["controller_config"]
            for key in ("emu game", "kirby", "super smash bros for 3ds"):
                self.assertEqual(sets[key], {"autosave": "1"})
                placed = (configs / key / "controller_switch_pro.vdf").read_text()
                self.assertIn("HTPC Suite Nintendo pad by position", placed)
                self.assertIn(f'"autosave://{key}/controller_switch_pro.vdf"', placed)
            self.assertIn("My layout", (configs / "mine/controller_switch_pro.vdf").read_text())
            self.assertFalse((configs / "switchfin").exists())
            # A game keeping its own layout is noted, so an update never sees it as missing one
            self.assertEqual(record["nintendo_pads"]["123"]["mine"], {"kept": True})
            with (
                mock.patch.object(steam_games, "RECORD", tmp / "record.json"),
                mock.patch.object(steam_games, "accounts", return_value=[account]),
                mock.patch.object(steam_games, "load_manifest"),
                mock.patch.object(steam_games, "wanted", return_value=want),
            ):
                steam_games.write_json(steam_games.RECORD, record)
                self.assertFalse(steam_games.pads_missing())
            steam_games.place_nintendo_pads(account, want, record)
            steam_games.remove_nintendo_pads(account, record)
            self.assertEqual((configs / "configset_controller_switch_pro.vdf").read_text(), before)
            self.assertIn("EmuDeck", (configs / "kirby/controller_switch_pro.vdf").read_text())
            self.assertFalse((configs / "emu game").exists())
            self.assertFalse((configs / "super smash bros for 3ds").exists())

    def test_steam_stays_open_while_a_game_is_open(self):
        with (
            mock.patch.object(steam_games, "steam_running", return_value=True),
            mock.patch.object(steam_games, "game_running", return_value=True),
            mock.patch.object(steam_games.subprocess, "run") as run,
        ):
            with self.assertRaises(RuntimeError):
                with steam_games.SteamClosed():
                    self.fail("wrote with a game open")
        run.assert_not_called()

    def test_an_open_settings_window_is_named_instead_of_a_game(self):
        import power_saving
        import save_sync

        settings = steam_games.local_id(steam_games.UPDATE_APPID)
        for ids, words in (({settings}, "HTPC Settings is open"), ({settings, 5}, "a game is open")):
            with (
                self.subTest(ids=ids),
                mock.patch.object(steam_games, "steam_running", return_value=True),
                mock.patch.object(steam_games, "game_running", return_value=True),
                mock.patch.object(power_saving, "running_ids", return_value=ids),
                mock.patch.object(save_sync, "emulator_running", return_value=False),
                self.assertRaisesRegex(RuntimeError, words),
            ):
                steam_games.SteamClosed().close()

    def test_linux_and_windows_pcs_write_the_same_layouts_and_keep_each_others(self):
        layout = '"controller_mappings"\n{\n\t"title"\t\t"HTPC Suite Nintendo pad by position"\n\t"url"\t\t"autosave://x"\n}\n'
        game = lambda title: {"fields": {"appname": title}, "nintendo_pad": True}
        made = []
        for titles in (("Kirby", "Animal Crossing"), ("Animal Crossing", "Kirby")):
            tmp = Path(tempfile.mkdtemp())
            account = tmp / "userdata/123"
            configs = tmp / "steam/steamapps/common/Steam Controller Configs/123/config"
            touch(tmp / "layouts/controller_switch_pro.vdf", layout)
            with (
                mock.patch.object(steam_games, "NINTENDO_PAD", tmp / "layouts/controller_switch_pro.vdf"),
                mock.patch.object(steam_games, "steam_root", return_value=tmp / "steam"),
            ):
                want = {i: game(t) for i, t in enumerate(titles)}
                record = {}
                steam_games.place_nintendo_pads(account, want, record)
                made.append({f.relative_to(configs).as_posix(): f.read_bytes() for f in configs.rglob("*.vdf")})
                # A copy Steam Cloud brought from a PC with another path in it stays as it is
                file = configs / "kirby/controller_switch_pro.vdf"
                other = file.read_bytes().replace(b"autosave://kirby/", b"autosave:///home/x/kirby/")
                self.assertNotEqual(other, file.read_bytes())
                file.write_bytes(other)
                steam_games.place_nintendo_pads(account, want, record)
                self.assertEqual(file.read_bytes(), other)
                # A changed layout still replaces it
                touch(tmp / "layouts/controller_switch_pro.vdf", layout.replace("}", '\t"revision"\t\t"2"\n}'))
                steam_games.place_nintendo_pads(account, want, record)
                self.assertIn(b'"revision"', file.read_bytes())
        self.assertEqual(made[0], made[1])
        self.assertEqual(len(made[0]), 3)
        self.assertFalse(any(b"\r" in raw for raw in made[0].values()))

    def test_shipped_layout_is_placed_once_and_taken_back(self):
        tmp = Path(tempfile.mkdtemp())
        account = tmp / "userdata/123"
        configs = tmp / "steam/steamapps/common/Steam Controller Configs/123/config"
        touch(
            tmp / "layouts/couch-tvsh/controller_xboxone.vdf",
            '"controller_mappings"\n{\n\t"url"\t\t"autosave:///home/x/controller_xboxone.vdf"\n}\n',
        )
        touch(configs / "configset_controller_xboxone.vdf", '"controller_config"\n{\n\t"440"\n\t{\n\t\t"autosave"\t\t"1"\n\t}\n}\n')
        record = {}
        with mock.patch.object(steam_games, "LAYOUTS", tmp / "layouts"), mock.patch.object(steam_games, "steam_root", return_value=tmp / "steam"):
            folder = steam_games.layout_folder("couch-tv.sh")
            self.assertEqual(folder, "couch-tvsh")
            steam_games.place_layout(account, folder, record)
            placed = configs / folder / "controller_xboxone.vdf"
            self.assertIn("autosave://", placed.read_text())
            self.assertNotIn("/home/x", placed.read_text())
            configset = (configs / "configset_controller_xboxone.vdf").read_text()
            self.assertIn('"440"', configset)
            self.assertIn(steam_games.configset_entry(folder), configset)
            placed.write_text("changed in Steam")
            steam_games.place_layout(account, folder, record)
            self.assertEqual(placed.read_text(), "changed in Steam")
            self.assertEqual(record["layouts"]["123"], [folder])
            steam_games.remove_layouts(account, record)
            self.assertFalse((configs / folder).exists())
            self.assertEqual(
                (configs / "configset_controller_xboxone.vdf").read_text(), '"controller_config"\n{\n\t"440"\n\t{\n\t\t"autosave"\t\t"1"\n\t}\n}\n'
            )

    def test_games_go_in_console_collections(self):
        import json

        account = Path(tempfile.mkdtemp()) / "123"
        store = account / "config/cloudstorage/cloud-storage-namespace-1.json"
        mine = {
            "key": "user-collections.uc-mine",
            "timestamp": 1,
            "version": "3",
            "conflictResolutionMethod": "custom",
            "strMethodId": "union-collections",
            "value": json.dumps({"id": "uc-mine", "name": "gamecube", "added": [440], "removed": []}),
        }
        touch(store, json.dumps([["user-collections.uc-mine", mine], ["sc-version", {"key": "sc-version", "value": "6"}]]))
        (account / "config/cloudstorage/cloud-storage-namespaces.json").write_text('[[1,"27"],[3,"0"]]')
        want = {3001: {"collection": "Nintendo 3DS"}, 3002: {"collection": "Nintendo 3DS"}, 4001: {"collection": "GameCube"}, 5: {}}

        def collections():
            return {
                k: dict(json.loads(e["value"]), deleted=e.get("is_deleted", False))
                for k, e in json.loads(store.read_text())
                if k.startswith("user-collections.")
            }

        record = {}
        steam_games.place_collections(account, want, record)
        got = collections()
        n3ds = "user-collections." + steam_games.collection_key("Nintendo 3DS")
        self.assertEqual(got[n3ds]["added"], [3001, 3002])
        self.assertEqual(got["user-collections.uc-mine"]["added"], [440, 4001])
        self.assertIn(["sc-version", {"key": "sc-version", "value": "6"}], json.loads(store.read_text()))

        # A game taken out in Steam stays out, and nothing is rewritten when nothing changed
        entries = json.loads(store.read_text())
        for e in entries:
            if e[0] == n3ds:
                e[1]["value"] = json.dumps(dict(json.loads(e[1]["value"]), added=[3001], removed=[3002]))
        store.write_text(json.dumps(entries))
        stamp = store.stat().st_mtime_ns
        steam_games.place_collections(account, want, record)
        self.assertEqual(store.stat().st_mtime_ns, stamp)
        self.assertEqual(collections()[n3ds]["added"], [3001])

        steam_games.place_collections(account, {}, record)
        got = collections()
        self.assertTrue(got[n3ds]["deleted"])
        self.assertEqual(got["user-collections.uc-mine"]["added"], [440])
        self.assertFalse(got["user-collections.uc-mine"]["deleted"])
        self.assertEqual(record["collections"]["123"], {})

    def test_a_collection_steam_cloud_empties_is_found_and_filled_again(self):
        import json

        account = Path(tempfile.mkdtemp()) / "123"
        store = account / "config/cloudstorage/cloud-storage-namespace-1.json"
        touch(store, "[]")
        want = {3001: {"collection": "Nintendo 3DS"}, 3002: {"collection": "Nintendo 3DS"}, 4001: {"collection": "GameCube"}}
        record = {}
        steam_games.place_collections(account, want, record)
        self.assertEqual(steam_games.emptied_collections(account, record), [])
        n3ds = "user-collections." + steam_games.collection_key("Nintendo 3DS")
        gc = "user-collections." + steam_games.collection_key("GameCube")

        def steam_writes(key, **value):
            entries = json.loads(store.read_text())
            for e in entries:
                if e[0] == key:
                    e[1] = {"key": key, "timestamp": 9, "value": json.dumps(dict(json.loads(e[1]["value"]), **value)), "version": "1609"}
            store.write_text(json.dumps(entries))

        steam_writes(n3ds, added=[], removed=[])
        self.assertEqual(steam_games.emptied_collections(account, record), ["Nintendo 3DS"])
        with (
            mock.patch.object(steam_games, "read_json", return_value=record),
            mock.patch.object(steam_games, "accounts", return_value=[account]),
            mock.patch.object(steam_games, "steam_running", return_value=False),
        ):
            self.assertEqual(steam_games.drifted(), [])
            old = time.time() - 2 * steam_games.COLLECTIONS_SETTLE
            os.utime(steam_games.cloud_storage(steam_games.accounts()[0]), (old, old))
            self.assertEqual(steam_games.drifted(), ["123"])
            with mock.patch.object(steam_games, "steam_running", return_value=True):
                self.assertEqual(steam_games.drifted(), [])
        steam_games.place_collections(account, want, record)
        added = {k: json.loads(e["value"])["added"] for k, e in json.loads(store.read_text())}
        self.assertEqual(added[n3ds], [3001, 3002])
        self.assertEqual(steam_games.emptied_collections(account, record), [])

        # A game taken out in Steam and a collection deleted in Steam don't count as lost
        steam_writes(n3ds, added=[3001], removed=[3002])
        entries = json.loads(store.read_text())
        for e in entries:
            if e[0] == gc:
                e[1]["is_deleted"] = True
        store.write_text(json.dumps(entries))
        self.assertEqual(steam_games.emptied_collections(account, record), [])

        # Steam rebuilds the file from the server, which never had them, so they count as lost and Steam uploads the refill
        store.write_text(json.dumps([e for e in json.loads(store.read_text()) if e[0] != n3ds]))
        self.assertEqual(steam_games.emptied_collections(account, record), ["Nintendo 3DS"])
        dirty = store.with_name("cloud-storage-namespace-1.modified.json")
        dirty.write_text('["user-collections.favorite"]')
        steam_games.place_collections(account, want, record)
        self.assertEqual(json.loads(dirty.read_text())[:2], ["user-collections.favorite", n3ds])
        self.assertEqual(steam_games.emptied_collections(account, record), [])

    # One Steam account on a Linux and a Windows PC shares its collections, so a write from either keeps both PCs' games
    def test_collections_hold_each_games_id_on_linux_and_windows(self):
        import json

        account = Path(tempfile.mkdtemp()) / "123"
        store = account / "config/cloudstorage/cloud-storage-namespace-1.json"
        touch(store, "[]")
        games = (2499359185, 2840515135)
        key = "user-collections." + steam_games.collection_key("GameCube")

        def place(windows, record, on=True):
            with mock.patch.object(steam_games, "WINDOWS", windows):
                want = {steam_games.local_id(g): {"collection": "GameCube", "manifest_id": g} for g in games} if on else {}
                steam_games.place_collections(account, want, record)

        def held(field="added"):
            return set(json.loads(dict(json.loads(store.read_text()))[key]["value"])[field])

        windows_ids, linux_ids = set(games), {steam_games.linux_id(g) for g in games}
        for first in (True, False):
            store.write_text("[]")
            one, other = {}, {}
            place(first, one)
            self.assertEqual(held(), windows_ids | linux_ids)
            # Each PC's record of its own games holds only its own ids
            self.assertEqual(set(one["collections"]["123"][key]), windows_ids if first else linux_ids)
            place(not first, other)
            self.assertEqual(held(), windows_ids | linux_ids)
            # The PC that found its games already there takes out only its own
            place(not first, other, on=False)
            self.assertEqual(held(), windows_ids if first else linux_ids)
            # The last PC leaves nothing behind
            place(first, one, on=False)
            self.assertTrue(dict(json.loads(store.read_text()))[key]["is_deleted"])

        # A game taken out on the other PC stays out
        store.write_text("[]")
        record, out = {}, steam_games.linux_id(games[0])
        place(True, record)
        entries = json.loads(store.read_text())
        value = json.loads(entries[0][1]["value"])
        value.update(added=[a for a in value["added"] if a != out], removed=[out])
        entries[0][1]["value"] = json.dumps(value)
        store.write_text(json.dumps(entries))
        place(True, record)
        self.assertNotIn(out, held())
        self.assertEqual(held("removed"), {out})

    # A game that only lost its place in a collection still counts as in Steam
    def test_the_check_counts_games_missing_only_from_their_collection(self):
        import contextlib
        import io

        rows = [("A", "GameCube", "collection"), ("B", "GameCube", ""), ("C", "GameCube", "deleted")]
        shown = io.StringIO()
        with (
            mock.patch.object(steam_games, "results", return_value=rows),
            mock.patch("game_list.problem_lines", return_value=[]),
            contextlib.redirect_stdout(shown),
        ):
            self.assertEqual(steam_games.show_results("m"), 1)
        self.assertIn("2 of 3 in Steam", shown.getvalue())
        self.assertIn("A: it's missing from its Steam collection", shown.getvalue())

    def test_sync_fills_emptied_collections_only_with_steam_closed(self):
        with (
            mock.patch.object(steam_games, "accounts", return_value=[Path("123")]),
            mock.patch.object(steam_games, "add_new_games", return_value=[]),
            mock.patch.object(steam_games, "pending", return_value=[]),
            mock.patch.object(steam_games, "new_accounts", return_value=[]),
            mock.patch.object(steam_games, "unfinished", return_value=[]),
            mock.patch.object(steam_games, "drifted", return_value=["123"]),
            mock.patch.object(steam_games, "apply") as apply,
        ):
            with mock.patch.object(steam_games, "steam_running", return_value=True):
                steam_games.sync("m", scan=False)
            apply.assert_not_called()
            with mock.patch.object(steam_games, "steam_running", return_value=False):
                steam_games.sync("m", scan=False)
            apply.assert_called_once_with("m", art=False)

    @unittest.skipIf(sys.platform == "win32", "Windows keeps the manifest's ids")
    def test_linux_ids_never_match_the_manifest_ids_windows_uses(self):
        ids = [2499359185, 2840515135, 3372764245, 7]
        local = [steam_games.local_id(a) for a in ids]
        self.assertEqual(local, [steam_games.local_id(a) for a in ids])
        self.assertFalse(set(local) & set(ids))
        self.assertTrue(all(a & 0x80000000 for a in local))
        with mock.patch.object(steam_games, "WINDOWS", True):
            self.assertEqual(steam_games.local_id(2499359185), 2499359185)

    # A Windows PC on the same Steam account merges its shortcuts in through Remote Play, and a shared id let its tv
    # answer Play on the laptop, so the suite's Linux shortcuts move to their own ids with everything Steam keeps for them
    @unittest.skipIf(sys.platform == "win32", "Windows keeps the manifest's ids")
    def test_shortcuts_move_to_this_machines_ids_with_their_art_play_time_and_records(self):
        import text_vdf

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        account = tmp / "steam/userdata/111"
        old, other = 2499359185, 3000000001
        new = steam_games.local_id(old)
        grid = account / "config/grid"
        for name in (f"{old}p.png", f"{old}_hero.jpg", f"{old}_icon.png", f"{old}.json", f"{old}1p.png"):
            touch(grid / name, name)
        touch(
            account / "config/localconfig.vdf",
            text_vdf.dumps(
                {"UserLocalConfigStore": {"apps": {str(old): {"UseSteamControllerConfig": "0"}, str(vdf.signed(old)): {"Playtime": "75"}}}}
            ),
        )
        shortcuts = {
            "0": dict(steam_games.new_entry(old, {"category": ""}), appname="couch-tv", LastPlayTime=99, icon=str(grid / f"{old}_icon.png")),
            "1": dict(steam_games.new_entry(other, {"category": ""}), appname="Not the suite's"),
        }
        want = {
            new: {"manifest_id": old, "fields": {"appname": "couch-tv"}},
            steam_games.local_id(other): {"manifest_id": other, "fields": {"appname": "Not the suite's"}},
        }
        record = {
            "shortcuts": {"111": {str(old): {"how": "kept", "before": {}}}},
            "art": {"111": {str(old): {"tall": {"file": f"{old}p.png", "pin": None, "game": 5}}}},
            "steam_input": {"111": {str(old): None}},
        }
        with (
            mock.patch.object(steam_games, "RECORD", tmp / "record.json"),
            mock.patch.object(steam_games, "accounts", return_value=[account]),
            mock.patch.object(steam_games, "wanted", return_value=want),
            mock.patch.object(steam_games, "load_manifest"),
        ):
            steam_games.write_json(tmp / "record.json", record)
            touch(account / "config/shortcuts.vdf", "")
            steam_games.write_shortcuts(account / "config/shortcuts.vdf", shortcuts)
            # Shortcuts still on the manifest's id show as needing an update, which moves them
            self.assertEqual(steam_games.stale(), ["couch-tv"])
            self.assertEqual(steam_games.move_to_local_ids(account, shortcuts, want, record), 1)
        moved = shortcuts["0"]
        self.assertEqual((vdf.unsigned(moved["appid"]), moved["LastPlayTime"]), (new, 99))
        self.assertEqual(moved["icon"], str(grid / f"{new}_icon.png"))
        # A shortcut the suite doesn't own keeps its id
        self.assertEqual(vdf.unsigned(shortcuts["1"]["appid"]), other)
        self.assertEqual(
            sorted(p.name for p in grid.iterdir()), sorted([f"{new}p.png", f"{new}_hero.jpg", f"{new}_icon.png", f"{new}.json", f"{old}1p.png"])
        )
        apps = text_vdf.loads((account / "config/localconfig.vdf").read_text())["UserLocalConfigStore"]["apps"]
        self.assertEqual(apps, {str(new): {"UseSteamControllerConfig": "0"}, str(vdf.signed(new)): {"Playtime": "75"}})
        self.assertEqual(list(record["shortcuts"]["111"]), [str(new)])
        self.assertEqual(record["art"]["111"][str(new)]["tall"]["file"], f"{new}p.png")
        self.assertEqual(list(record["steam_input"]["111"]), [str(new)])
        # Running it again changes nothing
        self.assertEqual(steam_games.move_to_local_ids(account, shortcuts, want, record), 0)

    def test_a_suite_shortcut_named_like_one_of_the_owners_gets_its_collection_after_its_name(self):
        tmp = Path(tempfile.mkdtemp())
        account = tmp / "userdata/111"
        # The owner's id differs from the manifest's, since on Windows local_id keeps the manifest's id
        theirs, suite_id, tv = 2404586708, steam_games.local_id(2404586707), steam_games.local_id(2499359185)
        want = {
            suite_id: {"fields": {"appname": "Wipeout 3", "exe": "emu"}, "collection": "Nintendo 3DS", "category": ""},
            tv: {"fields": {"appname": "couch-tv", "exe": "tv"}, "category": ""},
        }
        shortcuts = {
            "0": dict(steam_games.new_entry(theirs, {"category": ""}), appname="WIPEOUT 3", exe="/old/azahar.sh"),
            "1": dict(steam_games.new_entry(suite_id, {"category": ""}), appname="Wipeout 3 (Nintendo 3DS)", exe="emu"),
            "2": dict(steam_games.new_entry(tv, {"category": ""}), appname="couch-tv", exe="tv"),
        }
        record = {"shortcuts": {"111": {str(suite_id): {"how": "added"}, str(tv): {"how": "added"}}}}
        named = steam_games.for_account(want, shortcuts, record["shortcuts"]["111"])
        self.assertEqual(named[suite_id]["fields"]["appname"], "Wipeout 3 (Nintendo 3DS)")
        self.assertEqual(named[suite_id]["title"], "Wipeout 3")
        # A shortcut that is the suite's own, or the only one with its name, keeps its name
        self.assertEqual(named[tv]["fields"]["appname"], "couch-tv")
        self.assertEqual(want[suite_id]["fields"]["appname"], "Wipeout 3")
        with (
            mock.patch.object(steam_games, "RECORD", tmp / "record.json"),
            mock.patch.object(steam_games, "accounts", return_value=[account]),
            mock.patch.object(steam_games, "wanted", return_value=want),
            mock.patch.object(steam_games, "load_manifest"),
        ):
            steam_games.write_json(tmp / "record.json", record)
            touch(account / "config/shortcuts.vdf", "")
            steam_games.write_shortcuts(account / "config/shortcuts.vdf", shortcuts)
            self.assertEqual(steam_games.stale(), [])
            # Once the owner's shortcut is gone the label goes too
            del shortcuts["0"]
            steam_games.write_shortcuts(account / "config/shortcuts.vdf", shortcuts)
            self.assertEqual(steam_games.stale(), ["Wipeout 3"])
        # A labeled stray still moves when its id changes
        shortcuts["1"]["appid"] = vdf.signed(4001983925)
        moved = {"shortcuts": {"111": {"4001983925": {"how": "added"}}}}
        self.assertEqual(steam_games.move_to_local_ids(account, shortcuts, {suite_id: want[suite_id]}, moved), 1)

    def test_unchanged_shortcuts_and_layouts_are_not_rewritten(self):
        tmp = Path(tempfile.mkdtemp())
        shortcuts, layouts = tmp / "shortcuts.vdf", tmp / "configset.vdf"
        steam_games.write_shortcuts(shortcuts, {"0": steam_games.new_entry(4001983925, {"category": ""})})
        steam_games.write_text_vdf(layouts, {"controller_config": {"a": {"autosave": "1"}}})
        os.utime(shortcuts, (1, 1))
        os.utime(layouts, (1, 1))
        steam_games.write_shortcuts(shortcuts, {"0": steam_games.new_entry(4001983925, {"category": ""})})
        steam_games.write_text_vdf(layouts, {"controller_config": {"a": {"autosave": "1"}}})
        self.assertEqual((shortcuts.stat().st_mtime, layouts.stat().st_mtime), (1, 1))
        steam_games.write_text_vdf(layouts, {"controller_config": {"b": {"autosave": "1"}}})
        self.assertNotEqual(layouts.stat().st_mtime, 1)

    def test_a_suite_shortcut_under_an_unknown_id_moves_instead_of_getting_a_twin(self):
        tmp = Path(tempfile.mkdtemp())
        account = tmp / "userdata/111"
        stray, mine_too, new = 4001983925, 4001983926, steam_games.local_id(2404586707)
        touch(account / "config/grid" / f"{stray}p.png")
        shortcuts = {
            "0": dict(steam_games.new_entry(stray, {"category": ""}), appname="Wipeout 3", LastPlayTime=7),
            "1": dict(steam_games.new_entry(mine_too, {"category": ""}), appname="ATM10"),
        }
        want = {new: {"manifest_id": 2404586707, "fields": {"appname": "Wipeout 3"}}}
        record = {"shortcuts": {"111": {str(stray): {"how": "added"}}}}
        self.assertEqual(steam_games.move_to_local_ids(account, shortcuts, want, record), 1)
        self.assertEqual((vdf.unsigned(shortcuts["0"]["appid"]), shortcuts["0"]["LastPlayTime"]), (new, 7))
        self.assertTrue((account / "config/grid" / f"{new}p.png").exists())
        # A shortcut the suite never placed keeps its id
        self.assertEqual(vdf.unsigned(shortcuts["1"]["appid"]), mine_too)
        self.assertEqual(list(record["shortcuts"]["111"]), [str(new)])

    def test_a_deleted_game_missing_from_steam_leaves_the_shortcuts_on(self):
        account = Path("userdata/111")
        record = {"shortcuts": {"111": {"7": {"how": "added"}, "8": {"how": "added"}}}}
        for in_steam, with_files, on in (([7], [7], True), ([7], [7, 8], True), ([7, 8], [7], True), ([], [7, 8], False)):
            entries = {str(slot): {"appid": appid} for slot, appid in enumerate(in_steam)}
            with (
                mock.patch.object(steam_games, "read_json", return_value=record),
                mock.patch.object(steam_games, "accounts", return_value=[account]),
                mock.patch.object(steam_games, "read_shortcuts", return_value=(None, entries)),
                mock.patch.object(steam_games, "load_manifest"),
                mock.patch.object(steam_games, "wanted", return_value=dict.fromkeys(with_files, {})),
            ):
                self.assertEqual(steam_games.is_applied(), on)

    def test_a_steam_account_new_here_gets_the_shortcuts_groups_and_art_of_the_first(self):
        import json

        tmp = Path(tempfile.mkdtemp())
        first, second = tmp / "steam/userdata/111", tmp / "steam/userdata/222"
        for account in (first, second):
            touch(account / "config/cloudstorage/cloud-storage-namespace-1.json", "[]")
        touch(first / "config/localconfig.vdf", '"UserLocalConfigStore"\n{\n}\n')
        want = {
            7: {
                "fields": {"appname": "Melee", "exe": '"C:\\D\\Dolphin.exe"'},
                "category": "GameCube",
                "collection": "GameCube",
                "steam_input": "2",
                "art": {},
                "sgdb": 99,
            }
        }
        record = tmp / "record.json"
        with (
            mock.patch.object(steam_games, "RECORD", record),
            mock.patch.object(steam_games, "PENDING", tmp / "pending.json"),
            mock.patch.object(steam_games, "BACKUP", tmp / "backup"),
            mock.patch.object(steam_games, "LAYOUTS", tmp / "layouts"),
            mock.patch.object(steam_games, "NINTENDO_PAD", tmp / "layouts/none.vdf"),
            mock.patch.object(steam_games, "steam_root", return_value=tmp / "steam"),
            mock.patch.object(steam_games, "accounts", return_value=[first]),
            mock.patch.object(steam_games, "load_manifest"),
            mock.patch.object(steam_games, "wanted", return_value=want),
            mock.patch.object(steam_games, "follow_shipped"),
            mock.patch.object(steam_games, "api_key", return_value="k"),
            mock.patch.object(steam_games, "resolve", return_value={7: 99}),
            mock.patch.object(steam_games, "art_url", return_value=(5, "https://x/a.png")),
            mock.patch.object(steam_games, "download", side_effect=lambda url, dest, timeout: touch(dest, "art")),
            mock.patch.object(steam_games, "add_new_games", return_value=[]),
            mock.patch.object(steam_games, "steam_running", return_value=False),
        ):
            steam_games.apply("m")
            self.assertEqual(steam_games.new_accounts(), [])
            # A game linked by a scan while the shortcuts are written keeps waiting, and one no longer here doesn't
            steam_games.add_pending(["Gone"])
            with mock.patch.object(steam_games, "wanted", side_effect=lambda *_: steam_games.add_pending(["Swapnote"]) or want):
                steam_games.apply("m", art=False)
            self.assertEqual(steam_games.pending(), ["Swapnote"])
            steam_games.PENDING.unlink()
            with mock.patch.object(steam_games, "accounts", return_value=[first, second]):
                self.assertEqual(steam_games.new_accounts(), ["222"])
                self.assertTrue(steam_games.is_applied())
                # The second account has no localconfig.vdf yet, so its Steam Input choice waits
                with mock.patch.object(steam_games, "art_url") as fetch:
                    steam_games.sync("m")
                fetch.assert_not_called()
                self.assertEqual(steam_games.new_accounts(), [])
                self.assertEqual(steam_games.unfinished(), ["222"])
                shortcut = next(iter(steam_games.read_shortcuts(second)[1].values()))
                self.assertEqual((shortcut["appname"], shortcut["tags"]), ("Melee", {"0": "GameCube"}))
                self.assertEqual({p.name for p in (second / "config/grid").iterdir()}, {p.name for p in (first / "config/grid").iterdir()})
                groups = json.loads((second / "config/cloudstorage/cloud-storage-namespace-1.json").read_text())
                self.assertEqual([json.loads(e["value"])["added"] for _, e in groups], [[7]])
                touch(second / "config/localconfig.vdf", '"UserLocalConfigStore"\n{\n}\n')
                with mock.patch.object(steam_games, "apply", wraps=steam_games.apply) as again:
                    steam_games.sync("m")
                again.assert_called_once_with("m", art=False)
                self.assertEqual(steam_games.unfinished(), [])
                self.assertIn("UseSteamControllerConfig", (second / "config/localconfig.vdf").read_text())

    def test_a_turned_down_key_costs_only_the_art_until_the_key_changes(self):
        import urllib.error

        tmp = Path(tempfile.mkdtemp())
        account = tmp / "steam/userdata/111"
        (account / "config").mkdir(parents=True)
        want = {
            7: {"fields": {"appname": "Melee"}, "category": "", "art": {}, "sgdb": None},
            8: {"fields": {"appname": "Pikmin"}, "category": "", "art": {}, "sgdb": None},
        }
        key = ["old"]
        calls = []

        def search(term, k):
            calls.append(term)
            if len(calls) > 1:
                return steam_games.sgdb_get("search/autocomplete/x", k)
            return [{"id": 99, "name": term}]

        with (
            mock.patch.object(steam_games, "RECORD", tmp / "record.json"),
            mock.patch.object(steam_games, "REJECTED", tmp / "rejected"),
            mock.patch.object(steam_games, "LAYOUTS", tmp / "layouts"),
            mock.patch.object(steam_games, "NINTENDO_PAD", tmp / "none.vdf"),
            mock.patch.object(steam_games, "steam_root", return_value=tmp / "steam"),
            mock.patch.object(steam_games, "accounts", return_value=[account]),
            mock.patch.object(steam_games, "load_manifest"),
            mock.patch.object(steam_games, "wanted", return_value=want),
            mock.patch.object(steam_games, "follow_shipped"),
            mock.patch.object(steam_games, "pin_games") as pin,
            mock.patch.object(steam_games, "api_key", side_effect=lambda: key[0]),
            mock.patch.object(steam_games, "steam_running", return_value=False),
            mock.patch.object(steam_games.urllib.request, "urlopen", side_effect=urllib.error.HTTPError("https://x", 401, "", {}, None)),
            mock.patch.object(steam_games, "sgdb_search", side_effect=search),
        ):
            self.assertFalse(steam_games.key_rejected())
            with self.assertRaises(steam_games.KeyRejected):
                steam_games.sgdb_get("search/autocomplete/x", "old")
            self.assertTrue(steam_games.key_rejected())
            steam_games.apply("m")
            pin.assert_called_once_with("m", {7: 99})
            self.assertEqual(len(steam_games.read_shortcuts(account)[1]), 2)
            key[0] = "new"
            self.assertFalse(steam_games.key_rejected())

    def test_steamgriddb_asking_to_slow_down_is_waited_out(self):
        busy = urllib.error.HTTPError("https://x", 429, "", {"Retry-After": "0"}, None)
        answer = mock.MagicMock()
        answer.__enter__.return_value = io.BytesIO(b'{"data": [1]}')
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(steam_games, "REJECTED", Path(d, "rejected")),
            mock.patch.object(steam_games.urllib.request, "urlopen", side_effect=[busy, busy, answer]) as get,
            mock.patch.object(steam_games.time, "sleep") as sleep,
        ):
            self.assertEqual(steam_games.sgdb_get("search/autocomplete/x", "k"), {"data": [1]})
        self.assertEqual((get.call_count, sleep.call_count), (3, 2))
        with mock.patch.object(steam_games.urllib.request, "urlopen", side_effect=busy), mock.patch.object(steam_games.time, "sleep"):
            with self.assertRaises(urllib.error.HTTPError):
                steam_games.sgdb_get("search/autocomplete/x", "k")

    def test_manifest_pins_resolve(self):
        m = steam_games.load_manifest(HERE / "steam-games.toml")
        appids = [e["appid"] for e in m["game"] + m["app"]]
        self.assertEqual(len(appids), len(set(appids)))
        for g in m["game"]:
            self.assertIn(g["system"], m["systems"])


@unittest.skipIf(sys.platform == "win32", "desktop autologin and its root helper are Linux only")
class LoginConfig(unittest.TestCase):
    def test_gdm_autologin_goes_in_its_daemon_section(self):
        import suite_core

        # Fake the folders too, so the result doesn't depend on what this PC has in /etc.
        def only(*dirs):
            return lambda p: str(p) in dirs

        with (
            mock.patch.object(suite_core.os.path, "realpath", return_value="/usr/lib/systemd/system/gdm.service"),
            mock.patch.object(suite_core.Path, "is_dir", autospec=True, side_effect=only("/etc/gdm")),
        ):
            self.assertEqual(suite_core.login_config(), ("/etc/gdm/custom.conf", "[daemon]", "AutomaticLogin"))
        with (
            mock.patch.object(suite_core.os.path, "realpath", return_value="/usr/lib/systemd/system/gdm3.service"),
            mock.patch.object(suite_core.Path, "is_dir", autospec=True, side_effect=only("/etc/gdm3")),
            mock.patch.object(suite_core.Path, "exists", autospec=True, side_effect=only("/etc/gdm3/daemon.conf")),
        ):
            self.assertEqual(suite_core.login_config(), ("/etc/gdm3/daemon.conf", "[daemon]", "AutomaticLogin"))

    @unittest.skipUnless(shutil.which("bash") and shutil.which("awk"), "needs bash and awk")
    def test_gdm_file_keeps_other_settings_and_replaces_the_old_user(self):
        helper = (HERE.parent.parent / "linux/suite/htpc-suite-helper").read_text()
        fn = re.search(r"^gdm_conf\(\) \{.*?^\}", helper, re.M | re.S).group(0)
        with tempfile.TemporaryDirectory() as d:
            conf = Path(d, "custom.conf")
            conf.write_text("[daemon]\nWaylandEnable=false\nAutomaticLogin=old\n\n[security]\n")
            script = f'BACKUP=.bak\nlogin_user() {{ echo sam; }}\n{fn}\ngdm_conf "$1"\n'
            out = subprocess.run(["bash", "-c", script, "bash", str(conf)], capture_output=True, text=True, check=True).stdout
            self.assertEqual(out, "[daemon]\nWaylandEnable=false\n\nAutomaticLoginEnable=True\nAutomaticLogin=sam\n[security]\n")
            conf.write_text("[security]\n")
            out = subprocess.run(["bash", "-c", script, "bash", str(conf)], capture_output=True, text=True, check=True).stdout
            self.assertEqual(out, "[security]\n[daemon]\nAutomaticLoginEnable=True\nAutomaticLogin=sam\n")


class PowerSaving(unittest.TestCase):
    def setUp(self):
        import power_saving

        self.ps = power_saving
        self.tmp = Path(tempfile.mkdtemp())
        self.patches = [
            mock.patch.object(power_saving, "ON", self.tmp / "on"),
            mock.patch.object(power_saving, "PREFS", self.tmp / "prefs.json"),
            mock.patch.object(power_saving, "STATE", self.tmp / "state.json"),
            mock.patch.object(power_saving, "method", return_value="ppd"),
        ]
        for patch in self.patches:
            patch.start()
        self.profile = "balanced"
        self.switches = []
        mock.patch.object(power_saving, "current", side_effect=lambda how: self.profile).start()
        mock.patch.object(power_saving, "switch", side_effect=self.switch).start()
        self.addCleanup(mock.patch.stopall)
        power_saving._method.update(at=None, how="")

    def switch(self, how, value):
        self.switches.append(value)
        self.profile = value

    def test_the_first_check_asks_for_the_method_even_in_the_pcs_first_minute(self):
        with mock.patch("time.monotonic", return_value=5.0):
            self.assertEqual(self.ps.cached_method(), "ppd")

    def test_activity_puts_media_ahead_of_games_and_games_ahead_of_steam(self):
        kinds = {10: self.ps.GAMING, 20: self.ps.WATCHING, 30: self.ps.IDLE}
        self.assertEqual(self.ps.activity(set(), kinds), self.ps.IDLE)
        self.assertEqual(self.ps.activity({10}, kinds), self.ps.GAMING)
        self.assertEqual(self.ps.activity({10, 20}, kinds), self.ps.WATCHING)
        self.assertEqual(self.ps.activity({440}, kinds), self.ps.STEAM)
        self.assertEqual(self.ps.activity({30}, kinds), self.ps.IDLE)
        # A shortcut can show up as its 64 bit game id
        self.assertEqual(self.ps.activity({(20 << 32) | 0x02000000}, kinds), self.ps.WATCHING)

    def test_each_activity_gets_its_own_state_unless_all_the_time_is_on(self):
        w = self.ps.wanted
        prefs = {"always": False, "steam_games": False, "states": {"always": "A", "gaming": "G", "watching": "W", "idle": "I"}}
        self.assertEqual(w(prefs, self.ps.GAMING), "G")
        self.assertEqual(w(prefs, self.ps.WATCHING), "W")
        self.assertEqual(w(prefs, self.ps.IDLE), "I")
        # A Steam store game counts as idle unless Steam games are included
        self.assertEqual(w(prefs, self.ps.STEAM), "I")
        self.assertEqual(w(dict(prefs, steam_games=True), self.ps.STEAM), "G")
        self.assertEqual(w(dict(prefs, always=True), self.ps.GAMING), "A")

    def test_each_activity_holds_its_state_and_swaps_straight_between_them(self):
        self.profile = "power-saver"
        self.ps.save_prefs(False, {"gaming": "performance", "watching": "", "idle": "balanced"}, False)
        self.ps.ON.touch()
        with mock.patch.object(self.ps, "activity", return_value=self.ps.IDLE):
            self.assertEqual(self.ps.tick(), "balanced")
            self.ps.tick()
        with mock.patch.object(self.ps, "activity", return_value=self.ps.GAMING):
            self.ps.tick()
        self.assertEqual(self.ps.held(), "performance")
        # Don't change gives the PC its own state back
        with mock.patch.object(self.ps, "activity", return_value=self.ps.WATCHING):
            self.assertEqual(self.ps.tick(), "")
        self.assertEqual(self.switches, ["balanced", "performance", "power-saver"])
        # Off still puts back the profile from before the first state, however many came between
        with mock.patch.object(self.ps, "activity", return_value=self.ps.IDLE):
            self.ps.tick()
        with mock.patch.object(self.ps, "activity", return_value=self.ps.GAMING):
            self.ps.tick()
        self.ps.ON.unlink()
        self.ps.tick()
        self.assertEqual(self.profile, "power-saver")
        self.assertFalse(self.ps.engaged())

    def test_settings_from_before_each_activity_had_a_state_carry_over(self):
        cases = [
            ({"mode": "always"}, True, {}),
            ({"mode": "watching"}, False, {"gaming": "", "watching": "saver"}),
            ({"mode": "gaming", "steam_games": True}, False, {"gaming": "saver"}),
            ({"mode": "idle", "idle_state": "performance"}, False, {"gaming": "", "idle": "performance"}),
        ]
        for saved, always, states in cases:
            self.ps.PREFS.write_text(json.dumps(saved))
            prefs = self.ps.read_prefs()
            self.assertEqual(prefs["always"], always, saved)
            self.assertEqual(prefs["states"], {**self.ps.DEFAULTS["states"], **states}, saved)

    def test_windows_targets_balanced_as_its_plan_or_no_power_mode(self):
        self.assertEqual(self.ps.target("scheme", "balanced"), self.ps.BALANCED_SCHEME)
        self.assertEqual(self.ps.target("overlay", "balanced"), self.ps.NO_OVERLAY)
        self.assertEqual(self.ps.target("scheme"), self.ps.SAVER_SCHEME)
        self.assertEqual(self.ps.target("ppd", "performance"), "performance")
        # A plan picked in the window is already its GUID
        self.assertEqual(self.ps.target("scheme", "9935e61f-1661-40c5-ae2f-8495027d5d5d"), "9935e61f-1661-40c5-ae2f-8495027d5d5d")

    def test_the_states_offered_are_this_pcs_own(self):
        plans = (
            "Existing Power Schemes (* Active)\n-----------------------------------\n"
            "Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Balanced)\n"
            "Power Scheme GUID: 9935E61F-1661-40c5-ae2f-8495027d5d5d  (AMD Ryzen High Performance) *\n"
            "Power Scheme GUID: a1841308-3541-4fab-bc81-f71556f20b4a  (Power saver)\n"
        )
        # On Windows the names come from the power API first, which would read this PC's own plans
        with (
            mock.patch.object(self.ps, "plan_names", return_value=[]),
            mock.patch.object(self.ps, "run", return_value=mock.Mock(stdout=plans, returncode=0)),
        ):
            self.assertEqual(
                self.ps.states("scheme"),
                [
                    ("381b4222-f694-41f0-9685-ff5bb260df2e", "Balanced"),
                    ("9935e61f-1661-40c5-ae2f-8495027d5d5d", "AMD Ryzen High Performance"),
                    ("a1841308-3541-4fab-bc81-f71556f20b4a", "Power saver"),
                ],
            )
        profiles = 'aa{sv} 2 2 "Profile" s "power-saver" "Driver" s "tuned" 2 "Profile" s "balanced" "Driver" s "tuned"'
        with (
            mock.patch.object(self.ps, "ppd_service", return_value=self.ps.PPD[0]),
            mock.patch.object(self.ps, "run", return_value=mock.Mock(stdout=profiles, returncode=0)),
        ):
            self.assertEqual(self.ps.states("ppd"), [("power-saver", "Power saver"), ("balanced", "Balanced")])
        overlays = [v for v, _ in self.ps.states("overlay")]
        self.assertEqual(overlays, [self.ps.EFFICIENCY_OVERLAY, self.ps.NO_OVERLAY, self.ps.PERFORMANCE_OVERLAY])
        self.assertEqual(self.ps.states(""), [])

    def test_a_game_switches_to_power_saver_and_back(self):
        self.ps.ON.touch()
        with mock.patch.object(self.ps, "activity", return_value=self.ps.GAMING):
            self.assertEqual(self.ps.tick(), "power-saver")
            self.ps.tick()
        self.assertEqual(self.profile, "power-saver")
        with mock.patch.object(self.ps, "activity", return_value=self.ps.IDLE):
            self.assertEqual(self.ps.tick(), "")
        self.assertEqual(self.switches, ["power-saver", "balanced"])
        self.assertFalse(self.ps.engaged())

    def test_a_profile_changed_by_hand_meanwhile_stays(self):
        self.ps.ON.touch()
        with mock.patch.object(self.ps, "activity", return_value=self.ps.GAMING):
            self.ps.tick()
        self.profile = "performance"
        with mock.patch.object(self.ps, "activity", return_value=self.ps.IDLE):
            self.ps.tick()
        self.assertEqual(self.profile, "performance")
        self.assertFalse(self.ps.engaged())

    def test_already_saving_power_puts_nothing_back(self):
        self.profile = "power-saver"
        self.ps.ON.touch()
        with mock.patch.object(self.ps, "activity", return_value=self.ps.GAMING):
            self.ps.tick()
        with mock.patch.object(self.ps, "activity", return_value=self.ps.IDLE):
            self.ps.tick()
        self.assertEqual(self.switches, [])

    def test_off_releases_and_bad_prefs_fall_back(self):
        self.ps.save_prefs(True, {}, False)
        self.ps.ON.touch()
        self.ps.tick()
        self.ps.ON.unlink()
        self.ps.tick()
        self.assertEqual(self.profile, "balanced")
        self.ps.PREFS.write_text('{"mode": "sometimes"}')
        self.assertEqual(self.ps.read_prefs(), self.ps.DEFAULTS)

    def test_manifest_apps_count_by_kind(self):
        manifest = self.tmp / "m.toml"
        manifest.write_text(
            '[[app]]\ntitle = "Couch TV"\nappid = 2499359185\nkind = "media"\n'
            '[[app]]\ntitle = "Update"\nappid = 2840515135\n'
            '[[game]]\ntitle = "G"\nsystem = "n3ds"\nrom = "g.cci"\nappid = 4053620769\n'
        )
        with mock.patch.object(steam_games, "MANIFEST", manifest):
            kinds = self.ps.suite_kinds()
        self.assertEqual(kinds[steam_games.local_id(2499359185)], self.ps.WATCHING)
        self.assertEqual(kinds[steam_games.local_id(2840515135)], self.ps.IDLE)
        self.assertEqual(kinds[steam_games.local_id(4053620769)], self.ps.GAMING)

    def test_the_row_offers_this_pcs_states_for_each_activity_and_all_the_time(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import suite_core as core
        import suite_gui

        suite_gui.QApplication.instance() or suite_gui.QApplication([])
        offered = [("power-saver", "Power saver"), ("balanced", "Balanced"), ("performance", "Performance")]
        with mock.patch.object(self.ps, "states", return_value=offered):
            row = suite_gui.ScriptRow(core.BY_KEY["power-saving"], lambda *a: None)
        gaming = row.power_states["gaming"]
        self.assertEqual([gaming.itemText(i) for i in range(gaming.count())], ["Don't change", "Power saver", "Balanced", "Performance"])
        # The default saves power while gaming and leaves the rest
        self.assertEqual(gaming.currentData(), "power-saver")
        self.assertEqual(row.power_states["idle"].currentData(), "")
        self.assertFalse(row.power_states["always"].isEnabled())
        with mock.patch.object(core, "set_power_saving") as change:
            row.power_states["idle"].setCurrentIndex(row.power_states["idle"].findData("balanced"))
            row.change_power_saving()
            change.assert_called_with(False, {"always": "power-saver", "gaming": "power-saver", "watching": "", "idle": "balanced"}, False)
            row.power_always.setChecked(True)
            self.assertTrue(change.call_args[0][0])
        self.assertTrue(row.power_states["always"].isEnabled())
        self.assertFalse(row.power_states["gaming"].isEnabled())
        self.assertFalse(row.power_steam.isEnabled())

    # A part's controls were in one row, which made the window's content wider than the window and hid the right end
    def test_a_parts_controls_stay_on_the_right_border_at_its_smallest_width(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import suite_core as core
        import suite_gui
        from PySide6.QtTest import QTest

        app = suite_gui.QApplication.instance() or suite_gui.QApplication([])
        toggled = []
        for key in ("power-saving", "steam-games"):
            with mock.patch.object(self.ps, "states", return_value=[("balanced", "Balanced")]):
                row = suite_gui.ScriptRow(core.BY_KEY[key], lambda c, on: toggled.append((c.key, on)))
            row.show_state(True, False)
            widths = [w.sizeHint().width() for w in row.extras]
            self.assertLess(row.minimumSizeHint().width(), sum(widths))
            for width in (row.minimumSizeHint().width(), 900):
                row.resize(width, row.heightForWidth(width))
                row.show()
                app.processEvents()
                for w in (row.box, *row.extras):
                    self.assertEqual(w.geometry().right(), row.rect().right(), (key, width, w.objectName()))
            QTest.mouseClick(row.name, suite_gui.Qt.MouseButton.LeftButton)
            row.hide()
            self.assertFalse(row.box.isChecked())
        self.assertEqual(toggled, [("power-saving", False), ("steam-games", False)])

    def test_the_owners_marks_override_the_suites_and_survive_mode_changes(self):
        with mock.patch.object(self.ps, "suite_kinds", return_value={10: self.ps.GAMING}):
            self.ps.set_app_kind(10, "none")
            self.ps.set_app_kind(777, "media")
            self.ps.save_prefs(False, {"watching": "saver"}, True)
            self.assertEqual(self.ps.read_prefs()["apps"], {"10": "none", "777": "media"})
            self.assertEqual(self.ps.activity({10}), self.ps.IDLE)
            self.assertEqual(self.ps.activity({777}), self.ps.WATCHING)
            self.ps.set_app_kind(10, None)
            self.assertEqual(self.ps.activity({10}), self.ps.GAMING)

    def test_the_apps_dialog_shows_defaults_and_returns_each_choice(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import suite_gui

        suite_gui.QApplication.instance() or suite_gui.QApplication([])
        apps = [(10, "Couch TV", self.ps.WATCHING), (440, "TF2", self.ps.STEAM)]
        dialog = suite_gui.PowerApps(None, apps, {"440": "none"})
        self.assertEqual(dialog.boxes[10].currentText(), "Default (media)")
        self.assertEqual(dialog.choices(), {10: None, 440: "none"})
        dialog.boxes[10].setCurrentIndex(dialog.boxes[10].findData("game"))
        self.assertEqual(dialog.choices()[10], "game")

    def test_store_apps_come_from_every_library_and_skip_tools(self):
        root, other = self.tmp / "Steam", self.tmp / "Games"
        touch(root / "steamapps/libraryfolders.vdf", f'"libraryfolders"\n{{\n "1"\n {{\n  "path" "{other.as_posix()}"\n }}\n}}\n')
        touch(root / "steamapps/appmanifest_440.acf", '"AppState"\n{\n "appid" "440"\n "name" "Team Fortress 2"\n}\n')
        touch(other / "steamapps/appmanifest_1.acf", '"AppState"\n{\n "appid" "1"\n "name" "Plex"\n}\n')
        touch(other / "steamapps/appmanifest_2.acf", '"AppState"\n{\n "appid" "2"\n "name" "Proton 9.0"\n}\n')
        self.assertEqual(self.ps.store_apps(root), {440: "Team Fortress 2", 1: "Plex"})

    def test_shipped_manifest_marks_the_media_apps(self):
        m = steam_games.load_manifest(HERE / "steam-games.toml")
        kinds = {a["title"]: a.get("kind") for a in m["app"]}
        self.assertEqual((kinds["Switchfin"], kinds["Minecraft"]), ("media", "game"))


class TestFeatureSet(unittest.TestCase):
    def test_every_part_is_in_the_feature_set(self):
        import suite_core

        features = (HERE.parent.parent / "FEATURESET.md").read_text(encoding="utf-8")
        missing = [c.key for c in suite_core.COMPONENTS if f"| `{c.key}` |" not in features]
        self.assertEqual(missing, [], "add a row for each new part to FEATURESET.md")


REGISTER = HERE.parent.parent.parent / "htpc-notes" / "TESTING.md"


class TestRegister(unittest.TestCase):
    @unittest.skipUnless(REGISTER.exists(), "the test register is in the private htpc-notes repo beside this checkout")
    def test_every_part_has_a_test_register_entry(self):
        import suite_core

        register = REGISTER.read_text(encoding="utf-8")
        headings = "\n".join(line for line in register.splitlines() if line.startswith("### "))
        missing = [c.key for c in suite_core.COMPONENTS if f"`{c.key}`" not in headings]
        self.assertEqual(missing, [], "add an entry for each new part to TESTING.md")

    @staticmethod
    def section(register, title):
        start = register.index(f"## {title}\n")
        end = register.find("\n## ", start + 1)
        return register[start : end if end != -1 else None]

    @unittest.skipIf(sys.platform == "win32", "the root helper is Linux only")
    def test_a_share_from_fstab_gets_the_sleep_options(self):
        helper = (HERE.parent.parent / "linux/suite/htpc-suite-helper").read_text()
        body = re.search(r"^share_options\(\) \{.*?^\}", helper, re.M | re.S)[0]
        script = f'SHARE_OPTS=nohandlecache,echo_interval=5\n{body}\nshare_options "$1"'
        for given, wanted in (
            ("credentials=/c,uid=1000,_netdev", "credentials=/c,uid=1000,_netdev,nohandlecache,echo_interval=5"),
            ("soft,echo_interval=60,nohandlecache", "soft,nohandlecache,echo_interval=5"),
        ):
            out = subprocess.run(["bash", "-c", script, "test", given], capture_output=True, text=True, check=True).stdout
            self.assertEqual(out.strip(), wanted)

    @unittest.skipUnless(REGISTER.exists(), "the test register is in the private htpc-notes repo beside this checkout")
    def test_every_part_has_a_coverage_matrix_row(self):
        import suite_core

        register = REGISTER.read_text(encoding="utf-8")
        rows = "\n".join(
            line.split("|")[1] for line in self.section(register, "Coverage matrix").splitlines() if line.startswith("| ") and line.count("|") > 2
        )
        missing = [c.key for c in suite_core.COMPONENTS if f"`{c.key}`" not in rows]
        self.assertEqual(missing, [], "add a coverage matrix row for each new part to TESTING.md")

    # Failed runs need a bug, and every bug a run names must be listed under Bugs
    @unittest.skipUnless(REGISTER.exists(), "the test register is in the private htpc-notes repo beside this checkout")
    def test_failed_runs_name_a_listed_bug(self):
        register = REGISTER.read_text(encoding="utf-8")
        listed = set(re.findall(r"^\| `(BUG-\d+)` \|", self.section(register, "Bugs"), re.M))
        runs = [line for line in register.splitlines() if re.match(r"^\| [^|]+ \| `[A-Z0-9]+-\d+` \|", line)]
        self.assertTrue(runs, "no run rows found, so the runs table layout changed")
        unnamed = [line for line in runs if "| Fail |" in line and not re.search(r"BUG-\d+", line)]
        self.assertEqual(unnamed, [], "a failed run in TESTING.md names no bug")
        unknown = sorted(set(re.findall(r"BUG-\d+", register)) - listed)
        self.assertEqual(unknown, [], "TESTING.md names bugs that aren't in its Bugs table")

    # A patch for Stable is put together from this column, so a bug without it could be left out
    @unittest.skipUnless(REGISTER.exists(), "the test register is in the private htpc-notes repo beside this checkout")
    def test_every_bug_names_the_stable_versions_it_applies_to(self):
        rows = [[c.strip() for c in line.strip(" |").split("|")] for line in self.section(REGISTER.read_text(encoding="utf-8"), "Bugs").splitlines()]
        header = next(r for r in rows if r[0] == "Id")
        at = header.index("Stable versions")
        version = r"\d+\.\d+\.\d+"
        value = re.compile(rf"None|Unknown|N/A|{version}( to {version}|(, {version})*)")
        wrong = [r[0] for r in rows if r[0].startswith("`BUG-") and not value.fullmatch(r[at])]
        self.assertEqual(wrong, [], "name the Stable versions with the bug in TESTING.md, or None, Unknown or N/A")


class WindowsComponents(unittest.TestCase):
    def load_as(self, platform):
        with mock.patch.object(sys, "platform", platform), mock.patch.object(subprocess, "CREATE_NO_WINDOW", 0, create=True):
            import suite_common
            import suite_core

            importlib.reload(suite_common)
            return importlib.reload(suite_core)

    def tearDown(self):
        import suite_common
        import suite_core

        importlib.reload(suite_common)
        importlib.reload(suite_core)

    # Windows has no root helper, so the suite keeps its own copy of the key that signs the patched builds
    def test_the_windows_build_signer_is_the_root_helpers(self):
        helper = (HERE.parents[1] / "linux/suite/htpc-suite-helper").read_text(encoding="utf-8")
        core = self.load_as("win32")
        self.assertIn(f"BUILD_SIGNER='{core.WINDOWS_BUILD_SIGNER}'", helper)
        self.assertEqual(core.build_signer(), core.WINDOWS_BUILD_SIGNER)

    # The Windows setup checks its download before any of the suite is on the PC, so it keeps its own copy of the CI key
    def test_the_windows_setup_trusts_the_ci_release_key(self):
        setup = (HERE.parents[1] / "windows/setup.ps1").read_text(encoding="utf-8")
        signers = (HERE / "release-signers").read_text(encoding="utf-8")
        key = re.search(r"^\$Signer = '(.+)'$", setup, re.M)[1]
        self.assertIn(key + "\n", signers)
        self.assertTrue(key.startswith("htpc-ci-release "))

    # The Windows zip holds a Sunshine folder, which becomes the app folder as the AppImage's own does
    def test_the_windows_sunshine_zip_unpacks_its_sunshine_folder(self):
        import zipfile

        core = self.load_as("win32")
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            with zipfile.ZipFile(work / "s.zip", "w") as z:
                z.writestr("Sunshine/sunshine.exe", "exe")
                z.writestr("Sunshine/assets/web/index.html", "page")
            self.assertTrue(core._unpack_sunshine(work / "s.zip", work))
            self.assertEqual((work / "squashfs-root/sunshine.exe").read_text(), "exe")
            with zipfile.ZipFile(work / "bad.zip", "w") as z:
                z.writestr("other.exe", "exe")
            shutil.rmtree(work / "zip")
            self.assertFalse(core._unpack_sunshine(work / "bad.zip", work))

    # Only a Sunshine outside the suite's folder counts as another one, and one this user can't look into does
    def test_another_sunshine_on_windows_is_one_outside_the_suites_folder(self):
        core = self.load_as("win32")
        own = str(core.SUNSHINE / "app/sunshine.exe")
        with mock.patch.object(core, "windows_sunshines", return_value=[(1, own)]):
            self.assertFalse(core.other_sunshine())
        with mock.patch.object(core, "windows_sunshines", return_value=[(1, own), (2, "")]):
            self.assertTrue(core.other_sunshine())
        with mock.patch.object(core, "windows_sunshines", return_value=[(3, r"C:\Program Files\Sunshine\sunshine.exe")]):
            self.assertTrue(core.other_sunshine())

    def test_windows_parts(self):
        core = self.load_as("win32")
        self.assertTrue(core.WINDOWS)
        keys = set(core.BY_KEY)
        self.assertTrue({"retroarch", "dolphin", "rom-share", "rom-links", "steam-games", "l3r3-quit", "steam-autostart"} <= keys)
        self.assertTrue({"steam", "developer-mode", "vigembus"} <= keys)
        self.assertFalse({"usb-wake", "window-rules", "tailscale-startup"} & keys)
        self.assertEqual(core.BY_KEY["autologin"].spec.kind, "autologin-windows")
        # The phone bottom screen there is a switch on the suite's Sunshine, which play.py starts for each game
        self.assertEqual(core.BY_KEY["sunshine"].spec.kind, "sunshine")
        self.assertEqual(core.BY_KEY["phone-screen"].spec.kind, "phone-screen-windows")
        self.assertTrue(str(core.SUNSHINE_APP).endswith("sunshine.exe"))
        self.assertEqual(core.SUNSHINE_ASSET, "sunshine-htpc-windows-x64.zip")
        self.assertIn("system_tray = disabled", core.SUNSHINE_SETTINGS)
        self.assertNotIn("capture = kwin", core.SUNSHINE_SETTINGS)
        # Every emulator is the suite's own portable copy in its own folder, apart from any copy the owner has
        for key in ("dolphin", "retroarch", "melonds", "azahar", "pcsx2", "cemu"):
            spec = core.BY_KEY[key].spec
            self.assertEqual(spec.kind, "release", key)
            self.assertEqual(core.dest_path(spec.dest), core.SHARE / "programs" / key)
            self.assertTrue(spec.portable, key)
        # the driver through winget, then vgamepad when the part turns on, so updates never add it to PCs without the part
        self.assertEqual(core.BY_KEY["vigembus"].spec.kind, "test-controller")
        self.assertTrue(issubclass(core.KINDS["test-controller"], core.Winget))
        linux = set(self.load_as("linux").BY_KEY)
        self.assertFalse({"developer-mode", "vigembus"} & linux)

    def test_the_virtual_test_controller_adds_vgamepad_only_when_turned_on(self):
        core = self.load_as("win32")
        calls = []

        def check(cmd, what, ok=(), **kw):
            calls.append((cmd, kw.get("env", {}).get("VGAMEPAD_SKIP_VIGEMBUS_INSTALL")))

        with (
            mock.patch.object(core, "check", side_effect=check),
            mock.patch.object(core.Winget, "change", side_effect=check),
            mock.patch.object(core, "source", return_value={"repo": "/repo", "commit": "x"}),
        ):
            core.KINDS["test-controller"].enable(core.BY_KEY["vigembus"], {})
        self.assertEqual(calls[0][0][:4], ["winget", "install", "--id", "ViGEm.ViGEmBus"])
        self.assertIn("-m", calls[1][0])
        self.assertEqual(Path(calls[1][0][-1]).as_posix(), "/repo/shared/requirements-windows-tests.txt")
        self.assertEqual(calls[1][1], "true")
        # the installer leaves vgamepad out on a PC without the part's driver
        ps1 = (HERE.parents[1] / "windows/install.ps1").read_text(encoding="utf-8")
        body = ps1[ps1.index("function Install-TestTools") :]
        self.assertLess(body.index("Get-Service -Name ViGEmBus"), body.index("pip install"))

    def test_every_kind_is_handled(self):
        for platform in ("linux", "win32"):
            core = self.load_as(platform)
            for c in core.AVAILABLE:
                self.assertIn(c.spec.kind, core.KINDS, c.key)

    def test_old_winget_programs_are_found(self):
        core = self.load_as("win32")
        table = (
            "Name      Id                 Version  Available Source\n"
            "RetroArch Libretro.RetroArch 1.19     1.21      winget\n"
            "Cemu      Cemu.Cemu.Beta     2.4      2.6       winget\n"
        )
        parts = [
            core.Component(k, k, "", "Programs", windows=core.winget(app))
            for k, app in (("retroarch", "Libretro.RetroArch"), ("cemu", "Cemu.Cemu"), ("pcsx2", "PCSX2Team.PCSX2"))
        ]
        with (
            mock.patch.object(core.shutil, "which", return_value="winget"),
            mock.patch.object(core, "run", return_value=mock.Mock(returncode=0, stdout=table)),
        ):
            self.assertEqual(core.Winget.outdated(parts), {"retroarch"})

    def test_release_programs_follow_their_latest_release(self):
        core = self.load_as("win32")
        tmp = Path(tempfile.mkdtemp())
        c = core.BY_KEY["dolphin"]
        version = tmp / "share/programs/dolphin" / core.Release.VERSION
        with (
            mock.patch.object(core, "LOCALAPPDATA", tmp),
            mock.patch.object(core, "SHARE", tmp / "share"),
            mock.patch.object(core.Release, "latest", return_value=("2609a", "u")),
        ):
            self.assertFalse(core.Release.state(c))
            self.assertEqual(core.Release.outdated([c]), set())
            touch(version, "2603\n")
            self.assertTrue(core.Release.state(c))
            self.assertEqual(core.Release.outdated([c]), {"dolphin"})
            touch(version, "2609a\n")
            self.assertEqual(core.Release.outdated([c]), set())

    def test_release_programs_leave_the_start_menu_when_removed(self):
        core = self.load_as("win32")
        tmp = Path(tempfile.mkdtemp())
        c = core.BY_KEY["dolphin"]
        with (
            mock.patch.dict(os.environ, {"APPDATA": str(tmp)}),
            mock.patch.object(core, "LOCALAPPDATA", tmp),
            mock.patch.object(core, "SHARE", tmp / "share"),
        ):
            # The older suite's entry goes too while its copy is still in the old place
            touch(tmp / "Programs/Dolphin-x64" / core.Release.VERSION, "2603\n")
            touch(core.start_menu(c.name))
            touch(core.Release.launcher(c))
            core.Release.disable(c)
            self.assertFalse(core.start_menu(c.name).exists())
            self.assertFalse(core.Release.launcher(c).exists())
            self.assertFalse((tmp / "Programs/Dolphin-x64").exists())

    def test_unreachable_releases_are_not_updates(self):
        core = self.load_as("win32")
        tmp = Path(tempfile.mkdtemp())
        # Neither for the suite's copy nor for one still waiting to move from the older suite's place
        touch(tmp / "share/programs/dolphin" / core.Release.VERSION, "2603\n")
        touch(tmp / "Programs/Dolphin-x64" / core.Release.VERSION, "2603\n")
        with (
            mock.patch.object(core, "LOCALAPPDATA", tmp),
            mock.patch.object(core, "SHARE", tmp / "share"),
            mock.patch.object(core.Release, "latest", side_effect=core.SuiteError("offline")),
        ):
            self.assertEqual(core.Release.outdated([core.BY_KEY["dolphin"]]), set())

    def test_l3r3_quit_is_behind_its_source(self):
        core = self.load_as("win32")
        tmp = Path(tempfile.mkdtemp())
        c = core.BY_KEY["l3r3-quit"]
        touch(tmp / "files" / c.spec.stamp[0] / "A.cs", "one")
        with (
            mock.patch.object(core, "FILES", tmp / "files"),
            mock.patch.object(core, "LOCALAPPDATA", tmp),
            mock.patch.object(core.Task, "state", return_value=True),
        ):
            self.assertEqual(core.Task.outdated([c]), {"l3r3-quit"})
            touch(core.dest_path(c.spec.stamp[1]), core.source_digest(tmp / "files" / c.spec.stamp[0]))
            self.assertEqual(core.Task.outdated([c]), set())
            touch(tmp / "files" / c.spec.stamp[0] / "A.cs", "two")
            self.assertEqual(core.Task.outdated([c]), {"l3r3-quit"})

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_l3r3_close_picks_the_game_window_on_same_size_screens(self):
        source = (HERE.parent.parent / "linux/bin/l3r3-quit.py").read_text()
        script = re.search(r'CLOSE_APP_SCRIPT = """(.*?)"""', source, re.S).group(1)
        fake = (
            "const closed = [];\n"
            "function win(name, output, wantsInput) {\n"
            "  return { name: name, pid: 7, output: output, wantsInput: wantsInput, normalWindow: true, minimized: false,\n"
            "    transient: false, frameGeometry: { width: 1280, height: 800 }, closeWindow: function () { closed.push(name); } };\n"
            "}\n"
            "const game = win('game', 'tv', true);\n"
            "const bottom = win('bottom', 'panel', false);\n"
            "const workspace = { activeWindow: ACTIVE, windowList: function () { return [game, bottom]; } };\n"
        )
        for active in ("bottom", "game"):
            run = subprocess.run(
                ["node", "-e", fake.replace("ACTIVE", active) + script + "\nconsole.log(closed.join());"], capture_output=True, text=True
            )
            self.assertEqual(run.stdout.strip(), "game", run.stderr)

    def test_untouched_configs_follow_the_shipped_copy(self):
        core = self.load_as("win32")
        tmp = Path(tempfile.mkdtemp())
        with (
            mock.patch.object(core, "FILES", tmp / "files"),
            mock.patch.object(core, "CONFIG", tmp / "config"),
            mock.patch.object(core, "LEDGER", tmp / "ledger.json"),
        ):
            touch(tmp / "files/config/a.toml", "v1")
            touch(tmp / "files/config/b.toml", "v1")
            core.place_configs()
            (tmp / "config/b.toml").write_text("mine")
            touch(tmp / "files/config/a.toml", "v2")
            touch(tmp / "files/config/b.toml", "v2")
            core.place_configs()
            self.assertEqual((tmp / "config/a.toml").read_text(), "v2")
            self.assertEqual((tmp / "config/b.toml").read_text(), "mine")

    def test_update_repoints_steam_after_a_move(self):
        core = self.load_as("win32")
        with (
            mock.patch.object(core, "kinds_outdated", return_value={"retroarch"}),
            mock.patch.object(core, "needs_outdated", return_value=set()),
            mock.patch.object(core.Release, "update") as upgrade,
            mock.patch.object(core, "existing_change", return_value=False),
            mock.patch.object(core, "is_enabled", return_value=True),
            mock.patch.object(steam_games, "stale", return_value=["Melee"]),
            mock.patch.object(steam_games, "pending", return_value=[]),
            mock.patch.object(steam_games, "apply") as apply,
        ):
            self.assertEqual(core.update(), [])
            upgrade.assert_called_once_with(core.BY_KEY["retroarch"])
            apply.assert_called_once_with(str(steam_games.MANIFEST), art=False)

    # On 20 November 2026 Dolphin moved into the suite's folder, but the program paths found before the move were
    # cached, so the shortcuts looked current and 12 GameCube games kept the old path
    def test_shortcuts_are_compared_with_where_programs_are_after_the_update(self):
        core = self.load_as("win32")
        steam_games.find_exe.cache_clear()
        # Fills the cache without reading the PATH Windows saved, which needs the registry Linux doesn't have
        with mock.patch.object(steam_games, "which", return_value=None):
            steam_games.find_exe("htpc-suite-test-nothing.exe")
        seen = []
        with (
            mock.patch.object(core, "is_enabled", return_value=True),
            mock.patch.object(steam_games, "stale", side_effect=lambda: seen.append(steam_games.find_exe.cache_info().currsize) or []),
            mock.patch.object(steam_games, "new_apps", return_value=[]),
            mock.patch.object(steam_games, "pads_missing", return_value=False),
        ):
            core.repoint_steam()
        self.assertEqual(seen, [0])

    # On 3 December 2026 an update brought the Linux Update HTPC Suite shortcut, and nothing added it to Steam
    def test_an_update_adds_apps_the_manifest_gained(self):
        import types

        core = self.load_as("win32")
        app = {"fields": {"appname": "Update HTPC Suite"}, "collection": steam_games.APPS}
        game = {"fields": {"appname": "Melee"}, "collection": "GameCube"}
        account = lambda name: types.SimpleNamespace(name=name)  # noqa: E731
        record = {"shortcuts": {"1": {"5": {"how": "added"}}, "2": {}}}
        with (
            mock.patch.object(steam_games, "load_manifest"),
            mock.patch.object(steam_games, "wanted", return_value={5: dict(app, fields={"appname": "Switchfin"}), 7: app, 8: game}),
            mock.patch.object(steam_games, "read_json", return_value=record),
            mock.patch.object(steam_games, "accounts", return_value=[account("1"), account("2")]),
        ):
            # A placed app, a game and an account the suite never wrote are all left alone
            self.assertEqual(steam_games.new_apps(), ["Update HTPC Suite"])
        out = io.StringIO()
        with (
            mock.patch.object(core, "is_enabled", return_value=True),
            mock.patch.object(steam_games, "stale", return_value=[]),
            mock.patch.object(steam_games, "new_apps", return_value=["Update HTPC Suite"]),
            mock.patch.object(steam_games, "pending", return_value=[]),
            mock.patch.object(steam_games, "apply") as apply,
            contextlib.redirect_stdout(out),
        ):
            self.assertEqual(core.repoint_steam(), [])
        apply.assert_called_once_with(str(steam_games.MANIFEST), art=False)
        self.assertIn("Adding Update HTPC Suite to Steam", out.getvalue())

    # On 19 December 2026 an update wrote four games that waited for Steam to close, and they got no art
    def test_an_update_gets_the_art_of_waiting_games(self):
        core = self.load_as("win32")
        with (
            mock.patch.object(core, "is_enabled", return_value=True),
            mock.patch.object(steam_games, "stale", return_value=["Melee"]),
            mock.patch.object(steam_games, "pending", return_value=["Miitopia"]),
            mock.patch.object(steam_games, "apply") as apply,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(core.repoint_steam(), [])
        apply.assert_called_once_with(str(steam_games.MANIFEST), art=True)

    # On 20 November 2026 an update from the Update HTPC Suite shortcut refused to write shortcuts because the shortcut
    # itself counted as the open game (BUG-31)
    def test_an_update_from_the_steam_shortcut_writes_shortcuts_after_it_ends(self):
        core = self.load_as("win32")
        with (
            mock.patch.object(core, "is_enabled", return_value=True),
            mock.patch.object(steam_games, "stale", return_value=["couch-tv"]),
            mock.patch.object(steam_games, "apply") as apply,
            mock.patch.object(core, "start_repoint_later") as later,
            mock.patch.dict(os.environ, {"SteamGameId": str(steam_games.local_id(steam_games.UPDATE_APPID))}),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(core.repoint_steam(), [])
        apply.assert_not_called()
        later.assert_called_once_with()

    def test_the_waiting_repoint_runs_once_steam_has_no_game_open(self):
        core = self.load_as("win32")
        tmp = Path(tempfile.mkdtemp())
        with (
            mock.patch.object(core, "SHARE", tmp),
            mock.patch.object(core, "REPOINT_PID", tmp / "repoint.pid"),
            mock.patch.object(core, "repoint_steam", return_value=[]) as repoint,
            mock.patch.object(steam_games, "game_running", side_effect=[True, False]),
            mock.patch.object(core.time, "sleep"),
            mock.patch.dict(os.environ, {"SteamGameId": str(steam_games.local_id(steam_games.UPDATE_APPID))}),
        ):
            self.assertEqual(core.repoint_when_steam_is_free(), 0)
            self.assertNotIn("SteamGameId", os.environ)
        repoint.assert_called_once_with()
        self.assertFalse((tmp / "repoint.pid").exists())

    def test_a_change_from_settings_runs_once_settings_has_closed(self):
        import save_sync

        core = self.load_as("win32")
        for code, told in ((0, False), (1, True)):
            tmp = Path(tempfile.mkdtemp())
            with (
                self.subTest(code=code),
                mock.patch.object(core, "SHARE", tmp),
                mock.patch.object(core.restart, "start_outside_job") as start,
                mock.patch.object(steam_games, "game_running", side_effect=[True, False]),
                mock.patch.object(core.time, "sleep"),
                mock.patch.object(core, "run", return_value=mock.Mock(returncode=code, stdout="why\n", stderr="")) as run,
                mock.patch.object(save_sync, "tell") as tell,
                mock.patch.dict(os.environ, {"SteamGameId": "1"}),
            ):
                core.run_when_steam_is_free(["steam_games.py", "apply"], "{}")
                job = start.call_args.args[0][-1]
                self.assertEqual(core.finish_steam_job(job), code)
                self.assertNotIn("SteamGameId", os.environ)
                run.assert_called_once_with([sys.executable, "steam_games.py", "apply"], input="{}")
                self.assertEqual(tell.called, told)
                self.assertFalse(Path(job).exists())

    def test_a_second_waiting_repoint_leaves_it_to_the_first(self):
        core = self.load_as("win32")
        tmp = Path(tempfile.mkdtemp())
        touch(tmp / "repoint.pid", "4321")
        with (
            mock.patch.object(core, "REPOINT_PID", tmp / "repoint.pid"),
            mock.patch.object(core.restart, "alive", return_value=True),
            mock.patch.object(core, "repoint_steam") as repoint,
        ):
            self.assertEqual(core.repoint_when_steam_is_free(), 0)
        repoint.assert_not_called()

    # On 20 November 2026 an entry kept the shared programs it names after the suite installed its own (BUG-33)
    def test_a_start_menu_entry_naming_programs_is_written_again_when_it_exists(self):
        core = self.load_as("win32")
        tmp = Path(tempfile.mkdtemp())
        tv = add_tv(core)
        kind = core.KINDS[tv.spec.kind]
        touch(tmp / "tv.lnk")
        with (
            mock.patch.object(core, "AVAILABLE", [tv]),
            mock.patch.object(kind, "launcher_names_programs", True),
            mock.patch.object(kind, "launcher", return_value=tmp / "tv.lnk", create=True),
            mock.patch.object(kind, "state", return_value=True),
            mock.patch.object(kind, "add_launcher", create=True) as add,
        ):
            core.place_launchers()
        add.assert_called_once_with(tv)

    def test_share_link_without_developer_mode_saves_no_login(self):
        core = self.load_as("win32")
        tmp = Path(tempfile.mkdtemp())
        no_privilege = type("NoPrivilege", (OSError,), {"winerror": 1314})()
        params = {"server": "fileserver", "share": "ROMs", "username": "couch", "password": "pw"}
        with (
            mock.patch.object(core, "ROM_SHARE_LINK", tmp / "roms-share"),
            mock.patch.object(core, "check") as check,
            mock.patch.object(core.os, "symlink", side_effect=no_privilege),
        ):
            with self.assertRaisesRegex(core.SuiteError, "Developer Mode"):
                core.RomShareLink.enable(core.BY_KEY["rom-share"], params)
            check.assert_not_called()

    def test_switching_the_share_off_forgets_its_login(self):
        core = self.load_as("win32")
        details = Path(tempfile.mkdtemp()) / "rom-share.json"
        details.write_text("{}")
        with (
            mock.patch.object(core, "SHARE_DETAILS", details),
            mock.patch.object(core, "ROM_SHARE_LINK", mock.Mock(is_symlink=lambda: True)),
            mock.patch.object(core.os, "readlink", return_value="\\\\?\\UNC\\fileserver\\ROMs"),
            mock.patch.object(core, "run") as run,
        ):
            self.assertTrue(core.RomShareLink.state(core.BY_KEY["rom-share"]))
            core.RomShareLink.disable(core.BY_KEY["rom-share"])
            run.assert_called_once_with(["cmdkey", "/delete:fileserver"])
        self.assertFalse(details.exists())

    # The window's first check took over 2 minutes and left nothing in any log
    def test_kinds_are_checked_at_once_and_a_slow_check_is_logged(self):
        core = self.load_as("win32")
        log = Path(tempfile.mkdtemp()) / "parts.log"
        a, b = add_tv(core), core.BY_KEY["rom-share"]

        def slow(c):
            time.sleep(0.4)
            return True

        with (
            mock.patch.dict(os.environ, {"HTPC_SUITE_PARTS_LOG": str(log)}),
            mock.patch.object(core.KINDS[a.spec.kind], "state", side_effect=slow),
            mock.patch.object(core.KINDS[b.spec.kind], "state", side_effect=slow),
            mock.patch.object(core, "SLOW_CHECK", 0.3),
        ):
            start = time.monotonic()
            self.assertEqual(core.all_states([a, b]), {a.key: True, b.key: True})
            self.assertLess(time.monotonic() - start, 0.75)
        lines = log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(sorted(line.split(" ", 2)[2] for line in lines), sorted(f"checking {k} parts: took 0 s" for k in (a.spec.kind, b.spec.kind)))

    # Turning the share on again after turning it off left its switch checked and greyed with no step started
    def test_turning_the_share_back_on_starts_its_step_while_it_has_no_link(self):
        core = self.load_as("win32")
        import suite_gui

        tmp = Path(tempfile.mkdtemp())
        with (
            mock.patch.object(core, "SHARE_DETAILS", tmp / "rom-share.json"),
            mock.patch.object(core, "ROM_SHARE_LINK", tmp / "roms-share"),
        ):
            self.assertEqual(core.share_where(), "Server unknown, share unknown, user name unknown")
            suite_gui.QApplication.instance() or suite_gui.QApplication([])
            row = suite_gui.ScriptRow(core.BY_KEY["rom-share"], lambda *a: None)
            with mock.patch.object(core, "share_where", side_effect=FileNotFoundError) as where:
                row.show_state(True, True)
                where.assert_not_called()
            self.assertFalse(row.box.isEnabled())
            self.assertTrue(row.where.isHidden())

    # New details that fail the sign in check leave a share that works alone, and ones that pass replace it
    @unittest.skipUnless(sys.platform == "win32", "network folder links are Windows only")
    def test_share_details_that_fail_keep_the_link_that_works(self):
        core = self.load_as("win32")
        tmp = Path(tempfile.mkdtemp())
        link, log = tmp / "roms-share", tmp / "parts.log"
        try:
            os.symlink("\\\\fileserver\\ROMs", link, target_is_directory=True)
        except OSError:
            self.skipTest("making links needs Developer Mode")
        part = core.BY_KEY["rom-share"]
        params = {"server": "newserver", "share": "Games", "username": "couch", "password": "s3cret"}
        with (
            mock.patch.dict(os.environ, {"HTPC_SUITE_PARTS_LOG": str(log), "HTPC_SUITE_ASKED_BY": "HTPC Settings"}),
            mock.patch.object(core, "ROM_SHARE_LINK", link),
            mock.patch.object(core, "SHARE_DETAILS", tmp / "rom-share.json"),
            mock.patch.object(core, "LEDGER", tmp / "ledger.json"),
            mock.patch.object(core, "install_needs"),
            mock.patch.object(core, "check"),
            mock.patch.object(core, "check_share_sign_in", side_effect=core.SuiteError("refused s3cret")) as sign_in,
        ):
            with self.assertRaises(core.SuiteError):
                core.set_state(part, True, params, True)
            self.assertEqual(core.share_target(), "\\\\fileserver\\ROMs")
            sign_in.side_effect = None
            with mock.patch.object(core.os, "rename", side_effect=OSError("in use")), self.assertRaises(OSError):
                core.set_state(part, True, params, True)
            self.assertEqual(core.share_target(), "\\\\fileserver\\ROMs")
            core.set_state(part, True, params, True)
            self.assertEqual(core.share_target(), "\\\\newserver\\Games")
            self.assertFalse((tmp / "roms-share.new").is_symlink())
        said = log.read_text(encoding="utf-8")
        self.assertIn("rom-share on: started from HTPC Settings", said)
        self.assertIn("rom-share on: failed, SuiteError: refused (hidden)", said)
        self.assertIn("rom-share on: done", said)
        self.assertNotIn("s3cret", said)

    def test_suite_counts_commits_it_is_behind(self):
        core = self.load_as("win32")
        tmp = Path(tempfile.mkdtemp())
        (tmp / "source.json").write_text('{"repo": "C:/htpc", "commit": "abc"}', encoding="utf-8-sig")
        calls = []

        def git(repo, *args, **kw):
            calls.append(args)
            return mock.Mock(stdout="3\n" if args[0] == "rev-list" else "")

        with mock.patch.object(core, "SOURCE", tmp / "source.json"), mock.patch.object(core, "git", side_effect=git):
            self.assertEqual(core.suite_behind(), 3)
        self.assertEqual(calls[-2:], [("fetch", "--quiet", "--tags", "--force"), ("rev-list", "--count", "HEAD", "@{u}", "^abc")])

    def test_suite_without_a_recorded_checkout_says_so(self):
        core = self.load_as("win32")
        with mock.patch.object(core, "SOURCE", Path(tempfile.mkdtemp()) / "missing.json"):
            with self.assertRaisesRegex(core.SuiteError, "git clone"):
                core.suite_behind()

    def test_git_never_asks_for_a_login(self):
        core = self.load_as("win32")
        with mock.patch.object(core, "which", return_value="git"), mock.patch.object(core, "check") as check:
            core.git("C:/htpc", "fetch")
        env = check.call_args.kwargs["env"]
        self.assertEqual((env["GIT_TERMINAL_PROMPT"], env["GCM_INTERACTIVE"]), ("0", "never"))

    def test_share_names_are_checked(self):
        core = self.load_as("win32")
        self.assertTrue(core.valid_share("fileserver", "ROMs"))
        self.assertFalse(core.valid_share("file server", "ROMs"))
        self.assertFalse(core.valid_share("fileserver", "../x"))

    def test_a_pasted_share_path_fills_both_boxes_and_bad_details_are_named(self):
        core = self.load_as("win32")
        for path in ("\\\\mynas\\ROMs", "//mynas/ROMs/", "smb://mynas/ROMs"):
            self.assertEqual(core.split_share({"server": path, "share": ""}), {"server": "mynas", "share": "ROMs"})
        self.assertEqual(core.split_share({"server": "mynas", "share": "ROMs"}), {"server": "mynas", "share": "ROMs"})
        self.assertIsNone(core.share_problem({"server": "\\\\mynas\\ROMs", "username": "PC\\sam"}))
        self.assertIn("Enter", core.share_problem({"server": "mynas", "share": "ROMs", "username": ""}))
        self.assertIn("network path", core.share_problem({"server": "my nas", "share": "ROMs", "username": "sam"}))
        self.assertIn("user name", core.share_problem({"server": "mynas", "share": "ROMs", "username": "jo ey"}))

    def test_the_shared_folder_asks_for_developer_mode_first_on_windows(self):
        core = self.load_as("win32")
        with mock.patch.object(core, "is_enabled", return_value=False):
            self.assertEqual(core.needed_first(core.BY_KEY["rom-share"]).key, "developer-mode")
        with mock.patch.object(core, "is_enabled", return_value=True):
            self.assertIsNone(core.needed_first(core.BY_KEY["rom-share"]))

    def test_share_sign_in_names_what_the_server_turned_down(self):
        core = self.load_as("linux")
        replies = {
            "session setup failed: NT_STATUS_LOGON_FAILURE": core.SIGN_IN_REFUSED,
            "tree connect failed: NT_STATUS_BAD_NETWORK_NAME": core.NO_SHARE,
            "do_connect: Connection to 192.0.2.1 failed (Error NT_STATUS_IO_TIMEOUT)": core.NO_SERVER,
        }
        with mock.patch.object(core.shutil, "which", return_value="/usr/bin/smbclient"), mock.patch.object(core, "run") as run:
            for reply, message in replies.items():
                run.return_value = subprocess.CompletedProcess([], 1, "", reply)
                with self.assertRaises(core.SuiteError) as raised:
                    core.check_share_sign_in("mynas", "ROMs", "sam", "secret")
                self.assertEqual(str(raised.exception), message)
                self.assertNotIn("secret", " ".join(run.call_args.args[0]))
            run.return_value = subprocess.CompletedProcess([], 0, "", "")
            core.check_share_sign_in("mynas", "ROMs", "sam", "secret")

    def test_the_server_box_lists_online_pcs_and_the_checklist_follows_the_parts(self):
        core = self.load_as("linux")
        peers = {
            "a": {"DNSName": "share-pc.tail.ts.net.", "Online": True, "OS": "windows"},
            "b": {"DNSName": "gamepc.tail.ts.net.", "Online": False, "OS": "linux"},
            "c": {"DNSName": "phone.tail.ts.net.", "Online": True, "OS": "android"},
        }
        status = subprocess.CompletedProcess([], 0, json.dumps({"Peer": peers}), "")
        with mock.patch.object(core.shutil, "which", return_value="/usr/bin/tailscale"), mock.patch.object(core, "run", return_value=status):
            self.assertEqual(core.SHARE_PARAMS[0].choices(), ["share-pc"])
        steps = core.setup_steps({"rom-share": True})
        self.assertEqual([c.key for c, _ in steps], [k for k in core.SETUP_STEPS if k in core.BY_KEY])
        self.assertEqual([done for _, done in steps][:2], [True, False])


class ManifestMerge(unittest.TestCase):
    def test_new_version_merges_with_suite_edits(self):
        import suite_core

        base = (
            'roms = "~/Emulation/roms"\n\n[systems.gc]\ncategory = "GameCube"\n\n'
            '[[app]]\ntitle = "tv.sh"\nappid = 1\nwindows = { exe = "k.exe" }\n\n'
            '[[game]]\ntitle = "Old"\nsystem = "gc"\nappid = 2\n'
        )
        mine = (
            'roms = "D:/roms"\n\n[systems.gc]\ncategory = "GameCube"\n\n'
            '[[app]]\ntitle = "tv.sh"\nappid = 1\nwindows = { exe = "k.exe" }\nsgdb = 9\n\n'
            '[[game]]\ntitle = "Old"\nsystem = "gc"\nappid = 2\n\n'
            '[[game]]\ntitle = "Found on the share"\nsystem = "gc"\nappid = 3\n'
        )
        new = (
            'roms = "~/Emulation/roms"\n\n[systems.gc]\ncategory = "GameCube"\nfolder = "gc"\n\n'
            '[[app]]\ntitle = "tv"\nappid = 1\nwindows = { exe = "k.exe", options = "-A" }\n\n'
            '[[game]]\ntitle = "Old"\nsystem = "gc"\nappid = 2\n\n'
            '[[game]]\ntitle = "New in the repo"\nsystem = "gc"\nappid = 4\n'
        )
        merged = suite_core.merge_toml(base, mine, new)
        self.assertIn('roms = "D:/roms"', merged)
        self.assertIn('[systems.gc]\ncategory = "GameCube"\nfolder = "gc"', merged)
        self.assertIn('[[app]]\ntitle = "tv"\nappid = 1\nwindows = { exe = "k.exe", options = "-A" }\nsgdb = 9\n', merged)
        self.assertEqual(merged.count("appid = 1"), 1)
        self.assertIn('title = "New in the repo"', merged)
        self.assertIn('title = "Found on the share"', merged)
        self.assertEqual(suite_core.merge_toml(base, base, new), new)


@unittest.skipUnless(sys.platform == "win32", "uses the Windows registry")
class GameBarOff(unittest.TestCase):
    def test_values_are_set_and_put_back(self):
        import winreg

        import suite_core

        path = r"Software\htpc-suite-test"
        values = ((path, "Kept", 0), (path, "New", 0))
        c = suite_core.Component("t", "T", "", "System", None, suite_core.Spec("registry", files=values))
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "Kept", 0, winreg.REG_DWORD, 1)
        ledger = Path(tempfile.mkdtemp()) / "ledger.json"
        try:
            with mock.patch.object(suite_core, "LEDGER", ledger):
                self.assertFalse(suite_core.Registry.state(c))
                suite_core.Registry.enable(c, {})
                self.assertTrue(suite_core.Registry.state(c))
                suite_core.Registry.disable(c)
                self.assertEqual(suite_core.Registry.read(path, "Kept"), 1)
                self.assertIsNone(suite_core.Registry.read(path, "New"))
        finally:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)

    def test_link_handler_strings_are_set_and_their_new_keys_removed(self):
        import winreg

        import suite_core

        path = r"Software\htpc-suite-test"
        values = ((path, "URL Protocol", ""), (path + r"\shell\open\command", "", '"C:\\x.exe"'))
        c = suite_core.Component("t", "T", "", "System", None, suite_core.Spec("registry", files=values))
        winreg.CloseKey(winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE))
        ledger = Path(tempfile.mkdtemp()) / "ledger.json"
        try:
            with mock.patch.object(suite_core, "LEDGER", ledger):
                suite_core.Registry.enable(c, {})
                self.assertTrue(suite_core.Registry.state(c))
                self.assertEqual(suite_core.Registry.read(path + r"\shell\open\command", ""), '"C:\\x.exe"')
                suite_core.Registry.disable(c)
                self.assertFalse(suite_core.Registry.exists(path + r"\shell"))
                self.assertTrue(suite_core.Registry.exists(path))
                self.assertIsNone(suite_core.Registry.read(path, "URL Protocol"))
        finally:
            for sub in (r"\shell\open\command", r"\shell\open", r"\shell", ""):
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path + sub)
                except OSError:
                    pass


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "needs PySide6")
@unittest.skipIf(sys.platform == "win32", "evdev is Linux only")
class RiskyProcedures(unittest.TestCase):
    def repo(self, tmp):
        import subprocess

        def sh(*args, cwd=tmp):
            return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

        sh("git", "init", "-q", "-b", "main")
        sh("git", "config", "user.email", "t@example.invalid")
        sh("git", "config", "user.name", "t")
        (tmp / "f").write_text("old")
        sh("git", "add", "f")
        sh("git", "commit", "-qm", "old")
        old = sh("git", "rev-parse", "HEAD")
        (tmp / "f").write_text("new")
        sh("git", "commit", "-qam", "new")
        return old, sh("git", "rev-parse", "HEAD"), sh

    def guard_plan(self, tmp, repo, old, new, command):
        plan = tmp / "plan.json"
        plan.write_text(
            json.dumps(
                {
                    "repos": [{"repo": str(repo), "branch": "main", "from": old, "to": new}],
                    "command": command,
                    "health": [sys.executable, "-c", ""],
                    "log": str(tmp / "log"),
                    "result": str(tmp / "result"),
                    "skip": str(tmp / "skip.json"),
                    "events": str(tmp / "events.jsonl"),
                }
            )
        )
        return plan

    def test_a_failed_update_goes_back_and_is_not_offered_again(self):
        import update_guard

        tmp = Path(tempfile.mkdtemp())
        repo = tmp / "repo"
        repo.mkdir()
        old, new, _ = self.repo(repo)
        # The installer fails on the new version and works once the checkout is back on the old one
        code = "import pathlib, sys; sys.exit(pathlib.Path(sys.argv[1]).read_text() == 'new')"
        plan = self.guard_plan(tmp, repo, old, new, [sys.executable, "-c", code, str(repo / "f")])
        with mock.patch("shutil.which", return_value=None):
            self.assertEqual(update_guard.main(plan), 1)
        self.assertEqual((repo / "f").read_text(), "old")
        self.assertIn("went back", (tmp / "result").read_text())
        event = json.loads((tmp / "events.jsonl").read_text())
        self.assertIsNone(event["session"])
        self.assertIn("went back", event["detail"])
        self.assertEqual(json.loads((tmp / "skip.json").read_text()), {str(repo): new})

    def test_an_update_stopped_for_a_password_or_restart_goes_back_and_is_offered_again(self):
        import update_guard

        for code, words in ((75, "password"), (76, "Restart")):
            with self.subTest(code=code):
                tmp = Path(tempfile.mkdtemp())
                repo = tmp / "repo"
                repo.mkdir()
                old, new, _ = self.repo(repo)
                script = f"import pathlib, sys; sys.exit({code} if pathlib.Path(sys.argv[1]).read_text() == 'new' else 0)"
                plan = self.guard_plan(tmp, repo, old, new, [sys.executable, "-c", script, str(repo / "f")])
                with mock.patch("shutil.which", return_value=None):
                    self.assertEqual(update_guard.main(plan), 1)
                self.assertEqual((repo / "f").read_text(), "old")
                self.assertFalse((tmp / "skip.json").exists())
                self.assertIn(words, (tmp / "result").read_text())
                self.assertIn(words, json.loads((tmp / "events.jsonl").read_text())["detail"])

    def test_the_installer_exits_with_the_codes_the_guard_retries(self):
        import update_guard

        install = (Path(__file__).resolve().parents[3] / "linux" / "install.sh").read_text()
        codes = {int(c) for c in re.findall(r"^EXIT_(?:NO_PASSWORD|RESTART_FIRST)=(\d+)$", install, re.M)}
        self.assertEqual(codes, set(update_guard.RETRY_REASONS))

    def test_a_good_update_stays(self):
        import update_guard

        tmp = Path(tempfile.mkdtemp())
        repo = tmp / "repo"
        repo.mkdir()
        old, new, _ = self.repo(repo)
        plan = self.guard_plan(tmp, repo, old, new, [sys.executable, "-c", ""])
        self.assertEqual(update_guard.main(plan), 0)
        self.assertEqual((repo / "f").read_text(), "new")
        self.assertFalse((tmp / "skip.json").exists())
        self.assertFalse((tmp / "events.jsonl").exists())

    def test_a_checkout_moved_since_the_update_is_left_alone(self):
        import update_guard

        tmp = Path(tempfile.mkdtemp())
        repo = tmp / "repo"
        repo.mkdir()
        old, new, sh = self.repo(repo)
        (repo / "f").write_text("later")
        sh("git", "commit", "-qam", "later", cwd=repo)
        self.assertEqual(update_guard.move_back({"repos": [{"repo": str(repo), "branch": "main", "from": old, "to": new}]}), {})
        self.assertEqual((repo / "f").read_text(), "later")

    def test_a_failed_build_update_puts_the_previous_build_back(self):
        import update_guard

        for code, kept in ((1, "old"), (0, "new")):
            with self.subTest(code=code):
                tmp = Path(tempfile.mkdtemp())
                source, old = tmp / "source", tmp / "source.old"
                for folder, text in ((source, "new"), (old, "old")):
                    folder.mkdir()
                    (folder / "f").write_text(text)
                plan = self.guard_plan(tmp, source, "", "", [sys.executable, "-c", f"import sys; sys.exit({code})"])
                data = json.loads(plan.read_text())
                data.update(repos=[], swap={"dir": str(source), "old": str(old), "to": "abc"})
                plan.write_text(json.dumps(data))
                with mock.patch("shutil.which", return_value=None):
                    self.assertEqual(update_guard.main(plan), code and 1)
                self.assertEqual((source / "f").read_text(), kept)
                self.assertFalse(old.exists())
                if code:
                    self.assertEqual(json.loads((tmp / "skip.json").read_text()), {str(source): "abc"})

    def test_a_build_is_behind_only_when_its_channel_has_a_newer_one(self):
        import suite_core as core

        src = {"repo": "/s", "commit": "aaa", "build": {"count": 10}}
        cases = (({"commit": "bbb", "count": 14}, {}, 4), ({"commit": "aaa", "count": 10}, {}, 0), ({"commit": "ccc", "count": 8}, {}, 0))
        cases += (({"commit": "bbb", "count": 14}, {"/s": "bbb"}, 0),)
        own = {"repo": str(core.SHARE / "source"), "commit": "aaa"}
        self.assertTrue(core.from_builds(own))
        self.assertFalse(core.from_builds({"repo": "/home/someone/htpc", "commit": "aaa"}))
        with mock.patch.object(core, "fetch_json", return_value={"commit": "bbb", "count": 14}), mock.patch.object(core, "git") as git:
            git.return_value.stdout = "11\n"
            self.assertEqual(core.build_behind(own), 3)
        for info, skip, want in cases:
            with self.subTest(info=info, skip=skip):
                with mock.patch.object(core, "fetch_json", return_value=info), mock.patch.object(core, "read_json", return_value=skip):
                    self.assertEqual(core.build_behind(src), want)

    @unittest.skipUnless(shutil.which("ssh-keygen"), "needs ssh-keygen")
    def test_a_build_unpacks_only_when_a_release_key_signed_it(self):
        import suite_core as core

        tmp = Path(tempfile.mkdtemp())
        files = tmp / "files"
        files.mkdir()
        (files / "BUILD.json").write_text('{"commit": "abc"}')
        archive = tmp / core.SUITE_ARCHIVE
        with tarfile.open(archive, "w:gz") as out:
            out.add(files / "BUILD.json", "BUILD.json")
        for name in ("trusted", "other"):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(tmp / name)], check=True)
        signers = tmp / "signers"
        signers.write_text("htpc-ci-release " + (tmp / "trusted.pub").read_text())
        for key, good in (("trusted", True), ("other", False)):
            with self.subTest(key=key):
                sig = Path(str(archive) + ".sig")
                sig.unlink(missing_ok=True)
                subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(tmp / key), "-n", "htpc-suite", str(archive)], check=True)

                def fake_download(url, dest, *args, **kw):
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy(sig if url.endswith(".sig") else archive, dest)

                with (
                    mock.patch.object(core, "SHARE", tmp),
                    mock.patch.object(core, "RELEASE_SIGNERS", signers),
                    mock.patch.object(core, "download", fake_download),
                ):
                    if good:
                        new = core.fetch_build(str(tmp / "source"))
                        self.assertEqual(json.loads((new / "BUILD.json").read_text())["commit"], "abc")
                    else:
                        with self.assertRaises(core.SuiteError):
                            core.fetch_build(str(tmp / "source"))

    def test_backups_keep_each_saves_newest_few_however_old(self):
        import save_sync

        tmp = Path(tempfile.mkdtemp())
        old = time.time() - 90 * 86400
        for n in range(8):
            run = tmp / f"2026-01-0{n + 1}_000000"
            touch(run / "psx/card.mcd", str(n))
            if n == 0:
                touch(run / "gba/only.srm", "only")
            os.utime(run, (old, old))
        with mock.patch.object(save_sync, "BACKUPS", tmp):
            save_sync.prune_backups()
        self.assertEqual(len(list(tmp.glob("*/psx/card.mcd"))), 5)
        self.assertFalse((tmp / "2026-01-03_000000").exists())
        self.assertTrue((tmp / "2026-01-08_000000/psx/card.mcd").exists())
        self.assertEqual((tmp / "2026-01-01_000000/gba/only.srm").read_text(), "only")

    def test_a_replaced_file_is_flushed_before_and_after_the_rename(self):
        import suite_common

        tmp = Path(tempfile.mkdtemp())
        (tmp / "a.tmp").write_text("new")
        with mock.patch.object(suite_common.os, "fsync", wraps=os.fsync) as sync:
            suite_common.durable_replace(tmp / "a.tmp", tmp / "a")
        self.assertEqual((tmp / "a").read_text(), "new")
        self.assertEqual(sync.call_count, 1 if os.name == "nt" else 2)

    @unittest.skipUnless(shutil.which("ssh-keygen") and sys.platform != "win32", "needs ssh-keygen")
    def test_stable_needs_a_tag_signed_by_a_listed_key(self):
        import subprocess

        import suite_core as core

        tmp = Path(tempfile.mkdtemp())
        repo = tmp / "repo"
        repo.mkdir()
        _, _, sh = self.repo(repo)
        sh("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(tmp / "key"), cwd=tmp)
        pub = " ".join((tmp / "key.pub").read_text().split()[:2])
        signers = tmp / "signers"
        signers.write_text(f"# keys\nrelease {pub}\n")
        sh("git", "branch", "-m", "stable", cwd=repo)
        sh("git", "update-ref", "refs/remotes/origin/stable", "HEAD", cwd=repo)
        sh("git", "tag", "-a", "v9.9.9", "-m", "unsigned", cwd=repo)
        with (
            mock.patch.object(core, "RELEASE_SIGNERS", signers),
            mock.patch.object(core, "update_channel", return_value="stable"),
        ):
            with self.assertRaisesRegex(core.SuiteError, "isn't signed"):
                core.check_release_signature(str(repo))
            sh("git", "tag", "-d", "v9.9.9", cwd=repo)
            subprocess.run(
                ["git", "-c", "gpg.format=ssh", "-c", f"user.signingkey={tmp / 'key.pub'}", "tag", "-s", "v9.9.9", "-m", "signed"],
                cwd=repo,
                check=True,
                capture_output=True,
            )
            core.check_release_signature(str(repo))

    @unittest.skipUnless(sys.platform != "win32" and shutil.which("bash"), "the root helper is Linux only")
    def test_an_update_moves_the_old_hotspot_over_without_cutting_the_wifi(self):
        helper = (HERE.parents[1] / "linux/suite/htpc-suite-helper").read_text(encoding="utf-8")
        # The helper, its service and the suite look at one switch, in a folder the user can open
        switch = "/usr/local/share/htpc-suite/phone-hotspot-on"
        self.assertIn("\nSHARE=/usr/local/share/htpc-suite\n", helper)
        self.assertIn("\nHOTSPOT_ON=$SHARE/phone-hotspot-on\n", helper)
        unit = (HERE.parents[1] / "linux/systemd-system/htpc-phone-hotspot.service").read_text(encoding="utf-8")
        self.assertIn(f"ExecCondition=/usr/bin/test -e {switch}\n", unit)
        self.assertIn(f'HELPER_ON = Path("{switch}")', (HERE.parents[1] / "shared/suite/phone_hotspot.py").read_text(encoding="utf-8"))
        refresh = re.search(r"^    refresh\).*?^        ;;", helper, re.M | re.S)[0]
        self.assertIn("(migrate_phone_hotspot) || true", refresh)
        names = ("owned", "own", "disown_path", "phone_hotspot", "migrate_phone_hotspot")
        functions = "\n".join(re.search(rf"^{name}\(\) (\{{.*?^\}}|\{{[^\n]*\}}$)", helper, re.M | re.S)[0] for name in names)
        for had_rule, operstate, deleted in ((True, "up", False), (True, "down", True), (False, "down", False)):
            with self.subTest(had_rule=had_rule, operstate=operstate), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                rule = root / "etc/udev/rules.d/70-htpc-phone-hotspot.rules"
                interface = root / "net/htpcap0"
                rule.parent.mkdir(parents=True)
                interface.mkdir(parents=True)
                (interface / "operstate").write_text(operstate + "\n")
                (root / "owned").write_text("/another/file\n" + (f"{rule}\n" if had_rule else ""))
                if had_rule:
                    rule.write_text("old rule\n")
                # Every path is moved into the test's folder and every command that would reach the PC is a stub
                body = functions.replace("/etc/", f"{root}/etc/").replace("/sys/class/net/", f"{root}/net/")
                stubs = f'iw() {{ echo "$*" >> "{root}/iw"; }}\nudevadm() {{ :; }}\nsystemctl() {{ :; }}\nfirewall-cmd() {{ :; }}\nfile() {{ :; }}\n'
                script = f'set -euo pipefail\nOWNED="{root}/owned"\nHOTSPOT_ON="{root}/on"\nPHONE_ZONE=zone\n{stubs}{body}\nmigrate_phone_hotspot\n'
                subprocess.run(["bash", "-c", script], check=True, capture_output=True, text=True)
                self.assertFalse(rule.exists())
                self.assertEqual((root / "owned").read_text(), "/another/file\n")
                self.assertEqual((root / "on").exists(), had_rule)
                self.assertEqual((root / "iw").exists(), deleted)

    def test_sunshine_may_make_the_phones_motion_controller(self):
        linux = HERE.parents[1] / "linux"
        rule = (linux / "udev/70-htpc-motion.rules").read_text(encoding="utf-8")
        self.assertRegex(rule, r'(?m)^KERNEL=="uhid",.*TAG\+="uaccess"')
        # Turning the part on and an update both have to reach the device, which is in the misc subsystem
        helper = (linux / "suite/htpc-suite-helper").read_text(encoding="utf-8")
        self.assertRegex(helper, r"(?m)^ +motion\) .*70-htpc-motion\.rules; reload_udev .*\bmisc\b")
        refresh = re.search(r"^    refresh\).*?^        ;;", helper, re.M | re.S)[0]
        self.assertRegex(refresh, r"reload_udev .*\bmisc\b")

    @unittest.skipUnless(sys.platform != "win32" and shutil.which("bash"), "the Linux installer needs bash")
    def test_an_update_restarts_the_tray_app_and_leaves_a_games_phone_network(self):
        script = (HERE.parents[1] / "linux/install.sh").read_text(encoding="utf-8")
        function = re.search(r"^tray_pids\(\) \{.*\}$", script, re.M)[0]
        for running, expected in (
            ("11 python3 /s/htpc_suite.py --hidden\n12 python3 /s/htpc_suite.py --phone-hotspot\n13 python3 /s/htpc_suite.py --pair-code", "11"),
            ("14 python3 /s/htpc_suite.py", "14"),
            ("12 python3 /s/htpc_suite.py --phone-hotspot", ""),
        ):
            with self.subTest(running=running):
                code = f"set -euo pipefail\npgrep() {{ printf '%s\\n' '{running}'; }}\n{function}\ntray_pids"
                done = subprocess.run(["bash", "-c", code], capture_output=True, text=True, env=dict(os.environ, USER="me"))
                self.assertEqual(done.stdout.strip(), expected)
                self.assertEqual(done.returncode == 0, bool(expected))

    def test_the_helper_pins_what_it_installs_as_root(self):
        helper = (HERE.parents[1] / "linux/suite/htpc-suite-helper").read_text(encoding="utf-8")
        # Azahar is pinned by its signing key, and the release to install is a plain suite file
        self.assertRegex(helper, r"(?m)^BUILD_SIGNER='azahar-htpc,cemu-htpc,melonds-htpc,sunshine-htpc ssh-ed25519 [A-Za-z0-9+/]{68}'$")
        pins = (HERE.parents[1] / "shared/suite/release-pins").read_text(encoding="utf-8")
        self.assertRegex(pins, r"(?m)^azahar \d+\.\d+(\.\d+)?(-[a-z]+\d+)?-htpc\d+$")
        self.assertRegex(pins, r"(?m)^sunshine \d+\.\d+\.\d+-htpc\d+$")
        self.assertNotIn("releases/latest", helper)
        self.assertNotIn('bash "$script"', helper)

    @unittest.skipUnless(sys.platform != "win32" and shutil.which("awk"), "the phone screen script is Linux only")
    def test_the_phone_screen_finds_a_virtual_screen_and_skips_a_disabled_one(self):
        script = (HERE.parents[1] / "linux/bin/ds-phone-screen").read_text(encoding="utf-8")
        fn = re.search(r"^bottom_output\(\) \{.*?^\}", script, re.M | re.S)[0]
        self.assertIn("|| echo 1920; }", re.search(r"^beside\(\).*$", script, re.M)[0])
        # kscreen-doctor -o as Plasma prints it, a virtual screen saying "disable unsupported" instead of enabled
        listing = (
            "Output: 1 Virtual-dsbottom 9e48\n\tdisable unsupported\n\tconnected\n\tGeometry: 1920,0 768x1024\n"
            "Output: 2 HDMI-A-1 eb13\n\tenabled\n\tGeometry: 0,0 1920x1080\n"
            "Output: 3 eDP-1 98fa\n\tdisabled\n\tGeometry: 1920,0 1920x1080\n"
        )

        def bottom(text, beside=1920):
            run = f'kscreen-doctor() {{ printf "%s" "$LISTING"; }}\nbeside() {{ echo {beside}; }}\n{fn}\nbottom_output'
            env = {**os.environ, "LISTING": text}
            return subprocess.run(["bash", "-c", run], env=env, capture_output=True, text=True).stdout.strip()

        self.assertEqual(bottom(listing), "Virtual-dsbottom 768x1024")
        # Beside a 1080p TV at 150%
        self.assertEqual(bottom(listing.replace("1920,0 768", "1280,0 768"), 1280), "Virtual-dsbottom 768x1024")
        self.assertEqual(bottom(listing.split("Output: 2")[0].replace("disable unsupported", "disabled")), "")

    @unittest.skipUnless(sys.platform != "win32", "the phone screen script is Linux only")
    def test_sunshine_gets_the_phone_hotspot_only_while_it_is_on(self):
        import phone_hotspot

        script = (HERE.parents[1] / "linux/bin/ds-phone-screen").read_text(encoding="utf-8")
        self.assertIn(f"hotspot_on={phone_hotspot.HELPER_ON}\n", script)
        block = re.search(r'^ +if \[ -e "\$hotspot_on" \].*?^ +fi$', script, re.M | re.S)[0]
        with tempfile.TemporaryDirectory() as d:

            def lines():
                run = f'hotspot_settings="{d}"\nhotspot_on="{d}/on"\n{block}'
                return subprocess.run(["bash", "-c", run], capture_output=True, text=True).stdout.splitlines()

            self.assertEqual(lines(), [])
            Path(d, "on").touch()
            self.assertEqual(lines(), [f"hotspot_file = {d}/hotspot.json", f"hotspot_address = {phone_hotspot.ADDRESS}"])
            Path(d, "hotspot-off").touch()
            self.assertEqual(lines(), [])

    @unittest.skipUnless(sys.platform != "win32", "the phone screen script is Linux only")
    def test_a_tap_on_the_phone_leaves_the_main_screen_active(self):
        script = (HERE.parents[1] / "linux/bin/ds-phone-screen").read_text(encoding="utf-8")
        fn = re.search(r"^keep_main_active\(\) \{.*?^\}", script, re.M | re.S)[0]
        self.assertIn('keep_main_active "$output"', script)
        with tempfile.TemporaryDirectory() as d:
            for active, switches in (("Virtual-dsbottom", 1), ("eDP-1", 0)):
                calls = Path(d, active)
                stub = (
                    'busctl() { case "$*" in *activeOutputName) printf \'s "%s"\\n\' "$ACTIVE";; '
                    '*invokeShortcut*"Switch to Screen 0") echo switch >> "$CALLS";; esac; }'
                )
                env = {**os.environ, "ACTIVE": active, "CALLS": str(calls)}
                run = f"{stub}\n{fn}\nkeep_main_active Virtual-dsbottom"
                subprocess.run(["bash", "-c", run], env=env, check=True)
                self.assertEqual(calls.read_text().count("switch") if calls.exists() else 0, switches)

    @unittest.skipUnless(sys.platform != "win32", "the bottom screen script is Linux only")
    def test_the_bottom_screen_puts_back_an_azahar_layout_saved_as_a_variant(self):
        script = (HERE.parents[1] / "linux/bin/ds-bottom-screen").read_text(encoding="utf-8")
        fn = re.search(r"^set_azahar\(\) \{.*?^\}", script, re.M | re.S)[0]
        # Azahar 2127 writes numbers as Qt variants, with backslashes that sed would read as its own escapes
        original = "[Layout]\nlayout_option=@Variant(\\0\\0\\0\\x84\\0\\0\\0\\0\\0\\0\\0\\x5)\nlayout_option\\default=false\n"
        with tempfile.TemporaryDirectory() as d:
            ini = Path(d, "qt-config.ini")
            ini.write_text(original, encoding="utf-8")
            saved = re.search(r"(?m)^layout_option=(.*)$", original)[1]
            for value in ("1", saved):
                run = f'azahar="$1"\n{fn}\nset_azahar "$2"'
                subprocess.run(["bash", "-c", run, "t", str(ini), value], check=True)
                if value == "1":
                    self.assertIn("\nlayout_option=1\n", ini.read_text(encoding="utf-8"))
            self.assertEqual(ini.read_text(encoding="utf-8"), original)

    @unittest.skipUnless(sys.platform != "win32", "the bottom screen script is Linux only")
    def test_games_hear_the_phone_unless_the_owner_chose_a_microphone(self):
        script = (HERE.parents[1] / "linux/bin/ds-bottom-screen").read_text(encoding="utf-8")
        fns = "\n".join(re.search(rf"^{f}.*?^\}}", script, re.M | re.S)[0] for f in (r"set_mic\(\) \{", r"cemu_mic=.*?set_cemu_mic\(\) \{"))
        ini = "[Audio]\ninput_device=%s\ninput_device\\default=%s\nmic_input_device=Old\n"
        toml = '[Mic]\nWavPath = ""\nDevice = "%s"\nInputType = 1\n\n[Audio]\nDevice = ""\n'
        xml = "<content>\n    <Audio>\n        %s<TVVolume>50</TVVolume>\n    </Audio>\n</content>\n"
        with tempfile.TemporaryDirectory() as d:
            azahar, melon, cemu = Path(d, "qt-config.ini"), Path(d, "melonDS.toml"), Path(d, "settings.xml")

            def after(way):
                run = f'azahar="$1" melon="$2" cemu="$3"\n{fns}\nset_mic "$4"'
                subprocess.run(["bash", "-c", run, "t", str(azahar), str(melon), str(cemu), way], check=True)
                return tuple(f.read_text(encoding="utf-8") for f in (azahar, melon, cemu))

            phone = (
                ini % ("Phone microphone", "false"),
                toml % "Phone microphone",
                xml % "<InputDevice>htpc_phone_mic_in_mic</InputDevice>\n        ",
            )
            for empty in ("<InputDevice/>\n        ", "<InputDevice></InputDevice>\n        ", ""):
                defaults = (ini % ("Auto", "true"), toml % "", xml % empty)
                for f, text in zip((azahar, melon, cemu), defaults):
                    f.write_text(text, encoding="utf-8")
                self.assertEqual(after("on"), phone)
                self.assertEqual(after("on"), phone)
                self.assertEqual(after("off")[:2], defaults[:2])
                self.assertEqual(after("off")[2], xml % "<InputDevice></InputDevice>\n        ")
            chosen = (ini % ("Blue Yeti", "false"), toml % "Blue Yeti", xml % "<InputDevice>alsa_input.usb-Blue_Yeti</InputDevice>\n        ")
            for f, text in zip((azahar, melon, cemu), chosen):
                f.write_text(text, encoding="utf-8")
            self.assertEqual(after("on"), chosen)
            self.assertEqual(after("off"), chosen)

    @unittest.skipUnless(sys.platform != "win32", "the bottom screen script is Linux only")
    def test_3ds_games_see_the_phones_cameras_unless_the_owner_chose_one(self):
        root = HERE.parents[1]
        script = (root / "linux/bin/ds-bottom-screen").read_text(encoding="utf-8")
        fn = re.search(r"^set_cameras\(\) \{.*?^\}", script, re.M | re.S)[0]
        line = "camera_{0}_config={1}\ncamera_{0}_config\\default={3}\ncamera_{0}_name={2}\ncamera_{0}_name\\default={3}\n"

        def ini(*cameras):
            names = ("inner", "outer_left", "outer_right")
            return "[Camera]\n" + "".join(line.format(n, *c) for n, c in zip(names, cameras)) + "[Core]\nname=x\n"

        none, front, back = ("", "blank", "true"), ("front", "phone", "false"), ("back", "phone", "false")
        older = ("Phone front camera", "qt", "false"), ("Phone back camera", "qt", "false")
        webcam = ("HD User Facing", "qt", "false")
        with tempfile.TemporaryDirectory() as d:
            azahar = Path(d, "qt-config.ini")

            def after(start, way):
                azahar.write_text(start, encoding="utf-8")
                subprocess.run(["bash", "-c", f'azahar="$1"\n{fn}\nset_cameras "$2"', "t", str(azahar), way], check=True)
                return azahar.read_text(encoding="utf-8")

            phone, off = ini(front, back, back), ini(none, none, none)
            for start in (off, phone, ini(older[0], older[1], older[1])):
                self.assertEqual(after(start, "on"), phone)
                self.assertEqual(after(start, "off"), off)
            for way in ("on", "off"):
                self.assertEqual(after(ini(webcam, webcam, webcam), way), ini(webcam, webcam, webcam))

    @unittest.skipUnless(shutil.which("ssh-keygen"), "needs ssh-keygen")
    def test_a_pinned_program_installs_only_when_the_suites_key_signed_it(self):
        import suite_core as core

        with tempfile.TemporaryDirectory() as d:
            key, build = Path(d, "key"), Path(d, "azahar.zip")
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
            build.write_bytes(b"build")
            subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(key), "-n", "azahar-htpc", str(build)], check=True)
            signer = "azahar-htpc,sunshine-htpc " + " ".join(Path(f"{key}.pub").read_text().split()[:2])
            sig = Path(f"{build}.sig")
            with mock.patch.object(core, "build_signer", lambda: signer):
                self.assertTrue(core.signed_build(build, sig, "azahar-htpc"))
                self.assertFalse(core.signed_build(build, sig, "sunshine-htpc"))
                build.write_bytes(b"changed")
                self.assertFalse(core.signed_build(build, sig, "azahar-htpc"))

    @unittest.skipUnless(sys.platform != "win32" and shutil.which("ssh-keygen"), "needs ssh-keygen")
    def test_the_helper_installs_only_an_azahar_bundle_its_key_signed(self):
        helper = (HERE.parents[1] / "linux/suite/htpc-suite-helper").read_text(encoding="utf-8")
        fn = re.search(r"^azahar_signed\(\) \{.*?^\}", helper, re.M | re.S)[0]
        with tempfile.TemporaryDirectory() as d:
            key, other, bundle = Path(d, "key"), Path(d, "other"), Path(d, "azahar.flatpak")
            for k in (key, other):
                subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(k)], check=True)
            bundle.write_bytes(b"bundle")
            subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(key), "-n", "azahar-htpc", str(bundle)], check=True)
            signer = "azahar-htpc " + " ".join(Path(f"{key}.pub").read_text().split()[:2])

            def signed(signer_line, sig=f"{bundle}.sig"):
                script = f'BUILD_SIGNER=\'{signer_line}\'\n{fn}\nazahar_signed "$1" "$2"'
                return subprocess.run(["bash", "-c", script, "t", str(bundle), sig], capture_output=True).returncode == 0

            self.assertTrue(signed(signer))
            self.assertFalse(signed("azahar-htpc " + " ".join(Path(f"{other}.pub").read_text().split()[:2])))
            self.assertFalse(signed(signer, sig=str(Path(d, "missing.sig"))))
            bundle.write_bytes(b"changed")
            self.assertFalse(signed(signer))


class BannerPadPresses(unittest.TestCase):
    def test_a_button_or_dpad_press_counts_and_a_release_or_stick_does_not(self):
        import types

        import suite_gui

        # This covers the evdev path, which Windows replaces with XInput
        patcher = mock.patch.object(suite_gui.core, "WINDOWS", False)
        patcher.start()
        self.addCleanup(patcher.stop)
        ecodes = types.SimpleNamespace(EV_KEY=1, EV_ABS=3, ABS_HAT0X=16, ABS_HAT0Y=17)
        event = types.SimpleNamespace

        class Pad:
            def __init__(self, *batches):
                self.batches = list(batches)

            def read(self):
                batch = self.batches.pop(0)
                if isinstance(batch, Exception):
                    raise batch
                return batch

        pads = suite_gui.PadPresses.__new__(suite_gui.PadPresses)
        pads.evdev = types.SimpleNamespace(ecodes=ecodes)
        gone = Pad(OSError("unplugged"))
        pads.devices = [
            Pad(
                [event(type=1, code=304, value=0), event(type=3, code=0, value=-20000)],
                BlockingIOError(),
                [event(type=3, code=17, value=1)],
                [event(type=1, code=304, value=1)],
            ),
            gone,
        ]
        pads.buttons = {}
        self.assertFalse(pads.pressed())
        self.assertNotIn(gone, pads.devices)
        self.assertFalse(pads.pressed())
        self.assertTrue(pads.pressed())
        self.assertFalse(pads.x_pressed)
        self.assertTrue(pads.pressed())

    def test_the_dead_link_banner_removes_only_on_x(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import suite_gui

        suite_gui.QApplication.instance() or suite_gui.QApplication([])
        for x, starts in ((False, 0), (True, 1)):
            with mock.patch.object(suite_gui, "PadPresses") as pads, mock.patch.object(suite_gui.QProcess, "startDetached") as start:
                pads.return_value.found.return_value = True
                pads.return_value.pressed.return_value = True
                pads.return_value.x_pressed = x
                banner = suite_gui.Banner({"title": "t", "detail": "d", "steps": [], "remove_link": "/roms/gba/Zelda.gba"})
                banner.poll_pads()
                self.assertEqual(start.call_count, starts)


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "needs PySide6")
class BannerOverFullscreen(unittest.TestCase):
    def test_kde_wayland_runs_the_banner_as_its_own_x11_process(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import suite_gui

        suite_gui.QApplication.instance() or suite_gui.QApplication([])
        with mock.patch.object(suite_gui.core, "WINDOWS", False), mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1", "DISPLAY": ":0"}):
            self.assertTrue(suite_gui.separate_banner())
        with mock.patch.object(suite_gui.core, "WINDOWS", False), mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": ""}):
            self.assertFalse(suite_gui.separate_banner())
        event = {"title": "t", "detail": "d", "steps": [], "session": "s1"}
        banner = suite_gui.BannerProcess(event)
        self.assertEqual(banner.session, "s1")
        with mock.patch.object(banner.proc, "start") as start:
            banner.show()
        program, args = start.call_args.args
        self.assertEqual(args[1:], ["--banner", json.dumps(event)])
        self.assertTrue(args[0].endswith("suite_gui.py"))


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "needs PySide6")
class WhereThingsAre(unittest.TestCase):
    def test_every_listed_path_is_named_once(self):
        import suite_gui

        with mock.patch.object(suite_gui.core, "read_json", return_value={}):
            paths = suite_gui.important_paths()
        names = [name for _, name, _ in paths]
        self.assertEqual(len(names), len(set(names)))
        self.assertNotIn("Suite git checkout", names, "a checkout with no source record is left out")
        self.assertIn("Popup history", names)

    def test_paths_show_as_links_while_ctrl_is_held_and_open_only_on_ctrl_click(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import suite_gui
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QKeyEvent

        app = suite_gui.QApplication.instance() or suite_gui.QApplication([])
        window = suite_gui.SuitePaths(None)
        label = window.links[0][0]
        ctrl, none = suite_gui.Qt.KeyboardModifier.ControlModifier, suite_gui.Qt.KeyboardModifier.NoModifier
        self.assertIn("text-decoration: none", label.text())
        app.sendEvent(window, QKeyEvent(QEvent.Type.KeyPress, suite_gui.Qt.Key.Key_Control, ctrl))
        self.assertIn("text-decoration: underline", label.text())
        app.sendEvent(window, QKeyEvent(QEvent.Type.KeyRelease, suite_gui.Qt.Key.Key_Control, none))
        self.assertIn("text-decoration: none", label.text())
        opened = []
        with mock.patch.object(suite_gui.QDesktopServices, "openUrl", side_effect=opened.append):
            for held in (none, ctrl):
                with mock.patch.object(suite_gui.QApplication, "keyboardModifiers", return_value=held):
                    label.linkActivated.emit("file:///tmp")
        self.assertEqual([u.toString() for u in opened], ["file:///tmp"])
        window.close()

    def test_whats_new_shows_the_changelog_and_says_when_it_is_missing(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import suite_gui

        suite_gui.QApplication.instance() or suite_gui.QApplication([])
        window = suite_gui.Changelog(None)
        self.assertIn("Version 0.5.1", window.text.toPlainText())
        self.assertNotIn("# Changelog", window.text.toPlainText())
        window.close()

    def test_abxy_held_needs_all_four_on_one_pad(self):
        import types

        import suite_gui

        patcher = mock.patch.object(suite_gui.core, "WINDOWS", False)
        patcher.start()
        self.addCleanup(patcher.stop)
        pads = suite_gui.PadPresses.__new__(suite_gui.PadPresses)
        pads.evdev = types.SimpleNamespace(ecodes=types.SimpleNamespace(BTN_SOUTH=304, BTN_EAST=305, BTN_NORTH=307, BTN_WEST=308))
        one, other = mock.Mock(), mock.Mock()
        one.active_keys.return_value = [304, 305]
        other.active_keys.return_value = [307, 308]
        pads.devices = [one, other]
        self.assertFalse(pads.abxy_held())
        other.active_keys.return_value = [304, 305, 307, 308, 310]
        self.assertTrue(pads.abxy_held())

    @unittest.skipUnless(importlib.util.find_spec("segno"), "needs segno")
    def test_holding_abxy_hides_the_pairing_code_and_brings_it_back(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import suite_gui

        suite_gui.QApplication.instance() or suite_gui.QApplication([])
        core = suite_gui.core
        with (
            mock.patch.object(suite_gui, "PadPresses") as pads,
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(core, "SUNSHINE_CONFIG", Path(tmp)),
            mock.patch.object(core, "phone_pair_link", return_value="https://example.invalid/pair/") as link,
            mock.patch.object(core, "other_sunshine", return_value=False),
            mock.patch.object(suite_gui.time, "monotonic") as clock,
        ):
            log = Path(tmp) / "sunshine.log"
            log.write_text("CLIENT CONNECTED\n")
            pads.return_value.found.return_value = True
            code = suite_gui.PairCode()
            code.show()
            held = pads.return_value.abxy_held

            def hold(at, down=True):
                held.return_value = down
                clock.return_value = at
                code.poll_hold()

            hold(100)
            hold(103)
            self.assertTrue(code.isVisible())
            self.assertAlmostEqual(code.meter.progress, 0.75)
            hold(104)
            self.assertFalse(code.isVisible())
            hold(110)
            self.assertFalse(code.isVisible())
            self.assertFalse(code.corner.isVisible())
            hold(111, down=False)
            hold(120)
            hold(122)
            self.assertTrue(code.corner.isVisible())
            hold(124)
            self.assertTrue(code.isVisible())
            self.assertFalse(code.corner.isVisible())
            self.assertTrue(code.active)

            def bring_back(at):
                hold(at, down=False)
                hold(at + 1)
                hold(at + 5)
                self.assertTrue(code.isVisible())

            # A connection from before the code doesn't count, and a new one ends it, with a new link on its return
            code.check_connected()
            self.assertTrue(code.isVisible())
            with log.open("a") as f:
                f.write("CLIENT CONNECTED\n")
            code.check_connected()
            self.assertFalse(code.isVisible())
            self.assertFalse(code.active)
            bring_back(130)
            self.assertTrue(code.active)
            code.check_connected()
            self.assertTrue(code.isVisible())
            # So do the time running out and the close button
            code.expire.timeout.emit()
            self.assertFalse(code.isVisible())
            bring_back(140)
            self.assertTrue(code.active)
            code.close_button.click()
            self.assertFalse(code.isVisible())
            self.assertEqual(link.call_count, 3)
            # With no network to name in a code it says so
            link.side_effect = core.SuiteError("this PC has no network address")
            bring_back(150)
            self.assertIn("no network address", code.hint.text())
            self.assertFalse(code.active)
            code.close()

    @unittest.skipUnless(importlib.util.find_spec("segno"), "needs segno")
    def test_the_pairing_code_stays_hidden_when_its_switch_is_off(self):
        import suite_gui

        core = suite_gui.core
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(core, "NO_PAIR_CODE", Path(tmp) / "no-pair-code"):
            core.NO_PAIR_CODE.touch()
            with mock.patch.object(suite_gui, "QApplication") as app:
                self.assertEqual(suite_gui.pair_code_main(), 0)
            app.assert_not_called()

    def test_the_pairing_code_takes_the_pin_another_moonlight_shows(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import suite_gui

        suite_gui.QApplication.instance() or suite_gui.QApplication([])
        core = suite_gui.core
        with (
            mock.patch.object(suite_gui, "PadPresses"),
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(core, "SUNSHINE_CONFIG", Path(tmp)),
            mock.patch.object(core, "phone_pair_link", return_value="https://example.invalid/pair/"),
            mock.patch.object(core, "other_sunshine", return_value=False),
            mock.patch.object(core, "local_address", return_value="192.168.1.5"),
            mock.patch.object(core, "pair_phone") as pair,
            mock.patch.object(suite_gui.threading, "Thread") as thread,
        ):
            code = suite_gui.PairCode()
            code.pin_box.setText("1234")
            code.send_pin()
            thread.call_args.kwargs["target"]()
            pair.assert_called_once_with("1234")
            self.assertEqual(code.pin_box.text(), "")
            code.close()

    def test_controllers_that_connect_or_come_back_during_the_game_are_found(self):
        import types

        import suite_gui

        ecodes = types.SimpleNamespace(EV_KEY=1, BTN_SOUTH=304, BTN_EAST=305, BTN_NORTH=307, BTN_WEST=308)

        def device(_path):
            pad = mock.Mock()
            pad.capabilities.return_value = {1: [304]}
            pad.active_keys.return_value = [304, 305, 307, 308]
            return pad

        evdev = types.SimpleNamespace(ecodes=ecodes, list_devices=mock.Mock(return_value=[]), InputDevice=mock.Mock(side_effect=device))
        with mock.patch.object(suite_gui.core, "WINDOWS", False), mock.patch.dict(sys.modules, {"evdev": evdev}):
            pads = suite_gui.PadPresses()
            self.assertFalse(pads.found())
            evdev.list_devices.return_value = ["/dev/input/event9"]
            pads.refresh()
            self.assertTrue(pads.abxy_held())
            pads.refresh()
            evdev.InputDevice.assert_called_once()
            # It went to sleep and came back at the same path
            pads.devices[0].active_keys.side_effect = OSError("gone")
            self.assertFalse(pads.abxy_held())
            pads.refresh()
            self.assertTrue(pads.abxy_held())
        with mock.patch.object(suite_gui.core, "WINDOWS", True):
            pads.evdev, pads.xinput, pads.buttons = None, mock.Mock(), {}
            with mock.patch.object(pads, "read_slot", side_effect=lambda n: suite_gui.XINPUT_ABXY if n == 1 else None):
                self.assertFalse(pads.abxy_held())
                pads.refresh()
                self.assertTrue(pads.abxy_held())

        app = suite_gui.QApplication.instance() or suite_gui.QApplication([])
        self.addCleanup(lambda: app)
        with mock.patch.object(suite_gui.Changelog, "FILE", HERE / "no-such-changelog.md"):
            window = suite_gui.Changelog(None)
        self.assertIn("isn't on this PC", window.text.toPlainText())
        window.close()

    def test_both_installers_copy_the_changelog(self):
        self.assertTrue((HERE / "CHANGELOG.md").exists())
        for name in ("linux/install.sh", "windows/install.ps1"):
            self.assertIn("CHANGELOG.md", (HERE.parents[1] / name).read_text(encoding="utf-8"), name)


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "needs PySide6")
class ScreenFit(unittest.TestCase):
    def test_a_frame_shrinks_and_moves_inside_the_usable_area(self):
        import suite_gui

        area = (0, 0, 1280, 680)
        self.assertEqual(suite_gui.fit_rect((100, 50, 520, 760), area), (100, 0, 520, 680))
        self.assertEqual(suite_gui.fit_rect((1000, 600, 520, 300), area), (760, 380, 520, 300))
        self.assertEqual(suite_gui.fit_rect((-50, -20, 2000, 300), area), (0, 0, 1280, 300))
        # A second screen to the left keeps its own coordinates
        self.assertEqual(suite_gui.fit_rect((-3000, 10, 400, 300), (-1920, 0, 1920, 1040)), (-1920, 10, 400, 300))

    def test_a_window_bigger_than_the_screen_opens_inside_it(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import suite_gui

        app = suite_gui.QApplication.instance() or suite_gui.QApplication([])
        fit = suite_gui.ScreenFit(app)
        area = app.primaryScreen().availableGeometry()
        window = suite_gui.QWidget()
        window.resize(area.width() + 300, area.height() + 400)
        window.move(area.x() + area.width() // 2, area.y() + 50)
        window.show()
        app.processEvents()
        app.processEvents()
        frame = window.frameGeometry()
        self.assertTrue(area.contains(frame), f"{frame} is not inside {area}")
        window.close()
        app.removeEventFilter(fit)


@unittest.skipUnless(sys.platform == "win32", "Keep games on this PC was Windows only")
class RomKeep(unittest.TestCase):
    def setUp(self):
        import rom_keep
        import rom_stream

        self.rk, self.rs = rom_keep, rom_stream
        self.tmp = Path(tempfile.mkdtemp())
        self.share, self.kept, self.cache = self.tmp / "share", self.tmp / "kept", self.tmp / "cache"
        touch(self.share / "GC ROMs/Melee.iso", "melee")
        touch(self.share / "WiiU ROMs/Zelda [Game]/code/app.rpx", "code")
        touch(self.share / "WiiU ROMs/Zelda [Game]/meta/meta.xml", "meta")
        self.patches = [
            mock.patch.object(rom_keep, "KEPT", self.kept),
            mock.patch.object(rom_keep, "RECORD", self.kept / ".rec.json"),
            mock.patch.object(rom_keep, "ON", self.tmp / "on"),
            mock.patch.object(rom_stream, "SOURCE", self.share),
            mock.patch.object(rom_stream, "LOG", self.tmp / "log"),
        ]
        for p in self.patches:
            p.start()
        (self.tmp / "on").touch()
        # Copies as Keep games on this PC left them: laid out like the share, with each game's files recorded
        record = {}
        for rel in ("GC ROMs/Melee.iso", "WiiU ROMs/Zelda [Game]"):
            record[rel] = [list(f) for f in rom_stream.files_of(self.share, rel)]
            for f, _, _ in record[rel]:
                touch(self.kept / f, (self.share / f).read_text())
        rom_stream.write_json(self.kept / ".rec.json", record)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_kept_copies_stay_linked_until_the_cache_takes_them_over_without_downloading_again(self):
        self.assertEqual(self.rk.ready(), {"GC ROMs/Melee.iso", "WiiU ROMs/Zelda [Game]"})
        conf = {
            "share": str(self.share),
            "roms": str(self.tmp / "roms"),
            "kept_dir": str(self.kept),
            "kept": self.rk.ready(),
            "skip": [],
            "renames": {},
            "rule": [{"folder": "GC ROMs", "system": "gc", "match": ["*.iso"]}],
        }
        self.assertEqual(rom_links.plan(conf)[str(self.tmp / "roms/gc/Melee.iso")], str(self.kept / "GC ROMs/Melee.iso"))

        self.assertTrue(self.rk.move_into(self.cache))
        self.assertFalse(self.kept.exists())
        self.assertFalse((self.tmp / "on").exists())
        self.assertEqual(self.rk.ready(), set())
        # The cache takes them as finished games, so they play from disk with nothing to download
        stream = self.rs.Stream(self.share, self.cache, reserve=0, limit=1 << 30)
        stream.restore()
        self.assertTrue(stream.games["WiiU ROMs/Zelda [Game]"].done)
        fh = stream.open("/GC ROMs/Melee.iso", os.O_RDONLY)
        self.assertIsNone(stream.handles[fh][1], "a kept game opened the share")
        self.assertEqual(stream.read("/GC ROMs/Melee.iso", 100, 0, fh), b"melee")
        stream.release("/GC ROMs/Melee.iso", fh)
        for c in (c for g in stream.games.values() for c in g.copies.values()):
            c.close()

    def test_a_copy_that_cant_move_stays_where_it_is(self):
        real = shutil.move

        def move(src, dest):
            if "Melee" in str(src):
                raise PermissionError("it's open")
            return real(src, dest)

        with mock.patch.object(shutil, "move", move):
            self.assertFalse(self.rk.move_into(self.cache))
        self.assertTrue((self.kept / "GC ROMs/Melee.iso").exists())
        self.assertFalse((self.tmp / "on").exists())
        self.assertIn("left the copy of GC ROMs/Melee.iso", (self.tmp / "log").read_text())


class RomStreamWindows(unittest.TestCase):
    # Windows reads files as text unless told otherwise, which ends a read at the first 0x1A byte
    def test_reads_from_the_share_and_the_copy_keep_every_byte(self):
        import rom_stream

        data = bytes(range(256)) * 9000 + b"\r\n\x1a end"
        with tempfile.TemporaryDirectory() as d, mock.patch.object(rom_stream, "LOG", Path(d, "log")):
            share = Path(d, "share")
            (share / "GC ROMs").mkdir(parents=True)
            (share / "GC ROMs/Game.iso").write_bytes(data)
            stream = rom_stream.Stream(share, Path(d, "cache"), reserve=0, limit=1 << 30)
            fh = stream.open("/GC ROMs/Game.iso", os.O_RDONLY)
            self.assertEqual(stream.read("/GC ROMs/Game.iso", len(data) + 10, 0, fh), data)
            self.assertEqual(stream.read("/GC ROMs/Game.iso", 300, 1_000_000, fh), data[1_000_000:1_000_300])
            game = stream.games["GC ROMs/Game.iso"]
            stream.download(game)
            self.assertTrue(game.done)
            copy = game.copies["GC ROMs/Game.iso"]
            self.assertEqual(rom_stream.pread(copy.fd, len(data) + 10, 0), data)
            stream.release("/GC ROMs/Game.iso", fh)
            copy.close()
            self.assertTrue(stream.statfs("/")["f_blocks"] > 0)

    @unittest.skipUnless(sys.platform == "win32", "only Windows refuses to replace an open file")
    def test_a_file_another_program_is_reading_is_replaced_once_it_closes(self):
        import threading

        import suite_common

        tmp = Path(tempfile.mkdtemp())
        (tmp / "a").write_text("old")
        (tmp / "a.tmp").write_text("new")
        reader = open(tmp / "a")  # noqa: SIM115
        threading.Timer(0.1, reader.close).start()
        suite_common.durable_replace(tmp / "a.tmp", tmp / "a")
        self.assertEqual((tmp / "a").read_text(), "new")
        shutil.rmtree(tmp)

    @unittest.skipUnless(sys.platform == "win32", "WinFsp is Windows only")
    def test_winfsp_installs_only_from_the_pinned_download(self):
        import suite_core

        with mock.patch.object(suite_core, "RELEASE_PINS", Path(suite_core.__file__).with_name("release-pins")):
            version, name, digest = suite_core.winfsp_pin()
        self.assertEqual((version, len(digest)), ("2.2", 64))
        self.assertRegex(name, r"^winfsp-2\.2\.\d+\.msi$")
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(suite_core, "SHARE", Path(d)),
            mock.patch.object(suite_core, "winfsp_pin", return_value=(version, name, digest)),
            mock.patch.object(suite_core, "download", lambda url, dest: Path(dest).parent.mkdir(parents=True) or Path(dest).write_bytes(b"other")),
            mock.patch.object(suite_core, "elevate") as elevate,
        ):
            with self.assertRaisesRegex(suite_core.SuiteError, "checksum"):
                suite_core.install_winfsp()
            elevate.assert_not_called()
            self.assertFalse(Path(d, "downloads/winfsp.msi").exists())


@unittest.skipUnless(sys.platform == "win32", "the Windows motion server")
class MotionServer(unittest.TestCase):
    def setUp(self):
        import motion_server

        self.m = motion_server
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def client(self, kind, body):
        import zlib

        data = bytearray(b"DSUC" + struct.pack("<HHII", 1001, len(body) + 4, 0, 9) + struct.pack("<I", kind) + body)
        data[8:12] = struct.pack("<I", zlib.crc32(data))
        return bytes(data)

    def server_message(self, data):
        import zlib

        self.assertEqual(data[:4], b"DSUS")
        _, length, crc, _ = struct.unpack_from("<HHII", data, 4)
        self.assertEqual(len(data), 16 + length)
        blank = bytearray(data)
        blank[8:12] = bytes(4)
        self.assertEqual(zlib.crc32(blank), crc)
        return struct.unpack_from("<I", data, 16)[0], data[20:]

    def test_messages_have_the_sizes_and_checksums_clients_check(self):
        m = self.m
        self.assertEqual(m.parse(self.client(m.DATA, bytes(8))), (m.DATA, bytes(8)))
        broken = bytearray(self.client(m.DATA, bytes(8)))
        broken[-1] = 1
        self.assertIsNone(m.parse(bytes(broken)))
        self.assertIsNone(m.parse(b"DSUS" + bytes(20)))
        data = m.packet(m.DATA, m.data_body(0, 2, 7, 123, (0.0,) * 6), 5)
        # A data reply is 100 bytes, a port reply 32
        self.assertEqual(len(data), 100)
        self.assertEqual(len(m.packet(m.PORTS, m.slot_info(1, 1) + b"\0", 5)), 32)
        kind, body = self.server_message(data)
        self.assertEqual(kind, m.DATA)
        self.assertEqual(body[:4], bytes([0, 2, 2, 2]))
        self.assertEqual(struct.unpack_from("<I", body, 12)[0], 7)
        self.assertEqual(struct.unpack_from("<Q", body, 48)[0], 123)

    # Flat on a table SDL reads gravity as +Y; turning like a steering wheel is SDL's Z
    def test_motion_comes_out_the_way_azahar_and_cemu_read_dsu(self):
        ax, ay, az, pitch, yaw, roll = self.m.to_dsu((0.0, 9.80665, 0.0), (1.0, 0.0, -0.5))
        self.assertEqual((ax, az), (-0.0, -0.0))
        self.assertAlmostEqual(ay, -1.0)
        self.assertAlmostEqual(pitch, 57.29578, 4)
        self.assertEqual(yaw, -0.0)
        self.assertAlmostEqual(roll, 28.64789, 4)

    def test_a_request_names_every_slot_one_by_number_or_one_by_address(self):
        slots = self.m.requested_slots
        self.assertEqual(slots(bytes(8)), [0, 1, 2, 3])
        self.assertEqual(slots(bytes([1, 2]) + bytes(6)), [2])
        self.assertEqual(slots(bytes([2, 0]) + bytes(5) + bytes([2])), [1])
        self.assertEqual(slots(bytes([1, 9]) + bytes(6)), [])
        self.assertEqual(slots(b"\0"), [])

    # A game that streams to a phone pauses the server until it ends, even if it's killed first
    def test_only_a_running_game_holds_the_server_paused(self):
        with mock.patch.object(self.m, "PAUSED", self.tmp / "paused"):
            self.assertFalse(self.m.paused())
            (self.tmp / "paused").write_text(str(os.getpid()))
            self.assertTrue(self.m.paused())
            dead = subprocess.Popen([sys.executable, "-c", ""])
            dead.wait()
            (self.tmp / "paused").write_text(str(dead.pid))
            self.assertFalse(self.m.paused())
            self.m.resume()
            self.assertFalse((self.tmp / "paused").exists())

    def fake_sdl(self, pads):
        sdl = mock.Mock()
        sdl.gamepads.side_effect = lambda: list(pads)
        sdl.OpenGamepad.side_effect = lambda pad_id: f"pad{pad_id}"
        sdl.GamepadConnected.side_effect = lambda pad: int(pad[3:]) in pads
        sdl.GamepadHasSensor.side_effect = lambda pad, sensor: pad != "pad1"
        sdl.GetGamepadConnectionState.return_value = 2
        sdl.GetGamepadName.return_value = b"Pro Controller"
        sdl.read.side_effect = lambda pad, sensor: (0.0, 9.80665, 0.0) if sensor == 1 else (0.0, 0.0, 0.0)
        return sdl

    # Pads with motion fill the slots in order, an Xbox pad is passed over, and a pad that goes frees its slot
    def test_pads_with_motion_take_slots_and_data_goes_only_to_who_asks(self):
        pads = [1, 2, 3]
        sdl = self.fake_sdl(pads)
        server = self.m.Server(sdl, 5)
        server.sock = mock.Mock()
        with mock.patch.object(self.m, "LOG", self.tmp / "log"):
            server.refresh_pads()
            self.assertEqual([s and s[0] for s in server.slots], [2, 3, None, None])
            sdl.CloseGamepad.assert_called_once_with("pad1")

            server.answer(self.client(self.m.PORTS, struct.pack("<i", 2) + bytes([0, 2])), "app")
            replies = [self.server_message(c.args[0]) for c in server.sock.sendto.call_args_list]
            self.assertEqual([body[1] for _, body in replies], [2, 0])

            # Nobody asked, so no data and the sensors stay off
            server.sock.reset_mock()
            server.send_motion()
            server.sock.sendto.assert_not_called()
            sdl.SetGamepadSensorEnabled.assert_not_called()

            server.answer(self.client(self.m.DATA, bytes([1, 1]) + bytes(6)), "cemu")
            server.send_motion()
            sent = server.sock.sendto.call_args_list
            self.assertEqual([c.args[1] for c in sent], ["cemu"])
            _, body = self.server_message(sent[0].args[0])
            self.assertEqual(body[0], 1)
            self.assertAlmostEqual(struct.unpack_from("<f", body, 60)[0], -1.0)
            sdl.SetGamepadSensorEnabled.assert_any_call("pad3", 2, True)

            # A client that stops asking is dropped and the sensors go off
            with mock.patch.object(self.m.time, "monotonic", return_value=self.m.time.monotonic() + 10):
                server.send_motion()
            self.assertEqual(server.clients, {})
            sdl.SetGamepadSensorEnabled.assert_any_call("pad3", 2, False)

            pads.remove(2)
            server.refresh_pads()
            self.assertEqual([s and s[0] for s in server.slots], [None, 3, None, None])

    def test_the_server_makes_way_for_a_phone_stream_and_comes_back(self):
        server = self.m.Server(self.fake_sdl([]), 5)
        with (
            mock.patch.object(self.m, "LOG", self.tmp / "log"),
            mock.patch.object(self.m.socket.socket, "bind"),
        ):
            self.assertTrue(server.open_port())
            server.clients["app"] = {0: 1.0}
            server.close_port("a phone stream")
            self.assertIsNone(server.sock)
            self.assertEqual(server.clients, {})
        self.assertIn("a phone stream", (self.tmp / "log").read_text())

    def test_the_part_downloads_the_pinned_sdl_and_runs_at_sign_in(self):
        import suite_core as core

        c = core.BY_KEY["motion"]
        self.assertEqual(c.spec.kind, "motion-windows")
        with mock.patch.object(core, "RELEASE_PINS", HERE / "release-pins"):
            version, digest = core.sdl_pin()
        self.assertRegex(version, r"^3\.\d+\.\d+$")
        self.assertRegex(digest, r"^[0-9a-f]{64}$")
        command = core.MotionWindows.command()
        self.assertIn("motion_server.py", command)
        self.assertTrue(command.startswith('"'))


@unittest.skipUnless(sys.platform == "win32", "Winlogon automatic sign in")
class AutologinWindows(unittest.TestCase):
    def setUp(self):
        import suite_core

        self.core = suite_core
        self.c = suite_core.BY_KEY["autologin"]

    def test_each_kind_of_account_gets_the_name_winlogon_wants(self):
        name = self.core.sign_in_name
        self.assertEqual(name("PC\\sam", lambda user: None), ("sam", "PC"))
        self.assertEqual(name("CORP\\sam", lambda user: None), ("sam", "CORP"))
        self.assertEqual(name("PC\\sam", lambda user: "sam@example.com"), ("sam@example.com", ""))
        with self.assertRaisesRegex(self.core.SuiteError, "work or school"):
            name("AzureAD\\SamSmith", lambda user: None)
        # This PC's own account is found, whichever kind it is
        user, domain = self.core.sign_in_account()
        self.assertTrue(user)

    def test_it_is_on_only_for_this_account(self):
        values = {"AutoAdminLogon": "1", "DefaultUserName": "SAM@example.com"}
        with (
            mock.patch.object(self.core.Registry, "read", side_effect=lambda path, name, hive: values.get(name)),
            mock.patch.object(self.core, "sign_in_account", return_value=("sam@example.com", "")),
        ):
            self.assertTrue(self.core.AutologinWindows.state(self.c))
            values["DefaultUserName"] = "someone"
            self.assertFalse(self.core.AutologinWindows.state(self.c))
            values.update(DefaultUserName="sam@example.com", AutoAdminLogon="0")
            self.assertFalse(self.core.AutologinWindows.state(self.c))

    def test_the_password_is_checked_then_handed_over_sealed_for_this_account_only(self):
        import ctypes
        from ctypes import wintypes as w

        seen = []

        def elevate(args):
            sealed = Path(args[2]).read_bytes()

            class Blob(ctypes.Structure):
                _fields_ = [("size", w.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]

            source, out = Blob(len(sealed), ctypes.cast(ctypes.create_string_buffer(sealed, len(sealed)), ctypes.POINTER(ctypes.c_char))), Blob()
            self.assertTrue(ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 0x1, ctypes.byref(out)))
            seen.append((args[:2], json.loads(ctypes.string_at(out.data, out.size)), Path(args[2])))
            ctypes.windll.kernel32.LocalFree(out.data)

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(self.core, "SHARE", Path(tmp)):
            with (
                mock.patch.object(self.core, "sign_in_account", return_value=("sam@example.com", "")),
                mock.patch.object(self.core, "elevate", side_effect=elevate),
            ):
                with mock.patch.object(self.core, "check_sign_in", side_effect=self.core.SuiteError("that password didn't work")):
                    with self.assertRaises(self.core.SuiteError):
                        self.core.AutologinWindows.enable(self.c, {"password": "typo"})
                self.assertEqual(seen, [])
                with mock.patch.object(self.core, "check_sign_in") as checked:
                    self.core.AutologinWindows.enable(self.c, {"password": "it's right"})
                checked.assert_called_once_with("sam@example.com", "", "it's right")
            self.assertEqual(seen[0][:2], (["enable", "autologin"], {"user": "sam@example.com", "domain": "", "password": "it's right"}))
            self.assertFalse(seen[0][2].exists())
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_a_wrong_password_stops_it_and_a_blank_one_is_allowed(self):
        with self.assertRaisesRegex(self.core.SuiteError, "didn't work"):
            self.core.check_sign_in("htpc-no-such-user-for-tests", "", "wrong")

    # A path with a space or a quote mark reaches the helper as one argument
    def test_the_helper_gets_paths_with_spaces_and_quote_marks_whole(self):
        with mock.patch.object(self.core, "check") as check:
            self.core.elevate(["enable", "autologin", "C:\\Users\\Jo O'Neil\\secret.bin"])
        script = check.call_args.args[0][-1]
        self.assertIn("""'"C:\\Users\\Jo O''Neil\\secret.bin"'""", script)

    def test_the_helper_keeps_the_password_as_an_lsa_secret_and_its_code_compiles(self):
        helper = (HERE.parents[1] / "windows/suite/htpc-suite-helper.ps1").read_text(encoding="utf-8")
        self.assertIn("'autologin', 'winfsp')][string]$Component", helper)
        self.assertIn("[HtpcLsaSecret]::Store('DefaultPassword', [string]$account.password)", helper)
        self.assertIn("Set-ItemProperty $winlogon AutoAdminLogon '0'", helper)
        self.assertNotIn("Set-ItemProperty $winlogon DefaultPassword", helper)
        code = re.search(r"@'\n(.*?)\n'@", helper, re.S)[1]
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "$input | Out-String | % { Add-Type -TypeDefinition $_ }; [bool]('HtpcLsaSecret' -as [type])"],
            input=code,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(out.stdout.strip(), "True", out.stderr)


class ReadLink(unittest.TestCase):
    def test_windows_link_prefixes_come_off(self):
        import suite_common

        for raw, plain in (
            ("\\\\?\\C:\\Users\\x\\roms-share\\GC ROMs\\a.iso", "C:\\Users\\x\\roms-share\\GC ROMs\\a.iso"),
            ("\\\\?\\UNC\\100.64.0.1\\ROMs", "\\\\100.64.0.1\\ROMs"),
            ("/home/x/Emulation/roms-share/a.iso", "/home/x/Emulation/roms-share/a.iso"),
        ):
            with mock.patch.object(suite_common.os, "readlink", return_value=raw):
                self.assertEqual(suite_common.read_link("link"), plain)


class PhoneMedia(unittest.TestCase):
    def test_windows_azahar_gets_the_phones_cameras_and_microphone_unless_the_owner_chose_others(self):
        import emulator_settings as es

        source = (HERE / "play.py").read_text(encoding="utf-8")
        scope = {"es": es}
        exec(re.search(r"^PHONE_CAMERAS = .*?^    return wanted\n", source, re.M | re.S)[0], scope)
        with tempfile.TemporaryDirectory() as d:
            ini = Path(d, "qt-config.ini")
            # Profile 1 brings the profiles count, which Azahar needs to read it
            self.assertEqual(len(scope["phone_media"](ini)), 9)
            start = (
                "[Audio]\ninput_type=@Variant(\\0\\0)\ninput_type\\default=true\n[Camera]\ncamera_inner_name=blank\ncamera_inner_name\\default=true\n"
                '[Controls]\nprofiles\\1\\motion_device="engine:motion_emu,sensitivity:0.01"\nprofiles\\1\\motion_device\\default=false\n'
            )
            ini.write_text(start, encoding="utf-8")
            record = {}
            es.patch_file(ini, "qt", scope["phone_media"](ini), record)
            text = ini.read_text(encoding="utf-8")
            for line in (
                "input_type=6",
                "camera_inner_name=phone",
                "camera_inner_config=front",
                "camera_outer_left_config=back",
                "profiles\\1\\motion_device=engine:cemuhookudp",
            ):
                self.assertIn(line + "\n", text)
            es.restore_file(ini, record[str(ini)])
            # The count stays, so Azahar still reads the profile it saved under it
            self.assertEqual(ini.read_text(encoding="utf-8"), es.set_value(start, "Controls", "profiles\\size", "1", "qt"))
            chosen = (
                '[Audio]\ninput_type=3\ninput_type\\default=false\n[Controls]\nprofiles\\1\\motion_device="engine:cemuhookudp,pad:1"\n[Camera]\n'
                + "".join(f"camera_{c}_name=qt\n" for c in scope["PHONE_CAMERAS"])
            )
            ini.write_text(chosen, encoding="utf-8")
            self.assertEqual(scope["phone_media"](ini), {})

    # Only the suite's patched melonDS knows the Phone microphone, and it's used only under External input
    @unittest.skipUnless(sys.platform == "win32", "play.py runs the phone stream on Windows")
    def test_the_patched_melonds_takes_the_phones_microphone_while_it_streams(self):
        import emulator_settings as es
        import play
        import suite_core

        with tempfile.TemporaryDirectory() as d:
            toml = Path(d, "melonDS.toml")
            start = '[Mic]\nInputType = 1\nDevice = "Headset"\n'
            toml.write_text(start, encoding="utf-8")
            with mock.patch.object(suite_core.Release, "installed", return_value="1.1-htpc1"):
                record = {}
                es.patch_file(toml, "toml", play.melonds_phone_mic(toml), record)
                self.assertIn('Device = "Phone"\n', toml.read_text(encoding="utf-8"))
                es.restore_file(toml, record[str(toml)])
                self.assertEqual(toml.read_text(encoding="utf-8"), start)
                # No settings yet counts as External, melonDS's default
                self.assertEqual(play.melonds_phone_mic(Path(d, "none.toml")), {("Mic", "InputType"): "1", ("Mic", "Device"): '"Phone"'})
                toml.write_text("[Mic]\nInputType = 2\n", encoding="utf-8")
                self.assertEqual(play.melonds_phone_mic(toml), {})
            with mock.patch.object(suite_core.Release, "installed", return_value="1.1"):
                self.assertEqual(play.melonds_phone_mic(Path(d, "none.toml")), {})

    # Cemu's setting can be missing, empty or self closing, and each one comes back as it was
    @unittest.skipUnless(sys.platform == "win32", "play.py runs the phone stream on Windows")
    def test_the_patched_cemu_takes_the_phones_microphone_while_it_streams(self):
        import emulator_settings as es
        import play
        import suite_core

        audio = '<?xml version="1.0" encoding="UTF-8"?>\n<content>\n    <Audio>\n        <TVDevice>default</TVDevice>\n{}    </Audio>\n</content>\n'
        starts = (
            audio.format(""),
            audio.format("        <InputDevice></InputDevice>\n"),
            audio.format("        <InputDevice/>\n"),
            '<?xml version="1.0" encoding="UTF-8"?>\n<content>\n</content>\n',
        )
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(es, "cemu_dir", return_value=Path(d)),
            mock.patch.object(play, "STATE", Path(d, "state.json")),
            mock.patch.object(play, "phone_on", return_value=True),
            mock.patch.object(suite_core.Release, "installed", return_value="2.6-htpc1"),
        ):
            settings = Path(d, "settings.xml")
            for start in starts:
                for apply in (play.split, play.phone_only):
                    settings.write_text(start, encoding="utf-8")
                    apply("Cemu.exe", "cemu")
                    text = settings.read_text(encoding="utf-8")
                    self.assertEqual(es.xml_get(text, "InputDevice"), "phone", text)
                    self.assertEqual(text.count("InputDevice"), 2, text)
                    self.assertIn("<Audio>", text)
                    play.unsplit()
                    after = settings.read_text(encoding="utf-8")
                    self.assertFalse(es.xml_get(after, "InputDevice"), after)
                    self.assertNotIn("open_pad", after)
            # A microphone the owner chose stays, and the stock build gets nothing
            chosen = audio.format("        <InputDevice>{0.0.1.00000000}.{abc}</InputDevice>\n")
            self.assertEqual(play.cemu_phone_mic(chosen), (chosen, {}))
            with mock.patch.object(suite_core.Release, "installed", return_value="2.6"):
                self.assertEqual(play.cemu_phone_mic(starts[0]), (starts[0], {}))


@unittest.skipUnless(sys.platform == "win32", "play.py places Windows emulator windows")
class GameWindows(unittest.TestCase):
    # With Phone bottom screen on, the suite's Sunshine streams the second screen while the game runs, the pairing code
    # shows, and both stop with the game
    def test_the_phone_stream_runs_sunshine_on_the_second_screen_for_the_game(self):
        import motion_server
        import phone_hotspot
        import play
        import suite_core

        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config"
            config.mkdir()
            (config / "sunshine.conf").write_text("stream_audio = enabled\n")
            app = Path(tmp) / "app/sunshine.exe"
            app.parent.mkdir()
            app.write_text("")
            sun, code = mock.Mock(pid=41, returncode=0, _handle=0), mock.Mock()
            code.poll.return_value = None
            stop, session = threading.Event(), mock.Mock()
            stop.set()
            with (
                mock.patch.object(suite_core, "SUNSHINE_APP", app),
                mock.patch.object(suite_core, "SUNSHINE_CONFIG", config),
                mock.patch.object(suite_core, "PHONE_OFF", Path(tmp) / "off"),
                mock.patch.object(suite_core, "windows_sunshines", return_value=[]),
                mock.patch.object(suite_core, "start_sunshine", return_value=sun) as start,
                mock.patch.object(suite_core, "stop_sunshine") as stop_sun,
                mock.patch.object(play.screens, "device_name", return_value="\\\\.\\DISPLAY2"),
                mock.patch.object(play.screens, "tie_to_me"),
                mock.patch.object(phone_hotspot, "run_for_game"),
                mock.patch.object(phone_hotspot, "OFF", Path(tmp) / "hotspot-off"),
                mock.patch.object(phone_hotspot, "ready", return_value=True) as ready,
                mock.patch.object(play.subprocess, "Popen", return_value=code) as popen,
                mock.patch.object(motion_server, "pause_for", return_value=True) as pause,
                mock.patch.object(motion_server, "resume") as resume,
            ):
                play.phone_stream("melonDS.exe", (1920, 0, 768, 1024), stop, session)
                # The controller motion server makes way for Sunshine's phone motion while it streams
                pause.assert_called_once_with(os.getpid())
                resume.assert_called_once()
                conf = (config / "run.conf").read_text()
                self.assertIn("output_name = \\\\.\\DISPLAY2", conf)
                self.assertIn("controller = disabled\nphone_motion_port = 26760\n", conf)
                self.assertIn("stream_audio = enabled", conf)
                self.assertIn(f"hotspot_file = {phone_hotspot.SETTINGS}\nhotspot_address = 192.168.137.1\n", conf)
                start.assert_called_once_with(config / "run.conf")
                self.assertEqual(popen.call_args.args[0][-1], "--pair-code")
                code.terminate.assert_called_once()
                stop_sun.assert_called_once_with(sun)
                # Without the firewall rule the phone isn't told of a network that wouldn't answer it
                ready.return_value = False
                play.phone_stream("melonDS.exe", (1920, 0, 768, 1024), stop, session)
                self.assertNotIn("hotspot", (config / "run.conf").read_text())
                start.reset_mock()
                # Turned off in the suite, nothing starts
                (Path(tmp) / "off").touch()
                start.reset_mock()
                play.phone_stream("melonDS.exe", (1920, 0, 1024, 768), stop, session)
                start.assert_not_called()

    # The phone gets the second screen, or the only one when there is no second, and nothing for a single screen console
    def test_the_phone_shows_the_only_screen_when_there_is_no_second(self):
        import play

        main, second = (0, 0, 1280, 800), (1280, 0, 1920, 1080)

        def streamed(exe, shown):
            proc = mock.Mock(pid=7, _handle=0)
            proc.wait.return_value = 0
            with (
                mock.patch.object(play, "missing_game", return_value=None),
                mock.patch.object(play, "sync_saves"),
                mock.patch.object(play, "after_game"),
                mock.patch.object(play, "unsplit"),
                mock.patch.object(play, "split") as split,
                mock.patch.object(play, "phone_only"),
                mock.patch.object(play, "phone_stream", __name__="phone_stream") as stream,
                mock.patch.object(play.screens, "screens", return_value=shown),
                mock.patch.object(play.virtual_screen, "start", return_value=None),
                mock.patch.object(play.laptop_panel, "free", return_value=False),
                mock.patch.object(play.screens, "tie_to_me"),
                mock.patch.object(play.sic, "take_test_delay", return_value=0),
                mock.patch.object(play.subprocess, "Popen", return_value=proc),
                mock.patch.multiple(play, place=mock.Mock(), settle=mock.Mock(), take_focus=mock.Mock(), refocus=mock.Mock(), watch=mock.Mock()),
            ):
                play.run(exe, [], mock.Mock())
            return [c.args[1] for c in stream.call_args_list], split.called

        for exe in ("azahar.exe", "melonDS.exe", "Cemu.exe"):
            self.assertEqual(streamed(exe, [main]), ([main], False))
            self.assertEqual(streamed(exe, [main, second]), ([second], True))
        self.assertEqual(streamed("dolphin.exe", [main]), ([], False))
        self.assertEqual(streamed("azahar.exe", []), ([], False))

    # With one screen Azahar gets the phone's cameras, microphone and motion for the game, keeps its layout, and is put back
    def test_azahar_uses_the_phone_with_one_screen_and_is_put_back(self):
        import play

        with tempfile.TemporaryDirectory() as tmp:
            ini, start = Path(tmp) / "qt-config.ini", "[Layout]\nlayout_option=0\n"
            ini.write_text(start, encoding="utf-8")
            proc, during = mock.Mock(pid=7, _handle=0), []
            proc.wait.side_effect = lambda: during.append(ini.read_text(encoding="utf-8")) or 0
            with (
                mock.patch.object(play, "STATE", Path(tmp) / "play-split.json"),
                mock.patch.object(play.es, "azahar_ini", return_value=ini),
                mock.patch.object(play, "missing_game", return_value=None),
                mock.patch.object(play, "sync_saves"),
                mock.patch.object(play, "after_game"),
                mock.patch.object(play.virtual_screen, "start", return_value=None),
                mock.patch.object(play.laptop_panel, "free", return_value=False),
                mock.patch.object(play, "phone_on", return_value=True) as phone,
                mock.patch.object(play, "phone_stream", __name__="phone_stream"),
                mock.patch.object(play.screens, "screens", return_value=[(0, 0, 1280, 800)]),
                mock.patch.object(play.screens, "tie_to_me"),
                mock.patch.object(play.sic, "take_test_delay", return_value=0),
                mock.patch.object(play.subprocess, "Popen", return_value=proc),
                mock.patch.multiple(play, place=mock.Mock(), settle=mock.Mock(), take_focus=mock.Mock(), refocus=mock.Mock(), watch=mock.Mock()),
            ):
                play.run("azahar.exe", [], mock.Mock())
                # The profiles count stays, as Azahar keeps the profile it saved under it
                kept = start + "[Controls]\nprofiles\\size=1\n"
                self.assertEqual(ini.read_text(encoding="utf-8"), kept)
                phone.return_value = False
                play.run("azahar.exe", [], mock.Mock())
            for line in ("layout_option=0", "camera_inner_name=phone", "input_type=6", "motion_device=engine:cemuhookudp"):
                self.assertIn(line + "\n", during[0])
            self.assertEqual(during[1], kept)
            self.assertEqual(ini.read_text(encoding="utf-8"), kept)

    def test_fullscreen_snaps_to_the_main_screen_and_a_stray_window_moves_back_in(self):
        import play

        screen = (0, 0, 1360, 768)
        self.assertIsNone(play.placement(screen, screen))
        # melonDS went fullscreen from a screen sized window it had saved at 352,89
        self.assertEqual(play.placement((352, 89, 1360, 768), screen), ("cover", screen))
        # and then came up borderless at 0,1 and 1360x726, short of the screen with the taskbar showing below it
        self.assertEqual(play.placement((0, 1, 1360, 726), screen, framed=False), ("cover", screen))
        self.assertIsNone(play.placement((0, 1, 1360, 726), screen, framed=True))
        self.assertIsNone(play.placement((100, 100, 640, 480), screen))
        self.assertIsNone(play.placement((100, 100, 640, 480), screen, framed=False))
        self.assertEqual(play.placement((1000, 600, 640, 480), screen), ("move", (720, 288, 640, 480)))
        self.assertEqual(play.placement((-50, 10, 1500, 500), screen), ("move", (0, 10, 1360, 500)))
        # A second screen to the left keeps its own coordinates
        self.assertEqual(play.placement((-1900, 0, 1920, 1080), (-1920, 0, 1920, 1080)), ("cover", (-1920, 0, 1920, 1080)))

    def test_a_game_that_is_missing_or_hangs_is_reported(self):
        import play

        game = str(Path.home() / "Emulation" / "roms" / "snes" / "Kirby.sfc")
        args = ["-L", "core.dll", game]
        with mock.patch.object(play.os.path, "exists", return_value=True):
            self.assertIsNone(play.missing_game(args))
        with mock.patch.object(play.os.path, "exists", return_value=False):
            self.assertEqual(play.missing_game(args), game)
        notes = []
        with mock.patch.object(play, "GAME_LOOK", 0.3), mock.patch.object(play.os.path, "exists", lambda p: time.sleep(2)):
            self.assertIsNone(play.missing_game(args, notes.append))
        self.assertIn("starts without checking", notes[0])
        self.assertIsNone(play.missing_game([r"C:\roms\Kirby.sfc"]))

    def test_a_starting_game_slows_the_copies_already_running(self):
        import play

        game = str(Path.home() / "Emulation" / "roms" / "n3ds" / "Pokemon X.cci")
        notes = []
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(share_priority, "JOBS", Path(d)),
            mock.patch.multiple(share_priority, RESCAN=0),
            mock.patch.object(play, "LAUNCH_HOLD", 0.3),
        ):
            with share_priority.Job(share_priority.PLAYING, "the copy of Omega Ruby", jobs=d) as older:
                time.sleep(0.01)
                launch = play.hold_share(game, notes.append)
                self.assertEqual(older.outranked(), "the start of Pokemon X")
                launch.done.wait(2)
                time.sleep(0.1)
                self.assertIsNone(older.outranked())
        self.assertIn("slow down", notes[0])

    def test_windows_are_watched_until_they_stay_put(self):
        import threading

        import play

        rects = {1: (352, 89, 1360, 768), 2: (5, 5, 300, 200), 3: (2000, 0, 800, 600)}
        moves = []

        def place(how):
            def act(hwnd, rect):
                moves.append((how, hwnd, rect))
                rects[hwnd] = rect

            return act

        with (
            mock.patch.object(play.screens, "windows", return_value=[(1, "melonDS"), (2, "dialog"), (3, "[w2] bottom")]),
            mock.patch.object(play.screens, "window_rect", side_effect=lambda h: rects[h]),
            mock.patch.object(play.screens, "minimized_or_maximized", return_value=False),
            mock.patch.object(play.screens, "framed", return_value=True),
            mock.patch.object(play.screens, "cover", side_effect=place("cover")),
            mock.patch.object(play.screens, "move", side_effect=place("move")),
            mock.patch.object(play.time, "sleep"),
        ):
            play.settle({7}, lambda t: t.startswith("[w2]"), (0, 0, 1360, 768), threading.Event())
        self.assertEqual(moves, [("cover", 1, (0, 0, 1360, 768))])

    def test_leaving_steam_brings_the_emulator_back_but_steam_and_the_emulator_keep_the_focus(self):
        import threading

        import play

        stop = threading.Event()
        # Each check sees the next active window: the game, Steam's menu, Steam still, then the desktop after Resume game
        seen = iter([(1, 7), (50, 100), (50, 100), (60, 200), (1, 7), (60, 200)])
        names = {7: "melonds.exe", 100: "steamwebhelper.exe", 200: "explorer.exe"}
        fronted = []

        def foreground():
            try:
                return next(seen)
            except StopIteration:
                stop.set()
                return 1, 7

        with (
            mock.patch.object(play.screens, "foreground", side_effect=foreground),
            mock.patch.object(play.screens, "process_name", side_effect=lambda pid: names.get(pid, "")),
            mock.patch.object(play.screens, "windows", return_value=[(2, "[w2] bottom"), (1, "melonDS")]),
            mock.patch.object(play.screens, "minimized_or_maximized", return_value=False),
            mock.patch.object(play.screens, "bring_to_front", side_effect=fronted.append),
            mock.patch.object(stop, "wait"),
        ):
            play.refocus({7}, lambda t: t.startswith("[w2]"), stop)
        # Only once, after Steam: the desktop taking the focus straight from the game is left alone
        self.assertEqual(fronted, [1])
        self.assertEqual(play.launch_env()["SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS"], "1")


class RemotePlayOff(unittest.TestCase):
    def test_every_account_is_switched_off_a_new_one_shows_as_an_update_and_off_puts_each_back(self):
        import suite_core

        tmp = Path(tempfile.mkdtemp())
        on = '"UserLocalConfigStore"\n{\n\t"streaming_v2"\n\t{\n\t\t"EnableStreaming"\t\t"1"\n\t\t"DefaultAudioDevice"\t\t"x"\n\t}\n}\n'
        bare = '"UserLocalConfigStore"\n{\n\t"apps"\n\t{\n\t}\n}\n'
        first, second, later = (tmp / f"userdata/{n}" for n in (111, 222, 333))
        touch(first / "config/localconfig.vdf", on)
        touch(second / "config/localconfig.vdf", bare)
        touch(later / "config/localconfig.vdf", on)
        accounts = [first, second]
        c = suite_core.BY_KEY["remote-play-off"]
        kind = suite_core.RemotePlayOff

        def value(account):
            return kind.streaming(account / "config/localconfig.vdf")[1].get("EnableStreaming")

        with (
            mock.patch.object(suite_core, "LEDGER", tmp / "ledger.json"),
            mock.patch.object(steam_games, "accounts", side_effect=lambda: accounts),
            mock.patch.object(steam_games, "steam_running", return_value=False),
        ):
            self.assertFalse(kind.state(c))
            kind.enable(c, {})
            self.assertTrue(kind.state(c))
            self.assertEqual((value(first), value(second)), ("0", "0"))
            self.assertIn('"DefaultAudioDevice"\t\t"x"', (first / "config/localconfig.vdf").read_text())
            self.assertEqual(kind.outdated([c]), set())
            accounts.append(later)
            self.assertEqual(kind.outdated([c]), {c.key})
            kind.update(c)
            self.assertEqual(value(later), "0")
            kind.disable(c)
            self.assertFalse(kind.state(c))
            self.assertEqual((value(first), value(second), value(later)), ("1", None, "1"))


@unittest.skipUnless(sys.platform != "win32" and shutil.which("kwriteconfig6"), "uses kwriteconfig6")
class ScreenOn(unittest.TestCase):
    def test_values_are_set_and_put_back(self):
        import suite_core

        home = Path(tempfile.mkdtemp())
        values = (("htpc-suite-testrc", ("AC", "Display"), "Kept", "false"), ("htpc-suite-testrc", ("AC", "Display"), "New", "false"))
        c = suite_core.Component("t", "T", "", "System", suite_core.Spec("kde-config", files=values))
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(home)}), mock.patch.object(suite_core, "LEDGER", home / "ledger.json"):
            suite_core.run(["kwriteconfig6", "--file", "htpc-suite-testrc", "--group", "AC", "--group", "Display", "--key", "Kept", "true"])
            self.assertFalse(suite_core.KdeConfig.state(c))
            suite_core.KdeConfig.enable(c, {})
            self.assertTrue(suite_core.KdeConfig.state(c))
            suite_core.KdeConfig.disable(c)
            self.assertEqual(suite_core.KdeConfig.read(*values[0][:3]), "true")
            self.assertIsNone(suite_core.KdeConfig.read(*values[1][:3]))


class ScreenOnWindows(unittest.TestCase):
    def run_part(self, times, act):
        import power_saving
        import suite_core

        c = suite_core.Component("t", "T", "", "System", None, suite_core.Spec("screen-timeout"))
        ledger = Path(tempfile.mkdtemp()) / "ledger.json"
        with (
            mock.patch.object(suite_core, "LEDGER", ledger),
            mock.patch.object(power_saving, "schemes", lambda: [("a", "Balanced"), ("b", "Power saver")]),
            mock.patch.object(power_saving, "scheme_get", lambda: "a"),
            mock.patch.object(power_saving, "display_timeout", lambda plan, s: times.get((plan, s))),
            mock.patch.object(power_saving, "set_display_timeout", lambda plan, s, v: times.update({(plan, s): v})),
            mock.patch.object(power_saving, "reapply_scheme"),
        ):
            act(suite_core.ScreenTimeout, c)

    def test_every_plan_stays_on_and_gets_its_timeouts_back(self):
        import power_saving as ps

        # Plan b is set to never already and has no dim setting
        first = {("a", ps.DISPLAY_OFF): 600, ("a", ps.DISPLAY_DIM): 300, ("b", ps.DISPLAY_OFF): 0}
        times = dict(first)

        def act(kind, c):
            self.assertFalse(kind.state(c))
            kind.enable(c, {})
            # A second time keeps the first timeouts
            kind.enable(c, {})
            self.assertTrue(kind.state(c))
            self.assertEqual(set(times.values()), {0})
            kind.disable(c)

        self.run_part(times, act)
        self.assertEqual(times, first)

    def test_a_timeout_chosen_since_then_stays(self):
        import power_saving as ps

        times = {("a", ps.DISPLAY_OFF): 600}

        def act(kind, c):
            kind.enable(c, {})
            times[("a", ps.DISPLAY_OFF)] = 1800
            self.assertFalse(kind.state(c))
            kind.disable(c)

        self.run_part(times, act)
        self.assertEqual(times, {("a", ps.DISPLAY_OFF): 1800})

    @unittest.skipUnless(sys.platform == "win32", "reads this PC's power plan")
    def test_windows_gives_the_timeout_of_the_plan_in_use(self):
        import power_saving as ps

        self.assertIsInstance(ps.display_timeout(ps.scheme_get(), ps.DISPLAY_OFF), int)


# BUG-7: listing the parts crashed on any PC without KDE Plasma
@unittest.skipIf(sys.platform == "win32", "KDE settings are Linux only")
class ScreenOnWithoutKde(unittest.TestCase):
    def test_reads_as_off_and_changes_explain_why(self):
        import suite_core

        home = Path(tempfile.mkdtemp())
        values = (("htpc-suite-testrc", ("AC", "Display"), "New", "false"),)
        c = suite_core.Component("t", "T", "", "System", suite_core.Spec("kde-config", files=values))
        ledger = {"kde-config": {"t": {"htpc-suite-testrc\tAC\tDisplay\tNew": "true"}}}
        (home / "ledger.json").write_text(json.dumps(ledger))
        with (
            mock.patch.object(suite_core.shutil, "which", return_value=None),
            mock.patch.object(suite_core, "run", side_effect=AssertionError("ran a KDE tool")),
            mock.patch.object(suite_core, "LEDGER", home / "ledger.json"),
        ):
            self.assertFalse(suite_core.KdeConfig.state(c))
            with self.assertRaisesRegex(suite_core.SuiteError, "KDE Plasma"):
                suite_core.KdeConfig.enable(c, {})
            with self.assertRaisesRegex(suite_core.SuiteError, "KDE Plasma"):
                suite_core.KdeConfig.disable(c)
        self.assertEqual(json.loads((home / "ledger.json").read_text()), ledger)


# EmuDeck's Steam layout sends Ctrl+Tab for Select + X. melonDS swaps on Ctrl alone, since Steam lets go of Ctrl
# before Tab and melonDS then never sees the Ctrl+Tab hotkey released, so it swaps only once
class SwapScreensKey(unittest.TestCase):
    def test_melonds_and_azahar_swap_on_select_x(self):
        emulators = HERE.parents[1] / "linux/emulators"
        melon = (emulators / "melonDS.toml").read_text(encoding="utf-8")
        keyboard = melon.split("[Instance0.Keyboard]")[1].split("[")[0]
        ctrl = 0x01000021
        self.assertIn(f"HK_SwapScreens = {ctrl}", keyboard)
        self.assertEqual(keyboard.count(f"= {ctrl}"), 1)
        azahar = (emulators / "qt-config.ini").read_text(encoding="utf-8")
        self.assertIn("Swap%20Screens\\KeySeq=Ctrl+Tab", azahar)


class EmulatorSettings(unittest.TestCase):
    def setUp(self):
        import emulator_settings

        self.es = emulator_settings
        self.tmp = Path(tempfile.mkdtemp())
        import bezels

        self.bz = bezels
        prefs = mock.patch.object(bezels, "PREFS", self.tmp / "bezels.json")
        prefs.start()
        self.addCleanup(prefs.stop)

    # On an NVIDIA card each emulator with its own resolution draws at twice the console's, unless the owner chose a scale
    def test_nvidia_cards_get_twice_the_resolution_unless_the_owner_chose_one(self):
        es = self.es
        ini = self.tmp / "qt-config.ini"
        with mock.patch.object(es, "azahar_ini", return_value=ini):
            with mock.patch.object(es, "nvidia_gpu", return_value=False):
                self.assertNotIn(("Renderer", "resolution_factor"), es.azahar_files()[0][2])
            with mock.patch.object(es, "nvidia_gpu", return_value=True):
                self.assertEqual(es.azahar_files()[0][2][("Renderer", "resolution_factor")], "2")
                touch(ini, "[Renderer]\nresolution_factor=1\nresolution_factor\\default=true\n")
                self.assertEqual(es.azahar_files()[0][2][("Renderer", "resolution_factor")], "2")
                touch(ini, "[Renderer]\nresolution_factor=3\nresolution_factor\\default=false\n")
                self.assertNotIn(("Renderer", "resolution_factor"), es.azahar_files()[0][2])
        pcsx2 = self.tmp / "pcsx2"
        with mock.patch.object(es, "pcsx2_dir", return_value=pcsx2), mock.patch.object(es, "nvidia_gpu", return_value=True):
            touch(pcsx2 / "inis/PCSX2.ini", "[EmuCore/GS]\nupscale_multiplier = 1.000000\n")
            self.assertEqual(es.pcsx2_files()[0][2][("EmuCore/GS", "upscale_multiplier")], "2")
            touch(pcsx2 / "inis/PCSX2.ini", "[EmuCore/GS]\nupscale_multiplier = 4\n")
            self.assertNotIn(("EmuCore/GS", "upscale_multiplier"), es.pcsx2_files()[0][2])
        dolphin = self.tmp / "dolphin"
        with mock.patch.object(es, "dolphin_dir", return_value=dolphin), mock.patch.object(es, "nvidia_gpu", return_value=True):
            gfx = next(w for p, _, w in es.dolphin_files() if p.name == "GFX.ini")
            self.assertEqual(gfx[("Settings", "InternalResolution")], "2")
        exe = self.tmp / "melonDS/melonDS.exe"
        toml = es.melonds_toml(exe)
        with mock.patch.object(es, "nvidia_gpu", return_value=True):
            # Only OpenGL scales, so the software renderer gives way to it, while a renderer or scale the owner chose stays
            touch(toml, "[3D]\nRenderer = 0\n\n[3D.GL]\nScaleFactor = 1\n")
            wanted = es.melonds_files(exe)[0][2]
            self.assertEqual((wanted[("3D", "Renderer")], wanted[("3D.GL", "ScaleFactor")]), ("1", "2"))
            touch(toml, "[3D]\nRenderer = 2\n\n[3D.GL]\nScaleFactor = 1\n")
            wanted = es.melonds_files(exe)[0][2]
            self.assertNotIn(("3D", "Renderer"), wanted)
            self.assertEqual(wanted[("3D.GL", "ScaleFactor")], "2")
            touch(toml, "[3D]\nRenderer = 0\n\n[3D.GL]\nScaleFactor = 3\n")
            self.assertFalse({("3D", "Renderer"), ("3D.GL", "ScaleFactor")} & set(es.melonds_files(exe)[0][2]))

    # A shared folder connected after the settings went in brings the BIOS, and a BIOS folder the owner chose stays
    def test_a_ps2_bios_that_comes_later_needs_the_settings_again(self):
        es = self.es
        pcsx2, bios = self.tmp / "pcsx2", self.tmp / "share/ps2 bios"
        ini = pcsx2 / "inis/PCSX2.ini"
        here = lambda exe: exe == "pcsx2-qt.exe"
        with mock.patch.object(es, "pcsx2_dir", return_value=pcsx2):
            touch(ini, "[UI]\nStartFullscreen = true\n")
            self.assertFalse(es.bios_waiting(here, None))
            touch(bios / "main.rom0")
            self.assertTrue(es.bios_waiting(here, bios))
            self.assertFalse(es.bios_waiting(lambda exe: None, bios))
            # PCSX2 names its own empty folder once it has run
            (pcsx2 / "bios").mkdir()
            touch(ini, "[Folders]\nBios = bios\n")
            self.assertTrue(es.bios_waiting(here, bios))
            touch(ini, f"[Folders]\nBios = {bios}\n")
            self.assertFalse(es.bios_waiting(here, bios))
            touch(self.tmp / "own/mine.bin")
            touch(ini, f"[Folders]\nBios = {self.tmp / 'own'}\n")
            self.assertFalse(es.bios_waiting(here, bios))

    # Windows names each display adapter's driver under the display class, and other subkeys there can't be opened
    def test_an_nvidia_card_is_found_among_the_display_adapters(self):
        es = self.es

        class Key:
            def __init__(self, name):
                self.name = name

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake(adapters):
            def open_key(parent, name):
                if name == "Properties":
                    raise PermissionError
                return Key(name)

            def enum_key(key, i):
                if i >= len(adapters):
                    raise OSError
                return list(adapters)[i]

            def query(key, value):
                return (adapters[key.name], 1)

            return types.SimpleNamespace(HKEY_LOCAL_MACHINE=0, OpenKey=open_key, EnumKey=enum_key, QueryValueEx=query)

        for adapters, found in (
            ({"Properties": "", "0000": "Microsoft Remote Display Adapter", "0001": "NVIDIA GeForce RTX 4060"}, True),
            ({"0000": "AMD Radeon RX 6600", "0001": "Intel(R) UHD Graphics"}, False),
        ):
            es.nvidia_gpu.cache_clear()
            with mock.patch.dict(sys.modules, {"winreg": fake(adapters)}), mock.patch.object(es.os, "name", "nt"):
                self.assertEqual(es.nvidia_gpu(), found)
        es.nvidia_gpu.cache_clear()

    def test_documents_follows_a_moved_folder_only_for_the_real_profile(self):
        home, moved = self.tmp / "home", self.tmp / "moved"
        folders = {self.es.FOLDER_PROFILE: str(home), self.es.FOLDER_DOCUMENTS: str(moved)}
        self.assertEqual(self.es.documents_dir(folders.get, home), moved)
        # A test HOME must never resolve to the real Documents folder
        self.assertEqual(self.es.documents_dir(folders.get, self.tmp / "test-home"), self.tmp / "test-home/Documents")
        self.assertEqual(self.es.documents_dir(lambda _: None, home), home / "Documents")

    def roundtrip(self, name, style, text, wanted):
        path = self.tmp / name
        touch(path, text)
        record = {}
        self.es.patch_file(path, style, wanted, record)
        changed = path.read_text()
        self.es.patch_file(path, style, wanted, record)
        self.assertEqual(path.read_text(), changed)
        self.es.restore_file(path, record[str(path)])
        self.assertEqual(path.read_text(), text)
        return changed

    def test_ini_keys_change_and_come_back(self):
        text = "[Core]\nSIDevice0 = 6\nCPUThread = True\n[Display]\nFullscreen = False\n"
        changed = self.roundtrip(
            "Dolphin.ini", "ini", text, {("Core", "SIDevice1"): "6", ("Display", "Fullscreen"): "True", ("Interface", "ConfirmStop"): "False"}
        )
        self.assertIn("[Core]\nSIDevice0 = 6\nCPUThread = True\nSIDevice1 = 6\n", changed)
        self.assertIn("Fullscreen = True", changed)
        self.assertTrue(changed.endswith("[Interface]\nConfirmStop = False\n"))

    def test_qt_defaults_are_turned_off_and_restored(self):
        text = "[UI]\nfullscreen\\default=true\nfullscreen=false\nconfirmClose=true\n"
        changed = self.roundtrip("qt-config.ini", "qt", text, {("UI", "fullscreen"): "true"})
        self.assertIn("fullscreen\\default=false\nfullscreen=true\n", changed)

    def test_settings_apply_again_after_a_suite_update(self):
        tmp = Path(tempfile.mkdtemp())
        with mock.patch.object(self.es, "RECORD", tmp / "record.json"):
            find = lambda exe: None  # noqa: E731
            self.assertFalse(self.es.missing(find))
            self.es.apply(find, {})
            self.assertFalse(self.es.missing(find))
            with mock.patch.object(self.es, "wanted_stamp", return_value="newer"):
                self.assertTrue(self.es.missing(find))

    def bezel_download(self, url, dest, *args, **kwargs):
        name = url.rsplit("/", 1)[1]
        touch(Path(dest), self.bezel_bytes[name])

    def with_bezels(self):
        import hashlib

        self.bezel_bytes = {name: f"art {name}" for name in self.es.BEZEL_FILES}
        hashes = {name: hashlib.sha256(text.encode()).hexdigest() for name, text in self.bezel_bytes.items()}
        return mock.patch.object(self.es, "BEZEL_FILES", hashes), mock.patch.object(self.es, "download", self.bezel_download)

    def test_windows_bezels_match_the_linux_placement(self):
        cfg = self.tmp / "retroarch.cfg"
        touch(cfg, 'rgui_config_directory = ":\\\\config"\n'.replace("\\\\", "\\"))
        hashes, download = self.with_bezels()
        record = {}
        with hashes, download:
            files = self.es.bezel_files(cfg, record)
        by_core = {path.parent.name: wanted for path, _, wanted in files}
        self.assertEqual(set(by_core), {"Mesen", "Snes9x", "Mupen64Plus-Next", "mGBA"})
        self.assertEqual(files[0][0], self.tmp / "config/Mesen/Mesen.cfg")
        by_file = {path.name: wanted for path, _, wanted in files}
        self.assertNotIn("mGBA.cfg", by_file)
        self.assertTrue(by_file["gbc.cfg"][(None, "input_overlay")].endswith("overlays/htpc-suite/gbc.cfg"))
        self.assertEqual(by_file["gb.cfg"][(None, "aspect_ratio_index")], "21")
        n64 = by_core["Mupen64Plus-Next"]
        self.assertEqual(n64[(None, "input_overlay_scale_landscape")], "1.065000")
        self.assertEqual(n64[(None, "input_overlay_aspect_adjust_landscape")], "-0.025000")
        self.assertTrue(n64[(None, "input_overlay")].endswith("overlays/htpc-suite/N64.cfg"))
        self.assertFalse(record["bezels_pending"])

    def test_bezels_are_american_and_replace_japanese_overrides(self):
        cfg = self.tmp / "retroarch.cfg"
        touch(cfg, "")
        famicom = self.tmp / "config/Snes9x/snes.cfg"
        touch(famicom, 'input_overlay = "C:/RetroArch/overlays/pegasus/snes.cfg"\naspect_ratio_index = "0"\n')
        mine = self.tmp / "config/Snes9x/custom.cfg"
        touch(mine, 'input_overlay = "C:/mine/custom-art.cfg"\n')
        hashes, download = self.with_bezels()
        record = {}
        with hashes, download:
            files = self.es.bezel_files(cfg, record)
        wanted = {path: keys for path, _, keys in files}
        self.assertTrue(wanted[famicom][(None, "input_overlay")].endswith("overlays/htpc-suite/snes87.cfg"))
        self.assertEqual(wanted[famicom][(None, "aspect_ratio_index")], "15")
        self.assertNotIn(mine, wanted)
        before = famicom.read_text()
        self.es.patch_file(famicom, "cfg", wanted[famicom], record)
        self.assertIn("snes87.cfg", famicom.read_text())
        self.es.restore_file(famicom, record[str(famicom)])
        self.assertEqual(famicom.read_text(), before)

    def test_japanese_region_uses_the_japanese_consoles(self):
        cfg = self.tmp / "retroarch.cfg"
        touch(cfg, "")
        self.bz.save_prefs(True, "japanese")
        hashes, download = self.with_bezels()
        with hashes, download:
            files = self.es.bezel_files(cfg, {})
        by_core = {path.parent.name: keys for path, _, keys in files}
        self.assertTrue(by_core["Mesen"][(None, "input_overlay")].endswith("/famicom.cfg"))
        self.assertTrue(by_core["Snes9x"][(None, "input_overlay")].endswith("/snes.cfg"))
        self.assertEqual(by_core["Snes9x"][(None, "aspect_ratio_index")], "0")
        self.assertTrue(by_core["Mupen64Plus-Next"][(None, "input_overlay")].endswith("/N64.cfg"))
        self.assertTrue(by_core["mGBA"][(None, "input_overlay")].endswith("/gbc.cfg"))

    def test_clearing_the_checkbox_turns_bezels_off_without_downloading(self):
        cfg = self.tmp / "retroarch.cfg"
        touch(cfg, "")
        existing = self.tmp / "config/Snes9x/snes.cfg"
        touch(existing, 'input_overlay = "C:/art/snes87.cfg"\ninput_overlay_enable = "true"\naspect_ratio_index = "15"\n')
        mine = self.tmp / "config/Snes9x/custom.cfg"
        touch(mine, 'input_overlay = "C:/mine/custom-art.cfg"\ninput_overlay_enable = "true"\n')
        self.bz.save_prefs(False, "american")
        with mock.patch.object(self.es, "download", side_effect=AssertionError("no download while off")):
            files = self.es.bezel_files(cfg, {})
        wanted = {path: keys for path, _, keys in files}
        self.assertEqual(wanted[existing], {(None, "input_overlay_enable"): "false", (None, "aspect_ratio_index"): "0"})
        self.assertNotIn(mine, wanted)
        self.assertFalse((self.tmp / "config/Mesen/Mesen.cfg").exists())

    def test_game_boy_bezels_leave_gba_alone_and_keep_square_pixels_when_off(self):
        cfg = self.tmp / "retroarch.cfg"
        touch(cfg, "")
        gb = self.tmp / "config/mGBA/gb.cfg"
        touch(gb, 'input_overlay = "C:/art/gb.cfg"\ninput_overlay_enable = "true"\n')
        mine = self.tmp / "config/mGBA/gba.cfg"
        touch(mine, 'input_overlay = "C:/art/gb.cfg"\n')
        self.bz.save_prefs(False, "american")
        wanted = {path: keys for path, _, keys in self.es.bezel_files(cfg, {})}
        self.assertEqual(wanted[gb], {(None, "input_overlay_enable"): "false", (None, "aspect_ratio_index"): "21"})
        self.assertNotIn(mine, wanted)

    def test_bezel_choice_defaults_to_american_and_ignores_a_bad_file(self):
        self.assertEqual(self.bz.read_prefs(), {"on": True, "region": "american"})
        touch(self.bz.PREFS, '{"on": false, "region": "mars"}')
        self.assertEqual(self.bz.read_prefs(), {"on": False, "region": "american"})
        with self.assertRaises(ValueError):
            self.bz.save_prefs(True, "mars")

    def test_linux_region_change_only_touches_the_suites_art(self):
        import suite_core as core

        home = self.tmp / "home"
        snes = home / core.RETROARCH_PROFILE / "config/Snes9x/snes.cfg"
        touch(snes, 'input_overlay = "~/x/overlays/pegasus/snes87.cfg"\naspect_ratio_index = "15"\nvideo_smooth = "true"\n')
        mine = home / core.RETROARCH_PROFILE / "config/Snes9x/custom.cfg"
        touch(mine, 'input_overlay = "~/mine/art.cfg"\n')
        before = mine.read_text()
        with (
            mock.patch.object(core, "HOME", home),
            mock.patch.object(core, "WINDOWS", False),
            mock.patch.object(core.UserFiles, "state", return_value=True),
            mock.patch.dict(core.BY_KEY, {"emulator-settings": object()}),
        ):
            core.apply_bezels()
            self.assertIn("snes87.cfg", snes.read_text())
            core.set_bezels(True, "japanese")
        text = snes.read_text()
        self.assertIn("overlays/pegasus/snes.cfg", text)
        self.assertIn('aspect_ratio_index = "0"', text)
        self.assertIn('video_smooth = "true"', text)
        self.assertEqual(mine.read_text(), before)

    def test_parts_that_ask_nothing_show_ready(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import suite_core as core
        import suite_gui

        suite_gui.QApplication.instance() or suite_gui.QApplication([])
        ready = suite_gui.ScriptRow(core.BY_KEY["l3r3-quit"], lambda *a: None)
        ready.show_state(False, False)
        self.assertFalse(ready.ready.isHidden())
        self.assertIn("part-row", ready.styleSheet())
        ready.show_state(True, False)
        self.assertTrue(ready.ready.isHidden())
        self.assertEqual(ready.styleSheet(), "")
        asks = suite_gui.ScriptRow(core.BY_KEY["rom-share"], lambda *a: None)
        with mock.patch.object(type(asks.c), "params", new_callable=mock.PropertyMock, return_value=["server"]):
            asks.show_state(False, False)
        self.assertTrue(asks.ready.isHidden())

    def test_bezel_controls_save_the_choice(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import suite_core as core
        import suite_gui

        suite_gui.QApplication.instance() or suite_gui.QApplication([])
        row = suite_gui.ScriptRow(core.BY_KEY["emulator-settings"], lambda *a: None)

        class Now:
            def __init__(self, target, daemon=None):
                self.target = target

            def start(self):
                self.target()

        with mock.patch.object(suite_gui.threading, "Thread", Now), mock.patch.object(core, "set_bezels") as change:
            row.bezel_region.setCurrentIndex(row.bezel_region.findData("japanese"))
            row.change_bezels()
            change.assert_called_with(True, "japanese")
            row.bezels_on.setChecked(False)
            change.assert_called_with(False, "japanese")
        self.assertFalse(row.bezel_region.isEnabled())

    def test_linux_snes_settings_use_the_american_console(self):
        root = Path(__file__).resolve().parents[3] / "linux/emulators"
        for name in ("retroarch-snes.cfg", "retroarch-snesna.cfg"):
            text = (root / name).read_text()
            self.assertIn("overlays/pegasus/snes87.cfg", text)
            self.assertIn('aspect_ratio_index = "15"', text)
        import bezels

        for name in ("gb", "gbc"):
            text = (root / f"retroarch-{name}.cfg").read_text()
            for key, value in bezels.wanted(("mGBA", name), bezels.read_prefs(), "~/x").items():
                if key != "input_overlay":
                    self.assertIn(f'{key} = "{value}"', text)

    def test_a_failed_bezel_download_leaves_the_game_alone_and_retries(self):
        cfg = self.tmp / "retroarch.cfg"
        touch(cfg, "")
        record = {}
        with mock.patch.object(self.es, "download", side_effect=OSError("offline")):
            self.assertEqual(self.es.bezel_files(cfg, record), [])
        self.assertTrue(record["bezels_pending"])

    def test_a_bezel_with_the_wrong_checksum_is_not_kept(self):
        cfg = self.tmp / "retroarch.cfg"
        touch(cfg, "")
        hashes, download = self.with_bezels()
        record = {}
        with hashes, download:
            self.bezel_bytes["nes.png"] = "tampered"
            files = self.es.bezel_files(cfg, record)
        self.assertNotIn("Mesen", {path.parent.name for path, _, _ in files})
        self.assertFalse((self.tmp / "overlays/htpc-suite/nes.png").exists())
        self.assertFalse((self.tmp / "overlays/htpc-suite/nes.png.download").exists())
        self.assertTrue(record["bezels_pending"])

    def test_switching_off_removes_only_the_suites_bezels(self):
        own = self.tmp / "overlays/htpc-suite/mine.png"
        touch(own, "owner")
        cfg = self.tmp / "retroarch.cfg"
        touch(cfg, "")
        hashes, download = self.with_bezels()
        record = {}
        with hashes, download:
            self.es.bezel_files(cfg, record)
        self.es.write_json(self.tmp / "record.json", record)
        with mock.patch.object(self.es, "RECORD", self.tmp / "record.json"):
            self.es.remove()
        self.assertEqual([p.name for p in own.parent.iterdir()], ["mine.png"])

    def test_retroarch_values_are_quoted(self):
        changed = self.roundtrip(
            "retroarch.cfg",
            "cfg",
            'video_fullscreen = "false"\nmenu_driver = "ozone"\n',
            {(None, "video_fullscreen"): "true", (None, "input_max_users"): "4"},
        )
        self.assertEqual(changed, 'video_fullscreen = "true"\nmenu_driver = "ozone"\ninput_max_users = "4"\n')

    def test_new_file_is_removed_again(self):
        path = self.tmp / "inis/PCSX2.ini"
        record = {}
        self.es.patch_file(path, "ini", self.es.pcsx2_files()[0][2], record)
        self.assertIn("[Pad2]\nType = DualShock2\nUp = XInput-1/DPadUp", path.read_text())
        self.assertNotIn("[Pad3]", path.read_text())
        self.es.restore_file(path, record[str(path)])
        self.assertFalse(path.exists())

    def test_four_players_on_four_pads(self):
        pads = dict(item for n in range(4) for item in self.es.gc_pad(n).items())
        self.assertEqual([pads[(f"GCPad{n}", "Device")] for n in range(1, 5)], [f"XInput/{n}/Gamepad" for n in range(4)])
        gamepad, pro = self.es.cemu_profile(0), self.es.cemu_profile(1)
        self.assertIn("<type>Wii U GamePad</type>", gamepad)
        self.assertEqual(gamepad.count("<entry>"), 24)
        self.assertIn("<uuid>1</uuid>", pro)
        self.assertEqual(pro.count("<entry>"), 24)
        self.assertNotIn("<mapping>11</mapping>", pro)

    def test_melonds_gets_a_save_folder_and_keeps_its_saves(self):
        exe = self.tmp / "melonDS/melonDS.exe"
        touch(exe)
        touch(self.tmp / "home/Emulation/roms/nds/Kart.sav", "beside link")
        touch(self.tmp / "kept/NDS ROMs/Zelda.sav", "beside copy")
        touch(self.tmp / "saves/Kart.sav", "already moved")
        with (
            mock.patch.object(self.es, "HOME", self.tmp / "home"),
            mock.patch.object(self.es, "MELONDS_SAVES", self.tmp / "saves"),
            mock.patch("rom_keep.KEPT", self.tmp / "kept"),
        ):
            wanted = self.es.melonds_files(exe)[0][2]
            self.es.copy_melonds_saves()
        self.assertEqual(wanted[("Instance0", "SaveFilePath")], f'"{(self.tmp / "saves").as_posix()}"')
        self.assertEqual((self.tmp / "saves/Kart.sav").read_text(), "already moved")
        self.assertEqual((self.tmp / "saves/Zelda.sav").read_text(), "beside copy")
        touch(exe.parent / "melonDS.toml", '[Instance0]\nSaveFilePath = "D:/mine"\n')
        self.assertNotIn(("Instance0", "SaveFilePath"), self.es.melonds_files(exe)[0][2])

    def test_cemu_settings_skip_first_run_and_come_back(self):
        exe = self.tmp / "Cemu_2.6/Cemu.exe"
        touch(exe)
        cemu = self.tmp / "Roaming/Cemu"
        touch(cemu / "controllerProfiles/controller0.xml", "mine")
        record = {}
        with mock.patch.object(self.es, "APPDATA", self.tmp / "Roaming"):
            self.es.patch_cemu(exe, record)
            text = (cemu / "settings.xml").read_text()
            self.assertIn("<check_update>false</check_update>", text)
            self.assertIn("<mlc_path>", text)
            self.assertIn("<TVDevice>default</TVDevice>", text)
            self.assertEqual(self.es.xml_get(text, "Graphic/api"), "1")
            self.assertIn("XInput", (cemu / "controllerProfiles/controller0.xml").read_text())
            for path, saved in record.items():
                (self.es.restore_xml if saved["style"] == "xml" else self.es.restore_whole)(path, saved)
        self.assertFalse((cemu / "settings.xml").exists())
        self.assertEqual((cemu / "controllerProfiles/controller0.xml").read_text(), "mine")
        self.assertFalse((cemu / "controllerProfiles/controller1.xml").exists())

    # Cemu's default OpenGL drew wrong colors or a white or blue screen on Intel graphics, so it gets Vulkan, and the owner's
    # renderer comes back after. The audio section has an api tag too, which stays as it is
    def test_cemu_gets_vulkan_and_its_renderer_comes_back(self):
        exe = self.tmp / "Cemu_2.6/Cemu.exe"
        touch(exe)
        cemu = self.tmp / "Roaming/Cemu"
        mine = "<content>\n    <Graphic>\n        <api>0</api>\n        <VSync>0</VSync>\n    </Graphic>\n    <Audio>\n        <api>0</api>\n    </Audio>\n</content>\n"
        touch(cemu / "settings.xml", mine)
        record = {}
        with mock.patch.object(self.es, "APPDATA", self.tmp / "Roaming"):
            self.es.patch_cemu(exe, record)
            text = (cemu / "settings.xml").read_text()
            self.assertEqual(self.es.xml_get(text, "Graphic/api"), "1")
            self.assertEqual(self.es.xml_get(text, "Audio/api"), "0")
            self.assertEqual(self.es.xml_get(text, "Graphic/VSync"), "0")
            self.es.restore_xml(str(cemu / "settings.xml"), record[str(cemu / "settings.xml")])
        self.assertEqual(self.es.xml_get((cemu / "settings.xml").read_text(), "Graphic/api"), "0")

    def test_a_tag_in_a_section_is_added_with_its_section_and_taken_out_again(self):
        bare = "<content>\n</content>\n"
        added = self.es.xml_set(bare, "Graphic/api", "1")
        self.assertEqual(added, "<content>\n    <Graphic>\n        <api>1</api>\n    </Graphic>\n</content>\n")
        section = "<content>\n    <Graphic>\n        <VSync>0</VSync>\n    </Graphic>\n</content>\n"
        inside = self.es.xml_set(section, "Graphic/api", "1")
        self.assertEqual(inside, "<content>\n    <Graphic>\n        <VSync>0</VSync>\n        <api>1</api>\n    </Graphic>\n</content>\n")
        self.assertEqual(self.es.xml_set(inside, "Graphic/api", None), section)
        self.assertEqual(self.es.xml_set(bare, "Graphic/api", None), bare)

    # re.sub read the backslashes of a Windows path as escapes and stopped at \U
    def test_an_xml_value_with_a_windows_path_is_written_as_it_is(self):
        text = "<content>\n    <mlc_path>old</mlc_path>\n</content>\n"
        path = r"C:\Users\owner\AppData\Local\htpc-suite\programs\cemu\portable\mlc01"
        self.assertEqual(self.es.xml_get(self.es.xml_set(text, "mlc_path", path), "mlc_path"), path)
        self.assertEqual(self.es.xml_get(self.es.xml_set("<content>\n</content>\n", "mlc_path", path), "mlc_path"), path)

    def test_cores_come_from_the_manifest(self):
        m = steam_games.load_manifest(HERE / "steam-games.toml")
        self.assertEqual(self.es.wanted_cores(m), {"mgba_libretro", "mesen_libretro", "snes9x_libretro", "mupen64plus_next_libretro"})

    def test_text_vdf_round_trip(self):
        import text_vdf

        text = (
            '"UserLocalConfigStore"\n{\n\t"apps"\n\t{\n\t\t"440"\n\t\t{\n\t\t\t"UseSteamControllerConfig"\t\t"2"\n\t\t}\n\t}\n'
            '\t"path"\t\t"C:\\\\x \\"y\\""\n}\n'
        )
        data = text_vdf.loads(text)
        self.assertEqual(data["UserLocalConfigStore"]["path"], 'C:\\x "y"')
        self.assertEqual(text_vdf.dumps(data), text)

    def test_games_start_through_play_with_steam_input(self):
        account = self.tmp / "123"
        touch(
            account / "config/localconfig.vdf",
            '"UserLocalConfigStore"\n{\n\t"apps"\n\t{\n\t\t"7"\n\t\t{\n\t\t\t"UseSteamControllerConfig"\t\t"1"\n\t\t}\n\t}\n}\n',
        )
        original = (account / "config/localconfig.vdf").read_text()
        fields = {"exe": '"C:\\Azahar\\azahar.exe"', "LaunchOptions": '"C:\\r\\a.cci"'}
        steam_games.through_play(fields)
        self.assertEqual(fields["exe"], f'"{steam_games.PYTHONW}"')
        self.assertEqual(fields["LaunchOptions"], f'"{steam_games.PLAY}" "C:\\Azahar\\azahar.exe" "C:\\r\\a.cci"')
        record = {}
        steam_games.place_steam_input(account, {7: {"steam_input": "2"}, 8: {"steam_input": "0"}, 9: {}}, record)
        import text_vdf

        apps = text_vdf.loads((account / "config/localconfig.vdf").read_text())["UserLocalConfigStore"]["apps"]
        self.assertEqual((apps["7"]["UseSteamControllerConfig"], apps["8"]["UseSteamControllerConfig"]), ("2", "0"))
        self.assertNotIn("9", apps)
        steam_games.remove_steam_input(account, record)
        apps = text_vdf.loads((account / "config/localconfig.vdf").read_text())["UserLocalConfigStore"]["apps"]
        self.assertEqual(apps["7"], {"UseSteamControllerConfig": "1"})
        self.assertEqual(apps["8"], {})
        self.assertTrue(original)

    @unittest.skipUnless(sys.platform == "win32", "play.py drives Windows windows")
    def test_play_adds_fullscreen_once(self):
        import play

        flags, files, match = play.emulators("C:\\Cemu\\Cemu.exe")
        self.assertEqual(flags, ["-f"])
        self.assertTrue(match("GamePad View - FPS: 60.00"))
        self.assertFalse(match("Cemu 2.6"))
        _, melon, melon_match = play.emulators(str(self.tmp / "melonDS.exe"))
        self.assertEqual(melon[0][2][("Instance0.Window1", "Enabled")], "true")
        self.assertTrue(melon_match("[w2] melonDS 1.1"))
        self.assertEqual(play.emulators("C:\\x\\other.exe"), ([], [], None))


class Updates(unittest.TestCase):
    def setUp(self):
        with mock.patch.object(sys, "platform", "linux"):
            import suite_common
            import suite_core

            importlib.reload(suite_common)
            self.core = importlib.reload(suite_core)

    def tearDown(self):
        import suite_common
        import suite_core

        importlib.reload(suite_common)
        importlib.reload(suite_core)

    def test_flatpak_updates_come_only_from_the_suites_installation(self):
        core = self.core
        listed = {core.SUITE_FLATPAK: "net.pcsx2.PCSX2\n", "--user": "org.example.Browser\n"}
        fake = lambda cmd, **kw: mock.Mock(returncode=0, stdout=next((v for k, v in listed.items() if k in cmd), ""))
        with mock.patch.object(core.shutil, "which", return_value="flatpak"), mock.patch.object(core, "run", side_effect=fake):
            self.assertEqual(core.flatpak_updates(), {"net.pcsx2.PCSX2"})
        # Only an update of the suite's own copy makes a program behind, never one of the owner's copy
        with (
            mock.patch.object(core, "flatpak_updates", return_value={"net.pcsx2.PCSX2"}),
            mock.patch.object(core, "installed_flatpaks", return_value={"net.pcsx2.PCSX2", "info.cemu.Cemu"}),
            mock.patch.object(core, "legacy_flatpaks", return_value=set()),
            mock.patch.object(core, "access_current", return_value=True),
        ):
            self.assertEqual(core.Flatpak.outdated([core.BY_KEY["pcsx2"], core.BY_KEY["cemu"]]), {"pcsx2"})

    def test_a_part_is_behind_when_a_program_it_needs_has_an_update(self):
        core = self.core
        tv = add_tv(core)
        with (
            mock.patch.object(core, "installed_packages", return_value=set(tv.needs)),
            mock.patch.object(core, "flatpak_updates", return_value={"org.example.Browser"}),
            mock.patch.object(core, "all_states", return_value={tv.key: True}),
        ):
            self.assertEqual(core.needs_outdated([tv]), {tv.key})
        with (
            mock.patch.object(core, "installed_packages", return_value=set(tv.needs)),
            mock.patch.object(core, "flatpak_updates", return_value={"org.example.Browser"}),
            mock.patch.object(core, "all_states", return_value={tv.key: False}),
        ):
            self.assertEqual(core.needs_outdated([tv]), set())

    def test_a_part_that_is_on_without_a_program_it_needs_is_behind_and_the_update_installs_it(self):
        core = self.core
        tv = add_tv(core)
        with (
            mock.patch.object(core, "installed_packages", return_value={"org.example.Browser"}),
            mock.patch.object(core, "flatpak_updates", return_value=set()),
            mock.patch.object(core, "all_states", return_value={tv.key: True}),
        ):
            self.assertEqual(core.needs_outdated([tv]), {tv.key})
        with (
            mock.patch.object(core, "installed_packages", return_value={"org.example.Browser"}),
            mock.patch.object(core, "flatpak_updates", return_value=set()),
            mock.patch.object(core.Flatpak, "install") as install,
        ):
            core.update_needs(tv)
        install.assert_called_once_with("org.example.Mapper", "org.example.Mapper", core.SUITE_FLATPAK)

    def test_switching_the_tv_on_installs_what_it_needs(self):
        core = self.core
        tv = add_tv(core)
        with (
            mock.patch.object(core, "is_enabled", side_effect=[False, True]),
            mock.patch.object(core, "remember"),
            mock.patch.object(core.UserFiles, "enable"),
            mock.patch.object(core, "installed_packages", return_value={"org.example.Browser"}),
            mock.patch.object(core.Flatpak, "install") as install,
        ):
            core.set_state(tv, True)
        install.assert_called_once_with("org.example.Mapper", "org.example.Mapper", core.SUITE_FLATPAK)

    def test_refresh_places_new_files_of_a_part_that_is_on(self):
        core = self.core
        tmp = Path(tempfile.mkdtemp())
        tv = add_tv(core)
        for name, _, _ in tv.spec.files[:1] + tv.spec.files[-1:]:
            touch(tmp / "files" / tv.key / name)
        with (
            mock.patch.object(core, "FILES", tmp / "files"),
            mock.patch.object(core, "HOME", tmp),
            mock.patch.object(core, "OWNED", tmp / "owned"),
            mock.patch.object(core, "AVAILABLE", [tv]),
            mock.patch.object(core, "SCRIPTS", [tv]),
        ):
            entry = core.dest_path(tv.spec.files[-1][1])
            core.refresh_user_files()
            self.assertFalse(entry.exists())
            touch(core.dest_path(tv.spec.files[0][1]))
            core.refresh_user_files()
            self.assertTrue(entry.exists())

    @unittest.skipIf(sys.platform == "win32", "making links needs Developer Mode on Windows")
    def test_refresh_leaves_a_part_run_from_its_own_checkout_alone(self):
        core = self.core
        tmp = Path(tempfile.mkdtemp())
        tv = add_tv(core)
        for name, _, _ in tv.spec.files[:1] + tv.spec.files[-1:]:
            touch(tmp / "files" / tv.key / name)
        touch(tmp / "checkout/couch-tv.sh")
        with (
            mock.patch.object(core, "FILES", tmp / "files"),
            mock.patch.object(core, "HOME", tmp),
            mock.patch.object(core, "OWNED", tmp / "owned"),
            mock.patch.object(core, "AVAILABLE", [tv]),
            mock.patch.object(core, "SCRIPTS", [tv]),
        ):
            script = core.dest_path(tv.spec.files[0][1])
            script.parent.mkdir(parents=True, exist_ok=True)
            script.symlink_to(tmp / "checkout/couch-tv.sh")
            core.refresh_user_files()
            self.assertFalse(core.dest_path(tv.spec.files[-1][1]).exists())
            self.assertTrue(script.is_symlink())

    # A shutdown prompt on the couch stops L3 + R3 from closing the game (BUG-47)
    def test_pcsx2_closes_without_a_shutdown_prompt_on_linux(self):
        ini = Path(__file__).resolve().parents[3] / "linux/emulators/PCSX2.ini"
        self.assertIn("ConfirmShutdown = false\n", ini.read_text(encoding="utf-8"))

    def test_refresh_merges_newer_settings_into_files_that_are_on(self):
        core = self.core
        tmp = Path(tempfile.mkdtemp())
        part = core.BY_KEY["emulator-settings"]
        name, rel, _ = part.spec.files[0]
        src = tmp / "files" / part.key / name
        touch(src, "[Core]\nA = 1\nB = 1\n")
        with (
            mock.patch.object(core, "FILES", tmp / "files"),
            mock.patch.object(core, "HOME", tmp),
            mock.patch.object(core, "emulation_files"),
            mock.patch.object(core, "OWNED", tmp / "owned"),
            mock.patch.object(core, "SETTINGS_BASE", tmp / "base"),
            mock.patch.object(core, "SETTINGS_BACKUPS", tmp / "settings-backups"),
            mock.patch.object(core, "AVAILABLE", [part]),
            mock.patch.object(core, "SCRIPTS", [part]),
            mock.patch("save_sync.emulator_running", return_value=False) as running,
        ):
            core.UserFiles.enable(part, {})
            dest = core.dest_path(rel)
            dest.write_text("[Core]\nA = 1\nB = 7\n")
            src.write_text("[Core]\nA = 2\nB = 2\n")
            running.return_value = True
            core.refresh_settings()
            self.assertEqual(dest.read_text(), "[Core]\nA = 1\nB = 7\n")
            running.return_value = False
            core.refresh_settings()
            self.assertEqual(dest.read_text(), "[Core]\nA = 2\nB = 7\n")
            self.assertEqual((tmp / "base" / part.key / name).read_text(), src.read_text())
            core.UserFiles.disable(part)
            self.assertFalse((tmp / "base" / part.key).exists())

    def test_turning_settings_off_waits_for_the_emulators_and_keeps_a_copy_of_the_profiles(self):
        core = self.core
        tmp = Path(tempfile.mkdtemp())
        part = core.BY_KEY["emulator-settings"]
        name, rel, _ = part.spec.files[0]
        touch(tmp / "files" / part.key / name, "[Core]\nA = 1\n")
        with (
            mock.patch.object(core, "FILES", tmp / "files"),
            mock.patch.object(core, "HOME", tmp),
            mock.patch.object(core, "emulation_files"),
            mock.patch.object(core, "OWNED", tmp / "owned"),
            mock.patch.object(core, "SETTINGS_BASE", tmp / "base"),
            mock.patch.object(core, "SETTINGS_BACKUPS", tmp / "settings-backups"),
            mock.patch("save_sync.emulator_running", return_value=False) as running,
        ):
            core.UserFiles.enable(part, {})
            dest = core.dest_path(rel)
            dest.write_text("[Core]\nA = 9\n")
            running.return_value = True
            with self.assertRaises(core.SuiteError):
                core.UserFiles.disable(part)
            self.assertEqual(dest.read_text(), "[Core]\nA = 9\n")
            running.return_value = False
            core.UserFiles.disable(part)
            self.assertFalse(dest.exists())
            copies = list((tmp / "settings-backups").glob(f"*/*/config/{dest.relative_to(dest.parents[2] / 'config')}"))
            self.assertEqual([c.read_text() for c in copies], ["[Core]\nA = 9\n"])

    def test_refresh_places_settings_files_a_newer_suite_added(self):
        core = self.core
        tmp = Path(tempfile.mkdtemp())
        part = core.BY_KEY["emulator-settings"]
        (first, _, _), (added, added_rel, _) = part.spec.files[0], part.spec.files[1]
        touch(tmp / "files" / part.key / first, "[Core]\nA = 1\n")
        with (
            mock.patch.object(core, "FILES", tmp / "files"),
            mock.patch.object(core, "HOME", tmp),
            mock.patch.object(core, "emulation_files"),
            mock.patch.object(core, "OWNED", tmp / "owned"),
            mock.patch.object(core, "SETTINGS_BASE", tmp / "base"),
            mock.patch.object(core, "SETTINGS_BACKUPS", tmp / "settings-backups"),
            mock.patch.object(core, "AVAILABLE", [part]),
            mock.patch.object(core, "SCRIPTS", [part]),
            mock.patch("save_sync.emulator_running", return_value=False) as running,
        ):
            core.UserFiles.enable(part, {})
            dest = core.dest_path(added_rel)
            touch(dest, "[Old]\nB = 1\n")
            touch(tmp / "files" / part.key / added, "[New]\nB = 2\n")
            running.return_value = True
            core.refresh_settings()
            self.assertEqual(dest.read_text(), "[Old]\nB = 1\n")
            running.return_value = False
            core.refresh_settings()
            self.assertEqual(dest.read_text(), "[New]\nB = 2\n")
            self.assertEqual(Path(f"{dest}{core.BACKUP}").read_text(), "[Old]\nB = 1\n")
            self.assertIn(str(dest), core._owned())
            core.UserFiles.disable(part)
            # Switching off deletes the suite's profiles, backups and all
            self.assertFalse(dest.parents[2].exists())

    @unittest.skipIf(sys.platform == "win32", "The settings profiles are Linux only")
    def test_save_sync_reads_the_save_folders_of_the_settings_profile(self):
        import save_sync

        tmp = Path(tempfile.mkdtemp())
        touch(tmp / ".var/app/org.libretro.RetroArch/config/retroarch/retroarch.cfg", 'savefile_directory = "/desktop"\n')
        with mock.patch.object(save_sync, "HOME", tmp):
            self.assertEqual(dict((n, r) for n, r, *_ in save_sync.linux_sets())["retroarch"], Path("/desktop"))
            touch(tmp / ".var/app/org.libretro.RetroArch/htpc/config/retroarch/retroarch.cfg", 'savefile_directory = "/couch"\n')
            self.assertEqual(dict((n, r) for n, r, *_ in save_sync.linux_sets())["retroarch"], Path("/couch"))

    def test_settings_an_older_suite_placed_move_into_the_profiles(self):
        core = self.core
        tmp = Path(tempfile.mkdtemp())
        ini = ".var/app/net.pcsx2.PCSX2/config/PCSX2/inis/PCSX2.ini"
        toml = ".var/app/net.kuribo64.melonDS/config/melonDS/melonDS.toml"
        cemu = ".config/Cemu/settings.xml"
        touch(tmp / ini, "tuned on the couch")
        touch(tmp / cemu, "cemu on the couch")
        touch(tmp / f"{cemu}{core.BACKUP}", "the owner's cemu")
        touch(tmp / f"{ini}{core.BACKUP}", "the owner's own")
        touch(tmp / toml, "made by the suite")
        touch(tmp / "owned", f"{tmp / ini}\n{tmp / toml}\n{tmp / cemu}\n")
        with (
            mock.patch.object(core, "HOME", tmp),
            mock.patch.object(core, "OWNED", tmp / "owned"),
            mock.patch("save_sync.emulator_running", side_effect=lambda names: names == ("melonds",)),
        ):
            owned = core.move_settings(core._owned())
            profile = tmp / ".var/app/net.pcsx2.PCSX2/htpc/config/PCSX2/inis/PCSX2.ini"
            self.assertEqual(profile.read_text(), "tuned on the couch")
            self.assertEqual((tmp / ini).read_text(), "the owner's own")
            self.assertFalse(Path(f"{tmp / ini}{core.BACKUP}").exists())
            cemu_profile = tmp / ".var/app/info.cemu.Cemu/htpc/config/Cemu/settings.xml"
            self.assertEqual(cemu_profile.read_text(), "cemu on the couch")
            self.assertEqual((tmp / cemu).read_text(), "the owner's cemu")
            self.assertEqual(owned, {str(profile), str(cemu_profile), str(tmp / toml)})
            # melonDS is running, so its file waits for the next refresh
            self.assertEqual((tmp / toml).read_text(), "made by the suite")

    def test_emulation_files_fill_in_what_is_missing_and_keep_the_rest(self):
        core = self.core
        import emulator_settings as es

        tmp = Path(tempfile.mkdtemp())
        live = tmp / core.RETROARCH / "overlays/pegasus"
        touch(live / "n64.png", "changed by hand")
        touch(tmp / core.RETROARCH / "cores/mgba_libretro.so", "already here")
        touch(tmp / "files/config/steam-games.toml", 'a = "cores/mgba_libretro.so" b = "cores/snes9x_libretro.so"\n')

        def fake_download(url, dest, mode=None, timeout=300):
            import zipfile

            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(dest, "w") as z:
                z.writestr(url.rsplit("/", 1)[1].removesuffix(".zip"), "core")

        fetched = []
        with (
            mock.patch.object(core, "HOME", tmp),
            mock.patch.object(core, "WINDOWS", False),
            mock.patch.object(core, "FILES", tmp / "files"),
            mock.patch.object(core, "SHARE", tmp / "share"),
            mock.patch.object(core, "download", fake_download),
            mock.patch.object(es, "fetch_bezel", lambda name, folder, record: fetched.append(name)),
        ):
            core.emulation_files()
        self.assertNotIn("n64.png", fetched)
        self.assertIn("N64.cfg", fetched)
        self.assertEqual((tmp / core.RETROARCH / "cores/mgba_libretro.so").read_text(), "already here")
        self.assertEqual((tmp / core.RETROARCH / "cores/snes9x_libretro.so").read_text(), "core")
        self.assertTrue((tmp / "Emulation/bios").is_dir() and (tmp / "Emulation/saves/melonds/saves").is_dir())

    def test_an_older_emudeck_hook_is_taken_away_and_emudeck_kept(self):
        core = self.core
        tmp = Path(tempfile.mkdtemp())
        settings = tmp / ".config/EmuDeck/settings.sh"
        touch(settings, "emudeck=1\n" + core.OLD_HOOK_LINE + "\n")
        couch = tmp / ".config/EmuDeck/htpc-couch.sh"
        touch(couch, "fixes")
        owned = {str(couch)}
        with (
            mock.patch.object(core, "HOME", tmp),
            mock.patch.object(core, "FILES", tmp / "files"),
            mock.patch.object(core, "_owned", lambda: owned),
            mock.patch.object(core, "_save_owned", lambda o: None),
        ):
            core.retire_emudeck_hook()
            core.retire_emudeck_hook()
        self.assertEqual(settings.read_text(), "emudeck=1\n")
        self.assertFalse(couch.exists())

    def test_retroarch_install_brings_back_its_bezels(self):
        core = self.core
        retroarch = core.BY_KEY["retroarch"]
        with (
            mock.patch.object(core.Flatpak, "install"),
            mock.patch.object(core, "write_access"),
            mock.patch.object(core, "release_legacy"),
            mock.patch.object(core, "emulation_files") as restore,
        ):
            core.Flatpak.enable(retroarch, {})
        restore.assert_called_once_with()

    def test_update_takes_needed_flatpaks_only_from_the_suites_installation(self):
        core = self.core
        tv = add_tv(core)
        updates = {"org.example.Browser"}
        with (
            mock.patch.object(core, "installed_packages", return_value=set(tv.needs)),
            mock.patch.object(core, "flatpak_updates", return_value=updates),
            mock.patch.object(core, "all_states", return_value={tv.key: True}),
            mock.patch.object(core, "kinds_outdated", return_value=set()),
            mock.patch.object(core, "repoint_steam", return_value=[]),
            mock.patch.object(core, "flatpak_turn", contextlib.nullcontext),
            mock.patch.object(core, "flatpak_copies", side_effect=lambda app, _scope: [app]),
            mock.patch.object(core, "check") as check,
        ):
            self.assertEqual(core.update([tv.key]), [])
        check.assert_called_once_with(
            ["flatpak", "update", core.SUITE_FLATPAK, "-y", "--noninteractive", "org.example.Browser"], "updating org.example.Browser"
        )

    def test_update_result_is_shown_once(self):
        core = self.core
        tmp = Path(tempfile.mkdtemp())
        with mock.patch.object(core, "UPDATE_RESULT", tmp / "suite-update.result"):
            self.assertIsNone(core.take_update_result())
            (tmp / "suite-update.result").write_text("HTPC Suite updated\n")
            self.assertEqual(core.take_update_result(), "HTPC Suite updated")
            self.assertIsNone(core.take_update_result())

    def test_nothing_new_starts_no_installer(self):
        core = self.core
        with (
            mock.patch.object(core, "source", return_value={"repo": "/h", "commit": "a"}),
            mock.patch.object(core, "suite_behind", return_value=0),
            mock.patch.object(core, "add_ons_behind", return_value=({}, [])),
            mock.patch.object(core.subprocess, "Popen") as popen,
        ):
            self.assertFalse(core.update_suite())
        popen.assert_not_called()

    def test_an_add_on_update_pulls_its_checkout_and_reinstalls_quietly(self):
        core = self.core
        tmp = Path(tempfile.mkdtemp())
        add_on = mock.Mock(key="tv", parts=(), repo=lambda: "/k", behind=lambda: "1 new change")
        add_on.name = "Couch TV"
        with (
            mock.patch.object(core, "source", return_value={"repo": "/h", "commit": "a"}),
            mock.patch.object(core, "suite_behind", return_value=0),
            mock.patch.object(core.add_ons, "ADD_ONS", [add_on]),
            mock.patch.object(core, "UPDATE_LOG", tmp / "log"),
            mock.patch.object(core, "UPDATE_RESULT", tmp / "result"),
            mock.patch.object(core, "git", return_value=mock.Mock(stdout="")),
            mock.patch.object(core, "fast_forward") as ff,
            mock.patch.object(core.subprocess, "Popen") as popen,
        ):
            self.assertTrue(core.update_suite())
        ff.assert_called_once_with("/k")
        plan = json.loads((tmp / "suite-update-plan.json").read_text())
        self.assertEqual(plan["command"], ["bash", str(Path("/h/linux/install.sh")), "--from-tray"])
        self.assertTrue(popen.call_args.args[0][1].endswith("update_guard.py"))
        self.assertTrue(popen.call_args.kwargs["start_new_session"])

    def test_local_commits_move_to_a_branch_on_this_pc_before_main_follows_upstream(self):
        core = self.core
        tmp = Path(tempfile.mkdtemp())

        def sh(repo, *args):
            return core.git(str(repo), *args).stdout.strip()

        core.check(["git", "init", "--quiet", "--bare", "-b", "main", str(tmp / "origin.git")], "git init")
        for name in ("mine", "other"):
            core.check(["git", "clone", "--quiet", str(tmp / "origin.git"), str(tmp / name)], "git clone")
            sh(tmp / name, "config", "user.email", "t@t")
            sh(tmp / name, "config", "user.name", "t")
        sh(tmp / "mine", "commit", "--quiet", "--allow-empty", "-m", "base")
        sh(tmp / "mine", "push", "--quiet", "-u", "origin", "main")
        sh(tmp / "other", "pull", "--quiet")
        sh(tmp / "other", "commit", "--quiet", "--allow-empty", "-m", "upstream")
        sh(tmp / "other", "push", "--quiet")
        touch(tmp / "mine/a.txt", "work")
        sh(tmp / "mine", "add", "a.txt")
        sh(tmp / "mine", "commit", "--quiet", "-m", "local")
        sh(tmp / "mine", "fetch", "--quiet")
        local = sh(tmp / "mine", "rev-parse", "HEAD")

        core.fast_forward(str(tmp / "mine"))
        self.assertEqual(sh(tmp / "mine", "rev-parse", "HEAD"), sh(tmp / "mine", "rev-parse", "origin/main"))
        branch = sh(tmp / "mine", "branch", "--list", "wip/auto-*", "--format=%(refname:short)")
        self.assertEqual(sh(tmp / "mine", "rev-parse", branch), local)
        self.assertEqual(sh(tmp / "origin.git", "branch", "--list", "wip/*"), "")

    def channel_repos(self):
        core = self.core
        tmp = Path(tempfile.mkdtemp())

        def sh(repo, *args):
            return core.git(str(repo), *args).stdout.strip()

        core.check(["git", "init", "--quiet", "--bare", "-b", "nightly", str(tmp / "origin.git")], "git init")
        for name in ("dev", "pc"):
            core.check(["git", "clone", "--quiet", str(tmp / "origin.git"), str(tmp / name)], "git clone")
            sh(tmp / name, "config", "user.email", "t@t")
            sh(tmp / name, "config", "user.name", "t")
        sh(tmp / "dev", "commit", "--quiet", "--allow-empty", "-m", "release")
        sh(tmp / "dev", "push", "--quiet", "-u", "origin", "nightly")
        sh(tmp / "dev", "push", "--quiet", "origin", "nightly:stable")
        sh(tmp / "pc", "pull", "--quiet")
        return tmp, sh

    def behind_on(self, tmp, sh, channel, commit=None):
        core = self.core
        src = {"repo": str(tmp / "pc"), "commit": commit or sh(tmp / "pc", "rev-parse", "HEAD")}
        with (
            mock.patch.object(core, "source", return_value=src),
            mock.patch.object(core, "CHANNEL_FILE", tmp / "update-channel"),
        ):
            core.set_update_channel(channel)
            return core.suite_behind()

    # On 19 December 2026 the repo's history was rewritten, so every PC's checkout shares no commit with it
    def test_a_rewritten_history_is_followed_with_its_tags(self):
        core = self.core
        tmp, sh = self.channel_repos()
        sh(tmp / "pc", "tag", "v0.1.0")
        sh(tmp / "dev", "switch", "--quiet", "--orphan", "rewritten")
        sh(tmp / "dev", "commit", "--quiet", "--allow-empty", "-m", "release again")
        sh(tmp / "dev", "tag", "v0.1.0")
        sh(tmp / "dev", "push", "--quiet", "--force", "origin", "rewritten:nightly", "rewritten:stable", "v0.1.0")
        for channel in ("nightly", "stable"):
            self.behind_on(tmp, sh, channel)
            self.assertEqual(sh(tmp / "pc", "rev-parse", "v0.1.0"), sh(tmp / "dev", "rev-parse", "rewritten"))
        core.fast_forward(str(tmp / "pc"))
        self.assertEqual(sh(tmp / "pc", "rev-parse", "HEAD"), sh(tmp / "dev", "rev-parse", "rewritten"))
        self.assertEqual(self.behind_on(tmp, sh, "nightly"), 0)

    def test_stable_is_the_default_channel(self):
        core = self.core
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with mock.patch.object(core, "CHANNEL_FILE", tmp / "missing"), mock.patch.object(core, "SOURCE", tmp / "source.json"):
            self.assertEqual(core.update_channel(), "stable")
            with self.assertRaises(core.SuiteError):
                core.set_update_channel("beta")

    def test_a_build_follows_its_own_channel_until_one_is_chosen(self):
        core = self.core
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source = tmp / "source.json"
        source.write_text("\ufeff" + json.dumps({"repo": "x", "commit": "c", "build": {"channel": "nightly"}}), encoding="utf-8")
        with mock.patch.object(core, "CHANNEL_FILE", tmp / "update-channel"), mock.patch.object(core, "SOURCE", source):
            self.assertEqual(core.update_channel(), "nightly")
            core.set_update_channel("stable")
            self.assertEqual(core.update_channel(), "stable")

    def test_a_channel_with_no_build_is_not_released(self):
        core = self.core
        missing = core.urllib.error.HTTPError("u", 404, "Not Found", {}, None)
        down = core.urllib.error.HTTPError("u", 503, "Unavailable", {}, None)
        with mock.patch.object(core, "fetch_json", side_effect=missing):
            self.assertIs(core.channel_released("stable"), False)
        with mock.patch.object(core, "fetch_json", side_effect=down):
            self.assertIsNone(core.channel_released("stable"))
        with mock.patch.object(core, "fetch_json", return_value={"commit": "c"}):
            self.assertIs(core.channel_released("nightly"), True)

    def test_stable_ignores_nightly_until_a_release_includes_it(self):
        tmp, sh = self.channel_repos()
        sh(tmp / "dev", "commit", "--quiet", "--allow-empty", "-m", "nightly only")
        sh(tmp / "dev", "push", "--quiet")
        self.assertEqual(self.behind_on(tmp, sh, "stable"), 0)
        self.assertEqual(self.behind_on(tmp, sh, "nightly"), 1)
        sh(tmp / "dev", "push", "--quiet", "origin", "nightly:stable")
        self.assertEqual(self.behind_on(tmp, sh, "stable"), 1)

    def test_a_pc_ahead_of_stable_keeps_its_build(self):
        tmp, sh = self.channel_repos()
        sh(tmp / "dev", "commit", "--quiet", "--allow-empty", "-m", "nightly only")
        sh(tmp / "dev", "push", "--quiet")
        sh(tmp / "pc", "pull", "--quiet")
        self.assertEqual(self.behind_on(tmp, sh, "stable"), 0)

    def test_moving_to_stable_tracks_its_branch_and_fast_forwards(self):
        core = self.core
        tmp, sh = self.channel_repos()
        sh(tmp / "dev", "commit", "--quiet", "--allow-empty", "-m", "release two")
        sh(tmp / "dev", "push", "--quiet", "origin", "nightly", "nightly:stable")
        self.assertEqual(self.behind_on(tmp, sh, "stable"), 1)
        with mock.patch.object(core, "CHANNEL_FILE", tmp / "update-channel"):
            core.move_to_channel(str(tmp / "pc"))
            core.fast_forward(str(tmp / "pc"))
        self.assertEqual(sh(tmp / "pc", "branch", "--show-current"), "stable")
        self.assertEqual(sh(tmp / "pc", "rev-parse", "HEAD"), sh(tmp / "dev", "rev-parse", "HEAD"))

    def test_a_backported_fix_reaches_stable_without_nightly_work(self):
        tmp, sh = self.channel_repos()
        sh(tmp / "dev", "commit", "--quiet", "--allow-empty", "-m", "nightly feature")
        sh(tmp / "dev", "commit", "--quiet", "--allow-empty", "-m", "fix")
        fix = sh(tmp / "dev", "rev-parse", "HEAD")
        sh(tmp / "dev", "switch", "--quiet", "-c", "stable", "--track", "origin/stable")
        sh(tmp / "dev", "cherry-pick", "--allow-empty", "-x", fix)
        sh(tmp / "dev", "switch", "--quiet", "nightly")
        sh(tmp / "dev", "merge", "--quiet", "--no-edit", "stable")
        sh(tmp / "dev", "push", "--quiet", "--atomic", "origin", "nightly", "stable")
        sh(tmp / "pc", "switch", "--quiet", "-c", "stable", "--track", "origin/stable")
        self.assertEqual(self.behind_on(tmp, sh, "stable"), 1)
        self.core.fast_forward(str(tmp / "pc"))
        self.assertEqual(sh(tmp / "pc", "rev-parse", "HEAD"), sh(tmp / "dev", "rev-parse", "stable"))
        self.assertEqual(self.behind_on(tmp, sh, "stable"), 0)
        self.assertGreater(self.behind_on(tmp, sh, "nightly"), 0)

    def test_a_feature_branch_stays_on_its_branch(self):
        core = self.core
        tmp, sh = self.channel_repos()
        sh(tmp / "pc", "switch", "--quiet", "-c", "feat/mine")
        with mock.patch.object(core, "CHANNEL_FILE", tmp / "update-channel"):
            core.set_update_channel("stable")
            self.assertEqual(core.channel_move(str(tmp / "pc")), "")
            core.move_to_channel(str(tmp / "pc"))
        self.assertEqual(sh(tmp / "pc", "branch", "--show-current"), "feat/mine")

    def test_uncommitted_changes_stop_the_update(self):
        core = self.core
        with (
            mock.patch.object(core, "source", return_value={"repo": "/h", "commit": "a"}),
            mock.patch.object(core, "suite_behind", return_value=1),
            mock.patch.object(core, "add_ons_behind", return_value=({}, [])),
            mock.patch.object(core, "git", return_value=mock.Mock(stdout=" M README\n")),
            mock.patch.object(core, "fast_forward") as ff,
            mock.patch.object(core.subprocess, "Popen") as popen,
        ):
            self.assertRaisesRegex(core.SuiteError, "uncommitted", core.update_suite)
        ff.assert_not_called()
        popen.assert_not_called()


class SaveSync(unittest.TestCase):
    def setUp(self):
        import save_sync

        self.ss = save_sync
        self.tmp = Path(tempfile.mkdtemp())
        self.remote = self.tmp / "share/Saves"
        self.remote.mkdir(parents=True)
        self.account = {}
        self.patches = [
            mock.patch.object(save_sync, "REMOTE", self.remote),
            mock.patch.object(save_sync, "reachable", return_value=True),
            mock.patch.object(save_sync, "LOG", self.tmp / "log"),
            # Choosing a save takes the sync lock, which must never be the installed suite's
            mock.patch.object(save_sync, "LOCK", self.tmp / "save-sync.lock"),
            mock.patch.object(save_sync, "WAITING", self.tmp / "waiting"),
            mock.patch.object(save_sync, "SYNC", self.tmp / "sync"),
            mock.patch.object(save_sync, "_yields", False),
            # No time limit, so these syncs run to the end
            mock.patch.object(save_sync, "_deadline", None),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    # Runs one step as the named machine, each with its own saves folder, sync state and logged in Steam account
    def on(self, machine, fn, *args, sets=None):
        base = self.tmp / machine
        sets = sets or [("melonds", base / "saves", ["*.sav"], []), ("azahar", base / "sdmc", ["Nintendo 3DS/*/*/title/*/*/data/**"], [])]
        with (
            mock.patch.object(self.ss, "SYNC", base / "sync"),
            mock.patch.object(self.ss, "BACKUPS", base / "backups"),
            mock.patch.object(self.ss, "save_sets", return_value=sets),
            mock.patch.object(self.ss, "steam_users", return_value={}),
            mock.patch.object(self.ss, "steam_account", return_value=self.account.get(machine, "100")),
            mock.patch.object(self.ss, "convert_cards"),
        ):
            return fn(*args)

    def save(self, machine, name, text):
        touch(self.tmp / machine / "saves" / name, text)

    def read(self, machine, name):
        return (self.tmp / machine / "saves" / name).read_text()

    def test_each_result_is_logged_while_the_sync_runs_and_a_summary_at_the_end(self):
        self.save("a", "Kart.sav", "one")
        self.save("a", "Zelda.sav", "two")
        # Saves of the same age go in name order
        for name in ("Kart.sav", "Zelda.sav"):
            os.utime(self.tmp / "a/saves" / name, (1e9, 1e9))
        seen = []
        real_copy = self.ss.copy

        # The log is read part way through, the way the tray's log window reads it
        def copy(src, dest):
            seen.append((self.tmp / "log").read_text() if (self.tmp / "log").exists() else "")
            real_copy(src, dest)

        clock = iter(range(0, 1000, 11))
        with mock.patch.object(self.ss, "copy", side_effect=copy), mock.patch.object(self.ss.time, "monotonic", side_effect=lambda: next(clock)):
            self.on("a", self.ss.sync)
        self.assertIn("sent melonds/Kart.sav", seen[1])
        log = (self.tmp / "log").read_text()
        self.assertIn("sync started for Steam account 100", log)
        self.assertIn("melonds: 1 of 2 files checked", log)
        self.assertRegex(log, r"sync finished in \d+s: 2 sent\n")
        self.on("a", self.ss.sync)
        self.assertTrue((self.tmp / "log").read_text().rstrip().endswith("nothing changed"))

    def test_a_lock_frees_once_its_sync_is_gone_but_a_running_sync_keeps_it(self):
        lock = self.tmp / "save-sync.lock"
        with mock.patch.object(self.ss, "LOCK", lock):
            # Python itself, since a Unix "true" isn't there from PowerShell on Windows
            dead = __import__("subprocess").Popen([sys.executable, "-c", ""])
            dead.wait()
            lock.write_text(str(dead.pid))
            os.utime(lock, (time.time() - 10, time.time() - 10))
            self.assertTrue(self.ss.locked(0))
            self.assertEqual(lock.read_text(), str(os.getpid()))
            os.utime(lock, (time.time() - 3600, time.time() - 3600))
            self.assertFalse(self.ss.locked(0))

    def test_a_sync_by_hand_waits_for_the_game_to_close(self):
        out = io.StringIO()
        with (
            mock.patch.object(self.ss, "emulator_running", return_value=True),
            mock.patch.object(self.ss, "run_locked") as run,
            contextlib.redirect_stdout(out),
        ):
            self.assertEqual(self.ss.main(["sync"]), 0)
        run.assert_not_called()
        self.assertIn("Close the game first", json.loads(out.getvalue())["errors"][0])

    def test_a_sync_before_a_game_stops_at_its_deadline_and_the_next_one_finishes(self):
        self.save("laptop", "Kart.sav", "lap 1")
        with mock.patch.object(self.ss, "_deadline", time.monotonic() - 1):
            report = self.on("laptop", self.ss.sync)
        self.assertTrue(report["late"])
        self.assertEqual(report["pushed"], [])
        self.assertFalse((self.remote / "100/melonds/Kart.sav").exists())
        # The sync after the game clears the deadline first, so it does what the one before left
        with (
            mock.patch.object(self.ss, "_deadline", time.monotonic() - 1),
            mock.patch.object(self.ss, "run_locked", side_effect=lambda **kw: self.on("laptop", self.ss.sync)),
        ):
            with mock.patch.object(self.ss, "ON", self.tmp / "on"):
                (self.tmp / "on").write_text("")
                self.assertEqual(self.ss.after_game()["pushed"], ["melonds/Kart.sav"])

    def test_a_scan_lists_each_level_at_once_and_gives_each_saves_size(self):
        root = self.tmp / "scan"
        for rel in ("top.sav", "a/b/c/deep.sav", "a/x.sav", "z/y.sav", ".htpc-keep/skip.sav", "a/half.sav" + self.ss.TMP):
            touch(root / rel, rel)
        stats = {}
        found = self.ss.scan(root, ["**"], [], stats=stats)
        self.assertEqual(sorted(found), ["a/b/c/deep.sav", "a/x.sav", "top.sav", "z/y.sav"])
        self.assertEqual(found["a/b/c/deep.sav"], root / "a/b/c/deep.sav")
        self.assertEqual({rel: st.st_size for rel, st in stats.items()}, {rel: len(rel) for rel in found})
        self.assertEqual(sorted(self.ss.scan(self.tmp / "missing", ["**"], [])), [])

    def test_a_listing_reads_each_saves_size_and_time_on_its_own_thread(self):
        root = self.tmp / "listed"
        touch(root / "Kart.sav", "lap 1")
        (root / "folder").mkdir()
        entries = {e.name: e for e in self.ss.listing(root, stat=True)}
        # Gone from disk, so only a size and time read during the listing can still be there
        (root / "Kart.sav").unlink()
        self.assertEqual(entries["Kart.sav"].stat().st_size, 5)
        self.assertTrue(entries["folder"].is_dir())
        touch(root / "Kart.sav", "lap 1")
        unread = {e.name: e for e in self.ss.listing(root)}
        (root / "Kart.sav").unlink()
        # Windows fills every entry's size and time from the listing itself, so only elsewhere does an unread one go to disk
        if sys.platform != "win32":
            with self.assertRaises(FileNotFoundError):
                unread["Kart.sav"].stat()

    def test_the_newest_saves_are_checked_first(self):
        self.save("laptop", "Kart.sav", "old")
        self.save("laptop", "Zelda.sav", "new")
        self.save("laptop", "Mario.sav", "middle")
        for name, age in (("Kart.sav", 3000), ("Mario.sav", 2000), ("Zelda.sav", 1000)):
            when = time.time() - age
            os.utime(self.tmp / "laptop/saves" / name, (when, when))
        self.assertEqual(self.on("laptop", self.ss.sync)["pushed"], ["melonds/Zelda.sav", "melonds/Mario.sav", "melonds/Kart.sav"])

    def test_a_game_s_saves_join_its_account_index_and_the_next_start_checks_only_those(self):
        self.save("laptop", "Kart.sav", "lap 1")
        self.save("laptop", "Zelda.sav", "old")
        old = time.time() - 3600
        os.utime(self.tmp / "laptop/saves/Zelda.sav", (old, old))
        self.on("laptop", self.ss.sync, 15, ["melonds"], "/home/x/Emulation/roms/nds/Kart.nds", time.time() - 60)
        self.assertEqual(json.loads((self.remote / "100" / self.ss.GAMES).read_text()), {"kart.nds": {"melonds": ["Kart.sav"]}})
        self.save("laptop", "Kart.sav", "lap 2")
        self.save("laptop", "Zelda.sav", "new")
        self.on("laptop", self.ss.sync)
        # The next start of the game never walks the share, and leaves the other game's save for later
        with mock.patch.object(self.ss, "shared_saves", side_effect=AssertionError("walked the share")):
            report = self.on("desk", self.ss.sync, 15, ["melonds"], "C:\\ROMs\\Kart.nds")
        self.assertEqual(report["pulled"], ["melonds/Kart.sav"])
        self.assertEqual(self.read("desk", "Kart.sav"), "lap 2")
        self.assertIn("checking the 1 saves of C:\\ROMs\\Kart.nds only", (self.tmp / "log").read_text())
        # A game the index lacks, or lacks for one of the emulators asked for, gets the full check
        self.assertIsNone(self.ss.game_files("100", "Mario.nds", ["melonds"]))
        self.assertIsNone(self.ss.game_files("100", "Kart.nds", ["melonds", "azahar"]))

    def test_each_steam_account_keeps_its_own_game_index(self):
        self.account["other"] = "200"
        self.save("laptop", "Kart.sav", "mine")
        self.save("other", "Kart.sav", "theirs")
        self.save("other", "Ghost.sav", "theirs too")
        since = time.time() - 60
        self.on("laptop", self.ss.sync, 15, ["melonds"], "Kart.nds", since)
        self.on("other", self.ss.sync, 15, ["melonds"], "Kart.nds", since)
        self.assertEqual(json.loads((self.remote / "100" / self.ss.GAMES).read_text())["kart.nds"], {"melonds": ["Kart.sav"]})
        self.assertEqual(sorted(json.loads((self.remote / "200" / self.ss.GAMES).read_text())["kart.nds"]["melonds"]), ["Ghost.sav", "Kart.sav"])

    def test_a_save_another_pc_made_during_the_game_is_not_counted_as_the_game_s(self):
        since = time.time() - 60
        self.save("desk", "Zelda.sav", "made on the desk meanwhile")
        self.on("desk", self.ss.sync)
        self.save("laptop", "Kart.sav", "lap 1")
        report = self.on("laptop", self.ss.sync, 15, ["melonds"], "Kart.nds", since)
        self.assertEqual(report["pulled"], ["melonds/Zelda.sav"])
        self.assertEqual(json.loads((self.remote / "100" / self.ss.GAMES).read_text()), {"kart.nds": {"melonds": ["Kart.sav"]}})

    def test_one_pc_at_a_time_changes_the_index_and_a_lock_left_behind_is_taken_over(self):
        index = self.remote / "100" / self.ss.GAMES
        index.parent.mkdir(parents=True)
        lock = index.with_name(index.name + ".lock")
        with mock.patch.object(self.ss, "INDEX_LOCK_WAIT", 0.3):
            with self.ss.IndexLock(index):
                self.assertIn("pid", json.loads(lock.read_text()))
                with self.assertRaises(TimeoutError):
                    with self.ss.IndexLock(index):
                        pass
                # The sync after a game goes on without adding to the index while another PC holds it
                self.ss.learn_game("100", "Kart.nds", {"melonds": ["Kart.sav"]})
                self.assertFalse(index.exists())
                self.assertIn("couldn't add kart.nds to the game index", (self.tmp / "log").read_text())
            self.assertFalse(lock.exists())
            lock.write_text("{}")
            old = time.time() - self.ss.INDEX_LOCK_STALE - 10
            os.utime(lock, (old, old))
            self.ss.learn_game("100", "Kart.nds", {"melonds": ["Kart.sav"]})
        self.assertEqual(json.loads(index.read_text()), {"kart.nds": {"melonds": ["Kart.sav"]}})
        self.assertFalse(lock.exists())

    def notices(self):
        on = self.tmp / "notices-on"
        on.touch()
        return mock.patch.multiple(self.ss, NOTICES_ON=on, PROGRESS=self.tmp / "progress.json")

    def unsynced(self, machine="laptop", acct="100"):
        return json.loads((self.tmp / machine / "sync/accounts" / acct / self.ss.UNSYNCED).read_text())

    def test_with_notices_on_a_sync_writes_its_progress_and_the_games_not_on_the_share(self):
        self.save("laptop", "Kart.sav", "lap 1")
        with self.notices():
            self.on("laptop", self.ss.run_locked, 0, 15, ["melonds"], "Kart.nds", time.time() - 60)
            progress = json.loads((self.tmp / "progress.json").read_text())
            self.assertEqual((progress["pushed"], progress["pulled"], progress["offline"]), (1, 0, False))
            self.assertTrue(progress["done"])
            self.assertEqual(self.unsynced()["games"], {})
            # Played while the share is away, the game is listed from the index kept on this PC
            self.save("laptop", "Kart.sav", "lap 2")
            with mock.patch.object(self.ss, "reachable", return_value=False):
                self.on("laptop", self.ss.run_locked, 0, 15)
            listed = self.unsynced()
            self.assertTrue(listed["offline"])
            self.assertEqual(listed["games"]["kart.nds"]["files"], 1)
            self.on("laptop", self.ss.run_locked, 0, 15)
            self.assertEqual(self.unsynced()["games"], {})
        # With notices off nothing is written for the tray
        (self.tmp / "progress.json").unlink()
        self.on("laptop", self.ss.run_locked, 0, 15)
        self.assertFalse((self.tmp / "progress.json").exists())

    def test_a_game_started_before_its_saves_were_checked_is_told_and_listed_until_a_sync_checks_it(self):
        told = []
        on = self.tmp / "on"
        on.touch()
        with (
            self.notices(),
            mock.patch.multiple(self.ss, ON=on, PLAYING=self.tmp / "playing", LAST_GAME=self.tmp / "last-game.json"),
            mock.patch.object(self.ss, "tell", side_effect=lambda title, *a, **k: told.append(title)),
            mock.patch.object(self.ss, "run_locked", return_value={"late": True, "offline": False}),
            mock.patch.object(self.ss, "read_owner", return_value="100"),
            mock.patch.object(self.ss, "saves_missing", return_value=False),
            # before_game sets the deadline for its own process, so it mustn't outlive the test
            mock.patch.multiple(self.ss, _deadline=None, _yields=False),
        ):
            self.on("laptop", self.ss.before_game, os.getpid(), ["melonds"], "/roms/nds/Kart.nds")
            self.assertEqual(told, ["Kart started before its saves were checked"])
            self.assertIn("kart.nds", self.unsynced()["unchecked"])
            self.assertEqual(self.unsynced()["names"], {"kart.nds": "Kart"})
            self.on("laptop", self.ss.record_unsynced, "100", True, {"offline": False}, None, True)
        self.assertEqual(self.unsynced()["unchecked"], {})

    def test_a_save_copy_makes_shutdown_and_sleep_wait_a_moment(self):
        started = []
        proc = mock.Mock()
        with (
            mock.patch.object(self.ss, "_progress", {}),
            mock.patch.object(self.ss, "WINDOWS", False),
            mock.patch.object(self.ss.shutil, "which", return_value="/usr/bin/systemd-inhibit"),
            mock.patch.object(self.ss.subprocess, "Popen", side_effect=lambda cmd, **k: started.append(cmd) or proc),
        ):
            self.ss.hold_shutdown()
            self.ss.hold_shutdown()
            self.ss.release_shutdown()
        self.assertEqual(len(started), 1)
        self.assertIn("--mode=delay", started[0])
        self.assertIn("--what=shutdown:sleep", started[0])
        proc.terminate.assert_called_once()
        # Without notices nothing waits
        with mock.patch.object(self.ss.subprocess, "Popen", side_effect=AssertionError("inhibited")):
            self.ss.hold_shutdown()

    def test_an_entry_keeps_the_newest_files_up_to_its_limit(self):
        with mock.patch.object(self.ss, "GAME_FILES_MAX", 3):
            self.ss.learn_game("100", "Kart.nds", {"melonds": ["a", "b"]})
            self.ss.learn_game("100", "Kart.nds", {"melonds": ["c", "a"]})
        self.assertEqual(json.loads((self.remote / "100" / self.ss.GAMES).read_text())["kart.nds"]["melonds"], ["c", "a", "b"])

    def test_the_sync_after_a_game_learns_the_game_this_pc_started(self):
        on = self.tmp / "on"
        on.write_text("")
        last = self.tmp / "last-game.json"
        with (
            mock.patch.object(self.ss, "ON", on),
            mock.patch.object(self.ss, "LAST_GAME", last),
            mock.patch.object(self.ss, "PLAYING", self.tmp / "playing"),
            mock.patch.object(self.ss, "run_locked", return_value={}) as run,
        ):
            self.ss.before_game(1, ["melonds"], "/home/x/Emulation/roms/nds/Kart.nds")
            self.assertEqual(run.call_args.kwargs["game"], "/home/x/Emulation/roms/nds/Kart.nds")
            self.ss.after_game(["melonds"])
            self.assertEqual(run.call_args.kwargs["game"], "kart.nds")
            self.assertIsInstance(run.call_args.kwargs["since"], float)
            self.assertFalse(last.exists())
            # Another emulator's game, or none recorded, learns nothing
            self.ss.before_game(1, ["azahar"], "Pokemon X.3ds")
            self.ss.after_game(["melonds"])
            self.assertIsNone(run.call_args.kwargs["game"])
            self.ss.after_game(["melonds"])
            self.assertIsNone(run.call_args.kwargs["since"])

    def test_a_slow_walk_of_the_share_stops_at_the_deadline(self):
        self.save("laptop", "Kart.sav", "lap 1")
        with mock.patch.object(self.ss, "_deadline", time.monotonic() - 1):
            with self.assertRaises(self.ss.Deadline):
                self.ss.scan(self.tmp, ["**"], [], timed=True)
            self.assertIn("Kart.sav", "".join(self.ss.scan(self.tmp, ["**"], [])))

    def test_a_save_travels_to_the_other_machine(self):
        self.save("laptop", "Kart.sav", "lap 1")
        self.assertEqual(self.on("laptop", self.ss.sync)["pushed"], ["melonds/Kart.sav"])
        self.save("desk", "Kart.sav", "lap 1")
        self.assertEqual(self.on("desk", self.ss.sync)["pushed"], [])
        self.save("laptop", "Kart.sav", "lap 2")
        self.on("laptop", self.ss.sync)
        self.assertEqual(self.on("desk", self.ss.sync)["pulled"], ["melonds/Kart.sav"])
        self.assertEqual(self.read("desk", "Kart.sav"), "lap 2")
        backups = list((self.tmp / "desk/backups").rglob("Kart.sav"))
        self.assertEqual([b.read_text() for b in backups], ["lap 1"])

    def test_a_new_machine_gets_saves_it_does_not_have(self):
        self.save("laptop", "Kart.sav", "lap 1")
        self.on("laptop", self.ss.sync)
        self.assertEqual(self.on("desk", self.ss.sync)["pulled"], ["melonds/Kart.sav"])
        self.assertEqual(self.read("desk", "Kart.sav"), "lap 1")

    def test_both_changed_is_a_conflict_that_touches_neither_side(self):
        self.save("laptop", "Kart.sav", "base")
        self.on("laptop", self.ss.sync)
        self.on("desk", self.ss.sync)
        self.save("laptop", "Kart.sav", "laptop run")
        self.on("laptop", self.ss.sync)
        self.save("desk", "Kart.sav", "desk run")
        self.assertEqual(self.on("desk", self.ss.sync)["conflicts"], ["melonds/Kart.sav"])
        self.assertEqual(self.read("desk", "Kart.sav"), "desk run")
        self.assertEqual((self.remote / "100/melonds/Kart.sav").read_text(), "laptop run")
        self.assertEqual(self.on("desk", self.ss.sync)["conflicts"], [])

    def test_keeping_this_machine_pushes_it(self):
        self.test_both_changed_is_a_conflict_that_touches_neither_side()
        self.assertTrue(self.on("desk", self.ss.resolve, "melonds/Kart.sav", "here"))
        self.assertEqual(self.on("desk", self.ss.sync)["pushed"], ["melonds/Kart.sav"])
        self.assertEqual((self.remote / "100/melonds/Kart.sav").read_text(), "desk run")
        self.assertEqual([b.read_text() for b in (self.tmp / "desk/backups").rglob("Kart.sav.shared")], ["laptop run"])

    def test_taking_the_shared_copy_works_offline_and_backs_up(self):
        self.test_both_changed_is_a_conflict_that_touches_neither_side()
        self.assertTrue(self.on("desk", self.ss.resolve, "melonds/Kart.sav", "shared"))
        self.assertEqual(self.read("desk", "Kart.sav"), "laptop run")
        self.assertEqual([b.read_text() for b in (self.tmp / "desk/backups").rglob("Kart.sav")], ["desk run"])
        report = self.on("desk", self.ss.sync)
        self.assertEqual((report["pushed"], report["pulled"], report["conflicts"]), ([], [], []))

    # A sync cut off after a save landed on the share took this PC's own copy for another PC's at the next change
    def play_on_after_an_interrupted_sync(self):
        self.save("desk", "Kart.sav", "the next session")
        report = self.on("desk", self.ss.sync)
        self.assertEqual((report["pushed"], report["conflicts"]), (["melonds/Kart.sav"], []))
        self.assertEqual((self.remote / "100/melonds/Kart.sav").read_text(), "the next session")

    def interrupt(self, when, error):
        real = self.ss.copy

        def copy(src, dest):
            if when == "after":
                real(src, dest)
            if dest.name == "Kart.sav" and "backups" not in dest.parts:
                raise error
            if when == "before":
                real(src, dest)

        with mock.patch.object(self.ss, "copy", side_effect=copy):
            return self.on("desk", self.ss.sync)

    def test_a_sync_killed_after_a_save_was_sent_makes_no_conflict(self):
        self.save("desk", "Kart.sav", "lap 1")
        self.on("desk", self.ss.sync)
        self.save("desk", "Kart.sav", "lap two")
        with self.assertRaises(KeyboardInterrupt):
            self.interrupt("after", KeyboardInterrupt())
        self.assertEqual((self.remote / "100/melonds/Kart.sav").read_text(), "lap two")
        self.play_on_after_an_interrupted_sync()

    def test_a_sync_killed_before_a_save_was_sent_sends_the_next_one(self):
        self.save("desk", "Kart.sav", "lap 1")
        self.on("desk", self.ss.sync)
        self.save("desk", "Kart.sav", "lap two")
        with self.assertRaises(KeyboardInterrupt):
            self.interrupt("before", KeyboardInterrupt())
        self.assertEqual((self.remote / "100/melonds/Kart.sav").read_text(), "lap 1")
        self.play_on_after_an_interrupted_sync()

    def test_a_share_that_drops_as_a_save_lands_makes_no_conflict(self):
        self.save("desk", "Kart.sav", "lap 1")
        self.on("desk", self.ss.sync)
        self.save("desk", "Kart.sav", "lap two")
        self.assertTrue(self.interrupt("after", OSError("Host is down"))["offline"])
        self.play_on_after_an_interrupted_sync()

    def test_another_pc_s_save_after_an_interrupted_send_is_still_a_conflict(self):
        self.save("desk", "Kart.sav", "lap 1")
        self.on("desk", self.ss.sync)
        self.save("desk", "Kart.sav", "lap two")
        with self.assertRaises(KeyboardInterrupt):
            self.interrupt("after", KeyboardInterrupt())
        self.on("laptop", self.ss.sync)
        self.save("laptop", "Kart.sav", "laptop run")
        self.on("laptop", self.ss.sync)
        self.save("desk", "Kart.sav", "desk run on its own")
        self.assertEqual(self.on("desk", self.ss.sync)["conflicts"], ["melonds/Kart.sav"])
        self.assertEqual((self.remote / "100/melonds/Kart.sav").read_text(), "laptop run")

    # A game that starts as its save lands stops the sync while it reads the copy back
    def test_a_sync_that_stops_as_a_save_lands_keeps_its_record(self):
        for sender, kind in (("desk", "pushed"), ("laptop", "pulled")):
            with self.subTest(kind):
                self.save("desk", "Kart.sav", f"before {kind}")
                self.on("desk", self.ss.sync)
                self.on("laptop", self.ss.sync)
                self.save(sender, "Kart.sav", f"{kind} just now")
                if kind == "pulled":
                    self.on("laptop", self.ss.sync)
                landed = []
                real = self.ss.copy

                def copy(src, dest):
                    real(src, dest)
                    if "backups" not in dest.parts:
                        landed.append(dest)

                with (
                    mock.patch.object(self.ss, "copy", side_effect=copy),
                    mock.patch.object(self.ss, "game_waiting", side_effect=lambda: bool(landed)),
                ):
                    with mock.patch.object(self.ss, "_yields", True):
                        report = self.on("desk", self.ss.sync)
                self.assertTrue(report["late"])
                self.assertEqual(report[kind], ["melonds/Kart.sav"])
                self.play_on_after_an_interrupted_sync()
                self.on("laptop", self.ss.sync)

    def test_a_sync_killed_after_a_save_was_brought_in_makes_no_conflict(self):
        self.save("desk", "Kart.sav", "lap 1")
        self.on("desk", self.ss.sync)
        self.on("laptop", self.ss.sync)
        self.save("laptop", "Kart.sav", "laptop run")
        self.on("laptop", self.ss.sync)
        real = self.ss.note

        def note(report, kind, item):
            real(report, kind, item)
            raise KeyboardInterrupt

        with mock.patch.object(self.ss, "note", side_effect=note), self.assertRaises(KeyboardInterrupt):
            self.on("desk", self.ss.sync)
        self.assertEqual(self.read("desk", "Kart.sav"), "laptop run")
        self.play_on_after_an_interrupted_sync()

    # BUG-69: a choice made while a sync ran came back when that sync saved its state, with its saved copy gone
    def test_a_choice_made_while_a_sync_runs_stays_made(self):
        self.test_both_changed_is_a_conflict_that_touches_neither_side()
        real = self.ss.sync_set

        def sync_set(acct, state, name, *rest):
            real(acct, state, name, *rest)
            if name == "melonds":
                self.assertTrue(self.ss.resolve_one("melonds/Kart.sav", "shared"))

        with mock.patch.object(self.ss, "sync_set", side_effect=sync_set):
            self.on("desk", self.ss.sync)
        self.assertEqual(self.on("desk", self.ss.status)["conflicts"], {})
        self.assertEqual(self.read("desk", "Kart.sav"), "laptop run")
        report = self.on("desk", self.ss.sync)
        self.assertEqual((report["pushed"], report["pulled"], report["conflicts"]), ([], [], []))

    def test_a_choice_waits_for_a_running_sync(self):
        self.test_both_changed_is_a_conflict_that_touches_neither_side()
        lock = self.tmp / "save-sync.lock"
        lock.write_text(str(os.getpid()))
        os.utime(lock, (time.time() - 10, time.time() - 10))
        with self.assertRaises(self.ss.SyncBusy):
            self.on("desk", self.ss.resolve, "melonds/Kart.sav", "shared", 0)
        self.assertEqual(self.read("desk", "Kart.sav"), "desk run")
        self.assertIn("melonds/Kart.sav", self.on("desk", self.ss.status)["conflicts"])
        lock.unlink()
        self.assertTrue(self.on("desk", self.ss.resolve, "melonds/Kart.sav", "shared"))
        self.assertFalse(lock.exists())

    def test_a_conflict_whose_saved_copy_is_gone_takes_the_share_copy(self):
        self.test_both_changed_is_a_conflict_that_touches_neither_side()
        (self.tmp / "desk/sync/accounts/100/conflicts/melonds/Kart.sav").unlink()
        self.assertTrue(self.on("desk", self.ss.resolve, "melonds/Kart.sav", "shared"))
        self.assertEqual(self.read("desk", "Kart.sav"), "laptop run")
        self.assertEqual([b.read_text() for b in (self.tmp / "desk/backups").rglob("Kart.sav")], ["desk run"])
        report = self.on("desk", self.ss.sync)
        self.assertEqual((report["pushed"], report["pulled"], report["conflicts"]), ([], [], []))

    def test_a_conflict_whose_saved_copy_is_gone_clears_when_the_save_here_already_matches(self):
        self.test_both_changed_is_a_conflict_that_touches_neither_side()
        (self.tmp / "desk/sync/accounts/100/conflicts/melonds/Kart.sav").unlink()
        self.save("desk", "Kart.sav", "laptop run")
        with mock.patch.object(self.ss, "reachable", return_value=False):
            self.assertTrue(self.on("desk", self.ss.resolve, "melonds/Kart.sav", "shared"))
        self.assertEqual(list((self.tmp / "desk/backups").rglob("Kart.sav")), [])
        report = self.on("desk", self.ss.sync)
        self.assertEqual((report["pushed"], report["pulled"], report["conflicts"]), ([], [], []))

    def test_a_deleted_save_comes_back_instead_of_spreading(self):
        self.save("laptop", "Kart.sav", "lap 1")
        self.on("laptop", self.ss.sync)
        (self.tmp / "laptop/saves/Kart.sav").unlink()
        self.assertEqual(self.on("laptop", self.ss.sync)["pulled"], ["melonds/Kart.sav"])
        self.assertTrue((self.remote / "100/melonds/Kart.sav").exists())

    def test_unreachable_share_changes_nothing_and_retries(self):
        self.save("laptop", "Kart.sav", "lap 1")
        with mock.patch.object(self.ss, "reachable", return_value=False):
            report = self.on("laptop", self.ss.sync)
        self.assertTrue(report["offline"])
        self.assertFalse((self.remote / "100/melonds").exists())
        self.assertTrue(read_state(self.tmp / "laptop/sync/accounts/100/state.json")["pending"])
        self.assertEqual(self.on("laptop", self.ss.sync)["pushed"], ["melonds/Kart.sav"])

    def test_a_drop_mid_copy_keeps_the_old_shared_save(self):
        self.save("laptop", "Kart.sav", "lap 1")
        self.on("laptop", self.ss.sync)
        self.save("laptop", "Kart.sav", "lap 2")
        with mock.patch.object(self.ss.shutil, "copy2", side_effect=OSError("Host is down")):
            self.assertTrue(self.on("laptop", self.ss.sync)["offline"])
        self.assertEqual((self.remote / "100/melonds/Kart.sav").read_text(), "lap 1")
        self.assertEqual(self.on("laptop", self.ss.sync)["pushed"], ["melonds/Kart.sav"])
        self.assertEqual((self.remote / "100/melonds/Kart.sav").read_text(), "lap 2")

    def test_only_save_data_of_installed_3ds_games_syncs(self):
        title = self.tmp / "laptop/sdmc/Nintendo 3DS/0/0/title/00040000/00126300"
        touch(title / "data/00000001/main", "save")
        touch(title / "content/00000000.app", "game")
        self.assertEqual(self.on("laptop", self.ss.sync)["pushed"], ["azahar/Nintendo 3DS/0/0/title/00040000/00126300/data/00000001/main"])

    def test_background_sync_waits_while_a_game_runs(self):
        with (
            mock.patch.object(self.ss, "ON", self.tmp / "on"),
            mock.patch.object(self.ss, "PLAYING", self.tmp / "playing"),
            mock.patch.object(self.ss, "run_locked", return_value={}) as run,
            mock.patch.object(self.ss, "emulator_running", return_value=False),
        ):
            (self.tmp / "on").touch()
            self.ss.write_json(self.tmp / "playing", {"pid": os.getpid(), "since": __import__("time").time()})
            self.assertIsNone(self.ss.background())
            (self.tmp / "playing").unlink()
            self.assertEqual(self.ss.background(), {})
            run.assert_called_once()

    @unittest.skipIf(sys.platform == "win32", "reads /proc, and the emulator names are fixed at import for the platform")
    def test_the_kde_file_manager_is_not_taken_for_the_dolphin_emulator(self):
        proc = self.tmp / "proc"
        touch(proc / "100/comm", "dolphin\n")
        with mock.patch.object(self.ss, "WINDOWS", False), mock.patch.object(self.ss, "Path", lambda _: proc):
            self.assertFalse(self.ss.emulator_running())
            touch(proc / "200/comm", "dolphin-emu\n")
            self.assertTrue(self.ss.emulator_running())

    def test_each_steam_account_has_its_own_saves(self):
        self.save("laptop", "Kart.sav", "mine")
        self.on("laptop", self.ss.sync)
        self.account["laptop"] = "200"
        report = self.on("laptop", self.ss.sync)
        self.assertEqual(report["switched"], ["100", "200"])
        self.assertFalse((self.tmp / "laptop/saves/Kart.sav").exists())
        self.assertEqual((self.tmp / "laptop/sync/accounts/100/stash/melonds/Kart.sav").read_text(), "mine")
        self.save("laptop", "Kart.sav", "brother")
        self.on("laptop", self.ss.sync)
        self.assertEqual((self.remote / "200/melonds/Kart.sav").read_text(), "brother")
        self.assertEqual((self.remote / "100/melonds/Kart.sav").read_text(), "mine")
        self.account["laptop"] = "100"
        self.on("laptop", self.ss.sync)
        self.assertEqual(self.read("laptop", "Kart.sav"), "mine")
        self.assertEqual((self.tmp / "laptop/sync/accounts/200/stash/melonds/Kart.sav").read_text(), "brother")

    def test_switching_works_offline(self):
        self.save("laptop", "Kart.sav", "mine")
        with mock.patch.object(self.ss, "reachable", return_value=False):
            self.on("laptop", self.ss.sync)
            self.account["laptop"] = "200"
            self.on("laptop", self.ss.sync)
            self.assertFalse((self.tmp / "laptop/saves/Kart.sav").exists())
            self.account["laptop"] = "100"
            self.on("laptop", self.ss.sync)
        self.assertEqual(self.read("laptop", "Kart.sav"), "mine")

    def test_a_stashed_account_still_gets_its_saves_from_other_machines(self):
        self.save("laptop", "Kart.sav", "mine 1")
        self.on("laptop", self.ss.sync)
        self.account["laptop"] = "200"
        self.on("laptop", self.ss.sync)
        self.on("desk", self.ss.sync)
        self.save("desk", "Kart.sav", "mine 2")
        self.on("desk", self.ss.sync)
        self.assertIn("100:melonds/Kart.sav", self.on("laptop", self.ss.sync)["pulled"])
        self.account["laptop"] = "100"
        self.on("laptop", self.ss.sync)
        self.assertEqual(self.read("laptop", "Kart.sav"), "mine 2")

    def test_an_interrupted_switch_never_mixes_accounts(self):
        self.save("laptop", "Kart.sav", "mine")
        self.on("laptop", self.ss.sync)
        touch(self.tmp / "laptop/sync/accounts/200/stash/melonds/Mario.sav", "brother")
        touch(self.tmp / "laptop/sync/accounts/200/stash/melonds/Zelda.sav", "brother")
        self.account["laptop"] = "200"
        real_move = self.ss.move
        moves = []

        def dies_after_two(src, dest):
            moves.append(src)
            if len(moves) == 3:
                raise KeyboardInterrupt
            real_move(src, dest)

        with mock.patch.object(self.ss, "move", side_effect=dies_after_two):
            with self.assertRaises(KeyboardInterrupt):
                self.on("laptop", self.ss.sync)
        self.on("laptop", self.ss.sync)
        names = sorted(p.name for p in (self.tmp / "laptop/saves").iterdir())
        self.assertEqual(names, ["Mario.sav", "Zelda.sav"])
        self.assertEqual([p.name for p in (self.tmp / "laptop/sync/accounts/100/stash/melonds").iterdir()], ["Kart.sav"])

    def test_folder_card_saves_merge_per_game_and_the_superblock_never_conflicts(self):
        cards = {}
        for machine, game in (("laptop", "BASLUS-20326"), ("desk", "BASCUS-97436")):
            card = self.tmp / machine / "memcards/Mcd001.ps2"
            touch(card / game / "data", game)
            touch(card / "_pcsx2_superblock", f"formatted on {machine}")
            touch(card / game / "_pcsx2_index", "order: 1")
            cards[machine] = card

        def on(machine, fn):
            return self.on(machine, fn, sets=[("pcsx2", self.tmp / machine / "memcards", *self.ss.PCSX2)])

        on("laptop", self.ss.sync)
        report = on("desk", self.ss.sync)
        self.assertEqual(report["conflicts"], [])
        on("laptop", self.ss.sync)
        for machine, card in cards.items():
            self.assertEqual(sorted(p.name for p in card.iterdir() if p.is_dir()), ["BASCUS-97436", "BASLUS-20326"])
            self.assertEqual((card / "_pcsx2_superblock").read_text(), f"formatted on {machine}")
        self.assertFalse((self.remote / "100/pcsx2/Mcd001.ps2/BASLUS-20326/_pcsx2_index").exists())

    def card_pc(self, data):
        cards = self.tmp / "desk/memcards"
        cards.mkdir(parents=True)
        (cards / "Mcd001.ps2").write_bytes(data)
        ini = self.tmp / "desk/PCSX2.ini"
        ini.write_text("[MemoryCards]\nSlot1_Enable = true\nSlot1_Filename = Mcd001.ps2\nSlot2_Enable = false\n")
        return ini, cards

    def test_a_card_with_saves_stays_a_file_through_a_sync(self):
        data = ps2_card()
        ini, cards = self.card_pc(data)
        touch(self.remote / "100/pcsx2/Mcd001.ps2/BASLUS-20326/data", "from the share")
        with (
            mock.patch.object(self.ss, "pcsx2_paths", return_value=(ini, cards)),
            mock.patch.object(self.ss, "emulator_running", return_value=False),
        ):
            report = {"errors": []}
            self.ss.convert_cards(report)
            self.assertEqual(report["errors"], [])
            report = self.on("desk", self.ss.sync, sets=[("pcsx2", cards, *self.ss.PCSX2)])
        self.assertEqual(report["errors"], [])
        self.assertEqual((cards / "Mcd001.ps2").read_bytes(), data)
        self.assertEqual([p.name for p in cards.iterdir()], ["Mcd001.ps2"])

    def test_only_the_command_converts_a_card_with_saves(self):
        ini, cards = self.card_pc(ps2_card())
        with (
            mock.patch.object(self.ss, "pcsx2_paths", return_value=(ini, cards)),
            mock.patch.object(self.ss, "emulator_running", return_value=False),
            mock.patch.object(self.ss, "playing", return_value=False),
            mock.patch.object(self.ss, "LOCK", self.tmp / "lock"),
            mock.patch("builtins.print"),
        ):
            self.assertEqual(self.ss.main(["convert-cards"]), 0)
        self.assertTrue((cards / "Mcd001.ps2/BASLUS-20326-SET0001/data").is_file())
        self.assertEqual((cards / "Mcd001.ps2.htpc-suite.bak").read_bytes(), ps2_card())
        self.assertFalse((self.tmp / "lock").exists())

    def test_a_blank_card_still_becomes_a_folder_card(self):
        ini, cards = self.card_pc(b"\xff" * 65536)
        with (
            mock.patch.object(self.ss, "pcsx2_paths", return_value=(ini, cards)),
            mock.patch.object(self.ss, "emulator_running", return_value=False),
        ):
            self.ss.convert_cards({"errors": []})
        self.assertTrue((cards / "Mcd001.ps2").is_dir())

    def gather(self, flat=True):
        saves = self.tmp / "desk/saves"
        saves.mkdir(parents=True, exist_ok=True)
        cfg = self.tmp / "desk/retroarch.cfg"
        value = "false" if flat else "true"
        cfg.write_text(f'sort_savefiles_enable = "{value}"\nsort_savefiles_by_content_enable = "false"\n')
        report = {"errors": []}
        with (
            mock.patch.object(self.ss, "save_sets", return_value=[("retroarch", saves, ["**"], [])]),
            mock.patch.object(self.ss, "retroarch_cfg", return_value=cfg),
            mock.patch.object(self.ss, "emulator_running", return_value=False),
        ):
            self.ss.gather_retroarch_saves(report)
        self.assertEqual(report["errors"], [])
        return saves

    def test_a_save_in_a_core_folder_is_copied_to_the_single_folder(self):
        touch(self.tmp / "desk/saves/Snes9x/Kirby.srm", "from the other pc")
        saves = self.gather()
        self.assertEqual((saves / "Kirby.srm").read_text(), "from the other pc")
        self.assertEqual((saves / "Snes9x/Kirby.srm").read_text(), "from the other pc")

    def test_a_save_in_use_is_never_replaced_by_a_core_folder_copy(self):
        touch(self.tmp / "desk/saves/Kirby.srm", "in use")
        touch(self.tmp / "desk/saves/Snes9x/Kirby.srm", "older")
        self.assertEqual((self.gather() / "Kirby.srm").read_text(), "in use")

    def test_core_folders_that_disagree_copy_nothing(self):
        touch(self.tmp / "desk/saves/Snes9x/Kirby.srm", "one")
        touch(self.tmp / "desk/saves/bsnes/Kirby.srm", "two")
        self.assertFalse((self.gather() / "Kirby.srm").exists())

    def test_a_retroarch_that_sorts_its_saves_keeps_them_sorted(self):
        touch(self.tmp / "desk/saves/Snes9x/Kirby.srm", "sorted")
        self.assertFalse((self.gather(flat=False) / "Kirby.srm").exists())

    def test_glob_patterns(self):
        r = self.ss.glob_regex("title/*/*/data/**")
        self.assertTrue(r.match("title/a/b/data/x/y"))
        self.assertFalse(r.match("title/a/b/content/x"))
        self.assertTrue(self.ss.glob_regex("0005000*/**").match("00050000/1010ed00/user/80000001/save.dat"))
        self.assertFalse(self.ss.glob_regex("0005000*/**").match("00050010/1004a100/user/common/x"))


# A tiny formatted PS2 card without error correction bytes holding one save folder with one file
def ps2_card(content=b"x" * 1500, name=b"BASLUS-20326-SET0001"):
    import struct

    page, ppc, clusters, alloc = 512, 2, 64, 4
    data = bytearray(b"\xff" * clusters * ppc * page)

    def cluster(n, blob):
        data[n * 1024 : n * 1024 + len(blob)] = blob

    sb = bytearray(1024)
    sb[0:28] = b"Sony PS2 Memory Card Format "
    sb[28:35] = b"1.2.0.0"
    struct.pack_into("<HHH", sb, 0x28, page, ppc, 16)
    struct.pack_into("<IIII", sb, 0x30, clusters, alloc, clusters - 1, 0)
    struct.pack_into("<I", sb, 0x50, 2)
    cluster(0, sb)
    cluster(2, struct.pack("<I", 3) + b"\xff" * 1020)
    fat = [0x80000001, 0xFFFFFFFF, 0x80000003, 0xFFFFFFFF, 0x80000005, 0xFFFFFFFF] + [0x7FFFFFFF] * 250
    cluster(3, struct.pack("<256I", *fat))
    when = bytes([0, 5, 30, 12, 15, 10]) + struct.pack("<H", 2026)

    def entry(mode, length, first, nm):
        e = bytearray(512)
        struct.pack_into("<HxxI", e, 0, mode, length)
        e[8:16] = when
        struct.pack_into("<I", e, 0x10, first)
        e[0x18:0x20] = when
        e[0x40 : 0x40 + len(nm)] = nm
        return bytes(e)

    root = entry(0x8427, 3, 0, b".") + entry(0x8427, 0, 0, b"..") + entry(0x8427, 3, 2, name)
    save = entry(0x8427, 3, 2, b".") + entry(0x8427, 0, 0, b"..") + entry(0x8497, len(content), 4, b"data")
    cluster(alloc + 0, root[:1024])
    cluster(alloc + 1, root[1024:])
    cluster(alloc + 2, save[:1024])
    cluster(alloc + 3, save[1024:])
    cluster(alloc + 4, content[:1024])
    cluster(alloc + 5, content[1024:])
    return bytes(data)


class Ps2Cards(unittest.TestCase):
    def setUp(self):
        import ps2_cards

        self.pc = ps2_cards
        self.tmp = Path(tempfile.mkdtemp())

    def test_a_card_becomes_a_folder_card_with_its_saves(self):
        card = self.tmp / "Mcd001.ps2"
        card.write_bytes(ps2_card())
        self.assertEqual(self.pc.convert(card), 1)
        self.assertEqual((card / "BASLUS-20326-SET0001/data").read_bytes(), b"x" * 1500)
        superblock = (card / "_pcsx2_superblock").read_bytes()
        self.assertEqual((len(superblock), superblock[0x16]), (8192, 0x6F))
        self.assertEqual((self.tmp / "Mcd001.ps2.htpc-suite.bak").read_bytes(), ps2_card())
        self.assertIsNone(self.pc.convert(card))

    def test_a_blank_card_becomes_an_empty_folder_card(self):
        card = self.tmp / "Mcd002.ps2"
        card.write_bytes(b"\xff" * 65536)
        self.assertEqual(self.pc.convert(card), 0)
        self.assertEqual(list(card.iterdir()), [])

    def test_a_card_it_cannot_read_is_left_alone(self):
        card = self.tmp / "Mcd001.ps2"
        broken = bytearray(ps2_card())
        broken[5 * 1024 : 6 * 1024 + 1024] = b"\0" * 2048
        broken[4 * 1024 * 0 + 0x30 + 1] = 0x7F
        card.write_bytes(bytes(broken))
        with self.assertRaises(self.pc.CardError):
            self.pc.convert(card)
        self.assertEqual(card.read_bytes(), bytes(broken))
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["Mcd001.ps2"])

    def test_names_that_could_escape_the_folder_are_refused(self):
        card = self.tmp / "Mcd001.ps2"
        card.write_bytes(ps2_card(name=b".."))
        card.write_bytes(ps2_card(name=b"a/b"))
        with self.assertRaises(self.pc.CardError):
            self.pc.convert(card)
        self.assertTrue(card.is_file())

    def test_the_cards_pcsx2_uses_come_from_its_slots(self):
        ini = self.tmp / "PCSX2.ini"
        ini.write_text("[MemoryCards]\nSlot1_Enable = true\nSlot1_Filename = Mcd001.ps2\nSlot2_Enable = false\nSlot2_Filename = Mcd002.ps2\n")
        self.assertEqual(self.pc.slot_cards(ini, self.tmp), [self.tmp / "Mcd001.ps2"])

    def test_slots_the_ini_leaves_out_use_the_pcsx2_default_cards(self):
        ini = self.tmp / "PCSX2.ini"
        ini.write_text("[UI]\nTheme = dark\n")
        self.assertEqual(self.pc.slot_cards(ini, self.tmp), [self.tmp / "Mcd001.ps2", self.tmp / "Mcd002.ps2"])
        ini.write_text("[MemoryCards]\nSlot1_Filename =\n")
        self.assertEqual(self.pc.slot_cards(ini, self.tmp), [self.tmp / "Mcd002.ps2"])


class SharePriority(unittest.TestCase):
    def setUp(self):
        self.jobs = Path(tempfile.mkdtemp()) / "jobs"
        self.patch = mock.patch.multiple(share_priority, RESCAN=0, STEP=0.01, TRICKLE=1000)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()

    def job(self, priority, what):
        return share_priority.Job(priority, what, jobs=self.jobs)

    def test_a_higher_priority_outranks_a_lower_one_only(self):
        with self.job(share_priority.SAVES, "save sync") as saves, self.job(share_priority.KEEP, "a kept game") as keep:
            self.assertEqual(keep.outranked(), "save sync")
            self.assertIsNone(saves.outranked())

    def test_the_newest_job_goes_first_within_one_priority(self):
        with self.job(share_priority.PLAYING, "the older game") as older, self.job(share_priority.PLAYING, "the newer game") as newer:
            self.assertEqual(older.outranked(), "the newer game")
            self.assertIsNone(newer.outranked())

    def test_the_highest_job_above_is_named(self):
        with (
            self.job(share_priority.SAVES, "save sync"),
            self.job(share_priority.PLAYING, "a game"),
            self.job(share_priority.KEEP, "a kept game") as keep,
        ):
            self.assertEqual(keep.outranked(), "save sync")

    def test_a_note_left_by_a_job_that_died_counts_for_nothing_and_goes(self):
        self.jobs.mkdir(parents=True)
        dead = self.jobs / "1-1.json"
        dead.write_text(json.dumps({"priority": share_priority.SAVES, "started": 1, "pid": 12345, "what": "save sync"}))
        with self.job(share_priority.KEEP, "a kept game") as keep, mock.patch.object(share_priority, "alive", return_value=False):
            self.assertIsNone(keep.outranked())
        self.assertFalse(dead.exists())

    def test_a_note_too_old_to_be_a_running_job_counts_for_nothing(self):
        self.jobs.mkdir(parents=True)
        old_note = self.jobs / "1-1.json"
        old_note.write_text(json.dumps({"priority": share_priority.SAVES, "started": 1, "pid": os.getpid(), "what": "save sync"}))
        old = time.time() - share_priority.MAX_AGE - 5
        os.utime(old_note, (old, old))
        with self.job(share_priority.KEEP, "a kept game") as keep:
            self.assertIsNone(keep.outranked())
        self.assertFalse(old_note.exists())

    def test_an_unreadable_note_is_skipped(self):
        self.jobs.mkdir(parents=True)
        (self.jobs / "2-2.json").write_text("not json")
        with self.job(share_priority.KEEP, "a kept game") as keep:
            self.assertIsNone(keep.outranked())

    def test_a_job_takes_its_note_away_when_it_ends(self):
        with self.job(share_priority.KEEP, "a kept game") as keep:
            self.assertTrue(keep.path.exists())
        self.assertEqual(list(self.jobs.glob("*.json")), [])

    # Windows doesn't delete a file another program has open, and jobs read each other's notes
    def test_a_job_that_ends_while_its_note_is_read_holds_nothing_back(self):
        with self.job(share_priority.KEEP, "a kept game") as keep:
            saves = self.job(share_priority.SAVES, "save sync").__enter__()
            with saves.path.open():
                saves.__exit__()
                self.assertIsNone(keep.outranked())

    def test_a_note_goes_once_its_reader_is_done(self):
        saves = self.job(share_priority.SAVES, "save sync").__enter__()
        reader = saves.path.open()
        threading.Timer(0.1, reader.close).start()
        saves.__exit__()
        self.assertFalse(saves.path.exists())

    def test_an_outranked_job_trickles_and_says_so(self):
        lines = []
        with self.job(share_priority.SAVES, "save sync"):
            keep = share_priority.Job(share_priority.KEEP, "the copy of a game", lines.append, self.jobs)
            with keep:
                began = time.monotonic()
                keep.took(50)
                self.assertGreaterEqual(time.monotonic() - began, 0.04)
        keep.took(50)
        self.assertEqual(lines, ["the copy of a game slowed down for save sync", "the copy of a game is back to full speed"])

    def test_a_job_nothing_outranks_never_waits(self):
        with self.job(share_priority.KEEP, "a kept game") as keep:
            began = time.monotonic()
            keep.took(10_000_000)
            self.assertLess(time.monotonic() - began, 0.5)

    def test_an_outranked_job_speeds_up_as_soon_as_the_job_above_ends(self):
        keep = self.job(share_priority.KEEP, "a kept game")
        saves = self.job(share_priority.SAVES, "save sync")
        with keep:
            saves.__enter__()
            threading.Timer(0.1, saves.__exit__).start()
            began = time.monotonic()
            keep.took(1_000_000)
            self.assertLess(time.monotonic() - began, 5)

    def test_a_cancelled_copy_stops_waiting(self):
        cancel = threading.Event()
        cancel.set()
        with self.job(share_priority.SAVES, "save sync"), self.job(share_priority.KEEP, "a kept game") as keep:
            began = time.monotonic()
            keep.took(1_000_000, cancel)
            self.assertLess(time.monotonic() - began, 0.5)

    def test_save_sync_holds_the_top_priority_while_it_runs(self):
        import save_sync

        seen = []

        def sync(timeout, only, game=None, since=None):
            notes = [json.loads(p.read_text()) for p in share_priority.JOBS.glob("*.json")]
            seen.extend((n["priority"], n["what"]) for n in notes)
            return {}

        tmp = Path(tempfile.mkdtemp())
        with mock.patch.object(save_sync, "LOCK", tmp / "lock"), mock.patch.object(save_sync, "sync", side_effect=sync):
            save_sync.run_locked(0, 1)
        self.assertEqual(seen, [(share_priority.SAVES, "save sync")])
        self.assertEqual(list(share_priority.JOBS.glob("*.json")), [])


@unittest.skipIf(sys.platform == "win32", "the streaming cache is a FUSE mount, which is Linux only")
class RomStream(unittest.TestCase):
    def setUp(self):
        import rom_stream

        self.rs = rom_stream
        self.tmp = Path(tempfile.mkdtemp())
        self.data = os.urandom(3 * rom_stream.CHUNK + 123)
        touch(self.tmp / "share/GC ROMs/Melee.iso")
        (self.tmp / "share/GC ROMs/Melee.iso").write_bytes(self.data)
        self.st = rom_stream.Stream(self.tmp / "share", self.tmp / "cache", reserve=0, limit=1 << 40)
        self.jobs = mock.patch.object(share_priority, "JOBS", self.tmp / "jobs")
        self.jobs.start()
        self.addCleanup(self.jobs.stop)
        self.log = mock.patch.multiple(
            rom_stream,
            LOG=self.tmp / "log",
            CHOSEN=self.tmp / "keep.json",
            STATUS=self.tmp / "status.json",
            CLEAR=self.tmp / "clear",
            RESTART=self.tmp / "restart",
            PAUSED=self.tmp / "paused",
        )
        self.log.start()

    def tearDown(self):
        self.log.stop()

    def wait_copied(self, st=None, rel="GC ROMs/Melee.iso"):
        for _ in range(200):
            g = (st or self.st).games.get(rel)
            if g and g.done:
                return g
            __import__("time").sleep(0.01)
        self.fail("never copied")

    def test_chosen_games_download_the_most_recently_picked_first(self):
        for name in ("a.iso", "b.iso", "c.iso"):
            (self.tmp / "share/GC ROMs" / name).write_bytes(b"x")
        with mock.patch.object(self.rs.time, "time", return_value=100):
            self.rs.set_chosen(["GC ROMs/a.iso"])
        with mock.patch.object(self.rs.time, "time", return_value=200):
            self.rs.set_chosen(["GC ROMs/a.iso", "GC ROMs/b.iso"])
        with mock.patch.object(self.rs.time, "time", return_value=300):
            self.rs.set_chosen(["GC ROMs/c.iso", "GC ROMs/a.iso", "GC ROMs/b.iso"])
        self.assertEqual(self.rs.picked(), {"GC ROMs/a.iso": 100, "GC ROMs/b.iso": 200, "GC ROMs/c.iso": 300})
        order = []
        self.st.pinned = set(self.rs.chosen())
        with mock.patch.object(self.st, "download", side_effect=lambda game, priority: order.append((game.rel, priority))):
            self.st.fetch(self.rs.chosen())
        keep = self.rs.share_priority.KEEP
        self.assertEqual(order, [("GC ROMs/c.iso", keep), ("GC ROMs/b.iso", keep), ("GC ROMs/a.iso", keep)])

    def test_a_started_game_copies_at_the_playing_priority(self):
        made = []
        real = self.rs.share_priority.Job

        def job(priority, what, *args):
            made.append((priority, what))
            return real(priority, what, *args)

        fh = self.st.open("/GC ROMs/Melee.iso", os.O_RDONLY)
        with mock.patch.object(self.rs.share_priority, "Job", side_effect=job):
            self.st.download(self.st.games["GC ROMs/Melee.iso"])
        self.st.release("/GC ROMs/Melee.iso", fh)
        self.assertEqual(made, [(self.rs.share_priority.PLAYING, "the copy of GC ROMs/Melee.iso")])

    def test_a_copy_slows_down_while_save_sync_runs(self):
        fh = self.st.open("/GC ROMs/Melee.iso", os.O_RDONLY)
        game = self.st.games["GC ROMs/Melee.iso"]
        sizes = []
        with (
            share_priority.Job(share_priority.SAVES, "save sync"),
            mock.patch.object(share_priority.Job, "took", lambda job, size, cancel=None: sizes.append((job.outranked(), size))),
        ):
            self.st.download(game)
        self.st.release("/GC ROMs/Melee.iso", fh)
        self.assertTrue(game.done)
        self.assertEqual({s[0] for s in sizes}, {"save sync"})
        self.assertEqual(sum(s[1] for s in sizes), len(self.data))

    def test_a_game_list_peek_copies_nothing(self):
        fh = self.st.open("/GC ROMs/Melee.iso", os.O_RDONLY)
        self.assertEqual(self.st.read("/GC ROMs/Melee.iso", 4096, 0, fh), self.data[:4096])
        self.st.release("/GC ROMs/Melee.iso", fh)
        self.assertFalse(self.st.games["GC ROMs/Melee.iso"].started)

    def test_a_game_list_scan_holding_a_game_open_copies_and_deletes_nothing(self):
        (self.tmp / "share/GC ROMs/Pikmin.iso").write_bytes(self.data)
        st = self.rs.Stream(self.tmp / "share", self.tmp / "cache", reserve=0, limit=2 * len(self.data) - 1)
        melee = self.play(st, "GC ROMs/Melee.iso")
        fh = st.open("/GC ROMs/Pikmin.iso", os.O_RDONLY)
        later = __import__("time").time() + 3600
        with mock.patch.object(self.rs.time, "time", return_value=later):
            st.read("/GC ROMs/Pikmin.iso", 4096, 0, fh)
        st.release("/GC ROMs/Pikmin.iso", fh)
        self.assertFalse(st.games["GC ROMs/Pikmin.iso"].started)
        self.assertTrue(melee.dir.exists())

    def test_repeated_game_list_scans_do_not_add_up_to_playing(self):
        with mock.patch.object(self.rs, "START_BYTES", 6000):
            for _ in range(3):
                fh = self.st.open("/GC ROMs/Melee.iso", os.O_RDONLY)
                self.st.read("/GC ROMs/Melee.iso", 4096, 0, fh)
                self.st.release("/GC ROMs/Melee.iso", fh)
        self.assertFalse(self.st.games["GC ROMs/Melee.iso"].started)

    def test_the_copy_holds_off_while_the_game_waits_on_the_network(self):
        fh = self.st.open("/GC ROMs/Melee.iso", os.O_RDONLY)
        game = self.st.games["GC ROMs/Melee.iso"]
        with game.reading():
            self.st.start(game)
            self.assertFalse(game.idle.wait(0.2))
            self.assertFalse(any(any(c.have) for c in game.copies.values()))
        self.assertTrue(game.idle.is_set())
        self.wait_copied()
        self.st.release("/GC ROMs/Melee.iso", fh)

    def test_playing_copies_and_then_reads_survive_the_share_going_away(self):
        self.st.getattr("/GC ROMs/Melee.iso")
        fh = self.st.open("/GC ROMs/Melee.iso", os.O_RDONLY)
        with mock.patch.object(self.rs, "START_BYTES", 1):
            self.st.read("/GC ROMs/Melee.iso", 4096, 0, fh)
        self.wait_copied()
        os.rename(self.tmp / "share", self.tmp / "gone")
        self.assertEqual(self.st.getattr("/GC ROMs/Melee.iso")["st_size"], len(self.data))
        self.assertEqual(self.st.read("/GC ROMs/Melee.iso", 5000, len(self.data) - 5000, fh), self.data[-5000:])

    def play(self, st, rel):
        fh = st.open("/" + rel, os.O_RDONLY)
        with mock.patch.object(self.rs, "START_BYTES", 1):
            st.read("/" + rel, 4096, 0, fh)
        game = self.wait_copied(st, rel)
        st.release("/" + rel, fh)
        return game

    def test_an_unfinished_copy_is_deleted_once_the_game_closed_a_while(self):
        fh = self.st.open("/GC ROMs/Melee.iso", os.O_RDONLY)
        game = self.st.games["GC ROMs/Melee.iso"]
        game.dir.mkdir(parents=True)
        self.st.release("/GC ROMs/Melee.iso", fh)
        self.st.tidy(now=game.last_close + 1)
        self.assertTrue(game.dir.exists())
        self.st.tidy(now=game.last_close + self.rs.IDLE_SECONDS + 1)
        self.assertFalse(game.dir.exists())
        self.assertEqual(self.st.games, {})

    def test_a_finished_copy_stays_until_a_newer_game_needs_the_room(self):
        (self.tmp / "share/GC ROMs/Pikmin.iso").write_bytes(self.data)
        st = self.rs.Stream(self.tmp / "share", self.tmp / "cache", reserve=0, limit=2 * len(self.data) - 1)
        melee = self.play(st, "GC ROMs/Melee.iso")
        st.tidy(now=melee.last_close + self.rs.IDLE_SECONDS + 1)
        self.assertTrue(melee.dir.exists())
        pikmin = self.play(st, "GC ROMs/Pikmin.iso")
        self.assertFalse(melee.dir.exists())
        self.assertEqual(list(st.games), ["GC ROMs/Pikmin.iso"])
        self.assertTrue(pikmin.dir.exists())

    def test_chosen_games_download_without_pushing_each_other_or_kept_games_out(self):
        (self.tmp / "share/GC ROMs/Pikmin.iso").write_bytes(self.data)
        (self.tmp / "share/GC ROMs/Mario.iso").write_bytes(self.data)
        st = self.rs.Stream(self.tmp / "share", self.tmp / "cache", reserve=0, limit=2 * len(self.data))
        melee = self.play(st, "GC ROMs/Melee.iso")
        games = ["GC ROMs/Melee.iso", "GC ROMs/Pikmin.iso", "GC ROMs/Mario.iso"]
        with mock.patch.object(self.rs.threading.Thread, "start", lambda t: t.run()):
            st.keep_chosen(games, 0)
        self.assertIs(st.games["GC ROMs/Melee.iso"], melee)
        self.assertEqual(sorted(rel for rel, g in st.games.items() if g.kept), ["GC ROMs/Melee.iso", "GC ROMs/Pikmin.iso"])
        self.assertFalse(st.games["GC ROMs/Mario.iso"].copies)

    def test_a_missing_or_failing_chosen_game_does_not_stop_the_rest(self):
        (self.tmp / "share/GC ROMs/Pikmin.iso").write_bytes(self.data)
        (self.tmp / "share/GC ROMs/Mario.iso").write_bytes(self.data)
        st = self.rs.Stream(self.tmp / "share", self.tmp / "cache", reserve=0, limit=1 << 40)
        games = ["GC ROMs/Gone.iso", "GC ROMs/Pikmin.iso", "GC ROMs/Mario.iso"]
        real = st.download
        with (
            mock.patch.object(self.rs.threading.Thread, "start", lambda t: t.run()),
            mock.patch.object(st, "download", side_effect=lambda g, *rest: real(g, *rest) if g.rel != games[1] else os.pwrite(-1, b"", 0)),
        ):
            st.keep_chosen(games, 0)
        self.assertFalse(st.games["GC ROMs/Gone.iso"].done)
        self.assertNotIn("GC ROMs/Pikmin.iso", st.games)
        self.assertTrue(st.games["GC ROMs/Mario.iso"].kept)

    def test_an_update_restarts_the_service_only_once_no_game_is_open_or_copying(self):
        fh = self.st.open("/GC ROMs/Melee.iso", os.O_RDONLY)
        with mock.patch.object(self.rs.os, "kill") as kill:
            self.assertFalse(self.rs.updated(self.st, ["old"]))
            game = self.play(self.st, "GC ROMs/Melee.iso")
            self.assertFalse(game.kept)
            self.st.release("/GC ROMs/Melee.iso", fh)
            self.assertFalse(self.rs.updated(self.st, self.rs.code_stamp()))
            kill.assert_not_called()
            self.assertTrue(self.rs.updated(self.st, ["old"]))
            kill.assert_called_once()

    def test_a_restart_request_waits_for_no_game_open_then_clears(self):
        restart = self.tmp / "restart"
        restart.touch()
        fh = self.st.open("/GC ROMs/Melee.iso", os.O_RDONLY)
        with mock.patch.object(self.rs.os, "kill") as kill:
            self.assertFalse(self.rs.updated(self.st, self.rs.code_stamp()))
            self.st.release("/GC ROMs/Melee.iso", fh)
            self.assertTrue(self.rs.updated(self.st, self.rs.code_stamp()))
            kill.assert_called_once()
            self.assertFalse(restart.exists())

    def test_a_chosen_game_keeps_copying_after_it_is_quit(self):
        fh = self.st.open("/GC ROMs/Melee.iso", os.O_RDONLY)
        game = self.st.games["GC ROMs/Melee.iso"]
        game.copies["GC ROMs/Melee.iso"] = mock.Mock(size=1)
        self.st.pinned = {"GC ROMs/Melee.iso"}
        self.st.release("/GC ROMs/Melee.iso", fh)
        with mock.patch.object(self.st, "keep_chosen"):
            self.st.tidy(now=game.last_close + self.rs.IDLE_SECONDS + 1)
            self.assertIn("GC ROMs/Melee.iso", self.st.games)
            game.copies.clear()
            self.st.tidy(now=game.last_close + self.rs.IDLE_SECONDS + 1)
        self.assertNotIn("GC ROMs/Melee.iso", self.st.games)

    def test_steam_playtime_is_found_through_the_rom_links(self):
        roms = self.tmp / "roms/gc"
        roms.mkdir(parents=True)
        for name in ("Melee.iso", "Pikmin.iso", "Mario.iso"):
            (roms / name).symlink_to(self.rs.MOUNT / "GC ROMs" / name)
        account = self.tmp / "userdata/1"
        touch(
            account / "config/localconfig.vdf",
            '"UserLocalConfigStore" { "Software" { "Valve" { "Steam" { "apps" { "-10" { "Playtime" "5" } "-20" { "Playtime" "90" } } } } } }',
        )
        shortcuts = {
            str(i): {"appid": a, "AppName": name[:-4], "LaunchOptions": f'dolphin -e "{roms / name}"'}
            for i, (a, name) in enumerate(((-10, "Melee.iso"), (-20, "Pikmin.iso"), (-30, "Mario.iso")))
        }
        import steam_games

        with (
            mock.patch.object(steam_games, "accounts", return_value=[account]),
            mock.patch.object(steam_games, "read_shortcuts", return_value=(None, shortcuts)),
        ):
            touch(account / "config/grid/4294967276p.png")
            self.assertEqual(
                self.rs.steam_games_played(),
                [
                    ("GC ROMs/Pikmin.iso", 90, "Pikmin", account / "config/grid/4294967276p.png"),
                    ("GC ROMs/Melee.iso", 5, "Melee", None),
                    ("GC ROMs/Mario.iso", 0, "Mario", None),
                ],
            )

    def test_steam_playtime_is_found_under_a_linked_home(self):
        # Fedora Atomic links /home to var/home, so the path to the ROM link starts with another link
        roms = self.tmp / "var/home/roms/gc"
        roms.mkdir(parents=True)
        (self.tmp / "home").symlink_to("var/home")
        (roms / "Pikmin.iso").symlink_to(self.rs.MOUNT / "GC ROMs/Pikmin.iso")
        account = self.tmp / "userdata/1"
        touch(account / "config/localconfig.vdf", '"UserLocalConfigStore" { }')
        shortcuts = {"0": {"appid": -20, "appname": "Pikmin", "LaunchOptions": f'dolphin -e "{self.tmp / "home/roms/gc/Pikmin.iso"}"'}}
        import steam_games

        with (
            mock.patch.object(steam_games, "accounts", return_value=[account]),
            mock.patch.object(steam_games, "read_shortcuts", return_value=(None, shortcuts)),
        ):
            self.assertEqual(self.rs.steam_games_played(), [("GC ROMs/Pikmin.iso", 0, "Pikmin", None)])

    def test_kept_copies_come_back_after_a_restart_unless_the_game_changed(self):
        self.play(self.st, "GC ROMs/Melee.iso")
        again = self.rs.Stream(self.tmp / "share", self.tmp / "cache", reserve=0, limit=1 << 40)
        again.restore()
        self.assertTrue(again.copied("GC ROMs/Melee.iso"))
        os.utime(self.tmp / "share/GC ROMs/Melee.iso", ns=(0, 0))
        changed = self.rs.Stream(self.tmp / "share", self.tmp / "cache", reserve=0, limit=1 << 40)
        changed.restore()
        self.assertEqual(changed.games, {})
        self.assertEqual(list((self.tmp / "cache").iterdir()), [])

    def test_a_kept_game_plays_after_a_restart_with_the_share_gone(self):
        import stat

        self.play(self.st, "GC ROMs/Melee.iso")
        os.rename(self.tmp / "share", self.tmp / "gone")
        st = self.rs.Stream(self.tmp / "share", self.tmp / "cache", reserve=0, limit=1 << 40)
        st.restore()
        self.assertIn("GC ROMs", st.readdir("/", None))
        self.assertIn("Melee.iso", st.readdir("/GC ROMs", None))
        self.assertTrue(stat.S_ISDIR(st.getattr("/")["st_mode"]))
        self.assertTrue(stat.S_ISDIR(st.getattr("/GC ROMs")["st_mode"]))
        self.assertEqual(st.getattr("/GC ROMs/Melee.iso")["st_size"], len(self.data))
        st.statfs("/")
        fh = st.open("/GC ROMs/Melee.iso", os.O_RDONLY)
        self.assertEqual(st.read("/GC ROMs/Melee.iso", len(self.data), 0, fh), self.data)
        st.release("/GC ROMs/Melee.iso", fh)
        with self.assertRaises(OSError):
            st.getattr("/GC ROMs/Pikmin.iso")

    def hung_share(self):
        import threading

        freed = threading.Event()
        self.addCleanup(freed.set)
        real = os.stat
        share = str(self.tmp / "share")

        def stat(path, *args, **kwargs):
            if str(path).startswith(share):
                freed.wait(10)
            return real(path, *args, **kwargs)

        return mock.patch.multiple(self.rs, ASK_SECONDS=0.05), mock.patch.object(self.rs.os, "stat", stat)

    def test_a_lookup_beside_a_kept_game_does_not_wait_on_a_hung_share(self):
        import errno
        import time

        self.play(self.st, "GC ROMs/Melee.iso")
        self.wait_copied()
        short, stat = self.hung_share()
        with short, stat:
            began = time.time()
            for _ in range(2):
                with self.assertRaises(OSError) as caught:
                    self.st.getattr("/GC ROMs/Melee.iso.exefsdir/code.bps")
                self.assertEqual(caught.exception.errno, errno.ENOENT)
            self.assertLess(time.time() - began, 2)
            self.assertEqual(self.st.getattr("/GC ROMs/Melee.iso")["st_size"], len(self.data))

    def test_kept_games_come_back_quickly_with_a_hung_share(self):
        import time

        self.play(self.st, "GC ROMs/Melee.iso")
        self.wait_copied()
        again = self.rs.Stream(self.tmp / "share", self.tmp / "cache", reserve=0, limit=1 << 40)
        short, stat = self.hung_share()
        with short, stat:
            began = time.time()
            again.restore()
            self.assertLess(time.time() - began, 2)
        self.assertTrue(again.games["GC ROMs/Melee.iso"].done)

    def test_an_incomplete_copy_is_dropped_at_restart(self):
        unfinished = self.tmp / "cache/1/GC ROMs"
        unfinished.mkdir(parents=True)
        (unfinished / "Melee.iso").write_bytes(self.data[:10])
        melee = self.play(self.st, "GC ROMs/Melee.iso")
        with open(melee.dir / "GC ROMs/Melee.iso", "r+b") as f:
            f.truncate(10)
        st = self.rs.Stream(self.tmp / "share", self.tmp / "cache", reserve=0, limit=1 << 40)
        st.restore()
        self.assertEqual(st.games, {})
        self.assertEqual(list((self.tmp / "cache").iterdir()), [])

    def test_clearing_deletes_kept_copies_but_not_open_ones(self):
        (self.tmp / "share/GC ROMs/Pikmin.iso").write_bytes(self.data)
        melee = self.play(self.st, "GC ROMs/Melee.iso")
        fh = self.st.open("/GC ROMs/Pikmin.iso", os.O_RDONLY)
        with mock.patch.object(self.rs, "START_BYTES", 1):
            self.st.read("/GC ROMs/Pikmin.iso", 10, 0, fh)
        pikmin = self.wait_copied(rel="GC ROMs/Pikmin.iso")
        status = self.st.status()
        self.assertEqual([(k["game"], k["size"]) for k in status["kept"]], [("Melee.iso", len(self.data))])
        self.assertEqual([g["game"] for g in status["games"]], ["Pikmin.iso"])
        with mock.patch.object(self.rs, "CLEAR", self.tmp / "clear"):
            (self.tmp / "clear").touch()
            self.st.tidy()
            self.assertFalse((self.tmp / "clear").exists())
        self.assertFalse(melee.dir.exists())
        self.assertTrue(pikmin.dir.exists())
        self.st.release("/GC ROMs/Pikmin.iso", fh)

    def test_no_copy_without_room_for_it(self):
        st = self.rs.Stream(self.tmp / "share", self.tmp / "cache", reserve=1 << 60)
        fh = st.open("/GC ROMs/Melee.iso", os.O_RDONLY)
        with mock.patch.object(self.rs, "START_BYTES", 1):
            self.assertEqual(st.read("/GC ROMs/Melee.iso", 10, 0, fh), self.data[:10])
        __import__("time").sleep(0.2)
        self.assertEqual(st.games["GC ROMs/Melee.iso"].copies, {})

    def test_the_status_counts_finished_copies_and_the_written_part_of_unfinished_ones(self):
        self.assertEqual(self.st.status()["used"], 0)
        self.play(self.st, "GC ROMs/Melee.iso")
        self.assertEqual(self.st.status()["used"], len(self.data))
        (self.tmp / "share/GC ROMs/Pikmin.iso").write_bytes(self.data)
        fh = self.st.open("/GC ROMs/Pikmin.iso", os.O_RDONLY)
        pikmin = self.st.games["GC ROMs/Pikmin.iso"]
        pikmin.copies["GC ROMs/Pikmin.iso"] = c = self.rs.Copy("GC ROMs/Pikmin.iso", len(self.data), pikmin.dir / "x")
        c.have[0], c.left = 1, c.left - 1
        self.assertEqual(self.st.status()["used"], len(self.data) + self.rs.CHUNK)
        self.st.release("/GC ROMs/Pikmin.iso", fh)

    def test_the_status_gives_each_copy_s_bytes_for_the_download_notice(self):
        fh = self.st.open("/GC ROMs/Melee.iso", os.O_RDONLY)
        game = self.st.games["GC ROMs/Melee.iso"]
        game.started = True
        self.st.download(game)
        status = self.st.status()
        self.assertEqual((status["games"][0]["done"], status["games"][0]["total"]), (len(self.data), len(self.data)))
        self.assertFalse(status["paused"])
        self.st.release("/GC ROMs/Melee.iso", fh)

    def test_a_paused_copy_waits_until_it_is_resumed(self):
        (self.tmp / "paused").touch()
        fh = self.st.open("/GC ROMs/Melee.iso", os.O_RDONLY)
        game = self.st.games["GC ROMs/Melee.iso"]
        t = threading.Thread(target=self.st.download, args=(game,), daemon=True)
        t.start()
        __import__("time").sleep(0.3)
        self.assertFalse(game.done)
        self.assertTrue(self.st.status()["paused"])
        (self.tmp / "paused").unlink()
        t.join(5)
        self.assertTrue(game.done)
        self.st.release("/GC ROMs/Melee.iso", fh)

    def test_no_copy_past_the_cache_limit(self):
        st = self.rs.Stream(self.tmp / "share", self.tmp / "cache", reserve=0, limit=len(self.data) - 1)
        fh = st.open("/GC ROMs/Melee.iso", os.O_RDONLY)
        with mock.patch.object(self.rs, "START_BYTES", 1):
            self.assertEqual(st.read("/GC ROMs/Melee.iso", 10, 0, fh), self.data[:10])
        __import__("time").sleep(0.2)
        self.assertEqual(st.games["GC ROMs/Melee.iso"].copies, {})

    def test_nothing_is_writable(self):
        with self.assertRaises(OSError):
            self.st.open("/GC ROMs/Melee.iso", os.O_RDWR)
        self.assertEqual(self.st.getattr("/GC ROMs/Melee.iso")["st_mode"] & 0o222, 0)


class RomLinksThroughTheCache(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "the streaming mirror is a FUSE mount, which is Linux only")
    def test_links_move_to_the_mirror_and_back(self):
        tmp = Path(tempfile.mkdtemp())
        touch(tmp / "share/GBA ROMs/Zelda.gba")
        conf = {
            "share": str(tmp / "share"),
            "roms": str(tmp / "roms"),
            "skip": [],
            "renames": {},
            "rule": [{"folder": "GBA ROMs", "system": "gba", "match": ["*.gba"]}],
        }
        link = tmp / "roms/gba/Zelda.gba"
        with mock.patch.object(rom_links, "STREAM", str(tmp / "stream")):
            rom_links.apply(dict(conf, via=conf["share"]))
            self.assertEqual(os.readlink(link), str(tmp / "share/GBA ROMs/Zelda.gba"))
            rom_links.apply(dict(conf, via=str(tmp / "stream")))
            self.assertEqual(os.readlink(link), str(tmp / "stream/GBA ROMs/Zelda.gba"))
            rom_links.apply(dict(conf, via=conf["share"]))
            self.assertEqual(os.readlink(link), str(tmp / "share/GBA ROMs/Zelda.gba"))


class FakeProbe:
    def __init__(self):
        self.fg, self.titles, self.pad_slots = 0, [], [0]

    def foreground(self):
        return self.fg

    def process_name(self, pid):
        return "steamwebhelper.exe"

    def windows(self, pids):
        return list(self.titles)

    def pads(self):
        return self.pad_slots


# Lines and ids as Steam wrote them on 4 November 2026 (Pokemon White 9508070012892479488, Mario Kart DS 17485219286942220288)
class SteamInputCheck(unittest.TestCase):
    WHITE, KART = 9508070012892479488, 17485219286942220288

    def setUp(self):
        import steam_input_check as sic

        self.sic = sic
        self.tmp = Path(tempfile.mkdtemp())
        self.logs = self.tmp / "logs"
        self.logs.mkdir()
        for name in ("gameprocess_log.txt", "controller.txt"):
            (self.logs / name).write_text("[2026-11-04 12:00:00] old line from before the game\n")
        self.patches = [
            mock.patch.object(sic, n, self.tmp / f)
            for n, f in (
                ("PLAY_LOG", "play.log"),
                ("RESULTS", "steam-input.log"),
                ("EVENTS", "events.jsonl"),
                ("SESSION", "session.json"),
                ("L3R3_LOG", "l3r3.log"),
                ("TEST", "test.json"),
            )
        ]
        for p in self.patches:
            p.start()
        self.now = 0.0
        self.probe = FakeProbe()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def session(self, exe, rom, gameid=None):
        env = {"SteamGameId": str(gameid)} if gameid else {}
        s = self.sic.Session(exe, [rom, "-f"], probe=self.probe, steam_logs=self.logs, clock=lambda: self.now, env=env)
        s.start()
        return s

    def steam(self, name, text):
        with open(self.logs / name, "a") as f:
            f.write(f"[2026-11-04 12:45:19] {text}\n")

    def run_for(self, s, seconds):
        for _ in range(int(seconds)):
            self.now += 1
            s.sample()

    def events(self):
        return self.sic.read_events(0)[0]

    def test_layout_ids(self):
        self.assertEqual(self.sic.layout_id(self.WHITE), -2081197235)
        self.assertEqual(self.sic.layout_id(self.KART), -223872435)
        self.assertEqual(self.sic.layout_id(440), 440)
        self.assertEqual(self.sic.game_name([r"C:\roms\wiiu\roms\Kirby 64 The Crystal Shards/title.tmd", "-f"]), "Kirby 64 The Crystal Shards")

    def test_pokemon_white_not_attached_desktop_layout(self):
        s = self.session("melonDS.exe", r"C:\roms\nds\Pokemon White.nds")
        self.steam("gameprocess_log.txt", f'AppID {self.WHITE} adding PID {os.getpid()} as a tracked process "pythonw play.py"')
        self.now = 31
        s.started(4242)
        self.probe.fg, self.probe.titles = 4242, ["melonDS 1.0"]
        self.run_for(s, 5)
        self.assertEqual(s.gameid, self.WHITE)
        self.steam("controller.txt", "Queueing activation for controller: 0 app: 413080")
        self.run_for(s, 20)
        self.assertEqual(set(s.issues), {"not_tracked", "desktop_layout"})
        shown = self.events()
        self.assertEqual([e["kind"] for e in shown], ["desktop_layout", "not_tracked"])
        self.assertTrue(all(e["steps"] and e["title"] == "Steam Input issue: Pokemon White" for e in shown))
        s.finish(0)
        result = (self.tmp / "steam-input.log").read_text()
        self.assertIn("attached to Steam never", result)
        self.assertIn("layout while playing: Desktop", result)
        self.assertIn("emulator started +31.0s", result)

    # On 20 November 2026 Steam passed through Desktop as melonDS opened, and a banner said the game had no controller
    def test_a_moment_on_the_desktop_layout_is_no_issue(self):
        s = self.session("melonDS.exe", r"C:\roms\nds\Pokemon White.nds", gameid=self.WHITE)
        self.now = 1
        s.started(4242)
        self.probe.fg, self.probe.titles = 4242, ["melonDS 1.0"]
        self.run_for(s, 2)
        self.steam("controller.txt", "Queueing activation for controller: 0 app: 413080")
        self.steam("controller.txt", f"Queueing activation for controller: 0 app: {self.sic.layout_id(self.WHITE)}")
        self.run_for(s, 10)
        self.assertNotIn("desktop_layout", s.issues)

    def test_mario_kart_attached_game_layout(self):
        s = self.session("melonDS.exe", r"C:\roms\nds\Mario Kart DS.nds", gameid=self.KART)
        self.now = 11
        s.started(12036)
        self.steam("gameprocess_log.txt", f'AppID {self.KART} adding PID 12036 as a tracked process "melonDS.exe"')
        self.steam("controller.txt", "Queueing activation for controller: 0 app: -223872435")
        self.probe.fg, self.probe.titles = 12036, ["melonDS 1.0"]
        self.run_for(s, 30)
        self.assertEqual(s.issues, {})
        s.exited(0)
        # Steam goes back to Desktop once the emulator closes, which was once counted as Desktop while playing
        self.steam("controller.txt", "Queueing activation for controller: 0 app: 413080")
        self.run_for(s, 2)
        self.assertEqual(s.issues, {})
        self.assertEqual(self.events(), [])
        s.finish(0)
        self.assertIn("OK; attached to Steam 1.0s after starting; layout while playing: the game's own", (self.tmp / "steam-input.log").read_text())

    def test_cemu_not_attached_is_logged_without_popup(self):
        s = self.session("Cemu.exe", r"C:\roms\wiiu\roms\Kirby 64 The Crystal Shards/title.tmd")
        s.started(7000)
        self.probe.fg, self.probe.titles = 7000, ["Cemu"]
        self.run_for(s, 30)
        self.assertIn("not_tracked", s.issues)
        self.assertEqual(self.events(), [])
        self.assertIn("should still work", (self.tmp / "steam-input.log").read_text())

    def test_windowless_emulator_and_l3r3_log(self):
        (self.tmp / "l3r3.log").write_text("")
        s = self.session("melonDS.exe", r"C:\roms\nds\Pokemon White.nds")
        s.started(4242)
        self.run_for(s, 3)
        self.assertEqual(s.windowless(), 0)  # still starting up, so never counted
        self.probe.titles = ["melonDS"]
        self.run_for(s, 2)
        with open(self.tmp / "l3r3.log", "a") as f:
            f.write("2026-11-04 12:47:10.916  L3+R3 on xinput0: closed melonDS (Qt683QWindowIcon)\n")
        self.probe.titles = []
        self.run_for(s, 25)
        self.assertGreater(s.windowless(), self.sic.LINGER)
        self.assertIn("L3 + R3 helper: L3+R3 on xinput0: closed melonDS", (self.tmp / "play.log").read_text())

    def test_session_killed_from_outside_is_reported(self):
        self.sic.write_json(self.sic.SESSION, {"id": "x", "pid": 999999, "game": "Pokemon White", "emulator": "melonDS"})
        with mock.patch.object(self.sic, "pid_alive", return_value=False):
            self.session("melonDS.exe", r"C:\roms\nds\Mario Kart DS.nds")
        self.assertIn("Pokemon White (melonDS): the session before", (self.tmp / "steam-input.log").read_text())

    def test_events_read_whole_lines_only(self):
        with open(self.sic.EVENTS, "w") as f:
            f.write('{"kind": "a"}\n{"kind": "b"')
        events, pos = self.sic.read_events(0)
        self.assertEqual([e["kind"] for e in events], ["a"])
        with open(self.sic.EVENTS, "a") as f:
            f.write("}\n")
        self.assertEqual([e["kind"] for e in self.sic.read_events(pos)[0]], ["b"])

    def test_stuck_emulator_with_no_window(self):
        s = self.session("azahar.exe", r"C:\roms\n3ds\Super Mario 3D Land.3ds")
        s.started(8960)
        self.run_for(s, self.sic.NO_WINDOW - 5)
        self.assertNotIn("no_window", s.issues)
        self.run_for(s, 10)
        self.assertIn("no_window", s.issues)
        self.assertTrue(any(e["kind"] == "no_window" for e in self.events()))
        self.assertGreater(s.never_shown(), self.sic.NO_WINDOW)
        self.probe.titles = ["Azahar"]
        self.run_for(s, 1)
        self.assertEqual(s.never_shown(), 0)

    def test_window_that_never_gets_the_focus(self):
        s = self.session("melonDS.exe", r"C:\roms\nds\Pokemon White.nds")
        s.started(4242)
        self.probe.fg, self.probe.titles = 1, ["melonDS 1.1"]  # a terminal keeps the focus
        self.run_for(s, self.sic.FOCUS_GRACE + 5)
        self.assertIn("never_focused", s.issues)
        s2 = self.session("melonDS.exe", r"C:\roms\nds\Mario Kart DS.nds")
        s2.started(4243)
        self.probe.fg, self.probe.titles = 4243, ["melonDS 1.1"]
        self.run_for(s2, self.sic.FOCUS_GRACE + 5)
        self.assertNotIn("never_focused", s2.issues)

    def test_update_banner_text_and_when_steam_is_in_front(self):
        e = self.sic.update_event(["HTPC Suite (2 new changes)", "melonDS"])
        self.assertEqual(e["detail"], "Updates are ready for HTPC Suite (2 new changes), melonDS.")
        self.assertIsNone(e["session"])
        self.assertTrue(e["steps"])
        if sys.platform == "win32":
            import screens

            for name, front in (("steamwebhelper.exe", True), ("steam.exe", True), ("melonds.exe", False), ("", False)):
                with mock.patch.object(screens, "foreground", return_value=(1, 2)), mock.patch.object(screens, "process_name", return_value=name):
                    self.assertEqual(self.sic.steam_in_front(), front, name)
        else:
            self.assertFalse(self.sic.steam_in_front())

    # On 20 November 2026 Windows refused SetForegroundWindow and emulators stayed behind a terminal
    @unittest.skipUnless(sys.platform == "win32", "uses the Windows window calls")
    def test_a_refused_focus_change_uses_the_call_the_lock_does_not_stop(self):
        import screens

        for now, calls in ((1, 1), (99, 0)):
            with (
                mock.patch.object(screens, "user32") as user32,
                mock.patch.object(screens, "kernel32"),
                mock.patch.object(screens, "foreground", return_value=(now, 2)),
            ):
                user32.GetWindowThreadProcessId.return_value = 7
                screens.bring_to_front(99)
            self.assertEqual(user32.SwitchToThisWindow.call_count, calls)

    def test_popup_goes_when_its_game_closes(self):
        s = self.session("melonDS.exe", r"C:\roms\nds\Pokemon White.nds")
        self.assertTrue(self.sic.session_running(s.id))
        self.assertFalse(self.sic.session_running("another game"))
        s.finish(0)
        self.assertFalse(self.sic.session_running(s.id))

    def test_pad_steps(self):
        self.assertEqual(
            self.sic.parse_steps("20, a,4,A ,45,down"),
            [("wait", 20.0), ("press", "A"), ("wait", 4.0), ("press", "A"), ("wait", 45.0), ("press", "DOWN")],
        )
        with self.assertRaises(SystemExit):
            self.sic.parse_steps("A,jump")
        # Waits alone are a look only run, for seeing a game's screens before choosing any press
        self.assertEqual(self.sic.parse_steps("5,10"), [("wait", 5.0), ("wait", 10.0)])
        self.assertEqual(self.sic.change(bytes([0, 10]), bytes([0, 10])), 0)
        self.assertEqual(self.sic.change(bytes([0, 0]), bytes([255, 0])), 127.5)

    def test_test_delay_is_used_once(self):
        self.sic.write_json(self.sic.TEST, {"delay": 30, "since": time.time()})
        self.assertEqual(self.sic.take_test_delay(), 30)
        self.assertEqual(self.sic.take_test_delay(), 0)


# steam_input_check.py once shipped without being on either installer's list while the tray imported it, which would have
# stopped the tray from starting after an update. Every module a program the suite starts imports at the top must be listed
class InstallLists(unittest.TestCase):
    ROOT = HERE.parent.parent

    def listed(self, path, pattern):
        import re

        text = (self.ROOT / path).read_text(encoding="utf-8")
        return set(re.findall(r"[\w]+\.py", re.search(pattern, text, re.S).group(1)))

    def needs(self, entry):
        import re

        local = {p.name for p in HERE.glob("*.py")}
        todo, found = [entry], set()
        while todo:
            name = todo.pop()
            if name in found:
                continue
            found.add(name)
            text = (HERE / name).read_text(encoding="utf-8")
            # Imports inside functions count too: htpc_suite.py only imports suite_gui when the tray starts
            for mod in re.findall(r"(?m)^[ \t]*(?:import (\w+)|from (\w+) import)", text):
                file = f"{mod[0] or mod[1]}.py"
                if file in local:
                    todo.append(file)
        return found

    def test_windows_installs_what_its_programs_import(self):
        listed = self.listed("windows/install.ps1", r"\$SuitePy = (.*?)\n\n")
        for entry in ("htpc_suite.py", "play.py", "steam_update.py", "settings_tv.py", "steam_input_check.py"):
            self.assertEqual(self.needs(entry) - listed, set(), entry)

    def test_linux_installs_what_its_programs_import(self):
        listed = self.listed("linux/install.sh", r"SUITE_PY=\((.*?)\)")
        for entry in ("htpc_suite.py", "settings_tv.py"):
            self.assertEqual(self.needs(entry) - listed - self.WINDOWS_ONLY, set(), entry)

    # Only Windows code paths import these, so Linux leaves them out
    WINDOWS_ONLY = {"screens.py", "play.py", "laptop_panel.py"}

    def test_the_update_shortcut_and_its_summary(self):
        import steam_update

        m = steam_games.load_manifest(HERE / "steam-games.toml")
        app = next(a for a in m["app"] if a["title"] == "HTPC Settings")
        self.assertIn("settings_tv.py", app["windows"]["options"])
        self.assertIn("htpc-settings", app["linux"]["exe"])
        # Its updates still run in the update window, which the settings start
        self.assertIn("steam_update.py", (HERE / "settings_tv.py").read_text(encoding="utf-8"))
        for kind in steam_games.ART:
            self.assertTrue((HERE.parent / "steam-art" / app["art_files"] / f"{kind}.png").is_file(), kind)
        self.assertEqual(steam_update.summary(0, ["melonDS updated"]), "Updates installed")
        # The live run on 4 November 2026 said "Updates installed" with nothing to update
        self.assertEqual(steam_update.summary(0, ["HTPC Suite is up to date"]), "Everything is already up to date")
        self.assertIn("need the desktop", steam_update.summary(0, ["Cemu updated", "Skipped PCSX2 because ..."]))
        self.assertIn("need the desktop", steam_update.summary(0, ["Skipped PCSX2 because ..."]))
        self.assertEqual(steam_update.summary(1, ["Couldn't update Cemu"]), "Couldn't update Cemu")
        self.assertEqual(steam_update.summary(0, [], "HTPC Suite updated"), "HTPC Suite updated")

    # On 20 November 2026 the window stayed on top, took the focus back and gave no way out when an update failed
    def test_the_update_window_stays_up_after_a_failure_and_a_pad_button_closes_it(self):
        import steam_update

        self.assertEqual(steam_update.close_delay("HTPC Suite updated"), steam_update.CLOSE_AFTER)
        self.assertEqual(steam_update.close_delay("Couldn't update Cemu"), steam_update.FAILED_CLOSE_AFTER)
        source = (HERE / "steam_update.py").read_text(encoding="utf-8")
        self.assertNotIn('"-topmost", True', source)
        self.assertNotIn("focus_force", source)
        self.assertIn('env.pop("LD_PRELOAD", None)', source)
        pads = steam_update.PadButtons.__new__(steam_update.PadButtons)
        pads.buttons, pads.xinput = {}, object()
        states = iter([[0, None, None, None], [0, None, None, None], [0x1000, None, None, None], [0x1000, None, None, None]])
        current = {}

        def look():
            current["now"] = next(states)
            return pads.pressed()

        pads.read = lambda n: current["now"][n]
        self.assertEqual([look(), look(), look(), look()], [False, False, True, False])

    def test_the_update_window_only_offers_safe_actions(self):
        import steam_update as s

        # The first button is what a stray A press hits, so it must never cancel or close a running update
        self.assertEqual(s.ACTIONS["working"][0][0], "hide")
        self.assertEqual(s.ACTIONS["confirm"][0][0], "keep")
        for phase in ("working", "confirm", "stopping", "installing"):
            self.assertNotIn("close", [key for key, _ in s.ACTIONS[phase]])
            self.assertNotEqual(s.BACK[phase], "close")
        self.assertNotIn("cancel", [key for key, _ in s.ACTIONS["stopping"]])
        # Past the last safe point Cancel is still shown, greyed out, and the highlight can't land on it
        self.assertIn("cancel", [key for key, _ in s.ACTIONS["installing"]])
        locked = s.Menu()
        locked.show("installing")
        locked.move(1)
        self.assertEqual((locked.keys, locked.current()), (["hide"], "hide"))
        menu = s.Menu()
        menu.show("working")
        menu.move(-1)
        self.assertEqual(menu.current(), "hide")
        menu.move(1)
        menu.move(1)
        self.assertEqual(menu.current(), "cancel")

    def test_the_update_window_names_each_result(self):
        import steam_update as s

        self.assertEqual(s.result_heading("Couldn't update Cemu"), "Update failed")
        self.assertEqual(s.result_heading("Couldn't update Cemu\nHTPC Suite updated"), "Update failed")
        # The installer's notes sit above a good last line, and those aren't a failure
        self.assertEqual(s.result_heading("A note\nHTPC Suite updated"), "Update finished")
        self.assertEqual(s.result_heading(s.summary(0, ["Cemu updated"], cancelled=True)), "Update canceled")
        self.assertEqual(s.result_heading(s.summary(1, ["Couldn't update Cemu"], cancelled=True)), "Update failed")
        self.assertEqual(s.activity_text(65), "Working..  1:05")
        self.assertEqual(s.ui_scale(960, 540), 0.55)
        self.assertEqual(s.ui_scale(1920, 1080), 1.0)
        self.assertEqual(s.ui_scale(7680, 4320), 2.0)

    def test_a_pad_reads_y_and_the_stick_without_crashing(self):
        import steam_update as s

        pads = s.PadButtons.__new__(s.PadButtons)
        pads.buttons = {}
        pads.state = bytearray(16)

        class Pad:
            def XInputGetState(self, _n, _state):
                return 0

        pads.xinput = Pad()
        pads.state[4:6] = (0x8000).to_bytes(2, "little")
        pads.state[8:10] = (-20000).to_bytes(2, "little", signed=True)
        self.assertEqual(pads.read(0), 0x8000 | s.PAD_LEFT)

    def test_a_linux_pad_reads_a_and_the_stick_but_not_steams_copy(self):
        import types

        import steam_update as s

        e = types.SimpleNamespace(
            EV_KEY=1,
            EV_ABS=3,
            BTN_SOUTH=304,
            BTN_EAST=305,
            BTN_X=307,
            BTN_Y=308,
            BTN_TL=310,
            BTN_TR=311,
            BTN_TL2=312,
            BTN_TR2=313,
            BTN_THUMBL=317,
            ABS_X=0,
            ABS_Y=1,
            ABS_Z=2,
            ABS_RZ=5,
            ABS_HAT0X=16,
            ABS_HAT0Y=17,
        )
        info = lambda value: types.SimpleNamespace(value=value, min=0, max=255)  # noqa: E731

        class Dev:
            def __init__(self, path, keys=(), x=128, vendor=0x045E, product=0x028E):
                self.keys, self.x, self.info = list(keys), x, types.SimpleNamespace(vendor=vendor, product=product)

            def capabilities(self):
                return {e.EV_KEY: [e.BTN_SOUTH, e.BTN_EAST], e.EV_ABS: [(e.ABS_X, info(128))]}

            def active_keys(self):
                return self.keys

            def absinfo(self, _code):
                return info(self.x)

            def close(self):
                pass

        pads = s.PadButtons.__new__(s.PadButtons)
        pads.buttons, pads.xinput, pads.axes, pads.devices = {}, None, {}, []
        fake = types.SimpleNamespace(ecodes=e, list_devices=lambda: ["real", "steam"])
        fake.InputDevice = lambda path: Dev(path, vendor=0x28DE, product=0x11FF) if path == "steam" else Dev(path)
        with mock.patch.dict(sys.modules, {"evdev": fake}):
            pads.open_evdev()
        self.assertEqual(len(pads.devices), 1)
        self.assertEqual(pads.read_evdev(Dev("p", [e.BTN_SOUTH], 10)), s.PAD_A | s.PAD_LEFT)
        self.assertEqual(pads.read_evdev(Dev("p", [e.BTN_X, e.BTN_TR2])), s.PAD_X | s.PAD_RT)
        self.assertEqual(pads.read_evdev(Dev("p")), 0)
        self.assertEqual(pads.read_evdev(Dev("p", [e.BTN_TR])), s.PAD_RB)
        # The left stick counts as up and down too, for HTPC Settings
        upright = Dev("q", x=10)
        upright.capabilities = lambda: {e.EV_KEY: [e.BTN_SOUTH], e.EV_ABS: [(e.ABS_Y, info(128))]}
        self.assertEqual(pads.read_evdev(upright), s.PAD_UP)

    def test_a_cancel_stops_between_parts_and_before_the_installer(self):
        import types

        import suite_core as core

        SimpleNamespace = types.SimpleNamespace
        with tempfile.TemporaryDirectory() as d:
            flag = Path(d) / "cancel"
            done = []

            class Kind:
                launcher_names_programs = False

                @staticmethod
                def update(c):
                    done.append(c.key)
                    flag.touch()

            part = lambda key: SimpleNamespace(key=key, name=key, spec=SimpleNamespace(kind="test"))
            parts = {"a": part("a"), "b": part("b")}
            with (
                mock.patch.dict(os.environ, {"HTPC_UPDATE_CANCEL": str(flag)}),
                mock.patch.object(core, "BY_KEY", parts),
                mock.patch.dict(core.KINDS, {"test": Kind}),
                mock.patch.object(core, "kinds_outdated", return_value={"a", "b"}),
                mock.patch.object(core, "needs_outdated", return_value=set()),
                mock.patch.object(core, "existing_change", return_value=None),
                mock.patch.object(core, "restart_targets", return_value=[]),
                mock.patch.object(core, "repoint_steam", return_value=[]),
                mock.patch("builtins.print"),
            ):
                self.assertEqual(core.update(), [])
            self.assertEqual(done, ["a"])
            with (
                mock.patch.dict(os.environ, {"HTPC_UPDATE_CANCEL": str(flag)}),
                mock.patch.object(core, "source", return_value={"repo": d}),
                mock.patch.object(core, "suite_behind", return_value=2),
                mock.patch.object(core, "add_ons_behind", return_value=({}, [])),
                mock.patch.object(core, "git", return_value=SimpleNamespace(stdout="")),
                mock.patch.object(core, "fast_forward") as moved,
                mock.patch.object(core.subprocess, "Popen") as started,
                mock.patch("builtins.print"),
            ):
                self.assertFalse(core.update_suite())
            moved.assert_not_called()
            started.assert_not_called()


# On 17 November 2026 Bazzite moved /usr/bin/python3 from 3.14 to 3.15, and the tray app stopped starting because
# PySide6 belonged to the old Python. The Linux suite now runs on its own pinned Python, so nothing may name the system one
class LinuxRuntime(unittest.TestCase):
    ROOT = HERE.parent.parent

    def text(self, path):
        return (self.ROOT / path).read_text(encoding="utf-8")

    def test_user_programs_run_on_the_chosen_python(self):
        unit = self.text("linux/systemd-user/l3r3-quit.service")
        self.assertIn("ExecStart=@PYTHON@ ", unit)
        self.assertNotIn("/usr/bin/python3", unit)
        install = self.text("linux/install.sh")
        # Every command launcher is written with the Python pick_python chose
        self.assertIn('exec "%s" "%s" "$@"\\n\' "$python"', install)
        self.assertIn('-e "s#@PYTHON@#${python:-/usr/bin/python3}#g"', install)

    def test_the_runtime_is_pinned_and_hashed(self):
        install = self.text("linux/install.sh")
        self.assertRegex(install, r"\nRUNTIME_PY=3\.\d+\.\d+\n")
        self.assertRegex(install, r"\nRUNTIME_BUILD=\d{8}\n")
        self.assertRegex(install, r"\nRUNTIME_SHA256=[0-9a-f]{64}\n")
        self.assertIn("sha256sum -c", install)
        self.assertIn('--require-hashes -r "$shared/requirements.txt"', install)
        self.assertIn("shared\\requirements.txt", self.text("windows/install.ps1"))
        self.assertIn("shared\\requirements-windows-tests.txt", self.text("windows/install.ps1"))


class AddGamesDialog(unittest.TestCase):
    def test_every_game_starts_selected_and_clear_all_clears_them(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import suite_gui

        suite_gui.QApplication.instance() or suite_gui.QApplication([])
        picker = suite_gui.AddGames(None, [("Pikmin 3", True), ("Super Mario World", False)])
        self.addCleanup(picker.deleteLater)
        self.assertEqual(picker.checked(), ["Pikmin 3", "Super Mario World"])
        picker.clear_all()
        self.assertEqual(picker.checked(), [])


class DialogShortcuts(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import suite_gui

        self.gui = suite_gui
        suite_gui.QApplication.instance() or suite_gui.QApplication([])

    def test_rb_jumps_from_a_long_list_to_the_buttons_under_it(self):
        import settings_tv

        picker = self.gui.RemoveGames(None, [f"/roms/game{n}.z64" for n in range(60)])
        self.addCleanup(picker.deleteLater)
        picker.show()
        landed = settings_tv.dialog_end(picker, True, picker.games)
        self.assertIsInstance(landed, self.gui.QPushButton)
        self.assertEqual(settings_tv.dialog_end(picker, False, landed), picker.games)

    def test_keep_all_asks_first_and_does_nothing_when_cancelled(self):
        conflicts = {"dolphin/a.sav": {"here_time": 1, "shared_time": 2}, "pcsx2/b.sav": {"here_time": 1, "shared_time": 2}}
        status = {"account_name": "", "conflicts": conflicts}
        with mock.patch.object(self.gui.save_sync, "status", return_value=status), mock.patch.object(self.gui.save_sync, "resolve_keys") as resolve:
            chooser = self.gui.SaveConflicts(None)
            self.addCleanup(chooser.deleteLater)
            with mock.patch.object(self.gui, "confirm", return_value=False):
                chooser.pick_all("here")
            resolve.assert_not_called()
            with mock.patch.object(self.gui, "confirm", return_value=True):
                chooser.pick_all("here")
            resolve.assert_called_once_with(["dolphin/a.sav", "pcsx2/b.sav"], "here")


class SettingsTv(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import password_pad
        import settings_tv

        self.tv = settings_tv
        self.tmp = Path(tempfile.mkdtemp())
        # The lights folder keeps this PC's own Caps Lock out of the tests
        for module, name, value in (
            (settings_tv, "MADE", self.tmp / "made"),
            (settings_tv, "PREFS", self.tmp / "prefs.json"),
            (password_pad, "LIGHTS", self.tmp / "leds"),
        ):
            patcher = mock.patch.object(module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.app = settings_tv.QApplication.instance() or settings_tv.QApplication([])

    # Each line between rows flashed up as its own small window while the pages were built
    def test_building_a_page_shows_no_window_of_its_own(self):
        from PySide6.QtCore import QEvent, QObject
        from PySide6.QtWidgets import QPushButton, QStackedWidget, QVBoxLayout, QWidget

        shown = []

        class Spy(QObject):
            def eventFilter(self, obj, event):
                if event.type() == QEvent.Type.Show and isinstance(obj, QWidget) and obj.isWindow():
                    shown.append(obj.objectName())
                return False

        spy = Spy()
        self.app.installEventFilter(spy)
        self.addCleanup(self.app.removeEventFilter, spy)
        shell = QWidget()
        self.addCleanup(shell.deleteLater)
        shell.rules, shell.tabs, shell.pages, shell.side = {}, [], QStackedWidget(shell), QVBoxLayout(shell)
        shell.snap_ring = shell.enter_page = lambda *a: None
        rows = [QPushButton("One"), QPushButton("Two")]
        self.tv.Shell.add_page(shell, "Page", rows)
        self.assertEqual(shown, [])
        self.assertTrue(all(not rule.isWindow() for rule in shell.rules.values()))

    class Pads:
        def __init__(self):
            self.buttons, self.hits = {}, []

        def newly(self):
            return self.hits.pop(0) if self.hits else 0

    def password_pad(self):
        import password_pad

        look = self.tv.Look(self.app)
        look.sounds.on = False
        pad = password_pad.PasswordPad(look, False, self.Pads())
        self.addCleanup(pad.done, 0)
        pad.resize(1600, 900)
        pad.show()
        return pad

    def test_the_password_window_types_with_the_controller(self):
        pad = self.password_pad()
        pad.act("enter")
        self.assertEqual(pad.result(), 0)
        for action in ("select", "shift", "select", "caps", "select", "delete", "space"):
            pad.act(action)
        self.assertTrue(pad.key(2, 0).on)
        pad.pick(0, 1)
        pad.act("shift")
        pad.act("select")
        self.assertEqual(pad.field.text(), "gG !")
        pad.move("down")
        self.assertEqual(pad.key(*pad.picked).name, "Tab")
        pad.move("left")
        self.assertEqual(pad.key(*pad.picked).name, "Tab")
        pad.act("enter")
        self.assertEqual(pad.result(), self.tv.QDialog.DialogCode.Accepted)

    def test_shift_changes_the_number_and_symbol_keys(self):
        pad = self.password_pad()
        one, letter = pad.key(0, 1), pad.key(2, 5)
        self.assertEqual((one.label(), one.small_label()), ("1", "!"))
        pad.act("caps")
        self.assertEqual((one.label(), letter.label()), ("1", "G"))
        pad.act("shift")
        self.assertEqual((one.label(), one.small_label(), letter.label()), ("!", "", "g"))
        pad.pick(0, 1)
        pad.act("select")
        self.assertEqual((pad.field.text(), one.label()), ("!", "1"))

    def real_key(self, pad, key, text="", shift=False, down=True, scan=50):
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent

        kind = QEvent.Type.KeyPress if down else QEvent.Type.KeyRelease
        held = Qt.KeyboardModifier.ShiftModifier if shift else Qt.KeyboardModifier.NoModifier
        with mock.patch.object(pad, "isActiveWindow", return_value=True):
            return pad.eventFilter(pad, QKeyEvent(kind, key, held, scan, 0, 0, text))

    def test_holding_shift_on_a_real_keyboard_changes_the_keys(self):
        from PySide6.QtCore import QEvent, Qt

        pad = self.password_pad()
        one, letter = pad.key(0, 1), pad.key(2, 5)
        self.assertTrue(self.real_key(pad, Qt.Key.Key_Shift))
        self.assertEqual((one.label(), letter.label(), pad.key(3, 0).on), ("!", "G", True))
        pad.press_key(one)
        self.assertEqual((pad.field.text(), one.label()), ("!", "!"))
        self.real_key(pad, Qt.Key.Key_Shift, scan=62)
        self.real_key(pad, Qt.Key.Key_Shift, down=False)
        self.assertEqual(one.label(), "!")
        self.real_key(pad, Qt.Key.Key_Shift, down=False, scan=62)
        self.assertEqual((one.label(), letter.label(), pad.key(3, 0).on), ("1", "g", False))
        self.real_key(pad, Qt.Key.Key_Shift)
        pad.eventFilter(pad, QEvent(QEvent.Type.WindowDeactivate))
        self.assertEqual(one.label(), "1")

    def test_every_symbol_shows_while_shift_is_held_and_goes_back_after(self):
        from PySide6.QtCore import Qt

        pad = self.password_pad()
        shown = lambda: "".join(key.label() for row in pad.rows for key in row if len(key.label()) == 1 and key.label() not in "◀▶")  # noqa: E731
        plain = "`1234567890-=qwertyuiop[]\\asdfghjkl;'zxcvbnm,./"
        self.assertEqual(shown(), plain)
        self.real_key(pad, Qt.Key.Key_Shift)
        self.assertEqual(shown(), '~!@#$%^&*()_+QWERTYUIOP{}|ASDFGHJKL:"ZXCVBNM<>?')
        self.real_key(pad, Qt.Key.Key_Shift, down=False)
        self.assertEqual(shown(), plain)

    # Compares each drawn key with and without Shift held
    @unittest.skipIf(sys.platform == "win32", "the password window is only used on Linux")
    def test_every_key_looks_different_while_shift_is_held(self):
        import password_pad
        from PySide6.QtCore import Qt

        # How many pixels turn from dark to light or back
        def changed(a, b):
            spots = ((x, y) for y in range(a.height()) for x in range(a.width()))
            return sum(abs(a.pixelColor(x, y).lightness() - b.pixelColor(x, y).lightness()) > 100 for x, y in spots)

        for colors in (password_pad.STEAM_COLORS, password_pad.CONTRAST_COLORS):
            pad = self.password_pad()
            keys = [key for row in pad.rows for key in row if key.name not in password_pad.NAMED]
            for key in keys:
                key.colors = colors
            plain = [key.grab().toImage() for key in keys]
            self.real_key(pad, Qt.Key.Key_Shift)
            shifted = [key.grab().toImage() for key in keys]
            self.real_key(pad, Qt.Key.Key_Shift, down=False)
            for key, before, during in zip(keys, plain, shifted):
                with self.subTest(key=key.name, panel=colors["panel"]):
                    # A number or symbol key changes at least 20 pixels and a letter at least 3
                    self.assertGreaterEqual(changed(before, during), 20 if key.top else 3)
                    self.assertEqual(key.grab().toImage(), before)

    @unittest.skipIf(sys.platform == "win32", "the password window is only used on Linux")
    def test_the_underscore_sits_low_on_its_key(self):
        from PySide6.QtCore import Qt

        pad = self.password_pad()
        self.real_key(pad, Qt.Key.Key_Shift)
        key = pad.key(0, 11)
        self.assertEqual(key.label(), "_")
        image = key.grab().toImage()
        # The key's edge shows the lighter panel, so only its inside is read
        inside = range(6, image.height() - 5), range(6, image.width() - 6)
        lines = [y for y in inside[0] if any(image.pixelColor(x, y).lightness() > 150 for x in inside[1])]
        self.assertTrue(lines)
        self.assertGreater(min(lines), image.height() * 0.65)

    def test_the_keys_follow_the_real_caps_lock(self):
        import password_pad
        from PySide6.QtCore import Qt

        lights = Path(tempfile.mkdtemp())
        light = lights / "input3-capslock/brightness"
        touch(light, "1\n")
        with mock.patch.object(password_pad, "LIGHTS", lights):
            pad = self.password_pad()
            pad.light_timer.stop()
            letter, caps = pad.key(2, 5), pad.key(2, 0)
            self.assertEqual((letter.label(), caps.on), ("G", True))
            self.real_key(pad, Qt.Key.Key_CapsLock)
            self.assertEqual((letter.label(), caps.on), ("g", False))
            pad.read_light()
            self.assertFalse(caps.on)
            light.write_text("0\n")
            pad.read_light()
            self.assertFalse(caps.on)
            light.write_text("1\n")
            pad.read_light()
            self.assertTrue(caps.on)

    def test_a_typed_letter_shows_caps_lock_on_a_keyboard_with_no_light(self):
        import password_pad
        from PySide6.QtCore import Qt

        with mock.patch.object(password_pad, "LIGHTS", Path(tempfile.mkdtemp())):
            pad = self.password_pad()
        letter = pad.key(2, 5)
        self.real_key(pad, Qt.Key.Key_A, "A", shift=True)
        self.assertEqual(letter.label(), "g")
        self.real_key(pad, Qt.Key.Key_A, "A")
        self.assertEqual(letter.label(), "G")
        self.real_key(pad, Qt.Key.Key_A, "a", shift=True)
        self.assertEqual(letter.label(), "G")
        self.assertEqual(pad.field.text(), "AAa")

    def test_the_password_field_shows_where_the_next_character_goes(self):
        pad = self.password_pad()
        for _ in range(3):
            pad.act("select")
        end = pad.field.cursorRect().x()
        with_cursor = pad.field.grab().toImage()
        pad.press_named("◀")
        self.assertLess(pad.field.cursorRect().x(), end)
        self.assertNotEqual(pad.field.grab().toImage(), with_cursor)

    def test_cancel_clears_a_typed_password_before_it_closes_the_window(self):
        pad = self.password_pad()
        pad.finished.connect(closed := mock.Mock())
        pad.act("select")
        pad.act("back")
        self.assertEqual(pad.field.text(), "")
        self.assertIn("cleared", pad.note.text())
        closed.assert_not_called()
        pad.act("back")
        closed.assert_called_once()

    def test_a_retry_shows_only_after_an_earlier_answer(self):
        import password_pad

        note = Path(tempfile.mkdtemp()) / "answers"
        with mock.patch.dict(os.environ, {"HTPC_SUITE_ASKPASS_NOTE": str(note)}):
            self.assertEqual(password_pad.answers_note(), note)
        self.assertTrue(password_pad.first_try(note))
        touch(note, "")
        self.assertTrue(password_pad.first_try(note))
        password_pad.add_answer(note, "answered")
        self.assertFalse(password_pad.first_try(note))
        self.assertEqual(note.read_text(), "answered\n")

    def test_settings_opened_from_steam_closes_and_leaves_the_write_for_after(self):
        import suite_core as core

        for inside, busy, handed, quits in ((False, {}, False, False), (True, {}, True, True), (True, {"cemu": 1}, True, False)):
            parts = mock.Mock(busy=busy)
            with (
                self.subTest(inside=inside, busy=busy),
                mock.patch.object(steam_games, "in_update_shortcut", return_value=inside),
                mock.patch.object(core, "run_when_steam_is_free") as later,
                mock.patch.object(self.tv.QApplication, "quit") as close,
            ):
                self.assertEqual(self.tv.SuiteParts.leave_to_steam(parts, ["x.py", "apply"], "{}"), handed)
                self.assertEqual((later.called, close.called), (quits, quits))

    def test_a_pad_press_that_steam_also_sends_as_a_key_counts_once(self):
        import password_pad

        pad = self.password_pad()
        pad.last_pad = 100.0
        pad.key_action("enter", 100.0 + password_pad.SAME_PRESS_S / 2)
        self.assertEqual(pad.result(), 0)
        pad.key_action("right", 100.0 + password_pad.SAME_PRESS_S * 2)
        self.assertEqual(pad.picked, (2, 6))

    def shell(self):
        import suite_core as core
        import suite_gui

        tv = self.tv
        parts = tv.QWidget()
        parts.status, parts.checklist = tv.QLabel(), tv.QLabel()
        parts.add_games, parts.remove_games, parts.save_conflicts = tv.QPushButton("Add"), tv.QPushButton("Remove"), tv.QPushButton("Saves")
        parts.bad_files = tv.QPushButton("Files")
        parts.update_button, parts.update_everything = tv.QPushButton(), mock.Mock()
        parts.probe, parts.states = suite_gui.Probe(), {}
        parts.channel, parts.pause = tv.QComboBox(), tv.QCheckBox("Pause")
        parts.rows = {c.key: tv.QCheckBox(c.name) for c in core.AVAILABLE}
        for name in ("check-updates", "whats-new", "where-things-are", "restart-services"):
            tv.QPushButton(name, parts).setObjectName(name)
        look = tv.Look(self.app)
        look.sounds.on = False
        shell = tv.Shell(parts, look)
        self.addCleanup(shell.deleteLater)
        shell.show()
        shell.activateWindow()
        shell.current_tab().setFocus()
        self.app.processEvents()
        return shell

    def test_the_controller_moves_between_the_sidebar_and_the_page(self):
        shell = self.shell()
        pads = self.Pads()
        nav = self.tv.Navigator(shell, pads)
        nav.timer.stop()
        focus = self.tv.QApplication.focusWidget
        self.assertIs(focus(), shell.tabs[0])
        nav.act("down")
        self.assertIs(focus(), shell.tabs[1], focus().text())
        self.assertEqual(shell.pages.currentIndex(), 1)
        nav.act("right")
        self.assertTrue(shell.pages.currentWidget().isAncestorOf(focus()))
        first = focus()
        nav.act("down")
        self.assertIsNot(focus(), first)
        self.assertTrue(shell.pages.currentWidget().isAncestorOf(focus()))
        nav.act("left")
        self.assertIs(focus(), shell.tabs[1])
        nav.act("next")
        self.assertEqual(shell.pages.currentIndex(), 2)
        # A on a switch turns it on and B from the sidebar closes the window
        nav.act("select")
        box = focus()
        before = box.isChecked()
        nav.act("select")
        self.assertNotEqual(box.isChecked(), before)
        with mock.patch.object(shell, "close") as close:
            nav.act("back")
            close.assert_not_called()
            nav.act("back")
            close.assert_called_once()

    def test_up_and_down_leave_a_spin_box_without_changing_it(self):
        from PySide6.QtWidgets import QSpinBox

        shell = self.shell()
        nav = self.tv.Navigator(shell, self.Pads())
        nav.timer.stop()
        page = shell.pages.widget(1)
        spin = QSpinBox(page.widget())
        spin.setRange(1, 100)
        spin.setValue(10)
        page.widget().layout().addWidget(spin)
        shell.enter_page(1)
        self.tv.QApplication.processEvents()
        spin.setFocus()
        for action in ("up", "down"):
            nav.act(action)
            self.assertEqual(spin.value(), 10)
            spin.setFocus()
        nav.act("right")
        self.assertEqual(spin.value(), 11)

    def test_the_pad_still_drives_a_dialog_its_a_button_opened(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QDialog

        shell = self.shell()
        pads = self.Pads()
        nav = self.tv.Navigator(shell, pads)
        nav.timer.setInterval(5)
        page = shell.pages.widget(1).widget()
        dialog = QDialog(shell)
        opener = self.tv.QPushButton("Open", page)
        opener.clicked.connect(dialog.exec)
        page.layout().addWidget(opener)
        shell.enter_page(1)
        opener.setFocus()
        su = self.tv.steam_update
        pads.hits = [su.PAD_A] + [0] * 5 + [su.PAD_B]
        closed = []
        dialog.finished.connect(closed.append)
        guard = QTimer(dialog, singleShot=True, interval=10_000)
        guard.timeout.connect(dialog.reject)
        guard.start()
        deadline = time.monotonic() + 11
        while not closed and time.monotonic() < deadline:
            self.tv.QApplication.processEvents()
        guard.stop()
        self.assertEqual(closed, [QDialog.DialogCode.Rejected])
        self.assertEqual(pads.hits, [])

    def test_left_and_right_move_between_tiles_in_a_grid(self):
        from PySide6.QtWidgets import QListWidget

        shell = self.shell()
        nav = self.tv.Navigator(shell, self.Pads())
        nav.timer.stop()
        page = shell.pages.widget(1).widget()
        grid = QListWidget(page)
        grid.setViewMode(QListWidget.ViewMode.IconMode)
        grid.addItems(["One", "Two", "Three"])
        page.layout().addWidget(grid)
        shell.enter_page(1)
        # A window another test left open may hold the focus
        shell.activateWindow()
        self.tv.QApplication.processEvents()
        grid.setFocus()
        grid.setCurrentRow(0)
        nav.act("right")
        self.assertIs(self.tv.QApplication.focusWidget(), grid)
        self.assertEqual(grid.currentRow(), 1)

    def test_a_held_direction_repeats_after_a_pause(self):
        nav = self.tv.Navigator.__new__(self.tv.Navigator)
        pads = self.Pads()
        nav.pads, nav.held, nav.started, nav.last_repeat, nav.clock = pads, 0, 0, 0, 0
        down = self.tv.steam_update.PAD_DOWN
        pads.buttons = {0: down}
        pads.hits = [down]
        seen = [nav.presses() & down for _ in range(30)]
        poll = self.tv.steam_update.POLL_MS
        first_repeat = next(n for n in range(1, 30) if seen[n])
        self.assertEqual(seen[0], down)
        self.assertGreaterEqual(first_repeat * poll, self.tv.REPEAT_AFTER_MS)
        pads.buttons = {0: 0}
        self.assertEqual([nav.presses() for _ in range(20)], [0] * 20)

    def test_accessibility_choices_are_kept_and_resize_the_text(self):
        look = self.tv.Look(self.app)
        normal = look.scale
        look.change("text_size", "Largest")
        look.change("contrast", True)
        self.assertAlmostEqual(look.scale, normal * 1.5)
        self.assertEqual(look.theme, self.tv.THEMES["contrast"])
        self.assertEqual(self.tv.read_prefs(), {"text_size": "Largest", "contrast": True, "reduce_motion": False, "sounds": True})
        self.assertIn(f"font-size: {round(self.tv.BODY * look.scale)}px", self.app.styleSheet())
        look.change("text_size", "Default")
        look.change("contrast", False)
        self.app.setStyleSheet("")

    def test_sounds_are_short_tones_made_once(self):
        sounds = self.tv.Sounds()
        for name in self.tv.SOUNDS:
            path = self.tv.MADE / f"{name}.wav"
            with self.tv.wave.open(str(path)) as tone:
                self.assertLess(tone.getnframes() / tone.getframerate(), 0.2)
        sounds.on = False
        with mock.patch.object(self.tv.subprocess, "Popen") as popen:
            sounds.play("move")
        popen.assert_not_called()


# The list of third party packages the suite needs, enforced so a new import fails here instead of on someone's PC.
# Run by the git hook in .githooks and by CI (.github/workflows/tests.yml)
class Requirements(unittest.TestCase):
    ROOT = HERE.parent.parent
    FILES = ("shared/requirements.txt", "shared/requirements-windows-tests.txt")
    # The module each pinned package provides, so a new package also needs its import name here
    MODULES = {"pyside6-essentials": "PySide6", "shiboken6": "shiboken6", "evdev-binary": "evdev", "vgamepad": "vgamepad", "segno": "segno"}
    # Packages pinned only because a listed package needs them, since --require-hashes wants every dependency pinned
    DEPENDENCIES = {"shiboken6": "pyside6-essentials"}
    # Vendored as it is (CLAUDE.md), with fallbacks for old Pythons that never run
    VENDORED = {"shared/suite/mfusepy.py"}
    # Modules the suite never installs, each with where it comes from and the only folder allowed to import it
    HOST = {
        "dbus": ("the e2e containers install python3-dbus", "linux/tests/e2e/"),
        "gi": ("the e2e containers install python3-gobject or python3-gi", "linux/tests/e2e/"),
        "Xlib": ("the e2e containers install python3-xlib", "linux/tests/e2e/"),
    }
    # Programs that only run on one platform. Every other file in shared/suite runs on both
    WINDOWS_ONLY = {"shared/suite/screens.py", "shared/suite/play.py", "shared/suite/emulator_settings.py"}

    def pins(self):
        import re

        pins = []
        for path in self.FILES:
            text = (self.ROOT / path).read_text(encoding="utf-8")
            # One entry is the package line and its hash lines, joined by the trailing backslashes
            for entry in re.split(r"(?<!\\)\n", text):
                entry = entry.split("#", 1)[0] if entry.lstrip().startswith("#") else entry
                if not entry.strip():
                    continue
                m = re.match(r"([\w.-]+)==([\w.]+)\s*(?:;\s*sys_platform\s*==\s*\"(\w+)\"\s*)?\\", entry)
                self.assertIsNotNone(m, f"{path}: every package is pinned with == and a platform marker at most: {entry!r}")
                hashes = re.findall(r"--hash=sha256:([0-9a-f]{64})", entry)
                self.assertTrue(hashes, f"{path}: {m.group(1)} has no hash, so pip --require-hashes refuses the whole file")
                pins.append((path, m.group(1).lower(), m.group(3)))
        return pins

    def sources(self):
        # .claude holds Claude Code state, including worktrees of other branches
        skip = {".git", ".claude", "node_modules", "__pycache__", "dist"}
        for p in sorted(self.ROOT.rglob("*")):
            if not p.is_file() or skip & set(p.relative_to(self.ROOT).parts) or p.relative_to(self.ROOT).as_posix() in self.VENDORED:
                continue
            if p.suffix == ".py" or (p.suffix == "" and p.read_bytes()[:40].startswith(b"#!") and b"python" in p.read_bytes()[:40]):
                yield p.relative_to(self.ROOT).as_posix(), p.read_text(encoding="utf-8")

    def imports(self):
        import re

        local = {p.stem for p in self.ROOT.rglob("*.py")} | {"tests"}
        found = []
        for rel, text in self.sources():
            for indent, a, b in re.findall(r"(?m)^([ \t]*)(?:import (\w+)|from (\w+)[\w.]* import)", text):
                mod = a or b
                if mod not in sys.stdlib_module_names and mod not in local:
                    # Top level imports run as the program starts, so a missing one stops it like PySide6 stopped the tray
                    found.append((rel, mod, indent == ""))
        return found

    def test_every_pin_has_a_module(self):
        for path, package, _ in self.pins():
            self.assertIn(package, self.MODULES, f"{path}: add the module {package} provides to Requirements.MODULES")

    def test_every_third_party_import_is_listed(self):
        provided = {self.MODULES.get(package) for _, package, _ in self.pins()}
        for rel, mod, _ in self.imports():
            if mod in self.HOST:
                self.assertTrue(rel.startswith(self.HOST[mod][1]), f"{rel} imports {mod}, which only {self.HOST[mod][0]}")
            else:
                self.assertIn(mod, provided, f"{rel} imports {mod}: pin it with its hashes in shared/requirements.txt")

    def test_every_pinned_package_is_still_imported(self):
        used = {mod for _, mod, _ in self.imports()}
        pinned = {package for _, package, _ in self.pins()}
        for path, package, _ in self.pins():
            if package in self.DEPENDENCIES:
                self.assertIn(self.DEPENDENCIES[package], pinned, f"{path}: {package} stays only while its parent is pinned")
            else:
                self.assertIn(self.MODULES.get(package), used, f"{path}: nothing imports {package} any more, so drop it")

    def test_programs_start_with_what_their_platform_installs(self):
        # Only requirements.txt installs for the programs, since the test tools file may fail without stopping the install
        on = {"linux": set(), "win32": set()}
        for path, package, platform in self.pins():
            if path == self.FILES[0]:
                for p in on:
                    if platform in (None, p):
                        on[p].add(self.MODULES.get(package))
        for rel, mod, top in self.imports():
            if not top or mod in self.HOST:
                continue
            platforms = []
            if rel.startswith("linux/bin/") or (rel.startswith("shared/suite/") and rel not in self.WINDOWS_ONLY):
                platforms.append("linux")
            if rel.startswith("windows/") or (rel.startswith("shared/suite/") and "/tests/" not in rel):
                platforms.append("win32")
            for platform in platforms:
                self.assertIn(mod, on[platform], f"{rel} imports {mod} at the top, which {platform} doesn't install")

    def test_the_hook_and_ci_run_these_tests(self):
        hook = (self.ROOT / ".githooks/pre-commit").read_text(encoding="utf-8")
        self.assertLess(hook.index("unset $(git rev-parse --local-env-vars)"), hook.index("tools/bare_tests.py"))
        self.assertIn('"discover", "-s", "shared/suite/tests"', (self.ROOT / "tools/bare_tests.py").read_text(encoding="utf-8"))
        ci = (self.ROOT / ".github/workflows/tests.yml").read_text(encoding="utf-8")
        self.assertIn("unittest discover", ci)
        self.assertIn("--require-hashes -r shared/requirements.txt", ci)


# A new PC, where a game may start before its saves came from the share
class FirstPlay(unittest.TestCase):
    def setUp(self):
        import save_sync
        import steam_input_check

        self.ss = save_sync
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.remote = self.tmp / "share/Saves"
        self.events = self.tmp / "events.jsonl"
        sets = [("retroarch", self.tmp / "ra", ["*.srm"], []), ("melonds", self.tmp / "ds", ["*.sav"], [])]
        paths = {
            "SHARE": "",
            "ON": "on",
            "SYNC": "sync",
            "PLAYING": "playing",
            "LOCK": "lock",
            "WAITING": "waiting",
            "LOG": "log",
            "BACKUPS": "backups",
        }
        paths |= {"LAST_GAME": "last", "FETCH_REQUEST": "fetch", "PLAY_ANYWAY": "anyway"}
        patches = [mock.patch.object(save_sync, k, self.tmp / v) for k, v in paths.items()]
        patches += [
            mock.patch.object(save_sync, "REMOTE", self.remote),
            mock.patch.object(save_sync, "_deadline", None),
            mock.patch.object(save_sync, "_yields", False),
            mock.patch.object(save_sync, "HAND_OFF_WAIT", 0.3),
            mock.patch.object(save_sync, "own_unit", return_value=True),
            mock.patch.object(save_sync, "save_sets", return_value=sets),
            mock.patch.object(save_sync, "steam_users", return_value={}),
            mock.patch.object(save_sync, "steam_account", return_value="100"),
            mock.patch.object(save_sync, "convert_cards"),
            mock.patch.object(save_sync, "gather_retroarch_saves"),
            mock.patch.object(save_sync, "emulator_running", return_value=False),
            mock.patch.object(save_sync.subprocess, "run"),
            mock.patch.object(save_sync.share_priority, "Job", return_value=contextlib.nullcontext()),
            mock.patch.object(steam_input_check, "EVENTS", self.events),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.reach = mock.patch.object(save_sync, "reachable", return_value=True).start()
        self.addCleanup(mock.patch.stopall)
        (self.tmp / "on").touch()
        touch(self.remote / "100/melonds/Kart.sav", "shared")

    def titles(self):
        return [json.loads(line)["title"] for line in self.events.read_text().splitlines()] if self.events.exists() else []

    def play(self):
        return self.ss.before_game(os.getpid(), ["melonds"], "Kart.nds")

    def test_a_first_game_gets_its_saves_before_it_starts(self):
        self.assertNotIn("hold", self.play())
        self.assertEqual((self.tmp / "ds/Kart.sav").read_text(), "shared")
        self.assertTrue((self.tmp / "playing").exists())
        self.assertFalse((self.tmp / "waiting").exists())
        self.assertEqual(self.titles(), [])

    def test_a_first_game_is_held_when_its_saves_come_too_late(self):
        with mock.patch.object(self.ss, "GAME_DEADLINE", -1):
            self.assertTrue(self.play()["hold"])
        self.assertFalse((self.tmp / "playing").exists())
        self.assertEqual(self.titles(), ["Getting your saves for Kart"])
        self.ss.own_unit.assert_called_once_with("fetch", "melonds", "Kart")
        self.ss.fetch(["melonds"], "Kart")
        self.assertEqual((self.tmp / "ds/Kart.sav").read_text(), "shared")
        self.assertEqual(self.titles()[-1], "Your saves for Kart are here")
        # Checked once in full, a later game that runs out of time starts as before
        with mock.patch.object(self.ss, "GAME_DEADLINE", -1):
            self.assertNotIn("hold", self.play())

    def test_one_large_save_does_not_start_a_first_game_late(self):
        import threading

        go = threading.Event()
        with (
            mock.patch.object(self.ss, "GAME_DEADLINE", -0.7),
            mock.patch.object(self.ss, "run_locked", side_effect=lambda **kw: go.wait(20)),
        ):
            self.ss.write_owner("100")
            started = time.monotonic()
            self.assertTrue(self.play()["hold"])
            self.assertLess(time.monotonic() - started, 10)
        go.set()

    def test_a_first_game_without_the_share_starts_only_when_chosen(self):
        self.reach.return_value = False
        self.assertTrue(self.play()["hold"])
        self.assertTrue(json.loads(self.events.read_text())["play_anyway"])
        self.ss.own_unit.assert_not_called()
        self.ss.allow_play()
        self.assertNotIn("hold", self.play())
        old = time.time() - self.ss.PLAY_ANYWAY_SECONDS - 5
        os.utime(self.tmp / "anyway", (old, old))
        self.assertTrue(self.play()["hold"])

    def test_a_pc_that_synced_before_the_list_was_kept_is_never_held(self):
        self.ss.write_owner("100")
        self.ss.write_json(self.ss.account_dir("100") / "state.json", {"last_sync": 1.0})
        self.reach.return_value = False
        self.assertNotIn("hold", self.play())

    def test_a_full_sync_steps_aside_for_a_waiting_game_and_goes_on_later(self):
        self.ss.write_json(self.tmp / "waiting", {"pid": os.getppid(), "since": time.time()})
        with mock.patch.object(self.ss, "pid_alive", return_value=True):
            self.assertTrue(self.ss.background()["late"])
        self.assertFalse((self.tmp / "lock").exists())
        self.assertFalse(self.ss.status()["first_done"])
        # A game that went away without its turn holds nothing back
        with mock.patch.object(self.ss, "pid_alive", return_value=False):
            self.assertEqual(self.ss.background()["pulled"], ["melonds/Kart.sav"])
        self.assertTrue(self.ss.status()["first_done"])

    @unittest.skipUnless(sys.platform == "win32", "play.py loads on Windows only")
    def test_the_windows_launcher_does_not_start_a_held_game(self):
        import play

        session = mock.Mock()
        with (
            mock.patch.object(self.ss, "before_game", return_value={"hold": True, "late": True}) as before,
            mock.patch.object(play.screens, "screens", side_effect=AssertionError("went on to start the game")),
        ):
            self.assertEqual(play.play("melonDS.exe", ["Kart.nds"], session, [], [], None, None), 1)
        before.assert_called_once()

    def test_the_command_tells_the_launcher_to_stop(self):
        with mock.patch.object(self.ss, "before_game", return_value={"hold": True}), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.ss.main(["before-game", "1", "melonds", "Kart.nds"]), self.ss.HOLD_EXIT)
        for name in ("htpc-emu", "htpc-couch.sh"):
            self.assertIn(f"[ $? = {self.ss.HOLD_EXIT} ]", (Path(__file__).resolve().parents[3] / "linux/bin" / name).read_text())


class AfterGameHandOff(unittest.TestCase):
    def setUp(self):
        import save_sync

        self.ss = save_sync
        self.tmp = Path(tempfile.mkdtemp())
        self.patches = [
            mock.patch.object(save_sync, "ON", self.tmp / "on"),
            mock.patch.object(save_sync, "PLAYING", self.tmp / "playing"),
            mock.patch.object(save_sync, "AFTER_GAME_REQUEST", self.tmp / "request"),
            mock.patch.object(save_sync, "WAITING", self.tmp / "waiting"),
            mock.patch.object(save_sync, "SYNC", self.tmp / "sync"),
            mock.patch.object(save_sync, "_yields", False),
        ]
        for p in self.patches:
            p.start()
        (self.tmp / "on").write_text("")

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_without_a_tray_the_request_is_taken_back(self):
        self.assertFalse(self.ss.hand_off_after_game(wait=0.5))
        self.assertFalse((self.tmp / "request").exists())

    def test_the_tray_takes_it(self):
        import threading

        taken = []

        def tray():
            while not (self.tmp / "request").exists():
                time.sleep(0.05)
            time.sleep(0.1)
            taken.append(json.loads((self.tmp / "request").read_text()))
            (self.tmp / "request").unlink()

        threading.Thread(target=tray, daemon=True).start()
        self.assertTrue(self.ss.hand_off_after_game(("melonds",), wait=5))
        self.assertEqual(taken[0]["only"], ["melonds"])

    def test_off_needs_nothing(self):
        (self.tmp / "on").unlink()
        self.assertTrue(self.ss.hand_off_after_game(wait=0.5))
        self.assertFalse((self.tmp / "request").exists())

    def test_hand_off_command_ends_when_the_tray_takes_it(self):
        with (
            mock.patch.object(self.ss, "hand_off_after_game", return_value=True) as hand,
            mock.patch.object(self.ss, "after_game") as here,
            mock.patch.object(self.ss.subprocess, "run") as run,
        ):
            self.assertEqual(self.ss.main(["hand-off", "retroarch"]), 0)
        hand.assert_called_once_with(["retroarch"])
        here.assert_not_called()
        run.assert_not_called()

    # Steam's launcher keeps a game playing while anything it started runs, so without a tray the sync leaves its tree
    def test_hand_off_command_runs_as_its_own_unit_without_a_tray(self):
        done = subprocess.CompletedProcess([], 0)
        with (
            mock.patch.object(self.ss, "hand_off_after_game", return_value=False),
            mock.patch.object(self.ss, "WINDOWS", False),
            mock.patch.object(self.ss.shutil, "which", return_value="/usr/bin/systemd-run"),
            mock.patch.object(self.ss, "after_game") as here,
            mock.patch.object(self.ss.subprocess, "run", return_value=done) as run,
        ):
            self.assertEqual(self.ss.main(["hand-off", "dolphin-gc,dolphin-wii"]), 0)
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[:4], ["systemd-run", "--user", "--collect", "--quiet"])
        self.assertEqual(cmd[-2:], ["after-game", "dolphin-gc,dolphin-wii"])
        here.assert_not_called()

    def test_before_game_command_takes_the_emulators_save_sets(self):
        with mock.patch.object(self.ss, "before_game", return_value=None) as before:
            self.assertEqual(self.ss.main(["before-game", "123", "retroarch"]), 0)
            self.assertEqual(self.ss.main(["before-game", "123", ""]), 0)
            self.assertEqual(self.ss.main(["before-game", "123", "azahar", "/home/x/Emulation/roms/n3ds/Pokemon X.3ds"]), 0)
        self.assertEqual(
            before.call_args_list,
            [
                mock.call(123, ["retroarch"], None),
                mock.call(123, None, None),
                mock.call(123, ["azahar"], "/home/x/Emulation/roms/n3ds/Pokemon X.3ds"),
            ],
        )

    def test_a_sync_skipped_for_a_held_lock_is_logged(self):
        with mock.patch.object(self.ss, "locked", return_value=False), mock.patch.object(self.ss, "log") as log:
            self.assertIsNone(self.ss.run_locked(wait=60, timeout=15, only=["azahar"]))
            self.assertIsNone(self.ss.run_locked(wait=0, timeout=30))
        log.assert_called_once_with("another sync held the lock for 60s, so this azahar sync was skipped")

    def test_a_force_closed_game_is_synced_once_its_emulator_is_gone(self):
        with mock.patch.object(self.ss, "run_locked", return_value=None), mock.patch.object(self.ss, "_deadline", None):
            self.ss.before_game(4242, ["azahar"])
        with mock.patch.object(self.ss, "pid_alive", return_value=True):
            self.assertIsNone(self.ss.ended_game())
        with mock.patch.object(self.ss, "pid_alive", return_value=False), mock.patch.object(self.ss, "emulator_running", return_value=True):
            self.assertIsNone(self.ss.ended_game())
        with mock.patch.object(self.ss, "pid_alive", return_value=False), mock.patch.object(self.ss, "emulator_running", return_value=False):
            self.assertEqual(self.ss.ended_game(), ["azahar"])
            self.assertIsNone(self.ss.ended_game())
        self.assertFalse((self.tmp / "playing").exists())

    def test_hand_off_command_syncs_here_when_no_unit_can_start(self):
        with (
            mock.patch.object(self.ss, "hand_off_after_game", return_value=False),
            mock.patch.object(self.ss.shutil, "which", return_value=None),
            mock.patch.object(self.ss, "after_game", return_value=None) as here,
        ):
            self.assertEqual(self.ss.main(["hand-off"]), 0)
        here.assert_called_once_with(None)


def read_state(path):
    import json

    return json.loads(path.read_text())


# Every process here is made up, and closing or starting one is mocked, so no real program is touched
class Restarts(unittest.TestCase):
    TV = "/home/u/.local/bin/couch-tv.sh"

    def tv_table(self, steam=True):
        P = restart.Proc
        table = {
            1: P(1, 0, "systemd"),
            50: P(50, 1, "flatpak-portal"),
            100: P(100, 1, "steam" if steam else "plasmashell"),
            200: P(200, 100, "reaper", ["/steam/reaper", "SteamLaunch", "AppId=2499359185", "--", self.TV])
            if steam
            else P(200, 100, "tvstarter", ["/usr/bin/tvstarter"]),
            300: P(300, 200, "systemd-inhibit", ["systemd-inhibit", "--what=idle:sleep", self.TV]),
            301: P(301, 300, "bash", ["bash", self.TV]),
            400: P(400, 301, "bwrap", ["bwrap", "--args", "81", "--", "browser", "--fullscreen"]),
            401: P(401, 400, "bwrap", ["bwrap"]),
            402: P(402, 401, "browser", ["/app/browser/browser", "--fullscreen"]),
            500: P(500, 301, "bwrap", ["bwrap", "--args", "78", "--", "mapper", "--tray"]),
            501: P(501, 500, "mapper", ["mapper", "--tray"]),
            600: P(600, 50, "bwrap", ["bwrap", "--args", "79", "--", "/app/bin/zypak-helper"]),
            # Someone's own Browser window, started from the desktop
            700: P(700, 1, "bwrap", ["bwrap", "--args", "70", "--", "browser", "--incognito"]),
            701: P(701, 700, "browser", ["/app/browser/browser"]),
        }
        instances = [
            (400, "org.example.Browser", True),
            (500, "org.example.Mapper", True),
            (600, "org.example.Browser", True),
            (700, "org.example.Browser", True),
        ]
        return table, instances

    def setUp(self):
        patches = [
            mock.patch.object(restart, "LAUNCHERS", Path("/home/u/.local/bin")),
            mock.patch.object(restart, "environ", side_effect=lambda pid: {"FROM": str(pid)}),
            mock.patch.object(restart, "cwd", return_value="/home/u"),
            mock.patch.object(restart.os.path, "realpath", side_effect=lambda p: p),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_a_steam_started_tv_starts_again_through_steam(self):
        table, instances = self.tv_table()
        found = restart.find_linux(restart.Target("tv", script=self.TV), table, instances)
        self.assertEqual(len(found), 1)
        r = found[0]
        self.assertEqual((r.root, r.game), (200, (2499359185 << 32) | 0x02000000))
        # Browser and Mapper close, never Browser's helper sandbox or someone's other Browser window
        self.assertEqual(sorted(r.close), [402, 501])

    def test_a_browser_update_restarts_the_tv_and_other_browser_windows_their_own_way(self):
        table, instances = self.tv_table()
        found = restart.find_linux(restart.Target("Browser", flatpak="org.example.Browser"), table, instances)
        by_root = {r.root: r for r in found}
        self.assertEqual(sorted(by_root), [200, 700])
        self.assertTrue(by_root[200].game)
        own = by_root[700]
        self.assertEqual(own.argv, ["flatpak", "run", "--installation=htpc-suite", "--command=browser", "org.example.Browser", "--incognito"])
        self.assertEqual((own.close, own.env), ([701], {"FROM": "1"}))

    def test_a_browser_the_owner_runs_is_never_restarted(self):
        table, instances = self.tv_table()
        instances = [(pid, app, pid != 700) for pid, app, _ in instances]
        found = restart.find_linux(restart.Target("Browser", flatpak="org.example.Browser"), table, instances)
        self.assertEqual([r.root for r in found], [200])

    @unittest.skipIf(sys.platform == "win32", "reads Linux flatpak instances")
    def test_flatpak_instances_tell_the_suites_copies_apart(self):
        tmp = Path(tempfile.mkdtemp())
        touch(tmp / ".flatpak/11/info", "[Instance]\napp-path=/var/lib/htpc-suite/flatpak/app/org.example.Browser/x/files\n")
        touch(tmp / ".flatpak/22/info", "[Instance]\napp-path=/home/u/.local/share/flatpak/app/org.example.Browser/x/files\n")
        ps = "11\t400\torg.example.Browser\n22\t700\torg.example.Browser\n"
        with (
            mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(tmp)}),
            mock.patch.object(restart.subprocess, "run", return_value=mock.Mock(stdout=ps)),
        ):
            self.assertEqual(restart.flatpak_instances(), [(400, "org.example.Browser", True), (700, "org.example.Browser", False)])

    @unittest.skipIf(sys.platform == "win32", "reads Linux process trees")
    def test_a_desktop_started_tv_runs_its_launcher_again_above_the_wrapper(self):
        table, instances = self.tv_table(steam=False)
        (r,) = restart.find_linux(restart.Target("tv", script=self.TV), table, instances)
        self.assertEqual((r.root, r.game, r.argv), (300, 0, [self.TV]))
        # The environment of what started systemd-inhibit, so the launcher wraps itself again
        self.assertEqual(r.env, {"FROM": "200"})

    def test_steam_game_ids(self):
        self.assertEqual(restart.game_id(2499359185), (2499359185 << 32) | 0x02000000)
        self.assertEqual(restart.game_id(570), 570)

    @mock.patch.dict(restart.WINDOWS_LAUNCHERS, {"couch-tv.exe": "browser.exe"})
    def test_windows_programs_start_again_through_steam_or_their_launcher(self):
        P = restart.Proc
        table = {
            10: P(10, 1, "explorer.exe"),
            20: P(20, 10, "steam.exe"),
            30: P(30, 20, "couch-tv.exe", command='"C:\\k\\couch-tv.exe"', path="C:\\k\\couch-tv.exe"),
            40: P(40, 30, "browser.exe", command="browser.exe --fullscreen"),
            41: P(41, 40, "browser.exe", command="browser.exe --type=renderer"),
            50: P(50, 10, "couch-tv.exe", command='"C:\\k\\couch-tv.exe"', path="C:\\k\\couch-tv.exe"),
            60: P(60, 50, "browser.exe", command="browser.exe --fullscreen"),
        }
        found = restart.find_windows(restart.Target("Browser", exes=("browser.exe",)), table, appid=2499359185)
        by_root = {r.root: r for r in found}
        self.assertEqual(sorted(by_root), [30, 50])
        self.assertEqual(by_root[30].game, (2499359185 << 32) | 0x02000000)
        self.assertEqual((by_root[50].game, by_root[50].command, by_root[50].cwd), (0, '"C:\\k\\couch-tv.exe"', "C:\\k"))

    # The launcher has no window, so an update that asked it to close left the tv open (BUG-32)
    @mock.patch.dict(restart.WINDOWS_LAUNCHERS, {"couch-tv.exe": "browser.exe"})
    def test_the_windows_tv_closes_through_its_browser_window(self):
        P = restart.Proc
        table = {
            10: P(10, 2, "explorer.exe"),
            30: P(30, 10, "couch-tv.exe", command="tv", path="C:\\k\\couch-tv.exe"),
            35: P(35, 30, "powershell.exe", command="powershell"),
            40: P(40, 35, "browser.exe", command="browser.exe --fullscreen"),
            41: P(41, 40, "browser.exe", command="browser.exe --type=renderer"),
            45: P(45, 35, "mapper.exe", command="mapper"),
            # Someone's own Browser window stays open
            60: P(60, 10, "browser.exe", command="browser.exe"),
        }
        (r,) = restart.find_windows(restart.Target("tv", exes=("couch-tv.exe",)), table)
        self.assertEqual((r.root, r.close), (30, [40]))

    def test_windows_close_goes_to_the_window_and_taskkill_is_only_for_programs_without_one(self):
        r = restart.Running("tv", 1, [2])
        for has_window, calls in ((True, 0), (False, 1)):
            with (
                mock.patch.object(restart, "WINDOWS", True),
                mock.patch.object(restart, "NO_WINDOW", {}),
                mock.patch.object(restart, "close_windows", return_value=has_window) as windows,
                mock.patch.object(restart.subprocess, "run") as run,
                mock.patch.object(restart, "alive", return_value=False),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(restart.close([r], wait=0), [r])
            windows.assert_called_once_with(2)
            self.assertEqual(run.call_count, calls)

    def order(self, windows, closes=True):
        steps = []
        r = restart.Running("tv", 1, [2])
        with (
            mock.patch.object(restart, "WINDOWS", windows),
            mock.patch.object(restart, "find", return_value=[r]),
            mock.patch.object(restart, "close", side_effect=lambda f: steps.append("close") or (f if closes else [])),
            mock.patch.object(restart, "start", side_effect=lambda r: steps.append("start")),
        ):
            with restart.restarting([TV_TARGET]):
                steps.append("update")
        return steps

    def test_linux_updates_before_closing_and_windows_closes_first(self):
        self.assertEqual(self.order(False), ["update", "close", "start"])
        self.assertEqual(self.order(True), ["close", "update", "start"])

    def test_a_program_that_wont_close_is_not_started_twice(self):
        self.assertEqual(self.order(False, closes=False), ["update", "close"])

    def test_nothing_is_looked_up_without_targets(self):
        with mock.patch.object(restart, "find") as find:
            with restart.restarting([None]):
                pass
        find.assert_not_called()

    def test_a_program_that_stays_open_is_left_running(self):
        r = restart.Running("tv", 1, [2])
        with (
            mock.patch.object(restart, "WINDOWS", False),
            mock.patch.object(restart.os, "kill") as kill,
            mock.patch.object(restart, "alive", return_value=True),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(restart.close([r], wait=0), [])
        kill.assert_called_once_with(2, restart.signal.SIGTERM)


class UpdateRestarts(unittest.TestCase):
    setUp, tearDown = Updates.setUp, Updates.tearDown

    @unittest.skipIf(sys.platform == "win32", "Linux restarts Flatpaks, Windows restarts programs by exe")
    def test_updates_restart_the_programs_they_change(self):
        core = self.core
        tv, retroarch = add_tv(core), core.BY_KEY["retroarch"]
        self.assertEqual(core.restart_targets(retroarch, True, set()), [restart.Target("RetroArch", flatpak="org.libretro.RetroArch")])
        self.assertEqual(
            core.restart_targets(tv, False, {"org.example.Browser"}), [restart.Target("org.example.Browser", flatpak="org.example.Browser")]
        )
        self.assertEqual(core.restart_targets(tv, True, set()), [])

    def test_the_tv_restarts_only_when_its_files_change(self):
        core = self.core
        tmp = Path(tempfile.mkdtemp())
        tv = add_tv(core)
        name, rel, _ = tv.spec.files[0]
        touch(tmp / "files" / tv.key / name, "new")
        targets = []
        with (
            mock.patch.object(core, "FILES", tmp / "files"),
            mock.patch.object(core, "HOME", tmp),
            mock.patch.object(core, "OWNED", tmp / "owned"),
            mock.patch.object(core, "AVAILABLE", [tv]),
            mock.patch.object(core, "SCRIPTS", [tv]),
            mock.patch.object(core.restart, "restarting", side_effect=lambda t: targets.append(t) or contextlib.nullcontext()),
        ):
            touch(core.dest_path(rel), "old")
            touch(tmp / "owned", f"{core.dest_path(rel)}\n")
            core.refresh_user_files()
            core.refresh_user_files()
        self.assertEqual(targets, [[TV_TARGET], []])

    # On 20 November 2026 an unchanged tv stayed open, as it should, and the refresh then failed replacing its files
    def test_an_unchanged_open_tv_is_not_replaced(self):
        core = self.core
        tmp = Path(tempfile.mkdtemp())
        tv = add_tv(core)
        name, rel, _ = tv.spec.files[0]
        touch(tmp / "files" / tv.key / name, "same")
        with (
            mock.patch.object(core, "FILES", tmp / "files"),
            mock.patch.object(core, "HOME", tmp),
            mock.patch.object(core, "OWNED", tmp / "owned"),
            mock.patch.object(core, "AVAILABLE", [tv]),
            mock.patch.object(core, "SCRIPTS", [tv]),
            mock.patch.object(core, "_remove") as remove,
            mock.patch.object(core.restart, "restarting", side_effect=lambda t: contextlib.nullcontext()),
        ):
            touch(core.dest_path(rel), "same")
            touch(tmp / "owned", f"{core.dest_path(rel)}\n")
            core.refresh_user_files()
        remove.assert_not_called()


class AddOns(unittest.TestCase):
    setUp, tearDown = Updates.setUp, Updates.tearDown

    ADD_ON = """
import add_ons


class Tv(add_ons.AddOn):
    key, name, parts = "tv", "Couch TV", ("couch-tv",)
    error_title, error_steps = "Couch TV couldn't start", ("Try again.",)

    def register(self, core):
        spec = core.Spec("user-files", files=(("tv.sh", ".local/bin/tv.sh", 0o755),))
        core.add_part(core.Component("couch-tv", "Couch TV", "", "Media", spec, spec))

    def behind(self):
        return "v2"


ADD_ON = Tv()
"""

    # A part that became an add-on moves over on an update, only where it was installed, and never over a newer copy
    @unittest.skipIf(sys.platform == "win32", "runs the Linux installer's function")
    def test_the_installer_moves_a_part_that_became_an_add_on(self):
        script = (HERE.parents[1] / "linux/install.sh").read_text(encoding="utf-8")
        function = script[script.index("stage_add_ons() {") :]
        function = function[: function.index("\n}\n") + 3]
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            for name in ("had", "never", "newer"):
                touch(tmp / "shared/moved-add-ons" / name / "stage.sh", f'echo moved >> "$FILES/{name}-staged"\n')
            for name in ("had", "newer"):
                touch(tmp / "files" / name / "part.sh", "")
            touch(tmp / "share/add-ons/newer/stage.sh", 'echo own >> "$FILES/newer-staged"\n')
            run = f'set -euo pipefail; warn() {{ echo "$*"; }}; shared={tmp}/shared SHARE={tmp}/share FILES={tmp}/files\n{function}\nstage_add_ons; stage_add_ons'
            out = subprocess.run(["bash", "-c", run], capture_output=True, text=True)
            self.assertEqual((out.returncode, out.stdout + out.stderr), (0, ""))
            self.assertEqual(sorted(p.name for p in (tmp / "share/add-ons").iterdir()), ["had", "newer"])
            self.assertEqual((tmp / "files/had-staged").read_text(), "moved\nmoved\n")
            self.assertEqual((tmp / "files/newer-staged").read_text(), "own\nown\n")

    def load(self, **scripts):
        tmp = Path(tempfile.mkdtemp())
        for name, text in scripts.items():
            touch(tmp / name / "add_on.py", text)
        err = io.StringIO()
        with mock.patch.object(self.core.add_ons, "FOLDER", tmp), contextlib.redirect_stderr(err):
            self.core.add_ons.load(self.core)
        self.addCleanup(self.core.add_ons.ADD_ONS.clear)
        return err.getvalue()

    def test_an_add_on_adds_its_part_everywhere_parts_are_listed(self):
        core = self.core
        self.assertEqual(self.load(tv=self.ADD_ON), "")
        part = core.BY_KEY["couch-tv"]
        self.assertIn(part, core.AVAILABLE)
        self.assertIn(part, core.SCRIPTS)
        self.assertIn("Media", core.GROUPS)
        self.assertEqual(core.add_ons_behind(), ({"tv": "Couch TV (v2)"}, []))

    def test_a_broken_add_on_is_left_out_and_never_stops_the_suite(self):
        err = self.load(broken="raise RuntimeError('boom')", tv=self.ADD_ON)
        self.assertEqual(err, "Couldn't load the add-on broken: boom\n")
        self.assertIn("couch-tv", self.core.BY_KEY)

    def test_a_failed_update_check_is_reported_and_the_rest_still_counts(self):
        self.load(tv=self.ADD_ON)
        offline = mock.Mock(key="x", behind=mock.Mock(side_effect=self.core.SuiteError("offline")))
        offline.name = "Other"
        self.core.add_ons.ADD_ONS.insert(0, offline)
        self.assertEqual(self.core.add_ons_behind(), ({"tv": "Couch TV (v2)"}, ["Couldn't check for Other updates: offline"]))

    def test_an_add_ons_errors_become_banners_with_its_steps(self):
        import steam_input_check

        self.load(tv=self.ADD_ON)
        add_on = self.core.add_ons.ADD_ONS[0]
        add_on.error_log = Path(tempfile.mkdtemp()) / "errors.jsonl"
        add_on.error_log.write_text('{"time": 5, "detail": "No browser."}\n')
        (event,), pos = steam_input_check.add_on_events(add_on, 0)
        self.assertEqual((event["title"], event["detail"], event["steps"]), ("Couch TV couldn't start", "No browser.", ["Try again."]))
        self.assertEqual(steam_input_check.add_on_events(add_on, pos)[0], [])

    # An entry a removed add-on left in this PC's list asks for a value nobody has, and must not stop every other shortcut
    def test_a_shortcut_whose_add_on_is_gone_is_skipped(self):
        self.assertIsNone(steam_games.fill('"{tv_data}/tv.exe"', {"home": "/h"}))


def load_elevator():
    spec = importlib.util.spec_from_file_location("elevator", HERE.parent.parent / "linux/suite/htpc-suite-elevator.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# The elevator runs as root on a real system; here it runs as this user against a stub helper
@unittest.skipIf(sys.platform == "win32", "the elevator is Linux only")
class Elevator(unittest.TestCase):
    def setUp(self):
        import socket

        self.socket = socket
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.helper = self.tmp / "helper"
        self.helper.write_text('#!/bin/sh\necho "args $*"\ncat\n[ "$1" = fail ] && { echo broke >&2; exit 3; }\nexit 0\n')
        self.helper.chmod(0o755)
        self.elevator = load_elevator()
        self.elevator.HELPER = str(self.helper)

    def ask(self, request, uid=None):
        a, b = self.socket.socketpair()
        with a, b:
            a.sendall((json.dumps(request) + "\n").encode())
            self.elevator.handle(b, os.getuid() if uid is None else uid)
            b.close()
            data = b""
            while True:
                chunk = a.recv(65536)
                if not chunk:
                    break
                data += chunk
        return json.loads(data)

    def test_runs_the_helper_with_its_input(self):
        reply = self.ask({"args": ["enable", "rom-share"], "stdin": "server\n"})
        self.assertEqual((reply["rc"], reply["stdout"]), (0, "args enable rom-share\nserver\n"))
        reply = self.ask({"args": ["fail"]})
        self.assertEqual((reply["rc"], reply["stderr"]), (3, "broke\n"))

    def test_only_the_user_who_started_it_and_never_serve(self):
        self.assertEqual(self.ask({"args": ["enable", "x"]}, uid=os.getuid() + 1)["rc"], 126)
        self.assertEqual(self.ask({"args": ["serve"]})["rc"], 2)
        self.assertEqual(self.ask({"args": []})["rc"], 2)


@unittest.skipIf(sys.platform == "win32", "the elevator is Linux only")
class ElevatorClient(unittest.TestCase):
    setUp, tearDown = Updates.setUp, Updates.tearDown

    def serve(self, path, helper):
        import socket
        import threading

        elevator = load_elevator()
        elevator.HELPER = str(helper)
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(path))
        server.listen(4)
        self.addCleanup(server.close)

        def loop():
            while True:
                try:
                    conn, _ = server.accept()
                except OSError:
                    return
                with conn:
                    elevator.handle(conn, os.getuid())

        threading.Thread(target=loop, daemon=True).start()

    def fake_starter(self, path, helper, said="ready\n", code=0):
        real = subprocess.Popen

        def popen(cmd, **kw):
            # The elevator in this process runs its stub helper through the same Popen
            if cmd[0] not in ("pkexec", "env"):
                return real(cmd, **kw)
            self.started.append(cmd)
            if said.endswith("ready\n"):
                self.serve(path, helper)
            starter = mock.Mock()
            starter.stdout = io.StringIO(said)
            starter.wait.return_value = code
            return starter

        return popen

    def setup_paths(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        helper = tmp / "helper"
        helper.write_text('#!/bin/sh\necho "args $*"\n')
        helper.chmod(0o755)
        self.started = []
        patcher = mock.patch.object(self.core, "ASKPASS", tmp / "askpass")
        patcher.start()
        self.addCleanup(patcher.stop)
        return tmp, tmp / "elevator.sock", helper

    def test_the_controller_password_window_asks_when_it_is_installed(self):
        core = self.core
        tmp, sock, helper = self.setup_paths()
        (tmp / "askpass").touch()
        with (
            mock.patch.object(core, "ELEVATOR", str(sock)),
            mock.patch.object(core, "ELEVATOR_LOCK", tmp / "lock"),
            mock.patch.object(core.subprocess, "Popen", side_effect=self.fake_starter(sock, helper)),
        ):
            core.through_elevator(["enable", "usb-wake"])
        ((env, ask, note, *rest),) = self.started
        self.assertEqual((env, ask, rest), ("env", f"SUDO_ASKPASS={tmp / 'askpass'}", ["sudo", "-A", core.HELPER, "serve"]))
        self.assertTrue(note.startswith("HTPC_SUITE_ASKPASS_NOTE="))

    # The answers sudo's password window notes in each round, and how many rounds follow
    def test_three_wrong_passwords_ask_again_and_a_cancel_stops(self):
        core = self.core
        for rounds in (
            [["answered"] * 3, ["answered"] * 3, ["canceled"]],
            [["answered", "canceled"]],
            [["answered"]],
            [[]],
        ):
            tmp, sock, helper = self.setup_paths()
            (tmp / "askpass").touch()
            left = list(rounds)

            def start(cmd, **kw):
                with open(cmd[2].split("=", 1)[1], "a") as f:
                    f.writelines(a + "\n" for a in left.pop(0))
                return mock.Mock(stdout=io.StringIO(""), wait=mock.Mock(return_value=1))

            with (
                self.subTest(rounds=rounds),
                mock.patch.object(core, "ELEVATOR", str(sock)),
                mock.patch.object(core, "ELEVATOR_LOCK", tmp / "lock"),
                mock.patch.object(core.subprocess, "Popen", side_effect=start),
            ):
                with self.assertRaises(core.SuiteError):
                    core.through_elevator(["enable", "usb-wake"])
                self.assertEqual(left, [])

    def test_one_password_covers_every_action(self):
        core = self.core
        tmp, sock, helper = self.setup_paths()
        with (
            mock.patch.object(core, "ELEVATOR", str(sock)),
            mock.patch.object(core, "ELEVATOR_LOCK", tmp / "lock"),
            mock.patch.object(core.subprocess, "Popen", side_effect=self.fake_starter(sock, helper)),
        ):
            first = core.through_elevator(["enable", "usb-wake"])
            second = core.through_elevator(["enable", "autologin"])
        self.assertEqual((first.returncode, first.stdout), (0, "args enable usb-wake\n"))
        self.assertEqual(second.stdout, "args enable autologin\n")
        self.assertEqual(self.started, [["pkexec", core.HELPER, "serve"]])

    def test_a_fingerprint_prompt_before_ready_still_starts_it(self):
        core = self.core
        tmp, sock, helper = self.setup_paths()
        said = "Place your right index finger on the fingerprint reader\nVerification timed out\nready\n"
        with (
            mock.patch.object(core, "ELEVATOR", str(sock)),
            mock.patch.object(core, "ELEVATOR_LOCK", tmp / "lock"),
            mock.patch.object(core.subprocess, "Popen", side_effect=self.fake_starter(sock, helper, said=said)),
        ):
            out = core.through_elevator(["enable", "usb-wake"])
        self.assertEqual(out.stdout, "args enable usb-wake\n")

    def test_a_cancelled_prompt_changes_nothing(self):
        core = self.core
        tmp, sock, helper = self.setup_paths()
        with (
            mock.patch.object(core, "ELEVATOR", str(sock)),
            mock.patch.object(core, "ELEVATOR_LOCK", tmp / "lock"),
            mock.patch.object(core.subprocess, "Popen", side_effect=self.fake_starter(sock, helper, said="", code=126)),
        ):
            with self.assertRaises(core.SuiteError):
                core.through_elevator(["enable", "usb-wake"])

    def test_a_helper_from_before_the_elevator_still_works(self):
        core = self.core
        tmp, sock, helper = self.setup_paths()
        with (
            mock.patch.object(core, "ELEVATOR", str(sock)),
            mock.patch.object(core, "ELEVATOR_LOCK", tmp / "lock"),
            mock.patch.object(core.subprocess, "Popen", side_effect=self.fake_starter(sock, helper, said="", code=2)),
            mock.patch.object(core, "run", return_value=mock.Mock(returncode=0)) as run,
        ):
            core.through_elevator(["enable", "usb-wake"], "x")
        run.assert_called_once_with(["pkexec", core.HELPER, "enable", "usb-wake"], input="x")


class Parity(unittest.TestCase):
    def test_every_linux_fix_has_a_windows_match(self):
        missing = sorted(f for f, platforms in PARITY.items() if platforms == {"linux"} and f not in LINUX_ONLY)
        self.assertEqual(missing, [], "Linux fixes with no Windows test. Bring them over or add them to LINUX_ONLY")

    def test_linux_only_entries_are_real(self):
        stale = sorted(f for f in LINUX_ONLY if PARITY.get(f) != {"linux"})
        self.assertEqual(stale, [], "LINUX_ONLY names features that are unmarked or already have a Windows test")
        self.assertTrue(all(LINUX_ONLY.values()), "every LINUX_ONLY entry needs its reason")

    # A part one platform lacks can't slip in without a reason, tagged tests or not
    def test_every_part_is_on_both_platforms_or_says_why(self):
        import suite_core as core

        one_sided = {c.key for c in core.COMPONENTS if bool(c.linux) != bool(c.windows)}
        self.assertEqual(sorted(one_sided - set(ONE_PLATFORM)), [], "parts on one platform only. Port them or add why to ONE_PLATFORM")
        self.assertEqual(sorted(set(ONE_PLATFORM) - one_sided), [], "ONE_PLATFORM names parts that are gone or on both platforms now")
        self.assertTrue(all(ONE_PLATFORM.values()), "every ONE_PLATFORM entry needs its reason")

    # The same for the checkboxes, buttons and lists on a part both platforms have
    def test_every_option_is_on_both_platforms_or_says_why(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import suite_core as core
        import suite_gui

        app = suite_gui.QApplication.instance() or suite_gui.QApplication([])
        shared = [c for c in core.COMPONENTS if c.linux and c.windows]

        def options(windows):
            found = set()
            with mock.patch.object(core, "WINDOWS", windows):
                for c in shared:
                    row = (suite_gui.ProgramRow if c.program else suite_gui.ScriptRow)(c, lambda *a: None)
                    for extra in row.extras:
                        found |= {w.objectName() for w in (extra, *extra.findChildren(suite_gui.QWidget)) if w.objectName().startswith(f"{c.key}-")}
                    row.deleteLater()
            # Qt crashes at exit when the rows outlive it
            app.sendPostedEvents(None, suite_gui.QEvent.Type.DeferredDelete)
            return found

        with mock.patch("virtual_screen.installed", return_value=""), mock.patch("phone_hotspot.ready", return_value=False):
            linux, windows = options(False), options(True)
        self.assertIn("sunshine-virtual-screen", linux & windows)
        one_sided = linux ^ windows
        self.assertEqual(sorted(one_sided - set(ONE_PLATFORM_OPTIONS)), [], "options on one platform only. Add why to ONE_PLATFORM_OPTIONS")
        self.assertEqual(
            sorted(set(ONE_PLATFORM_OPTIONS) - one_sided), [], "ONE_PLATFORM_OPTIONS names options that are gone or on both platforms now"
        )


class VirtualScreen(unittest.TestCase):
    def setUp(self):
        import virtual_screen

        self.vs = virtual_screen
        self.core = virtual_screen.core
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.pins = self.tmp / "release-pins"
        self.pins.write_text(f"sunshine 1-htpc1\nvirtual-screen 26.12.3-htpc1 {hashlib.sha256(b'driver').hexdigest()}\n")
        for target, name, value in (
            (self.core, "RELEASE_PINS", self.pins),
            (self.core, "PHONE_SETTINGS", self.tmp / "settings"),
            (self.vs, "OFF", self.tmp / "settings/no-virtual-screen"),
            (self.vs, "DOWNLOAD", self.tmp / "downloads"),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def windows(self, data=b"driver", helper=None):
        state = {"release": ""}

        def elevate(args):
            state.setdefault("asked", []).append(args)
            if helper:
                raise helper
            state["release"] = "26.12.3-htpc1" if args[0] == "enable" else ""

        def download(url, dest):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)

        for target, name, value in (
            (self.core, "WINDOWS", True),
            (self.core, "elevate", elevate),
            (self.core, "download", download),
            (self.vs, "installed", lambda: state["release"]),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return state

    def test_the_release_is_pinned_with_its_hash(self):
        self.assertRegex((HERE / "release-pins").read_text(encoding="utf-8"), r"(?m)^virtual-screen \S+-htpc\d+ [0-9a-f]{64}$")

    def test_it_is_on_until_someone_turns_it_off(self):
        state = self.windows()
        self.assertTrue(self.vs.wanted())
        self.vs.turn(True)
        self.vs.turn(True)
        self.assertEqual(state["asked"], [["enable", "virtual-screen"]])
        self.vs.turn(False)
        self.assertFalse(self.vs.wanted())
        self.assertEqual(state["asked"][-1], ["disable", "virtual-screen"])
        self.assertFalse((self.tmp / "downloads").exists())

    def test_a_download_that_is_not_the_pinned_one_never_reaches_the_helper(self):
        state = self.windows(data=b"something else")
        with self.assertRaises(self.core.SuiteError):
            self.vs.turn(True)
        self.assertNotIn("asked", state)

    def test_a_refused_prompt_keeps_sunshine(self):
        self.windows(helper=self.core.SuiteError("canceled"))
        with (
            mock.patch.object(self.core, "install_sunshine") as install,
            mock.patch.object(self.core, "setup_sunshine"),
            contextlib.redirect_stdout(io.StringIO()) as said,
        ):
            self.core.SunshineOnly.enable(None, {})
        install.assert_called_once()
        self.assertIn("Sunshine is installed", said.getvalue())

    def test_turned_off_it_is_not_installed_with_sunshine(self):
        state = self.windows()
        touch(self.vs.OFF)
        with mock.patch.object(self.core, "install_sunshine"), mock.patch.object(self.core, "setup_sunshine"):
            self.core.SunshineOnly.enable(None, {})
        self.assertNotIn("asked", state)

    def test_linux_reads_the_same_switch(self):
        script = (HERE.parent.parent / "linux/bin/ds-bottom-screen").read_text(encoding="utf-8")
        self.assertIn("no_virtual=$settings/no-virtual-screen", script)
        self.assertRegex(script, r'virtual_on\(\) \{[^\n]*\n\s+\[ ! -f "\$no_virtual" \]')

    # Without the driver the game starts at once and the pipe is never left open
    def test_a_missing_driver_never_holds_up_a_game(self):
        notes = []
        with mock.patch.object(self.vs, "PIPE", str(self.tmp / "no-pipe")):
            screen = self.vs.Screen(notes.append)
            self.assertFalse(screen.wait())
        self.assertIsNone(screen.pipe)
        self.assertIn("no virtual screen", notes[0])

    @unittest.skipUnless(sys.platform == "win32", "play.py is Windows only")
    def test_the_main_screen_keeps_both_game_screens(self):
        import play

        _, files, _ = play.emulators(r"C:\e\melonDS.exe")
        wanted = play.hybrid(r"C:\e\melonDS.exe", files)[0][2]
        self.assertEqual((wanted["Instance0.Window0", "ScreenSizing"], wanted["Instance0.Window0", "ScreenLayout"]), ("3", "3"))
        self.assertEqual((wanted["Instance0.Window1", "Enabled"], wanted["Instance0.Window1", "ScreenSizing"]), ("true", "5"))
        _, files, _ = play.emulators(r"C:\e\azahar.exe")
        self.assertEqual(play.hybrid(r"C:\e\azahar.exe", files)[0][2], {("Layout", "secondary_display_layout"): "2"})
        # Both screens on the phone change only the second window
        self.assertEqual(play.hybrid(r"C:\e\azahar.exe", files, True)[0][2], {("Layout", "secondary_display_layout"): "5"})
        _, files, _ = play.emulators(r"C:\e\melonDS.exe")
        self.assertEqual(play.hybrid(r"C:\e\melonDS.exe", files, True)[0][2], {**wanted, ("Instance0.Window1", "ScreenSizing"): "0"})

    @unittest.skipUnless(sys.platform == "win32", "play.py is Windows only")
    def test_both_screens_ask_for_an_upright_screen(self):
        import play

        settings = self.tmp / "settings"
        with (
            mock.patch.object(self.core, "PHONE_GAMES", settings / "games"),
            mock.patch.object(self.core, "BOTH_SCREENS", settings / "both-screens"),
            mock.patch.object(self.core, "touch_games", return_value={"kirbymassattack"}),
        ):

            def size(exe, game, alone=True):
                return play.virtual_size(exe, [rf"C:\r\{game}", "-f"], alone)

            self.core.set_phone_game("Pokémon Y.3ds", "bottom")
            self.core.set_phone_game("Miitopia.3ds", "both")
            self.assertEqual(size("azahar.exe", "Miitopia.3ds"), self.vs.TALL)
            self.assertEqual(size("azahar.exe", "Miitopia.3ds", alone=False), self.vs.TALL)
            self.assertEqual(size("melonDS.exe", "Kirby Mass Attack (USA).nds"), self.vs.TALL)
            self.assertEqual(size("melonDS.exe", "Other.nds"), self.vs.SIZE)
            self.assertIsNone(size("melonDS.exe", "Other.nds", alone=False))
            (settings / "both-screens").touch()
            self.assertEqual(size("melonDS.exe", "Other.nds"), self.vs.TALL)
            self.assertEqual(size("azahar.exe", "Pokémon Y.3ds"), self.vs.SIZE)
            self.assertEqual(size("Cemu.exe", "Game.wua"), self.vs.WIDE)
            self.assertEqual(self.vs.WIDE[0] * 9, self.vs.WIDE[1] * 16)
            self.assertIsNone(size("Cemu.exe", "Game.wua", alone=False))

    @unittest.skipUnless(sys.platform == "win32", "play.py is Windows only")
    def test_both_screens_go_on_the_virtual_screen_beside_a_second_one(self):
        import play

        main, second, tall = (0, 0, 1920, 1080), (1920, 0, 1280, 800), (3200, 0, 768, 1024)
        proc, session = mock.Mock(pid=7, _handle=0), mock.Mock()
        proc.wait.return_value = 0
        virtual = mock.Mock(size=self.vs.TALL)
        virtual.name = "DISPLAY9"
        with (
            mock.patch.object(play, "missing_game", return_value=None),
            mock.patch.object(play, "sync_saves"),
            mock.patch.object(play, "after_game"),
            mock.patch.object(play, "unsplit"),
            mock.patch.object(play, "phone_on", return_value=True),
            mock.patch.object(play, "split") as split,
            mock.patch.object(play, "phone_stream", __name__="phone_stream") as stream,
            mock.patch.object(play.virtual_screen, "start", return_value=virtual),
            mock.patch.object(play.laptop_panel, "free", return_value=True),
            mock.patch.object(play.laptop_panel, "show") as panel,
            mock.patch.object(play.screens, "screens", return_value=[main, second, tall]),
            mock.patch.object(play.screens, "device_name", side_effect=lambda r: "DISPLAY9" if r == tall else "other"),
            mock.patch.object(play.screens, "tie_to_me"),
            mock.patch.object(play.sic, "take_test_delay", return_value=0),
            mock.patch.object(play.subprocess, "Popen", return_value=proc),
            mock.patch.multiple(play, place=mock.Mock(), settle=mock.Mock(), take_focus=mock.Mock(), refocus=mock.Mock(), watch=mock.Mock()),
        ):
            play.run("azahar.exe", ["Miitopia.3ds"], session)
        self.assertEqual(stream.call_args.args[1], tall)
        self.assertEqual(split.call_args.args[1][0][2], {("Layout", "secondary_display_layout"): "5"})
        virtual.close.assert_called_once()
        # Both screens on the phone leave the laptop screen alone
        panel.assert_not_called()

    # A TV at 150% scale was measured as 1280x720, in a process of its own since the choice lasts as long as the process
    @unittest.skipUnless(sys.platform == "win32", "screens.py is Windows only")
    def test_screens_are_measured_in_real_pixels(self):
        code = (
            "import screens; screens.real_pixels(); shown = screens.screens(); "
            "print(shown[0][2:] == screens.output_rect(screens.device_name(shown[0]))[2:] if shown else True)"
        )
        out = subprocess.run([sys.executable, "-c", code], cwd=HERE, capture_output=True, text=True, timeout=30)
        self.assertEqual((out.stdout.strip(), out.stderr), ("True", ""))
        self.assertIn("    screens.real_pixels()\n    exe, args", (HERE / "play.py").read_text(encoding="utf-8"))

    # Windows 11's outline let the desktop show around the phone's picture
    @unittest.skipUnless(sys.platform == "win32", "play.py is Windows only")
    def test_the_phones_window_has_no_outline(self):
        import play

        stop = threading.Event()
        stop.set()
        with mock.patch.object(play.screens, "wait_window", return_value=5), mock.patch.object(play.screens, "dwmapi") as dwm:
            play.place({1}, None, (0, 0, 1, 1), stop)
        self.assertEqual([(c.args[1], c.args[2]._obj.value) for c in dwm.DwmSetWindowAttribute.call_args_list], [(33, 1), (34, 0xFFFFFFFE)])

    # melonDS's menu bar covered the top of the phone's picture
    @unittest.skipUnless(sys.platform == "win32", "play.py is Windows only")
    def test_the_menu_bar_goes_above_the_phones_picture(self):
        import play

        for scale, wanted in ((1, (1920, -25, 768, 1049)), (1.5, (1920, -38, 768, 1062))):
            at, stop = [(1920, 0, 768, 1024)], threading.Event()
            with (
                mock.patch.object(play.screens, "wait_window", return_value=5),
                mock.patch.object(play.screens, "plain"),
                mock.patch.object(play.screens, "scale", return_value=scale),
                mock.patch.object(play.screens, "window_rect", side_effect=lambda h: at[-1]),
                mock.patch.object(play.screens, "cover", side_effect=lambda h, r: at.append(r)),
                mock.patch.object(play.time, "sleep"),
            ):
                play.place({1}, None, (1920, 0, 768, 1024), stop, 25)
            self.assertEqual(at[1:], [wanted])

    # A new screen goes right of every other one, so it never lands on a second real screen
    @unittest.skipUnless(sys.platform == "win32", "screens.py is Windows only")
    def test_the_virtual_screen_goes_right_of_every_other_screen(self):
        import screens

        rects = {"A": (0, 0, 1920, 1080), "B": (1920, 100, 1280, 800), "V": None}

        def attach(name, rect):
            rects[name] = rect
            return 0

        def outputs():
            return [("A", "gpu", 0x5), ("B", "gpu", 0x1), ("V", self.vs.DEVICE, 0x1 if rects["V"] else 0)]

        with (
            mock.patch.object(screens, "outputs", outputs),
            mock.patch.object(screens, "output_rect", rects.get),
            mock.patch.object(screens, "attach", attach),
            mock.patch.object(screens.time, "sleep"),
        ):
            self.assertEqual(screens.place_beside(self.vs.DEVICE, self.vs.TALL, time.monotonic() + 5), "V")
        self.assertEqual(rects["V"], (3200, 100, 768, 1024))

    # Windows gets every screen it already had unchanged, and the new one at its place
    @unittest.skipUnless(sys.platform == "win32", "screens.py is Windows only")
    def test_attaching_the_virtual_screen_keeps_the_others(self):
        import screens

        self.assertEqual((ctypes.sizeof(screens.PATH_INFO), ctypes.sizeof(screens.MODE_INFO)), (72, 64))

        def path(source, available=1):
            p = screens.PATH_INFO(flags=1)
            p.source.id, p.target.targetAvailable = source, available
            return p

        kept = screens.MODE_INFO(infoType=1, id=1)
        kept.sourceMode = screens.SOURCE_MODE(1920, 1080, 4, 0, 0)
        found = {screens.QDC_ALL_PATHS: ([path(1), path(9, 0), path(9)], []), screens.QDC_ONLY_ACTIVE_PATHS: ([path(1)], [kept])}
        with (
            mock.patch.object(screens, "display_config", side_effect=lambda flags: tuple(map(list, found[flags]))),
            mock.patch.object(screens, "path_name", side_effect=lambda p: {1: "A", 9: "V"}[p.source.id]),
            mock.patch.object(screens, "user32") as user32,
        ):
            user32.SetDisplayConfig.return_value = 0
            self.assertEqual(screens.attach("V", (1920, 0, 768, 1024)), 0)
            count, paths, total, modes, flags = user32.SetDisplayConfig.call_args.args
            self.assertEqual(screens.attach("gone", (0, 0, 1, 1)), screens.ERROR_NOT_FOUND)
        self.assertEqual((count, total, flags), (2, 2, 0xA0))
        self.assertEqual([p.source.id for p in paths], [1, 9])
        self.assertEqual([(m.sourceMode.x, m.sourceMode.width, m.sourceMode.height) for m in modes], [(0, 1920, 1080), (1920, 768, 1024)])
        self.assertEqual((paths[1].source.modeInfoIdx, paths[1].target.modeInfoIdx), (1, 0xFFFFFFFF))


# The laptop's own screen (id 100, built in) and a TV (id 200, HDMI), as Windows lists them
@unittest.skipUnless(sys.platform == "win32", "Windows screens")
class LaptopPanel(unittest.TestCase):
    PANEL, TV = 0x80000000, 5

    def setUp(self):
        import laptop_panel
        import screens

        self.lp, self.screens = laptop_panel, screens
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.user32 = mock.Mock()
        self.user32.SetDisplayConfig.return_value = 0
        self.lid_open = True
        self.start_guard = laptop_panel.start_guard
        for target, name, value in (
            (self.lp, "MARKER", self.tmp / "laptop-panel"),
            (self.lp, "start_guard", mock.Mock()),
            (self.lp, "native", mock.Mock(return_value=(1920, 1200))),
            (self.lp, "WAIT", 0.3),
            (screens, "user32", self.user32),
            (screens, "display_config", lambda flags: self.config(flags)),
            (screens, "path_name", lambda p: rf"\\.\DISPLAY{p.source.id + 1}"),
            (screens, "screens", lambda: [(0, 0, 1920, 1080), (1920, 0, 1024, 768)]),
            (screens, "named_rect", lambda name: (1920, 0, 1024, 768)),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def path(self, source, tech, at=None):
        p = self.screens.PATH_INFO(flags=1)
        p.source.id, p.source.modeInfoIdx = source, self.screens.NO_MODE if at is None else at
        p.target.id, p.target.modeInfoIdx = 100 if tech == self.PANEL else 200, self.screens.NO_MODE
        p.target.outputTechnology, p.target.targetAvailable = tech, self.lid_open or tech != self.PANEL
        return p

    def place(self, source, x, y, width=1920, height=1080):
        mode = self.screens.MODE_INFO(infoType=1, id=source)
        mode.sourceMode = self.screens.SOURCE_MODE(width, height, 4, x, y)
        return mode

    # active is a list of (source, connection, x, y)
    def config(self, flags):
        if flags == self.screens.QDC_ALL_PATHS:
            return [self.path(s, t) for t in (self.TV, self.PANEL) for s in (0, 1)], []
        order = sorted({(s, x, y) for s, _, x, y in self.active})
        return [self.path(s, t, order.index((s, x, y))) for s, t, x, y in self.active], [self.place(*o) for o in order]

    # Where each screen was put, by its connection, and the notes
    def show(self, active, full=False):
        self.active, notes = active, []
        rect = self.lp.show(full, notes.append)
        placed = {}
        if self.user32.SetDisplayConfig.called:
            count, paths, total, modes, flags = self.user32.SetDisplayConfig.call_args_list[0].args
            self.assertEqual((count, total), (len(paths), len(modes)))
            # Applied without saving, so Windows still has the layout to go back to
            self.assertEqual(flags, 0xA0)
            for p in paths:
                m = modes[p.source.modeInfoIdx].sourceMode
                placed[p.target.outputTechnology] = (p.source.id, m.x, m.y, m.width, m.height)
        return rect, placed, notes

    def test_it_turns_on_beside_a_tv_and_the_screens_come_back(self):
        rect, placed, notes = self.show([(0, self.TV, 0, 0)])
        self.assertEqual((rect, notes), ((1920, 0, 1024, 768), []))
        self.assertEqual(placed, {self.TV: (0, 0, 0, 1920, 1080), self.PANEL: (1, 1920, 0, 1024, 768)})
        self.lp.start_guard.assert_called_once_with(os.getpid())
        self.lp.put_back()
        self.lp.put_back()
        self.assertEqual([c.args for c in self.user32.SetDisplayConfig.call_args_list[1:]], [(0, None, 0, None, 0x8F)])

    def test_a_mirrored_laptop_gets_a_picture_of_its_own(self):
        _, placed, _ = self.show([(0, self.PANEL, 0, 0), (0, self.TV, 0, 0)])
        self.assertEqual(placed, {self.TV: (0, 0, 0, 1920, 1080), self.PANEL: (1, 1920, 0, 1024, 768)})

    def test_the_tv_becomes_the_main_screen(self):
        _, placed, _ = self.show([(0, self.PANEL, 0, 0), (1, self.TV, 1920, -120)], full=True)
        self.assertEqual(placed, {self.TV: (1, 0, 0, 1920, 1080), self.PANEL: (0, 1920, 0, 1920, 1200)})

    def test_it_stays_off_without_a_tv_or_with_the_lid_closed(self):
        self.active = [(0, self.PANEL, 0, 0)]
        self.assertFalse(self.lp.free())
        self.active = [(0, self.TV, 0, 0)]
        self.assertTrue(self.lp.free())
        # A virtual screen is no TV
        self.active = [(0, self.PANEL, 0, 0), (1, 17, 1920, 0)]
        self.assertFalse(self.lp.free())
        self.lid_open = False
        self.active = [(0, self.TV, 0, 0)]
        self.assertFalse(self.lp.free())
        self.assertIsNone(self.show(self.active)[0])
        self.user32.SetDisplayConfig.assert_not_called()

    def test_a_refused_size_falls_back_and_a_refused_screen_is_undone(self):
        self.user32.SetDisplayConfig.side_effect = [87, 0]
        self.assertTrue(self.show([(0, self.TV, 0, 0)])[0])
        sizes = [c.args[3][1].sourceMode.width for c in self.user32.SetDisplayConfig.call_args_list]
        self.assertEqual(sizes, [1024, 1920])
        self.user32.SetDisplayConfig.reset_mock()
        self.user32.SetDisplayConfig.side_effect = [87, 87, 0]
        rect, _, notes = self.show([(0, self.TV, 0, 0)])
        self.assertIsNone(rect)
        self.assertIn("Windows refused the change (87)", notes[0])
        self.assertEqual(self.user32.SetDisplayConfig.call_args.args, (0, None, 0, None, 0x8F))
        self.assertFalse(self.lp.MARKER.exists())

    # Steam can end the launcher before it puts the screens back, and a newer game's screens aren't the old guard's
    def test_the_guard_puts_back_only_its_own_games_screens(self):
        done = subprocess.Popen([sys.executable, "-c", ""])
        done.wait()
        import play

        with mock.patch.object(self.lp, "put_back") as back, mock.patch.object(play, "unsplit") as unsplit:
            self.lp.guard(done.pid)
            self.lp.MARKER.write_text("1")
            self.lp.guard(done.pid)
            back.assert_not_called()
            self.lp.MARKER.write_text(str(done.pid))
            self.lp.guard(done.pid)
            back.assert_called_once()
            unsplit.assert_called_once()

    # Steam ended the guard along with the launcher, which left the laptop screen on
    def test_windows_starts_the_guard_and_not_the_game(self):
        with mock.patch.object(self.lp.subprocess, "Popen") as popen:
            self.start_guard(42)
        command = popen.call_args.args[0]
        self.assertEqual(command[0], "powershell")
        self.assertIn("Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments ", command[-1])
        self.assertIn("laptop_panel.py", command[-1])
        self.assertIn("guard 42'", command[-1])

    def test_windows_answers_with_the_sizes_it_expects(self):
        self.assertEqual(ctypes.sizeof(self.lp.PREFERRED_MODE), 80)

    # A game beside a TV: the top screen alone on the TV, the bottom one on the laptop and the phone
    def test_a_game_uses_it(self):
        import play

        main, lit = (0, 0, 1920, 1080), (1920, 0, 1024, 768)
        proc, asked = mock.Mock(pid=7, _handle=0), []
        proc.wait.return_value = 0
        with (
            mock.patch.object(play, "missing_game", return_value=None),
            mock.patch.object(play, "sync_saves"),
            mock.patch.object(play, "after_game"),
            mock.patch.object(play, "unsplit"),
            mock.patch.object(play, "phone_on", return_value=True),
            mock.patch.object(play, "split") as split,
            mock.patch.object(play, "phone_stream", __name__="phone_stream") as stream,
            mock.patch.object(play.virtual_screen, "start", side_effect=lambda note, choose: asked.append(choose())),
            mock.patch.object(play, "virtual_size", side_effect=lambda exe, args, alone: alone),
            mock.patch.object(play.laptop_panel, "free", return_value=True),
            mock.patch.object(play.laptop_panel, "show", return_value=lit) as shown,
            mock.patch.object(play.laptop_panel, "put_back") as back,
            mock.patch.object(play.screens, "screens", return_value=[main]),
            mock.patch.object(play.screens, "tie_to_me"),
            mock.patch.object(play.sic, "take_test_delay", return_value=0),
            mock.patch.object(play.subprocess, "Popen", return_value=proc),
            mock.patch.multiple(play, place=mock.Mock(), settle=mock.Mock(), take_focus=mock.Mock(), refocus=mock.Mock(), watch=mock.Mock()),
            mock.patch.object(play, "FULL_PANEL", self.tmp / "full-panel"),
        ):
            play.run("azahar.exe", ["Game.3ds"], mock.Mock())
            self.assertEqual(asked, [False])
            self.assertEqual(stream.call_args.args[1], lit)
            self.assertEqual(split.call_args.args[1][0][2], {("Layout", "layout_option"): "4"})
            self.assertGreaterEqual(back.call_count, 2)
            # A DS or 3DS game lowers the laptop screen to 1024x768, and the Wii U GamePad keeps its full resolution
            self.assertFalse(shown.call_args.args[0])
            play.run("Cemu.exe", ["Game.wua"], mock.Mock())
            self.assertTrue(shown.call_args.args[0])


class PackageUpdates(unittest.TestCase):
    def setUp(self):
        self.repo = HERE.parents[1]
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_the_tray_checks_when_asked_and_shows_its_window_otherwise(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import suite_gui

        for data, check in ((b"check", True), (b"check\n", True), (b"show", False), (b"", False)):
            window = mock.Mock()
            suite_gui.on_message(window, data)
            self.assertEqual(window.timed_check.called, check, data)
            self.assertEqual(window.show_window.called, not check, data)

    # The tray app on this PC must never get the message from a test, so the socket is mocked
    def test_check_now_tells_a_running_tray_and_says_so_without_one(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        import htpc_suite
        import suite_gui

        # A plain QCoreApplication made here would stand in for the QApplication later tests need
        QApplication.instance() or QApplication([])
        for running, said in ((True, "Asked HTPC Suite"), (False, "isn't running")):
            out = io.StringIO()
            with mock.patch.object(suite_gui, "show_running", return_value=running) as show, contextlib.redirect_stdout(out):
                self.assertEqual(htpc_suite.check_now(), 0)
            show.assert_called_once_with(b"check", tries=1)
            self.assertIn(said, out.getvalue())

    def test_the_deb_and_rpm_run_the_hook_after_installing(self):
        build = (self.repo / "linux/build-packages.sh").read_text(encoding="utf-8")
        self.assertIn('cat > "$deb/DEBIAN/postinst"', build)
        self.assertIn('chmod 755 "$deb/DEBIAN/postinst"', build)
        self.assertIn("\n%post\n", build)
        self.assertEqual(build.count("bash /usr/share/htpc-suite/linux/package-updated.sh || true"), 2)
        hook = (self.repo / "linux/package-updated.sh").read_text(encoding="utf-8")
        self.assertTrue(hook.rstrip().endswith("exit 0"))
        self.assertIn("--check-now", hook)

    # A silent winget upgrade runs the setup too, and a message box would hold it until someone closed it
    def test_the_windows_setup_shows_no_message_box_in_a_silent_install(self):
        iss = (self.repo / "windows/installer.iss").read_text(encoding="utf-8")
        self.assertIn("SuppressibleMsgBox(", iss)
        self.assertNotRegex(iss, r"(?<!Suppressible)MsgBox\(")

    @unittest.skipUnless(sys.platform != "win32" and shutil.which("bash"), "the package hook is Linux only")
    def test_the_hook_asks_each_signed_in_user_with_the_suite(self):
        stubs, asked = self.tmp / "stubs", self.tmp / "asked"
        stubs.mkdir()
        homes = {"ann": self.tmp / "ann", "bo": self.tmp / "bo"}
        (homes["ann"] / ".local/bin").mkdir(parents=True)
        (homes["ann"] / ".local/bin/htpc-suite").write_text("#!/bin/sh\n")
        (homes["ann"] / ".local/bin/htpc-suite").chmod(0o755)
        homes["bo"].mkdir()
        scripts = {
            "loginctl": "printf '1000 ann no active\\n1001 bo no active\\n0 root no active\\n'",
            "getent": f'case "$2" in ann) echo "ann:x:1000:1000::{homes["ann"]}:/bin/bash" ;; bo) echo "bo:x:1001:1001::{homes["bo"]}:/bin/bash" ;; esac',
            "runuser": f'echo "$*" >> "{asked}"',
            "timeout": 'shift; "$@"',
        }
        for name, body in scripts.items():
            (stubs / name).write_text(f"#!/bin/bash\n{body}\n")
            (stubs / name).chmod(0o755)
        hook = (self.repo / "linux/package-updated.sh").read_text(encoding="utf-8").replace("/run/user/", f"{self.tmp}/run/")
        (self.tmp / "run/1000").mkdir(parents=True)
        (self.tmp / "run/1001").mkdir(parents=True)
        result = subprocess.run(
            ["bash", "-c", hook], env={**os.environ, "PATH": f"{stubs}:{os.environ['PATH']}"}, capture_output=True, text=True, check=False
        )
        self.assertEqual(result.returncode, 0)
        lines = asked.read_text().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("-u ann -- env -u TMPDIR"))
        self.assertTrue(lines[0].endswith("/.local/bin/htpc-suite --check-now"))

    @unittest.skipUnless(sys.platform != "win32" and shutil.which("bash") and shutil.which("python3"), "the installer is Linux only")
    def test_setup_from_an_older_package_keeps_the_newer_own_copy(self):
        script = (self.repo / "linux/install.sh").read_text(encoding="utf-8")
        fns = "\n".join(re.search(rf"^{f}\(\) \{{.*?^\}}", script, re.MULTILINE | re.DOTALL)[0] for f in ("build_count", "use_own_build"))
        share, package = self.tmp / "share", self.tmp / "package"
        for top, count, name in ((share / "source", 50, "own"), (package, 40, "package")):
            (top / "linux").mkdir(parents=True)
            (top / "BUILD.json").write_text(json.dumps({"commit": name, "count": count}))
            (top / "linux/install.sh").write_text(f"#!/bin/bash\necho {name}\n")
            (top / "linux/install.sh").chmod(0o755)

        def run():
            body = f'SHARE="$1"; here="$2"; say() {{ :; }}; warn() {{ :; }}; source_record() {{ :; }}\n{fns}\nuse_own_build'
            return subprocess.run(
                ["bash", "-c", body, "t", str(share), str(package / "linux")], capture_output=True, text=True, check=False
            ).stdout.strip()

        self.assertEqual(run(), "own")
        (package / "BUILD.json").write_text(json.dumps({"commit": "package", "count": 60}))
        self.assertEqual(run(), "package")
        self.assertEqual(json.loads((share / "source/BUILD.json").read_text())["count"], 60)


class PausedUpdates(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import suite_core
        import suite_gui

        self.core, self.gui = suite_core, suite_gui
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        patcher = mock.patch.object(suite_core, "UPDATES_PAUSED", tmp / "updates-paused")
        patcher.start()
        self.addCleanup(patcher.stop)

    # What one look finds, with the thread run in place
    def look(self, check_suite, before=()):
        window = mock.Mock(probing=False, behind=set(before))
        with (
            mock.patch.object(self.gui.threading, "Thread", lambda target, daemon: mock.Mock(start=target)),
            mock.patch.object(self.core, "all_states", return_value={}),
            mock.patch.object(self.core, "outdated", return_value={"cemu"}) as outdated,
            mock.patch.object(self.core, "suite_behind", return_value=3),
            mock.patch.object(self.core, "add_ons_behind", return_value=({}, [])),
        ):
            self.gui.Window.refresh(window, check_suite)
        return window.probe.finished.emit.call_args.args[0], outdated.called

    def test_the_timer_looks_only_while_checks_are_on(self):
        for paused in (False, True):
            self.core.pause_updates(paused)
            window = mock.Mock()
            self.gui.Window.timed_check(window)
            self.assertEqual(window.refresh.called, not paused)

    # A window whose update steps are the real ones, and what its check finds
    def updating_window(self):
        window = mock.Mock(probing=False, update_next=False, busy={}, behind=set(), suite_behind=0, add_ons_behind={}, notified=set())
        window.states, window.probe_again, window.offers_updates = {}, None, True
        window.tray.isVisible.return_value = True
        window.isVisible.return_value = True
        for name in ("updating", "allow_updates", "update_everything", "update_checked", "suite_updates", "show_updates", "show_check", "probed"):
            setattr(window, name, getattr(self.gui.Window, name).__get__(window))
        return window

    def found(self, window, behind=(), suite=0, check_suite=True, **more):
        found = {"check_suite": check_suite, "states": mock.MagicMock(), "behind": set(behind), "suite": suite, "add_ons": {}, "add_on_problems": []}
        with (
            mock.patch.object(self.core, "write_json"),
            mock.patch.multiple(self.gui, update_icon=mock.Mock(), app_icon=mock.Mock()),
            mock.patch.object(self.gui, "confirm_updates", return_value=self.yes) as asked,
        ):
            window.probed({**found, **more})
        return asked

    yes = True

    def test_update_checks_first_then_installs_everything(self):
        window = self.updating_window()
        window.update_everything()
        window.refresh.assert_called_once_with(check_suite=True)
        window.update_button.setEnabled.assert_called_with(False)
        # A second select while it checks starts nothing more
        window.update_everything()
        window.refresh.assert_called_once()
        # A look that was already running and left the suite out isn't the check
        self.found(window, ["cemu"], check_suite=False)
        window.install_updates.assert_not_called()
        asked = self.found(window, ["cemu"], suite=2)
        self.assertEqual(asked.call_args.args[1], ["cemu"])
        window.install_updates.assert_called_once()
        # Nothing says updates are ready while they are being installed
        window.tray.showMessage.assert_not_called()

    def test_update_installs_nothing_without_updates_a_yes_or_a_working_check(self):
        for case, yes, found in (
            ("nothing new", True, {}),
            ("canceled", False, {"behind": ["cemu"]}),
            ("no network", True, {"behind": ["cemu"], "error": "offline"}),
        ):
            with self.subTest(case):
                self.yes = yes
                window = self.updating_window()
                window.update_everything()
                self.found(window, **found)
                window.install_updates.assert_not_called()
                self.assertFalse(window.updating())
                window.update_button.setEnabled.assert_called_with(True)

    def test_the_update_button_shows_only_with_updates(self):
        for offers, found, shown in ((True, {}, False), (True, {"behind": ["cemu"]}, True), (True, {"suite": 1}, True), (False, {"suite": 1}, False)):
            with self.subTest(offers=offers, found=found):
                window = self.updating_window()
                window.offers_updates = offers
                self.found(window, **found)
                window.update_button.setVisible.assert_called_with(shown)

    def test_a_check_alone_installs_nothing(self):
        window = self.updating_window()
        self.found(window, ["cemu"], suite=1)
        window.install_updates.assert_not_called()
        window.tray.showMessage.assert_called_once()

    def test_settings_updates_after_the_check_and_the_yes(self):
        import settings_tv

        for windows, starts in ((False, mock.patch.object(settings_tv.os, "execv")), (True, mock.patch.object(settings_tv.subprocess, "Popen"))):
            with self.subTest(windows=windows), mock.patch.object(settings_tv.core, "WINDOWS", windows), starts as start:
                with mock.patch.object(settings_tv, "QApplication"):
                    shell = mock.Mock()
                    shell.parts.busy = {"cemu": object()}
                    settings_tv.Shell.run_updates(shell)
                    start.assert_not_called()
                    shell.parts.busy = {}
                    settings_tv.Shell.run_updates(shell)
                command = start.call_args.args[0] if windows else start.call_args.args[1]
                self.assertEqual((Path(command[1]).name, command[2:]), ("steam_update.py", ["--confirmed"]))

    def test_only_a_check_by_hand_finds_updates_while_paused(self):
        self.assertEqual(self.look(False)[0]["behind"], {"cemu"})
        self.core.pause_updates(True)
        self.assertEqual((self.look(False)[0]["behind"], self.look(False)[1]), (set(), False))
        found = self.look(True)[0]
        self.assertEqual((found["behind"], found["suite"]), ({"cemu"}, 3))
        # What that check found stays until it's installed
        self.assertEqual(self.look(False, {"cemu", "melonds"})[0]["behind"], {"cemu"})

    def test_pausing_clears_what_was_found_and_turning_it_off_looks_again(self):
        window = mock.Mock(behind={"cemu"}, suite_behind=2, add_ons_behind={"a": "b"})
        self.gui.Window.pause_updates(window, True)
        self.assertTrue(self.core.updates_paused())
        self.assertEqual((window.behind, window.suite_behind, window.add_ons_behind), (set(), 0, {}))
        window.check_updates.assert_not_called()
        self.gui.Window.pause_updates(window, False)
        self.assertFalse(self.core.updates_paused())
        window.check_updates.assert_called_once()


class FakeDist:
    def __init__(self, name, version, root, files=()):
        self.metadata = {"Name": name}
        self.version = version
        self.files = [FakeFile(root, f) for f in files]


class FakeFile:
    def __init__(self, root, rel):
        self.path = Path(root) / rel
        self.suffix = self.path.suffix

    def __str__(self):
        return str(self.path)

    def locate(self):
        return self.path


# Uninstalling an old PySide6 wheel deleted PySide6\__init__.py from the pinned Essentials wheel, the version check
# still matched, and the tray app never opened again ("DLL load failed while importing QtCore"). install.ps1 now also
# runs it on every new environment before using it
class RequirementsMatch(unittest.TestCase):
    def setUp(self):
        path = HERE.parent.parent / "windows" / "suite" / "requirements_match.py"
        spec = importlib.util.spec_from_file_location("requirements_match", path)
        self.match = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.match)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.req = self.tmp / "requirements.txt"
        self.req.write_text("pyside6-essentials==6.12.0 \\\n    --hash=sha256:x\nshiboken6==6.12.0 \\\n    --hash=sha256:y\n")
        touch(self.tmp / "PySide6" / "__init__.py")
        touch(self.tmp / "shiboken6" / "__init__.py")

    def run_with(self, *dists):
        with mock.patch.object(self.match.importlib.metadata, "distributions", return_value=list(dists)):
            return self.match.main(str(self.req)), self.match.extra_pyside(self.match.pinned(str(self.req)))

    def pinned(self):
        return (
            FakeDist("PySide6_Essentials", "6.12.0", self.tmp, ["PySide6/__init__.py", "PySide6/QtCore.pyc"]),
            FakeDist("shiboken6", "6.12.0", self.tmp, ["shiboken6/__init__.py"]),
        )

    def test_a_complete_pinned_install_matches(self):
        self.assertEqual(self.run_with(*self.pinned()), (1, []))

    def test_a_missing_package_file_forces_a_reinstall(self):
        (self.tmp / "PySide6" / "__init__.py").unlink()
        self.assertEqual(self.run_with(*self.pinned())[0], 0)

    def test_every_unpinned_pyside6_wheel_is_listed_for_removal(self):
        extra = (FakeDist("PySide6_Pdf", "6.12.0.140", self.tmp), FakeDist("PySide6_WebEngine", "6.12.0.140", self.tmp))
        self.assertEqual(self.run_with(*self.pinned(), *extra), (0, ["pyside6-pdf", "pyside6-webengine"]))


def installer(platform):
    path = HERE.parent.parent / ("linux/install.sh" if platform == "linux" else "windows/install.ps1")
    return path.read_text(encoding="utf-8")


def ps_function(script, name):
    match = re.search(rf"(?ms)^function {name}\b.*?^}}", script)
    if not match:
        raise AssertionError(f"install.ps1 has no function {name}")
    return match.group(0)


# The safeguards linux/install.sh has for the suite's Python, each checked on both platforms
@parity("own-pinned-python", "linux")
@parity("build-aside-then-swap", "linux")
@parity("keep-last-working-python", "linux")
@parity("prune-old-runtimes", "linux")
class LinuxRuntimeSafeguards(unittest.TestCase):
    def test_a_hash_checked_standalone_python(self):
        script = installer("linux")
        self.assertRegex(script, r"(?m)^RUNTIME_SHA256=[0-9a-f]{64}$")
        self.assertIn("sha256sum -c", script)

    def test_the_runtime_is_used_only_after_the_import_check(self):
        script = installer("linux")
        check = re.search(r"(?m)^RUNTIME_CHECK='([^']*)'", script)
        self.assertIn("PySide6.QtWidgets", check.group(1))
        self.assertRegex(script, r'runtime_works "\$part/python"; then\s+rm -rf "\$dest"')

    def test_an_offline_update_keeps_the_last_runtime_that_works(self):
        self.assertIn("keeping the suite's Python from the last install", installer("linux"))

    def test_runtimes_in_use_are_kept(self):
        self.assertIn("prune_runtimes()", installer("linux"))


@parity("own-pinned-python", "windows")
@parity("build-aside-then-swap", "windows")
@parity("keep-last-working-python", "windows")
@parity("prune-old-runtimes", "windows")
class WindowsRuntimeSafeguards(unittest.TestCase):
    def setUp(self):
        self.script = installer("windows")

    def test_the_same_pinned_python_as_linux_with_its_own_hash(self):
        linux = installer("linux")
        for name, ps in (("RUNTIME_PY", "RuntimePy"), ("RUNTIME_BUILD", "RuntimeBuild")):
            self.assertEqual(re.search(rf"(?m)^{name}=(\S+)$", linux).group(1), re.search(rf"(?m)^\${ps} = '([^']+)'$", self.script).group(1))
        self.assertRegex(self.script, r"(?m)^\$RuntimeSha256 = '[0-9a-f]{64}'$")
        self.assertIn("-ne $RuntimeSha256", ps_function(self.script, "Get-RuntimeBase"))

    def test_the_import_check_matches_linux_without_evdev(self):
        linux = re.search(r"(?m)^RUNTIME_CHECK='([^']*)'", installer("linux")).group(1)
        windows = re.search(r"(?m)^\$RuntimeCheck = '([^']*)'", self.script).group(1)
        wanted = {m.strip() for m in linux.replace("import ", "").split(",")} - {"evdev"}
        got = {m.strip() for m in windows.split(";")[0].replace("import ", "").split(",")}
        self.assertEqual(wanted, got)

    def test_a_new_environment_is_used_only_after_it_passes_the_checks(self):
        body = ps_function(self.script, "New-SuiteEnv")
        self.assertLess(body.index("Test-SuiteEnv $part -Pins"), body.index("Move-Item -LiteralPath $part"))
        self.assertNotIn("--force-reinstall", self.script)
        self.assertNotIn("pip uninstall", self.script)

    def test_venv_stays_a_stable_path_for_shortcuts(self):
        self.assertIn("New-Item -ItemType Junction -Path $Venv", ps_function(self.script, "Use-SuiteEnv"))
        self.assertIn("[IO.Directory]::Delete($Venv)", ps_function(self.script, "Uninstall-Suite"))
        import steam_games

        self.assertEqual(steam_games.PYTHONW.relative_to(steam_games.SHARE).as_posix(), "venv/Scripts/pythonw.exe")

    def test_an_offline_update_keeps_the_last_environment_that_works(self):
        body = ps_function(self.script, "Select-SuiteEnv")
        self.assertLess(body.index("Get-RuntimeBase"), body.index("Test-SuiteEnv $dir"))
        self.assertLess(body.index("Test-SuiteEnv $dir"), body.index("Get-BasePython"))

    def test_windows_powershell_drops_the_module_folders_of_powershell_7(self):
        guard = self.script.index("$env:PSModulePath =")
        self.assertLess(guard, self.script.index("function "))
        pattern = re.search(r"-notmatch '([^']+)'", self.script[guard:]).group(1)
        paths = {
            r"C:\Users\x\Documents\PowerShell\Modules": False,
            r"C:\Program Files\PowerShell\Modules": False,
            r"C:\Program Files\PowerShell\7\Modules": False,
            r"c:\program files\windowsapps\microsoft.powershell_7.7.0.0_x64__8wekyb3d8bbwe\Modules": False,
            r"C:\Users\x\Documents\WindowsPowerShell\Modules": True,
            r"C:\Program Files\WindowsPowerShell\Modules": True,
            r"C:\WINDOWS\system32\WindowsPowerShell\v1.0\Modules": True,
        }
        for path, kept in paths.items():
            self.assertEqual(not re.search(pattern.replace("(?i)", ""), path, re.I), kept, path)

    def test_folders_in_use_are_kept(self):
        self.assertIn("Move-Item -LiteralPath $Dir -Destination $doomed -ErrorAction Stop", ps_function(self.script, "Remove-Unused"))
        self.assertIn("Remove-OldRuntimes @(", self.script)


# A tray app that can't start used to vanish with no console and no message, on either platform
@parity("tray-crash-report", "linux")
@parity("tray-crash-report", "windows")
class TrayCrashReport(unittest.TestCase):
    def test_a_tray_that_cannot_start_logs_and_reports_it(self):
        import htpc_suite

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        broken = mock.Mock(run=mock.Mock(side_effect=ImportError("DLL load failed while importing QtCore")))
        with (
            mock.patch.dict(sys.modules, {"suite_gui": broken}),
            mock.patch.object(htpc_suite, "TRAY_CRASH_LOG", tmp / "tray-crash.log"),
            mock.patch.object(htpc_suite, "report_crash") as report,
        ):
            self.assertEqual(htpc_suite.start_tray(True), 1)
        self.assertIn("DLL load failed", (tmp / "tray-crash.log").read_text(encoding="utf-8"))
        self.assertIn("DLL load failed", report.call_args.args[0])


# On 20 November 2026 the pre-commit hook ran the tests in a linked worktree, git's GIT_DIR from the hook reached the
# test repos' git commands, and they committed into the real repo and set its user.name to t
class GitIgnoresHookContext(unittest.TestCase):
    def test_git_commands_only_use_the_repo_they_are_given(self):
        import suite_core

        env = {"GIT_DIR": "/real/.git/worktrees/x", "GIT_INDEX_FILE": "/real/index", "GIT_WORK_TREE": "/real", "PATH": "p"}
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(suite_core, "which", return_value="git"),
            mock.patch.object(suite_core, "check") as check,
        ):
            suite_core.git("/tmp/repo", "status")
        passed = check.call_args.kwargs["env"]
        self.assertFalse(set(suite_core.GIT_CONTEXT) & set(passed))
        self.assertEqual(passed["PATH"], "p")
        self.assertEqual(check.call_args.args[0][:3], ["git", "-C", "/tmp/repo"])

    def test_the_hook_runs_the_tests_without_gits_hook_variables(self):
        hook = (HERE.parent.parent / ".githooks/pre-commit").read_text()
        run = hook[hook.index("env -u GIT_DIR") : hook.index("tools/bare_tests.py")]
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
            self.assertIn(f"-u {name}", run)


# Steam puts everything a shortcut starts into one job and shows the shortcut as playing until the job is empty. An
# update from the Update HTPC Suite shortcut restarted the tray app inside that job, and Steam showed the shortcut as
# playing for 5 days, from 15 to 20 November 2026 (BUG-21)
class OutsideSteamsJob(unittest.TestCase):
    def test_under_steam_on_linux_the_user_manager_starts_it(self):
        import suite_common

        with (
            mock.patch.object(suite_common, "WINDOWS", False),
            mock.patch.object(suite_common.shutil, "which", return_value="/usr/bin/systemd-run"),
            mock.patch.object(suite_common.subprocess, "Popen") as popen,
        ):
            with mock.patch.dict(os.environ, {"SteamGameId": "1"}):
                suite_common.start_outside_job(["/bin/tray", "--hidden"], "/x", {"A": "1"})
            self.assertEqual(
                popen.call_args.args[0],
                [
                    "systemd-run",
                    "--user",
                    "--collect",
                    "--quiet",
                    "--property=KillMode=process",
                    "--working-directory=/x",
                    "--setenv=A=1",
                    "--",
                    "/bin/tray",
                    "--hidden",
                ],
            )
            self.assertIsNone(popen.call_args.kwargs["env"])
            with mock.patch.dict(os.environ, {}, clear=True):
                suite_common.start_outside_job(["/bin/tray"], None, {"A": "1"})
            self.assertEqual((popen.call_args.args[0], popen.call_args.kwargs["env"]), (["/bin/tray"], {"A": "1"}))

    # Steam still tracked a child that had left its job on 20 November 2026, so only WMI gets a program out of its session
    def test_a_program_always_starts_through_wmi(self):
        import suite_common

        with (
            mock.patch.object(suite_common, "WINDOWS", True),
            mock.patch.object(suite_common.subprocess, "Popen") as popen,
            mock.patch.object(suite_common.subprocess, "run", return_value=mock.Mock(returncode=0, stdout="4321\n")) as run,
        ):
            self.assertEqual(suite_common.start_outside_job(["C:\\it's\\a.exe", "--hidden"], "C:\\x"), 4321)
        popen.assert_not_called()
        script = run.call_args.args[0][-1]
        self.assertIn("Win32_Process -MethodName Create", script)
        self.assertIn("C:\\it''s\\a.exe", script)

    def test_programs_an_update_starts_again_leave_the_job(self):
        r = restart.Running("Couch TV", 1, [1], command='"C:\\k\\couch-tv.exe"', cwd="C:\\k")
        with mock.patch.object(restart, "WINDOWS", True), mock.patch.object(restart, "start_outside_job") as start:
            restart.start(r)
        start.assert_called_once_with('"C:\\k\\couch-tv.exe"', "C:\\k", None)
        r = restart.Running("Tray", 1, [1], argv=["/bin/tray"], env={"A": "1"}, cwd="/k")
        with mock.patch.object(restart, "WINDOWS", False), mock.patch.object(restart, "start_outside_job") as start:
            restart.start(r)
        start.assert_called_once_with(["/bin/tray"], "/k", {"A": "1"})

    def test_the_installer_starts_the_tray_app_outside_the_job(self):
        script = installer("windows")
        self.assertNotRegex(script, r"Start-Process[^\n]*\$PyW")
        self.assertEqual(script.count("Start-TrayApp\n"), 2)
        self.assertIn(". (Join-Path $PSScriptRoot 'suite\\start-outside-job.ps1')", script)
        self.assertIn("Win32_Process -MethodName Create", (HERE.parent.parent / "windows/suite/start-outside-job.ps1").read_text())
        script = installer("linux")
        self.assertEqual(script.count("        start_tray\n"), 2)

    # BUG-181: an update from inside a unit systemd-run made closed the tray app it had just started
    @unittest.skipIf(sys.platform == "win32" or not shutil.which("bash"), "the Linux installer")
    def test_the_tray_app_gets_a_unit_that_outlives_an_update_inside_it(self):
        script = installer("linux")
        start = script.index("in_temporary_unit() {")
        functions = script[start : script.index("\n}\n", start) + 3]
        for steam, inside, ran in (("1", False, "systemd-run"), ("", True, "systemd-run"), ("", False, "setsid")):
            with self.subTest(steam=steam, inside=inside):
                test = functions + (
                    f"in_temporary_unit() {{ {'true' if inside else 'false'}; }}\n"
                    'systemd-run() { echo systemd-run "$@" >&3; }\nsetsid() { echo setsid "$@" >&3; }\nBIN=/b\nstart_tray 3>&1\n'
                )
                out = subprocess.run(["bash", "-c", test], capture_output=True, text=True, env={**os.environ, "SteamGameId": steam}).stdout
                self.assertTrue(out.startswith(ran + " "), out)
                self.assertEqual("--property=ExitType=cgroup" in out, ran == "systemd-run")


# On 20 November 2026 winget export left out Browser, so the tv looked behind on every check, its update ran
# winget install, which failed as already installed, and the installer's "HTPC Suite updated" hid that failure
class UpdateReporting(unittest.TestCase):
    load_as = WindowsComponents.load_as
    tearDown = WindowsComponents.tearDown

    def test_a_need_winget_export_leaves_out_counts_when_winget_list_finds_it(self):
        core = self.load_as("win32")
        part = core.Component("tv", "TV", "", "System", windows=core.winget("Some.Tv"), needs=("Some.Browser", "Some.Mapper"))
        listed = lambda cmd, **kw: mock.Mock(returncode=0 if "Some.Browser" in cmd else -1978335212)  # noqa: E731
        with mock.patch.object(core.shutil, "which", return_value="winget"), mock.patch.object(core, "run", side_effect=listed):
            self.assertEqual(core.missing_needs(part, {"Some.Mapper"}), [])
            self.assertEqual(core.missing_needs(part, set()), ["Some.Mapper"])

    def test_installing_a_program_that_is_already_current_is_not_a_failure(self):
        core = self.load_as("win32")
        with mock.patch.object(core, "run", return_value=mock.Mock(returncode=-1978335189, stdout="", stderr="")):
            core.Winget.install("Example.Browser", "Browser")
        with mock.patch.object(core, "run", return_value=mock.Mock(returncode=1, stdout="boom", stderr="")):
            with self.assertRaises(core.SuiteError):
                core.Winget.install("Example.Browser", "Browser")

    def test_winget_waits_while_windows_is_busy_with_another_installation(self):
        core = self.load_as("win32")
        busy, done = (mock.Mock(returncode=code, stdout="Another installation is already in progress", stderr="") for code in (0x8A150102, 0))
        for codes, fails in (([busy, busy, done], False), ([mock.Mock(returncode=0x8A15002B, stdout="", stderr="")], False), ([busy] * 9, True)):
            clock = iter(range(0, 9000, 100))
            with (
                mock.patch.object(core, "run", side_effect=codes) as run,
                mock.patch.object(core.time, "sleep"),
                mock.patch.object(core.time, "monotonic", side_effect=lambda clock=clock: next(clock)),
                contextlib.redirect_stdout(io.StringIO()) as shown,
            ):
                if fails:
                    self.assertRaises(core.SuiteError, core.Winget.install, "Example.Browser", "Browser")
                else:
                    core.Winget.install("Example.Browser", "Browser")
            waited = [core.TURN_WAITING] if len(codes) > 1 else []
            self.assertEqual(shown.getvalue().splitlines(), waited + [core.TURN_STARTED] * bool(waited and not fails))
            self.assertEqual(run.call_count, 6 if fails else len(codes))

    def test_part_failures_reach_the_restarted_tray(self):
        core = self.load_as("linux")
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        with mock.patch.object(core, "UPDATE_RESULT", tmp / "r"), mock.patch.object(core, "UPDATE_PROBLEMS", tmp / "p"):
            core.save_update_problems(["Couch TV: installing Example.Browser failed"])
            (tmp / "r").write_text("HTPC Suite updated\n")
            self.assertEqual(core.take_update_result(), "Couldn't update Couch TV: installing Example.Browser failed\nHTPC Suite updated")
            (tmp / "r").write_text("HTPC Suite updated\n")
            self.assertEqual(core.take_update_result(), "HTPC Suite updated")

    def test_update_all_clears_problems_when_no_installer_runs(self):
        core = self.load_as("linux")
        import htpc_suite

        saved = []
        with (
            mock.patch.object(htpc_suite, "core", core),
            mock.patch.object(core, "update", return_value=["Cemu: boom"]),
            mock.patch.object(core, "update_suite", return_value=False),
            mock.patch.object(core, "save_update_problems", side_effect=saved.append),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(htpc_suite.cli_update_all(True), 1)
        self.assertEqual(saved, [["Cemu: boom"], []])

    def test_steam_update_keeps_part_failures_next_to_the_installer_result(self):
        import steam_update

        lines = ["Couldn't update Couch TV: x", "Installing Couch TV, and HTPC Suite restarts in a moment"]
        self.assertEqual(steam_update.summary(1, lines, "HTPC Suite updated"), "Couldn't update Couch TV: x\nHTPC Suite updated")
        self.assertEqual(steam_update.summary(0, [], "HTPC Suite updated"), "HTPC Suite updated")


# The suite keeps its own copy of a program and that copy's data inside its own folders, so it never shares settings or
# saves with a copy the owner runs and comes back out without a trace (TODO.md, Keep the suite separable from the PC)
class SeparablePrograms(unittest.TestCase):
    def setUp(self):
        import suite_core

        self.core = core = suite_core
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.shared = self.tmp / "AppData/Roaming/Dolphin Emulator"
        touch(self.shared / "GC/USA/Card A/save.gci", "card")
        touch(self.shared / "Config/Dolphin.ini", "[Core]\n")
        touch(self.shared / "Cache/big.cache", "cache")
        self.spec = core.Spec(
            "release",
            "https://example.invalid/latest",
            asset="Windows x64",
            dest="{share}/programs/dolphin",
            portable=("portable.txt", "User"),
            legacy="{share}/legacy/Dolphin-x64",
        )
        self.c = core.Component("dolphin", "Dolphin", "", "Programs", linux=self.spec, windows=self.spec)
        self.release = 0
        for target, value in (
            ("SHARE", self.tmp / "share"),
            ("PROGRAM_DATA", self.tmp / "share/program-data"),
            ("start_menu", lambda name: self.tmp / "menu" / f"{name}.lnk"),
            ("add_to_start_menu", lambda name, exe, args="": touch(self.tmp / "menu" / f"{name}.lnk", str(exe))),
            ("download", lambda url, dest, **kw: touch(Path(dest), "zip")),
            ("check", self.unpack),
        ):
            patcher = mock.patch.object(core, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.dict(core.PORTABLE_SEEDS, {"dolphin": lambda data: core._seed_copy(self.shared, data)})
        patcher.start()
        self.addCleanup(patcher.stop)

    # Stands in for tar unpacking a new release into the download folder
    def unpack(self, cmd, what, **kw):
        touch(Path(cmd[-1]) / "Dolphin-x64/Dolphin.exe", f"release {self.release}")

    def enable(self, version):
        self.release = version
        with mock.patch.object(self.core.Release, "latest", return_value=(f"v{version}", "https://example.invalid/d.7z")):
            self.core.Release.enable(self.c, {})

    def folder(self):
        return self.tmp / "share/programs/dolphin"

    def data(self):
        return self.tmp / "share/program-data/dolphin"

    def test_the_suite_copy_is_portable_and_its_data_starts_as_a_copy_of_the_shared_data(self):
        self.enable(1)
        self.assertTrue((self.folder() / "portable.txt").exists())
        self.assertTrue(self.core._is_link(self.folder() / "User"))
        self.assertEqual((self.folder() / "User/GC/USA/Card A/save.gci").read_text(), "card")
        self.assertFalse((self.data() / "Cache").exists())
        # The owner's data is copied, never moved or changed
        self.assertEqual((self.shared / "GC/USA/Card A/save.gci").read_text(), "card")
        self.assertTrue((self.shared / "Cache/big.cache").exists())

    def test_an_update_replaces_the_program_and_keeps_its_data(self):
        self.enable(1)
        touch(self.data() / "GC/USA/Card A/save.gci", "played")
        self.enable(2)
        self.assertEqual((self.folder() / "Dolphin.exe").read_text(), "release 2")
        self.assertEqual((self.folder() / "User/GC/USA/Card A/save.gci").read_text(), "played")
        self.assertEqual(list(self.folder().parent.iterdir()), [self.folder()])

    def test_an_older_suite_copy_moves_into_the_suite_folder(self):
        legacy = self.tmp / "share/legacy/Dolphin-x64"
        touch(legacy / "Dolphin.exe", "old")
        touch(legacy / self.core.Release.VERSION, "v0\n")
        touch(self.tmp / "menu/Dolphin.lnk", str(legacy))
        self.assertTrue(self.core.Release.state(self.c))
        with mock.patch.object(self.core.Release, "latest", return_value=("v0", "")):
            self.assertEqual(self.core.Release.outdated([self.c]), {"dolphin"})
        self.enable(1)
        self.assertFalse(legacy.exists())
        self.assertFalse((self.tmp / "menu/Dolphin.lnk").exists())
        self.assertTrue((self.tmp / "menu/Dolphin (HTPC Suite).lnk").exists())

    def test_switching_off_removes_the_program_and_keeps_its_data(self):
        self.enable(1)
        self.core.Release.disable(self.c)
        self.assertFalse(self.folder().exists())
        self.assertFalse((self.tmp / "menu/Dolphin (HTPC Suite).lnk").exists())
        self.assertEqual((self.data() / "GC/USA/Card A/save.gci").read_text(), "card")
        self.enable(2)
        self.assertEqual((self.folder() / "User/GC/USA/Card A/save.gci").read_text(), "card")

    def test_a_github_release_picks_the_asset_by_its_name_pattern(self):
        spec = self.core.Spec("release", "PCSX2/pcsx2", source="github", asset=r"pcsx2-v[\d.]+-windows-x64-Qt\.7z")
        c = self.core.Component("pcsx2", "PCSX2", "", "Programs", linux=spec, windows=spec)
        assets = [
            {"name": "pcsx2-v2.4.0-windows-x64-installer.exe", "browser_download_url": "https://x/installer.exe"},
            {"name": "pcsx2-v2.4.0-windows-x64-Qt.7z", "browser_download_url": "https://x/qt.7z"},
        ]
        with mock.patch.object(self.core, "fetch_json", return_value={"tag_name": "v2.4.0", "assets": assets}) as fetch:
            self.assertEqual(self.core.Release.latest(c), ("v2.4.0", "https://x/qt.7z"))
        self.assertEqual(fetch.call_args.args[0], "https://api.github.com/repos/PCSX2/pcsx2/releases/latest")
        with mock.patch.object(self.core, "fetch_json", return_value={"tag_name": "v2.4.0", "assets": assets[:1]}):
            with self.assertRaises(self.core.SuiteError):
                self.core.Release.latest(c)

    def test_a_release_with_its_files_at_the_top_of_the_archive_installs_too(self):
        with mock.patch.object(self.core, "check", lambda cmd, what, **kw: touch(Path(cmd[-1]) / "Dolphin.exe", "flat")):
            self.enable(1)
        self.assertEqual((self.folder() / "Dolphin.exe").read_text(), "flat")
        self.assertFalse((self.folder() / "d.7z").exists())

    # Cemu 2.6's zip has this file name, and Windows' tar stopped the update on it on 20 November 2026
    def test_a_zip_with_invisible_marks_in_a_file_name_unpacks_without_tar(self):
        import zipfile

        archive, dest = self.tmp / "cemu.zip", self.tmp / "unpacked"
        dest.mkdir()
        name = "Cemu_2.6/resources/ar/‏‏cemu.mo"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("Cemu_2.6/Cemu.exe", "exe")
            z.writestr(name, "translation")
        with mock.patch.object(self.core, "check", side_effect=AssertionError("a zip must not go through tar")):
            self.core._unpack(archive, dest, "Cemu")
        self.assertEqual((dest / "Cemu_2.6/Cemu.exe").read_text(), "exe")
        self.assertEqual((dest / name).read_text(), "translation")

    def test_a_broken_zip_is_reported_as_a_failed_unpack(self):
        archive = self.tmp / "broken.zip"
        archive.write_text("not a zip")
        with self.assertRaises(self.core.SuiteError):
            self.core._unpack(archive, self.tmp, "Cemu")

    def test_a_release_without_the_program_changes_nothing(self):
        self.enable(1)
        with mock.patch.object(self.core, "check", lambda cmd, what, **kw: touch(Path(cmd[-1]) / "readme.txt")):
            with self.assertRaises(self.core.SuiteError):
                self.enable(2)
        self.assertEqual((self.folder() / "Dolphin.exe").read_text(), "release 1")

    def install(self, c, files, version=1, old=None):
        folder = self.tmp / "share/programs" / c.key
        for name, text in files.items():
            touch(folder / name, text)
        self.core.Release.make_portable(c, folder, old)
        return folder

    def test_retroarch_links_each_data_folder_and_carries_its_cfg_across_updates(self):
        spec = self.core.Spec("release", dest="{share}/programs/retroarch", portable=("", ("saves", "system")), keep=("retroarch.cfg",))
        c = self.core.Component("retroarch", "RetroArch", "", "Programs", linux=spec, windows=spec)
        with mock.patch.dict(
            self.core.PORTABLE_SEEDS, {"retroarch": lambda data: touch(data / "retroarch.cfg", 'savefile_directory = "C:\\Owner\\saves"\n')}
        ):
            folder = self.install(c, {"retroarch.exe": "", "system/shipped.bin": "ship"})
        cfg = (folder / "retroarch.cfg").read_text()
        # The owner's folders are never used by the suite's copy
        self.assertIn('savefile_directory = ":\\saves"', cfg)
        self.assertNotIn("Owner", cfg)
        self.assertTrue(self.core._is_link(folder / "saves"))
        # What the release ships in a linked folder joins the data, never replacing what is there
        self.assertEqual((self.data_of("retroarch") / "system/shipped.bin").read_text(), "ship")
        (folder / "retroarch.cfg").write_text(cfg + 'video_fullscreen = "true"\n')
        old = folder.rename(folder.with_name("retroarch.old"))
        new = self.install(c, {"retroarch.exe": ""}, old=old)
        self.assertIn("video_fullscreen", (new / "retroarch.cfg").read_text())

    def test_retroarch_always_has_its_own_cfg_so_it_never_reads_the_owners(self):
        spec = self.core.Spec("release", dest="{share}/programs/retroarch", portable=("", ("saves",)), keep=("retroarch.cfg",))
        c = self.core.Component("retroarch", "RetroArch", "", "Programs", linux=spec, windows=spec)
        with mock.patch.dict(self.core.PORTABLE_SEEDS, {"retroarch": lambda data: None}):
            folder = self.install(c, {"retroarch.exe": ""})
        self.assertIn('libretro_directory = ":\\cores"', (folder / "retroarch.cfg").read_text())

    def test_pcsx2_marker_names_its_data_folder(self):
        spec = self.core.Spec("release", dest="{share}/programs/pcsx2", portable=("portable.txt", "data", "data"))
        c = self.core.Component("pcsx2", "PCSX2", "", "Programs", linux=spec, windows=spec)
        with mock.patch.dict(self.core.PORTABLE_SEEDS, {"pcsx2": lambda data: touch(data / "memcards/Mcd001.ps2", "card")}):
            folder = self.install(c, {"pcsx2-qt.exe": ""})
        self.assertEqual((folder / "portable.txt").read_text(), "data")
        self.assertEqual((folder / "data/memcards/Mcd001.ps2").read_text(), "card")

    def data_of(self, key):
        return self.tmp / "share/program-data" / key

    def cemu(self):
        spec = self.core.Spec("release", dest="{share}/programs/cemu", portable=("", "portable"))
        return self.core.Component("cemu", "Cemu", "", "Programs", linux=spec, windows=spec)

    def owner_cemu(self, mlc):
        import emulator_settings as es

        roaming = self.tmp / "Roaming"
        touch(roaming / "Cemu/settings.xml", f"<content>\n    <mlc_path>{mlc}</mlc_path>\n</content>\n")
        touch(Path(mlc) / "usr/save/00050000/101a0e00/user/80000001/game.sav", "owner save")
        return roaming, mock.patch.object(es, "APPDATA", roaming), mock.patch.object(self.core, "_shared_exe", return_value=None)

    def mlc_of(self, folder):
        import emulator_settings as es

        return es.xml_get((folder / "portable/settings.xml").read_text(), "mlc_path")

    # The seed once copied the owner's settings.xml as it was, so the suite's Cemu and save sync kept using the owner's mlc
    # folder. Now only the mlc folder comes, and the suite's own settings.xml names it
    def test_cemu_seeded_from_the_owners_copy_keeps_its_saves_in_its_own_mlc_folder(self):
        roaming, appdata, shared = self.owner_cemu(str(self.tmp / "Roaming/Cemu/mlc01"))
        with appdata, shared:
            folder = self.install(self.cemu(), {"Cemu.exe": ""})
        own = folder / "portable/mlc01"
        self.assertFalse((folder / "portable/settings.xml").exists())
        self.assertEqual((own / "usr/save/00050000/101a0e00/user/80000001/game.sav").read_text(), "owner save")
        self.assertIn(str(roaming / "Cemu/mlc01"), (roaming / "Cemu/settings.xml").read_text())
        self.assertTrue((roaming / "Cemu/mlc01/usr/save/00050000/101a0e00/user/80000001/game.sav").exists())

    def test_cemu_takes_a_copy_of_an_owners_mlc_folder_kept_elsewhere(self):
        mlc = self.tmp / "D/WiiU/mlc"
        _, appdata, shared = self.owner_cemu(str(mlc))
        with appdata, shared:
            folder = self.install(self.cemu(), {"Cemu.exe": ""})
            self.assertFalse((folder / "portable/settings.xml").exists())
            self.assertEqual((folder / "portable/mlc01/usr/save/00050000/101a0e00/user/80000001/game.sav").read_text(), "owner save")
            self.assertEqual((mlc / "usr/save/00050000/101a0e00/user/80000001/game.sav").read_text(), "owner save")
            # An update runs the fix again and finds nothing to change
            self.core.Release.make_portable(self.cemu(), folder)
        self.assertFalse((folder / "portable/settings.xml").exists())

    # Copies an older suite seeded with the owner's settings start from their own settings once, keeping every save
    def test_settings_copied_by_an_older_suite_go_once_and_saves_stay(self):
        import emulator_settings as es

        data = self.tmp / "share/program-data/dolphin"
        touch(data / "Config/Dolphin.ini", "[Core]\nowner=1\n")
        touch(data / "GC/USA/Card A/save.gci", "card")
        touch(data / "GameSettings/GALE01.ini", "cheat")
        outside = str(self.tmp / "elsewhere/Dolphin.ini")
        record = {str(data / "Config/Dolphin.ini"): {"style": "ini", "keys": {}}, outside: {"style": "ini", "keys": {}}, "on": True}
        with mock.patch.object(es, "RECORD", self.tmp / "record.json"):
            es.write_json(es.RECORD, record)
            folder = self.install(self.c, {"Dolphin.exe": ""})
            self.assertEqual(list((data / "Config").iterdir()), [])
            self.assertEqual((data / "GC/USA/Card A/save.gci").read_text(), "card")
            self.assertTrue((data / "GameSettings/GALE01.ini").exists())
            self.assertTrue((data / self.core.OWN_SETTINGS).exists())
            self.assertEqual(set(es.read_json(es.RECORD)), {outside, "on"})
            # Done once: settings made since stay
            touch(data / "Config/Dolphin.ini", "[Core]\nmine=1\n")
            self.core.Release.make_portable(self.c, folder)
        self.assertTrue((data / "Config/Dolphin.ini").exists())
        self.assertFalse(self.core.settings_to_reset(self.c))

    # Emulator settings resets an installed copy outside an install, so RetroArch still gets its own folders
    def test_a_reset_outside_an_install_keeps_retroarch_on_its_own_folders(self):
        spec = self.core.Spec("release", dest="{share}/programs/retroarch", portable=("", ("saves",)), keep=("retroarch.cfg",))
        retroarch = self.core.Component("retroarch", "RetroArch", "", "Programs", linux=spec, windows=spec)
        folder = self.install(retroarch, {"retroarch.exe": ""})
        (self.tmp / "share/program-data/retroarch" / self.core.OWN_SETTINGS).unlink()
        touch(folder / "retroarch.cfg", 'savefile_directory = "C:\\owner"\n')
        self.core.reset_seeded_settings(retroarch)
        self.assertIn('savefile_directory = ":\\saves"', (folder / "retroarch.cfg").read_text())

    def test_a_new_copy_is_marked_as_starting_from_its_own_settings(self):
        self.install(self.c, {"Dolphin.exe": ""})
        self.assertTrue((self.tmp / "share/program-data/dolphin" / self.core.OWN_SETTINGS).exists())
        self.assertFalse(self.core.settings_to_reset(self.c))

    def test_retroarch_and_cemu_lose_the_owners_settings_but_keep_their_folders(self):
        spec = self.core.Spec("release", dest="{share}/programs/retroarch", portable=("", ("saves", "config")), keep=("retroarch.cfg",))
        retroarch = self.core.Component("retroarch", "RetroArch", "", "Programs", linux=spec, windows=spec)
        data = self.tmp / "share/program-data/retroarch"
        touch(data / "retroarch.cfg", 'savefile_directory = "C:\\owner"\n')
        touch(data / "config/Snes9x/Snes9x.opt", "owner")
        touch(data / "saves/a.srm", "save")
        folder = self.install(retroarch, {"retroarch.exe": "", "retroarch.cfg": "owner"})
        # Only the suite's own folder lines are written back
        self.assertNotIn("owner", (folder / "retroarch.cfg").read_text())
        self.assertIn('savefile_directory = ":\\saves"', (folder / "retroarch.cfg").read_text())
        self.assertFalse((data / "config/Snes9x").exists())
        # The program's link to the config folder still leads somewhere
        self.assertTrue((folder / "config").is_dir())
        self.assertEqual((data / "saves/a.srm").read_text(), "save")

        chosen = self.tmp / "E/games/mlc01"
        cemu = self.cemu()
        data = self.tmp / "share/program-data/cemu"
        touch(data / "settings.xml", f"<content>\n    <mlc_path>{chosen}</mlc_path>\n    <fullscreen>owner</fullscreen>\n</content>\n")
        touch(data / "controllerProfiles/controller0.xml", "owner")
        touch(data / "mlc01/usr/save/a.bin", "save")
        folder = self.install(cemu, {"Cemu.exe": ""})
        self.assertEqual(self.mlc_of(folder), str(chosen))
        self.assertNotIn("owner", (data / "settings.xml").read_text())
        self.assertEqual(list((data / "controllerProfiles").iterdir()), [])
        self.assertEqual((data / "mlc01/usr/save/a.bin").read_text(), "save")

    def test_cemu_leaves_an_mlc_folder_chosen_for_the_suites_copy_alone(self):
        chosen = str(self.tmp / "E/games/mlc01")
        _, appdata, shared = self.owner_cemu(str(self.tmp / "Roaming/Cemu/mlc01"))
        seed = {"cemu": lambda data: touch(data / "settings.xml", f"<content>\n    <mlc_path>{chosen}</mlc_path>\n</content>\n")}
        with appdata, shared, mock.patch.dict(self.core.PORTABLE_SEEDS, seed):
            folder = self.install(self.cemu(), {"Cemu.exe": ""})
        self.assertEqual(self.mlc_of(folder), chosen)

    def test_a_winget_copy_counts_only_when_the_suite_installed_it(self):
        spec = self.core.Spec("release", dest="{share}/programs/cemu", portable=("", "portable"), legacy_winget="Cemu.Cemu")
        c = self.core.Component("cemu", "Cemu", "", "Programs", linux=spec, windows=spec)
        with mock.patch.object(self.core, "installed_packages", return_value={"Cemu.Cemu"}):
            with mock.patch.object(self.core, "existed_before", return_value=False):
                self.assertTrue(self.core.Release.state(c))
            with mock.patch.object(self.core, "existed_before", return_value=True):
                self.assertFalse(self.core.Release.state(c))
        calls = []
        with (
            mock.patch.object(self.core, "winget_listed", return_value=True),
            mock.patch.object(self.core.Winget, "change", side_effect=lambda cmd, what, **kw: calls.append(cmd)),
        ):
            with mock.patch.object(self.core, "existed_before", return_value=True):
                self.core.Release.release_winget(c)
            self.assertEqual(calls, [])
            with mock.patch.object(self.core, "existed_before", return_value=False):
                self.core.Release.release_winget(c)
            self.assertEqual(calls[0][:4], ["winget", "uninstall", "--id", "Cemu.Cemu"])
        # Switching off the suite's copy never touches the owner's, so it needs no warning
        self.assertIsNone(self.core.Release.change(c, "disable"))

    def test_settings_and_saves_follow_the_suite_copies(self):
        import emulator_settings as es

        programs, data = self.tmp / "share/programs", self.tmp / "share/program-data"
        with mock.patch.object(es, "PROGRAMS", programs), mock.patch.object(es, "PROGRAM_DATA", data):
            self.assertNotEqual(es.pcsx2_dir(), data / "pcsx2")
            touch(programs / "pcsx2/portable.txt", "data")
            (programs / "azahar/user").mkdir(parents=True)
            touch(programs / "retroarch/retroarch.exe")
            self.assertEqual(es.pcsx2_dir(), data / "pcsx2")
            self.assertNotEqual(es.pcsx2_dir(shared=True), data / "pcsx2")
            self.assertEqual(es.azahar_ini(), data / "azahar/config/qt-config.ini")
            self.assertNotEqual(es.azahar_ini(shared=True).parent.parent, data / "azahar")
        with mock.patch.object(es, "SUITE_RETROARCH", programs / "retroarch"):
            self.assertEqual(es.retroarch_dir(), programs / "retroarch")
            self.assertEqual(es.retroarch_dir(shared=True), es.RETROARCH)

    # On 20 November 2026 save sync brought RetroArch saves into C:\RetroArch-Win64 minutes after the owner uninstalled
    # that RetroArch, recreating the folder they had removed
    def test_save_sync_only_writes_where_an_emulator_is_installed(self):
        import emulator_settings as es
        import save_sync

        finder = mock.Mock(side_effect=lambda name: r"C:\x\retroarch.exe" if name == "retroarch.exe" else None)
        with (
            mock.patch.object(steam_games, "find_exe", finder),
            mock.patch.object(es, "dolphin_dir", return_value=self.tmp / "dolphin"),
            mock.patch.object(es, "azahar_ini", return_value=self.tmp / "azahar/config/qt-config.ini"),
            mock.patch.object(es, "retroarch_dir", return_value=self.tmp / "retroarch"),
            mock.patch.object(save_sync, "pcsx2_paths", return_value=(None, self.tmp / "pcsx2/memcards")),
        ):
            sets = save_sync.windows_sets()
        self.assertEqual([s[0] for s in sets], ["retroarch"])
        finder.cache_clear.assert_called_once()

    def test_restarting_the_suites_copy_never_closes_the_owners(self):
        Proc = restart.Proc
        table = {
            1: Proc(1, 0, "explorer.exe", command="explorer.exe", path=r"C:\Windows\explorer.exe"),
            2: Proc(2, 1, "mapper.exe", command="mapper.exe", path=r"C:\Program Files\Mapper\bin\mapper.exe"),
            3: Proc(3, 1, "mapper.exe", command="mapper.exe", path=r"C:\Share\programs\mapper\bin\mapper.exe"),
            4: Proc(4, 1, "mapper.exe", command="mapper.exe", path=""),
        }
        own = restart.Target("Mapper", exes=("mapper.exe",), folder=r"C:\Share\programs\mapper")
        self.assertEqual([r.root for r in restart.find_windows(own, table)], [3])
        anywhere = restart.Target("Mapper", exes=("mapper.exe",))
        self.assertEqual(sorted(r.root for r in restart.find_windows(anywhere, table)), [2, 3, 4])

    def test_a_download_that_fails_its_checksum_changes_nothing(self):
        self.enable(1)
        spec = self.core.Spec(**{**self.spec.__dict__, "checksum": True})
        self.c = self.core.Component("dolphin", "Dolphin", "", "Programs", linux=spec, windows=spec)

        def fake_download(url, dest, **kw):
            touch(Path(dest), "0" * 64 if url.endswith(".sha256") else "zip")

        with mock.patch.object(self.core, "download", fake_download), self.assertRaises(self.core.SuiteError):
            self.enable(2)
        self.assertEqual((self.folder() / "Dolphin.exe").read_text(), "release 1")

    def test_seeding_copies_data_never_program_files(self):
        shared = self.tmp / "owner-melonds"
        for name in ("melonDS.exe", "melonDS.toml", "rtc.bin", "Qt6Core.dll"):
            touch(shared / name)
        data = self.tmp / "seeded"
        data.mkdir()
        self.core._seed_copy(shared, data, self.core.MELONDS_DATA)
        self.assertEqual(sorted(p.name for p in data.iterdir()), ["rtc.bin"])

    # Azahar's leak was in every emulator's first copy: only game data comes from the owner's copies, never settings
    def test_no_emulator_brings_the_owners_settings(self):
        import emulator_settings as es

        owner = {
            "dolphin": (
                "Config/Dolphin.ini",
                "Config/GCPadNew.ini",
                "GC/USA/Card A/save.gci",
                "Wii/title/save.bin",
                "GameSettings/GALE01.ini",
                "StateSaves/a.s01",
            ),
            "pcsx2": ("inis/PCSX2.ini", "inputprofiles/pad.ini", "gamesettings/SLUS.ini", "bios/scph.bin", "memcards/Mcd001.ps2", "cheats/a.pnach"),
            "cemu": (
                "settings.xml",
                "controllerProfiles/controller0.xml",
                "network_services.xml",
                "mlc01/usr/save/a.bin",
                "keys.txt",
                "graphicPacks/a/rules.txt",
            ),
            "retroarch": ("retroarch.cfg", "config/Snes9x/Snes9x.opt", "remaps/Snes9x/a.rmp", "saves/a.srm", "states/a.state", "system/bios.bin"),
        }
        kept = {
            "dolphin": ["GC", "GameSettings", "StateSaves", "Wii"],
            "pcsx2": ["bios", "cheats", "memcards"],
            "cemu": ["graphicPacks", "keys.txt", "mlc01"],
            "retroarch": ["saves", "states", "system"],
        }
        for name, files in owner.items():
            shared, data = self.tmp / f"owner-{name}", self.tmp / f"seeded-{name}"
            for f in files:
                touch(shared / f)
            data.mkdir()
            with (
                mock.patch.object(es, "dolphin_shared_dir", return_value=shared),
                mock.patch.object(es, "pcsx2_dir", return_value=shared),
                mock.patch.object(es, "retroarch_dir", return_value=shared),
                mock.patch.object(self.core, "_shared_cemu_dir", return_value=shared),
            ):
                getattr(self.core, f"_seed_{name}")(data)
            self.assertEqual(sorted(p.name for p in data.iterdir()), kept[name], name)

    # Saves and installed games in an mlc folder the owner moved come along as the copy's own
    def test_a_moved_cemu_mlc_folder_is_copied_in(self):
        shared, moved, data = self.tmp / "owner-cemu", self.tmp / "games/mlc", self.tmp / "seeded-cemu"
        touch(moved / "usr/save/00050000/a.bin", "save")
        touch(shared / "settings.xml", f"<content>\n    <mlc_path>{moved}</mlc_path>\n</content>\n")
        data.mkdir()
        with mock.patch.object(self.core, "_shared_cemu_dir", return_value=shared):
            self.core._seed_cemu(data)
        self.assertEqual((data / "mlc01/usr/save/00050000/a.bin").read_text(), "save")
        self.assertFalse((data / "settings.xml").exists())

    # Options the owner turned on in their Azahar, such as its console window, once showed up in the suite's
    def test_azahar_brings_the_owners_saves_but_not_their_settings(self):
        import emulator_settings as es

        shared, data = self.tmp / "owner-azahar", self.tmp / "seeded-azahar"
        for name in ("config/qt-config.ini", "config/custom/0004.ini", "sdmc/save", "nand/data", "sysdata/keys.txt", "cheats/0004.txt"):
            touch(shared / name)
        data.mkdir()
        with mock.patch.object(es, "azahar_ini", return_value=shared / "config/qt-config.ini"):
            self.core._seed_azahar(data)
        self.assertEqual(sorted(p.name for p in data.iterdir()), ["cheats", "nand", "sdmc", "sysdata"])
        # The renderer options come from the suite, the same ones on both systems
        wanted, linux = es.azahar_files()[0][2], (HERE.parents[1] / "linux/emulators/qt-config.ini").read_text(encoding="utf-8")
        for section, key in (("Renderer", "graphics_api"), ("Renderer", "async_shader_compilation"), ("Layout", "layout_option")):
            self.assertEqual(wanted[section, key], es.read_value(linux, section, key, "qt"))
        wanted, linux = (
            es.melonds_files(self.tmp / "melonDS.exe")[0][2],
            (HERE.parents[1] / "linux/emulators/melonDS.toml").read_text(encoding="utf-8"),
        )
        for key in ("ScreenSizing", "ScreenLayout"):
            self.assertEqual(wanted["Instance0.Window0", key], es.read_value(linux, "Instance0.Window0", key, "toml"))
        # Windows stays at Azahar's own resolution without an NVIDIA card
        with mock.patch.object(es, "nvidia_gpu", return_value=False):
            self.assertNotIn(("Renderer", "resolution_factor"), es.azahar_files()[0][2])

    # A config the suite starts from nothing has the profiles count, so Azahar keeps the pad instead of its keyboard defaults
    def test_azahar_from_no_config_keeps_the_pad(self):
        import emulator_settings as es

        ini, record = self.tmp / "azahar/config/qt-config.ini", {}
        with mock.patch.object(es, "azahar_ini", return_value=ini):
            for path, style, wanted in es.azahar_files():
                es.patch_file(path, style, wanted, record)
        text = ini.read_text(encoding="utf-8")
        self.assertEqual(es.read_value(text, "Controls", "profiles\\size", "qt"), "1")
        self.assertIsNone(es.read_value(text, "Controls", "profiles\\size\\default", "qt"))
        self.assertIn("engine:sdl", es.read_value(text, "Controls", "profiles\\1\\button_a", "qt"))
        # Azahar's own count stays, and switching the settings off leaves the profiles Azahar saved under it
        ini.write_text(es.set_value(text, "Controls", "profiles\\size", "2", "qt"), encoding="utf-8")
        with mock.patch.object(es, "azahar_ini", return_value=ini):
            self.assertNotIn(("Controls", "profiles\\size"), es.azahar_files()[0][2])
        es.restore_file(ini, {**record[str(ini)], "created": False})
        self.assertEqual(es.read_value(ini.read_text(encoding="utf-8"), "Controls", "profiles\\size", "qt"), "2")

    def test_removing_a_program_never_deletes_through_its_data_link(self):
        self.enable(1)
        self.core._remove_program(self.folder(), strict=True)
        self.assertTrue((self.data() / "GC/USA/Card A/save.gci").exists())

    def test_couch_games_find_the_suite_copy_before_the_path(self):
        import steam_games

        programs = self.tmp / "share/programs"
        touch(programs / "dolphin/Dolphin.exe")
        touch(programs / "dolphin.old/Dolphin.exe")
        steam_games.find_exe.cache_clear()
        self.addCleanup(steam_games.find_exe.cache_clear)
        with (
            mock.patch.object(steam_games, "WINDOWS", True),
            mock.patch.object(steam_games, "PROGRAMS", programs),
            mock.patch.object(steam_games, "which", return_value=r"C:\Owner\Dolphin.exe"),
        ):
            # find_exe gives Windows paths, which a Linux test runner compares by their text
            self.assertEqual(steam_games.find_exe("Dolphin.exe").replace("\\", "/"), (programs / "dolphin/Dolphin.exe").as_posix())

    # Every profile a game's file names is placed, and Windows and Linux cover the same games and players
    def test_sideways_wii_games_name_profiles_the_suite_places(self):
        import emulator_settings as es
        import suite_core

        record, folder = {}, self.tmp / "dolphin"
        for path, style, wanted in es.sideways_files(folder):
            es.patch_file(path, style, wanted, record)
        shipped = Path(suite_core.__file__).resolve().parents[2] / "linux/emulators"
        placed = {name: rel for name, rel, _ in suite_core.SETTINGS_FILES if name}
        for game in es.SIDEWAYS_GAMES:
            here = (folder / f"GameSettings/{game}.ini").read_text()
            there = (shipped / f"{game}.ini").read_text()
            self.assertTrue(placed[f"{game}.ini"].endswith(f"/data/dolphin-emu/GameSettings/{game}.ini"))
            for n in ("1", "2"):
                self.assertIn(f"WiimoteProfile{n} = htpc-sideways-{n}", here)
                self.assertIn(f"WiimoteProfile{n} = htpc-sideways-{n}", there)
                name = f"htpc-sideways-{n}.ini"
                self.assertTrue(placed[name].endswith(f"/htpc/config/dolphin-emu/Profiles/Wiimote/{name}"))
                for profile in (folder / "Config/Profiles/Wiimote" / name, shipped / name):
                    text = profile.read_text()
                    self.assertTrue(text.startswith("[Profile]"))
                    self.assertIn("Options/Sideways Wiimote = True", text)
                    self.assertIn("Extension = None", text)
        for path, saved in record.items():
            es.restore_file(path, saved)
        self.assertEqual([p for p in folder.rglob("*") if p.is_file()], [])

    def test_settings_written_into_a_folder_the_suite_stopped_using_are_put_back(self):
        import emulator_settings as es

        owner_ini = self.tmp / "owner/Dolphin.ini"
        touch(owner_ini, "[Core]\nCPUThread = False\n")
        record_path = self.tmp / "record.json"
        record = {}
        es.patch_file(owner_ini, "ini", {("Core", "CPUThread"): "True"}, record)
        record["on"] = True
        es.write_json(record_path, record)
        suite_ini = self.tmp / "suite/Dolphin.ini"
        with (
            mock.patch.object(es, "RECORD", record_path),
            mock.patch.object(es, "dolphin_files", return_value=[(suite_ini, "ini", {("Core", "CPUThread"): "True"})]),
        ):
            es.apply(lambda name: name if name == "Dolphin.exe" else None, {})
        self.assertIn("CPUThread = False", owner_ini.read_text())
        self.assertIn("CPUThread = True", suite_ini.read_text())
        self.assertNotIn(str(owner_ini), es.read_json(record_path))


@unittest.skipUnless(os.name == "posix", "the X11 relay is Linux only")
class X11Relay(unittest.TestCase):
    # One connection nobody reads must not stop the replies on another, which froze melonDS (BUG-43)
    def test_unread_connection_does_not_block_others(self):
        import socket
        import threading

        relay = Path(__file__).resolve().parents[3] / "linux/bin/htpc-x11-relay"
        folder = tempfile.mkdtemp(dir="/tmp")
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        server = socket.socket(socket.AF_UNIX)
        self.addCleanup(server.close)
        server.bind(f"{folder}/X7")
        server.listen(4)

        def answer(conn):
            try:
                while message := conn.recv(4096):
                    conn.sendall(b"F" * (8 << 20) if message == b"flood" else b"re:" + message)
            except OSError:
                pass

        def accept():
            while True:
                try:
                    threading.Thread(target=answer, args=(server.accept()[0],), daemon=True).start()
                except OSError:
                    return

        threading.Thread(target=accept, daemon=True).start()
        boot = (
            "import importlib.machinery as M, importlib.util as U, sys\n"
            "l = M.SourceFileLoader('r', sys.argv[1]); s = U.spec_from_loader('r', l); m = U.module_from_spec(s)\n"
            "l.exec_module(m); m.SOCKETS = sys.argv[2]; sys.argv = ['r', sys.argv[3]]; sys.exit(m.main())\n"
        )
        args = [sys.executable, "-I", "-c", boot, str(relay), folder, str(os.getpid())]
        proc = subprocess.Popen(args, env={**os.environ, "DISPLAY": ":7"}, stdout=subprocess.PIPE, text=True)
        self.addCleanup(proc.wait, 5)
        self.addCleanup(proc.terminate)
        number = proc.stdout.readline().strip()
        self.addCleanup(proc.stdout.close)
        clients = []
        for _ in range(2):
            client = socket.socket(socket.AF_UNIX)
            self.addCleanup(client.close)
            client.settimeout(3)
            client.connect(f"{folder}/X{number}")
            clients.append(client)
        clients[0].sendall(b"flood")
        time.sleep(0.5)
        clients[1].sendall(b"ping")
        self.assertEqual(clients[1].recv(16), b"re:ping")


class SyncNotices(unittest.TestCase):
    def setUp(self):
        import sync_notices

        self.sn = sync_notices
        self.w = sync_notices.Watcher(now=1000)

    def tick(self, now, progress=None, alive=True, stream=None, unsynced=None, playing=False, reminded=None):
        return self.w.tick(now, progress, alive, stream, unsynced, playing, {} if reminded is None else reminded)

    def test_a_quick_sync_stays_quiet_and_one_that_moves_saves_shows_and_ends(self):
        quick = {"pid": 1, "started": 1000, "checked": 3, "total": 9}
        self.assertEqual(self.tick(1002, quick), [])
        moving = {**quick, "pushed": 1}
        shown = self.tick(1003, moving)
        self.assertEqual((shown[0]["title"], shown[0]["percent"]), ("Syncing saves", 33))
        self.assertEqual(shown[0]["body"], "3 of 9 saves checked, 1 sent.")
        done = {**moving, "done": 1004, "pulled": 2}
        self.assertEqual(self.tick(1004, done, alive=False)[0]["body"], "1 sent, 2 brought in.")
        self.assertEqual(self.tick(1006, done, alive=False), [])

    def test_the_check_before_a_game_and_syncs_during_a_game_show_nothing(self):
        p = {"pid": 1, "started": 1000, "pushed": 1, "total": 1}
        self.assertEqual(self.tick(1020, {**p, "before_game": True}), [])
        self.assertEqual(self.tick(1020, p, playing=True), [])

    def test_a_progress_notice_closes_when_its_sync_dies(self):
        p = {"pid": 1, "started": 1000, "pushed": 1, "total": 1}
        self.tick(1001, p)
        self.assertEqual(self.tick(1003, p, alive=False), [{"key": "saves", "close": True}])

    def test_a_download_shows_size_speed_and_time_left_and_ends_once_kept(self):
        gb = 1 << 30
        game = {"game": "Melee.iso", "system": "GC ROMs", "copying": True, "total": 2 * gb}
        self.tick(1000, stream={"games": [{**game, "done": 0}]})
        shown = self.tick(1010, stream={"games": [{**game, "done": gb // 2}]})
        self.assertEqual(shown[0]["title"], "Downloading Melee")
        self.assertEqual(shown[0]["body"], "512 MB of 2.0 GB, 51 MB/s, about 1 min left.")
        self.assertEqual(shown[0]["buttons"], [("pause", "Pause downloads")])
        paused = self.tick(1012, stream={"games": [{**game, "done": gb // 2}], "paused": True})
        self.assertEqual(paused[0]["buttons"], [("resume", "Resume downloads")])
        done = self.tick(1100, stream={"games": [], "kept": [{"game": "Melee.iso"}]})
        self.assertEqual(done[0]["title"], "Downloaded Melee")

    def test_a_download_while_a_game_runs_waits_for_the_game(self):
        game = {"game": "Melee.iso", "copying": True, "total": 100, "done": 10}
        self.assertEqual(self.tick(1000, stream={"games": [game]}, playing=True), [])
        self.assertEqual(self.tick(1002, stream={"games": [game]})[0]["key"], "copy:Melee.iso")

    def test_the_share_going_away_and_coming_back_each_say_so_once(self):
        away = {"time": 1001, "offline": True, "games": {"kart.nds": {"files": 1}}}
        told = self.tick(1002, unsynced=away)
        self.assertEqual(told[0]["title"], "Saves are waiting on this PC")
        self.assertEqual(self.tick(1004, unsynced=away)[0]["key"], "remind")
        self.assertEqual(self.tick(1006, unsynced=away), [])
        back = self.tick(1008, unsynced={"time": 1007, "offline": False, "games": {}})
        self.assertEqual(back[0]["title"], "All saves synced")

    def test_reminders_come_after_the_first_sync_then_daily_per_game(self):
        old = {"time": 900, "games": {"kart.nds": {"files": 1, "changed": 800}}}
        reminded = {}
        self.assertEqual(self.tick(1010, unsynced=old, reminded=reminded), [])
        fresh = {**old, "time": 1020}
        told = self.tick(1030, unsynced=fresh, reminded=reminded)
        self.assertEqual((told[0]["title"], told[0]["body"]), ("Kart hasn't synced", "The newest saves of Kart are only on this PC."))
        self.assertEqual(told[0]["buttons"], [("sync", "Sync now"), ("details", "Show details")])
        self.assertEqual(self.tick(5000, unsynced=fresh, reminded=reminded), [])
        later = 1030 + self.sn.REMIND_HOURS * 3600
        self.assertEqual(self.tick(later, unsynced=fresh, reminded=reminded)[0]["key"], "remind")
        # With no sync after the tray starts, the reminder still comes after a while
        w = self.sn.Watcher(now=1000)
        self.assertEqual(w.tick(1000 + self.sn.LOGIN_WAIT, None, False, None, old, False, {})[0]["key"], "remind")

    def test_several_games_are_named_up_to_three(self):
        games = {f"{n}.nds": {"files": 1} for n in ("a", "b", "c", "d", "e")}
        told = self.tick(1030, unsynced={"time": 1020, "games": games})
        self.assertEqual(told[0]["title"], "5 games haven't synced")
        self.assertIn("A, B, C and 2 more", told[0]["body"])

    def test_notifications_update_in_place_and_quote_their_text(self):
        calls = []

        def run(cmd, **_):
            calls.append(cmd)
            return mock.Mock(stdout="(uint32 42,)\n")

        with (
            mock.patch.object(self.sn, "WINDOWS", False),
            mock.patch.object(self.sn.shutil, "which", return_value="/usr/bin/gdbus"),
            mock.patch.object(self.sn.subprocess, "run", side_effect=run),
        ):
            n = self.sn.Notifier()
            n.show(self.sn.notice("copy:1942.nes", "Downloading 1942", "Mario's game", 50, [("pause", "Pause downloads")]))
            n.show(self.sn.notice("copy:1942.nes", "Downloading 1942", "more", 60))
            n.show({"key": "copy:1942.nes", "close": True})
        first, second, closing = calls
        self.assertIn("'Downloading 1942'", first)
        self.assertIn("'Mario\\'s game'", first)
        self.assertIn("uint32 0", first)
        self.assertIn("{'value': <int32 50>}", first)
        self.assertIn("['pause', 'Pause downloads']", first)
        self.assertIn("uint32 42", second)
        self.assertIn("org.freedesktop.Notifications.CloseNotification", closing)

    def test_without_gdbus_the_tray_shows_a_job_s_first_and_last_notice(self):
        tray = mock.Mock()
        tray.isVisible.return_value = True
        with mock.patch.object(self.sn.shutil, "which", return_value=None):
            n = self.sn.Notifier(tray)
            for percent in (10, 20, 30):
                n.show(self.sn.notice("saves", "Syncing saves", f"{percent}", percent))
            n.show(self.sn.notice("saves", "Saves synced", "1 sent.", expire=5000))
        self.assertEqual([c.args[0] for c in tray.showMessage.call_args_list], ["Syncing saves", "Saves synced"])


if __name__ == "__main__":
    unittest.main()
