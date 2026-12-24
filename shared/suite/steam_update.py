# The update window HTPC Settings opens from Steam, so updates install from the couch with no mouse or desktop.
# It runs the tray's one click update (htpc_suite.py --update-all) full screen, and follows the suite's own installer,
# which runs on after it and restarts the tray. Without --confirmed, an update that would change a program installed
# before HTPC Suite is skipped with a note, since its confirmation needs the desktop. It never holds the focus, so other
# windows stay reachable. Its on screen buttons work with a controller, the keyboard or a mouse.
# Tk, not Qt, since the update can upgrade PySide6, whose files a running Qt window would hold open
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from suite_common import NO_WINDOW, PAST_SAFE_POINT, SHARE  # noqa: E402

HERE = Path(__file__).resolve().parent
LOG = SHARE / "steam-update.log"
SUITE_LOG = SHARE / "suite-update.log"
SUITE_RESULT = SHARE / "suite-update.result"
# This window's request to stop. Only its own update is told the path, so the tray's updates can never see it
CANCEL_FILE = SHARE / "suite-update.cancel"
# What --update-all prints when it starts the suite's installer, which keeps going after it
INSTALLING = "HTPC Suite restarts in a moment"
CANCELLED = "Update canceled. Anything already updated stays updated."
# The installer is done when it writes its result, or when its log has been quiet this long
QUIET = 45
INSTALL_LIMIT = 15 * 60
CLOSE_AFTER = 20
# A failure stays up long enough to be read from the couch
FAILED_CLOSE_AFTER = 5 * 60
GOOD = ("Updates installed", "Everything is already up to date", "HTPC Suite updated", CANCELLED)
# Often enough that a controller press feels immediate
POLL_MS = 40
# XInput's button bits
PAD_UP = 0x0001
PAD_DOWN = 0x0002
PAD_LEFT = 0x0004
PAD_RIGHT = 0x0008
PAD_LB = 0x0100
PAD_RB = 0x0200
PAD_L3 = 0x0040
PAD_A = 0x1000
PAD_B = 0x2000
PAD_X = 0x4000
PAD_Y = 0x8000
# XInput keeps the triggers apart from the buttons, so they get bits past its own
PAD_LT = 0x10000
PAD_RT = 0x20000
# How far a trigger has to be pulled to count as a press, out of XInput's 255
TRIGGER_PULL = 128
# How far the left stick has to move to count as a press on the directional pad
STICK_PUSH = 16000
# The pad Steam Input makes on Linux repeats the real one, so reading both would count each press twice
STEAM_VIRTUAL_PAD = (0x28DE, 0x11FF)
# Segoe UI and Consolas are Windows fonts, and Tk falls back to its default for a family it can't find
SANS, MONO = ("Segoe UI", "Consolas") if os.name == "nt" else ("Noto Sans", "Noto Sans Mono")

# The on screen buttons in each phase. The first is highlighted, so a stray press never cancels or closes anything
ACTIONS = {
    "working": (("hide", "Use the PC"), ("cancel", "Cancel update")),
    "confirm": (("keep", "Keep updating"), ("stop", "Yes, cancel")),
    "stopping": (("hide", "Use the PC"),),
    "installing": (("hide", "Use the PC"), ("cancel", "Cancel update")),
    "retry": (("retry", "Try again"), ("close", "Close")),
    "done": (("close", "Close"),),
}
# Shown greyed out and skipped by the highlight, since the update is past its last safe place to stop
LOCKED = {"installing": {"cancel"}}
# What B and Esc do in each phase. An update is only ever moved aside, since closing it could stop it halfway
BACK = {"working": "hide", "confirm": "keep", "stopping": "hide", "installing": "hide", "retry": "close", "done": "close"}
HINTS = {
    "working": "Left and right to choose, A to select, B to use the PC. The update keeps running.",
    "confirm": "Canceling stops after the current step, so nothing is left half installed.",
    "stopping": "Stopping after the current step. B to use the PC meanwhile.",
    "installing": "The final install can't be stopped safely, so Cancel is off. B to use the PC meanwhile.",
}


def close_delay(text):
    return FAILED_CLOSE_AFTER if update_failed(text) else CLOSE_AFTER


# The installer can put notes above its last line, so a good result is judged by that line and by no part having failed
def update_failed(text):
    lines = text.splitlines()
    return not lines or not lines[-1].startswith(GOOD) or any(l.startswith("Couldn't") for l in lines)


