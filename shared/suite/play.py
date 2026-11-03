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
    if Path(exe).name.lower() == "melonds.exe" and shown:
        # melonDS goes fullscreen from the window it saved last, which a resolution change or closing while fullscreen can
        # leave screen sized and off to one side, so it always starts from a window inside the main screen. On Linux the
        # KWin rule places it instead
        try:
            es.patch_file(es.melonds_toml(exe), "toml", {("Instance0.Window0", "Geometry"): f'"{es.qt_geometry(shown[0])}"'}, {})
        except OSError as e:
            print(f"couldn't reset the melonDS window: {e}", file=sys.stderr)
    args = [f for f in flags if f not in args] + args
    try:
        proc = subprocess.Popen([exe] + args, cwd=os.getcwd())
        job = screens.tie_to_me(proc._handle)  # noqa: F841 kept open so Windows ends the emulator with this process
        stop = threading.Event()
        if two:
            threading.Thread(target=place, args=({proc.pid}, match, shown[1], stop), daemon=True).start()
        code = proc.wait()
        stop.set()
    finally:
        if two:
            unsplit()
        sync_saves(save_sync.after_game)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
