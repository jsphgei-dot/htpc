#!/usr/bin/env python3
# Read only mirror of the shared ROM folder that starts a game straight from the network, copies the whole game to disk
# in the background while it plays, then serves it from disk and deletes the copy once the game has been closed a while
# A game is only copied once it is really played, since emulators open every game briefly to fill their game lists
# A read the copy does not have yet waits for a lost network to come back instead of failing, so a drop pauses the game
import contextlib
import errno
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from suite_common import HOME, SHARE  # noqa: E402

SOURCE = HOME / "Emulation/roms-share"
MOUNT = HOME / "Emulation/roms-stream"
CACHE = Path(os.environ.get("XDG_CACHE_HOME") or HOME / ".cache") / "htpc-stream"
ON = SHARE / "rom-stream-on"
LOG = SHARE / "rom-stream.log"
# How far each game in play has copied, for the HTPC Suite panel in Steam
STATUS = SHARE / "rom-stream-status.json"
CHUNK = 1 << 20
# The copy holds off this long at most while the game waits on the network so it never starves
YIELD_SECONDS = 2
# A game counts as played once this much of it was read or it stayed open this long
START_BYTES = 16 << 20
START_SECONDS = 15
# The copy is deleted this long after the game's last file closed, which covers an emulator reopening it
IDLE_SECONDS = 120
# Never copy a game that would leave less free space than this
RESERVE = 10 << 30
# How long a read the copy cannot answer keeps waiting for the network before the game gets an error
NET_WAIT = 600


def log(text):
    try:
        if LOG.exists() and LOG.stat().st_size > 1_000_000:
            LOG.replace(LOG.with_suffix(".log.old"))
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")
    except OSError:
        pass


# The game a path belongs to is its entry two levels into the share, like GC ROMs/Melee.iso or a Wii U game folder
def game_of(rel):
    parts = rel.split("/")
    return "/".join(parts[:2])


