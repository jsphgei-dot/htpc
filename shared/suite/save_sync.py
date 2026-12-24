#!/usr/bin/env python3
# Steam style save sync between this machine and a Saves folder on the shared ROM folder, one folder per Steam account
# Games always play from local saves, sync pulls before a game and pushes after it, and the tray app retries in the background
# The emulators hold the saves of the Steam account logged in, and the other accounts' saves wait in a stash on this machine
# Only save files are synced, never save states or installed games, and a file is never deleted by a sync
# Usage: save_sync.py before-game [PID [SET,SET [GAME]]] | after-game [SET,SET] | hand-off [SET,SET] | fetch SET,SET NAME | background | sync | status | resolve KEY here|shared | resolve-all here|shared
import contextlib
import datetime
import filecmp
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import share_priority  # noqa: E402
from suite_common import HOME, LOCALAPPDATA, PROFILE, SHARE, WINDOWS, durable_replace, each, read_json, read_link, write_json  # noqa: E402

SHARE_LINK = HOME / "Emulation/roms-share"
REMOTE = SHARE_LINK / "Saves"
ON = SHARE / "save-sync-on"
SYNC = SHARE / "save-sync"
PLAYING = SHARE / "save-sync.playing"
LOCK = SHARE / "save-sync.lock"
# The game or fetch a full sync steps aside for
WAITING = SHARE / "save-sync.waiting"
LOG = SHARE / "save-sync.log"
BACKUPS = SHARE / "save-backups"
TMP = ".htpc-sync-tmp"
BACKUP_DAYS = 30
# How many of each save's newest backups stay however old they are
BACKUP_KEEP = 5
# A launcher that died without saying so stops holding back the background sync after this long
PLAYING_HOURS = 12
# Program names as the system lists them, like pcsx2-qt and dolphin-emu on Linux or Dolphin.exe on Windows
EMULATORS = ("dolphin.exe" if WINDOWS else "dolphin-emu", "pcsx2", "melonds", "azahar", "cemu", "retroarch")
# Sync notices, the checkbox under save sync. With it on, a sync writes its progress for the tray, lists the games whose
# saves aren't on the share, and makes the PC wait a moment to shut down or sleep while it copies (see sync_notices.py)
NOTICES_ON = SHARE / "sync-notices-on"
PROGRESS = SHARE / "save-sync-progress.json"
UNSYNCED = "unsynced.json"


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


# Folder memory cards, one folder per game save, without PCSX2's own bookkeeping files
PCSX2 = (["*.ps2/**"], ["**/_pcsx2_index", "**/_pcsx2_index.*"])
# A card's superblock only goes to a machine without one and stays with the machine when accounts switch,
# since PCSX2 ignores every save on a folder card without it
SEED = re.compile(r"(^|.*/)_pcsx2_superblock\Z")
DOLPHIN_GC = (["*/Card */*", "*/*.raw"], ["*/*/*.htpc-suite.bak"])
DOLPHIN_WII = (["title/*/*/data/**"], [])
AZAHAR = (["Nintendo 3DS/*/*/title/*/*/data/**", "Nintendo 3DS/*/*/extdata/**"], [])
CEMU = (["0005000*/**"], [])


# Each set is a name the share uses on every machine, the local folder and which files in it are saves
# PCSX2's settings file and its memory card folder
def pcsx2_paths():
    if WINDOWS:
        import emulator_settings as es

        base = es.pcsx2_dir()
        ini = base / "inis/PCSX2.ini"
    else:
        ini = settings("net.pcsx2.PCSX2", "PCSX2/inis/PCSX2.ini")
        if not ini.exists():
            ini = HOME / ".config/PCSX2/inis/PCSX2.ini"
        # A folder named relative to the profile is still PCSX2's own folder
        base = HOME / ".var/app/net.pcsx2.PCSX2/config/PCSX2"
    return ini, folder(conf_value(ini, "MemoryCards"), base, "memcards")


# Couch games run on the suite's settings profile when there is one, so its save folders are the ones that sync
def settings(app, rel, fallback=None):
    profile = HOME / PROFILE.format(app) / rel
    return profile if profile.exists() else fallback or HOME / ".var/app" / app / "config" / rel


def linux_sets():
    var = HOME / ".var/app"
    dolphin = var / "org.DolphinEmu.dolphin-emu/data/dolphin-emu"
    retroarch = var / "org.libretro.RetroArch/config/retroarch"
    azahar = HOME / ".local/share/azahar-emu"
    return [
        ("dolphin-gc", dolphin / "GC", *DOLPHIN_GC),
        ("dolphin-wii", dolphin / "Wii", *DOLPHIN_WII),
        ("pcsx2", pcsx2_paths()[1], *PCSX2),
        (
            "melonds",
            folder(
                conf_value(settings("net.kuribo64.melonDS", "melonDS/melonDS.toml"), "SaveFilePath"),
                HOME,
                str(HOME / "Emulation/saves/melonds/saves"),
            ),
            ["*.sav"],
            [],
        ),
        (
            "azahar",
            folder(
                conf_value(
                    settings("org.azahar_emu.Azahar", "azahar-emu/qt-config.ini", HOME / ".config/azahar-emu/qt-config.ini"), "sdmc_directory"
                ),
                azahar,
                "sdmc",
            ),
            *AZAHAR,
        ),
        (
            "cemu",
            folder(
                xml_value(settings("info.cemu.Cemu", "Cemu/settings.xml", HOME / ".config/Cemu/settings.xml"), "mlc_path"),
                HOME,
                str(HOME / "Emulation/roms/wiiu/mlc01"),
            )
            / "usr/save",
            *CEMU,
        ),
        (
            "retroarch",
            folder(conf_value(settings("org.libretro.RetroArch", "retroarch/retroarch.cfg"), "savefile_directory"), retroarch, "saves"),
            ["**"],
            [],
        ),
    ]


