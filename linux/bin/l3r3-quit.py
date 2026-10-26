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
    ["busctl", "--user", "call", "org.kde.kglobalaccel", "/component/kwin", "org.kde.kglobalaccel.Component",
     "invokeShortcut", "s", "Window Close"],
)


def invoke_close_window():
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
