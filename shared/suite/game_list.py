#!/usr/bin/env python3
# Fills the shared list of games and each Steam account's save index from what is really on the shared ROM folder
# Runs by hand on any PC, the one sharing the folder included, which passes its own folder with --folder
import argparse
import datetime
import json
import os
import re
import shutil
import socket
import sys
import time
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rom_links
import save_sync
import share_priority
import steam_games
import vdf
from suite_common import SHARE, each, expand, read_json, write_json

FOLDER = "HTPC Suite"
NAME = "games.json"
VERSION = 1
# This PC's copy of the shared list, used while the share is away
COPY = SHARE / "shared-games.json"
# A scan that loses more games than both of these keeps the old list, since a drive may be missing
LOST_MOST = 5
LOST_PART = 0.2
# A scan older than this is worth a reminder
OLD_DAYS = 2
# Every save set as the share holds it, whatever this PC has installed
SETS = {
    "dolphin-gc": save_sync.DOLPHIN_GC,
    "dolphin-wii": save_sync.DOLPHIN_WII,
    "pcsx2": save_sync.PCSX2,
    "melonds": (["*.sav"], []),
    "azahar": save_sync.AZAHAR,
    "cemu": save_sync.CEMU,
    "retroarch": (["**"], []),
}
RETROARCH = ("gba", "gb", "gbc", "nes", "snes", "n64")
# The save sets each console's emulator syncs around a game
GAME_SETS = {
    "nds": ("melonds",),
    "n3ds": ("azahar",),
    "gc": ("dolphin-gc", "dolphin-wii"),
    "wii": ("dolphin-gc", "dolphin-wii"),
    "wiiu": ("cemu",),
    "ps2": ("pcsx2",),
    **{s: ("retroarch",) for s in RETROARCH},
}
# File types that hold a game, for counting the ones no rule takes
GAME_FILES = tuple(
    [
        ".cci",
        ".3ds",
        ".cia",
        ".nds",
        ".gba",
        ".gb",
        ".gbc",
        ".nes",
        ".sfc",
        ".smc",
        ".z64",
        ".n64",
        ".v64",
        ".iso",
        ".rvz",
        ".gcz",
        ".ciso",
        ".wbfs",
        ".chd",
        ".nsp",
        ".xci",
        ".zip",
        ".7z",
    ]
)
# Real 3DS games have a unique ID below this, and homebrew picks one above it
RETAIL_3DS = 0x2000


# Reading IDs out of game files ----------------------------------------------------------------------------------------


def _le(data, at, size=4):
    return int.from_bytes(data[at : at + size], "little")


# The title ID and extra data IDs of a 3DS program, read from its NCCH header. None when it is encrypted
def ncch_codes(head):
    if head[0x100:0x104] != b"NCCH" or len(head) < 0xA00 or not head[0x18F] & 4:
        return None
    title = head[0x118:0x120][::-1].hex()
    return {"title": title, "extdata": sorted({f"{n:08x}" for n in (_le(head, 0x430, 8), int(title[8:], 16) >> 8) if 0 < n < 1 << 32})}


def codes_cci(path):
    return ncch_codes(rom_links.read_at(path, _le(rom_links.read_at(path, 0x120, 4), 0) * 0x200, 0xA00))


# The title ID comes from the installer's own TMD, so an encrypted one still says which game it is
def codes_cia(path):
    align = lambda n: (n + 63) & ~63
    head = rom_links.read_at(path, 0, 0x6000)
    if len(head) < 0x20 or _le(head, 0) != 0x2020:
        return None
    tmd = align(_le(head, 0)) + align(_le(head, 8)) + align(_le(head, 12))
    start = tmd + align(_le(head, 16))
    size = rom_links.TMD_HEADER.get(int.from_bytes(head[tmd : tmd + 4], "big"))
    if size is None:
        return None
    program = head[start : start + 0xA00]
    if len(program) < 0xA00:
        program = rom_links.read_at(path, start, 0xA00)
    codes = ncch_codes(program) or {}
    names = {}
    if _le(head, 20) >= 0x3AC0:
        icon = rom_links.read_at(path, start + align(_le(head, 24, 8)) + 0x400, 0x408)
        # The long English title, whose lines are the series and the game
        text = icon[0x288:0x388].decode("utf-16-le", "replace").split("\0")[0] if icon[:4] == b"SMDH" else ""
        names = {"name": " ".join(text.split())} if text.strip() else {}
    return {**codes, **names, "title": head[tmd + size + 0x4C : tmd + size + 0x54].hex()}