def windows_sets():
    import emulator_settings as es
    from steam_games import find_exe

    # The tray runs for days and programs come and go meanwhile, so each sync looks for them again
    find_exe.cache_clear()
    dolphin = es.dolphin_dir()
    melonds_exe = find_exe("melonDS.exe")
    melonds = conf_value(es.melonds_toml(melonds_exe), "SaveFilePath") if melonds_exe else ""
    azahar_ini = es.azahar_ini()
    azahar = conf_value(azahar_ini, "sdmc_directory") if conf_value(azahar_ini, "use_custom_storage") == "true" else ""
    cemu_exe = find_exe("Cemu.exe")
    cemu = es.cemu_dir(cemu_exe) if cemu_exe else LOCALAPPDATA / "Cemu"
    retroarch = es.retroarch_dir()
    cfg = retroarch / "retroarch.cfg"
    sets = [
        ("Dolphin.exe", ("dolphin-gc", dolphin / "GC", *DOLPHIN_GC)),
        ("Dolphin.exe", ("dolphin-wii", dolphin / "Wii", *DOLPHIN_WII)),
        ("pcsx2-qt.exe", ("pcsx2", pcsx2_paths()[1], *PCSX2)),
        # Without a save folder melonDS keeps each save next to its game, which is the local ROM link folder
        ("melonDS.exe", ("melonds", folder(melonds, HOME, str(HOME / "Emulation/roms/nds")), ["*.sav"], [])),
        ("azahar.exe", ("azahar", folder(azahar, azahar_ini.parent.parent, "sdmc"), *AZAHAR)),
        ("Cemu.exe", ("cemu", folder(xml_value(cemu / "settings.xml", "mlc_path"), cemu, "mlc01") / "usr/save", *CEMU)),
        ("retroarch.exe", ("retroarch", folder(conf_value(cfg, "savefile_directory"), retroarch, "saves"), ["**"], [])),
    ]
    # Saves only go where an emulator is installed. On 20 November 2026 a sync brought RetroArch saves back into
    # C:\RetroArch-Win64 minutes after the owner uninstalled that RetroArch, recreating the folder they had removed
    return [entry for exe, entry in sets if find_exe(exe)]


def save_sets():
    return windows_sets() if WINDOWS else linux_sets()


def glob_regex(glob):
    out, i = "", 0
    while i < len(glob):
        if glob.startswith("**", i):
            out, i = out + ".*", i + 2
        else:
            ch = glob[i]
            out += {"*": "[^/]*", "?": "[^/]"}.get(ch) or re.escape(ch)
            i += 1
    return re.compile(out + r"\Z")


# A sync before a game stops between folders, since one walk over a slow share can outlast the game's deadline
# Each listing on a share waits a round trip, so the folders of one level are listed at once. `stats` takes each file's
# size and time from the listing, which on Windows costs nothing more
def scan(root, include, exclude, timed=False, stats=None):
    inc, exc = [glob_regex(g) for g in include], [glob_regex(g) for g in exclude]
    found, level = {}, [Path(root)]
    while level:
        if timed:
            check_deadline()
        folders, level = level, []
        for entries in each(lambda f: listing(f, stats is not None), folders):
            for entry in entries:
                if entry.is_symlink():
                    continue
                if entry.is_dir():
                    if not entry.name.startswith(".htpc"):
                        level.append(Path(entry.path))
                    continue
                if entry.name.endswith(TMP):
                    continue
                path = Path(entry.path)
                rel = path.relative_to(root).as_posix()
                if any(r.match(rel) for r in inc) and not any(r.match(rel) for r in exc):
                    found[rel] = path
                    if stats is not None:
                        stats[rel] = entry.stat()
    return found


# A folder that can't be read counts as empty, as os.walk takes it. Each entry's type, and with stat its size and
# time, are read here on the listing's own thread, since one at a time took 43 s for 245 saves on a far share (BUG-148)
def listing(folder, stat=False):
    try:
        with os.scandir(folder) as found:
            entries = list(found)
        for entry in entries:
            if not entry.is_symlink() and not entry.is_dir() and stat:
                entry.stat()
        return entries
    except OSError:
        return []


# Steam accounts -------------------------------------------------------------------------------------------------------

STEAM_ID_BASE = 76561197960265728


