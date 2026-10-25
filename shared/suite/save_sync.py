#!/usr/bin/env python3
# Steam style save sync between this machine and a Saves folder on the shared ROM folder
# Games always play from local saves, sync pulls before a game and pushes after it, and the tray app retries in the background
# Only save files are synced, never save states or installed games, and a file is never deleted by a sync
# Usage: save_sync.py before-game [PID] | after-game | background | sync | status | resolve KEY here|shared | resolve-all here|shared
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from suite_common import HOME, LOCALAPPDATA, SHARE, WINDOWS, read_json, write_json  # noqa: E402

SHARE_LINK = HOME / "Emulation/roms-share"
REMOTE = SHARE_LINK / "Saves"
ON = SHARE / "save-sync-on"
STATE = SHARE / "save-sync.json"
PLAYING = SHARE / "save-sync.playing"
LOCK = SHARE / "save-sync.lock"
LOG = SHARE / "save-sync.log"
CONFLICTS = SHARE / "save-conflicts"
BACKUPS = SHARE / "save-backups"
TMP = ".htpc-sync-tmp"
BACKUP_DAYS = 30
# A launcher that died without saying so stops holding back the background sync after this long
PLAYING_HOURS = 12
EMULATORS = ("dolphin-emu", "dolphin.exe", "pcsx2", "melonds", "azahar", "cemu", "retroarch")


def log(text):
    try:
        if LOG.exists() and LOG.stat().st_size > 1_000_000:
            LOG.replace(LOG.with_suffix(".log.old"))
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {text}\n")
    except OSError:
        pass


# Save folders -----------------------------------------------------------------------------------------------------------

def conf_value(path, key):
    try:
        text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""
    m = re.search(r"^[ \t]*" + re.escape(key) + r"[ \t]*=[ \t]*\"?([^\"\r\n]*?)\"?[ \t]*$", text, re.M)
    return m.group(1).strip() if m else ""


def xml_value(path, tag):
    try:
        m = re.search(r"<" + tag + r">([^<]*)</" + tag + ">", Path(path).read_text(encoding="utf-8-sig", errors="replace"))
    except OSError:
        return ""
    return m.group(1).strip() if m else ""


def folder(value, base, default):
    value = value or default
    if value.startswith(":"):
        value = value.lstrip(":\\/")
    path = Path(os.path.expanduser(value))
    return path if path.is_absolute() else Path(base) / path


DOLPHIN_GC = (["*/Card */*", "*/*.raw"], ["*/*/*.htpc-suite.bak"])
DOLPHIN_WII = (["title/*/*/data/**"], [])
AZAHAR = (["Nintendo 3DS/*/*/title/*/*/data/**", "Nintendo 3DS/*/*/extdata/**"], [])
CEMU = (["0005000*/**"], [])


# Each set is a name the share uses on every machine, the local folder and which files in it are saves
def linux_sets():
    var = HOME / ".var/app"
    dolphin = var / "org.DolphinEmu.dolphin-emu/data/dolphin-emu"
    pcsx2_ini = var / "net.pcsx2.PCSX2/config/PCSX2/inis/PCSX2.ini"
    if not pcsx2_ini.exists():
        pcsx2_ini = HOME / ".config/PCSX2/inis/PCSX2.ini"
    retroarch = var / "org.libretro.RetroArch/config/retroarch"
    azahar = HOME / ".local/share/azahar-emu"
    return [
        ("dolphin-gc", dolphin / "GC", *DOLPHIN_GC),
        ("dolphin-wii", dolphin / "Wii", *DOLPHIN_WII),
        ("pcsx2", folder(conf_value(pcsx2_ini, "MemoryCards"), pcsx2_ini.parent.parent, "memcards"), ["*"], []),
        ("melonds", folder(conf_value(var / "net.kuribo64.melonDS/config/melonDS/melonDS.toml", "SaveFilePath"), HOME,
                           str(HOME / "Emulation/saves/melonds/saves")), ["*.sav"], []),
        ("azahar", folder(conf_value(HOME / ".config/azahar-emu/qt-config.ini", "sdmc_directory"), azahar, "sdmc"), *AZAHAR),
        ("cemu", folder(xml_value(HOME / ".config/Cemu/settings.xml", "mlc_path"), HOME, str(HOME / "Emulation/roms/wiiu/mlc01"))
         / "usr/save", *CEMU),
        ("retroarch", folder(conf_value(retroarch / "retroarch.cfg", "savefile_directory"), retroarch, "saves"), ["**"], []),
    ]


