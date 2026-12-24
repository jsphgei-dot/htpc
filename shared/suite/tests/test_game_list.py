# The shared game list, the save index it fills, the .cia links and what becomes of every game's Steam shortcut
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import game_list  # noqa: E402
import rom_links  # noqa: E402
import save_sync  # noqa: E402
import share_priority  # noqa: E402
import steam_games  # noqa: E402
import suite_common  # noqa: E402
import suite_core  # noqa: E402
import vdf  # noqa: E402

GROUPS = "config/cloudstorage/cloud-storage-namespace-1.json"
MARIO, POKEMON, YOSHI, MINE = 11, 12, 13, 14


# Whether this PC lets the tests make symlinks
def links_work():
    with tempfile.TemporaryDirectory() as tmp:
        try:
            os.symlink(tmp, os.path.join(tmp, "link"), target_is_directory=True)
        except OSError:
            return False
        return True


def put(path, data=b"x"):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())
    return path


# A 3DS program header with this title ID and save IDs, unencrypted
def ncch(title, extdata=0):
    head = bytearray(0xA00)
    head[0x100:0x104] = b"NCCH"
    head[0x118:0x120] = bytes.fromhex(title)[::-1]
    head[0x18F] = 4
    head[0x430:0x438] = extdata.to_bytes(8, "little")
    return bytes(head)


def cci(title, extdata=0):
    head = bytearray(0x4000)
    head[0x120:0x124] = (0x20).to_bytes(4, "little")
    return bytes(head) + ncch(title, extdata)


def tmd(title, contents):
    data = bytearray(0x140 + 0xC4 + 64 * 0x24)
    data[:4] = (0x00010004).to_bytes(4, "big")
    data[0x140 + 0x4C : 0x140 + 0x54] = bytes.fromhex(title)
    data[0x140 + 0x9E : 0x140 + 0xA0] = len(contents).to_bytes(2, "big")
    for i, size in enumerate(contents):
        data += i.to_bytes(4, "big") + i.to_bytes(2, "big") + bytes(2) + size.to_bytes(8, "big") + bytes(0x20)
    return bytes(data)


def cia(title, extdata=0, name=""):
    pad = lambda b: b + bytes(-len(b) % 64)  # noqa: E731
    meta = tmd(title, [0xA00])
    head = bytearray(0x2020)
    head[0:4], head[16:20] = (0x2020).to_bytes(4, "little"), len(meta).to_bytes(4, "little")
    icon = b""
    if name:
        head[20:24], head[24:32] = (0x3AC0).to_bytes(4, "little"), len(ncch(title, extdata)).to_bytes(8, "little")
        icon = bytes(0x400) + b"SMDH" + bytes(0x284) + name.encode("utf-16-le").ljust(0x100, b"\0") + bytes(0x100)
    return pad(bytes(head)) + pad(meta) + pad(ncch(title, extdata)) + icon


# A PS2 disc image whose SYSTEM.CNF names this program
def ps2(program):
    disc = bytearray(20 * 2048)
    text = f"BOOT2 = cdrom0:\\{program};1\r\n".encode()
    entry = bytearray(33) + b"SYSTEM.CNF;1"
    entry[0], entry[32] = len(entry), 12
    entry[2:6], entry[10:14] = (19).to_bytes(4, "little"), len(text).to_bytes(4, "little")
    disc[16 * 2048 + 1 : 16 * 2048 + 6] = b"CD001"
    disc[16 * 2048 + 158 : 16 * 2048 + 162] = (18).to_bytes(4, "little")
    disc[16 * 2048 + 166 : 16 * 2048 + 170] = (2048).to_bytes(4, "little")
    disc[18 * 2048 : 18 * 2048 + len(entry)] = entry
    disc[19 * 2048 : 19 * 2048 + len(text)] = text
    return bytes(disc)


