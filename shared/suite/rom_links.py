#!/usr/bin/env python3
# Links shared ROM folder games into the ~/Emulation/roms folders and only ever touches links into the share
import argparse
import fnmatch
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import tomllib
from pathlib import Path, PurePosixPath

from suite_common import CONFIG, SHARE, each, expand, read_json, read_link, toml_string, write_json

DEFAULT_CONFIG = CONFIG / "rom-links.toml"
# With the game streaming cache on, links go through its mirror of the share instead of straight to the share
STREAM_ON = SHARE / "rom-stream-on"
STREAM = "~/Emulation/roms-stream"
TAGS = re.compile(r"\s*\[[^\]]*\]")
PS2_BIOS = "PS2 ROMs/ps2 bios"
BIOS = "~/Emulation/bios"
# Links whose games a full scan no longer finds. They stay until someone confirms removing them
REMOVALS = SHARE / "rom-links-removals.json"
# What was attached to each game whose link was removed
REMOVED = SHARE / "removed-game-links"
# Where Azahar keeps installed games inside its sdmc folder, one folder per title ID half
TITLES = ("Nintendo 3DS", "0" * 32, "0" * 32, "title")
# Where a TMD's header starts for each signature type
TMD_HEADER = {0x00010003: 0x240, 0x00010004: 0x140, 0x00010005: 0x80}


def load(path):
    with open(path, "rb") as f:
        conf = tomllib.load(f)
    conf["share"] = expand(conf.get("share", "~/Emulation/roms-share"))
    conf["roms"] = expand(conf.get("roms", "~/Emulation/roms"))
    conf["via"] = expand(STREAM) if STREAM_ON.exists() else conf["share"]
    # On Windows, games Keep games on this PC copied link to those copies until the streaming cache takes them over
    conf["kept_dir"], conf["kept"] = "", set()
    if sys.platform == "win32":
        import rom_keep

        conf["kept_dir"] = str(rom_keep.KEPT)
        conf["kept"] = set() if STREAM_ON.exists() else rom_keep.ready()
    conf["removals"] = str(REMOVALS) if Path(path) == Path(DEFAULT_CONFIG) else ""
    conf.setdefault("rule", [])
    conf.setdefault("skip", [])
    conf.setdefault("renames", {})
    # The shared game list names each game's link, so every PC and its saves use the same name
    conf["names"], conf["not_games"] = {}, {}
    if Path(path) == Path(DEFAULT_CONFIG):
        import game_list

        data = game_list.local()
        shared = game_list.active(data)
        conf["not_games"] = {rel: o.get("why") for rel, o in data.get("other", {}).items()}
        conf["names"] = {g["file"]: g["rom"] for g in shared if not game_list.is_cia(g)}
        conf["cias"] = [g for g in shared if game_list.is_cia(g)]
    if conf.get("guess", True):
        conf["rule"] = conf["rule"] + guessed_rules(conf["share"], conf["rule"], conf.get("ignore", []))
    return conf


def share_ready(share):
    if not os.path.isdir(share):
        return False
    if sys.platform != "win32" and not os.path.ismount(share):
        return False
    try:
        return any(os.scandir(share))
    except OSError:
        return False


def matches(name, patterns):
    return any(fnmatch.fnmatch(name.lower(), p.lower()) for p in patterns)


# Reads part of a file without the megabytes Linux fetches ahead, which over a far share cost seconds per header
def read_at(path, offset, size):
    with open(path, "rb", buffering=0) as f:
        if hasattr(os, "posix_fadvise"):
            os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_RANDOM)
        f.seek(offset)
        return f.read(size)


# GameCube or Wii from a disc image header, None when the file isn't a disc image this can read
# A header the share fails to give raises OSError, since a lost read says nothing about the game
def disc_kind(path):
    if path.lower().endswith(".wbfs"):
        return "wii"
    head = read_at(path, 0, 0x80)
    base = 0x58 if head[:3] in (b"RVZ", b"WIA") else 0  # RVZ and WIA keep a copy of the disc header here
    if head[base + 0x18 : base + 0x1C] == b"\x5d\x1c\x9e\xa3":
        return "wii"
    if head[base + 0x1C : base + 0x20] == b"\xc2\x33\x9f\x3d":
        return "gc"
    return None