def windows_sets():
    import emulator_settings as es
    from steam_games import find_exe

    dolphin = es.dolphin_dir()
    pcsx2 = es.pcsx2_dir()
    melonds_exe = find_exe("melonDS.exe")
    melonds = conf_value(es.melonds_toml(melonds_exe), "SaveFilePath") if melonds_exe else ""
    azahar_ini = es.azahar_ini()
    azahar = conf_value(azahar_ini, "sdmc_directory") if conf_value(azahar_ini, "use_custom_storage") == "true" else ""
    cemu_exe = find_exe("Cemu.exe")
    cemu = es.cemu_dir(cemu_exe) if cemu_exe else LOCALAPPDATA / "Cemu"
    cfg = es.RETROARCH / "retroarch.cfg"
    return [
        ("dolphin-gc", dolphin / "GC", *DOLPHIN_GC),
        ("dolphin-wii", dolphin / "Wii", *DOLPHIN_WII),
        ("pcsx2", folder(conf_value(pcsx2 / "inis/PCSX2.ini", "MemoryCards"), pcsx2, "memcards"), ["*"], []),
        # Without a save folder melonDS keeps each save next to its game, which is the local ROM link folder
        ("melonds", folder(melonds, HOME, str(HOME / "Emulation/roms/nds")), ["*.sav"], []),
        ("azahar", folder(azahar, azahar_ini.parent.parent, "sdmc"), *AZAHAR),
        ("cemu", folder(xml_value(cemu / "settings.xml", "mlc_path"), cemu, "mlc01") / "usr/save", *CEMU),
        ("retroarch", folder(conf_value(cfg, "savefile_directory"), es.RETROARCH, "saves"), ["**"], []),
    ]


def save_sets():
    return windows_sets() if WINDOWS else linux_sets()


def glob_regex(glob):
    out, i = "", 0
    while i < len(glob):
        if glob.startswith("**", i):
            out, i = out + ".*", i + 2
        else:
            out += {"*": "[^/]*", "?": "[^/]"}.get(glob[i], re.escape(glob[i]))
            i += 1
    return re.compile(out + r"\Z")


def scan(root, include, exclude):
    inc, exc = [glob_regex(g) for g in include], [glob_regex(g) for g in exclude]
    found = {}
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".htpc")]
        for name in files:
            if name.endswith(TMP):
                continue
            path = Path(dirpath) / name
            rel = path.relative_to(root).as_posix()
            if any(r.match(rel) for r in inc) and not any(r.match(rel) for r in exc) and not path.is_symlink():
                found[rel] = path
    return found


# Sync -----------------------------------------------------------------------------------------------------------------

class Offline(Exception):
    pass


def digest(path, cache, key):
    st = path.stat()
    seen = cache.get(key)
    if seen and seen[0] == st.st_size and seen[1] == st.st_mtime_ns:
        return seen[2]
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    cache[key] = [st.st_size, st.st_mtime_ns, h.hexdigest()]
    return h.hexdigest()


# A copy lands under a temporary name next to its target and replaces it in one step, so a drop never leaves half a save
def copy(src, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + TMP)
    shutil.copy2(src, tmp)
    os.replace(tmp, dest)


def stamp():
    return datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")


def backup(path, key, when):
    if path.exists():
        copy(path, BACKUPS / when / key)


def prune_backups():
    cutoff = time.time() - BACKUP_DAYS * 86400
    for d in BACKUPS.glob("*"):
        if d.is_dir() and d.stat().st_mtime < cutoff:
            shutil.rmtree(d, ignore_errors=True)


