#!/usr/bin/env python3
# Installs the 3DS games the shared folder only has as .cia installers into Azahar, so they get links and Steam shortcuts
# Usage: title_install.py [--list | --remove]
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import game_list  # noqa: E402
import rom_links  # noqa: E402
import share_priority  # noqa: E402
from suite_common import HOME, NO_WINDOW, PROFILE, SHARE, WINDOWS, read_json, write_json  # noqa: E402

APP = "org.azahar_emu.Azahar"
OWN = "--installation=htpc-suite"
UNIT = "htpc-title-install"
# The games this put into Azahar, by title ID, which turning the ROM links off takes out again
RECORD = SHARE / "installed-titles.json"
RUNNING = SHARE / "title-install.pid"
# Installers copied from the shared folder, since Azahar reads them in pieces far too small for a network
INSTALLERS = SHARE / "title-installers"
# How often Azahar turned down each installer, so one it can't install isn't copied again and again
FAILED = SHARE / "titles-not-installed.json"
TRIES = 3
CHUNK = 1 << 20
# Free space an install always leaves on the drive
SPARE = 10 * 1000**3
HOURS = 3


def folder(sdmc, tid):
    return os.path.join(sdmc, *rom_links.TITLES, tid[:8].lower(), tid[8:].lower())


# True when every content file an installed title's TMD lists is there at its full size
def whole(path):
    content = os.path.join(path, "content")
    try:
        tmd = next(e.path for e in sorted(os.scandir(content), key=lambda e: e.name) if e.name.endswith(".tmd"))
        data = Path(tmd).read_bytes()
        head = rom_links.TMD_HEADER[int.from_bytes(data[:4], "big")]
        count = int.from_bytes(data[head + 0x9E : head + 0xA0], "big")
        chunks = [data[at : at + 16] for at in range(head + 0xC4 + 64 * 0x24, head + 0xC4 + 64 * 0x24 + count * 0x30, 0x30)]
        size = lambda c: os.path.getsize(os.path.join(content, f"{int.from_bytes(c[:4], 'big'):08x}.app"))  # noqa: E731
        return bool(chunks) and all(size(c) == int.from_bytes(c[8:16], "big") for c in chunks)
    except (OSError, StopIteration, KeyError):
        return False


# The games on the shared list that still have to be installed here, the smallest first so most are ready soon
def waiting(sdmc):
    import steam_games

    games = [g for g in game_list.active(game_list.local()) if g.get("install") and g.get("title_id")]
    skip, failed = steam_games.declined(), read_json(FAILED)
    games = [g for g in games if g["title"] not in skip and failed.get(version(g), 0) < TRIES]
    return sorted((g for g in games if not whole(folder(sdmc, g["title_id"]))), key=lambda g: g["size"])


# Names one version of an installer, so a replaced file is tried again
def version(g):
    return f"{g['file']} {g['size']} {g['time']}"


# This PC's Azahar as the flatpak option naming its installation and its branches, the suite's own copy first. None without one
def azahar():
    if WINDOWS:
        import steam_games

        exe = steam_games.find_exe("azahar.exe")
        return (exe, []) if exe else None
    for place in (OWN, "--user", "--system"):
        out = subprocess.run(["flatpak", "list", place, "--app", "--columns=application,branch"], capture_output=True, text=True)
        branches = [r[1] for r in (line.split() for line in out.stdout.splitlines()) if len(r) == 2 and r[0] == APP]
        if branches:
            return place, branches
    return None


# Azahar's install command with a copy of its settings, since it writes them out again when it ends. None without an Azahar
def command(cia, temp):
    found = azahar()
    if not found:
        return None
    place, branches = found
    if WINDOWS:
        return [place, "-i", cia]
    config = Path(temp) / "azahar-emu"
    config.mkdir(exist_ok=True)
    settings = next(
        (p for p in (HOME / PROFILE.format(APP) / "azahar-emu/qt-config.ini", HOME / ".config/azahar-emu/qt-config.ini") if p.exists()), None
    )
    if settings:
        shutil.copyfile(settings, config / "qt-config.ini")
    return [
        *("flatpak", "run", place, f"--branch={'master' if 'master' in branches else branches[0]}"),
        *("--filesystem=xdg-data/azahar-emu", f"--filesystem={temp}", f"--filesystem={os.path.dirname(cia)}:ro"),
        *("--unshare=network", "--nosocket=x11", "--nosocket=wayland", "--env=QT_QPA_PLATFORM=offscreen"),
        *("--command=sh", APP, "-c", 'export XDG_CONFIG_HOME="$1"; exec azahar -i "$2"', "sh", str(temp), cia),
    ]


def free(path):
    path = Path(path)
    while not path.exists():
        path = path.parent
    return shutil.disk_usage(path).free


# Copies a game's installer here behind saves and game downloads, and goes on where an earlier copy stopped.
# Returns the copy and what went wrong
def fetch(share, sdmc, g):
    source = os.path.join(share, *g["file"].split("/"))
    try:
        info = os.stat(source)
    except OSError:
        return None, "its installer isn't on the shared folder"
    copy = INSTALLERS / f"{g['title_id'].lower()}-{info.st_size}-{int(info.st_mtime)}.cia"
    have = copy.stat().st_size if copy.exists() else 0
    if min(free(INSTALLERS), free(sdmc)) < info.st_size * 2.1 - have + SPARE:
        return None, "this PC's drive doesn't have enough free space"
    INSTALLERS.mkdir(parents=True, exist_ok=True)
    try:
        with share_priority.Job(share_priority.KEEP, f"the installer of {g['title']}") as job, open(source, "rb") as src, open(copy, "ab") as out:
            src.seek(have)
            while data := src.read(CHUNK):
                out.write(data)
                job.took(len(data))
    except OSError as e:
        return None, f"its installer couldn't be copied: {e}"
    if copy.stat().st_size != info.st_size:
        copy.unlink()
        return None, "its installer changed while it was copied"
    return copy, ""