@unittest.skipUnless(links_work(), "symlinks need Developer Mode on Windows")
class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.share, self.roms, self.sdmc = self.tmp / "share", self.tmp / "roms", self.tmp / "sdmc"
        put(self.share / "GBA ROMs/Mario.gba")
        self.account = self.tmp / "steam/userdata/111"
        put(self.account / GROUPS, "[]")
        put(self.account / "config/localconfig.vdf", '"UserLocalConfigStore"\n{\n}\n')
        self.rules = put(
            self.tmp / "rom-links.toml",
            f"share = '{self.share}'\nroms = '{self.roms}'\n" + "guess = false\n"
            '[[rule]]\nfolder = "GBA ROMs"\nsystem = "gba"\nmatch = ["*.gba"]\n'
            '[[rule]]\nfolder = "NDS ROMs"\nsystem = "nds"\nmatch = ["*.nds"]\n'
            '[[rule]]\nfolder = "3DS ROMs"\nsystem = "n3ds"\nmatch = ["*.cci"]\n'
            '[[rule]]\nfolder = "PS2 ROMs"\nsystem = "ps2"\nmatch = ["*.iso"]\n',
        )
        spec = f"{{ exe = '\"{put(self.tmp / 'emu')}\"', options = '\"{{rom}}\"' }}"
        self.manifest = put(
            self.tmp / "steam-games.toml",
            f"roms = '{self.roms}'\n"
            + "".join(f"[systems.{s}]\n{steam_games.PLATFORM} = {spec}\n" for s in ("gba", "nds", "n3ds", "ps2"))
            + f'\n[[game]]\ntitle = "Mario"\nsystem = "gba"\nrom = "Mario.gba"\nappid = {MARIO}\nsgdb = 5\nart = {{ tall = 6 }}\n'
            f'\n[[game]]\ntitle = "Pokemon Blue"\nsystem = "n3ds"\nrom = "Pokemon Blue.app"\ntitle_id = "0004000000171100"\nappid = {POKEMON}\n'
            f'\n[[game]]\ntitle = "Yoshi"\nsystem = "nds"\nrom = "Yoshi.nds"\nappid = {YOSHI}\nsgdb = 37\n',
        )
        self.running, self.accounts, self.azahar = False, [self.account], "2127.1.1-htpc8"
        for module, name, value in (
            (steam_games, "MANIFEST", self.manifest),
            (steam_games, "SHIPPED", put(self.tmp / "none.toml", "game = []\n")),
            (steam_games, "RECORD", self.tmp / "record.json"),
            (steam_games, "PENDING", self.tmp / "pending.json"),
            (steam_games, "LEFT_OUT", self.tmp / "left-out.json"),
            (steam_games, "BACKUP", self.tmp / "backup"),
            (steam_games, "LAYOUTS", self.tmp / "layouts"),
            (steam_games, "NINTENDO_PAD", self.tmp / "layouts/none.vdf"),
            (steam_games, "NO_AUTO_SCAN", self.tmp / "no-auto-scan"),
            (steam_games, "steam_root", lambda: self.tmp / "steam"),
            (steam_games, "accounts", lambda: self.accounts),
            (steam_games, "api_key", lambda: ""),
            (steam_games, "steam_running", lambda: self.running),
            (steam_games, "game_running", lambda: False),
            (steam_games, "template_values", lambda m: {}),
            (rom_links, "DEFAULT_CONFIG", self.rules),
            (rom_links, "REMOVALS", self.tmp / "removals.json"),
            (rom_links, "STREAM_ON", self.tmp / "stream-on"),
            (rom_links, "azahar_sdmc", lambda: str(self.sdmc)),
            (game_list, "COPY", self.tmp / "shared-games.json"),
            (rom_links, "SHARE", self.tmp),
            (suite_core, "azahar_release", lambda: self.azahar),
            (share_priority, "JOBS", self.tmp / "share-jobs"),
        ):
            patch = mock.patch.object(module, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.online = True
        patch = mock.patch.object(rom_links, "share_ready", lambda share: self.online)
        patch.start()
        self.addCleanup(patch.stop)

    # Runs a call and keeps what it printed in self.said
    def quiet(self, work, *args, **kwargs):
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                return work(*args, **kwargs)
        finally:
            self.said = out.getvalue()

    def scan(self, **kwargs):
        report = self.quiet(game_list.scan, str(self.share), **kwargs)
        game_list.load(self.share)
        return report

    def link(self):
        conf = rom_links.load(self.rules)
        self.quiet(rom_links.apply, conf)

    # What a PC does every 15 minutes, up to the Steam shortcuts
    def follow(self):
        steam_games.follow_shared(str(self.manifest), {})
        self.link()

    def apply(self, **kwargs):
        self.quiet(steam_games.apply, str(self.manifest), art=False, **kwargs)

    def names(self):
        return sorted(s["appname"] for s in steam_games.read_shortcuts(self.account)[1].values())

    def results(self):
        return {title: why for title, _, why in steam_games.results(self.manifest)}

    def shared(self):
        return json.loads((self.share / "HTPC Suite/games.json").read_text())

    def index(self):
        return json.loads((self.share / "Saves/111/games.json").read_text())

    def groups(self):
        return {json.loads(e["value"])["name"]: json.loads(e["value"])["added"] for _, e in json.loads((self.account / GROUPS).read_text())}

    def delete(self, title):
        path, shortcuts = steam_games.read_shortcuts(self.account)
        steam_games.write_shortcuts(path, {k: s for k, s in shortcuts.items() if s["appname"] != title})


class SharedList(Case):
    def test_every_game_on_the_share_is_listed_and_a_second_scan_changes_nothing(self):
        put(self.share / "3DS ROMs/Kart.cci", cci("0004000000030800"))
        put(self.share / "3DS ROMs/blue.cia", cia("0004000000171100", 0x1711))
        put(self.share / "3DS ROMs/kart update.cia", cia("0004000E00030800"))
        put(self.share / "3DS ROMs/note.cia", cia("0004000000051700", name="The Note\nWriter™"))
        put(self.share / "3DS ROMs/00040000000BD000 Bros™ (CTR-N-TB7E) (v0.0.0) (U).piratelegit.cia", cia("00040000000BD000"))
        put(self.share / "3DS ROMs/kart.cia", cia("0004000000030800"))
        put(self.share / "3DS ROMs/tool.cia", cia("0004000004391700"))
        put(self.share / "3DS ROMs/locked.cia", cia("00040000000BE000").replace(b"NCCH", b"\x91\x02\x33\x04"))
        put(self.share / "PS2 ROMs/SSX (USA).iso", ps2("SLUS_203.26"))
        report = self.scan()
        games = {g["title"]: g for g in self.shared()["games"].values()}
        self.assertEqual({t for t, g in games.items() if g["active"]}, {"Mario", "Kart", "Pokemon Blue", "SSX", "The Note Writer", "Bros"})
        self.assertEqual((games["Bros"]["rom"], games["Bros"]["title_id"]), ("Bros.app", "00040000000bd000"))
        self.assertEqual((games["Pokemon Blue"]["file"], games["Pokemon Blue"]["codes"]["extdata"]), ("3DS ROMs/blue.cia", ["00001711"]))
        self.assertEqual(games["SSX"]["codes"], {"disc": "SLUS-20326"})
        self.assertFalse(games["Yoshi"]["active"])
        why = {Path(f).name: o["why"] for f, o in report["other"].items()}
        others = {
            "kart update.cia": "an update or add-on for another game",
            "kart.cia": "a second copy of a listed game",
            "tool.cia": "a homebrew tool",
            "locked.cia": "encrypted, and Azahar only runs decrypted games",
        }
        self.assertEqual(why, others)
        before = self.shared()
        with mock.patch.dict(game_list.READERS, n3ds=mock.Mock(side_effect=AssertionError("read an unchanged file again"))):
            again = self.scan()
        self.assertEqual((again["new"], again["lost"], self.shared()["games"]), ([], [], before["games"]))

    def test_only_a_game_file_that_cannot_be_played_is_a_problem(self):
        locked = put(self.share / "3DS ROMs/Bros.cia", cia("00040000000BE000").replace(b"NCCH", b"\x91\x02\x33\x04"))
        put(self.share / "3DS ROMs/broken.cia", b"nothing")
        put(self.share / "3DS ROMs/kart update.cia", cia("0004000E00030800"))
        put(self.share / "3DS ROMs/tool.cia", cia("0004000004391700"))
        self.scan()
        self.follow()
        self.assertEqual(
            game_list.problem_lines(),
            [
                "Bros.cia can't be added to Steam: it's encrypted, and Azahar only runs decrypted games",
                "broken.cia can't be added to Steam: the file is damaged or isn't a game",
            ],
        )
        self.apply()
        self.assertIn("Bros.cia can't be added to Steam", self.said)
        self.assertEqual(self.quiet(steam_games.show_results, str(self.manifest)), 1)
        self.assertIn("broken.cia can't be added to Steam", self.said)
        locked.unlink()
        (self.share / "3DS ROMs/broken.cia").unlink()
        self.scan()
        self.assertEqual(game_list.problems(), {})

    def test_a_link_to_a_file_that_cannot_be_played_goes_and_one_left_out_can_be_removed(self):
        put(self.share / "3DS ROMs/Bros.cia", cia("00040000000BE000").replace(b"NCCH", b"\x91\x02\x33\x04"))
        game = put(self.share / "3DS ROMs/Kart.cci", cci("0004000000030800"))
        self.scan()
        self.follow()
        conf = rom_links.load(self.rules)
        kart = next(link for link, t in rom_links.existing(conf).items() if t == str(game))
        bros = self.roms / "n3ds/Bros.app"
        os.symlink(self.share / "3DS ROMs/Bros.cia", bros)
        self.quiet(rom_links.apply, conf, dry_run=True)
        self.assertTrue(os.path.lexists(bros))
        self.quiet(rom_links.apply, conf)
        self.assertFalse(os.path.lexists(bros))
        self.assertTrue(os.path.lexists(kart))
        # A listed game stays, and a file someone left out can go once they confirm it
        self.assertEqual(self.quiet(rom_links.remove_links, conf, [kart]), [])
        conf["skip"], conf["not_games"] = ["3DS ROMs/Kart.cci"], {"3DS ROMs/Kart.cci": game_list.EXCLUDED}
        self.quiet(rom_links.apply, conf)
        self.assertTrue(os.path.lexists(kart))
        with mock.patch.object(rom_links, "backup_game", return_value="backup"):
            self.assertEqual(self.quiet(rom_links.remove_links, conf, [kart]), [kart])

    def test_a_merged_file_is_only_reported_once(self):
        self.scan()
        data = self.shared()
        gid, game = next((k, g) for k, g in data["games"].items() if g["active"])
        data["games"][gid] = {**game, "aliases": [99]}
        (self.share / "HTPC Suite/games.json").write_text(json.dumps(data))
        self.assertEqual(self.scan()["merged"], [])

    def test_a_replaced_file_keeps_its_games_id_and_art_on_every_pc(self):
        put(self.share / "NDS ROMs/Yoshi (USA).nds")
        self.manifest.write_text(
            self.manifest.read_text() + f'\n[[game]]\ntitle = "Yoshi (DS)"\nsystem = "nds"\nrom = "Yoshi (USA).nds"\nappid = {MINE}\n'
        )
        self.link()
        self.apply()
        self.assertEqual(self.names(), ["Mario", "Yoshi (DS)"])
        self.scan()
        self.follow()
        listed = [g for g in steam_games.load_manifest(self.manifest)["game"] if g["system"] == "nds"]
        self.assertEqual(
            [(g["appid"], g["title"], g["rom"], g["sgdb"], g["aliases"]) for g in listed], [(YOSHI, "Yoshi", "Yoshi (USA).nds", 37, [MINE])]
        )
        text = self.manifest.read_text()
        self.follow()
        self.assertEqual(self.manifest.read_text(), text)
        # The shortcut that was already in Steam becomes the game's own instead of getting a twin
        self.apply()
        ids = [vdf.unsigned(s["appid"]) for s in steam_games.read_shortcuts(self.account)[1].values()]
        self.assertEqual((self.names(), sorted(ids)), (["Mario", "Yoshi"], sorted(map(steam_games.local_id, (MARIO, YOSHI)))))

    def test_a_replaced_game_keeps_the_name_its_saves_have(self):
        put(self.share / "NDS ROMs/Yoshi (USA).nds")
        put(self.share / "Saves/111/melonds/Yoshi.sav")
        self.scan()
        self.follow()
        self.assertTrue((self.roms / "nds/Yoshi.nds").exists())
        self.assertEqual(self.index()["yoshi.nds"], {"melonds": ["Yoshi.sav"]})

    def test_a_renamed_games_old_link_goes(self):
        put(self.share / "NDS ROMs/Yoshi (USA).nds")
        self.link()
        self.assertTrue((self.roms / "nds/Yoshi (USA).nds").exists())
        put(self.share / "Saves/111/melonds/Yoshi.sav")
        self.scan()
        self.follow()
        self.assertEqual(sorted(p.name for p in (self.roms / "nds").iterdir()), ["Yoshi.nds"])

    def test_a_game_the_link_settings_leave_out_is_named(self):
        rule = '[[rule]]\nfolder = "Wii U ROMs"\nsystem = "wiiu"\ndirs = "title.tmd"\nmatch = ["*[[]Game]*"]\nexclude = ["Epic Yarn *"]\n'
        self.rules.write_text(self.rules.read_text() + rule)
        for name in ("Pikmin 3 [Game]", "Epic Yarn [Game]", "Pikmin 3 [Update]"):
            put(self.share / "Wii U ROMs" / name / "title.tmd")
        report = self.scan()
        self.assertIn("Pikmin 3", {g["title"] for g in self.shared()["games"].values()})
        self.assertEqual({f: o["why"] for f, o in report["other"].items()}, {"Wii U ROMs/Epic Yarn [Game]": "left out in the link settings"})

    def test_an_installer_that_is_no_longer_taken_is_not_called_gone(self):
        put(self.share / "3DS ROMs/blue.cia", cia("0004000000171100"))
        self.scan()
        put(self.share / "3DS ROMs/blue.cia", cia("0004000000171100").replace(b"NCCH", b"\x91\x02\x33\x04") + bytes(64))
        report = self.scan()
        self.assertEqual((report["lost"], list(report["other"])), ([], ["3DS ROMs/blue.cia"]))

    def test_background_copies_make_way_for_a_scan(self):
        slowed, real = [], game_list.build

        def build(*args):
            with share_priority.Job(share_priority.KEEP, "a copy") as copy:
                slowed.append(copy.outranked())
            return real(*args)

        with mock.patch.object(game_list, "build", build):
            self.scan()
        self.assertEqual(slowed, ["the search for games"])

    def test_the_first_scan_takes_art_picked_on_this_pc(self):
        shipped = self.manifest.read_text().replace("sgdb = 5\nart = { tall = 6 }\n", "")
        steam_games.SHIPPED.write_text(shipped)
        self.scan()
        first = game_list.local()["games"]
        self.assertEqual((first[str(MARIO)]["sgdb"], first[str(MARIO)]["art"]), (5, {"tall": 6}))
        self.scan()
        self.assertEqual(game_list.local()["games"], first)

    def test_a_scan_uses_the_folder_the_links_use(self):
        self.quiet(game_list.scan)
        self.assertEqual([g["title"] for g in game_list.active(game_list.load())], ["Mario"])

    def test_a_title_changed_on_this_pc_stays(self):
        self.scan()
        self.manifest.write_text(self.manifest.read_text().replace('title = "Mario"', 'title = "My Mario"'))
        self.follow()
        self.apply()
        self.assertEqual(self.names(), ["My Mario"])

    def test_many_games_gone_at_once_keep_the_old_list(self):
        for n in range(8):
            put(self.share / f"GBA ROMs/Game {n}.gba")
        self.scan()
        before = self.shared()
        shutil.rmtree(self.share / "GBA ROMs")
        with self.assertRaisesRegex(OSError, "old list was kept"):
            self.scan()
        self.assertEqual(self.shared(), before)
        self.scan(accept_missing=True)
        self.assertFalse(any(g["active"] for g in self.shared()["games"].values()))

    def test_the_copy_on_this_pc_stands_in_while_the_share_is_away(self):
        self.scan()
        shutil.rmtree(self.share)
        self.assertEqual([g["title"] for g in game_list.active(game_list.load(self.share))], ["Mario"])
        self.assertLess(game_list.age_days(game_list.local()), 1)

    def test_a_dry_run_writes_nothing(self):
        put(self.share / "Saves/111/retroarch/mGBA/Mario.srm")
        self.quiet(game_list.scan, str(self.share), dry_run=True)
        self.assertFalse((self.share / "HTPC Suite").exists() or (self.share / "Saves/111/games.json").exists())


class SaveIndex(Case):
    def test_each_games_saves_join_the_index_and_learned_ones_stay(self):
        root = "Nintendo 3DS/" + "0" * 32 + "/" + "0" * 32
        put(self.share / "3DS ROMs/Kart.cci", cci("0004000000030800"))
        put(self.share / "PS2 ROMs/SSX.iso", ps2("SLUS_203.26"))
        saves = self.share / "Saves/111"
        for rel in (
            "retroarch/mGBA/Mario.srm",
            f"azahar/{root}/title/00040000/00030800/data/00000001/a.bin",
            f"azahar/{root}/extdata/00000000/00000308/user/b.bin",
            f"azahar/{root}/extdata/00000000/00000999/user/other.bin",
            "pcsx2/Mcd001.ps2/BASLUS-20326-SET/a",
            "pcsx2/Mcd001.ps2/_pcsx2_superblock",
        ):
            put(saves / rel)
        put(saves / "games.json", json.dumps({"mario.gba": {"retroarch": ["mGBA/learned.srm"]}, "old.gba": {"retroarch": ["old.srm"]}}))
        report = self.scan()
        index = self.index()
        self.assertEqual(index["mario.gba"], {"retroarch": ["mGBA/learned.srm", "mGBA/Mario.srm"]})
        self.assertEqual(index["old.gba"], {"retroarch": ["old.srm"]})
        self.assertEqual([p.rsplit("/", 1)[1] for p in index["kart.cci"]["azahar"]], ["b.bin", "a.bin"])
        self.assertEqual(sorted(index["ssx.iso"]["pcsx2"]), ["Mcd001.ps2/BASLUS-20326-SET/a", "Mcd001.ps2/_pcsx2_superblock"])
        self.assertEqual(report["saves"]["111"]["loose"], [f"azahar/{root}/extdata/00000000/00000999/user/other.bin"])

    def test_a_game_whose_saves_cant_be_told_apart_keeps_the_full_check(self):
        put(self.share / "PS2 ROMs/Packed.chd")
        self.rules.write_text(self.rules.read_text().replace('["*.iso"]', '["*.chd"]'))
        put(self.share / "Saves/111/pcsx2/Mcd001.ps2/BASLUS-1/a")
        report = self.scan()
        self.assertEqual(report["saves"]["111"]["unsure"], ["Packed"])
        self.assertFalse((self.share / "Saves/111/games.json").exists())

    def test_a_save_folder_that_cant_be_read_stops_the_scan(self):
        put(self.share / "Saves/111/retroarch/mGBA/Mario.srm")
        real = os.scandir

        def scandir(path):
            if str(path).endswith("mGBA"):
                raise PermissionError(13, "denied", str(path))
            return real(path)

        with mock.patch.object(rom_links.os, "scandir", scandir), self.assertRaises(OSError):
            self.scan()
        self.assertFalse((self.share / "HTPC Suite/games.json").exists())

    def test_a_set_known_to_be_empty_still_limits_the_check(self):
        put(
            self.tmp / "remote/111/games.json",
            json.dumps({"melee.iso": {"dolphin-gc": ["a.gci"], "dolphin-wii": []}, "new.iso": {"dolphin-gc": ["b.gci"]}}),
        )
        with mock.patch.object(save_sync, "REMOTE", self.tmp / "remote"):
            sets = ["dolphin-gc", "dolphin-wii"]
            self.assertEqual(save_sync.game_files("111", "Melee.iso", sets), {"dolphin-gc": ["a.gci"], "dolphin-wii": []})
            self.assertIsNone(save_sync.game_files("111", "New.iso", sets))


class Shortcuts(Case):
    def setUp(self):
        super().setUp()
        # Without the suite's Azahar the .cia game stays missing
        self.azahar = ""
        put(self.share / "GBA ROMs/Zelda.gba")
        put(self.share / "3DS ROMs/blue.cia", cia("0004000000171100"))
        self.scan()
        self.follow()

    def test_every_game_without_a_shortcut_is_named_with_its_reason(self):
        self.apply()
        self.assertEqual(self.results(), {"Mario": "", "Zelda": "", "Pokemon Blue": "azahar", "Yoshi": "absent"})
        self.assertIn("Pokemon Blue", self.said)
        self.assertNotIn("Yoshi", self.said)
        self.assertEqual(self.quiet(steam_games.show_results, self.manifest), 1)
        self.assertIn("3DS: 0 of 1 in Steam", self.said)

    def test_a_listed_game_that_isnt_linked_counts_as_missing(self):
        (self.roms / "gba/Zelda.gba").unlink()
        self.apply()
        self.assertEqual(self.results()["Zelda"], "unlinked")
        self.online = False
        self.assertEqual(self.results()["Zelda"], "offline")

    def test_the_count_comes_from_steams_file(self):
        real = steam_games.write_shortcuts

        def loses_one(path, shortcuts):
            real(path, {k: s for k, s in shortcuts.items() if s["appname"] != "Zelda"})

        with mock.patch.object(steam_games, "write_shortcuts", loses_one), self.assertRaisesRegex(RuntimeError, "Zelda"):
            self.apply()
        self.assertIn("1 of 2 shortcuts are in Steam", self.said)
        self.assertEqual(steam_games.late_games(self.manifest), ["Zelda"])

    def test_a_link_to_a_missing_file_gets_no_shortcut_unless_the_share_is_away(self):
        (self.share / "GBA ROMs/Zelda.gba").unlink()
        self.apply()
        self.assertEqual((self.names(), self.results()["Zelda"]), (["Mario"], "gone"))
        self.online = False
        self.apply()
        self.assertEqual(self.names(), ["Mario", "Zelda"])

    @unittest.skipIf(sys.platform == "win32", "Windows has no Flatpak")
    def test_a_program_list_flatpak_cant_give_stops_the_write(self):
        fail = mock.Mock(returncode=1, stdout="", stderr="error: busy")
        with (
            mock.patch.object(suite_common.shutil, "which", return_value="/usr/bin/flatpak"),
            mock.patch.object(suite_common.subprocess, "run", return_value=fail),
        ):
            self.assertEqual(suite_common.installed_flatpaks(), set())
            self.manifest.write_text(self.manifest.read_text().replace("linux = { ", 'linux = { flatpak = "org.mgba", '))
            with self.assertRaisesRegex(OSError, "busy"):
                self.apply()
        self.assertEqual(self.names(), [])

    def test_only_written_games_leave_the_waiting_list(self):
        zelda = next(steam_games.local_id(g["appid"]) for g in steam_games.load_manifest(self.manifest)["game"] if g["title"] == "Zelda")
        steam_games.add_pending(["Mario", "Zelda"])
        self.apply(only={steam_games.local_id(MARIO)})
        self.assertEqual(steam_games.pending(), ["Zelda"])
        self.apply(only={zelda})
        self.assertEqual(steam_games.pending(), [])

    def test_with_no_steam_account_it_says_so_and_adds_them_after_one_signs_in(self):
        self.accounts = []
        with self.assertRaisesRegex(RuntimeError, "no shortcuts were written"):
            self.apply()
        self.quiet(steam_games.sync, str(self.manifest), art=False)
        self.assertEqual(steam_games.pending(), ["Mario", "Zelda"])
        self.accounts = [self.account]
        self.quiet(rom_links.sync_steam)
        self.assertEqual((self.names(), steam_games.pending()), (["Mario", "Zelda"], []))

    def test_games_keep_their_collection_while_their_emulator_is_missing(self):
        self.apply()
        before = self.groups()
        # Two games, each with its id on Linux and on Windows
        self.assertEqual(len(before["Game Boy Advance"]), 4)
        (self.tmp / "emu").unlink()
        self.apply()
        self.assertEqual((self.groups(), self.names()), (before, ["Mario", "Zelda"]))
        self.assertEqual(self.results()["Mario"], "program")

    def test_steam_opened_during_the_art_is_closed_before_the_next_write(self):
        closed = []

        def art(*_args, **_kwargs):
            self.running = True

        def run(cmd, **_kwargs):
            closed.append(cmd[-1])
            self.running = False
            return mock.Mock(returncode=0)

        with (
            mock.patch.object(steam_games, "place_art", art),
            mock.patch.object(steam_games.subprocess, "run", run),
            mock.patch.object(steam_games.subprocess, "Popen") as again,
        ):
            self.apply()
        self.assertEqual((closed, self.running), (["-shutdown"], False))
        again.assert_called_once()

    def test_a_write_cut_off_halfway_still_owns_its_shortcuts(self):
        with mock.patch.object(steam_games, "place_everything", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.apply()
        self.assertEqual(self.names(), ["Mario", "Zelda"])
        self.assertEqual({how["how"] for how in steam_games.read_json(steam_games.RECORD)["shortcuts"]["111"].values()}, {"added"})
        self.assertEqual(steam_games.gone(self.manifest), {})
        self.assertEqual(steam_games.late_games(self.manifest), ["Mario", "Zelda"])
        self.apply()
        self.quiet(steam_games.remove)
        self.assertEqual(self.names(), [])

    def test_a_game_deleted_in_steam_is_asked_about_once(self):
        self.apply()
        self.delete("Zelda")
        self.assertEqual(list(steam_games.gone(self.manifest)["111"].values()), ["Zelda"])
        self.assertTrue(steam_games.is_applied())
        # Nothing brings it back before there's an answer
        self.apply()
        self.assertEqual((self.names(), self.results()["Zelda"]), (["Mario"], "deleted"))
        steam_games.leave_out(self.manifest)
        self.assertEqual((steam_games.gone(self.manifest), self.results()["Zelda"]), ({}, "left out"))
        self.apply()
        self.assertEqual((self.names(), steam_games.late_games(self.manifest)), (["Mario"], []))
        # The choice outlives turning the shortcuts off and on
        self.quiet(steam_games.remove)
        self.apply()
        self.assertEqual(self.names(), ["Mario"])
        self.quiet(steam_games.add, str(self.manifest), ["Zelda"])
        self.assertEqual((self.names(), self.results()["Zelda"]), (["Mario", "Zelda"], ""))

    def test_a_deleted_game_can_be_put_back(self):
        self.apply()
        self.delete("Zelda")
        steam_games.put_back(self.manifest)
        self.apply()
        self.assertEqual(self.names(), ["Mario", "Zelda"])

    def test_setup_says_when_the_share_is_away(self):
        import suite_core

        self.online = False
        with (
            mock.patch.object(suite_core, "is_enabled", return_value=True),
            mock.patch.object(suite_core, "run", return_value=mock.Mock(returncode=0)),
        ):
            self.quiet(suite_core.finish_rom_links)
        self.assertIn("isn't connected", self.said)


class CiaGames(Case):
    def setUp(self):
        super().setUp()
        self.tid = "0004000000171100"
        self.cia = put(self.share / "3DS ROMs/blue.cia", cia(self.tid))
        self.link_path = self.roms / "n3ds/Pokemon Blue.app"
        self.content = self.sdmc.joinpath(*rom_links.TITLES, self.tid[:8], self.tid[8:], "content")

    def install(self):
        put(self.content / "00000000.tmd", tmd(self.tid, [4]))
        return put(self.content / "00000000.app", b"game")

    def test_a_cia_game_is_linked_to_the_share_and_added_to_steam(self):
        self.scan()
        self.follow()
        self.apply()
        self.assertEqual(Path(rom_links.read_link(self.link_path)), self.cia)
        self.assertEqual((self.names(), self.results()["Pokemon Blue"]), (["Mario", "Pokemon Blue"], ""))
        # A second scan reads the share, not the links
        self.assertEqual(self.scan()["new"], [])

    def test_a_game_the_suite_does_not_know_is_added_too(self):
        put(self.share / "3DS ROMs/note.cia", cia("0004000000051700", name="Note"))
        self.scan()
        self.follow()
        self.apply()
        self.assertEqual(self.names(), ["Mario", "Note", "Pokemon Blue"])

    def test_an_azahar_that_cannot_open_it_gets_no_link(self):
        for self.azahar in ("", "2127.1.1-htpc7", "2126.9-htpc12"):
            self.assertFalse(rom_links.runs_cia())
        self.scan()
        self.follow()
        self.apply()
        self.assertEqual((os.path.lexists(self.link_path), self.results()["Pokemon Blue"]), (False, "azahar"))
        for self.azahar in ("2127.1.1-htpc10", "2128-htpc1"):
            self.assertTrue(rom_links.runs_cia())

    def test_an_installed_copy_is_used_until_it_is_gone(self):
        app = self.install()
        self.scan()
        self.follow()
        self.quiet(rom_links.link_titles, self.manifest)
        self.link()
        self.assertEqual(Path(rom_links.read_link(self.link_path)), app)
        app.unlink()
        self.quiet(rom_links.drop_title_links)
        self.link()
        self.assertEqual(Path(rom_links.read_link(self.link_path)), self.cia)
        self.install()
        self.quiet(rom_links.link_titles, self.manifest)
        self.assertEqual(Path(rom_links.read_link(self.link_path)), app)

    def test_a_link_to_the_share_stays_while_the_share_is_away(self):
        self.scan()
        self.follow()
        self.cia.rename(self.tmp / "away.cia")
        self.quiet(rom_links.drop_title_links)
        self.assertTrue(os.path.lexists(self.link_path))

    def test_games_an_earlier_version_installed_are_taken_out_and_keep_their_saves(self):
        app, save = self.install(), put(self.content.parent / "data/00000001/save.bin")
        tickets = self.sdmc.parent / "nand/dbs/ticket.db"
        ticket, other = put(tickets / f"{self.tid}.0000000000000000.tik"), put(tickets / "0004000000030800.0000000000000000.tik")
        record = put(self.tmp / "installed-titles.json", json.dumps({self.tid: {"title": "Pokemon Blue", "sdmc": str(self.sdmc)}}))
        self.scan()
        self.quiet(rom_links.link_titles, self.manifest)
        with mock.patch.object(rom_links.subprocess, "run"), mock.patch.object(save_sync, "emulator_running", return_value=True) as playing:
            self.quiet(rom_links.drop_installs)
            self.assertTrue(app.exists())
            playing.return_value = False
            self.quiet(rom_links.drop_installs)
        self.assertEqual([p.exists() for p in (app, ticket, record, save, other)], [False, False, False, True, True])
        self.follow()
        self.assertEqual(Path(rom_links.read_link(self.link_path)), self.cia)


if __name__ == "__main__":
    unittest.main()