class Copy:
    """One file of a game copied to disk chunk by chunk, with a note of which chunks are there"""

    def __init__(self, rel, size, path):
        self.rel, self.size, self.path = rel, size, path
        self.chunks = (size + CHUNK - 1) // CHUNK
        self.have = bytearray(self.chunks)
        self.left = self.chunks
        path.parent.mkdir(parents=True, exist_ok=True)
        self.fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
        os.ftruncate(self.fd, size)
        self.hint = 0

    def has(self, offset, size):
        if self.left == 0:
            return True
        last = min(offset + max(size, 1), self.size) - 1
        return all(self.have[i] for i in range(offset // CHUNK, last // CHUNK + 1)) if last >= offset else True

    def close(self):
        try:
            os.close(self.fd)
        except OSError:
            pass


class Game:
    def __init__(self, rel):
        self.rel = rel
        self.opens = 0
        self.read = 0
        self.last_close = time.time()
        self.copies = {}
        self.started = False
        self.waiting = 0
        self.idle = threading.Event()
        self.idle.set()
        self.waiting_lock = threading.Lock()
        self.cancel = threading.Event()
        self.dir = CACHE / str(time.time_ns())

    # The copy holds off while any read of this game waits on the network
    @contextlib.contextmanager
    def reading(self):
        with self.waiting_lock:
            self.waiting += 1
            self.idle.clear()
        try:
            yield
        finally:
            with self.waiting_lock:
                self.waiting -= 1
                if not self.waiting:
                    self.idle.set()


class Stream:
    def __init__(self, source=SOURCE, cache=CACHE, reserve=RESERVE):
        self.source, self.cache, self.reserve = Path(source), Path(cache), reserve
        self.lock = threading.Lock()
        self.games = {}
        self.attrs = {}
        self.listings = {}
        self.handles = {}
        self.next_fh = 1

    def src(self, path):
        return self.source / path.lstrip("/")

    # Lookups ----------------------------------------------------------------------------------------------------------

    # What was seen once is remembered, so a game whose network dropped can still look up its own files
    def getattr(self, path, fh=None):
        try:
            st = os.stat(self.src(path))
        except OSError as e:
            # A share that went away can also answer that nothing is there, which only counts for games not in play
            game = self.games.get(game_of(path.lstrip("/")))
            if path in self.attrs and (e.errno != errno.ENOENT or (game and (game.opens > 0 or game.copies))):
                return self.attrs[path]
            raise
        attrs = {k: getattr(st, k) for k in ("st_size", "st_mtime", "st_atime", "st_ctime", "st_nlink", "st_uid", "st_gid")}
        # Read only, since nothing on the share is ever changed from here
        attrs["st_mode"] = st.st_mode & ~0o222
        self.attrs[path] = attrs
        return attrs

    def readdir(self, path, fh):
        try:
            names = os.listdir(self.src(path))
            self.listings[path] = names
        except OSError:
            if path not in self.listings:
                raise
            names = self.listings[path]
        return [".", ".."] + names

    def statfs(self, path):
        st = os.statvfs(self.source)
        return {k: getattr(st, k) for k in ("f_bsize", "f_frsize", "f_blocks", "f_bfree", "f_bavail", "f_files", "f_ffree",
                                            "f_favail", "f_flag", "f_namemax")}

    # Files ------------------------------------------------------------------------------------------------------------

    def open(self, path, flags):
        if flags & (os.O_WRONLY | os.O_RDWR):
            raise OSError(errno.EROFS, "read only")
        rel = path.lstrip("/")
        try:
            fd = os.open(self.src(path), os.O_RDONLY)
        except OSError:
            if not self.copied(rel):
                raise
            fd = None
        with self.lock:
            game = self.games.get(game_of(rel))
            if game is None:
                game = self.games[game_of(rel)] = Game(game_of(rel))
            game.opens += 1
            fh = self.next_fh
            self.next_fh += 1
            self.handles[fh] = [rel, fd, game, time.time()]
        return fh

    def copied(self, rel):
        game = self.games.get(game_of(rel))
        c = game and game.copies.get(rel)
        return bool(c and c.left == 0)

    # A game list scan opens a game for a moment and reads a few KB, while playing keeps it open and reads far more
    def read(self, path, size, offset, fh):
        rel, fd, game, opened = self.handles[fh]
        game.read += size
        if not game.started and (game.read > START_BYTES or time.time() - opened > START_SECONDS):
            self.start(game)
        c = game.copies.get(rel)
        if c and c.has(offset, size):
            return os.pread(c.fd, size, offset)
        if c:
            c.hint = offset // CHUNK
        with game.reading():
            return self.net_read(fh, rel, size, offset, c)

    # The share is retried until it answers, and the copy answers instead as soon as the downloader gets there
    def net_read(self, fh, rel, size, offset, c):
        end = time.time() + NET_WAIT
        warned = False
        while True:
            fd = self.handles[fh][1]
            try:
                if fd is None:
                    fd = self.handles[fh][1] = os.open(self.source / rel, os.O_RDONLY)
                return os.pread(fd, size, offset)
            except OSError as e:
                if not warned:
                    log(f"waiting for the share to read {rel}: {e}")
                    warned = True
                if fd is not None:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                    self.handles[fh][1] = None
                if c and c.has(offset, size):
                    return os.pread(c.fd, size, offset)
                if time.time() > end:
                    raise OSError(errno.EIO, "the share did not come back")
                time.sleep(1)

    def release(self, path, fh):
        rel, fd, game, _ = self.handles.pop(fh)
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        with self.lock:
            game.opens -= 1
            if game.opens <= 0:
                game.last_close = time.time()
        return 0

    # Copying ----------------------------------------------------------------------------------------------------------

    def files_of(self, game):
        top = self.source / game.rel
        if top.is_file():
            return [(game.rel, top.stat().st_size)]
        found = []
        for dirpath, _, names in os.walk(top):
            for name in names:
                p = Path(dirpath) / name
                found.append((p.relative_to(self.source).as_posix(), p.stat().st_size))
        return found

    def start(self, game):
        with self.lock:
            if game.started:
                return
            game.started = True
        threading.Thread(target=self.download, args=(game,), daemon=True).start()

    def download(self, game):
        try:
            files = self.files_of(game)
        except OSError as e:
            log(f"could not list {game.rel}, it plays from the network: {e}")
            return
        total = sum(size for _, size in files)
        self.cache.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(self.cache).free - total < self.reserve:
            log(f"not enough free space to copy {game.rel} ({total >> 20} MB), it plays from the network")
            return
        log(f"copying {game.rel} ({total >> 20} MB)")
        began = time.time()
        # Files the game has open come first, then the rest of the game
        open_now = {h[0] for h in list(self.handles.values()) if h[2] is game}
        for rel, size in sorted(files, key=lambda f: (f[0] not in open_now, f[0])):
            c = Copy(rel, size, game.dir / rel)
            game.copies[rel] = c
            if not self.fill(game, c):
                return
        log(f"copied {game.rel} in {time.time() - began:.0f} s, it now plays from disk")

    def fill(self, game, c):
        src = None
        while c.left and not game.cancel.is_set():
            i = next((j % c.chunks for j in range(c.hint, c.hint + c.chunks) if not c.have[j % c.chunks]), None)
            if i is None:
                break
            game.idle.wait(YIELD_SECONDS)
            try:
                if src is None:
                    src = os.open(self.source / c.rel, os.O_RDONLY)
                data = os.pread(src, CHUNK, i * CHUNK)
            except OSError as e:
                log(f"copy of {c.rel} waiting for the share: {e}")
                if src is not None:
                    try:
                        os.close(src)
                    except OSError:
                        pass
                    src = None
                game.cancel.wait(5)
                continue
            os.pwrite(c.fd, data, i * CHUNK)
            c.have[i] = 1
            c.left -= 1
            c.hint = i + 1
        if src is not None:
            os.close(src)
        return not game.cancel.is_set()

    def status(self):
        games = []
        for g in list(self.games.values()):
            copies = list(g.copies.values())
            if not g.started:
                continue
            total = sum(c.chunks for c in copies) or 1
            games.append({"game": g.rel.split("/")[-1], "system": g.rel.split("/")[0], "open": g.opens > 0,
                          "percent": round(100 * sum(c.chunks - c.left for c in copies) / total) if copies else 0,
                          "copying": bool(copies)})
        return {"games": games, "time": time.time()}

    def write_status(self):
        from suite_common import write_json

        write_json(STATUS, self.status())

    # A game nobody has open for a while is forgotten and its copy deleted
    def tidy(self, now=None):
        now = now or time.time()
        with self.lock:
            done = [g for g in self.games.values() if g.opens <= 0 and now - g.last_close > IDLE_SECONDS]
            for g in done:
                del self.games[g.rel]
        for g in done:
            g.cancel.set()
            for c in g.copies.values():
                c.close()
            shutil.rmtree(g.dir, ignore_errors=True)
            if g.copies:
                log(f"deleted the copy of {g.rel}")


def mount(stream, where=MOUNT):
    import mfusepy as fuse

    # Every call answers with the share's own error, and anything unexpected becomes an I/O error instead of a crash
    def guarded(op):
        method = getattr(stream, op)

        def call(self, *args):
            try:
                return method(*args)
            except OSError as e:
                raise fuse.FuseOSError(e.errno or errno.EIO)
            except Exception as e:  # noqa: BLE001
                log(f"{op} failed: {e!r}")
                raise fuse.FuseOSError(errno.EIO)
        return call

    ops = type("HtpcStream", (fuse.Operations,), {op: guarded(op) for op in ("getattr", "readdir", "statfs", "open", "read", "release")})
    fuse.FUSE(ops(), str(where), foreground=True, ro=True, fsname="htpc-stream", attr_timeout=5, entry_timeout=5)


def tidy_loop(stream):
    while True:
        time.sleep(2)
        try:
            stream.tidy()
            stream.write_status()
        except Exception as e:  # noqa: BLE001
            log(f"tidy failed: {e!r}")


def main():
    # A crash can leave a dead mount and old copies behind
    for tool in ("fusermount3", "fusermount"):
        if shutil.which(tool):
            subprocess.run([tool, "-uz", str(MOUNT)], capture_output=True)
            break
    shutil.rmtree(CACHE, ignore_errors=True)
    MOUNT.mkdir(parents=True, exist_ok=True)
    stream = Stream()
    threading.Thread(target=tidy_loop, args=(stream,), daemon=True).start()
    log(f"serving {SOURCE} at {MOUNT}")
    mount(stream)
    return 0


if __name__ == "__main__":
    sys.exit(main())
