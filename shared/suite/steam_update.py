# What the "Update HTPC Suite" shortcut in Steam runs, so updates install from the couch with no mouse or desktop.
# It runs the tray's one click update (htpc_suite.py --update-all) full screen, and follows the suite's own installer,
# which runs on after it and restarts the tray. Without --confirmed, an update that would change a program installed
# before HTPC Suite is skipped with a note, since its confirmation needs the desktop. It never holds the focus, so other
# windows stay reachable, and any controller button closes it once it is done.
# Tk, not Qt, since the update can upgrade PySide6, whose files a running Qt window would hold open
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from suite_common import NO_WINDOW, SHARE  # noqa: E402

HERE = Path(__file__).resolve().parent
LOG = SHARE / "steam-update.log"
SUITE_LOG = SHARE / "suite-update.log"
SUITE_RESULT = SHARE / "suite-update.result"
# What --update-all prints when it starts the suite's installer, which keeps going after it
INSTALLING = "HTPC Suite restarts in a moment"
# The installer is done when it writes its result, or when its log has been quiet this long
QUIET = 45
INSTALL_LIMIT = 15 * 60
CLOSE_AFTER = 20
# A failure stays up long enough to be read from the couch
FAILED_CLOSE_AFTER = 5 * 60


def close_delay(text):
    good = text.startswith(("Updates installed", "Everything is already up to date", "HTPC Suite updated"))
    return CLOSE_AFTER if good else FAILED_CLOSE_AFTER


# Reads the controllers through XInput, so the window can be closed from the couch with no keyboard
class PadButtons:
    def __init__(self):
        self.buttons = {}
        try:
            import ctypes

            self.xinput = ctypes.windll.xinput1_4
            self.state = (ctypes.c_byte * 16)()
        except (AttributeError, OSError):
            self.xinput = None
            return
        self.pressed()

    def read(self, n):
        if self.xinput.XInputGetState(n, self.state) != 0:
            return None
        return int.from_bytes(bytes(self.state[4:6]), "little")

    # True when a button went down since the last look. A pad seen for the first time only sets its starting state
    def pressed(self):
        if not self.xinput:
            return False
        hit = False
        for n in range(4):
            now = self.read(n)
            if now is None:
                self.buttons.pop(n, None)
                continue
            hit = hit or (n in self.buttons and bool(now & ~self.buttons[n]))
            self.buttons[n] = now
        return hit


def write_log(text):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")
    except OSError:
        pass


# The last line the update printed that says how it went, for the big line at the end
def summary(code, lines, result=None):
    problems = [l for l in lines if l.startswith("Couldn't")]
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
    cmd = [sys.executable, str(HERE / "htpc_suite.py"), "--update-all"]
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", **NO_WINDOW
    )
    lines = []
    for line in proc.stdout:
        line = line.rstrip()
        if line:
            lines.append(line)
            out.put(("line", line))
    code = proc.wait()
    result = None
    if any(INSTALLING in l for l in lines):
        result = follow_installer(out)
    out.put(("done", summary(code, lines, result)))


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

    write_log("started from Steam")
    root = tk.Tk()
    root.title("Update HTPC Suite")
    root.configure(bg="#101418")
    # Not kept on top and never given the focus again, so Alt+Tab and other windows work the whole time
    root.attributes("-fullscreen", True)
    tk.Label(root, text="Updating HTPC Suite", fg="#ffb74d", bg="#101418", font=("Segoe UI", 34, "bold")).pack(pady=(80, 10))
    status = tk.Label(root, text="Checking for updates...", fg="white", bg="#101418", font=("Segoe UI", 22))
    status.pack(pady=(0, 30))
    footer = tk.Frame(root, bg="#101418")
    footer.pack(side="bottom", fill="x", pady=(0, 40))
    hint = tk.Label(footer, text="Esc or Alt+Tab to use the PC. The update keeps running.", fg="#c8d0d8", bg="#101418", font=("Segoe UI", 18))
    hint.pack()
    body = tk.Text(root, bg="#101418", fg="#c8d0d8", font=("Consolas", 16), relief="flat", highlightthickness=0, wrap="word")
    body.pack(fill="both", expand=True, padx=120, pady=(0, 30))
    out = queue.Queue()
    threading.Thread(target=lambda: guard(run_update, out), daemon=True).start()
    closing = {"at": None}
    pads = PadButtons()

    def close(_event=None):
        root.destroy()

    # Closing the window mid update would stop the update, so until it is done this only gets the window out of the way
    def leave(_event=None):
        if closing["at"]:
            close()
        else:
            root.iconify()

    root.protocol("WM_DELETE_WINDOW", leave)
    root.bind("<Escape>", leave)

    def pump():
        while not out.empty():
            kind, text = out.get()
            write_log(text)
            if kind == "line":
                body.insert("end", text + "\n")
                body.see("end")
                status.config(text=text[:90])
            else:
                delay = close_delay(text)
                status.config(text=text, fg="#9ccc65" if delay == CLOSE_AFTER else "#ffb74d")
                closing["at"] = time.monotonic() + delay
                # Not every key, since Alt+Tab to another window must not close this one
                root.bind("<Return>", close)
                root.bind("<space>", close)
                tk.Button(footer, text="Close", command=close, font=("Segoe UI", 18), padx=30).pack(pady=(14, 0))
        if closing["at"]:
            left = int(closing["at"] - time.monotonic())
            if left <= 0:
                return close()
            hint.config(text=f"Press any controller button, Enter or Esc to close. Closes by itself in {left}s.")
            root.title(f"Update HTPC Suite (closes in {left}s)")
            # Only while this window is in use, so a button pressed in another program doesn't close it
            if pads.pressed() and root.focus_displayof() is not None:
                return close()
        root.after(200, pump)

    root.after(200, pump)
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
