# Windows screens, emulator windows and a job object, for the game launcher
import ctypes
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

MONITORINFOF_PRIMARY = 1
GWL_STYLE = -16
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
SWP_NOZORDER = 0x0004
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
JobObjectExtendedLimitInformation = 9


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = MONITORINFO._fields_ + [("szDevice", wintypes.WCHAR * 32)]


class DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("DeviceName", wintypes.WCHAR * 32),
        ("DeviceString", wintypes.WCHAR * 128),
        ("StateFlags", wintypes.DWORD),
        ("DeviceID", wintypes.WCHAR * 128),
        ("DeviceKey", wintypes.WCHAR * 128),
    ]


class DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", wintypes.WCHAR * 32),
        ("dmSpecVersion", wintypes.WORD),
        ("dmDriverVersion", wintypes.WORD),
        ("dmSize", wintypes.WORD),
        ("dmDriverExtra", wintypes.WORD),
        ("dmFields", wintypes.DWORD),
        ("dmPositionX", wintypes.LONG),
        ("dmPositionY", wintypes.LONG),
        ("dmDisplayOrientation", wintypes.DWORD),
        ("dmDisplayFixedOutput", wintypes.DWORD),
        ("dmColor", wintypes.SHORT),
        ("dmDuplex", wintypes.SHORT),
        ("dmYResolution", wintypes.SHORT),
        ("dmTTOption", wintypes.SHORT),
        ("dmCollate", wintypes.SHORT),
        ("dmFormName", wintypes.WCHAR * 32),
        ("dmLogPixels", wintypes.WORD),
        ("dmBitsPerPel", wintypes.DWORD),
        ("dmPelsWidth", wintypes.DWORD),
        ("dmPelsHeight", wintypes.DWORD),
        ("dmDisplayFlags", wintypes.DWORD),
        ("dmDisplayFrequency", wintypes.DWORD),
        ("dmReserved", wintypes.DWORD * 8),
    ]


DISPLAY_ATTACHED, DISPLAY_PRIMARY = 0x1, 0x4
ENUM_CURRENT_SETTINGS = -1
PER_MONITOR_AWARE = ctypes.c_void_p(-4)


class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class PATH_SOURCE(ctypes.Structure):
    _fields_ = [("adapterId", LUID), ("id", wintypes.UINT), ("modeInfoIdx", wintypes.UINT), ("statusFlags", wintypes.UINT)]


class PATH_TARGET(ctypes.Structure):
    _fields_ = [
        ("adapterId", LUID),
        ("id", wintypes.UINT),
        ("modeInfoIdx", wintypes.UINT),
        ("outputTechnology", wintypes.UINT),
        ("rotation", wintypes.UINT),
        ("scaling", wintypes.UINT),
        ("refreshNumerator", wintypes.UINT),
        ("refreshDenominator", wintypes.UINT),
        ("scanLineOrdering", wintypes.UINT),
        ("targetAvailable", wintypes.BOOL),
        ("statusFlags", wintypes.UINT),
    ]


class PATH_INFO(ctypes.Structure):
    _fields_ = [("source", PATH_SOURCE), ("target", PATH_TARGET), ("flags", wintypes.UINT)]


class SOURCE_MODE(ctypes.Structure):
    _fields_ = [("width", wintypes.UINT), ("height", wintypes.UINT), ("pixelFormat", wintypes.UINT), ("x", wintypes.LONG), ("y", wintypes.LONG)]


class MODE_UNION(ctypes.Union):
    _fields_ = [("sourceMode", SOURCE_MODE), ("targetMode", ctypes.c_uint64 * 6)]


class MODE_INFO(ctypes.Structure):
    _anonymous_ = ("mode",)
    _fields_ = [("infoType", wintypes.UINT), ("id", wintypes.UINT), ("adapterId", LUID), ("mode", MODE_UNION)]


class SOURCE_NAME(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.UINT),
        ("size", wintypes.UINT),
        ("adapterId", LUID),
        ("id", wintypes.UINT),
        ("viewGdiDeviceName", wintypes.WCHAR * 32),
    ]


QDC_ALL_PATHS, QDC_ONLY_ACTIVE_PATHS = 0x1, 0x2
SDC_USE_SUPPLIED_DISPLAY_CONFIG, SDC_APPLY = 0x20, 0x80
MODE_TYPE_SOURCE, GET_SOURCE_NAME, PIXELS_32BPP = 1, 1, 4
PATH_ACTIVE, NO_MODE = 0x1, 0xFFFFFFFF
ERROR_NOT_FOUND = 1168

MonitorEnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
WindowEnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.restype = ctypes.c_long
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]


# Measures and places everything in this process in real pixels. Otherwise Windows gives sizes divided by the display scale,
# so a 1920x1080 TV at 150% is 1280x720, and places on a screen with another scale come out wrong
def real_pixels():
    user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    return bool(user32.SetProcessDpiAwarenessContext(PER_MONITOR_AWARE))


