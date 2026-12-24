# Walks HTPC Settings and the tray dialogs off screen with a fake controller and saves a screenshot of each stop for the gui-qa agent
# It runs against a copy of the suite settings in a throwaway home so nothing real changes and nothing shows on screen
#   gui_walk.py OUT                    the scripted walk of every page and dialog at both looks
#   gui_walk.py serve OUT [LOOK]       keeps it open for live control until stop, or 10 minutes without a command
#   gui_walk.py send OUT COMMAND       press up, down, left, right, a, b, lb or rb, open a dialog, name a goal, look or stop
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SUITE = Path(__file__).resolve().parent.parent / "shared/suite"
LOOKS = {"default": {}, "largest-contrast": {"text_size": "Largest", "contrast": True}, "tray": {}}
MOST_STOPS = 60
LIVE_STEPS = 150
IDLE_MS = 10 * 60 * 1000
PRESS_NAMES = {"up": "up", "down": "down", "left": "left", "right": "right", "a": "select", "b": "back", "lb": "previous", "rb": "next"}
LONG = "The Legend of Zelda Ocarina of Time Master Quest with a very long name (USA) (Rev 2)"
GAMES = [("Pikmin 3", True), ("Super Mario World", False), (LONG, True)] + [(f"Sample game {n}", n % 2 == 0) for n in range(57)]
CONFLICTS = {
    "dolphin/GC/Super Smash Bros. Melee/GALE01.gci": {"here_time": 1797500000, "shared_time": 1797600000},
    "cemu/mlc01/usr/save/00050000/1012bd00/user/80000001/" + LONG + ".dat": {"here_time": 1797400000, "shared_time": 1797300000},
    "pcsx2/memcards/SSX Tricky.ps2": {"here_time": 1797000000, "shared_time": 1797100000},
}
# Real volume so effort that grows with the list shows up
CONFLICTS.update({f"retroarch/saves/Sample game {n}.srm": {"here_time": 1797000000 + n * 3600, "shared_time": 1797050000} for n in range(9)})


# Sample data for the dialogs, so they never read Steam or the game share
def stubbed(gui):
    import rom_stream
    import save_sync
    import sync_notices

    save_sync.status = lambda: {
        "on": True,
        "account": "1",
        "account_name": "Sample player",
        "pending": False,
        "last_sync": None,
        "conflicts": CONFLICTS,
    }
    played = [(f"N64 ROMs/{title}.z64", n * 37, title, None) for n, (title, _) in enumerate(GAMES)]
    rom_stream.steam_games_played = lambda: played
    gui.KeepGames.measure = lambda self, missing: [self.sized.emit(rel, 700 << 20) for rel in missing]
    gui.KeepGames.load_art = lambda self, files: None
    sync_notices.is_on = lambda: True
    # Notices go to the real desktop's notification service, so the walk sends none
    sync_notices.Notifier.show = lambda self, n: None
    unsynced = [
        (title, "2 save files not sent" if n % 3 else "A newer save from another PC may be missing", "Save changed", 1797500000 + n * 600)
        for n, (title, _) in enumerate(GAMES[:12])
    ]
    sync_notices.details = lambda: (unsynced, {"time": 1797600000, "offline": True})


def dialogs(gui, parent):
    apps = [(n, title, ("gaming", "watching", "idle", "steam")[n % 4]) for n, (title, _) in enumerate(GAMES)]
    phone = [(f"{title}.nds", title) for title, _ in GAMES]
    links = [f"/home/sample/Emulation/roms/n64/{title}.z64" for title, _ in GAMES]
    return {
        "keep-games": lambda: gui.KeepGames(parent),
        "save-conflicts": lambda: gui.SaveConflicts(parent),
        "add-games": lambda: gui.AddGames(parent, GAMES),
        "deleted-games": lambda: gui.DeletedGames(parent, [title for title, _ in GAMES]),
        "remove-games": lambda: gui.RemoveGames(parent, links),
        "power-apps": lambda: gui.PowerApps(parent, apps, {"1": "watching"}),
        "phone-games": lambda: gui.PhoneGames(parent, phone, {"Pikmin 3.nds": "both"}, False, frozenset()),
        "suite-paths": lambda: gui.SuitePaths(parent),
        "whats-new": lambda: gui.Changelog(parent),
        "sync-log": lambda: gui.SyncLog(parent),
        "sync-status": lambda: filled(gui.SyncStatus(parent)),
    }