# The share counts only when it is really mounted or linked, so saves never land in an empty local folder of the same name
def share_ready():
    if WINDOWS:
        target = os.readlink(SHARE_LINK).replace("\\\\?\\UNC\\", "\\\\") if SHARE_LINK.is_symlink() else ""
        if not target.startswith("\\\\") or target.startswith("\\\\?\\"):
            return False
    else:
        # Listing wakes the automount, which counts as a mount point even before the share is connected
        os.listdir(SHARE_LINK)
        if not os.path.ismount(SHARE_LINK):
            return False
    REMOTE.mkdir(exist_ok=True)
    return True


# A lost network can hang a file call for a long time, so the check runs on a thread and gives up after the timeout
def reachable(timeout):
    result = []

    def probe():
        try:
            result.append(share_ready())
        except OSError:
            result.append(False)

    t = threading.Thread(target=probe, daemon=True)
    t.start()
    t.join(timeout)
    return bool(result and result[0])


def load_state():
    state = read_json(STATE)
    for k in ("base", "conflicts"):
        state.setdefault(k, {})
    state.setdefault("stat", {}).setdefault("local", {})
    state["stat"].setdefault("remote", {})
    return state


def sync_set(state, name, root, include, exclude, when, report):
    local = scan(root, include, exclude) if root.is_dir() else {}
    remote_root = REMOTE / name
    remote = scan(remote_root, ["**"], []) if remote_root.is_dir() else {}
    base, conflicts = state["base"], state["conflicts"]
    lcache, rcache = state["stat"]["local"], state["stat"]["remote"]
    for rel in sorted(set(local) | set(remote)):
        key = f"{name}/{rel}"
        if key in conflicts:
            continue
        try:
            here = digest(local[rel], lcache, key) if rel in local else None
        except OSError as e:
            report["errors"].append(f"{key}: {e}")
            continue
        try:
            shared = digest(remote[rel], rcache, key) if rel in remote else None
        except OSError as e:
            raise Offline(str(e))
        was = base.get(key)
        if here == shared:
            base[key] = here
        elif shared is None or (here is not None and shared == was):
            try:
                copy(local[rel], remote_root / rel)
            except OSError as e:
                raise Offline(str(e))
            digest(remote_root / rel, rcache, key)
            base[key] = here
            report["pushed"].append(key)
        elif here is None or here == was:
            dest = root / rel
            try:
                backup(dest, key, when)
                copy(remote[rel], dest)
            except OSError as e:
                report["errors"].append(f"{key}: {e}")
                continue
            digest(dest, lcache, key)
            base[key] = shared
            report["pulled"].append(key)
        else:
            try:
                copy(remote[rel], CONFLICTS / key)
            except OSError as e:
                raise Offline(str(e))
            conflicts[key] = {"here": here, "shared": shared, "here_time": local[rel].stat().st_mtime,
                              "shared_time": remote[rel].stat().st_mtime}
            report["conflicts"].append(key)
            log(f"conflict {key}")


def sync(timeout=15):
    report = {"pushed": [], "pulled": [], "conflicts": [], "errors": [], "offline": False}
    state = load_state()
    if not reachable(timeout):
        report["offline"] = True
        state["pending"] = True
        write_json(STATE, state)
        log("share unreachable, will retry")
        return report
    when = stamp()
    try:
        for name, root, include, exclude in save_sets():
            sync_set(state, name, Path(root), include, exclude, when, report)
            write_json(STATE, state)
        state["pending"] = False
        state["last_sync"] = time.time()
    except Offline as e:
        report["offline"] = True
        state["pending"] = True
        log(f"share dropped during sync, will retry: {e}")
    write_json(STATE, state)
    prune_backups()
    for kind in ("pushed", "pulled", "errors"):
        for key in report[kind]:
            log(f"{kind[:-1] if kind != 'errors' else 'error'} {key}")
    return report


# Only one sync runs at a time, and a lock left by a sync that was killed goes stale after a few minutes
def locked(wait):
    end = time.time() + wait
    while True:
        try:
            fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return True
        except FileExistsError:
            try:
                if time.time() - LOCK.stat().st_mtime > 300:
                    LOCK.unlink(missing_ok=True)
                    continue
            except OSError:
                continue
        if time.time() >= end:
            return False
        time.sleep(0.5)