# The Windows name of the screen at a rect from screens(), such as \\.\DISPLAY2, which Sunshine's output_name takes
def device_name(rect):
    found = []

    def each(handle, _dc, _rect, _data):
        info = MONITORINFOEXW(cbSize=ctypes.sizeof(MONITORINFOEXW))
        user32.GetMonitorInfoW(handle, ctypes.byref(info))
        r = info.rcMonitor
        if (r.left, r.top, r.right - r.left, r.bottom - r.top) == tuple(rect):
            found.append(info.szDevice)
        return True

    user32.EnumDisplayMonitors(None, None, MonitorEnumProc(each), 0)
    return found[0] if found else None


# Where the screen with a Windows name is, measured as screens() does, or None when it isn't there
def named_rect(name):
    return next((rect for rect in screens() if device_name(rect) == name), None)


# Every display output as (Windows name, driver name, state flags)
def outputs():
    found, info = [], DISPLAY_DEVICEW(cb=ctypes.sizeof(DISPLAY_DEVICEW))
    while user32.EnumDisplayDevicesW(None, len(found), ctypes.byref(info), 0):
        found.append((info.DeviceName, info.DeviceString, info.StateFlags))
    return found


# A display's current (left, top, width, height) in real pixels, or None while it's off
def output_rect(name):
    mode = DEVMODEW(dmSize=ctypes.sizeof(DEVMODEW))
    if not user32.EnumDisplaySettingsW(name, ENUM_CURRENT_SETTINGS, ctypes.byref(mode)) or not mode.dmPelsWidth:
        return None
    return mode.dmPositionX, mode.dmPositionY, mode.dmPelsWidth, mode.dmPelsHeight


# The display paths and modes Windows has, as two lists
def display_config(flags):
    paths, modes = wintypes.UINT(), wintypes.UINT()
    result = user32.GetDisplayConfigBufferSizes(flags, ctypes.byref(paths), ctypes.byref(modes))
    path, mode = (PATH_INFO * paths.value)(), (MODE_INFO * modes.value)()
    result = result or user32.QueryDisplayConfig(flags, ctypes.byref(paths), path, ctypes.byref(modes), mode, None)
    if result:
        raise OSError(f"Windows didn't list its screens ({result})")
    return list(path[: paths.value]), list(mode[: modes.value])


def path_name(path):
    name = SOURCE_NAME(type=GET_SOURCE_NAME, size=ctypes.sizeof(SOURCE_NAME), adapterId=path.source.adapterId, id=path.source.id)
    return None if user32.DisplayConfigGetDeviceInfo(ctypes.byref(name)) else name.viewGdiDeviceName


# Adds a screen to the desktop at (left, top, width, height) and keeps every other one as it is. Windows doesn't save the
# change. Returns 0 or the Windows error
def attach(name, rect):
    new = next((p for p in display_config(QDC_ALL_PATHS)[0] if p.target.targetAvailable and path_name(p) == name), None)
    if not new:
        return ERROR_NOT_FOUND
    paths, modes = display_config(QDC_ONLY_ACTIVE_PATHS)
    paths = [p for p in paths if path_name(p) != name]
    left, top, width, height = rect
    mode = MODE_INFO(infoType=MODE_TYPE_SOURCE, id=new.source.id, adapterId=new.source.adapterId)
    mode.sourceMode = SOURCE_MODE(width, height, PIXELS_32BPP, left, top)
    new.source.modeInfoIdx, new.target.modeInfoIdx, new.flags = len(modes), NO_MODE, PATH_ACTIVE
    paths, modes = [*paths, new], [*modes, mode]
    return user32.SetDisplayConfig(
        len(paths), (PATH_INFO * len(paths))(*paths), len(modes), (MODE_INFO * len(modes))(*modes), SDC_APPLY | SDC_USE_SUPPLIED_DISPLAY_CONFIG
    )


# Puts the screen of the named display driver right of every other one, extending the desktop, and returns its Windows name
# once it's there. The main screen stays the main one. Raises OSError when it doesn't work by the deadline
def place_beside(driver, size, deadline):
    user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user32.SetThreadDpiAwarenessContext(PER_MONITOR_AWARE)
    why = "Windows didn't show it"
    while time.monotonic() < deadline:
        found = outputs()
        name = next((n for n, text, _ in found if text == driver), None)
        main = next((n for n, _, flags in found if flags & DISPLAY_PRIMARY), None)
        others = [output_rect(n) for n, _, flags in found if flags & DISPLAY_ATTACHED and n != name]
        last = max((r for r in others if r), key=lambda r: r[0] + r[2], default=None)
        if name and main and last:
            wanted = (last[0] + last[2], last[1], *size)
            attached = any(n == name and flags & DISPLAY_ATTACHED for n, _, flags in found)
            if attached and output_rect(name) == wanted:
                return name
            why = f"Windows didn't put it beside the main screen ({attach(name, wanted)})"
        time.sleep(0.2)
    raise OSError(why)


