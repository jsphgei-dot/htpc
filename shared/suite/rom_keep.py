#!/usr/bin/env python3
# Keeps the games picked in HTPC Suite and the ones played lately on this Windows PC: each is copied from the shared folder
# into a local folder laid out like the share, and the ROM links point at the copy once it's whole
# Windows has no FUSE for the game streaming cache, so a played game is copied whole beside the share instead of through it
# The ROM link task runs fetch, then relinks, then drop, so a link never points at a copy that isn't there
# Usage: rom_keep.py [status]
import json
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rom_stream  # noqa: E402
from suite_common import HOME, SHARE, read_json, write_json  # noqa: E402

KEPT = HOME / "Emulation/roms-kept"
ON = SHARE / "rom-keep-on"
# Each whole copy's files with their size and change time on the share, so a game changed there is copied again
RECORD = KEPT / ".htpc-kept.json"
# Copies are built here and moved into place whole, so a link never meets half a game
PARTIAL = KEPT / ".partial"
LOCK = SHARE / "rom-keep.lock"
# When each game was last started, newest first, so the least recently played copies make room
PLAYED = SHARE / "rom-keep-played.json"
PLAYED_MAX = 50
STATUS_SECONDS = 2


def log(text):
    rom_stream.log(f"keep: {text}")


def record():
    return read_json(RECORD)


def played_games():
    return read_json(PLAYED).get("games", [])


# Notes the game a launch line plays as the most recent one and returns it, or None when it isn't on the share
def played(args):
    if not ON.exists():
        return None
    rel = rom_stream.stream_game(args)
    if rel:
        write_json(PLAYED, {"games": [rel] + [g for g in played_games() if g != rel][: PLAYED_MAX - 1]})
    return rel


# Picked games first, then the rest by how recently they were played
def priority():
    picked = rom_stream.chosen()
    return picked + [rel for rel in played_games() if rel not in picked]


# The copies that fit the limit in priority order, so a newly played game pushes out the least recently played ones
def keeping(have):
    limit, used, keep = rom_stream.limit_gb() << 30, 0, set()
    for rel in priority():
        if rel in have and used + size_of(have[rel]) <= limit:
            used += size_of(have[rel])
            keep.add(rel)
    return keep


# The games whose copies are whole and still wanted, which the ROM links point at
def ready():
    if not ON.exists():
        return set()
    return {rel for rel in keeping(record()) if (KEPT / rel).exists()}


def size_of(files):
    return sum(f[1] for f in files)


# How the picker and the tray show the copies: what's kept and how far each copy in progress has got
def write_status(copying=None):
    kept = [
        {"system": rel.split("/")[0], "game": rel.split("/", 1)[1], "size": size_of(files)} for rel, files in sorted(record().items()) if "/" in rel
    ]
    games = [{"system": rel.split("/")[0], "game": rel.split("/", 1)[1], "percent": percent} for rel, percent in (copying or {}).items()]
    write_json(
        rom_stream.STATUS,
        {"time": time.time(), "kept": kept, "games": games, "used": sum(k["size"] for k in kept), "limit": rom_stream.limit_gb() << 30},
    )


# Only one run copies or deletes at a time, and Windows frees the lock when its process ends however it ends
class Locked:
    def __enter__(self):
        import msvcrt

        LOCK.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(LOCK, "a+")
        try:
            msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            self.f.close()
            return False
        return True

    def __exit__(self, *exc):
        if not self.f.closed:
            import msvcrt

            try:
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            self.f.close()


def remove(path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


# Copies one game's files into the partial folder in chunks, then swaps it into place
def copy_game(rel, files, copying):
    total, done, shown = size_of(files) or 1, 0, 0.0
    building = PARTIAL / rel
    remove(building)
    for file_rel, _, _ in files:
        src, dest = rom_stream.SOURCE / file_rel, PARTIAL / file_rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        with open(src, "rb") as fin, open(dest, "wb") as fout:
            while chunk := fin.read(rom_stream.CHUNK):
                fout.write(chunk)
                done += len(chunk)
                if time.monotonic() - shown >= STATUS_SECONDS:
                    shown = time.monotonic()
                    copying[rel] = done * 100 // total
                    write_status(copying)
        shutil.copystat(src, dest)
    target = KEPT / rel
    remove(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(building, target)


# Copies every picked or recently played game that isn't whole here yet or changed on the share, within the limit and the
# free space. Copies pushed out of the limit are deleted by drop once their links point back at the share
def fetch():
    if not ON.exists():
        return
    with Locked() as mine:
        if not mine:
            print("another run is copying the kept games")
            return
        have = record()
        wanted = rom_stream.chosen()
        limit = rom_stream.limit_gb() << 30
        used = 0
        copying = {}
        for rel in priority():
            try:
                files = rom_stream.files_of(rom_stream.SOURCE, rel)
            except OSError as e:
                print(f"{rel} isn't reachable on the share, so it stays as it is: {e}", file=sys.stderr)
                if rel in have and used + size_of(have[rel]) <= limit:
                    used += size_of(have[rel])
                continue
            files = [list(f) for f in files]
            size = size_of(files)
            if used + size > limit:
                if rel in wanted:
                    log(f"left {rel} on the share since it doesn't fit the {limit >> 30} GB limit")
                continue
            used += size
            if have.get(rel) == files and (KEPT / rel).exists():
                continue
            KEPT.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(KEPT).free - size < rom_stream.RESERVE:
                log(f"left {rel} on the share since copying it would leave less than {rom_stream.RESERVE >> 30} GB free")
                continue
            print(f"copying {rel}")
            log(f"copying {rel}")
            copying[rel] = 0
            write_status(copying)
            try:
                copy_game(rel, files, copying)
            except OSError as e:
                log(f"couldn't copy {rel}, will try again on the next run: {e}")
                print(f"couldn't copy {rel}: {e}", file=sys.stderr)
                copying.pop(rel, None)
                continue
            have[rel] = files
            write_json(RECORD, have)
            copying.pop(rel, None)
            write_status(copying)
            log(f"kept {rel}")
        # Whole copies were moved out, so what's left is empty folders or a copy that failed
        shutil.rmtree(PARTIAL, ignore_errors=True)
        write_status()


# Deletes copies that are no longer wanted or no longer fit, after the links have moved back to the share, and any half
# built copy
def drop():
    with Locked() as mine:
        if not mine:
            return
        have = record()
        wanted = keeping(have) if ON.exists() else set()
        for rel in sorted(set(have) - wanted):
            try:
                remove(KEPT / rel)
            except OSError as e:
                log(f"left the copy of {rel} for now, since it's in use: {e}")
                continue
            del have[rel]
            write_json(RECORD, have)
            log(f"deleted the kept copy of {rel}")
        if PARTIAL.exists():
            shutil.rmtree(PARTIAL, ignore_errors=True)
        if ON.exists():
            write_status()


def main(argv):
    if argv[:1] == ["status"]:
        print(json.dumps({"on": ON.exists(), "ready": sorted(ready()), "chosen": rom_stream.chosen()}, indent=1))
        return 0
    print(__doc__ or "usage: rom_keep.py status", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