def filled(dialog):
    dialog.fill()
    return dialog


# Presses go through a fake pad that the real poll reads, so a dialog that holds the poll leaves them unread as on a real pad
class Pad:
    buttons = {}

    def __init__(self):
        self.queue = []

    def newly(self):
        return self.queue.pop(0) if self.queue else 0


def walk(out, look, live=False):
    (out / "screen.json").write_text(
        json.dumps({"screens": [{"name": "TV", "x": 0, "y": 0, "width": 1920, "height": 1080, "logicalDpiX": 96, "logicalDpiY": 96}]})
    )
    os.environ["QT_QPA_PLATFORM"] = f"offscreen:configfile={out / 'screen.json'}"
    sys.path.insert(0, str(SUITE))
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QAbstractItemView, QApplication, QComboBox, QPushButton

    import settings_tv as tv
    import suite_gui as gui

    tv.write_json(tv.PREFS, dict(LOOKS[look], sounds=False, reduce_motion=True))
    app = QApplication([])
    stubbed(gui)
    shell = tv.Shell(tv.SuiteParts(), tv.Look(app))
    pad = Pad()
    nav = tv.Navigator(shell, pad)
    bits = {action: bit for bit, action in nav.BUTTONS}
    shell.showFullScreen()
    shots = []

    def shoot(name):
        focus = app.focusWidget()
        window = QApplication.activePopupWidget() or QApplication.activeModalWidget() or QApplication.activeWindow() or shell
        path = out / f"{look}-{len(shots):03}-{name}.png"
        window.grab().save(str(path))
        shots.append(
            {
                "file": path.name,
                "focus": type(focus).__name__ if focus else None,
                "text": (focus.text() if hasattr(focus, "text") else "")[:60],
                "pad_read": not pad.queue,
            }
        )

    # Each yield gives the poll a turn, so steps run from a timer and an open dialog's own loop can't stall the walk
    def press(action):
        pad.queue.append(bits[action])
        yield
        yield

    # Down through every control until the focus stops moving, opening each list with A and closing it with B
    def stops(name, inside):
        seen = set()
        for _ in range(MOST_STOPS):
            focus = app.focusWidget()
            # A list keeps the focus while its selection moves, so the row counts as a stop too
            spot = (focus, focus.currentIndex().row() if isinstance(focus, QAbstractItemView) else None)
            if spot in seen or not inside():
                return
            seen.add(spot)
            if isinstance(focus, QComboBox):
                yield from press("select")
                shoot(f"{name}-list")
                yield from press("back")
            yield from press("down")
            shoot(f"{name}-stop")

    def pages():
        for index, tab in enumerate(shell.tabs):
            name = tab.text().lower().replace(" ", "-")
            shell.enter_page(index)
            yield
            shoot(f"{name}-top")
            yield from stops(name, lambda: not shell.in_sidebar(app.focusWidget()))

    # Each dialog opens from A on a button in HTPC Settings, the way its own button runs it
    def tray():
        for name, make in dialogs(gui, shell).items():
            opener = QPushButton(f"Open {name}", shell.pages.currentWidget())
            opener.clicked.connect(lambda _=False, make=make: make().exec())
            opener.show()
            # The offscreen platform has no window manager to give the window back its focus after a dialog
            shell.activateWindow()
            opener.setFocus()
            yield from press("select")
            dialog = QApplication.activeModalWidget()
            shoot(f"{name}-open")
            if dialog is None:
                shots[-1]["problem"] = "A did not open the dialog"
            else:
                yield from stops(name, lambda dialog=dialog: QApplication.activeModalWidget() is dialog)
                yield from press("back")
                closed = QApplication.activeModalWidget() is not dialog
                shots.append({"dialog": name, "pad_reached_it": not pad.queue, "closed_by_b": closed})
                pad.queue.clear()
                if not closed:
                    dialog.reject()
                    yield
            opener.deleteLater()

    def steps():
        yield
        yield from tray() if look == "tray" else pages()
        nav.timer.stop()
        (out / f"{look}.json").write_text(json.dumps(shots, indent=1))
        app.exit()

    if live:
        serve(out, look, app, shell, gui, pad, bits, shoot, shots)
        return
    walker = steps()
    ticker = QTimer()
    ticker.timeout.connect(lambda: next(walker, None))
    ticker.start(150)
    app.exec()