# Wii rules take only Wii discs while GameCube rules also keep images whose header can't be read
def disc_fits(path, want):
    kind = disc_kind(path)
    return kind == "wii" if want == "wii" else kind != "wii"


# Starting rules for a share folder no rule mentions, guessed from its name
GUESSES = (
    (r"wii ?u", {"system": "wiiu/roms", "dirs": "title.tmd", "match": ["*[[]Game]*"]}),
    (r"3ds", {"system": "n3ds", "match": ["*.cci", "*.3ds"]}),
    (r"\bn?ds\b|nintendo ds", {"system": "nds", "match": ["*.nds"]}),
    (r"gba|game ?boy advance", {"system": "gba", "match": ["*.gba"]}),
    (r"gbc|game ?boy colou?r", {"system": "gbc", "match": ["*.gbc"]}),
    (r"\bgb\b|game ?boy", {"system": "gb", "match": ["*.gb"]}),
    (r"n64|nintendo 64", {"system": "n64", "match": ["*.z64", "*.n64", "*.v64"]}),
    (r"snes|super nintendo", {"system": "snes", "match": ["*.sfc", "*.smc"]}),
    (r"\bnes\b|famicom", {"system": "nes", "match": ["*.nes"]}),
    (r"ps2|playstation 2", {"system": "ps2", "match": ["*.iso", "*.chd"]}),
    (r"psp", {"system": "psp", "match": ["*.iso", "*.cso", "*.chd"]}),
    (r"wii|gamecube|\bgc\b", {"system": "gc", "match": ["*.iso", "*.rvz", "*.gcz", "*.ciso", "*.wbfs"], "disc": "gc"}),
)
GUESS_EXCLUDE = ["*bios*", "*nand*"]


def guessed_rules(share, rules, ignore=()):
    used = {r["folder"].split("/")[0].lower() for r in rules}
    out = []
    try:
        folders = sorted(e.name for e in os.scandir(share) if e.is_dir() and not e.name.startswith("."))
    except OSError:
        return out
    for folder in folders:
        if folder.lower() in used or folder in ignore:
            continue
        for pattern, rule in GUESSES:
            if re.search(pattern, folder.lower()):
                base = dict(rule, folder=folder, recursive="dirs" not in rule, exclude=GUESS_EXCLUDE)
                if "dirs" not in rule:
                    base["name"] = "folder"
                out.append(base)
                if rule.get("disc") == "gc":
                    out.append(dict(base, system="wii", disc="wii"))
                if rule["system"] == "gb":
                    out.append(dict(base, system="gbc", match=["*.gbc"]))
                break
    return out


def default_name(rule, rel, is_dir):
    parts = PurePosixPath(rel).parts
    if is_dir:
        return TAGS.sub("", parts[-1]).strip()
    if rule.get("name") == "folder" and len(parts) > 1:
        return parts[0] + PurePosixPath(rel).suffix
    return PurePosixPath(rel).name