# Installs one game from its copied installer and returns what went wrong, or "" once all of it is there
def install(cia, sdmc, g):
    record = read_json(RECORD)
    record[g["title_id"].lower()] = {"title": g["title"], "sdmc": str(sdmc)}
    write_json(RECORD, record)
    settings = {}
    if WINDOWS:
        import emulator_settings

        settings = {p: p.read_bytes() for p in [emulator_settings.azahar_ini()] if p.exists()}
    with tempfile.TemporaryDirectory(dir=SHARE, prefix="title-install-") as temp:
        cmd = command(str(cia), temp)
        if not cmd:
            return "Azahar isn't installed on this PC"
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=HOURS * 3600, **NO_WINDOW)
        except subprocess.TimeoutExpired:
            return f"it wasn't done after {HOURS} hours"
        finally:
            for path, data in settings.items():
                path.write_bytes(data)
    if out.returncode != 0 or not whole(folder(sdmc, g["title_id"])):
        lines = [line for line in (out.stdout + out.stderr).splitlines() if line.strip()]
        return f"Azahar didn't install all of it: {lines[-1] if lines else f'exit code {out.returncode}'}"
    return ""


def running():
    import save_sync

    pid = read_json(RUNNING).get("pid")
    return bool(pid) and save_sync.pid_alive(pid)


# Installs every waiting game, stopping between two when a game starts, and gives each one its link and shortcut
def run(share):
    import save_sync

    sdmc = rom_links.azahar_sdmc()
    if not sdmc:
        print("Azahar has no storage on this PC yet, so no games were installed")
        return 0
    failed, done, games = [], 0, waiting(sdmc)
    if games and not azahar():
        print("Azahar isn't installed on this PC, so no games were installed")
        return 0
    wanted = {g["title_id"].lower() for g in games}
    for old in INSTALLERS.glob("*.cia"):
        if old.name.split("-")[0] not in wanted:
            old.unlink(missing_ok=True)
    for g in games:
        cia = why = None
        if not save_sync.emulator_running():
            print(f"Installing {g['title']} ({g['size'] / 1e6:.0f} MB) into Azahar", flush=True)
            cia, why = fetch(share, sdmc, g)
        # A game may have started during the copy, which stays for the next run
        if not why and save_sync.emulator_running():
            print("A game is open, so the rest are installed later")
            break
        if not why:
            why = install(cia, sdmc, g)
            cia.unlink(missing_ok=True)
            tries = read_json(FAILED)
            tries[version(g)] = tries.get(version(g), 0) + 1
            if not why:
                del tries[version(g)]
            write_json(FAILED, tries)
        if why:
            failed.append(g["title"])
            print(f"Couldn't install {g['title']}: {why}", flush=True)
            continue
        done += 1
        link_new()
    if done:
        rom_links.sync_steam()
    print(f"{done} games installed" + (f", {len(failed)} not: {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


def link_new():
    import steam_games

    made = rom_links.link_titles()
    if made and steam_games.MANIFEST.exists() and steam_games.is_applied():
        steam_games.add_pending(made)


# Starts the installs on their own, so linking the other games never waits for them. Only one runs at a time
def start(share):
    sdmc = rom_links.azahar_sdmc()
    if not sdmc or not waiting(sdmc):
        return
    if WINDOWS:
        if running():
            return
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW
        subprocess.Popen([sys.executable, __file__], cwd=SHARE, creationflags=flags)
        return
    cmd = ["systemd-run", "--user", "--quiet", "--collect", f"--unit={UNIT}", "--nice=10", sys.executable, "-u", os.path.abspath(__file__)]
    subprocess.run(cmd, capture_output=True)


# Takes out the games this installed and their links. Their saves stay
def remove():
    record = read_json(RECORD)
    if not WINDOWS and record:
        subprocess.run(["systemctl", "--user", "stop", UNIT], capture_output=True)
    for tid, info in record.items():
        shutil.rmtree(os.path.join(folder(info["sdmc"], tid), "content"), ignore_errors=True)
    if record:
        rom_links.drop_title_links()
        print(f"Removed {len(record)} games installed into Azahar")
    RECORD.unlink(missing_ok=True)
    FAILED.unlink(missing_ok=True)
    shutil.rmtree(INSTALLERS, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser(description="Install the shared folder's .cia games into Azahar")
    parser.add_argument("--list", action="store_true", help="list the games that still have to be installed")
    parser.add_argument("--remove", action="store_true", help="take out the games this installed and keep their saves")
    args = parser.parse_args()
    if args.remove:
        remove()
        return 0
    if args.list:
        for g in waiting(rom_links.azahar_sdmc()):
            print(f"{g['title']}\t{g['size'] / 1e6:.0f} MB")
        return 0
    share = rom_links.load(rom_links.DEFAULT_CONFIG)["share"]
    if not rom_links.share_ready(share):
        print("The shared folder isn't connected, so no games were installed")
        return 1
    if running():
        print("The games are already being installed")
        return 0
    write_json(RUNNING, {"pid": os.getpid()})
    try:
        return run(share)
    finally:
        RUNNING.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