def result_heading(text):
    if update_failed(text):
        return "Update failed"
    return "Update canceled" if text.startswith(CANCELLED) else "Update finished"


# The dots move on every look, so a long quiet step doesn't look frozen
def activity_text(seconds):
    whole = int(seconds)
    dots = int(seconds * 2) % 4
    return f"Working{'.' * dots}{' ' * (3 - dots)} {whole // 60}:{whole % 60:02d}"


# Keeps the text readable and the buttons on screen from a small window up to a 4K TV
def ui_scale(width, height):
    return max(0.55, min(2.0, min(width / 1920, height / 1080)))


# Which on screen button is highlighted
class Menu:
    def __init__(self):
        self.keys = []
        self.index = 0

    def show(self, phase):
        self.keys = [key for key, _label in ACTIONS[phase] if key not in LOCKED.get(phase, ())]
        self.index = 0

    def move(self, step):
        self.index = max(0, min(len(self.keys) - 1, self.index + step))

    def current(self):
        return self.keys[self.index]


# Reads the controllers through XInput on Windows and evdev on Linux, so the window can be used from the couch with no keyboard
class PadButtons:
    def __init__(self):
        self.buttons = {}
        self.devices = []
        self.axes = {}
        try:
            import ctypes

            self.xinput = ctypes.windll.xinput1_4
            # Unsigned, since a signed byte can't be turned back into bytes when Y or R3 is held
            self.state = (ctypes.c_ubyte * 16)()
        except (AttributeError, OSError):
            self.xinput = None
            self.open_evdev()
        self.newly()

    def open_evdev(self):
        try:
            import evdev
        except ImportError:
            return
        self.evdev = evdev
        for path in evdev.list_devices():
            try:
                dev = evdev.InputDevice(path)
            except OSError:
                continue
            steams = (dev.info.vendor, dev.info.product) == STEAM_VIRTUAL_PAD
            if not steams and evdev.ecodes.BTN_SOUTH in dev.capabilities().get(evdev.ecodes.EV_KEY, []):
                self.devices.append(dev)
            else:
                dev.close()

    def slots(self):
        return range(4) if self.xinput else range(len(self.devices))

    # The same bits as XInput from what an evdev pad holds right now
    def read_evdev(self, dev):
        e = self.evdev.ecodes
        # What a pad has doesn't change, so its axes are looked up once instead of on every poll
        abs_codes = self.axes.setdefault(id(dev), dict(dev.capabilities().get(e.EV_ABS, [])))
        try:
            keys = set(dev.active_keys())
            x = dev.absinfo(e.ABS_HAT0X).value if e.ABS_HAT0X in abs_codes else 0
            y = dev.absinfo(e.ABS_HAT0Y).value if e.ABS_HAT0Y in abs_codes else 0
            x = x or self.stick_side(dev.absinfo(e.ABS_X) if e.ABS_X in abs_codes else None)
            y = y or self.stick_side(dev.absinfo(e.ABS_Y) if e.ABS_Y in abs_codes else None)
            pulls = [self.pulled(dev.absinfo(code)) if code in abs_codes else False for code in (e.ABS_Z, e.ABS_RZ)]
        except OSError:
            return None
        held = (PAD_A if e.BTN_SOUTH in keys else 0) | (PAD_B if e.BTN_EAST in keys else 0)
        held |= (PAD_X if e.BTN_X in keys else 0) | (PAD_Y if e.BTN_Y in keys else 0) | (PAD_L3 if e.BTN_THUMBL in keys else 0)
        held |= (PAD_LB if e.BTN_TL in keys else 0) | (PAD_RB if e.BTN_TR in keys else 0)
        held |= (PAD_LT if pulls[0] or e.BTN_TL2 in keys else 0) | (PAD_RT if pulls[1] or e.BTN_TR2 in keys else 0)
        held |= (PAD_UP if y < 0 else 0) | (PAD_DOWN if y > 0 else 0)
        return held | (PAD_LEFT if x < 0 else 0) | (PAD_RIGHT if x > 0 else 0)

    # Whether an analog trigger is pulled past half way
    @staticmethod
    def pulled(trigger):
        return trigger.max > trigger.min and trigger.value - trigger.min > (trigger.max - trigger.min) / 2

    # Which way a stick is pushed past half way, as -1, 0 or 1
    @staticmethod
    def stick_side(stick):
        if not stick or stick.max <= stick.min:
            return 0
        middle, half = (stick.max + stick.min) / 2, (stick.max - stick.min) / 2
        return -1 if stick.value - middle < -half / 2 else 1 if stick.value - middle > half / 2 else 0

    # The buttons held, with the left stick counted as the left and right of the directional pad
    def read(self, n):
        if not self.xinput:
            return self.read_evdev(self.devices[n])
        if self.xinput.XInputGetState(n, self.state) != 0:
            return None
        held = int.from_bytes(bytes(self.state[4:6]), "little")
        held |= (PAD_LT if self.state[6] > TRIGGER_PULL else 0) | (PAD_RT if self.state[7] > TRIGGER_PULL else 0)
        stick = int.from_bytes(bytes(self.state[8:10]), "little", signed=True)
        # XInput's stick Y grows upward
        rise = int.from_bytes(bytes(self.state[10:12]), "little", signed=True)
        held |= (PAD_UP if rise > STICK_PUSH else 0) | (PAD_DOWN if rise < -STICK_PUSH else 0)
        return held | (PAD_LEFT if stick < -STICK_PUSH else 0) | (PAD_RIGHT if stick > STICK_PUSH else 0)

    # The buttons that went down since the last look. A pad seen for the first time only sets its starting state
    def newly(self):
        hit = 0
        for n in self.slots():
            now = self.read(n)
            if now is None:
                self.buttons.pop(n, None)
                continue
            if n in self.buttons:
                hit |= now & ~self.buttons[n]
            self.buttons[n] = now
        return hit

    def pressed(self):
        return bool(self.newly())


