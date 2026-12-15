# Windows screens, emulator windows and a job object, for the game launcher
import ctypes
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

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


MonitorEnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
WindowEnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.restype = ctypes.c_long
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]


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
