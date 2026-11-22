#!/usr/bin/env python3
# Links shared ROM folder games into the EmuDeck roms folders and only ever touches links into the share
import argparse
import fnmatch
import os
import re
import shutil
import stat
import sys
import tomllib
from pathlib import PurePosixPath

from suite_common import CONFIG, SHARE, expand, read_link, toml_string

DEFAULT_CONFIG = CONFIG / "rom-links.toml"
# With the game streaming cache on, links go through its mirror of the share instead of straight to the share
STREAM_ON = SHARE / "rom-stream-on"
STREAM = "~/Emulation/roms-stream"
TAGS = re.compile(r"\s*\[[^\]]*\]")
PS2_BIOS = "PS2 ROMs/ps2 bios"
BIOS = "~/Emulation/bios"


def load(path):
    with open(path, "rb") as f:
        conf = tomllib.load(f)
    conf["share"] = expand(conf.get("share", "~/Emulation/roms-share"))
    conf["roms"] = expand(conf.get("roms", "~/Emulation/roms"))
    conf["via"] = expand(STREAM) if sys.platform != "win32" and STREAM_ON.exists() else conf["share"]
    # On Windows the games kept on this PC link to their local copies instead
    conf["kept_dir"], conf["kept"] = "", set()
    if sys.platform == "win32":
        import rom_keep

        conf["kept_dir"], conf["kept"] = str(rom_keep.KEPT), rom_keep.ready()
    conf.setdefault("rule", [])
    conf.setdefault("skip", [])
    conf.setdefault("renames", {})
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


# GameCube or Wii from a disc image header, None when the file isn't a disc image this can read
# A header the share fails to give raises OSError, since a lost read says nothing about the game
def disc_kind(path):
    if path.lower().endswith(".wbfs"):
        return "wii"
    with open(path, "rb") as f:
        head = f.read(0x80)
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


def stop_scan(error):
    raise error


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
    for root, dirs, files in os.walk(base, onerror=stop_scan):
        rel_root = os.path.relpath(root, base).replace(os.sep, "/")
        rel_root = "" if rel_root == "." else rel_root + "/"
        dirs.sort()
        if marker:
            for d in list(dirs):
                if has_file(os.path.join(root, d, marker)):
                    dirs.remove(d)
                    if matches(d, rule.get("match", ["*"])) and not matches(rel_root + d, exclude):
                        yield f"{rule['folder']}/{rel_root}{d}", True, False
        else:
            for f in sorted(files):
                rel = rel_root + f
                if matches(f, rule.get("match", ["*"])) and not matches(rel, exclude):
                    unsure = False
                    if rule.get("disc"):
                        try:
                            if not disc_fits(os.path.join(root, f), rule["disc"]):
                                continue
                        except OSError:
                            unsure = True
                    yield f"{rule['folder']}/{rel}", False, unsure
        if rule.get("recursive"):
            dirs[:] = [d for d in dirs if not matches(rel_root + d, exclude)]
        else:
            dirs.clear()


# Maps every link path to the share path it should point at
# A game whose disc header could not be read keeps only the links it already has, given as `have`
def plan(conf, have=None):
    links, skipped = {}, set(conf["skip"])
    for rule in conf["rule"]:
        for rel, is_dir, unsure in candidates(conf["share"], rule):
            if rel in skipped:
                continue
            inner = rel[len(rule["folder"]) + 1 :]
            name = conf["renames"].get(rel) or default_name(rule, inner, is_dir)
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
    return links


# Maps every symlink under the roms folder that points into the share or its streaming mirror to its target
def existing(conf):
    mirror = [conf["kept_dir"]] if conf.get("kept_dir") else [] if sys.platform == "win32" else [expand(STREAM)]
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


# Changes links only after a complete scan, since a share that fails partway looks like its games are gone
def apply(conf, dry_run=False):
    have = existing(conf)
    try:
        want = plan(conf, have)
        if not any(os.scandir(conf["share"])):
            raise OSError("the shared folder looks empty")
    except OSError as e:
        print(f"Couldn't read the whole shared folder, so no links changed: {e}")
        return False
    made = removed = 0
    for link, target in have.items():
        if want.get(link) != target:
            print(f"remove {link}")
            removed += 1
            if not dry_run:
                os.remove(link)
    for link, target in sorted(want.items()):
        if have.get(link) == target:
            continue
        if os.path.lexists(link):
            print(f"  left alone since it is not a share link: {link}", file=sys.stderr)
            continue
        print(f"link {link}")
        made += 1
        if not dry_run:
            os.makedirs(os.path.dirname(link), exist_ok=True)
            os.symlink(target, link, target_is_directory=os.path.isdir(target))
    print(f"{len(want)} games linked with {made} new and {removed} removed")
    return True


# Copies the PS2 BIOS dump on the share into the EmuDeck bios folder and its ROM0 main image also under the bin name PCSX2 is set to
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


def main():
    parser = argparse.ArgumentParser(description="Link the shared ROM folder into the EmuDeck roms folders")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--roms", help="build the links here instead of the configured roms folder")
    parser.add_argument("--dry-run", action="store_true", help="show what would change")
    parser.add_argument("--capture", action="store_true", help="print a skip list and renames that match the current links")
    parser.add_argument("--scan", action="store_true", help="link new games without adding any to Steam, for the tray app's manual scan")
    args = parser.parse_args()
    conf = load(args.config)
    if args.roms:
        conf["roms"] = expand(args.roms)
    if not share_ready(conf["share"]):
        print(f"{conf['share']} is not mounted or is empty so nothing was changed")
        return 0
    if args.capture:
        capture(conf)
    else:
        keep = sys.platform == "win32" and not args.dry_run and not args.roms
        if keep:
            import rom_keep

            rom_keep.fetch()
            conf["kept"] = rom_keep.ready()
        if not apply(conf, args.dry_run):
            return 0
        if keep:
            rom_keep.drop()  # pyright: ignore[reportPossiblyUnboundVariable]
        if not args.dry_run and not args.roms:
            if sys.platform != "win32":
                copy_ps2_bios(conf["share"])
            if not args.scan:
                sync_steam()
    return 0


# Gives newly linked games their Steam shortcuts when the Steam game shortcuts part is on
def sync_steam():
    import steam_games

    try:
        if steam_games.MANIFEST.exists() and steam_games.is_applied():
            steam_games.sync(str(steam_games.MANIFEST))
    except (OSError, ValueError, RuntimeError) as e:
        print(f"could not add new games to Steam: {e}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
