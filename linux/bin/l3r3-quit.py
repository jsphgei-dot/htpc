#!/usr/bin/env python3
"""
Watches every connected gamepad for a held L3+R3 combo and closes the currently
focused window (same action as pressing Alt+F4): through KWin on KDE, and with
an Alt+F4 key press through xdotool on other X11 desktops like Cinnamon. Opens devices
WITHOUT grabbing them, so it never interferes with SDL/game input - this only
listens in parallel. Auto-detects any device with L3/R3 (BTN_THUMBL/BTN_THUMBR)
capability and periodically rescans, so newly connected controllers are picked
up automatically without editing this script.
"""

import os
import re
import select
import subprocess
import time

import evdev

L3 = evdev.ecodes.BTN_THUMBL
R3 = evdev.ecodes.BTN_THUMBR

RESCAN_INTERVAL = 5  # seconds


# KDE closes the focused window through KWin's own shortcut, asked with qdbus or with busctl where qdbus is missing,
# and other X11 desktops like Cinnamon get Alt+F4 sent with xdotool
KWIN_CLOSE = (
    ["qdbus", "org.kde.kglobalaccel", "/component/kwin", "org.kde.kglobalaccel.Component.invokeShortcut", "Window Close"],
    ["busctl", "--user", "call", "org.kde.kglobalaccel", "/component/kwin", "org.kde.kglobalaccel.Component", "invokeShortcut", "s", "Window Close"],
)


# On KDE the close goes to the focused window, or to its app's bigger window on another screen when the focus is on a
# second screen window like Cemu's GamePad View, since closing only that window leaves the emulator running. When the
# focus is on Plasma itself, like its menu after the Windows key, the top app window is closed instead. Older
# KWin without the window list API gets the plain Window Close shortcut
CLOSE_APP_SCRIPT = """
(function () {
    const isApp = function (w) { return w.pid > 0 && !w.minimized && (w.normalWindow || w.dialog) && w.resourceClass !== "plasmashell"; };
    let active = workspace.activeWindow;
    if (workspace.stackingOrder && (!active || !isApp(active))) {
        active = null;
        const stack = workspace.stackingOrder;
        for (let i = stack.length - 1; i >= 0 && !active; i--) {
            if (isApp(stack[i]) && stack[i].wantsInput) {
                active = stack[i];
            }
        }
    }
    if (!active || !workspace.windowList || !(active.pid > 0)) {
        callDBus("org.kde.kglobalaccel", "/component/kwin", "org.kde.kglobalaccel.Component", "invokeShortcut", "Window Close");
        return;
    }
    const rank = function (w) { return (w.wantsInput ? 1e12 : 0) + w.frameGeometry.width * w.frameGeometry.height; };
    let target = active;
    if (!active.transient) {
        for (const w of workspace.windowList()) {
            if (w !== active && w.pid === active.pid && w.normalWindow && !w.minimized && w.output !== active.output && rank(w) > rank(target)) {
                target = w;
            }
        }
    }
    target.closeWindow();
})();
"""
SCRIPT_NAME = "htpc-l3r3-close"
script_written = False
SCRIPTING = ["busctl", "--user", "call", "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting"]


# True once KWin ran the close script. The last one is unloaded first since KWin keeps a script loaded until asked
def close_app_with_kwin():
    path = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/tmp", "htpc-l3r3-close.js")
    try:
        global script_written
        if not script_written:
            with open(path, "w") as f:
                f.write(CLOSE_APP_SCRIPT)
            script_written = True
        subprocess.run(SCRIPTING + ["unloadScript", "s", SCRIPT_NAME], check=False, capture_output=True, timeout=2)
        loaded = subprocess.run(SCRIPTING + ["loadScript", "ss", path, SCRIPT_NAME], check=False, capture_output=True, text=True, timeout=2)
        number = re.search(r"\d+", loaded.stdout) if loaded.returncode == 0 else None
        if not number:
            return False
        ran = subprocess.run(
            ["busctl", "--user", "call", "org.kde.KWin", f"/Scripting/Script{number.group()}", "org.kde.kwin.Script", "run"],
            check=False,
            capture_output=True,
            timeout=2,
        )
        return ran.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def invoke_close_window():
    if close_app_with_kwin():
        return
    for cmd in KWIN_CLOSE:
        try:
            if subprocess.run(cmd, check=False, capture_output=True, timeout=2).returncode == 0:
                return
        except (OSError, subprocess.TimeoutExpired):
            continue
    env = dict(os.environ)
    env.setdefault("DISPLAY", ":0")
    xauth = os.path.expanduser("~/.Xauthority")
    if "XAUTHORITY" not in env and os.path.exists(xauth):
        env["XAUTHORITY"] = xauth
    try:
        subprocess.run(["xdotool", "key", "--clearmodifiers", "alt+F4"], check=False, env=env, timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        pass


def find_gamepads():
    devices = {}
    for path in evdev.list_devices():
        try:
            dev = evdev.InputDevice(path)
            caps = dev.capabilities().get(evdev.ecodes.EV_KEY, [])
            if L3 in caps and R3 in caps:
                devices[path] = dev
        except (OSError, PermissionError):
            continue
    return devices


def main():
    devices = {}
    held = {}
    triggered = {}
    last_scan = 0.0

    while True:
        now = time.time()
        if now - last_scan > RESCAN_INTERVAL:
            last_scan = now
            current = find_gamepads()
            for path, dev in current.items():
                if path not in devices:
                    devices[path] = dev
                    held[path] = {L3: False, R3: False}
                    triggered[path] = False
            for path in list(devices):
                if path not in current:
                    del devices[path]
                    held.pop(path, None)
                    triggered.pop(path, None)

        if not devices:
            time.sleep(1)
            continue

        fd_to_path = {d.fd: p for p, d in devices.items()}
        try:
            r, _, _ = select.select(list(fd_to_path.keys()), [], [], 1.0)
        except (OSError, ValueError):
            continue

        for fd in r:
            path = fd_to_path.get(fd)
            dev = devices.get(path)
            if dev is None:
                continue
            try:
                for event in dev.read():
                    if event.type == evdev.ecodes.EV_KEY and event.code in (L3, R3):
                        held[path][event.code] = bool(event.value)
                        if held[path][L3] and held[path][R3]:
                            if not triggered[path]:
                                triggered[path] = True
                                invoke_close_window()
                        else:
                            triggered[path] = False
            except (OSError, IOError):
                devices.pop(path, None)
                held.pop(path, None)
                triggered.pop(path, None)


if __name__ == "__main__":
    main()