# The dialog that holds the focus, modal or not
def open_dialog():
    from PySide6.QtWidgets import QApplication, QDialog

    window = QApplication.activeWindow()
    return QApplication.activeModalWidget() or (window if isinstance(window, QDialog) else None)


# Live control: each command is one line on a local socket, answered with what is on screen after the poll has read it
def serve(out, look, app, shell, gui, pad, bits, shoot, shots):
    from PySide6.QtCore import QTimer
    from PySide6.QtNetwork import QLocalServer
    from PySide6.QtWidgets import QAbstractButton, QAbstractItemView, QApplication, QComboBox, QDialogButtonBox, QPushButton

    makers = dialogs(gui, shell)
    tabs = {tab.text(): shell.pages.widget(index) for index, tab in enumerate(shell.tabs)}
    safe_page = tabs.get("Accessibility")
    state = {"steps": 0, "dialog": None, "goal": None, "goals": {}}

    def inside_safe(widget):
        return widget is not None and (open_dialog() is not None or (safe_page is not None and safe_page.isAncestorOf(widget)))

    # A only reaches controls that change nothing outside the throwaway copy, whatever the agent asks
    def blocked(focus):
        popup = QApplication.activePopupWidget()
        if popup is not None:
            combo = popup
            while combo is not None and not isinstance(combo, QComboBox):
                combo = combo.parentWidget()
            return None if inside_safe(combo) else "choosing from this list could change a real setting, so only opening it is allowed"
        if focus in shell.tabs or isinstance(focus, QComboBox):
            return None
        dialog = open_dialog()
        if dialog is not None and dialog.isAncestorOf(focus):
            if isinstance(focus, QAbstractItemView):
                return None
            box = focus.parentWidget()
            if isinstance(box, QDialogButtonBox) and box.buttonRole(focus) == QDialogButtonBox.ButtonRole.RejectRole:
                return None
            if isinstance(focus, QAbstractButton) and focus.text() in ("Select all", "Clear all"):
                return None
            return "this dialog button would act on real files or settings, so only Cancel, Close and lists are allowed"
        if inside_safe(focus):
            return None
        return "this control changes the suite or the PC, so A is blocked on it"

    def report(extra):
        shoot(f"live-{state['steps']:03}")
        focus = app.focusWidget()
        dialog = open_dialog()
        if dialog is None:
            state["dialog"] = None
        shot = shots[-1]
        return dict(
            shot,
            file=str(out / shot["file"]),
            page=shell.tabs[shell.pages.currentIndex()].text(),
            dialog=state["dialog"] if dialog is not None else None,
            window=(dialog or shell).windowTitle(),
            footer=(focus.toolTip() if focus is not None else "")[:200],
            steps_left=LIVE_STEPS - state["steps"],
            goal=state["goal"],
            goal_presses=state["goals"].get(state["goal"], 0),
            **extra,
        )

    def handle(words, answer):
        command = words[0] if words else ""
        if command == "stop":
            answer({"stopped": True})
            QTimer.singleShot(100, app.exit)
            return
        if command == "look":
            answer(report({}))
            return
        if command == "goal":
            state["goal"] = " ".join(words[1:]) or None
            if state["goal"]:
                state["goals"].setdefault(state["goal"], 0)
            answer({"goal": state["goal"], "goals": state["goals"]})
            return
        if state["steps"] >= LIVE_STEPS:
            answer({"error": f"the {LIVE_STEPS} step limit is used up, send stop"})
            return
        if command == "open":
            name = words[1] if len(words) > 1 else ""
            if name not in makers:
                answer({"error": f"unknown dialog, choose from {', '.join(makers)}"})
                return
            if open_dialog() is not None:
                answer({"error": "close the open dialog with b first"})
                return
            opener = QPushButton(f"Open {name}", shell.pages.currentWidget())

            # The opener goes once its dialog closes, and the window takes the focus back as a window manager would give it
            def run(_=False, make=makers[name], opener=opener):
                make().exec()
                opener.deleteLater()
                shell.activateWindow()
                shell.current_tab().setFocus()

            opener.clicked.connect(run)
            opener.show()
            shell.activateWindow()
            opener.setFocus()
            state["dialog"] = name
            action = "select"
        elif command in PRESS_NAMES:
            action = PRESS_NAMES[command]
            reason = blocked(app.focusWidget()) if action == "select" else None
            if reason:
                answer(report({"blocked": reason}))
                return
        else:
            answer({"error": f"unknown command, use {', '.join(PRESS_NAMES)}, open NAME, goal NAME, look or stop"})
            return
        state["steps"] += 1
        if state["goal"]:
            state["goals"][state["goal"]] += 1
        pad.queue.append(bits[action])
        # Two polls read the press, and the answer waits on a timer so a dialog's own loop can't hold it
        QTimer.singleShot(350, lambda: answer(report({})))

    server = QLocalServer()
    name = f"htpc-gui-walk-{os.getpid()}"
    QLocalServer.removeServer(name)
    server.listen(name)
    (out / "drive.name").write_text(name)
    idle = QTimer()
    idle.setSingleShot(True)
    idle.timeout.connect(app.exit)
    idle.start(IDLE_MS)

    def connected():
        sock = server.nextPendingConnection()

        def readable():
            if not sock.canReadLine():
                return
            idle.start(IDLE_MS)
            words = bytes(sock.readLine()).decode().split()

            def answer(reply):
                sock.write((json.dumps(reply) + "\n").encode())
                sock.flush()

            handle(words, answer)

        sock.readyRead.connect(readable)

    server.newConnection.connect(connected)
    app.exec()
    (out / "drive.name").unlink(missing_ok=True)
    (out / "live.json").write_text(json.dumps({"goals": state["goals"], "shots": shots}, indent=1))


