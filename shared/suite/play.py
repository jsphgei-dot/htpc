# Starts an emulator from a Steam shortcut fullscreen, and with a second screen gives that screen the DS or 3DS bottom screen
# or the Wii U GamePad view while the game stays on the main one. Usage: play.py "<emulator exe>" [its arguments]
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import emulator_settings as es  # noqa: E402
import save_sync  # noqa: E402
import screens  # noqa: E402
from suite_common import SHARE, read_json, write_json  # noqa: E402

STATE = SHARE / "play-split.json"


# The save folders each emulator plays from, so only those sync before a game. Steam only counts an emulator as part of the
# game when it starts soon after Steam starts play.py (11 s did, 30 s didn't), and Steam Input gives an emulator it doesn't
# count its Desktop configuration, so the pad does nothing in it
SAVE_SETS = {"melonds.exe": ("melonds",), "dolphin.exe": ("dolphin-gc", "dolphin-wii"), "pcsx2-qt.exe": ("pcsx2",),
             "azahar.exe": ("azahar",), "cemu.exe": ("cemu",), "retroarch.exe": ("retroarch",)}
# Per emulator: the fullscreen flags, the settings that split off the bottom screen, and how to tell that window apart
def emulators(exe):
    return {
        "melonds.exe": (["-f"], [(es.melonds_toml(exe), "toml", {
            ("Instance0.Window0", "ScreenSizing"): "4", ("Instance0.Window0", "ScreenLayout"): "0",
            ("Instance0.Window1", "Enabled"): "true", ("Instance0.Window1", "ScreenSizing"): "5",
            ("Instance0.Window1", "ScreenLayout"): "0"})], lambda t: t.startswith("[w2]")),
        "azahar.exe": (["-f"], [(es.azahar_ini(), "qt", {("Layout", "layout_option"): "4"})], lambda t: t.endswith("Secondary Window")),
        "cemu.exe": (["-f"], "cemu", lambda t: t.startswith("GamePad View")),
        "dolphin.exe": (["-C", "Dolphin.Display.Fullscreen=True"], [], None),
        "pcsx2-qt.exe": (["-fullscreen"], [], None),
        "retroarch.exe": (["-f"], [], None),
    }.get(Path(exe).name.lower(), ([], [], None))


def split(exe, files):
    record = {}
    if files == "cemu":
        path = es.cemu_dir(exe) / "settings.xml"
        text = path.read_text(encoding="utf-8-sig") if path.exists() else '<?xml version="1.0" encoding="UTF-8"?>\n<content>\n</content>\n'
        record[str(path)] = {"style": "xml", "keys": {"open_pad": es.xml_get(text, "open_pad")}, "created": not path.exists()}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(es.xml_set(text, "open_pad", "true"), encoding="utf-8")
    else:
        for path, style, wanted in files:
            es.patch_file(path, style, wanted, record)
    write_json(STATE, record)


# Puts the single screen settings back, also after a run that was killed before it could
def unsplit():
    record = read_json(STATE)
    for path, saved in record.items():
        (es.restore_xml if saved["style"] == "xml" else es.restore_file)(path, saved)
    STATE.unlink(missing_ok=True)


# Keeps the bottom screen window covering the second screen while the emulator settles, since games resize it as they load
def place(pids, match, rect, stop):
    hwnd = screens.wait_window(pids, match, timeout=120)
    steady = 0
    while hwnd and not stop.is_set() and steady < 20:
        if screens.window_rect(hwnd) != rect:
            screens.cover(hwnd, rect)
            steady = 0
        else:
            steady += 1
        time.sleep(0.5)


# Where a game window belongs on the main screen, or None when it's fine where it is. One at least as big as the screen, or
# a borderless one covering nearly all of it, was meant to be fullscreen and is put exactly on it, since an emulator can go
# fullscreen from a window it saved off to one side (melonDS once came up at 0,1 and 1360x726 on a 1360x768 screen, with
# the taskbar showing below it), and a smaller one partly off the screen moves back inside it
NEARLY = 0.9


def placement(rect, screen, framed=True):
    x, y, width, height = rect
    left, top, screen_width, screen_height = screen
    if rect == screen:
        return None
    if (width >= screen_width and height >= screen_height) or \
            (not framed and width >= screen_width * NEARLY and height >= screen_height * NEARLY):
        return "cover", screen
    width, height = min(width, screen_width), min(height, screen_height)
    fitted = (min(max(x, left), left + screen_width - width), min(max(y, top), top + screen_height - height), width, height)
    return None if fitted == rect else ("move", fitted)


# Keeps every emulator window on the main screen while the game settles, since games resize their windows as they load
# The bottom screen window that place() puts on a second screen is skipped
SETTLE_CHECKS = 20


def settle(pids, skip, screen, stop, wait=120):
    end, steady, seen = time.monotonic() + wait, 0, False
    while not stop.is_set() and steady < SETTLE_CHECKS:
        moved = False
        for hwnd, title in screens.windows(pids):
            if (skip and skip(title)) or screens.minimized_or_maximized(hwnd):
                continue
            seen = True
            where = placement(screens.window_rect(hwnd), screen, screens.framed(hwnd))
            if where:
                (screens.cover if where[0] == "cover" else screens.move)(hwnd, where[1])
                moved = True
        if not seen and time.monotonic() > end:
            return
        steady = steady + 1 if seen and not moved else 0
        time.sleep(0.5)


# A save sync problem is written to its log and never keeps a game from starting or closing
def sync_saves(step):
    try:
        step()
    except Exception as e:  # noqa: BLE001
        save_sync.log(f"sync around a game failed: {e}")


def main(argv):
    exe, args = argv[0], argv[1:]
    unsplit()
    sync_saves(lambda: save_sync.before_game(os.getpid()))
    flags, files, match = emulators(exe)
    shown = screens.screens()
    two = match is not None and len(shown) > 1
    if two:
        split(exe, files)
    args = [f for f in flags if f not in args] + args
    try:
        proc = subprocess.Popen([exe] + args, cwd=os.getcwd())
        job = screens.tie_to_me(proc._handle)  # noqa: F841 kept open so Windows ends the emulator with this process
        stop = threading.Event()
        if two:
            threading.Thread(target=place, args=({proc.pid}, match, shown[1], stop), daemon=True).start()
        if shown:
            threading.Thread(target=settle, args=({proc.pid}, match if two else None, shown[0], stop), daemon=True).start()
        code = proc.wait()
        stop.set()
    finally:
        if two:
            unsplit()
        sync_saves(save_sync.after_game)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
