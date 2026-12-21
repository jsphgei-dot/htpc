# The laptop's own screen as a dual screen game's bottom screen on Windows, right of the TV, while the game runs
# (ds-bottom-screen does this on Linux). Windows keeps its saved layout throughout, so putting the screens back loads that
import ctypes
import os
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

import screens
from suite_common import SHARE

# Holds the PID of the launcher whose game has the laptop screen, until the screens are put back
MARKER = SHARE / "laptop-panel"
LOWERED = (1024, 768)
# How long a game waits for the screens to change
WAIT = 5
# How a laptop's own screen is connected, and how a virtual one is
BUILT_IN = {6, 11, 13, 0x80000000}
VIRTUAL = {16, 17}
GET_PREFERRED_MODE = 3
ROTATION_NONE, SCALING_PREFERRED = 1, 128
USE_SAVED_LAYOUT = 0xF
SYNCHRONIZE, INFINITE = 0x00100000, 0xFFFFFFFF


class PREFERRED_MODE(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.UINT),
        ("size", wintypes.UINT),
        ("adapterId", screens.LUID),
        ("id", wintypes.UINT),
        ("width", wintypes.UINT),
        ("height", wintypes.UINT),
        ("targetMode", ctypes.c_uint64 * 6),
    ]


def key(end):
    return end.adapterId.HighPart, end.adapterId.LowPart, end.id


# The paths to the TV and any other real screens in use
def tvs(paths):
    return [p for p in paths if p.target.outputTechnology not in BUILT_IN | VIRTUAL]


# A path to the laptop's own screen that leaves the other screens' pictures alone, or None. Windows doesn't offer the
# screen while the lid is closed
def panel_path(kept):
    used = {key(p.source) for p in kept}
    for path in screens.display_config(screens.QDC_ALL_PATHS)[0]:
        if path.target.outputTechnology in BUILT_IN and path.target.targetAvailable and key(path.source) not in used:
            return path
    return None


# Whether the laptop's own screen can be the bottom screen: a TV is in use and the lid is open
def free():
    try:
        kept = tvs(screens.display_config(screens.QDC_ONLY_ACTIVE_PATHS)[0])
        return bool(kept and panel_path(kept))
    except OSError:
        return False


# The screen's own full resolution
def native(path):
    mode = PREFERRED_MODE(type=GET_PREFERRED_MODE, size=ctypes.sizeof(PREFERRED_MODE), adapterId=path.target.adapterId, id=path.target.id)
    if screens.user32.DisplayConfigGetDeviceInfo(ctypes.byref(mode)) or not mode.width:
        raise OSError("Windows didn't say how big the laptop screen is")
    return mode.width, mode.height


# The paths and modes with the first TV as the main screen at 0,0, the other real screens where they were beside it, and the
# laptop screen right of them all. Also returns the laptop screen's Windows name
def layout(size):
    paths, old = screens.display_config(screens.QDC_ONLY_ACTIVE_PATHS)
    paths = tvs(paths)
    panel = panel_path(paths) if paths else None
    if not panel:
        raise OSError("no TV beside an open laptop")
    modes, moved = [], {}
    for path in paths:
        for end in (path.source, path.target):
            index = end.modeInfoIdx
            if index != screens.NO_MODE:
                if index not in moved:
                    moved[index] = len(modes)
                    modes.append(screens.MODE_INFO.from_buffer_copy(old[index]))
                end.modeInfoIdx = moved[index]
    places = [m.sourceMode for m in modes if m.infoType == screens.MODE_TYPE_SOURCE]
    if not places:
        raise OSError("Windows didn't say where the TV is")
    left, top = places[0].x, places[0].y
    for place in places:
        place.x, place.y = place.x - left, place.y - top
    mode = screens.MODE_INFO(infoType=screens.MODE_TYPE_SOURCE, id=panel.source.id, adapterId=panel.source.adapterId)
    mode.sourceMode = screens.SOURCE_MODE(*size, screens.PIXELS_32BPP, max(p.x + p.width for p in places), 0)
    panel.source.modeInfoIdx, panel.target.modeInfoIdx, panel.flags = len(modes), screens.NO_MODE, screens.PATH_ACTIVE
    panel.target.rotation, panel.target.scaling = ROTATION_NONE, SCALING_PREFERRED
    return [*paths, panel], [*modes, mode], screens.path_name(panel)


# Shows the laptop screen beside the TV and returns where it is, measured as screens() does. The guard starts first, so the
# screens come back even when Steam ends this process
def show(full, note):
    try:
        kept = tvs(screens.display_config(screens.QDC_ONLY_ACTIVE_PATHS)[0])
        path = panel_path(kept) if kept else None
        if not path:
            raise OSError("no TV beside an open laptop")
        whole = native(path)
        MARKER.write_text(str(os.getpid()), encoding="utf-8")
        start_guard(os.getpid())
        # A laptop screen without a 1024x768 mode keeps its full resolution
        for size in [whole] if full else [LOWERED, whole]:
            paths, modes, name = layout(size)
            result = screens.user32.SetDisplayConfig(
                len(paths),
                (screens.PATH_INFO * len(paths))(*paths),
                len(modes),
                (screens.MODE_INFO * len(modes))(*modes),
                screens.SDC_APPLY | screens.SDC_USE_SUPPLIED_DISPLAY_CONFIG,
            )
            if not result:
                break
        else:
            raise OSError(f"Windows refused the change ({result})")
        end = time.monotonic() + WAIT
        while time.monotonic() < end:
            rect = screens.named_rect(name)
            if rect and rect != screens.screens()[0]:
                return rect
            time.sleep(0.2)
        raise OSError("the laptop screen didn't come on beside the TV")
    except OSError as e:
        note(f"the laptop screen isn't the bottom screen: {e}")
        put_back()
        return None


# Loads the layout Windows has saved for the screens connected now, also after a game that was killed before it could
def put_back():
    if MARKER.exists():
        screens.user32.SetDisplayConfig(0, None, 0, None, screens.SDC_APPLY | USE_SAVED_LAYOUT)
        MARKER.unlink(missing_ok=True)


# Has Windows' management service start this file. Steam ends every process the game started when it stops a game, so one
# started from here would end with the launcher it guards
def start_guard(pid):
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    guard_line = subprocess.list2cmdline([str(pythonw if pythonw.exists() else sys.executable), str(Path(__file__).resolve()), "guard", str(pid)])
    quoted, folder = guard_line.replace("'", "''"), str(SHARE).replace("'", "''")
    ask = f"Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{{CommandLine='{quoted}'; CurrentDirectory='{folder}'}}"
    try:
        return subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", ask], creationflags=subprocess.CREATE_NO_WINDOW)
    except OSError:
        return None


# Waits for the launcher to end and puts the emulator's settings and the screens back if it couldn't. A newer game's marker is left alone
def guard(pid):
    screens.kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    handle = screens.kernel32.OpenProcess(SYNCHRONIZE, False, pid)
    if handle:
        screens.kernel32.WaitForSingleObject(handle, INFINITE)
        screens.kernel32.CloseHandle(handle)
    try:
        left = MARKER.read_text(encoding="utf-8") == str(pid)
    except OSError:
        return
    if left:
        import play

        try:
            play.unsplit()
        finally:
            put_back()


if __name__ == "__main__" and sys.argv[1:2] == ["guard"]:
    guard(int(sys.argv[2]))