# Asks Windows, since Tk can go on saying it has no focus after the window is minimized and restored
def in_front(root):
    try:
        import ctypes

        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        return (user32.GetForegroundWindow() or 0) == int(root.wm_frame(), 16)
    except (AttributeError, OSError, ValueError):
        return root.focus_displayof() is not None


def write_log(text):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")
    except OSError:
        pass


def clear_cancel():
    try:
        CANCEL_FILE.unlink(missing_ok=True)
    except OSError:
        pass


# The last line the update printed that says how it went, for the big line at the end
def summary(code, lines, result=None, cancelled=False):
    problems = [l for l in lines if l.startswith("Couldn't")]
    if cancelled:
        return "\n".join(problems + [CANCELLED])
    # A part that failed before the installer ran still failed, even when the installer then says it updated
    if result:
        return "\n".join(problems + [result]) if code != 0 and problems else result
    if code != 0:
        return "\n".join(problems) if problems else "The update didn't finish. Try Update now from HTPC Suite on the desktop."
    skipped = ", and some need the desktop (see above)" if any(l.startswith("Skipped") for l in lines) else ""
    # Each part suite_core.update installs prints "<name> updated"; with none, nothing changed
    if not any(l.endswith(" updated") for l in lines):
        return "Everything is already up to date" + skipped.replace(", and some", ". Some updates")
    return "Updates installed" + skipped


def run_update(out):
    clear_cancel()
    cmd = [sys.executable, str(HERE / "htpc_suite.py"), "--update-all", *(a for a in sys.argv[1:] if a == "--confirmed")]
    # Unbuffered, or a piped child holds its lines back and the window can't show progress or the last safe point
    env = {**os.environ, "HTPC_UPDATE_CANCEL": str(CANCEL_FILE), "PYTHONUNBUFFERED": "1"}
    # Steam preloads its overlay into what a shortcut starts and the installer and tray app have no use for it
    env.pop("LD_PRELOAD", None)
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        **NO_WINDOW,
    )
    lines = []
    for line in proc.stdout:
        line = line.rstrip()
        if line:
            lines.append(line)
            out.put(("line", line))
    code = proc.wait()
    result = None
    installing = any(INSTALLING in l for l in lines)
    if installing:
        # The checkouts have moved on by now, so a second run would find nothing to do and wrongly say all is up to date
        out.put(("installer", ""))
        result = follow_installer(out)
    # A request that came after the last safe point didn't cancel anything
    cancelled = CANCEL_FILE.exists() and not any(PAST_SAFE_POINT in l for l in lines)
    clear_cancel()
    out.put(("done", summary(code, lines, result, cancelled)))


