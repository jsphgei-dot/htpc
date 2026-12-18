# Walks HTPC Settings and the tray dialogs off screen with a fake controller and saves a screenshot of each stop for the gui-qa agent
# It runs against a copy of the suite settings in a throwaway home so nothing real changes and nothing shows on screen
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
LONG = "The Legend of Zelda Ocarina of Time Master Quest with a very long name (USA) (Rev 2)"
GAMES = [("Pikmin 3", True), ("Super Mario World", False), (LONG, True)] + [(f"Sample game {n}", n % 2 == 0) for n in range(20)]
CONFLICTS = {
    "dolphin/GC/Super Smash Bros. Melee/GALE01.gci": {"here_time": 1797500000, "shared_time": 1797600000},
    "cemu/mlc01/usr/save/00050000/1012bd00/user/80000001/" + LONG + ".dat": {"here_time": 1797400000, "shared_time": 1797300000},
    "pcsx2/memcards/SSX Tricky.ps2": {"here_time": 1797000000, "shared_time": 1797100000},
}


# Sample data for the dialogs, so they never read Steam or the game share
def stubbed(gui):
    import rom_stream
    import save_sync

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


def dialogs(gui, parent):
    apps = [(n, title, ("gaming", "watching", "idle", "steam")[n % 4]) for n, (title, _) in enumerate(GAMES)]
    phone = [(f"{title}.nds", title) for title, _ in GAMES]
    links = [f"/home/sample/Emulation/roms/n64/{title}.z64" for title, _ in GAMES]
    return {
        "keep-games": lambda: gui.KeepGames(parent),
        "save-conflicts": lambda: gui.SaveConflicts(parent),
        "add-games": lambda: gui.AddGames(parent, GAMES, {"Super Mario World"}),
        "remove-games": lambda: gui.RemoveGames(parent, links),
        "power-apps": lambda: gui.PowerApps(parent, apps, {"1": "watching"}),
        "phone-games": lambda: gui.PhoneGames(parent, phone, {"Pikmin 3.nds": "both"}, False, frozenset()),
        "suite-paths": lambda: gui.SuitePaths(parent),
        "whats-new": lambda: gui.Changelog(parent),
        "sync-log": lambda: gui.SyncLog(parent),
    }


# Presses go through a fake pad that the real poll reads, so a dialog that holds the poll leaves them unread as on a real pad
class Pad:
    buttons = {}

    def __init__(self):
        self.queue = []

    def newly(self):
        return self.queue.pop(0) if self.queue else 0


def walk(out, look):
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

    walker = steps()
    ticker = QTimer()
    ticker.timeout.connect(lambda: next(walker, None))
    ticker.start(150)
    app.exec()


def main():
    out = Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="gui-walk-"))
    out.mkdir(parents=True, exist_ok=True)
    if len(sys.argv) > 2:
        walk(out, sys.argv[2])
        return
    real = Path.home()
    homes, runs = [], []
    for look in LOOKS:
        home = Path(tempfile.mkdtemp(prefix="gui-walk-home-"))
        homes.append(home)
        shutil.copytree(real / ".config/htpc-suite", home / ".config/htpc-suite")
        share = home / ".local/share/htpc-suite"
        share.mkdir(parents=True)
        for f in [*(real / ".local/share/htpc-suite").glob("*.json"), *(real / ".local/share/htpc-suite").glob("*.log")]:
            shutil.copy2(f, share)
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