# Each screen as (left, top, width, height), the main one first
def screens():
    found = []

    def each(handle, _dc, _rect, _data):
        info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
        user32.GetMonitorInfoW(handle, ctypes.byref(info))
        r = info.rcMonitor
        found.append((not info.dwFlags & MONITORINFOF_PRIMARY, (r.left, r.top, r.right - r.left, r.bottom - r.top)))
        return True

    user32.EnumDisplayMonitors(None, None, MonitorEnumProc(each), 0)
    return [rect for _, rect in sorted(found)]


def window_title(hwnd):
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


# Visible top level windows of the given processes as (handle, title)
def windows(pids):
    out = []

    def each(hwnd, _data):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids and user32.IsWindowVisible(hwnd):
            out.append((hwnd, window_title(hwnd)))
        return True

    user32.EnumWindows(WindowEnumProc(each), 0)
    return out


# Waits for a window whose title passes match and returns its handle, or None when time runs out
def wait_window(pids, match, timeout=60):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        for hwnd, title in windows(pids):
            if match(title):
                return hwnd
        time.sleep(0.25)
    return None


DWMWA_WINDOW_CORNER_PREFERENCE, DWMWA_BORDER_COLOR = 33, 34
DWMWCP_DONOTROUND, DWMWA_COLOR_NONE = 1, 0xFFFFFFFE


# Square corners and no outline. Windows 11 draws a see through outline inside a window's edge, which shows the desktop
# behind it. Older Windows has neither and refuses the call
def plain(hwnd):
    for attribute, value in ((DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_DONOTROUND), (DWMWA_BORDER_COLOR, DWMWA_COLOR_NONE)):
        dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), attribute, ctypes.byref(wintypes.DWORD(value)), 4)


# Makes a window cover one screen without a frame, the way borderless fullscreen does
# A window that's already borderless keeps its style untouched, so an emulator's own fullscreen is only moved into place
def cover(hwnd, rect):
    style = user32.GetWindowLongW(hwnd, GWL_STYLE)
    flags = SWP_NOZORDER | SWP_SHOWWINDOW
    if style & (WS_CAPTION | WS_THICKFRAME):
        user32.SetWindowLongW(hwnd, GWL_STYLE, style & ~(WS_CAPTION | WS_THICKFRAME))
        flags |= SWP_FRAMECHANGED
    left, top, width, height = rect
    user32.SetWindowPos(hwnd, None, left, top, width, height, flags)


# A window's display scale, 1 at 100%
def scale(hwnd):
    return user32.GetDpiForWindow(wintypes.HWND(hwnd)) / 96


# The active window and the process it belongs to
def foreground():
    hwnd = user32.GetForegroundWindow()
    pid = wintypes.DWORD()
    if hwnd:
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return hwnd, pid.value


# A process's program file name in lower case, or "" when it can't be read
def process_name(pid):
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid) if pid else None
    if not handle:
        return ""
    try:
        buf, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return ""
        return buf.value.rsplit("\\", 1)[-1].lower()
    finally:
        kernel32.CloseHandle(handle)


# Makes a window the active one. Windows only lets the process that has the foreground hand it on, so this thread borrows
# that process's input queue for the moment it takes
def bring_to_front(hwnd):
    current, _ = foreground()
    theirs = user32.GetWindowThreadProcessId(current, None) if current else 0
    mine = kernel32.GetCurrentThreadId()
    attached = bool(theirs and theirs != mine and user32.AttachThreadInput(mine, theirs, True))
    try:
        user32.SetForegroundWindow(hwnd)
        user32.BringWindowToTop(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(mine, theirs, False)
    # Windows refuses SetForegroundWindow for up to ForegroundLockTimeout (200 s here) after someone used another window, and
    # on 20 November 2026 emulators sat behind a terminal for up to 45 s. This call isn't held back by that lock
    if foreground()[0] != hwnd:
        user32.SwitchToThisWindow(hwnd, True)


# Moves and sizes a window and leaves its frame as it is
def move(hwnd, rect):
    left, top, width, height = rect
    user32.SetWindowPos(hwnd, None, left, top, width, height, SWP_NOZORDER | SWP_SHOWWINDOW)


# Whether a window has a title bar, which fullscreen windows drop
def framed(hwnd):
    return bool(user32.GetWindowLongW(hwnd, GWL_STYLE) & WS_CAPTION)


# A minimized window sits far off screen and a maximized one a few pixels past it, both on purpose
def minimized_or_maximized(hwnd):
    return bool(user32.IsIconic(hwnd) or user32.IsZoomed(hwnd))


def window_rect(hwnd):
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return (r.left, r.top, r.right - r.left, r.bottom - r.top)


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in ("r", "w", "o", "rb", "wb", "ob")]


class BASIC_LIMIT(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class EXTENDED_LIMIT(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", BASIC_LIMIT),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


# Puts a process in a job Windows closes with this one, so Steam's Stop also ends the emulator
def tie_to_me(process_handle):
    job = kernel32.CreateJobObjectW(None, None)
    info = EXTENDED_LIMIT()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    kernel32.SetInformationJobObject(job, JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info))
    kernel32.AssignProcessToJobObject(job, wintypes.HANDLE(process_handle))
    return job