def send(out, words):
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtNetwork import QLocalSocket

    QCoreApplication.instance() or QCoreApplication([])
    where = out / "drive.name"
    if not where.exists():
        sys.exit("No live session runs for that folder. Start one with serve first")
    sock = QLocalSocket()
    sock.connectToServer(where.read_text())
    if not sock.waitForConnected(5000):
        sys.exit("The live session did not answer")
    sock.write((" ".join(words) + "\n").encode())
    sock.flush()
    reply = b""
    while not reply.endswith(b"\n") and sock.waitForReadyRead(15000):
        reply += bytes(sock.readAll())
    print(reply.decode().strip() or '{"error": "no answer within 15 s, the window may be stuck"}')


# A throwaway home with a copy of the suite settings, so a walk never changes the real ones
def make_home():
    real = Path.home()
    home = Path(tempfile.mkdtemp(prefix="gui-walk-home-"))
    shutil.copytree(real / ".config/htpc-suite", home / ".config/htpc-suite")
    share = home / ".local/share/htpc-suite"
    share.mkdir(parents=True)
    for f in [*(real / ".local/share/htpc-suite").glob("*.json"), *(real / ".local/share/htpc-suite").glob("*.log")]:
        shutil.copy2(f, share)
    return home


def main():
    args = sys.argv[1:]
    if args[:1] == ["send"]:
        send(Path(args[1]), args[2:])
        return
    if args[:1] == ["serve"]:
        out = Path(args[1])
        out.mkdir(parents=True, exist_ok=True)
        home = make_home()
        try:
            subprocess.run(
                [sys.executable, __file__, str(out), "live-" + (args[2] if len(args) > 2 else "default")], env=dict(os.environ, HOME=str(home))
            )
        finally:
            shutil.rmtree(home)
        return
    out = Path(args[0] if args else tempfile.mkdtemp(prefix="gui-walk-"))
    out.mkdir(parents=True, exist_ok=True)
    if len(args) > 1:
        live = args[1].startswith("live-")
        walk(out, args[1].removeprefix("live-"), live)
        return
    homes, runs = [], []
    for look in LOOKS:
        home = make_home()
        homes.append(home)
        runs.append(subprocess.Popen([sys.executable, __file__, str(out), look], env=dict(os.environ, HOME=str(home))))
    try:
        failed = [run.args[-1] for run in runs if run.wait(timeout=300)]
    finally:
        for run in runs:
            run.kill()
        for home in homes:
            shutil.rmtree(home)
    if failed:
        sys.exit(f"The walk failed for {', '.join(failed)}")
    print(out)


if __name__ == "__main__":
    main()