# Account id to login and display name for every account that ever logged in to Steam here
def steam_users():
    import steam_games
    import text_vdf

    try:
        data = text_vdf.loads((steam_games.steam_root() / "config/loginusers.vdf").read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {}
    users = {}
    for sid, u in (data.get("users") or {}).items():
        if sid.isdigit() and isinstance(u, dict):
            users[str(int(sid) - STEAM_ID_BASE)] = {
                "login": u.get("AccountName", ""),
                "name": u.get("PersonaName", ""),
                "recent": u.get("MostRecent") == "1",
            }
    return users


# The account Steam has logged in right now, or 0, and the account it logs in by itself
def steam_registry():
    if WINDOWS:
        import winreg

        values = []
        for key, name in ((r"Software\Valve\Steam\ActiveProcess", "ActiveUser"), (r"Software\Valve\Steam", "AutoLoginUser")):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                    values.append(winreg.QueryValueEx(k, name)[0])
            except OSError:
                values.append("")
        return int(values[0] or 0), values[1] or ""
    import text_vdf

    try:
        reg = text_vdf.loads((HOME / ".steam/registry.vdf").read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return 0, ""
    steam = reg.get("Registry", {}).get("HKCU", {}).get("Software", {}).get("Valve", {}).get("Steam", {})
    return int(steam.get("ActiveProcess", {}).get("ActiveUser", "0") or 0), steam.get("AutoLoginUser", "")


# The account logged in now, else the one Steam logs in by itself, else the only or last one used here
def steam_account():
    users = steam_users()
    active, auto = steam_registry()
    if active:
        return str(active)
    for acct, u in users.items():
        if auto and u["login"].lower() == auto.lower():
            return acct
    recent = [a for a, u in users.items() if u["recent"]]
    if len(recent) == 1:
        return recent[0]
    return next(iter(users)) if len(users) == 1 else None


def account_dir(acct):
    return SYNC / "accounts" / acct


def stash(acct):
    return account_dir(acct) / "stash"


def read_owner():
    try:
        return (SYNC / "owner").read_text().strip() or None
    except OSError:
        return None


def write_owner(acct):
    SYNC.mkdir(parents=True, exist_ok=True)
    (SYNC / "owner").write_text(acct + "\n")


# Sync -----------------------------------------------------------------------------------------------------------------


class Offline(Exception):
    pass


def digest(path, cache, key, st=None):
    st = st or path.stat()
    seen = cache.get(key)
    if seen and seen[0] == st.st_size and seen[1] == st.st_mtime_ns:
        return seen[2]
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            check_deadline()
            h.update(chunk)
    cache[key] = [st.st_size, st.st_mtime_ns, h.hexdigest()]
    return h.hexdigest()


# A copy lands under a temporary name next to its target and replaces it in one step, so a drop never leaves half a save
def copy(src, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + TMP)
    shutil.copy2(src, tmp)
    durable_replace(tmp, dest)


# A rename where it can be one, else a whole copy before the original goes
def move(src, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(src, dest)
    except OSError:
        copy(src, dest)
        os.remove(src)


def stamp():
    return datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")


def backup(path, key, when):
    if path.exists():
        copy(path, BACKUPS / when / key)


# Old backups go by age, except each save's newest few, so a problem noticed months later still has something to restore
def prune_backups():
    cutoff = time.time() - BACKUP_DAYS * 86400
    runs = [(d, d.stat().st_mtime) for d in sorted(BACKUPS.glob("*"), reverse=True) if d.is_dir()]
    copies = {}
    for d, changed in runs:
        for f in d.rglob("*"):
            if f.is_file():
                copies.setdefault(f.relative_to(d), []).append((f, changed))
    for versions in copies.values():
        for f, changed in versions[BACKUP_KEEP:]:
            if changed < cutoff:
                f.unlink(missing_ok=True)
    for d, _ in runs:
        for folder in sorted((p for p in d.rglob("*") if p.is_dir()), reverse=True):
            if not any(folder.iterdir()):
                folder.rmdir()
        if not any(d.iterdir()):
            d.rmdir()


# The share counts only when it is really mounted or linked, so saves never land in an empty local folder of the same name
# On the PC that hosts the share the link can also point at its own folder
def share_ready():
    if WINDOWS:
        target = read_link(SHARE_LINK) if SHARE_LINK.is_symlink() else ""
        target = target[4:] if target.startswith("\\\\?\\") else target
        local = re.match(r"[A-Za-z]:\\", target) and os.path.isdir(target) and any(os.scandir(target))
        if not (target.startswith("\\\\") or local):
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


def load_state(acct):
    state = read_json(account_dir(acct) / "state.json")
    # What a sync was sending when it last saved its state, by the hash of each save
    for k in ("base", "conflicts", "sending"):
        state.setdefault(k, {})
    state.setdefault("stat", {}).setdefault("local", {})
    state["stat"].setdefault("remote", {})
    # The sets that were checked in full on this PC, or * for all of them. A PC from before this was kept has them all
    state.setdefault("synced", ["*"] if state.get("last_sync") else [])
    return state


def save_state(acct, state):
    write_json(account_dir(acct) / "state.json", state)


# Puts the old account's saves in its stash and brings the new one's back, noting each step so an interrupted switch
# finishes the same way instead of mixing two accounts' saves
def switch(old, new, report):
    journal_path = SYNC / "switching"
    journal = read_json(journal_path) or {"from": old, "to": new, "step": 1}
    write_json(journal_path, journal)
    sets = save_sets()
    if journal["step"] == 1:
        for name, root, include, exclude in sets:
            for rel, path in (scan(Path(root), include, exclude) if Path(root).is_dir() else {}).items():
                if not SEED.match(rel):
                    move(path, stash(journal["from"]) / name / rel)
        journal["step"] = 2
        write_json(journal_path, journal)
    when = stamp()
    for name, root, _, _ in sets:
        kept = stash(journal["to"]) / name
        for rel, path in (scan(kept, ["**"], []) if kept.is_dir() else {}).items():
            dest = Path(root) / rel
            if SEED.match(rel) and dest.exists():
                path.unlink()
                continue
            backup(dest, f"{journal['to']}/{name}/{rel}", when)
            move(path, dest)
    shutil.rmtree(stash(journal["to"]), ignore_errors=True)
    write_owner(journal["to"])
    journal_path.unlink(missing_ok=True)
    report["switched"] = [journal["from"], journal["to"]]
    log(f"switched the saves on this PC from Steam account {journal['from']} to {journal['to']}")
    if journal["to"] != new:
        switch(journal["to"], new, report)


# Each result goes in the log the moment it happens, so a long sync can be watched while it runs
NOTE_WORDS = {"pushed": "sent", "pulled": "brought in", "conflicts": "conflict", "errors": "error"}
PROGRESS_SECONDS = 10


def note(report, kind, item):
    report[kind].append(item)
    log(f"{NOTE_WORDS[kind]} {item}")
    if kind in ("pushed", "pulled"):
        progress(**{kind: len(report[kind])})


# What the sync running now has done, for the tray's notice. None while notices are off
_progress = None
_progress_written = 0.0
PROGRESS_WRITE_SECONDS = 1


def progress(force=False, **changes):
    global _progress_written
    if _progress is None:
        return
    _progress.update(changes)
    if force or time.monotonic() - _progress_written >= PROGRESS_WRITE_SECONDS:
        _progress_written = time.monotonic()
        try:
            write_json(PROGRESS, {**_progress, "time": time.time()})
        except OSError:
            pass


# Shutdown and sleep wait up to the system's delay, a few seconds, while a save copies, so the copy isn't cut off
_inhibitor = None


def hold_shutdown():
    global _inhibitor
    if _inhibitor is not None or _progress is None or WINDOWS or not shutil.which("systemd-inhibit"):
        return
    why = "Copying saves to and from the shared folder"
    command = ["systemd-inhibit", "--what=shutdown:sleep", "--mode=delay", "--who=HTPC Suite", f"--why={why}", "sleep", "600"]
    try:
        _inhibitor = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        _inhibitor = None


def release_shutdown():
    global _inhibitor
    if _inhibitor is not None:
        _inhibitor.terminate()
        try:
            _inhibitor.wait(5)
        except subprocess.TimeoutExpired:
            _inhibitor.kill()
        _inhibitor = None


# A sync before a game stops at this point in time, between files, so the emulator starts while Steam still attaches to
# it. With the lock and share waits capped it still took 16 s over a slow share on 4 November 2026, and Steam left melonDS
# on the Desktop layout. Each copy is all or nothing, so stopping between files leaves nothing half done, and the account
# stays pending so the sync after the game does the rest
class Deadline(Exception):
    pass


_deadline = None
# Set for a sync that steps aside while a game waits for its saves
_yields = False


def check_deadline():
    if _deadline is not None and time.monotonic() > _deadline:
        raise Deadline()
    if _yields and game_waiting():
        raise Deadline()


# Whether another process waits for a game's saves. One that died or took over a minute no longer counts
def game_waiting():
    info = read_json(WAITING)
    pid = info.get("pid", 0)
    return bool(pid) and pid != os.getpid() and time.time() - info.get("since", 0) < 60 and pid_alive(pid)


# Asks a running full sync to step aside until this process has its saves
@contextlib.contextmanager
def first_in_line():
    write_json(WAITING, {"pid": os.getpid(), "since": time.time()})
    try:
        yield
    finally:
        if read_json(WAITING).get("pid") == os.getpid():
            WAITING.unlink(missing_ok=True)


# The named files that exist under root, with their sizes and times, looked up at once
def known_files(root, rels):
    def look(rel):
        try:
            st = (root / rel).stat()
        except OSError:
            return None
        return st if not os.path.isdir(root / rel) else None

    found = {rel: st for rel, st in zip(rels, each(look, rels)) if st}
    return {rel: root / rel for rel in found}, found


# The saves of one set on the share, with their sizes and times
def shared_saves(acct, name):
    stats = {}
    remote_root = REMOTE / acct / name
    return (scan(remote_root, ["**"], [], timed=True, stats=stats) if remote_root.is_dir() else {}), stats


def sync_set(acct, state, name, root, include, exclude, when, report, label, shared=None, rels=None, save=lambda: None):
    check_deadline()
    lstats = {}
    remote_root = REMOTE / acct / name
    if rels is not None:
        # Only the files the game index names, each looked up on its own, so no folder of the share is walked
        local, lstats = known_files(root, rels)
        remote, rstats = known_files(remote_root, rels)
    else:
        local = scan(root, include, exclude, timed=True, stats=lstats) if root.is_dir() else {}
        check_deadline()
        remote, rstats = shared or shared_saves(acct, name)
    base, conflicts, sending = state["base"], state["conflicts"], state["sending"]
    lcache, rcache = state["stat"]["local"], state["stat"]["remote"]
    # The newest saves first, so a save another PC just made is checked before a sync that runs out of time stops
    newest = {rel: max(st.st_mtime for st in (lstats.get(rel), rstats.get(rel)) if st) for rel in set(lstats) | set(rstats)}
    names = sorted(set(local) | set(remote), key=lambda rel: (-newest.get(rel, 0), rel))
    shown = time.monotonic()
    progress(set=name, checked=0, total=len(names))
    for n, rel in enumerate(names, 1):
        check_deadline()
        progress(checked=n - 1)
        if time.monotonic() - shown >= PROGRESS_SECONDS:
            shown = time.monotonic()
            log(f"{label}{name}: {n - 1} of {len(names)} files checked")
        key = f"{name}/{rel}"
        if key in conflicts:
            continue
        # A card file kept on this PC stands where the share's folder card would land
        if name == "pcsx2" and (root / rel.split("/")[0]).is_file():
            continue
        try:
            here = digest(local[rel], lcache, key, lstats.get(rel)) if rel in local else None
        except OSError as e:
            note(report, "errors", f"{label}{key}: {e}")
            continue
        try:
            shared = digest(remote[rel], rcache, key, rstats.get(rel)) if rel in remote else None
        except OSError as e:
            raise Offline(str(e))
        # A share copy that matches what an interrupted sync was sending is this PC's own, not another PC's
        if shared and shared == sending.get(key):
            base[key] = shared
        was = base.get(key)
        if here == shared or (here and shared and SEED.match(rel)):
            base[key] = here
        elif shared is None or (here is not None and shared == was):
            hold_shutdown()
            # On disk before the copy, so a sync cut off at any point still knows its own save next time
            sending[key] = here
            save()
            try:
                copy(local[rel], remote_root / rel)
            except OSError as e:
                raise Offline(str(e))
            base[key] = here
            note(report, "pushed", label + key)
            digest(remote_root / rel, rcache, key)
        elif here is None or here == was:
            dest = root / rel
            hold_shutdown()
            try:
                backup(dest, f"{acct}/{key}", when)
                copy(remote[rel], dest)
            except OSError as e:
                note(report, "errors", f"{label}{key}: {e}")
                continue
            base[key] = shared
            save()
            note(report, "pulled", label + key)
            digest(dest, lcache, key)
        else:
            try:
                copy(remote[rel], account_dir(acct) / "conflicts" / key)
            except OSError as e:
                raise Offline(str(e))
            conflicts[key] = {"here": here, "shared": shared, "here_time": local[rel].stat().st_mtime, "shared_time": remote[rel].stat().st_mtime}
            note(report, "conflicts", label + key)
        sending.pop(key, None)


# PCSX2 card files become folder cards first, so two machines' PS2 saves merge per game instead of one card winning
# A card that already holds saves may be someone's only copy, so only the convert-cards command changes it
def convert_cards(report, with_saves=False):
    import ps2_cards

    ini, cards = pcsx2_paths()
    targets = [c for c in ps2_cards.slot_cards(ini, cards) if c.is_file()]
    if not targets or emulator_running(("pcsx2",)):
        return
    for card in targets:
        try:
            if not with_saves and not ps2_cards.is_blank(card.read_bytes()):
                log(f"left the PCSX2 card {card.name} as it is, since it holds saves. Its saves don't sync until save_sync.py convert-cards is run")
                continue
            saves = ps2_cards.convert(card)
            log(f"turned the PCSX2 card {card.name} into a folder card with {saves} saves, the old card is {card.name}{ps2_cards.BACKUP}")
        except (ps2_cards.CardError, OSError) as e:
            note(report, "errors", f"pcsx2/{card.name}: left as a card file, since {e}")


def retroarch_cfg():
    if WINDOWS:
        import emulator_settings as es

        return es.retroarch_dir() / "retroarch.cfg"
    return settings("org.libretro.RetroArch", "retroarch/retroarch.cfg")


# A RetroArch that sorts saves into core folders hands this one saves like Snes9x/Game.srm, which it never reads when it
# keeps saves in one folder. Each is copied up unless that name is taken, so a save already in use is never replaced
def gather_retroarch_saves(report):
    root = next((Path(s[1]) for s in save_sets() if s[0] == "retroarch"), None)
    if root is None or not root.is_dir():
        return
    cfg = retroarch_cfg()
    if any(conf_value(cfg, k) != "false" for k in ("sort_savefiles_enable", "sort_savefiles_by_content_enable")):
        return
    if emulator_running(("retroarch",)):
        return
    found = {}
    for save in sorted(root.glob("*/*.srm")):
        if save.is_file() and not save.is_symlink():
            found.setdefault(save.name, []).append(save)
    for name, saves in found.items():
        dest = root / name
        try:
            if dest.exists():
                if any(not filecmp.cmp(s, dest, shallow=False) for s in saves):
                    log(f"left retroarch/{name} as it is, and a different copy stays in {', '.join(s.parent.name for s in saves)}")
            elif any(not filecmp.cmp(s, saves[0], shallow=False) for s in saves[1:]):
                log(f"retroarch/{name} differs between {', '.join(s.parent.name for s in saves)}, so none was copied up")
            else:
                copy(saves[0], dest)
                log(f"copied retroarch/{saves[0].parent.name}/{name} to where this RetroArch reads it")
        except OSError as e:
            note(report, "errors", f"retroarch/{name}: {e}")


# The logged in account syncs the emulator folders, and every stashed account syncs its stash
def sync_account(acct, sets, online, report, label="", files=None, full=True):
    state = load_state(acct)
    known = set(state["conflicts"])

    def save():
        nonlocal known
        keep_resolved(acct, state, known)
        save_state(acct, state)
        known = set(state["conflicts"])

    if not online:
        state["pending"] = True
        save()
        return
    when = stamp()
    try:
        names = steam_users().get(acct, {})
        info = REMOTE / acct / "account.json"
        if names and read_json(info).get("name") != names.get("name"):
            # Only the display name, since the login name is half of what signs in to Steam
            write_json(info, {"name": names.get("name", "")})
        # Every set's share folder is listed at once, before any is synced
        sets = list(sets)
        listed = [None] * len(sets) if files else each(lambda s: shared_saves(acct, s[0]), sets)
        for (name, root, include, exclude), shared in zip(sets, listed):
            sync_set(acct, state, name, Path(root), include, exclude, when, report, label, shared, files and files.get(name, []), save)
            if not files and "*" not in state["synced"] and name not in state["synced"]:
                state["synced"].append(name)
            save()
        if full:
            state["synced"] = ["*"]
        state["pending"] = False
        state["last_sync"] = time.time()
    except Deadline:
        report["late"] = True
        state["pending"] = True
        log("stopped so the game can start in time, the rest syncs after it")
    except (Offline, OSError) as e:
        report["offline"] = True
        state["pending"] = True
        log(f"share dropped during sync, will retry: {e}")
    save()


# A sync holds the state it read at its start, so a conflict resolved meanwhile would come back when it saves, with its
# saved copy already gone (BUG-69). What the resolve wrote for that save wins
def keep_resolved(acct, state, known):
    disk = load_state(acct)
    for key in {k for k in known if k in state["conflicts"]} - set(disk["conflicts"]):
        del state["conflicts"][key]
        for table, theirs in ((state["base"], disk["base"]), (state["stat"]["local"], disk["stat"]["local"])):
            if key in theirs:
                table[key] = theirs[key]
            else:
                table.pop(key, None)


# With only set, just those save folders of the account logged in are synced, which is what a game about to start needs.
# The full sync is slow over a far share, and an emulator started late is one Steam doesn't count as part of the game
def sync(timeout=15, only=None, game=None, since=None):
    report = {"pushed": [], "pulled": [], "conflicts": [], "errors": [], "offline": False, "account": None}
    started = time.monotonic()
    owner = read_owner()
    active = steam_account() or owner
    if active is None:
        log("no Steam account has signed in on this PC, so nothing synced")
        report["errors"].append("no Steam account")
        return report
    name = steam_users().get(active, {}).get("name")
    log(f"sync started for Steam account {active}" + (f" ({name})" if name else "") + (f", {', '.join(only)} only" if only else ""))
    if owner is None:
        # Saves already on this machine belong to the account logged in when sync first runs
        write_owner(active)
    elif active != owner or (SYNC / "switching").exists():
        switch(owner, active, report)
    report["account"] = active
    if not only or "pcsx2" in only:
        convert_cards(report)
    if not only or "retroarch" in only:
        gather_retroarch_saves(report)
    online = reachable(timeout)
    report["offline"] = not online
    sets = [s for s in save_sets() if not only or s[0] in only]
    # Before a game the index of its saves, when it has every set, limits the check to them. After it, the full check
    # runs and the files that changed while it ran join the index
    files = game_files(active, game, [s[0] for s in sets]) if online and game and since is None else None
    if files:
        log(f"checking the {sum(map(len, files.values()))} saves of {game} only")
    # Read before the sync brings in anything, so a save that came from another PC isn't counted as this game's
    changed = changed_since(sets, since) if online and game and since is not None else None
    sync_account(active, sets, online, report, files=files, full=not only)
    if changed:
        learn_game(active, game, changed)
    # Not before a game, since the game must start in time. That check marks its own game instead
    if _progress is not None and not _progress["before_game"]:
        record_unsynced(active, online, report, game, full=not only)
    others = [] if only else sorted(d.parent.name for d in (SYNC / "accounts").glob("*/stash") if d.parent.name != active)
    for acct in others:
        sync_account(acct, [(n, stash(acct) / n, ["**"], []) for n, _, _, _ in sets], online, report, label=f"{acct}:")
    if not online:
        log("share unreachable, will retry")
    if not only:
        prune_backups()
    counts = ", ".join(
        f"{len(report[k])} {NOTE_WORDS[k]}" + ("s" if k in ("conflicts", "errors") and len(report[k]) != 1 else "") for k in NOTE_WORDS if report[k]
    )
    log(f"sync finished in {time.monotonic() - started:.0f}s" + (f": {counts}" if counts else ", nothing changed"))
    return report


# A lock whose sync is gone, like one cut off when a game started, frees at once, while a long sync keeps its lock
# A lock with no readable owner, or one that outlived any sync, goes stale after a while in case the owner's id was reused
LOCK_HOURS = 6


def lock_stale():
    try:
        age = time.time() - LOCK.stat().st_mtime
        pid = int(LOCK.read_text().strip() or 0)
    except (OSError, ValueError):
        return True
    return not pid or not pid_alive(pid) or age > LOCK_HOURS * 3600


# Only one sync runs at a time
def locked(wait):
    end = time.time() + wait
    while True:
        try:
            fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return True
        except FileExistsError:
            # A lock just made may not have its owner written yet, so a lock is only judged once it is a moment old
            try:
                young = time.time() - LOCK.stat().st_mtime < 2
            except OSError:
                continue
            if not young and lock_stale():
                LOCK.unlink(missing_ok=True)
                continue
        if time.time() >= end:
            return False
        time.sleep(0.1)


def run_locked(wait, timeout, only=None, game=None, since=None):
    SHARE.mkdir(parents=True, exist_ok=True)
    if not locked(wait):
        if wait:
            log(f"another sync held the lock for {wait}s, so this {', '.join(only) if only else 'full'} sync was skipped")
        return None
    global _progress
    report = None
    if NOTICES_ON.exists():
        _progress = {"pid": os.getpid(), "started": time.time(), "before_game": bool(game) and since is None, "checked": 0, "total": 0}
        progress(force=True)
    try:
        with share_priority.Job(share_priority.SAVES, "save sync"):
            report = sync(timeout, only, game, since)
            return report
    finally:
        release_shutdown()
        if _progress is not None:
            r = report or {}
            done = {k: len(r.get(k, [])) for k in ("pushed", "pulled", "conflicts", "errors")}
            progress(force=True, done=time.time(), offline=bool(r.get("offline")), late=bool(r.get("late")), **done)
            _progress = None
        LOCK.unlink(missing_ok=True)


# Game index -----------------------------------------------------------------------------------------------------------

# Each Steam account keeps the save files of each game it played, by emulator, beside its saves on the share, so the
# check before a game reads only those. A game not in it yet gets the full check
GAMES = "games.json"
# The game this PC started last, so the sync after it knows what to add to the index
LAST_GAME = SYNC / "last-game.json"
# A game that touches more files than this is someone's whole folder, not one game's saves
GAME_FILES_MAX = 64
# A file changed this long before the game's sync started still counts, for clocks a little apart
GAME_SLACK = 5
# Writers wait this long for the index lock, and a lock left by a PC that went away is taken over after this long
INDEX_LOCK_WAIT = 10
INDEX_LOCK_STALE = 120


def game_key(game):
    return Path(str(game).replace("\\", "/")).name.lower()


def game_name(game):
    return Path(str(game).replace("\\", "/")).stem


def game_files(acct, game, names):
    entry = read_json(REMOTE / acct / GAMES).get(game_key(game), {})
    files = {name: entry.get(name) for name in names}
    # A set listed with no files is known to hold none for this game, while one that isn't listed needs the full check
    return files if None not in files.values() and any(files.values()) else None


# Only one PC changes an account's index at a time. The lock is made with an exclusive create, which the share does in
# one step, and holds who made it. Readers take no lock, since the index is always replaced whole
class IndexLock:
    def __init__(self, path):
        self.path = Path(path).with_name(Path(path).name + ".lock")

    def __enter__(self):
        end = time.monotonic() + INDEX_LOCK_WAIT
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                try:
                    stale = time.time() - self.path.stat().st_mtime > INDEX_LOCK_STALE
                except OSError:
                    continue
                if stale:
                    self.path.unlink(missing_ok=True)
                    continue
                if time.monotonic() > end:
                    raise TimeoutError(f"{self.path.name} is held by another PC")
                time.sleep(0.2)
                continue
            try:
                os.write(fd, json.dumps({"host": socket.gethostname(), "pid": os.getpid()}).encode())
            finally:
                os.close(fd)
            return self

    def __exit__(self, *_):
        self.path.unlink(missing_ok=True)


# The files of each set on this PC that changed since the game started, the newest first
def changed_since(sets, since):
    changed = {}
    for name, root, include, exclude in sets:
        stats = {}
        if Path(root).is_dir():
            scan(Path(root), include, exclude, stats=stats)
        new = sorted((rel for rel, st in stats.items() if st.st_mtime >= since - GAME_SLACK), key=lambda r: -stats[r].st_mtime)
        if new:
            changed[name] = new
    return changed


# The files that changed while the game ran join its entry, the newest first if there are too many
def learn_game(acct, game, changed):
    path = REMOTE / acct / GAMES
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with IndexLock(path):
            index = read_json(path)
            entry = index.setdefault(game_key(game), {})
            for name, new in changed.items():
                entry[name] = (new + [r for r in entry.get(name, []) if r not in new])[:GAME_FILES_MAX]
            write_json(path, index)
    except (OSError, TimeoutError) as e:
        log(f"couldn't add {game_key(game)} to the game index: {e}")
        return
    log(f"the game index now knows {sum(len(entry[n]) for n in entry)} saves of {game_key(game)}")


# Unsynced games -------------------------------------------------------------------------------------------------------


# The account's game index from the share, or the copy kept here from the last time the share answered
def game_index(acct, online):
    kept = account_dir(acct) / GAMES
    index = read_json(REMOTE / acct / GAMES) if online else {}
    if index:
        if index != read_json(kept):
            write_json(kept, index)
        return index
    return read_json(kept)


# The games whose saves on this PC differ from what was last synced, or wait on a conflict, by the game index
def unsynced_games(acct, index, only_game=None):
    global _deadline
    state = load_state(acct)
    roots = {n: Path(r) for n, r, _, _ in save_sets()}
    found = {}
    deadline, _deadline = _deadline, None
    try:
        for game, entry in index.items():
            if only_game is not None and game != only_game:
                continue
            files, changed, conflict = 0, 0.0, False
            for name, rels in entry.items():
                for rel in rels if name in roots else []:
                    key = f"{name}/{rel}"
                    if key in state["conflicts"]:
                        conflict = True
                        continue
                    try:
                        st = (roots[name] / rel).stat()
                        here = digest(roots[name] / rel, state["stat"]["local"], key, st)
                    except OSError:
                        continue
                    if here != state["base"].get(key):
                        files, changed = files + 1, max(changed, st.st_mtime)
            if files or conflict:
                found[game] = {"files": files, "changed": changed, "conflict": conflict}
    finally:
        _deadline = deadline
    return found


# Notes which games aren't synced for the tray. A game whose check before it started didn't finish stays unchecked
# until a sync checks its saves again
def record_unsynced(acct, online, report, game=None, full=False):
    path = account_dir(acct) / UNSYNCED
    old = read_json(path)
    unchecked = old.get("unchecked", {})
    if online and not report.get("offline") and not report.get("late"):
        unchecked = {} if full else {g: t for g, t in unchecked.items() if g != game_key(game or "")}
    try:
        games = unsynced_games(acct, game_index(acct, online and not report.get("offline")))
        names = {**old.get("names", {}), **({game_key(game): game_name(game)} if game else {})}
        names = {k: v for k, v in names.items() if k in games or k in unchecked}
        data = {"time": time.time(), "offline": not online or bool(report.get("offline")), "games": games, "unchecked": unchecked, "names": names}
        write_json(path, data)
    except OSError as e:
        log(f"couldn't list the games that aren't synced: {e}")


def mark_unchecked(acct, game):
    path = account_dir(acct) / UNSYNCED
    data = read_json(path)
    data.setdefault("unchecked", {})[game_key(game)] = time.time()
    data.setdefault("names", {})[game_key(game)] = game_name(game)
    try:
        write_json(path, data)
    except OSError:
        pass


# Says over the game when its saves may not be the newest, since the check before it couldn't reach the share or finish
def tell_unchecked(game, report):
    name = game_name(game)
    acct = read_owner()
    if acct:
        mark_unchecked(acct, game)
    if report and report.get("offline"):
        log(f"{name} started with the saves on this PC, since the share can't be reached")
        tell(
            f"{name} is using the saves on this PC",
            "The shared folder can't be reached, so a newer save from another PC may be missing.",
            ["To use it, close the game and start it again once the shared folder is back."],
        )
    else:
        log(f"{name} started before its saves were all checked")
        tell(
            f"{name} started before its saves were checked",
            "A newer save from another PC may not be here yet. The check finishes after you close the game.",
            ["If you played this game on another PC since, close it now and start it again."],
        )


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


# Only a program's own name counts, so a shell or editor that mentions an emulator never looks like one running
def emulator_running(names=EMULATORS):
    if WINDOWS:
        import csv
        import io
        import subprocess

        out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW).stdout
        programs = [row[0].lower() for row in csv.reader(io.StringIO(out)) if row]
    else:
        programs = []
        for comm in Path("/proc").glob("[0-9]*/comm"):
            try:
                programs.append(comm.read_text().strip().lower())
            except OSError:
                continue
    return any(p.startswith(n) for p in programs for n in names)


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


# Steam only attaches to an emulator that starts within about 11 s of the game's launch, and one it hasn't attached to
# gets the Desktop layout, so the pad does nothing in it (see play.py). So a game doesn't wait long for another sync to
# let go of the lock, or for a share that isn't there, and plays from the local saves instead
GAME_LOCK_WAIT = 3
GAME_SHARE_TIMEOUT = 3
# The whole sync before a game, waits included, stops after this many seconds (see check_deadline)
GAME_DEADLINE = 8


# With "hold" in the report the game must not start, since its saves aren't on this PC yet
def before_game(pid, only=None, game=None):
    global _deadline, _yields
    if not ON.exists():
        return None
    _deadline, _yields = time.monotonic() + GAME_DEADLINE, False
    if game:
        write_json(LAST_GAME, {"game": game_key(game), "since": time.time(), "only": sorted(only or [])})
    else:
        LAST_GAME.unlink(missing_ok=True)
    result = []
    run = lambda: run_locked(wait=GAME_LOCK_WAIT, timeout=GAME_SHARE_TIMEOUT, only=only, game=game)
    with first_in_line():
        t = threading.Thread(target=lambda: result.append(run()), daemon=True)
        t.start()
        t.join(GAME_DEADLINE + 1)
        # One large save can outlast the deadline. A first game is held back then, and any other waits for it
        if t.is_alive() and not saves_missing(None, only):
            t.join(GAME_WAIT - GAME_DEADLINE - 1)
    report = result[0] if result else None
    if saves_missing(report, only) and not play_anyway():
        LAST_GAME.unlink(missing_ok=True)
        hold(only, game, bool(report and report.get("offline")))
        return {**(report or {}), "hold": True}
    write_json(PLAYING, {"pid": pid, "since": time.time(), "only": list(only or [])})
    if game and NOTICES_ON.exists() and (not report or report.get("offline") or report.get("late")):
        tell_unchecked(game, report)
    return report


# First play ---------------------------------------------------------------------------------------------------------

# On a new PC a game started before its saves arrive would begin from nothing, and its new save would then conflict with
# the shared one. So until an emulator's saves were checked in full once, a game that can't get them in time waits
FETCH_REQUEST = SHARE / "save-sync.fetch"
PLAY_ANYWAY = SHARE / "save-sync.play-anyway"
PLAY_ANYWAY_SECONDS = 600
# What before-game exits with when the launcher must not start the game
HOLD_EXIT = 75


def saves_missing(report, only):
    acct = read_owner()
    if not only or not acct or (report and not report.get("late") and not report.get("offline")):
        return False
    synced = load_state(acct)["synced"]
    return "*" not in synced and not set(only) <= set(synced)


# Whether someone chose to play without the shared saves a moment ago
def play_anyway():
    try:
        return time.time() - PLAY_ANYWAY.stat().st_mtime < PLAY_ANYWAY_SECONDS
    except OSError:
        return False


def allow_play():
    PLAY_ANYWAY.parent.mkdir(parents=True, exist_ok=True)
    PLAY_ANYWAY.touch()


# Shows a message over Steam through the tray app
def tell(title, detail, steps, **extra):
    import steam_input_check

    steam_input_check.append(
        steam_input_check.EVENTS, json.dumps({"time": time.time(), "session": None, "title": title, "detail": detail, "steps": steps, **extra})
    )


def tell_offline(name):
    tell(
        f"The saves for {name} aren't on this PC yet",
        "The shared folder with your saves can't be reached right now.",
        [
            "Check that the PC sharing the folder is on, then start the game again.",
            "Or play anyway. The game then starts without your earlier saves.",
        ],
        play_anyway=True,
    )


# Says why the game doesn't open, and hands the fetching of its saves on, since Steam shows the game as running until
# its launcher ends
def hold(only, game, offline):
    name = Path(str(game).replace("\\", "/")).stem if game else "this game"
    if offline:
        log(f"{name} didn't start, since its saves aren't here yet and the share can't be reached")
        tell_offline(name)
        if not WINDOWS and shutil.which("systemctl"):
            # Brings back a share mount that gave up, so the next try can reach it
            subprocess.run(["systemctl", "start", "--no-block", "--no-ask-password", "htpc-share-heal.service"], capture_output=True)
        return
    log(f"{name} didn't start, since its saves aren't here yet. Getting them first")
    tell(
        f"Getting your saves for {name}",
        "This is the first time on this PC, so they're still on their way.",
        ["Wait for the message that they're here, then start the game again."],
    )
    write_json(FETCH_REQUEST, {"only": list(only), "name": name})
    if taken(FETCH_REQUEST, HAND_OFF_WAIT):
        return
    if not own_unit("fetch", ",".join(only), name):
        fetch(only, name)


# Brings in the saves of the emulator whose game waits, ahead of a full sync, and says when they're here
def fetch(only, name):
    global _deadline, _yields
    _deadline, _yields = None, True
    if not ON.exists() or playing() or emulator_running():
        return None
    with first_in_line():
        report = run_locked(wait=60, timeout=15, only=only)
    if report and report["offline"]:
        tell_offline(name)
    elif not saves_missing(report, only):
        tell(f"Your saves for {name} are here", "Start the game again to play.", [])
    return report


# Waits for the tray app to take a request, which it does by deleting it
def taken(request, wait):
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if not request.exists():
            return True
        time.sleep(0.25)
    try:
        request.unlink()
    except FileNotFoundError:
        return True
    return False


# Runs a command of this program as its own user unit, since Steam's launcher keeps the game playing while anything it
# started is still running
def own_unit(*args):
    if WINDOWS or not shutil.which("systemd-run"):
        return False
    unit = ["systemd-run", "--user", "--collect", "--quiet", "--", sys.executable, os.path.abspath(__file__), *args]
    return subprocess.run(unit, capture_output=True).returncode == 0


# Only the saves of the emulator that just closed, so the lock is free again in seconds for the next game. The full sync
# took 47 to 105 s on 4 November 2026, and a game started meanwhile waited for it. The tray's timer syncs the rest
def after_game(only=None):
    global _deadline, _yields
    # play.py runs this itself when the tray doesn't, and the deadline before the game is long past
    _deadline, _yields = None, True
    PLAYING.unlink(missing_ok=True)
    # The game this PC started, when it ran the same emulator, so its saves join the index
    last = read_json(LAST_GAME)
    LAST_GAME.unlink(missing_ok=True)
    known = last.get("game") and last.get("only") == sorted(only or [])
    if not ON.exists():
        return None
    return run_locked(wait=60, timeout=15, only=only, game=last["game"] if known else None, since=last.get("since") if known else None)


# Steam shows a game as playing until play.py ends, so after the emulator closes play.py hands its sync to the tray and
# ends at once. Before this, the sync over the share kept the game playing for up to a few minutes after L3 + R3, and
# pressing Stop killed it mid sync. The tray takes a request by deleting it. True when the tray took it or none is needed
AFTER_GAME_REQUEST = SHARE / "save-sync.after-game"
HAND_OFF_WAIT = 8


def hand_off_after_game(only=None, wait=HAND_OFF_WAIT):
    PLAYING.unlink(missing_ok=True)
    if not ON.exists():
        return True
    write_json(AFTER_GAME_REQUEST, {"pid": os.getpid(), "since": time.time(), "only": list(only or [])})
    return taken(AFTER_GAME_REQUEST, wait)


# Steam's Exit game kills the launcher before it hands off its sync, so the tray takes it once the launcher and its
# emulator are gone. The saves list of that game, all saves when empty, or None while the game still runs
def ended_game():
    info = read_json(PLAYING)
    if not info or pid_alive(info.get("pid", 0)) or emulator_running():
        return None
    PLAYING.unlink(missing_ok=True)
    return info.get("only") or []


def background():
    global _yields
    _yields = True
    if not ON.exists() or playing() or emulator_running():
        return None
    return run_locked(wait=0, timeout=30)


# Conflicts ------------------------------------------------------------------------------------------------------------


class SyncBusy(OSError):
    pass


RESOLVE_WAIT = 3
BUSY_TEXT = "A save sync is running, so try again when it ends"


# A choice waits for a running sync, since that sync would otherwise write the conflict back when it ends (BUG-69)
def resolve_keys(keys, keep, wait=RESOLVE_WAIT):
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    if not locked(wait):
        raise SyncBusy(BUSY_TEXT)
    try:
        return all([resolve_one(k, keep) for k in keys])
    finally:
        LOCK.unlink(missing_ok=True)


def resolve(key, keep, wait=RESOLVE_WAIT):
    return resolve_keys([key], keep, wait)


# Keeping this machine's copy lets the next sync push it, and taking the shared copy puts the saved copy of it in place now
def resolve_one(key, keep):
    acct = read_owner()
    if not acct:
        return False
    state = load_state(acct)
    c = state["conflicts"].get(key)
    if not c:
        return False
    copy_path = account_dir(acct) / "conflicts" / key
    name, rel = key.split("/", 1)
    roots = {n: Path(r) for n, r, _, _ in save_sets()}
    when = stamp()
    if keep == "shared":
        dest = roots[name] / rel
        source, shared = copy_path, c["shared"]
        if not copy_path.exists():
            # The saved copy can be gone while the conflict stays, as BUG-69 left it. Nothing needs copying when the save
            # here is already the shared one, and otherwise the share still has it
            if dest.is_file() and digest(dest, state["stat"]["local"], key) == shared:
                source = None
            else:
                source = REMOTE / acct / key
                if not (reachable(RESOLVE_WAIT) and source.is_file()):
                    raise FileNotFoundError(f"The shared copy of {key} isn't here, and the shared folder can't be reached or doesn't have it")
                shared = digest(source, {}, key)
        if source is not None:
            backup(dest, f"{acct}/{key}", when)
            copy(source, dest)
            digest(dest, state["stat"]["local"], key)
        state["base"][key] = shared
    else:
        state["base"][key] = c["shared"]
        state["stat"]["local"].pop(key, None)
        if copy_path.exists():
            copy(copy_path, BACKUPS / when / acct / f"{key}.shared")
    copy_path.unlink(missing_ok=True)
    del state["conflicts"][key]
    save_state(acct, state)
    log(f"resolved {key} keeping {'this PC' if keep == 'here' else 'the shared copy'}")
    return True


def status():
    acct = read_owner()
    state = load_state(acct) if acct else {"conflicts": {}}
    name = steam_users().get(acct, {}).get("name", "") if acct else ""
    return {
        "on": ON.exists(),
        "account": acct,
        "account_name": name,
        "pending": state.get("pending", False),
        "last_sync": state.get("last_sync"),
        "first_done": "*" in state.get("synced", []),
        "conflicts": state["conflicts"],
    }


def main(argv):
    global _yields
    cmd = argv[0] if argv else "sync"
    if cmd == "before-game":
        only = argv[2].split(",") if len(argv) > 2 and argv[2] else None
        report = before_game(int(argv[1]) if len(argv) > 1 else os.getppid(), only, argv[3] if len(argv) > 3 and argv[3] else None)
        if report and report.get("hold"):
            print(json.dumps(report))
            return HOLD_EXIT
    elif cmd == "fetch":
        report = fetch(argv[1].split(","), argv[2])
    elif cmd == "after-game":
        report = after_game(argv[1].split(",") if len(argv) > 1 and argv[1] else None)
    elif cmd == "hand-off":
        only = argv[1].split(",") if len(argv) > 1 and argv[1] else None
        if hand_off_after_game(only):
            return 0
        if own_unit("after-game", ",".join(only or [])):
            return 0
        report = after_game(only)
    elif cmd == "background":
        report = background()
    elif cmd == "sync":
        # Asked for by hand, from HTPC Suite or its panel in Steam, which a game in play would race for its own saves
        if playing() or emulator_running():
            report = {
                "pushed": [],
                "pulled": [],
                "conflicts": [],
                "offline": False,
                "account": None,
                "errors": ["Close the game first, since its saves are open while it runs"],
            }
        else:
            _yields = True
            report = run_locked(wait=60, timeout=30)
    elif cmd == "convert-cards":
        report = {"errors": []}
        if playing() or emulator_running():
            report["errors"].append("Close the game first, since its saves are open while it runs")
        elif not locked(60):
            report["errors"].append("A save sync is running, so try again when it ends")
        else:
            try:
                convert_cards(report, with_saves=True)
            finally:
                LOCK.unlink(missing_ok=True)
    elif cmd == "status":
        print(json.dumps(status(), indent=1))
        return 0
    elif cmd in ("resolve", "resolve-all") and argv[-1] in ("here", "shared"):
        keys = list(status()["conflicts"]) if cmd == "resolve-all" else argv[1:-1]
        try:
            # Under the 60 s the Steam panel gives one choice
            return 0 if resolve_keys(keys, argv[-1], wait=45) else 1
        except OSError as e:
            print(e, file=sys.stderr)
            return 1
    else:
        print(__doc__ or "usage: save_sync.py before-game|after-game|background|sync|convert-cards|status|resolve KEY here|shared", file=sys.stderr)
        return 2
    if report:
        print(json.dumps(report))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
