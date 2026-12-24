#!/usr/bin/env python3
# Read only mirror of the shared ROM folder that starts a game straight from the network, copies the whole game to disk
# in the background while it plays, then serves it from disk and keeps it until newer games need the room
# A game is only copied once it is really played, since emulators open every game briefly to fill their game lists
# A read the copy does not have yet waits for a lost network to come back instead of failing, so a drop pauses the game
# Linux mounts it through FUSE and Windows through WinFsp's FUSE layer, both with mfusepy
import contextlib
import errno
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import share_priority  # noqa: E402
from suite_common import CONFIG, HOME, SHARE, read_json, read_link, write_json  # noqa: E402

WINDOWS = sys.platform == "win32"
SOURCE = HOME / "Emulation/roms-share"
MOUNT = HOME / "Emulation/roms-stream"
if WINDOWS:
    CACHE = Path(os.environ.get("LOCALAPPDATA") or HOME / "AppData/Local") / "htpc-stream"
else:
    CACHE = Path(os.environ.get("XDG_CACHE_HOME") or HOME / ".cache") / "htpc-stream"
ON = SHARE / "rom-stream-on"
# HTPC Suite asks for every kept copy to be deleted by making this file
CLEAR = SHARE / "rom-stream-clear"
RESTART = SHARE / "rom-stream-restart"
LOG = SHARE / "rom-stream.log"
# The Windows server's PID, so turning the cache off ends it and nothing else
PID = SHARE / "rom-stream.pid"
# How far each game in play has copied, for the HTPC Suite panel in Steam
STATUS = SHARE / "rom-stream-status.json"
# Copies wait while this exists, from the Pause downloads button on the sync notice
PAUSED = SHARE / "rom-stream-paused"
CHUNK = 1 << 20
# The copy holds off this long at most while the game waits on the network so it never starves
YIELD_SECONDS = 2
# A game counts as played once this much of it was read while it stayed open. Time open proves nothing, since Cemu's game
# list scan holds every file of a Wii U game open while it reads a few small ones
START_BYTES = 16 << 20
# An unfinished copy is deleted this long after the game's last file closed, which covers an emulator reopening it
IDLE_SECONDS = 120
# Never copy a game that would leave less free space than this
RESERVE = 10 << 30
# Copies of all games together stay under this many GB, set from HTPC Suite
# Games chosen in HTPC Suite are always kept, and the least recently played of the rest go first when room is needed
SETTINGS = CONFIG / "rom-stream.json"
# The games chosen to keep, which the service empties when the cache is cleared
CHOSEN = CONFIG / "rom-stream-keep.json"
# Each finished copy notes its files and when they changed on the share, so a reboot keeps it and a changed game drops it
MANIFEST = "game.json"
DEFAULT_LIMIT_GB = 5
# How long a read the copy cannot answer keeps waiting for the network before the game gets an error
NET_WAIT = 600
# After the share failed a lookup, folders that kept games can answer skip it this long so offline lookups stay quick
DOWN_SECONDS = 30
# A hung share can hold a lookup for minutes, so lookups a kept game doesn't need stop waiting after this long
ASK_SECONDS = 3
# Lookups still stuck on a hung share, past which no more are started
MAX_ASKS = 4
# A chosen game that could not be downloaded is tried again after this long
RETRY_SECONDS = 300
# An update replaces these files under the running service, which then restarts on them once no game is open or copying
CODE = tuple(Path(__file__).resolve().parent / f for f in ("rom_stream.py", "suite_common.py", "share_priority.py"))
# Windows opens files as text unless told otherwise, which ends a read at the first 0x1A byte
BINARY = getattr(os, "O_BINARY", 0)

if hasattr(os, "pread"):
    pread, pwrite = os.pread, os.pwrite
else:
    # Windows has no positional reads, so each descriptor's seek and read go together under its own lock
    _fd_locks = {}
    _fd_locks_lock = threading.Lock()

    def _fd_lock(fd):
        with _fd_locks_lock:
            return _fd_locks.setdefault(fd, threading.Lock())

    def pread(fd, size, offset):
        with _fd_lock(fd):
            os.lseek(fd, offset, os.SEEK_SET)
            return os.read(fd, size)

    def pwrite(fd, data, offset):
        with _fd_lock(fd):
            os.lseek(fd, offset, os.SEEK_SET)
            return os.write(fd, data)