# A file check that reports a share failure instead of calling the file missing
def has_file(path):
    try:
        return stat.S_ISREG(os.stat(path).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False


# Walks a folder like os.walk, top down and sorted, with the folders of each level listed at once. `enter` picks the
# folders to go into from a folder's relative path and its subfolders. A folder that can't be read raises OSError
def walk(base, enter=lambda rel, dirs: dirs):
    def listed(rel):
        with os.scandir(os.path.join(base, *rel.split("/")) if rel else base) as found:
            entries = sorted((e.name, e.is_dir()) for e in found)
        return rel, [n for n, d in entries if d], [n for n, d in entries if not d]

    tree, level = {}, [""]
    while level:
        folders, level = each(listed, level), []
        for rel, dirs, files in folders:
            tree[rel] = dirs, files
            level += [f"{rel}/{d}" if rel else d for d in enter(rel, dirs)]
    order = [""]
    while order:
        rel = order.pop()
        dirs, files = tree[rel]
        yield rel, dirs, files
        order += [r for d in reversed(dirs) if (r := f"{rel}/{d}" if rel else d) in tree]


def disc_check(path, want):
    try:
        return disc_fits(path, want), False
    except OSError:
        return True, True


# Yields the share relative path of every game a rule finds, whether that game is a folder,
# and whether its disc header could not be read this time, so the rule cannot tell if the game is its own
def candidates(share, rule):
    base = os.path.join(share, *rule["folder"].split("/"))
    if not os.path.isdir(base):
        # A folder the share still lists but can't be read means the share is failing, not that its games are gone
        if rule["folder"].split("/")[0] in os.listdir(share):
            raise OSError(f"couldn't read {rule['folder']}")
        return
    exclude = rule.get("exclude", [])
    marker = rule.get("dirs")

    def enter(rel, dirs):
        if not rule.get("recursive"):
            return []
        prefix = f"{rel}/" if rel else ""
        return [d for d in dirs if not matches(prefix + d, exclude) and prefix + d not in games_found]

    games_found = set()

    def find_games(rel, dirs):
        root, prefix = os.path.join(base, *rel.split("/")) if rel else base, f"{rel}/" if rel else ""
        games_found.update(prefix + d for d, found in zip(dirs, each(lambda d: has_file(os.path.join(root, d, marker)), dirs)) if found)
        return enter(rel, dirs)

    for rel, dirs, files in walk(base, find_games if marker else enter):
        root, prefix = os.path.join(base, *rel.split("/")) if rel else base, f"{rel}/" if rel else ""
        if marker:
            for d in dirs:
                if prefix + d in games_found and matches(d, rule.get("match", ["*"])) and not matches(prefix + d, exclude):
                    yield f"{rule['folder']}/{prefix}{d}", True, False
            continue
        games = [f for f in files if matches(f, rule.get("match", ["*"])) and not matches(prefix + f, exclude)]
        checks = (
            each(lambda f, root=root: disc_check(os.path.join(root, f), rule["disc"]), games) if rule.get("disc") else [(True, False)] * len(games)
        )
        for f, (fits, unsure) in zip(games, checks):
            if fits:
                yield f"{rule['folder']}/{prefix}{f}", False, unsure


# Maps every link path to the share path it should point at
# A game whose disc header could not be read keeps only the links it already has, given as `have`
# Links to games that are folders also go in `folders` when it's given
def plan(conf, have=None, folders=None):
    links, skipped = {}, set(conf["skip"])
    # The rules scan their folders at once and are taken in order, so the first rule still wins a shared name
    found = each(lambda rule: list(candidates(conf["share"], rule)), conf["rule"])
    for rule, games in zip(conf["rule"], found):
        for rel, is_dir, unsure in games:
            if rel in skipped:
                continue
            inner = rel[len(rule["folder"]) + 1 :]
            name = conf["renames"].get(rel) or conf.get("names", {}).get(rel) or default_name(rule, inner, is_dir)
            link = os.path.join(conf["roms"], *rule["system"].split("/"), name)
            # A game is its entry two levels into the share, as the keep picker counts it
            local = "/".join(rel.split("/")[:2]) in conf.get("kept", ())
            target = os.path.join(conf["kept_dir"] if local else conf.get("via", conf["share"]), *rel.split("/"))
            if unsure and (have or {}).get(link) != target:
                continue
            if links.get(link, target) != target:
                print(f"  {rel} skipped since another game already uses the name {name}", file=sys.stderr)
                continue
            links[link] = target
            if is_dir and folders is not None:
                folders.add(link)
    return links | {link: target for link, target in cia_links(conf).items() if link not in links}


# Links for the 3DS games the shared list only has as .cia files, except the ones installed in Azahar, which link_titles links
def cia_links(conf):
    games = [g for g in conf.get("cias", []) if g["file"] not in conf["skip"]]
    if not games or not runs_cia():
        return {}
    sdmc, links = azahar_sdmc(), {}
    for g in games:
        path = os.path.join(conf["share"], *g["file"].split("/"))
        tid = g["title_id"].lower()
        if not os.path.isfile(path) or sdmc and title_content(os.path.join(sdmc, *TITLES, tid[:8], tid[8:])):
            continue
        name = conf["renames"].get(g["file"]) or g["rom"]
        local = "/".join(g["file"].split("/")[:2]) in conf.get("kept", ())
        base = conf["kept_dir"] if local else conf.get("via", conf["share"])
        links[os.path.join(conf["roms"], g["system"], name)] = os.path.join(base, *g["file"].split("/"))
    return links


# The first release of the suite's Azahar that opens a .cia by itself, as its version and build
CIA_AZAHAR = (2127, 1, 1, 8)


# True when the Azahar this PC starts games with opens a .cia. Someone's own Azahar still asks to install it
def runs_cia():
    import suite_core

    return tuple(int(n) for n in re.findall(r"\d+", suite_core.azahar_release())) >= CIA_AZAHAR


# Maps every symlink under the roms folder that points into the share or its streaming mirror to its target
def existing(conf):
    mirror = [expand(STREAM)] + ([conf["kept_dir"]] if conf.get("kept_dir") else [])
    found, prefixes = {}, tuple({p + os.sep for p in [conf["share"], conf.get("via", conf["share"]), *mirror]})
    stack = [conf["roms"]]
    while stack:
        try:
            entries = list(os.scandir(stack.pop()))
        except OSError:
            continue
        for entry in entries:
            if entry.is_symlink():
                target = read_link(entry.path)
                if target.startswith(prefixes):
                    found[entry.path] = target
            elif entry.is_dir():
                stack.append(entry.path)
    return found


# The links a complete scan wants, which raises OSError when any part of the share couldn't be read
def full_plan(conf, have, folders=None):
    want = plan(conf, have, folders)
    if not any(os.scandir(conf["share"])):
        raise OSError("the shared folder looks empty")
    return want


# Why the shared game list says the file behind a link isn't a game to link, or None
def not_a_game(conf, target):
    for base in (conf["share"], conf.get("via"), expand(STREAM), conf.get("kept_dir")):
        if base and target.startswith(base + os.sep):
            return conf.get("not_games", {}).get(os.path.relpath(target, base).replace(os.sep, "/"))
    return None


# Adds and repoints links. A link whose game is gone is only noted, since only a person can confirm it should go
def apply(conf, dry_run=False):
    import game_list

    have, folders = existing(conf), set()
    try:
        want = full_plan(conf, have, folders)
    except OSError as e:
        print(f"Couldn't read the whole shared folder, so no links changed: {e}")
        return False
    # A game that is linked under another name now doesn't need its old link
    moved = {t for link, t in want.items() if link not in have}
    renamed = sorted(link for link, t in have.items() if link not in want and t in moved)
    # An encrypted or damaged file never was a playable game, so its link needs no review
    broken = sorted(link for link, t in have.items() if link not in want and not_a_game(conf, t) in game_list.FAULTS)
    gone = sorted(link for link in have if link not in want and link not in renamed and link not in broken)
    for link in {*renamed, *broken}:
        print(f"unlink {link}, " + ("which has a new name" if link in renamed else "since its file can't be played"))
        if not dry_run:
            os.remove(link)
    made = 0
    for link, target in sorted(want.items()):
        if have.get(link) == target:
            continue
        if os.path.lexists(link) and link not in have:
            print(f"  left alone since it is not a share link: {link}", file=sys.stderr)
            continue
        print(f"link {link}")
        made += 1
        if not dry_run:
            if link in have:
                os.remove(link)
            os.makedirs(os.path.dirname(link), exist_ok=True)
            os.symlink(target, link, target_is_directory=link in folders)
    if conf.get("removals") and not dry_run:
        write_json(conf["removals"], {"links": gone})
    print(f"{len(want)} games linked with {made} new and {len(gone)} waiting for you to confirm removing them")
    return True


# Lists the links waiting for review and leaves out any that no longer exist
def removals(path=REMOVALS):
    return [link for link in read_json(path).get("links", []) if os.path.lexists(link)]


def same_path(path):
    return os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))


