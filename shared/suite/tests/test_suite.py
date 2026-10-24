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


def disc(path, magic_at, magic, rvz=False):
    head = bytearray(0x100)
    base = 0x58 if rvz else 0
    if rvz:
        head[:4] = b"RVZ\x01"
    head[base + magic_at:base + magic_at + 4] = magic
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(head))


GC_MAGIC, WII_MAGIC = (0x1C, b"\xc2\x33\x9f\x3d"), (0x18, b"\x5d\x1c\x9e\xa3")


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

    def test_disc_headers(self):
        kinds = {p.name: rom_links.disc_kind(str(p)) for p in (self.share / "Wii ROMs").iterdir()}
        self.assertEqual(kinds, {"Melee.iso": "gc", "Pikmin.rvz": "gc", "Wii Sports.iso": "wii", "Galaxy.rvz": "wii", "Unknown.iso": None})

    def test_folders_without_rules_get_guessed_rules(self):
        conf = {"share": str(self.share), "roms": str(self.tmp / "roms"), "skip": [], "renames": {}, "rule": []}
        conf["rule"] = rom_links.guessed_rules(conf["share"], [])
        names = {os.path.relpath(l, conf["roms"]) for l in rom_links.plan(conf)}
        self.assertEqual(names, {"gc/Melee.iso", "gc/Pikmin.rvz", "gc/Unknown.iso", "wii/Wii Sports.iso", "wii/Galaxy.rvz",
                                 "snes/Mario World.sfc"})

    def test_folders_with_rules_are_not_guessed(self):
        rules = [{"folder": "SNES ROMs/Keep", "system": "snes"}]
        self.assertEqual({r["folder"] for r in rom_links.guessed_rules(str(self.share), rules)}, {"Wii ROMs"})

    def test_shipped_rules_need_no_guesses_on_the_laptop_share(self):
        with open(HERE / "rom-links.toml", "rb") as f:
            rules = __import__("tomllib").load(f)["rule"]
        for folder in ("3DS ROMs", "GBA ROMs", "N64 ROMs", "NDS ROMs", "NES ROMs", "PS2 ROMs", "SNES ROMs", "Switch ROMs", "Wii ROMs", "Wii U ROMs"):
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

    def test_new_links_are_pinned_once(self):
        added = steam_games.add_new_games(str(self.manifest))
        self.assertEqual(added, ["Luigi's Mansion (GameCube)"])
        m = steam_games.load_manifest(self.manifest)
        new = [g for g in m["game"] if g["rom"] == "Luigi's Mansion (USA).rvz"]
        self.assertEqual(len(new), 1)
        self.assertEqual(new[0]["appid"], vdf.shortcut_id('"/l/dolphin-emu.sh"', new[0]["title"]))
        self.assertEqual(steam_games.add_new_games(str(self.manifest)), [])

    def test_open_steam_leaves_them_pending(self):
        pending = self.tmp / "pending.json"
        with mock.patch.object(steam_games, "PENDING", pending), mock.patch.object(steam_games, "steam_running", return_value=True), \
                mock.patch.object(steam_games, "apply") as apply:
            self.assertEqual(steam_games.sync(str(self.manifest)), ["Luigi's Mansion (GameCube)"])
            apply.assert_not_called()
            self.assertEqual(steam_games.pending(), ["Luigi's Mansion (GameCube)"])
        with mock.patch.object(steam_games, "PENDING", pending), mock.patch.object(steam_games, "steam_running", return_value=False), \
                mock.patch.object(steam_games, "apply") as apply:
            steam_games.sync(str(self.manifest))
            apply.assert_called_once()


class ShareHost(unittest.TestCase):
    def test_tailscale_name_wins_over_a_router_that_answers_every_name(self):
        import suite_core

        with mock.patch.object(suite_core, "tailscale_peer", return_value="100.64.0.1"), \
                mock.patch.object(suite_core.socket, "gethostbyname", return_value="192.168.1.1"), \
                mock.patch.object(suite_core, "smb_open", side_effect=lambda a: a == "100.64.0.1"):
            self.assertEqual(suite_core.find_share_host("redacted"), "100.64.0.1")

    def test_sleeping_tailscale_device_still_wins(self):
        import suite_core

        with mock.patch.object(suite_core, "tailscale_peer", return_value="100.64.0.1"), \
                mock.patch.object(suite_core, "smb_open", return_value=False):
            self.assertEqual(suite_core.find_share_host("redacted"), "100.64.0.1")

    def test_unknown_server_keeps_its_name(self):
        import suite_core

        with mock.patch.object(suite_core, "tailscale_peer", return_value=None), \
                mock.patch.object(suite_core.socket, "gethostbyname", return_value="192.168.1.1"), \
                mock.patch.object(suite_core, "smb_open", return_value=False), mock.patch.object(suite_core.shutil, "which", return_value=None):
            self.assertEqual(suite_core.find_share_host("fileserver"), "fileserver")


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
        with mock.patch.object(suite_core, "FILES", tmp / "files"), mock.patch.object(suite_core, "HOME", tmp / "home"), \
                mock.patch.object(suite_core, "run", return_value=mock.Mock(returncode=0, stdout="")):
            kind = suite_core.KwinRules
            self.assertFalse(kind.state(c))
            kind.enable(c, {})
            self.assertTrue(kind.state(c))
            self.assertTrue(Path(f"{rc}{suite_core.BACKUP}").exists())
            cp = kind._load(rc)
            self.assertEqual(kind._rules(cp), ["melonds-bottom-screen", "azahar-bottom-screen", "melonds-fullscreen",
                                               "cemu-gamepad-screen", "cemu-tv", "mine"])
            self.assertEqual(cp["cemu-gamepad-screen"]["wmclass"], "Cemu")
            self.assertEqual(cp["General"]["count"], "6")
            kind.disable(c)
            cp = kind._load(rc)
            self.assertEqual(kind._rules(cp), ["mine"])
            self.assertEqual(cp["mine"]["Description"], "Mine")
            self.assertFalse(cp.has_section("cemu-tv"))
            self.assertFalse(Path(f"{rc}{suite_core.BACKUP}").exists())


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
        self.assertTrue({"retroarch", "dolphin", "rom-share", "rom-links", "steam-games", "l3r3-quit", "steam-autostart"} <= keys)
        self.assertFalse({"autologin", "usb-wake", "emudeck-couch", "phone-screen", "window-rules"} & keys)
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
