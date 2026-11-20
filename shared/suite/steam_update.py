# What the "Update HTPC Suite" shortcut in Steam runs, so updates install from the couch with no mouse or desktop.
# It runs the tray's one click update (htpc_suite.py --update-all) full screen, and follows the suite's own installer,
# which runs on after it and restarts the tray. Without --confirmed, an update that would change a program installed
# before HTPC Suite is skipped with a note, since its confirmation needs the desktop. It closes by itself when done.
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
    root.attributes("-fullscreen", True)
    root.attributes("-topmost", True)
    tk.Label(root, text="Updating HTPC Suite", fg="#ffb74d", bg="#101418", font=("Segoe UI", 34, "bold")).pack(pady=(80, 10))
    status = tk.Label(root, text="Checking for updates...", fg="white", bg="#101418", font=("Segoe UI", 22))
    status.pack(pady=(0, 30))
    body = tk.Text(root, bg="#101418", fg="#c8d0d8", font=("Consolas", 16), relief="flat", highlightthickness=0, wrap="word")
    body.pack(fill="both", expand=True, padx=120, pady=(0, 80))
    out = queue.Queue()
    threading.Thread(target=lambda: guard(run_update, out), daemon=True).start()
    closing = {"at": None}

    def close(_event=None):
        root.destroy()

    def pump():
        while not out.empty():
            kind, text = out.get()
            write_log(text)
            if kind == "line":
                body.insert("end", text + "\n")
                body.see("end")
                status.config(text=text[:90])
            else:
                good = text.startswith(("Updates installed", "Everything is already up to date"))
                status.config(text=text, fg="#9ccc65" if good else "#ffb74d")
                closing["at"] = time.monotonic() + CLOSE_AFTER
                for key in ("<Key>", "<Button>"):
                    root.bind(key, close)
        if closing["at"]:
            left = int(closing["at"] - time.monotonic())
            if left <= 0:
                return close()
            root.title(f"Update HTPC Suite (closes in {left}s)")
        root.after(200, pump)

    root.after(200, pump)
    root.after(500, root.focus_force)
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