def code_stamp():
    stamps = []
    for f in CODE:
        try:
            stamps.append(f.stat().st_mtime_ns)
        except OSError:
            stamps.append(None)
    return stamps


def limit_gb():
    return read_json(SETTINGS).get("limit_gb", DEFAULT_LIMIT_GB)


def set_limit_gb(gb):
    write_json(SETTINGS, {**read_json(SETTINGS), "limit_gb": gb})


def chosen():
    return read_json(CHOSEN).get("games", [])


# When each chosen game was picked, so the most recent picks download first
def picked():
    return read_json(CHOSEN).get("picked", {})


def set_chosen(games):
    before, now = picked(), time.time()
    write_json(CHOSEN, {"games": games, "picked": {g: before.get(g, now) for g in games}})


# Every share game behind a Steam shortcut as its path, minutes played on this PC and shortcut name, most played first
def steam_games_played():
    import shlex

    import steam_games
    import text_vdf
    import vdf

    rows = {}
    for account in steam_games.accounts():
        try:
            config = text_vdf.loads((account / "config/localconfig.vdf").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            config = {}
        apps = config.get("UserLocalConfigStore", {}).get("Software", {}).get("Valve", {}).get("Steam", {}).get("apps", {})
        grid = account / "config/grid"
        for entry in steam_games.read_shortcuts(account)[1].values():
            game = stream_game(shlex.split(entry.get("LaunchOptions", "")))
            if game:
                # Steam keeps shortcut playtime under the signed appid
                played = int(apps.get(str(vdf.signed(entry["appid"])), {}).get("Playtime", 0) or 0)
                row = rows.setdefault(game, [game, 0, entry.get("AppName") or entry.get("appname") or game.split("/")[-1], None])
                row[1] += played
                # The tall Steam art, as Steam names it by the shortcut's unsigned appid
                tall = (grid / f"{vdf.unsigned(entry['appid'])}p{ext}" for ext in (".png", ".jpg", ".jpeg", ".webp"))
                row[3] = row[3] or next((p for p in tall if p.is_file()), None)
    return sorted(map(tuple, rows.values()), key=lambda r: (-r[1], r[2].lower()))


# The share game a launch line plays, found through the ROM link that leads into the stream mount
# On Windows the link can lead into the share itself while the cache is off, or the folder Keep games on this PC used
def stream_game(args):
    # The mount by its own path and through any link above it, like /home on Fedora Atomic
    mounts = (MOUNT, Path(os.path.realpath(MOUNT.parent)) / MOUNT.name)
    if WINDOWS:
        import rom_keep

        mounts = (MOUNT, SOURCE, rom_keep.KEPT)
    for arg in args:
        path = Path(arg)
        if not path.is_absolute():
            continue
        here = Path(path.anchor)
        for i, part in enumerate(path.parts[1:], 1):
            here = here / part
            # Links are followed from the top down, so nothing inside the stream mount is touched
            for _ in range(40):
                if any(here.is_relative_to(m) for m in mounts) or not here.is_symlink():
                    break
                here = Path(os.path.normpath(here.parent / read_link(here)))
            mount = next((m for m in mounts if here.is_relative_to(m) and here != m), None)
            if mount:
                return game_of(here.joinpath(*path.parts[i + 1 :]).relative_to(mount).as_posix())
    return None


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


def files_of(source, rel):
    top = source / rel
    if not top.exists():
        raise FileNotFoundError(f"{top} is not on the share")
    if top.is_file():
        st = top.stat()
        return [(rel, st.st_size, st.st_mtime_ns)]
    found = []
    for dirpath, _, names in os.walk(top):
        for name in names:
            p = Path(dirpath) / name
            st = p.stat()
            found.append((p.relative_to(source).as_posix(), st.st_size, st.st_mtime_ns))
    return found


class Copy:
    """One file of a game copied to disk chunk by chunk, with a note of which chunks are there"""

    def __init__(self, rel, size, path):
        self.rel, self.size, self.path = rel, size, path
        self.chunks = (size + CHUNK - 1) // CHUNK
        self.have = bytearray(self.chunks)
        self.left = self.chunks
        path.parent.mkdir(parents=True, exist_ok=True)
        self.fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_TRUNC | BINARY, 0o600)
        os.ftruncate(self.fd, size)
        self.hint = 0

    # A finished copy left from before a restart
    @classmethod
    def reopen(cls, rel, size, path):
        c = cls.__new__(cls)
        c.rel, c.size, c.path = rel, size, path
        c.chunks = (size + CHUNK - 1) // CHUNK
        c.have = bytearray(b"\1" * c.chunks)
        c.left = c.hint = 0
        c.fd = os.open(path, os.O_RDONLY | BINARY)
        return c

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
    def __init__(self, rel, folder):
        self.rel = rel
        self.opens = 0
        self.read = 0
        self.last_close = time.time()
        self.copies = {}
        self.total = 0
        self.started = False
        self.done = False
        self.waiting = 0
        self.idle = threading.Event()
        self.idle.set()
        self.waiting_lock = threading.Lock()
        self.cancel = threading.Event()
        self.dir = folder

    # A finished copy of a game nobody has open, which goes when newer games need the room
    @property
    def kept(self):
        return self.done and self.opens <= 0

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
    def __init__(self, source=SOURCE, cache=CACHE, reserve=RESERVE, limit=None, jobs=None):
        self.source, self.cache, self.reserve, self.limit, self.jobs = Path(source), Path(cache), reserve, limit, jobs
        self.lock = threading.Lock()
        self.games = {}
        self.attrs = {}
        self.listings = {}
        self.handles = {}
        self.next_fh = 1
        self.down_until = 0
        self.asking = 0
        # Games chosen in HTPC Suite, which never make room for other games
        self.pinned = set()
        self.fetcher = None
        self.retry_at = 0

    def src(self, path):
        return self.source / path.lstrip("/")

    # Lookups ----------------------------------------------------------------------------------------------------------

    # A finished game answers from its copy alone, so it plays the same with the share gone
    def local(self, rel):
        game = self.games.get(game_of(rel))
        return game.dir / rel if game and game.done else None

    # The folders and games one level under `rel` that finished copies provide, like 3DS ROMs under the top
    def kept_under(self, rel):
        prefix = rel + "/" if rel else ""
        return {g.rel[len(prefix) :].split("/")[0] for g in list(self.games.values()) if g.done and g.rel.startswith(prefix)}

    @staticmethod
    def attrs_of(st):
        attrs = {k: getattr(st, k) for k in ("st_size", "st_mtime", "st_atime", "st_ctime", "st_nlink", "st_uid", "st_gid")}
        # Read only, since nothing on the share is ever changed from here
        attrs["st_mode"] = st.st_mode & ~0o222
        return attrs

    def down(self):
        return time.time() < self.down_until

    # Emulators look for extras named after the game, like Azahar's Game.cci.exefsdir patches
    def beside_kept(self, rel):
        name = game_of(rel)
        return any(g.done and name.startswith(g.rel + ".") for g in list(self.games.values()))

    # Runs a share lookup without letting a hung share hold the caller, and notes the share as down when it doesn't answer
    def ask_share(self, call, *args):
        with self.lock:
            if self.asking >= MAX_ASKS:
                raise OSError(errno.ETIMEDOUT, "the share is not answering")
            self.asking += 1
        result = []
        answered = threading.Event()

        def run():
            try:
                result.append((call(*args), None))
            except OSError as e:
                result.append((None, e))
            finally:
                with self.lock:
                    self.asking -= 1
                answered.set()

        threading.Thread(target=run, daemon=True).start()
        if not answered.wait(ASK_SECONDS):
            self.down_until = time.time() + DOWN_SECONDS
            raise OSError(errno.ETIMEDOUT, "the share is not answering")
        value, error = result[0]
        if error:
            raise error
        return value

    # A folder that only kept games answer for while the share is away
    def offline_folder(self, path):
        return self.attrs.get(path) or self.attrs_of(os.stat(self.cache))

    # What was seen once is remembered, so a game whose network dropped can still look up its own files
    def getattr(self, path, fh=None):
        rel = path.lstrip("/")
        local = self.local(rel)
        if local:
            return self.attrs_of(os.stat(local))
        if self.down() and (not rel or self.kept_under(rel)):
            return self.offline_folder(path)
        beside = self.beside_kept(rel)
        if beside and self.down():
            raise OSError(errno.ENOENT, "the share is away")
        try:
            st = self.ask_share(os.stat, self.src(path)) if beside else os.stat(self.src(path))
        except OSError as e:
            if beside and e.errno == errno.ETIMEDOUT:
                raise OSError(errno.ENOENT, "the share is away") from e
            # A share that went away can also answer that nothing is there, which only counts for games not in play
            game = self.games.get(game_of(rel))
            if path in self.attrs and (e.errno != errno.ENOENT or (game and (game.opens > 0 or game.copies))):
                return self.attrs[path]
            if not rel or self.kept_under(rel):
                self.down_until = time.time() + DOWN_SECONDS
                return self.offline_folder(path)
            raise
        self.attrs[path] = self.attrs_of(st)
        return self.attrs[path]

    def readdir(self, path, fh):
        rel = path.lstrip("/")
        local = self.local(rel)
        if local:
            return [".", ".."] + os.listdir(local)
        kept = self.kept_under(rel)
        names = None
        if not (kept and self.down()):
            try:
                names = self.listings[path] = os.listdir(self.src(path))
            except OSError:
                if path not in self.listings and not kept:
                    raise
                if kept:
                    self.down_until = time.time() + DOWN_SECONDS
        if names is None:
            names = self.listings.get(path, [])
        return [".", ".."] + sorted(set(names) | kept)

    def statfs(self, path):
        if not hasattr(os, "statvfs"):
            return self.disk_space()
        try:
            st = os.statvfs(self.source)
        except OSError:
            st = os.statvfs(self.cache)
        return {
            k: getattr(st, k)
            for k in ("f_bsize", "f_frsize", "f_blocks", "f_bfree", "f_bavail", "f_files", "f_ffree", "f_favail", "f_flag", "f_namemax")
        }

    # Windows has no statvfs, so the share's size and free space come from its free space query
    def disk_space(self):
        block = 4096
        try:
            usage = shutil.disk_usage(self.source)
        except OSError:
            usage = shutil.disk_usage(self.cache)
        blocks = {"f_blocks": usage.total // block, "f_bfree": usage.free // block, "f_bavail": usage.free // block}
        return {"f_bsize": block, "f_frsize": block, **blocks, "f_files": 0, "f_ffree": 0, "f_favail": 0, "f_flag": 1, "f_namemax": 255}

    # Files ------------------------------------------------------------------------------------------------------------

    def open(self, path, flags):
        if flags & (os.O_WRONLY | os.O_RDWR):
            raise OSError(errno.EROFS, "read only")
        rel = path.lstrip("/")
        fd = None
        if not self.copied(rel):
            fd = os.open(self.src(path), os.O_RDONLY | BINARY)
        with self.lock:
            game = self.games.get(game_of(rel))
            if game is None:
                game = self.games[game_of(rel)] = Game(game_of(rel), self.cache / str(time.time_ns()))
            game.opens += 1
            fh = self.next_fh
            self.next_fh += 1
            self.handles[fh] = [rel, fd, game]
        return fh

    def copied(self, rel):
        game = self.games.get(game_of(rel))
        c = game and game.copies.get(rel)
        return bool(c and c.left == 0)

    # A game list scan reads a little of a game, while playing reads far more
    def read(self, path, size, offset, fh):
        rel, fd, game = self.handles[fh]
        game.read += size
        if not game.started and game.read > START_BYTES:
            self.start(game)
        c = game.copies.get(rel)
        if c and c.has(offset, size):
            return pread(c.fd, size, offset)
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
                    fd = self.handles[fh][1] = os.open(self.source / rel, os.O_RDONLY | BINARY)
                return pread(fd, size, offset)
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
                    return pread(c.fd, size, offset)
                if time.time() > end:
                    raise OSError(errno.EIO, "the share did not come back")
                time.sleep(1)

    def release(self, path, fh):
        rel, fd, game = self.handles.pop(fh)
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        with self.lock:
            game.opens -= 1
            closed = game.opens <= 0
            if closed:
                game.last_close = time.time()
                # Each launch scans the game list again, and those small reads must not add up to playing
                if not game.started:
                    game.read = 0
        if closed and game.done:
            with contextlib.suppress(OSError):
                os.utime(game.dir / MANIFEST)
        return 0

    # Copying ----------------------------------------------------------------------------------------------------------

    def start(self, game):
        with self.lock:
            if game.started:
                return
            game.started = True
        threading.Thread(target=self.download, args=(game,), daemon=True).start()

    def download(self, game, priority=share_priority.PLAYING):
        try:
            files = files_of(self.source, game.rel)
        except OSError as e:
            log(f"could not list {game.rel}, it plays from the network: {e}")
            return
        total = sum(f[1] for f in files)
        game.total = total
        if not self.trim(total, game):
            log(f"{game.rel} ({total >> 20} MB) does not fit the {self.limit_bytes() >> 30} GB cache limit, it plays from the network")
            return
        self.cache.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(self.cache).free - total < self.reserve:
            log(f"not enough free space to copy {game.rel} ({total >> 20} MB), it plays from the network")
            return
        log(f"copying {game.rel} ({total >> 20} MB)")
        began = time.time()
        # Files the game has open come first, then the rest of the game
        open_now = {h[0] for h in list(self.handles.values()) if h[2] is game}
        with share_priority.Job(priority, f"the copy of {game.rel}", log, self.jobs) as job:
            for rel, size, _ in sorted(files, key=lambda f: (f[0] not in open_now, f[0])):
                c = Copy(rel, size, game.dir / rel)
                game.copies[rel] = c
                if not self.fill(game, c, job):
                    return
        for c in game.copies.values():
            os.fsync(c.fd)
        write_json(game.dir / MANIFEST, {"game": game.rel, "files": files})
        game.done = True
        log(f"copied {game.rel} in {time.time() - began:.0f} s, it now plays from disk")

    def fill(self, game, c, job=None):
        src = None
        while c.left and not game.cancel.is_set():
            i = next((j % c.chunks for j in range(c.hint, c.hint + c.chunks) if not c.have[j % c.chunks]), None)
            if i is None:
                break
            game.idle.wait(YIELD_SECONDS)
            while PAUSED.exists() and not game.cancel.is_set():
                game.cancel.wait(1)
            try:
                if src is None:
                    src = os.open(self.source / c.rel, os.O_RDONLY | BINARY)
                data = pread(src, CHUNK, i * CHUNK)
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
            try:
                pwrite(c.fd, data, i * CHUNK)
            except OSError:
                # Tidy may close the copy while this writes
                if game.cancel.is_set():
                    break
                raise
            c.have[i] = 1
            c.left -= 1
            c.hint = i + 1
            if job:
                job.took(len(data), game.cancel)
        if src is not None:
            os.close(src)
        return not game.cancel.is_set()

    def status(self):
        games, all_games = [], list(self.games.values())
        for g in all_games:
            copies = list(g.copies.values())
            if not g.started or g.kept:
                continue
            total = sum(c.chunks for c in copies) or 1
            games.append(
                {
                    "game": g.rel.split("/")[-1],
                    "system": g.rel.split("/")[0],
                    "open": g.opens > 0,
                    "percent": round(100 * sum(c.chunks - c.left for c in copies) / total) if copies else 0,
                    "copying": bool(copies),
                    "done": sum(min(c.size, (c.chunks - c.left) * CHUNK) for c in copies),
                    "total": g.total,
                }
            )
        kept = [
            {
                "game": g.rel.split("/")[-1],
                "system": g.rel.split("/")[0],
                "size": sum(c.size for c in list(g.copies.values())),
                "last": g.last_close,
                "chosen": g.rel in self.pinned,
            }
            for g in sorted((g for g in all_games if g.kept), key=lambda g: -g.last_close)
        ]
        # What the copies take on disk now, counting the part of each unfinished copy already written
        used = sum(min(c.size, (c.chunks - c.left) * CHUNK) for g in all_games for c in list(g.copies.values()))
        return {"games": games, "kept": kept, "used": used, "limit": self.limit_bytes(), "paused": PAUSED.exists(), "time": time.time()}

    def write_status(self):
        write_json(STATUS, self.status())

    def limit_bytes(self):
        return self.limit if self.limit is not None else limit_gb() << 30

    # Deletes the least recently played finished copies until another `need` bytes fit under the limit
    def trim(self, need=0, keep=None):
        limit = self.limit_bytes()
        gone = []
        with self.lock:
            used = sum(c.size for g in self.games.values() if g is not keep for c in g.copies.values())
            for g in sorted((g for g in self.games.values() if g.kept and g.rel not in self.pinned), key=lambda g: g.last_close):
                if used + need <= limit:
                    break
                del self.games[g.rel]
                used -= sum(c.size for c in g.copies.values())
                gone.append(g)
        for g in gone:
            self.forget(g, f"deleted the kept copy of {g.rel}")
        return used + need <= limit

    @staticmethod
    def forget(g, why):
        g.cancel.set()
        for c in g.copies.values():
            c.close()
        shutil.rmtree(g.dir, ignore_errors=True)
        if g.copies:
            log(why)

    # No game is open and no copy is running, so a restart goes unnoticed
    def quiet(self):
        with self.lock:
            busy = any(g.opens > 0 or (g.started and not g.done) for g in self.games.values())
        return not busy and not (self.fetcher and self.fetcher.is_alive())

    # A game nobody has open for a while is forgotten unless its copy finished, then the limit is kept
    def tidy(self, now=None):
        now = now or time.time()
        with self.lock:
            idle = [
                g
                for g in self.games.values()
                if not g.done and g.opens <= 0 and now - g.last_close > IDLE_SECONDS and not (g.copies and g.rel in self.pinned)
            ]
            for g in idle:
                del self.games[g.rel]
        for g in idle:
            self.forget(g, f"deleted the unfinished copy of {g.rel}")
        if CLEAR.exists():
            CLEAR.unlink(missing_ok=True)
            with self.lock:
                kept = [g for g in self.games.values() if g.kept]
                for g in kept:
                    del self.games[g.rel]
            for g in kept:
                self.forget(g, f"deleted the kept copy of {g.rel}")
            set_chosen([])
            log("cleared the cache of every game not open")
        self.keep_chosen(chosen(), now)
        self.trim()

    # Downloads chosen games that are not on disk yet, at once when the choice changes and now and then after a failure
    def keep_chosen(self, games, now):
        if set(games) != self.pinned:
            self.pinned, self.retry_at = set(games), 0
        with self.lock:
            missing = [g for g in games if not (g in self.games and self.games[g].started)]
        if missing and not (self.fetcher and self.fetcher.is_alive()) and now >= self.retry_at:
            self.retry_at = now + RETRY_SECONDS
            self.fetcher = threading.Thread(target=self.fetch, args=(missing,), daemon=True)
            self.fetcher.start()

    # Downloads the given games, the most recently picked first, before anyone plays them, and tidy clears any copy that
    # did not finish
    def fetch(self, games):
        when = picked()
        for rel in sorted(games, key=lambda g: -when.get(g, 0)):
            with self.lock:
                if rel not in self.pinned:
                    continue
                game = self.games.get(rel)
                if game is None:
                    game = self.games[rel] = Game(rel, self.cache / str(time.time_ns()))
                if game.started:
                    continue
                game.started = True
            try:
                self.download(game, share_priority.KEEP)
            except Exception as e:
                log(f"copy of {rel} failed, trying again later: {e}")
                with self.lock:
                    self.games.pop(rel, None)
                self.forget(game, f"deleted the unfinished copy of {rel}")

    # A file that cannot be reached on the share counts as unchanged so kept games survive the share being away
    def unchanged(self, f, size, mtime):
        if self.down():
            return True
        try:
            st = self.ask_share(os.stat, self.source / f)
        except OSError:
            return True
        return (st.st_size, st.st_mtime_ns) == (size, mtime)

    # Takes back the finished copies a restart left, dropping any whose game changed on the share since
    def restore(self):
        if not self.cache.is_dir():
            return
        for d in self.cache.iterdir():
            m = read_json(d / MANIFEST)
            try:
                rel, files = m["game"], m["files"]
                if not all(self.unchanged(*f) for f in files):
                    raise ValueError(f"{rel} changed on the share")
                if any((d / f).stat().st_size != size for f, size, _ in files):
                    raise ValueError(f"the copy of {rel} is incomplete")
                game = Game(rel, d)
                game.copies = {f: Copy.reopen(f, size, d / f) for f, size, _ in files}
                game.last_close = (d / MANIFEST).stat().st_mtime
            except (KeyError, TypeError, ValueError, OSError):
                shutil.rmtree(d, ignore_errors=True)
                continue
            game.started = game.done = True
            with self.lock:
                taken = self.games.setdefault(rel, game) is not game
            if taken:
                self.forget(game, f"deleted the kept copy of {rel} since it was opened before the restart check")
            else:
                log(f"kept the copy of {rel}")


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
    stamp = code_stamp()
    stream.restore()
    while True:
        time.sleep(2)
        try:
            stream.tidy()
            stream.write_status()
        except Exception as e:  # noqa: BLE001
            log(f"tidy failed: {e!r}")
        if updated(stream, stamp):
            return


# Ends the mount once the code changed or a restart was asked for and nothing would notice, and systemd (or on Windows,
# the server's own loop in serve) starts it again
def updated(stream, stamp):
    changed = code_stamp() != stamp
    if not (changed or RESTART.exists()) or not stream.quiet():
        return False
    RESTART.unlink(missing_ok=True)
    log("restarting on the updated HTPC Suite" if changed else "restarting as asked")
    os.kill(os.getpid(), signal.SIGTERM)
    return True


# The Windows server: one per account (a mutex), started at sign in from the Run key. It runs the mount in a child process
# and starts it again whenever it ends, as systemd does on Linux
def serve():
    import ctypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    serve.mutex = kernel.CreateMutexW(None, False, "Local\\htpc-rom-stream")
    if ctypes.get_last_error() == 183:
        return 0
    PID.write_text(str(os.getpid()), encoding="ascii")
    while True:
        child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "mount"], creationflags=subprocess.CREATE_NO_WINDOW)
        child.wait()
        time.sleep(2)