def codes_disc(path):
    head = rom_links.read_at(path, 0, 0x80)
    base = 0x58 if head[:3] in (b"RVZ", b"WIA") else 0
    code = head[base : base + 4].decode("latin-1")
    return {"disc": code} if re.fullmatch(r"[A-Z0-9]{4}", code) else None


def codes_wiiu(path):
    title = rom_links.read_at(os.path.join(path, "title.tmd"), 0x18C, 8).hex()
    return {"title": title} if len(title) == 16 else None


# The disc code PCSX2 saves are named after, like SLUS-20326, from the disc's SYSTEM.CNF
def codes_ps2(path):
    if not path.lower().endswith(".iso"):
        return None
    sectors = lambda at, size: rom_links.read_at(path, at * 2048, size)
    root = sectors(16, 2048)
    if root[1:6] != b"CD001":
        return None
    entries, at = sectors(_le(root, 158), min(_le(root, 166), 1 << 16)), 0
    while at < len(entries):
        size = entries[at]
        if not size:
            at = (at // 2048 + 1) * 2048
            continue
        name = entries[at + 33 : at + 33 + entries[at + 32]]
        if name.upper().startswith(b"SYSTEM.CNF"):
            text = sectors(_le(entries, at + 2), min(_le(entries, at + 10), 4096)).decode("latin-1")
            m = re.search(r"BOOT2?\s*=.*?([A-Z]{4})_(\d{3})\.(\d{2})", text)
            return {"disc": f"{m[1]}-{m[2]}{m[3]}"} if m else None
        at += size
    return None


READERS = {"n3ds": codes_cci, "gc": codes_disc, "wii": codes_disc, "wiiu": codes_wiiu, "ps2": codes_ps2}


# The game list --------------------------------------------------------------------------------------------------------


def stem(name):
    return PurePosixPath(name).stem


# Titles compared without case, marks or tags, so a replaced file still finds its game
def same_title(title):
    return re.sub(r"[^a-z0-9]+", "", steam_games.clean_title(title).lower())


# Every game the link rules find, as (system, link name, share path), and the systems' folders
def linked_games(conf, manifest):
    by_folder = {tuple(s.get("folder", key).split("/")): key for key, s in manifest["systems"].items()}
    out = []
    for link, target in rom_links.plan(conf).items():
        *folder, name = os.path.relpath(link, conf["roms"]).split(os.sep)
        system = by_folder.get(tuple(folder), "wiiu" if folder[0] == "wiiu" else folder[0])
        out.append((system, name, os.path.relpath(target, conf["share"]).replace(os.sep, "/")))
    return out


# True for a listed 3DS game that is a .cia file, which only the suite's Azahar opens
def is_cia(game):
    return game.get("file", "").lower().endswith(".cia")


# Every .cia on the share
def installers(conf):
    rules = {r["folder"]: {**r, "match": ["*.cia"]} for r in conf["rule"] if r["system"] == "n3ds"}
    return sorted({rel for rule in rules.values() for rel, _, _ in rom_links.candidates(conf["share"], rule)})


UNREADABLE = "the file can't be read"
ENCRYPTED = "encrypted, and Azahar only runs decrypted games"
EXCLUDED = "left out in the link settings"
# What is wrong with a game file that can never get a shortcut as it is. The other files left out are left out on purpose
FAULTS = {
    UNREADABLE: "the file is damaged or isn't a game",
    ENCRYPTED: "it's encrypted, and Azahar only runs decrypted games",
}


# Games the link settings leave out by name, such as Wii games in a Wii U wrapper
def excluded(conf):
    out = set()
    for rule in conf["rule"]:
        if rule.get("exclude") and rule["exclude"] is not rom_links.GUESS_EXCLUDE:
            every = {rel for rel, _, _ in rom_links.candidates(conf["share"], {**rule, "exclude": []})}
            out |= every - {rel for rel, _, _ in rom_links.candidates(conf["share"], rule)}
    return sorted(out)


# The title stored in an installer's icon, or one made from its file name
def cia_title(rel, codes):
    name = re.sub(r"^[0-9a-f]{16}\s+", "", re.sub(r"\.(standard|piratelegit|legit)$", "", stem(PurePosixPath(rel).name)), flags=re.IGNORECASE)
    title = codes.get("name") or steam_games.clean_title(name) or stem(PurePosixPath(rel).name)
    return re.sub(r"[™®©]", "", title).strip()


# Adds each file's size, time and codes, keeping the codes read last time when the file hasn't changed
def describe(share, found, known):
    def one(item):
        system, rel, reader = item
        path = os.path.join(share, *rel.split("/"))
        st = os.stat(os.path.join(path, "title.tmd") if system == "wiiu" else path)
        info = {"size": st.st_size, "time": int(st.st_mtime)}
        old = known.get(rel, {})
        if "codes" in old and all(old.get(k) == v for k, v in info.items()):
            return {**info, "codes": old["codes"]}
        return {**info, "codes": reader(path) if reader else None}

    return each(one, found)


# Entries this PC and the suite's own list know, the shared list's first since it is the newest
def known_entries(shared, manifests):
    out, seen = [], set()
    for gid, g in shared.get("games", {}).items():
        out.append({**g, "id": int(gid)})
        seen |= {int(gid), *g.get("aliases", [])}
    listed = {e["id"]: e for e in out}
    for rank, m in enumerate(manifests):
        for g in m["game"]:
            if g.get("sgdb") and (old := listed.get(g["appid"])) and not old.get("sgdb"):
                old |= {k: g[k] for k in ("sgdb", "art") if k in g}
            if g["appid"] not in seen:
                seen.add(g["appid"])
                keep = {k: g[k] for k in ("title", "system", "rom", "title_id", "sgdb", "art") if k in g}
                out.append({**keep, "id": g["appid"], "added": rank > 0})
                listed[g["appid"]] = out[-1]
    return out


# Gives a found game its entry: the one with its file name, else a listed one of the same title whose own file is gone
def match(found, entries):
    by_rom, spare = {}, {}
    names = {(system, name.lower()) for system, name, *_ in found}
    for e in entries:
        key = (e["system"], e["rom"].lower())
        by_rom.setdefault(key, e)
        if key not in names:
            spare.setdefault((e["system"], same_title(e["title"])), []).append(e)
    out, used = {}, set()
    titles = {}
    for system, name, *_ in found:
        titles.setdefault((system, same_title(stem(name))), []).append(name)
    for i, (system, name, *_) in enumerate(found):
        own = by_rom.get((system, name.lower()))
        title = (system, same_title(stem(name)))
        old = [e for e in spare.get(title, []) if e["id"] not in used and e.get("title_id") is None]
        # An entry made for this file alone gives way to the older one, while any with picked details stays
        if len(old) == 1 and len(titles[title]) == 1 and (own is None or own.get("added")):
            used.add(old[0]["id"])
            aliases = {*old[0].get("aliases", []), *([own["id"], *own.get("aliases", [])] if own else [])}
            out[i] = {**old[0], "aliases": sorted(aliases), "was": old[0]["rom"]}
        elif own is not None:
            out[i] = own
    return out


def fresh_id(system, name, taken):
    n = 0
    while (gid := vdf.shortcut_id(f"htpc-suite/{system}/", name + (f"#{n}" if n else ""))) in taken:
        n += 1
    return gid


# The new shared list, with what changed since the old one. Raises OSError when the share can't be read in full
def build(conf, manifests, shared):
    manifest = manifests[0]
    linked = linked_games(conf, manifest)
    cias = installers(conf)
    known = {g["file"]: g for g in [*shared.get("games", {}).values(), *shared.get("other", {}).values()] if g.get("file")}
    facts = describe(conf["share"], [(s, rel, READERS.get(s)) for s, _, rel in linked] + [("cia", rel, codes_cia) for rel in cias], known)
    entries = known_entries(shared, manifests)
    by_title = {e["title_id"].lower(): e for e in entries if e.get("title_id")}
    matched = match(linked, [e for e in entries if not e.get("title_id")])
    games, other = {}, {}
    taken_ids = {e["id"] for e in entries}
    taken = {e["title"].lower() for e in entries}

    def keep(entry, **more):
        gid = entry.pop("id")
        entry.pop("added", None)
        games[str(gid)] = {k: v for k, v in {**entry, **more, "active": True}.items() if v not in (None, [])}

    for i, (system, name, rel) in enumerate(linked):
        entry = dict(matched.get(i) or {})
        if not entry:
            title = steam_games.clean_title(name if system == "wiiu" else stem(name)) or stem(name)
            if title.lower() in taken:
                title = f"{title} ({steam_games.CONSOLES.get(system, system)})"
            taken.add(title.lower())
            entry = {"id": fresh_id(system, name, taken_ids), "title": title, "system": system, "added": True}
            taken_ids.add(entry["id"])
        # A merged entry keeps the name that saves may follow until fill_saves has looked for them
        keep(entry, rom=name, file=rel, **facts[i])
    playable = {(f["codes"] or {}).get("title") for (system, *_), f in zip(linked, facts) if system == "n3ds"}
    for rel, info in zip(cias, facts[len(linked) :]):
        title = (info["codes"] or {}).get("title", "").lower()
        entry = by_title.get(title)
        # Only a decrypted program shows its extra data IDs
        locked = "extdata" not in (info["codes"] or {})
        if entry and str(entry["id"]) not in games and title not in playable and not locked:
            keep(dict(entry), file=rel, **info)
            continue
        if not title:
            why = UNREADABLE
        elif not title.startswith("00040000"):
            why = "an update or add-on for another game"
        elif int(title[8:], 16) >> 8 >= RETAIL_3DS:
            why = "a homebrew tool"
        elif locked:
            why = ENCRYPTED
        elif entry or title in playable:
            why = "a second copy of a listed game"
        else:
            name = cia_title(rel, info["codes"])
            name = f"{name} ({steam_games.CONSOLES.get('n3ds', 'n3ds')})" if name.lower() in taken else name
            rom = re.sub(r'[<>:"/\\|?*]', "", name).strip(" .") + ".app"
            entry = {"id": fresh_id("n3ds", rom, taken_ids), "title": name, "system": "n3ds", "rom": rom, "title_id": title}
            taken.add(name.lower())
            taken_ids.add(entry["id"])
            by_title[title] = entry
            keep(dict(entry), file=rel, **info)
            continue
        other[rel] = {"file": rel, "why": why, **info}
    used = {g["file"] for g in games.values()} | set(other)
    other |= {rel: {"file": rel, "why": EXCLUDED} for rel in excluded(conf) if rel not in used}
    # A game whose file is gone keeps its ID, names and art for the day it comes back
    merged = {a for g in games.values() for a in g.get("aliases", [])}
    for e in entries:
        gid = str(e["id"])
        if gid not in games and e["id"] not in merged:
            games[gid] = {k: v for k, v in e.items() if k not in ("id", "active", "added")} | {"active": False}
    return {"version": VERSION, "games": games, "other": other}


# How many game files each top folder of the share holds that no rule takes
def left_out(conf, games):
    used = {g["file"] for g in games["games"].values() if g.get("file") and g["active"]} | set(games["other"])

    def count(folder):
        found = rom_links.walk(os.path.join(conf["share"], folder))
        files = (f"{folder}/{rel}/{f}" if rel else f"{folder}/{f}" for rel, _, names in found for f in names)
        return sum(f.lower().endswith(GAME_FILES) and f not in used for f in files)

    tops = sorted({r["folder"].split("/")[0] for r in conf["rule"] if not r.get("dirs")} & set(os.listdir(conf["share"])))
    return {t: n for t, n in zip(tops, each(count, tops)) if n}


# The save index -------------------------------------------------------------------------------------------------------


# Every save of an account on the share by set. A folder that can't be read raises, since a gap would look complete
def account_saves(root):
    def one(name):
        base = root / name
        if not base.is_dir():
            return {}
        inc, exc = ([save_sync.glob_regex(g) for g in globs] for globs in SETS[name])
        enter = lambda rel, dirs: [d for d in dirs if not d.startswith(".htpc")]
        files = [f"{rel}/{f}" if rel else f for rel, _, names in rom_links.walk(base, enter) for f in names if not f.endswith(save_sync.TMP)]
        return {name: sorted(f for f in files if any(r.match(f) for r in inc) and not any(r.match(f) for r in exc))}

    return {k: v for part in each(one, SETS) for k, v in part.items()}


# The saves on the share that belong to a game, by set, or None when there's no telling whether they are all of them
def saves_of(game, saves):
    system, codes = game["system"], game.get("codes") or {}
    name = stem(game["rom"]).lower() if system != "wiiu" else ""
    if system == "nds":
        own = {"melonds": [f for f in saves.get("melonds", []) if stem(f).lower() == name]}
    elif system in RETROARCH:
        own = {"retroarch": [f for f in saves.get("retroarch", []) if stem(f).lower() == name]}
    elif system == "n3ds":
        if "extdata" not in codes:
            return None
        low = codes["title"][8:]
        find = re.compile(rf"/title/[0-9a-f]{{8}}/{low}/|/extdata/00000000/({'|'.join(codes['extdata']) or 'none'})/", re.IGNORECASE)
        own = {"azahar": [f for f in saves.get("azahar", []) if find.search(f)]}
    elif system == "wiiu":
        if not codes.get("title"):
            return None
        own = {"cemu": [f for f in saves.get("cemu", []) if f.lower().split("/")[1:2] == [codes["title"][8:]]]}
    elif system in ("gc", "wii"):
        cards = saves.get("dolphin-gc", [])
        if not codes.get("disc") or any(f.lower().endswith(".raw") for f in cards):
            return None
        wii = codes["disc"].encode().hex()
        own = {
            "dolphin-gc": [f for f in cards if f"-{codes['disc']}-" in PurePosixPath(f).name],
            "dolphin-wii": [f for f in saves.get("dolphin-wii", []) if system == "wii" and f.lower().split("/")[2:3] == [wii]],
        }
    elif system == "ps2":
        if not codes.get("disc"):
            return None
        find = re.compile(rf"\.ps2/B[A-Z]{re.escape(codes['disc'])}")
        own = {"pcsx2": [f for f in saves.get("pcsx2", []) if find.search(f)]}
        cards = {f.split("/")[0] for f in own["pcsx2"]}
        own["pcsx2"] += [f for f in saves.get("pcsx2", []) if f.split("/")[0] in cards and save_sync.SEED.match(f)]
    else:
        return None
    return own


# The index with every game whose saves are all known added. What a PC learned while playing always stays
def fill_saves(index, games, saves):
    out, claimed, added, unsure = json.loads(json.dumps(index)), set(), [], []
    for g in games.values():
        if not g["active"]:
            continue
        own = saves_of(g, saves)
        if own is None:
            unsure.append(g["title"])
            continue
        claimed |= {(s, f) for s, files in own.items() for f in files}
        key = save_sync.game_key(g["rom"])
        entry = {s: list(dict.fromkeys([*index.get(key, {}).get(s, []), *files])) for s, files in own.items()}
        if not any(own.values()) or any(len(f) > save_sync.GAME_FILES_MAX for f in entry.values()):
            continue
        if entry != index.get(key):
            added.append(g["title"])
            out[key] = entry
    loose = [f"{s}/{f}" for s, files in saves.items() for f in files if (s, f) not in claimed]
    return out, {"changed": added, "unsure": unsure, "loose": loose}


# A replaced game keeps its old name when that is the only one with saves, so it finds them
def keep_save_names(games, accounts):
    clashes = []
    for g in games.values():
        was = g.pop("was", None)
        if not was or not g["active"]:
            continue
        old = {**g, "rom": stem(was) + PurePosixPath(g["rom"]).suffix}
        has = lambda x: any(any((saves_of(x, s) or {}).values()) for s in accounts.values())
        if old["system"] in ("nds", *RETROARCH) and has(old):
            if has(g):
                clashes.append(g["title"])
            else:
                g["rom"] = old["rom"]
    return clashes


# Running it -----------------------------------------------------------------------------------------------------------


# Replaces a file and keeps the copy it replaces beside it
def replace_json(path, data):
    if path.exists():
        shutil.copyfile(path, path.with_name(path.name + ".bak"))
    write_json(path, data)


def manifests():
    found = [p for p in (steam_games.SHIPPED, steam_games.MANIFEST) if p.exists()]
    here = Path(__file__).with_name("steam-games.toml")
    if not steam_games.SHIPPED.exists() and here.exists():
        found.insert(0, here)
    return [steam_games.load_manifest(p) for p in found]


def link_rules():
    return rom_links.DEFAULT_CONFIG if rom_links.DEFAULT_CONFIG.exists() else Path(__file__).with_name("rom-links.toml")


def config(folder):
    conf = rom_links.load(link_rules())
    share = expand(folder) if folder else conf["share"]
    if share != conf["share"]:
        conf["rule"] = [r for r in conf["rule"] if r.get("exclude") is not rom_links.GUESS_EXCLUDE]
        conf["rule"] += rom_links.guessed_rules(share, conf["rule"], conf.get("ignore", []))
    # A game someone unlinked on this PC alone is still on the share
    return {**conf, "share": share, "via": share, "names": {}, "kept": set(), "kept_dir": "", "skip": [], "cias": []}


def scan(folder=None, dry_run=False, out=None, accept_missing=False):
    started = time.monotonic()
    conf = config(folder)
    share = Path(conf["share"])
    if not share.is_dir() or not any(os.scandir(share)):
        raise OSError(f"{share} isn't connected or is empty, so nothing was changed")
    place = Path(out) if out else share / FOLDER
    path = place / NAME
    with share_priority.Job(share_priority.PLAYING, "the search for games"):
        if dry_run:
            return _scan(conf, share, path, place, started, out, True, accept_missing)
        place.mkdir(parents=True, exist_ok=True)
        with save_sync.IndexLock(path):
            return _scan(conf, share, path, place, started, out, False, accept_missing)


def _scan(conf, share, path, place, started, out, dry_run, accept_missing):
    old = read_json(path)
    if old.get("version", VERSION) > VERSION:
        raise OSError("the shared game list was made by a newer HTPC Suite. Update this PC first")
    root = share / "Saves"
    accounts = sorted(d.name for d in os.scandir(root) if d.is_dir() and d.name.isdigit()) if root.is_dir() else []
    jobs = [lambda: build(conf, manifests(), old), *(lambda a=a: account_saves(root / a) for a in accounts)]
    new, *saves = each(lambda job: job(), jobs)
    saves = dict(zip(accounts, saves))
    active = {k for k, g in old.get("games", {}).items() if g["active"]}
    now = {k for k, g in new["games"].items() if g["active"]}
    still = {str(a) for g in new["games"].values() for a in g.get("aliases", [])}
    still |= {k for k in active - now if old["games"][k].get("file") in new["other"]}
    lost = sorted(old["games"][k]["title"] for k in active - now - still)
    if len(lost) > max(LOST_MOST, LOST_PART * len(active)) and not accept_missing:
        raise OSError(
            f"{len(lost)} of {len(active)} games are gone from the share, so the old list was kept. Run it again with --accept-missing if that's right"
        )
    clashes = keep_save_names(new["games"], saves)
    new["left_out"] = left_out(conf, new)
    new["updated"] = datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
    new["by"] = socket.gethostname()
    names = {k: set(g.get("aliases", [])) for k, g in old.get("games", {}).items()}
    merged = [g["title"] for k, g in new["games"].items() if set(g.get("aliases", [])) - names.get(k, set())]
    report = {"games": len(now), "new": sorted(new["games"][k]["title"] for k in now - active), "lost": lost, "clashes": clashes}
    report |= {"merged": sorted(merged), "other": new["other"], "left_out": new["left_out"]}
    if not dry_run:
        replace_json(path, new)
    report["saves"] = {}
    for acct in accounts:
        index = (place / "Saves" if out else root) / acct / save_sync.GAMES
        before = read_json(root / acct / save_sync.GAMES)
        filled, note = fill_saves(before, new["games"], saves[acct])
        if not dry_run and note["changed"]:
            index.parent.mkdir(parents=True, exist_ok=True)
            with save_sync.IndexLock(index):
                filled, note = fill_saves(read_json(root / acct / save_sync.GAMES), new["games"], saves[acct])
                replace_json(index, filled)
        note |= {"before": len(before), "after": len(filled), "files": sum(map(len, saves[acct].values()))}
        report["saves"][acct] = note
    report["seconds"] = round(time.monotonic() - started, 1)
    return report


# The shared list, or this PC's copy of it while the share is away. Empty when no scan ever ran
def load(share=None):
    try:
        path = Path(share or rom_links.load(link_rules())["share"]) / FOLDER / NAME
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("version") == VERSION and data.get("games"):
            if data != read_json(COPY):
                write_json(COPY, data)
            return data
    except (OSError, ValueError):
        pass
    return local()


# This PC's copy, which never waits for the share
def local():
    data = read_json(COPY)
    return data if data.get("version") == VERSION else {}


# The game files that can't get a Steam shortcut until someone replaces them, each with what is wrong with it
def problems(data=None):
    other = (local() if data is None else data).get("other", {})
    return {rel: FAULTS[o["why"]] for rel, o in sorted(other.items()) if o.get("why") in FAULTS}


def problem_lines(data=None):
    return [f"{PurePosixPath(rel).name} can't be added to Steam: {why}" for rel, why in problems(data).items()]


# The games that are on the share, each with its ID
def active(data):
    return [{**g, "id": int(gid)} for gid, g in data.get("games", {}).items() if g.get("active")]


def age_days(data):
    try:
        return (datetime.datetime.now(datetime.UTC) - datetime.datetime.fromisoformat(data["updated"])).total_seconds() / 86400
    except (KeyError, ValueError, TypeError):
        return None


def show(report, dry_run):
    print(f"{report['games']} games on the shared folder" + (", nothing written since this is a dry run" if dry_run else ""))
    for key, text in (
        ("new", "new"),
        ("lost", "gone from the share"),
        ("merged", "kept their entry after a new file"),
        ("clashes", "have saves under two names"),
    ):
        if report[key]:
            names = report[key]
            print(f"  {len(names)} {text}: {', '.join(names[:12])}{' and more' if len(names) > 12 else ''}")
    for rel, o in report["other"].items():
        print(f"  left out, {o['why']}: {rel}")
    for folder, n in report["left_out"].items():
        print(f"  left out by the link rules: {n} files in {folder}")
    for acct, s in report["saves"].items():
        print(
            f"Steam account {acct}: {s['after']} games in the save index, {s['before']} before. {len(s['loose'])} of {s['files']} saves belong to no listed game"
        )
        if s["unsure"]:
            print(f"  these still get the full check, since their saves can't be told apart: {', '.join(s['unsure'])}")
    print(f"Done in {report['seconds']} s")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fill the shared game list and save indexes from the shared ROM folder")
    parser.add_argument("command", nargs="?", choices=("scan", "status"), default="scan")
    parser.add_argument("--folder", help="the shared folder, when it isn't the one the ROM links use")
    parser.add_argument("--dry-run", action="store_true", help="show what would change")
    parser.add_argument("--out", help="write the lists here instead of on the shared folder")
    parser.add_argument("--accept-missing", action="store_true", help="accept that many games are gone from the share")
    parser.add_argument("--json", action="store_true", help="print the whole report as JSON")
    args = parser.parse_args(argv)
    if args.command == "status":
        data = load(expand(args.folder) if args.folder else None)
        days = age_days(data)
        print(
            f"{sum(g['active'] for g in data['games'].values())} games, scanned {days:.1f} days ago"
            if data and days is not None
            else "no scan has run yet"
        )
        return 0 if data else 1
    try:
        report = scan(args.folder, args.dry_run, args.out, args.accept_missing)
    except (OSError, TimeoutError) as e:
        print(f"The game list wasn't updated: {e}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report, indent=1))
    else:
        show(report, args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
