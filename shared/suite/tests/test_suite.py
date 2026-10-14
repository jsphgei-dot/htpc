# Unit tests for the shared suite code that run on Linux or Windows with python -m unittest
import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import rom_links  # noqa: E402
import steam_games  # noqa: E402
import vdf  # noqa: E402


def touch(path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class RomLinks(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.share = self.tmp / "share"
        self.roms = self.tmp / "roms"
        for rel in ("NDS ROMs/Kart/KART_01.nds", "NDS ROMs/DSi_Bios/b.nds", "Wii U ROMs/Game A [Game] [1]/title.tmd",
                    "Wii U ROMs/Game A [Update] [2]/title.tmd", "GBA ROMs/Zelda.gba", "GBA ROMs/readme.txt"):
            touch(self.share / rel)

    def conf(self, **extra):
        conf = {"share": str(self.share), "roms": str(self.roms), "skip": [], "renames": {}, "rule": [
            {"folder": "NDS ROMs", "system": "nds", "match": ["*.nds"], "recursive": True, "name": "folder", "exclude": ["DSi_Bios"]},
            {"folder": "Wii U ROMs", "system": "wiiu/roms", "dirs": "title.tmd", "match": ["*[[]Game]*"]},
            {"folder": "GBA ROMs", "system": "gba", "match": ["*.gba"]},
        ]}
        conf.update(extra)
        return conf

    def names(self, conf):
        return {os.path.relpath(link, self.roms).replace(os.sep, "/") for link in rom_links.plan(conf)}

    def test_rules_pick_games_and_clean_names(self):
        self.assertEqual(self.names(self.conf()), {"nds/Kart.nds", "wiiu/roms/Game A", "gba/Zelda.gba"})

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
        rom_links.apply(conf)
        self.assertFalse(os.path.lexists(self.roms / "gba/Zelda.gba"))
        self.assertEqual((self.roms / "gba/Hand.gba").read_text(), "x")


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

    def test_missing_windows_program_skips_the_shortcut(self):
        with mock.patch.object(steam_games, "find_exe", return_value=None):
            self.assertIsNone(steam_games.fill('"{exe:Dolphin.exe}"', {}))

    def test_clean_title_for_search(self):
        self.assertEqual(steam_games.clean_title("Legend of Zelda, The - Majora's Mask (U) [!]"), "The Legend of Zelda - Majora's Mask")

    def test_manifest_pins_resolve(self):
        m = steam_games.load_manifest(HERE / "steam-games.toml")
        appids = [e["appid"] for e in m["game"] + m["app"]]
        self.assertEqual(len(appids), len(set(appids)))
        for g in m["game"]:
            self.assertIn(g["system"], m["systems"])


class WindowsComponents(unittest.TestCase):
    def load_as(self, platform):
        with mock.patch.object(sys, "platform", platform):
            import suite_common
            import suite_core

            importlib.reload(suite_common)
            return importlib.reload(suite_core)

    def tearDown(self):
        import suite_common
        import suite_core

        importlib.reload(suite_common)
        importlib.reload(suite_core)

    def test_windows_parts(self):
        core = self.load_as("win32")
        self.assertTrue(core.WINDOWS)
        keys = set(core.BY_KEY)
        self.assertTrue({"retroarch", "dolphin", "srm", "rom-share", "rom-links", "steam-games", "l3r3-quit", "steam-autostart"} <= keys)
        self.assertFalse({"autologin", "usb-wake", "emudeck-couch", "phone-screen", "es-de"} & keys)
        self.assertEqual(core.BY_KEY["dolphin"].spec.kind, "winget")
        kiosk = core.dest_path(core.BY_KEY["youtube-tv-kiosk"].spec.files[0][1])
        self.assertEqual(kiosk, core.LOCALAPPDATA / "Programs/youtube-tv-kiosk")

    def test_every_kind_is_handled(self):
        for platform in ("linux", "win32"):
            core = self.load_as(platform)
            for c in core.AVAILABLE:
                self.assertIn(c.spec.kind, core.KINDS, c.key)

    def test_share_names_are_checked(self):
        core = self.load_as("win32")
        self.assertTrue(core.valid_share("fileserver", "ROMs"))
        self.assertFalse(core.valid_share("file server", "ROMs"))
        self.assertFalse(core.valid_share("fileserver", "../x"))


if __name__ == "__main__":
    unittest.main()