# Ends the Windows server and its mount, found by the PID it wrote and checked by its command line, so nothing else is touched
def stop():
    try:
        pid = int(PID.read_text())
    except (OSError, ValueError):
        return
    ask = f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine"
    flags = subprocess.CREATE_NO_WINDOW
    line = subprocess.run(["powershell", "-NoProfile", "-Command", ask], check=False, capture_output=True, text=True, creationflags=flags).stdout
    if "rom_stream.py" in line:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], check=False, capture_output=True, creationflags=flags)
    PID.unlink(missing_ok=True)


# Whether the mount answers, which on Windows is a folder WinFsp puts there only while it's mounted
def mounted():
    if not WINDOWS:
        return os.path.ismount(MOUNT)
    try:
        return bool(os.lstat(MOUNT).st_file_attributes & 0x400)
    except OSError:
        return False


# WinFsp makes the mount folder itself, so an empty one left behind is taken away first
def mount_windows():
    if MOUNT.is_dir() and not mounted():
        try:
            MOUNT.rmdir()
        except OSError as e:
            log(f"can't mount at {MOUNT}, since it holds files: {e}")
            return 1
    MOUNT.parent.mkdir(parents=True, exist_ok=True)
    stream = Stream()
    threading.Thread(target=tidy_loop, args=(stream,), daemon=True).start()
    log(f"serving {SOURCE} at {MOUNT}")
    mount(stream)
    return 0


def main():
    if WINDOWS:
        return serve() if sys.argv[1:2] != ["mount"] else mount_windows()
    # A crash can leave a dead mount behind
    for tool in ("fusermount3", "fusermount"):
        if shutil.which(tool):
            subprocess.run([tool, "-uz", str(MOUNT)], capture_output=True)
            break
    MOUNT.mkdir(parents=True, exist_ok=True)
    import resource

    # Kept games with many files each hold a descriptor per file
    _, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (hard, hard))
    stream = Stream()
    threading.Thread(target=tidy_loop, args=(stream,), daemon=True).start()
    log(f"serving {SOURCE} at {MOUNT}")
    mount(stream)
    return 0


if __name__ == "__main__":
    sys.exit(main())