# The installer writes its log as it goes and its result at the end. The tray, restarted by it, takes the result file
# away soon after, so a log that stops changing counts as done too
def follow_installer(out):
    out.put(("line", "Installing HTPC Suite..."))
    pos, last, end = 0, time.monotonic(), time.monotonic() + INSTALL_LIMIT
    while time.monotonic() < end:
        try:
            text = SUITE_RESULT.read_text(encoding="utf-8-sig").strip()
            if text:
                return text
        except OSError:
            pass
        try:
            with open(SUITE_LOG, encoding="utf-8", errors="replace") as f:
                f.seek(pos)
                new = f.read()
                pos = f.tell()
        except OSError:
            new = ""
        for line in new.splitlines():
            if line.strip():
                out.put(("line", line.strip()))
                last = time.monotonic()
        if time.monotonic() - last > QUIET:
            return None
        time.sleep(1)
    return None


def main():
    import tkinter as tk
    from tkinter import font as tkfont

    bg, accent, soft, plain, good = "#101418", "#ffb74d", "#c8d0d8", "#232b33", "#9ccc65"
    sizes = {"heading": 34, "status": 22, "activity": 18, "hint": 18, "button": 20, "body": 16}
    write_log("started from Steam")
    root = tk.Tk()
    root.title("Update HTPC Suite")
    root.configure(bg=bg)
    # Not kept on top and never given the focus again, so Alt+Tab and other windows work the whole time
    root.attributes("-fullscreen", True)
    fonts = {
        "heading": tkfont.Font(family=SANS, size=sizes["heading"], weight="bold"),
        "status": tkfont.Font(family=SANS, size=sizes["status"]),
        "activity": tkfont.Font(family=MONO, size=sizes["activity"]),
        "hint": tkfont.Font(family=SANS, size=sizes["hint"]),
        "button": tkfont.Font(family=SANS, size=sizes["button"], weight="bold"),
        "body": tkfont.Font(family=MONO, size=sizes["body"]),
    }
    # The footer is packed first, so the buttons stay on screen however small the window gets
    footer = tk.Frame(root, bg=bg)
    footer.pack(side="bottom", fill="x", pady=(10, 30))
    bar = tk.Frame(footer, bg=bg)
    bar.pack(pady=(0, 12))
    hint = tk.Label(footer, fg=soft, bg=bg, font=fonts["hint"])
    hint.pack(fill="x")
    heading = tk.Label(root, text="Updating HTPC Suite", fg=accent, bg=bg, font=fonts["heading"])
    heading.pack(pady=(50, 8))
    status = tk.Label(root, text="Checking for updates...", fg="white", bg=bg, font=fonts["status"])
    status.pack(pady=(0, 6))
    activity = tk.Label(root, fg=soft, bg=bg, font=fonts["activity"])
    activity.pack(pady=(0, 14))
    # A small requested size, since the text box would otherwise push the buttons off a small screen
    body = tk.Text(root, bg=bg, fg=soft, font=fonts["body"], relief="flat", highlightthickness=0, wrap="word", width=1, height=1)
    body.configure(state="disabled", takefocus=0)
    body.pack(fill="both", expand=True, padx=120, pady=(0, 10))

    out = queue.Queue()
    pads = PadButtons()
    menu = Menu()
    widgets, locked = [], []
    state = {"phase": "working", "at": None, "started": time.monotonic(), "open": True, "installer": False}

    def append(text):
        body.configure(state="normal")
        body.insert("end", text + "\n")
        body.configure(state="disabled")
        body.see("end")

    def fit(event=None):
        if event is not None and event.widget is not root:
            return
        width, height = root.winfo_width(), root.winfo_height()
        if width < 2 or height < 2:
            return
        scale = ui_scale(width, height)
        for name, font in fonts.items():
            font.configure(size=max(9, round(sizes[name] * scale)))
        wrap = max(200, width - round(80 * scale))
        status.configure(wraplength=wrap)
        hint.configure(wraplength=wrap)
        body.pack_configure(padx=round(120 * scale))
        for w in widgets + locked:
            w.configure(padx=round(34 * scale), pady=round(12 * scale))

    def paint():
        for n, w in enumerate(widgets):
            chosen = n == menu.index
            w.configure(bg=accent if chosen else plain, fg="#101418" if chosen else "white")

    def show(phase):
        state["phase"] = phase
        menu.show(phase)
        for w in widgets + locked:
            w.destroy()
        widgets.clear()
        locked.clear()
        for key, label in ACTIONS[phase]:
            if key in LOCKED.get(phase, ()):
                w = tk.Label(bar, text=label, font=fonts["button"], bg="#1a2026", fg="#59636d", highlightthickness=2, highlightbackground="#2c343c")
                w.pack(side="left", padx=10)
                locked.append(w)
                continue
            w = tk.Label(bar, text=label, font=fonts["button"], cursor="hand2", highlightthickness=2, highlightbackground=soft)
            w.pack(side="left", padx=10)
            w.bind("<Enter>", lambda _e, i=len(widgets): (setattr(menu, "index", i), paint()))
            w.bind("<Button-1>", lambda _e, k=key: act(k))
            widgets.append(w)
        if phase in HINTS:
            hint.configure(text=HINTS[phase])
        paint()
        fit()

    def close():
        state["open"] = False
        clear_cancel()
        root.destroy()

    def begin():
        threading.Thread(target=lambda: guard(run_update, out), daemon=True).start()

    def act(key):
        if key == "hide":
            root.iconify()
        elif key == "cancel":
            show("confirm")
        elif key == "keep":
            show("working")
        elif key == "stop":
            try:
                CANCEL_FILE.touch()
            except OSError as e:
                append(f"Couldn't cancel: {e}")
                return show("working")
            status.configure(text="Stopping after the current step...")
            write_log("cancel requested")
            show("stopping")
        elif key == "retry":
            state.update(at=None, started=time.monotonic(), installer=False)
            heading.configure(text="Updating HTPC Suite")
            status.configure(text="Trying again...", fg="white")
            root.title("Update HTPC Suite")
            append("--- Trying again ---")
            show("working")
            begin()
        elif key == "close":
            close()

    def back(_event=None):
        act(BACK[state["phase"]])

    def step(amount):
        menu.move(amount)
        paint()

    # Closing the window during an update only moves it aside, the same as B
    root.protocol("WM_DELETE_WINDOW", back)
    root.bind("<Escape>", back)
    root.bind("<Left>", lambda _e: step(-1))
    root.bind("<Right>", lambda _e: step(1))
    root.bind("<Return>", lambda _e: act(menu.current()))
    root.bind("<space>", lambda _e: act(menu.current()))
    root.bind("<Configure>", fit)
    # Keys only reach Tk's focused widget, which it can forget while minimized. This never pulls the window to the front
    root.bind("<Map>", lambda e: root.focus_set() if e.widget is root else None)

    def finish(text):
        failed = update_failed(text)
        state["at"] = time.monotonic() + close_delay(text)
        heading.configure(text=result_heading(text))
        status.configure(text=text, fg=accent if failed else good)
        activity.configure(text="")
        show("retry" if failed and not state["installer"] else "done")

    # The poll runs every 40 ms, so only a changed text is drawn again
    def say(widget, text):
        if widget.cget("text") != text:
            widget.configure(text=text)

    def pump():
        while not out.empty():
            kind, text = out.get()
            if kind == "installer":
                if not state["installer"]:
                    state["installer"] = True
                    show("installing")
                continue
            write_log(text)
            if kind == "line":
                append(text)
                if PAST_SAFE_POINT in text and not state["installer"]:
                    state["installer"] = True
                    show("installing")
                if state["phase"] != "stopping":
                    status.configure(text=text[:90])
            else:
                finish(text)
        if state["at"]:
            left = int(state["at"] - time.monotonic())
            if left <= 0:
                return close()
            choose = "Left and right to choose, A to select. " if len(menu.keys) > 1 else "A or B to close. "
            say(hint, f"{choose}Closes by itself in {left}s.")
            title = f"Update HTPC Suite (closes in {left}s)"
            if root.title() != title:
                root.title(title)
        else:
            say(activity, activity_text(time.monotonic() - state["started"]))
        hit = pads.newly()
        # Only while this window is in use, so a button pressed in another program does nothing here
        if hit and in_front(root):
            if hit & PAD_LEFT:
                step(-1)
            if hit & PAD_RIGHT:
                step(1)
            if hit & PAD_A:
                act(menu.current())
            elif hit & PAD_B:
                back()
        if state["open"]:
            root.after(POLL_MS, pump)

    show("working")
    begin()
    root.after(POLL_MS, pump)
    root.mainloop()
    return 0


def guard(fn, out):
    try:
        fn(out)
    except Exception as e:  # noqa: BLE001 the window has to end with a result, whatever happened
        out.put(("done", f"The update failed: {e}"))


if __name__ == "__main__":
    os.chdir(HERE)
    sys.exit(main())
