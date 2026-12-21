#!/usr/bin/env python3
# What Keep games on this PC left on a Windows PC: whole copies of games in a local folder laid out like the share, which
# the ROM links point at until the game streaming cache is turned on and takes them over
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from suite_common import HOME, SHARE, read_json, write_json  # noqa: E402

KEPT = HOME / "Emulation/roms-kept"
ON = SHARE / "rom-keep-on"
# Each whole copy's files with their size and change time on the share, the same list the cache keeps for a game
RECORD = KEPT / ".htpc-kept.json"


def record():
    return read_json(RECORD)


# The whole copies, which the ROM links point at
def ready():
    if not ON.exists():
        return set()
    return {rel for rel in record() if (KEPT / rel).exists()}


# Moves each whole copy into the cache as a finished game, so it isn't downloaded again. The cache checks each one against
# the share when it starts. The folder goes once every copy moved, and the copies stop counting as kept either way
def move_into(cache):
    import rom_stream

    whole = True
    for rel, files in sorted(record().items()):
        if not (KEPT / rel).exists():
            continue
        game = cache / str(time.time_ns())
        try:
            for f, _, _ in files:
                (game / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.move(KEPT / f, game / f)
            write_json(game / rom_stream.MANIFEST, {"game": rel, "files": files})
            rom_stream.log(f"took the copy of {rel} over from Keep games on this PC")
        except OSError as e:
            whole = False
            rom_stream.log(f"left the copy of {rel} in {KEPT}, since it couldn't move into the cache: {e}")
    ON.unlink(missing_ok=True)
    if whole:
        shutil.rmtree(KEPT, ignore_errors=True)
    return whole


if __name__ == "__main__":
    print(sorted(ready()))
    sys.exit(0)