# The link behind a game file when the share is connected and a full scan confirms that game is gone, or None
def dead_link(conf, path):
    if not share_ready(conf["share"]):
        return None
    have = existing(conf)
    links = {same_path(link): link for link in have}
    here, link = path, None
    while not link and here != os.path.dirname(here):
        link = links.get(same_path(here))
        here = os.path.dirname(here)
    if not link or os.path.exists(link):
        return None
    try:
        return None if link in full_plan(conf, have) else link
    except OSError:
        return None


# Copies what belongs to a game before its link goes: its saves by name, Steam art, shortcut details and playtime
def backup_game(link, target):
    import save_sync
    import steam_games
    import text_vdf
    import vdf

    name = os.path.basename(link)
    stem = os.path.splitext(name)[0]
    folder = REMOVED / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}"
    info = {"link": link, "target": target, "shortcuts": [], "saves": [], "notes": []}
    for set_name, root, *_ in save_sync.save_sets():
        for dirpath, _, files in os.walk(root):
            for f in files:
                if f == stem or f.startswith(stem + "."):
                    source = Path(dirpath) / f
                    rel = source.relative_to(root)
                    dest = folder / "saves" / set_name / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, dest)
                    info["saves"].append(f"{set_name}/{rel.as_posix()}")
    try:
        for account in steam_games.accounts():
            try:
                config = text_vdf.loads((account / "config/localconfig.vdf").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                config = {}
            apps = config.get("UserLocalConfigStore", {}).get("Software", {}).get("Valve", {}).get("Steam", {}).get("apps", {})
            for entry in steam_games.read_shortcuts(account)[1].values():
                launch = f"{entry.get('Exe', '')} {entry.get('LaunchOptions', '')}"
                if name not in launch:
                    continue
                appid = vdf.unsigned(entry["appid"])
                info["shortcuts"].append(
                    {
                        "account": account.name,
                        "appid": appid,
                        "name": entry.get("AppName") or entry.get("appname") or "",
                        "launch": launch.strip(),
                        "minutes_played": int(apps.get(str(vdf.signed(entry["appid"])), {}).get("Playtime", 0) or 0),
                    }
                )
                for art in (account / "config/grid").glob(f"{appid}*"):
                    if art.is_file():
                        dest = folder / "art" / account.name / art.name
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(art, dest)
    except (OSError, ValueError, KeyError) as e:
        info["notes"].append(f"Couldn't read every Steam detail: {e}")
    info["notes"].append("Saves stay in their folders. Emulators that name saves by title ID can't be matched by file name")
    write_json(folder / "game.json", info)
    return folder


# Removes links a person confirmed, once a fresh scan agrees each game is gone and its details are backed up
def remove_links(conf, links):
    have = existing(conf)
    want = full_plan(conf, have)
    done = []
    for link in links:
        if link not in have or link in want or os.path.exists(link) and not not_a_game(conf, have[link]):
            print(f"kept {link} since its game is there")
            continue
        folder = backup_game(link, have[link])
        os.remove(link)
        done.append(link)
        print(f"removed {link}, backup in {folder}")
    if conf.get("removals"):
        write_json(conf["removals"], {"links": [l for l in removals(conf["removals"]) if l not in done]})
    return done


# Copies the PS2 BIOS dump on the share into the ~/Emulation/bios folder and its ROM0 main image also under the bin name PCSX2 is set to
def copy_ps2_bios(share, dest=None):
    src, dest = os.path.join(share, *PS2_BIOS.split("/")), dest or expand(BIOS)
    if not os.path.isdir(src):
        return
    for name in sorted(os.listdir(src)):
        stem, ext = os.path.splitext(name)
        for out in [name] + ([stem + ".bin"] if ext.upper() == ".ROM0" else []):
            target = os.path.join(dest, out)
            if not os.path.exists(target):
                os.makedirs(dest, exist_ok=True)
                shutil.copyfile(os.path.join(src, name), target)
                print(f"copy {target}")


# Prints a skip list and renames that rebuild exactly the share links already in the roms folder
def capture(conf):
    def by_target(links):
        def rel(t):
            return os.path.relpath(t, conf["share"] if t.startswith(conf["share"] + os.sep) else expand(STREAM))

        return {rel(t).replace(os.sep, "/"): os.path.basename(l) for l, t in links.items()}

    have = by_target(existing(conf))
    planned = by_target(plan(dict(conf, skip=[], renames={})))
    print("skip = [")
    for rel in sorted(set(planned) - set(have)):
        print(f"    {toml_string(rel)},")
    print("]\n\n[renames]")
    for rel in sorted(have):
        if rel in planned and planned[rel] != have[rel]:
            print(f"{toml_string(rel)} = {toml_string(have[rel])}")
    for rel in sorted(set(have) - set(planned)):
        print(f"# no rule finds {rel}", file=sys.stderr)


# The file of an installed 3DS title that Azahar starts, which is the content with index 0 in its TMD
def title_content(folder):
    content = os.path.join(folder, "content")
    try:
        tmd = next(e.path for e in sorted(os.scandir(content), key=lambda e: e.name) if e.name.endswith(".tmd"))
        with open(tmd, "rb") as f:
            data = f.read()
    except (OSError, StopIteration):
        return ""
    head = TMD_HEADER.get(int.from_bytes(data[:4], "big"))
    if head is None or len(data) < head + 0xC4:
        return ""
    chunks = head + 0xC4 + 64 * 0x24
    for i in range(int.from_bytes(data[head + 0x9E : head + 0xA0], "big")):
        rec = data[chunks + i * 0x30 : chunks + i * 0x30 + 8]
        if len(rec) == 8 and int.from_bytes(rec[4:6], "big") == 0:
            app = os.path.join(content, f"{int.from_bytes(rec[:4], 'big'):08x}.app")
            return app if os.path.isfile(app) else ""
    return ""


# Azahar's sdmc folder on this machine, found the way save sync finds it
def azahar_sdmc():
    import save_sync

    return next((str(s[1]) for s in save_sync.save_sets() if s[0] == "azahar"), "")


# Links the games installed into Azahar's storage that the Steam games manifest names by title ID, and returns the titles
# of the ones that had no link before. They aren't files on the share, so without this a PC gets no shortcut for them
def link_titles(manifest=None, sdmc=None, dry_run=False):
    import steam_games

    path = manifest or next((p for p in (steam_games.MANIFEST, steam_games.SHIPPED) if p.exists()), None)
    if not path:
        return []
    m = steam_games.load_manifest(path)
    games = [g for g in m["game"] if g.get("title_id")]
    sdmc = sdmc if sdmc is not None else azahar_sdmc() if games else ""
    if not sdmc:
        return []
    titles = os.path.normcase(os.path.join(sdmc, *TITLES)) + os.sep
    made = []
    for g in games:
        tid = g["title_id"].lower()
        content = title_content(os.path.join(sdmc, *TITLES, tid[:8], tid[8:]))
        system = m["systems"].get(g["system"], {})
        link = os.path.join(m["roms"], *system.get("folder", g["system"]).split("/"), g["rom"])
        old = read_link(link) if os.path.islink(link) else ""
        if not content or os.path.normcase(old) == os.path.normcase(content):
            continue
        # A link the owner made to anything other than an installed title or its .cia is theirs, as is any real file
        if os.path.lexists(link) and not os.path.normcase(old).startswith(titles) and not old.lower().endswith(".cia"):
            print(f"  left alone since it is not an installed title link: {link}", file=sys.stderr)
            continue
        print(f"link {link}")
        if not old:
            made.append(g["title"])
        if not dry_run:
            if old:
                os.remove(link)
            os.makedirs(os.path.dirname(link), exist_ok=True)
            os.symlink(content, link)
    return made


# Removes the links to installed titles whose files are gone
def drop_title_links():
    import steam_games

    if not steam_games.MANIFEST.exists():
        return
    m = steam_games.load_manifest(steam_games.MANIFEST)
    for g in m["game"]:
        link = steam_games.rom_path(m, g)
        if g.get("title_id") and os.path.islink(link) and not os.path.exists(link) and not read_link(link).lower().endswith(".cia"):
            os.remove(link)


# Takes out the games an earlier version installed into Azahar from their .cia files, with their tickets. Saves stay
def drop_installs(force=False):
    import save_sync

    record = SHARE / "installed-titles.json"
    games = read_json(record)
    if not games or not force and (not runs_cia() or save_sync.emulator_running()):
        return
    if sys.platform != "win32":
        subprocess.run(["systemctl", "--user", "stop", "htpc-title-install"], capture_output=True)
    for tid, info in games.items():
        sdmc = Path(info["sdmc"])
        shutil.rmtree(sdmc.joinpath(*TITLES, tid[:8].lower(), tid[8:].lower(), "content"), ignore_errors=True)
        for ticket in (sdmc.parent / "nand/dbs/ticket.db").glob(f"{tid.upper()}.*.tik"):
            ticket.unlink(missing_ok=True)
    drop_title_links()
    print(f"Took {len(games)} installed games out of Azahar, and their saves stay")
    shutil.rmtree(SHARE / "title-installers", ignore_errors=True)
    for old in (SHARE / "titles-not-installed.json", SHARE / "title-install.pid", record):
        old.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description="Link the shared ROM folder into the ~/Emulation/roms folders")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--roms", help="build the links here instead of the configured roms folder")
    parser.add_argument("--dry-run", action="store_true", help="show what would change")
    parser.add_argument("--capture", action="store_true", help="print a skip list and renames that match the current links")
    parser.add_argument("--scan", action="store_true", help="link new games without adding any to Steam, for the tray app's manual scan")
    parser.add_argument("--dead", metavar="GAME", help="print the link of a game whose file is confirmed gone from the share")
    parser.add_argument("--remove", nargs="+", metavar="LINK", help="back up and remove links whose games are confirmed gone")
    args = parser.parse_args()
    conf = load(args.config)
    if args.roms:
        conf["roms"] = expand(args.roms)
    if args.dead:
        link = dead_link(conf, args.dead)
        if link:
            print(link)
        return 0 if link else 1
    if args.remove:
        if not share_ready(conf["share"]):
            print("The shared folder isn't connected, so no links were removed")
            return 1
        try:
            remove_links(conf, args.remove)
        except OSError as e:
            print(f"Couldn't remove the links: {e}")
            return 1
        return 0
    # Installed games don't need the share, so they are linked even while it is away
    if not args.capture and not args.roms:
        try:
            if not args.dry_run:
                drop_installs()
                drop_title_links()
            made = link_titles(dry_run=args.dry_run)
            # They are already in the manifest, so the new game scan never sees them. Marked pending, their shortcuts go in
            # the same way a new game's do: straight away with Steam closed, or from the tray app's button
            if made and not args.dry_run:
                import steam_games

                if steam_games.MANIFEST.exists() and steam_games.is_applied():
                    steam_games.add_pending(made)
        except (OSError, ValueError) as e:
            print(f"Couldn't link the installed 3DS games: {e}", file=sys.stderr)
    if not share_ready(conf["share"]):
        print(f"{conf['share']} is not mounted or is empty so nothing was changed")
        return 0
    if not args.capture and not args.roms:
        conf = follow_list(conf, args)
    if args.capture:
        capture(conf)
    else:
        if not apply(conf, args.dry_run):
            return 0
        if not args.dry_run and not args.roms:
            if sys.platform != "win32":
                copy_ps2_bios(conf["share"])
            if not args.scan:
                sync_steam()
    return 0


# Takes over the newest shared game list, for the link names here and this PC's list of Steam games
def follow_list(conf, args):
    import game_list
    import steam_games

    try:
        shared = game_list.load(conf["share"])
        if not shared:
            print("No shared game list yet, so games are named by this PC's own list. htpc-game-list makes one")
            return conf
        days = game_list.age_days(shared)
        if days is not None and days > game_list.OLD_DAYS:
            print(f"The shared game list was last updated {days:.0f} days ago. Run htpc-game-list to update it")
        if not args.dry_run and steam_games.MANIFEST.exists():
            steam_games.follow_shared(str(steam_games.MANIFEST), conf["renames"])
        return load(args.config)
    except (OSError, ValueError) as e:
        print(f"Couldn't take over the shared game list: {e}", file=sys.stderr)
        return conf


# Gives newly linked games their Steam shortcuts when the Steam game shortcuts part is on
def sync_steam():
    import steam_games

    try:
        if steam_games.MANIFEST.exists() and (steam_games.is_applied() or steam_games.pending()):
            steam_games.sync(str(steam_games.MANIFEST))
    except (OSError, ValueError, RuntimeError) as e:
        print(f"could not add new games to Steam: {e}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