def run_locked(wait, timeout):
    SHARE.mkdir(parents=True, exist_ok=True)
    if not locked(wait):
        return None
    try:
        return sync(timeout)
    finally:
        LOCK.unlink(missing_ok=True)


# Games ----------------------------------------------------------------------------------------------------------------

def pid_alive(pid):
    if not WINDOWS:
        try:
            os.kill(pid, 0)
            return True
        except PermissionError:
            return True
        except OSError:
            return False
    import ctypes

    handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    code = ctypes.c_ulong()
    ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(handle)
    return code.value == 259


def emulator_running():
    if WINDOWS:
        import subprocess

        out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True,
                             creationflags=subprocess.CREATE_NO_WINDOW).stdout.lower()
        return any(e in out for e in EMULATORS)
    for proc in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            cmd = proc.read_bytes().replace(b"\0", b" ").decode(errors="replace").lower()
        except OSError:
            continue
        if any(e in cmd for e in EMULATORS):
            return True
    return False


def playing():
    info = read_json(PLAYING)
    if not info:
        return False
    if time.time() - info.get("since", 0) > PLAYING_HOURS * 3600 or not pid_alive(info.get("pid", 0)):
        PLAYING.unlink(missing_ok=True)
        return False
    return True


# The game waits at most this long for its saves, then plays from the local ones, since every copy is all or nothing
GAME_WAIT = 30


def before_game(pid):
    if not ON.exists():
        return None
    result = []
    t = threading.Thread(target=lambda: result.append(run_locked(wait=10, timeout=10)), daemon=True)
    t.start()
    t.join(GAME_WAIT)
    write_json(PLAYING, {"pid": pid, "since": time.time()})
    return result[0] if result else None


def after_game():
    PLAYING.unlink(missing_ok=True)
    if not ON.exists():
        return None
    return run_locked(wait=60, timeout=15)


def background():
    if not ON.exists() or playing() or emulator_running():
        return None
    return run_locked(wait=0, timeout=30)


# Conflicts ------------------------------------------------------------------------------------------------------------

# Keeping this machine's copy lets the next sync push it, and taking the shared copy puts the saved copy of it in place now
def resolve(key, keep):
    state = load_state()
    c = state["conflicts"].get(key)
    if not c:
        return False
    copy_path = CONFLICTS / key
    name, rel = key.split("/", 1)
    roots = {n: Path(r) for n, r, _, _ in save_sets()}
    when = stamp()
    if keep == "shared":
        dest = roots[name] / rel
        backup(dest, key, when)
        copy(copy_path, dest)
        digest(dest, state["stat"]["local"], key)
        state["base"][key] = c["shared"]
    else:
        state["base"][key] = c["shared"]
        state["stat"]["local"].pop(key, None)
        if copy_path.exists():
            copy(copy_path, BACKUPS / when / f"{key}.shared")
    copy_path.unlink(missing_ok=True)
    del state["conflicts"][key]
    write_json(STATE, state)
    log(f"resolved {key} keeping {'this machine' if keep == 'here' else 'the shared copy'}")
    return True


def status():
    state = load_state()
    return {"on": ON.exists(), "pending": state.get("pending", False), "last_sync": state.get("last_sync"),
            "conflicts": state["conflicts"]}


def main(argv):
    cmd = argv[0] if argv else "sync"
    if cmd == "before-game":
        report = before_game(int(argv[1]) if len(argv) > 1 else os.getppid())
    elif cmd == "after-game":
        report = after_game()
    elif cmd == "background":
        report = background()
    elif cmd == "sync":
        report = run_locked(wait=60, timeout=30)
    elif cmd == "status":
        print(json.dumps(status(), indent=1))
        return 0
    elif cmd in ("resolve", "resolve-all") and argv[-1] in ("here", "shared"):
        keys = list(load_state()["conflicts"]) if cmd == "resolve-all" else argv[1:-1]
        return 0 if all(resolve(k, argv[-1]) for k in keys) else 1
    else:
        print(__doc__ or "usage: save_sync.py before-game|after-game|background|sync|status|resolve KEY here|shared", file=sys.stderr)
        return 2
    if report:
        print(json.dumps(report))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
