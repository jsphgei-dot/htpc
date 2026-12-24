# Tray icon and window for the htpc suite that run the htpc-suite command for every change
import functools
import html
import json
import os
import signal
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QLockFile, QObject, QPoint, QProcess, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QDesktopServices, QFont, QIcon, QImage, QKeySequence, QPainter, QPen, QPixmap, QPolygon, QShortcut
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStyle,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

import rom_links
import rom_stream
import save_sync
import steam_input_check
import suite_core as core
import sync_notices
from htpc_suite import APP_NAME, INSTANCE_KEY

CLI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "htpc_suite.py")
STEAM_GAMES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "steam_games.py")
SAVE_SYNC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "save_sync.py")
ROM_LINKS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rom_links.py")
GAME_LIST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "game_list.py")
# Saves a game left while the share was away go up on the next background sync
SAVE_SYNC_MS = 15 * 60 * 1000
PENDING_CHECK_MS = 60000
# The cache size shown beside Clear cache follows the cache service's status file, which it rewrites every two seconds
CACHE_CHECK_MS = 2000
CACHE_FRESH = 15
# The first update check waits for the network after login, then one runs every few hours
FIRST_UPDATE_CHECK_MS = 2 * 60 * 1000
UPDATE_CHECK_MS = 6 * 60 * 60 * 1000
# pythonw has no console, so the work the window starts never opens a window of its own
_PYTHONW = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
PYTHON = _PYTHONW if core.WINDOWS and os.path.exists(_PYTHONW) else sys.executable
# Without its own id Windows files the window under pythonw.exe, which the taskbar shows as Python's IDLE
APP_ID = "HTPC.Suite"
# The Windows installer saves the game controller icon of the Start menu shortcut here in a few sizes
ICONS = core.SHARE / "icons"
STATUS_LINES = 4
# Hint lines stay about as wide as the main window
TIP_CHARS = 70
# Background services of parts that restart straight away, while the game cache waits for no game to be open
SERVICES = ("l3r3-quit.service", "htpc-motion.service", "ds-phone-screen.service")
# How often the tray looks for a game handing off its save sync and for Steam Input issues, and how long a banner shows
GAME_CHECK_MS = 2000
# How often the sync notices look at save sync and the game downloads
NOTICE_CHECK_MS = 2000
BANNER_MS = 30000
XINPUT_X = 0x4000
# A B X and Y in the XInput button mask
XINPUT_ABXY = 0xF000
# Holding A B X and Y this long hides the pairing code or brings it back
PAIR_HOLD_SECONDS = 4
# How often the pairing code looks for controllers that connected during the game
PAD_REFRESH_MS = 3000


# Reads the controllers directly since the banner never has the focus, through evdev on Linux and XInput on Windows
class PadPresses:
    def __init__(self):
        self.devices, self.buttons = [], {}
        self.xinput = self.evdev = self.paths = None
        if core.WINDOWS:
            import ctypes

            try:
                self.xinput = ctypes.windll.xinput1_4
            except OSError:
                return
            self.state = (ctypes.c_ubyte * 16)()
        else:
            try:
                import evdev
            except ImportError:
                return
            self.evdev = evdev
        self.refresh()

    # Finds controllers connected since the last look
    def refresh(self):
        if self.xinput:
            self.buttons.update({n: b for n in range(4) if n not in self.buttons and (b := self.read_slot(n)) is not None})
        if not self.evdev or (paths := self.evdev.list_devices()) == self.paths:
            return
        self.close()
        self.paths = paths
        for path in paths:
            try:
                dev = self.evdev.InputDevice(path)
            except OSError:
                continue
            if self.evdev.ecodes.BTN_SOUTH in dev.capabilities().get(self.evdev.ecodes.EV_KEY, []):
                self.devices.append(dev)
            else:
                dev.close()

    # One that comes back can have the same path, so the next refresh opens them all again
    def lost(self, dev):
        self.devices.remove(dev)
        self.paths = None

    def found(self):
        return bool(self.devices or self.buttons)

    def read_slot(self, n):
        if self.xinput.XInputGetState(n, self.state) != 0:
            return None
        return int.from_bytes(bytes(self.state[4:6]), "little")

    # True when a button or D-pad direction went down since the last look, noting whether one of them was X
    def pressed(self):
        self.x_pressed = False
        if core.WINDOWS:
            hit = False
            for n, before in list(self.buttons.items()):
                now = self.read_slot(n)
                down = (now or 0) & ~before
                hit = hit or bool(down)
                self.x_pressed = self.x_pressed or bool(down & XINPUT_X)
                self.buttons[n] = before if now is None else now
            return hit
        ecodes, hit = self.evdev.ecodes, False
        for dev in list(self.devices):
            try:
                for e in dev.read():
                    key = e.type == ecodes.EV_KEY and e.value == 1
                    hat = e.type == ecodes.EV_ABS and e.code in (ecodes.ABS_HAT0X, ecodes.ABS_HAT0Y) and e.value != 0
                    hit = hit or key or hat
                    self.x_pressed = self.x_pressed or (key and e.code == getattr(ecodes, "BTN_X", 307))
            except BlockingIOError:
                pass
            except OSError:
                self.lost(dev)
        return hit

    # True while one controller holds A B X and Y together
    def abxy_held(self):
        if core.WINDOWS:
            return any((self.read_slot(n) or 0) & XINPUT_ABXY == XINPUT_ABXY for n in self.buttons)
        ecodes = self.evdev.ecodes
        abxy = {ecodes.BTN_SOUTH, ecodes.BTN_EAST, ecodes.BTN_NORTH, ecodes.BTN_WEST}
        for dev in list(self.devices):
            try:
                if abxy <= set(dev.active_keys()):
                    return True
            except OSError:
                self.lost(dev)
        return False

    def close(self):
        for dev in self.devices:
            dev.close()
        self.devices = []


# A Steam Input issue shown over the game. It never takes the focus, so the game keeps the controller. It goes after
# BANNER_MS, when the game it's about closes, on a controller press or on a click
class Banner(QWidget):
    def __init__(self, event):
        flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus
        # An X11 window the window manager leaves alone sits above a fullscreen game and never takes its focus
        super().__init__(None, flags if core.WINDOWS else flags | Qt.WindowType.X11BypassWindowManagerHint)
        self.session = event.get("session")
        self.link = event.get("remove_link")
        self.play_anyway = event.get("play_anyway")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setStyleSheet(
            "QWidget { background: #2b1a00; color: white; } QLabel#title { color: #ffb74d; font-weight: bold; } QLabel#hint { color: #bdbdbd; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 14, 20, 14)
        title = QLabel(event.get("title", "Steam Input issue"))
        title.setObjectName("title")
        title.setFont(QFont(title.font().family(), 14, QFont.Weight.Bold))
        layout.addWidget(title)
        lines = [event.get("detail", "")] + [f"{n}. {s}" for n, s in enumerate(event.get("steps", []), 1)]
        text = QLabel("\n".join(lines))
        text.setWordWrap(True)
        text.setFont(QFont(text.font().family(), 11))
        layout.addWidget(text)
        self.pads = PadPresses()
        if self.link:
            choices = QHBoxLayout()
            keep = QPushButton("Keep link")
            keep.clicked.connect(self.close)
            remove = QPushButton("Remove link")
            remove.setObjectName("remove-link")
            remove.clicked.connect(self.remove_link)
            for button in (keep, remove):
                button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                choices.addWidget(button)
            layout.addLayout(choices)
            wording = "Press X to remove the link, or any other button to keep it" if self.pads.found() else "Select an option"
        elif self.play_anyway:
            anyway = QPushButton("Play anyway")
            anyway.setObjectName("play-anyway")
            anyway.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            anyway.clicked.connect(self.allow_play)
            layout.addWidget(anyway)
            wording = "Press X to play anyway, or any other button to close" if self.pads.found() else "Select Play anyway, or here to close"
        else:
            wording = "Press any button to continue" if self.pads.found() else "Select to close"
        hint = QLabel(wording)
        hint.setObjectName("hint")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setFont(QFont(hint.font().family(), 10))
        layout.addWidget(hint)
        if self.pads.found():
            poll = QTimer(self)
            poll.timeout.connect(self.poll_pads)
            poll.start(100)
        screen = QApplication.primaryScreen().availableGeometry()
        self.setFixedWidth(min(900, screen.width() - 40))
        self.adjustSize()
        self.move(screen.x() + (screen.width() - self.width()) // 2, screen.y() + 30)
        QTimer.singleShot(BANNER_MS, self.close)

    def poll_pads(self):
        if not self.pads.pressed():
            return
        if self.link and self.pads.x_pressed:
            self.remove_link()
        elif self.play_anyway and self.pads.x_pressed:
            self.allow_play()
        else:
            self.close()

    def allow_play(self):
        save_sync.allow_play()
        self.close()

    # Runs apart from the banner, which closes at once. It checks again that the game is gone and backs it up first
    def remove_link(self):
        QProcess.startDetached(PYTHON, ["-u", ROM_LINKS, "--remove", self.link])
        self.close()

    def mousePressEvent(self, _event):
        self.close()

    def closeEvent(self, event):
        self.pads.close()
        super().closeEvent(event)


# A ring that fills clockwise as a held button combo nears its goal
class HoldMeter(QWidget):
    def __init__(self, parent=None):
        flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus
        super().__init__(parent, Qt.WindowType.Widget if parent else flags | Qt.WindowType.X11BypassWindowManagerHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFixedSize(36, 36)
        self.progress = 0.0

    def set_progress(self, progress):
        if progress != self.progress:
            self.progress = progress
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#102030"))
        ring = self.rect().adjusted(5, 5, -5, -5)
        painter.setPen(QPen(QColor("#90a4ae"), 4))
        painter.drawEllipse(ring)
        if self.progress > 0:
            painter.setPen(QPen(QColor("#ffc107"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(ring, 90 * 16, -round(self.progress * 360 * 16))


# The pairing QR code shown on the TV when a DS or 3DS game starts streaming its bottom screen. Like the banner it
# never takes the focus. Scanning it with the phone's camera opens Moonlight HTPC, which pairs with the code's one time
# PIN, which Sunshine answers itself. Any other Moonlight pairs with the PIN it shows typed in the box, which is the one
# place the window takes the focus. It hides once a phone connects, after PAIR_CODE_WAIT, or with its close button
# Holding A B X and Y for PAIR_HOLD_SECONDS also hides it, and brings it back at any time until the game closes, which
# ends this process. A code that ended comes back with a new PIN
class PairCode(QWidget):
    status = Signal(str)

    def __init__(self):
        flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus
        super().__init__(None, flags | Qt.WindowType.X11BypassWindowManagerHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setStyleSheet(
            "QWidget { background: #102030; color: white; } QLabel#title { color: #81d4fa; } QLabel#hint { color: #bdbdbd; }"
            " QLineEdit, QPushButton:!flat { border: 2px solid #90a4ae; border-radius: 4px; padding: 4px 8px; }"
            " QLineEdit:focus, QPushButton:!flat:focus { border-color: #81d4fa; }"
        )
        self.active = False
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        title = QLabel("Phone bottom screen")
        title.setObjectName("title")
        title.setFont(QFont(title.font().family(), 14, QFont.Weight.Bold))
        top.addWidget(title, 1)
        self.close_button = QPushButton("\u2715")
        self.close_button.setAccessibleName("Close")
        self.close_button.setToolTip("Close")
        self.close_button.setFlat(True)
        self.close_button.clicked.connect(self.end_code)
        top.addWidget(self.close_button)
        layout.addLayout(top)
        self.code = QLabel()
        self.code.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.code)
        text = QLabel(
            "New phone: scan this with its camera to pair Moonlight HTPC,\nor to install it first.\nPaired already: open Moonlight HTPC and choose Desktop.\n"
            f"Other Moonlight: add {core.local_address() or 'this PC'}, select it, and enter the PIN it shows here."
        )
        text.setFont(QFont(text.font().family(), 11))
        layout.addWidget(text)
        entry = QHBoxLayout()
        self.pin_box = QLineEdit()
        self.pin_box.setPlaceholderText("PIN from Moonlight")
        self.pin_box.setAccessibleName("PIN from Moonlight")
        self.pin_box.setMaxLength(4)
        self.pin_box.setInputMethodHints(Qt.InputMethodHint.ImhDigitsOnly)
        self.pin_box.installEventFilter(self)
        self.pin_box.returnPressed.connect(self.send_pin)
        entry.addWidget(self.pin_box, 1)
        self.pair_button = QPushButton("Pair")
        self.pair_button.clicked.connect(self.send_pin)
        entry.addWidget(self.pair_button)
        layout.addLayout(entry)
        self.hold = QLabel(f"Hold A, B, X and Y for {PAIR_HOLD_SECONDS} seconds to hide this. Hold them again during the game to bring it back.")
        self.hold.setObjectName("hint")
        self.hold.setFont(QFont(self.hold.font().family(), 10))
        layout.addWidget(self.hold)
        self.hint = QLabel()
        self.hint.setObjectName("hint")
        self.hint.setWordWrap(True)
        self.hint.setFont(QFont(self.hint.font().family(), 10))
        layout.addWidget(self.hint)
        self.status.connect(self.hint.setText)
        self.pads = PadPresses()
        self.meter = HoldMeter(self)
        self.corner = HoldMeter()
        self.hold_start = None
        self.hold_done = False
        self.log = core.SUNSHINE_CONFIG / "sunshine.log"
        self.log_from = 0
        self.watch = QTimer(self)
        self.watch.timeout.connect(self.check_connected)
        self.expire = QTimer(self)
        self.expire.setSingleShot(True)
        self.expire.timeout.connect(self.end_code)
        self.new_code()
        self.place()
        for act, every in ((self.poll_hold, 50), (self.pads.refresh, PAD_REFRESH_MS)):
            timer = QTimer(self)
            timer.timeout.connect(act)
            timer.start(every)

    def new_code(self):
        import io

        import segno

        link = core.phone_pair_link()
        png = io.BytesIO()
        segno.make(link, error="m").save(png, kind="png", scale=6, border=2, dark="black", light="white")
        image = QPixmap()
        image.loadFromData(png.getvalue(), "PNG")
        self.code.setPixmap(image)
        try:
            self.log_from = self.log.stat().st_size
        except OSError:
            self.log_from = 0
        self.watch.start(1000)
        self.expire.start(core.PAIR_CODE_WAIT * 1000)
        if core.other_sunshine():
            self.hint.setText("Another Sunshine is running, like the Flatpak one, so the phone can't connect. Close it and start the game again")
            return
        self.hint.setText("Waiting for the phone")
        self.active = True

    def place(self):
        pad = self.pads.found()
        self.hold.setVisible(pad)
        self.meter.setVisible(pad)
        self.layout().setContentsMargins(18, 14, 18, 56 if pad else 14)
        self.adjustSize()
        screen = QApplication.primaryScreen().geometry()
        self.move(screen.x() + screen.width() - self.width() - 30, screen.y() + 30)
        self.meter.move(10, self.height() - self.meter.height() - 10)

    def bring_back(self):
        if not self.active:
            try:
                self.new_code()
            except core.SuiteError as e:
                self.code.clear()
                self.hint.setText(f"No code to show: {e}")
                self.expire.start(core.PAIR_CODE_WAIT * 1000)
        self.place()
        self.show()

    def end_code(self):
        self.active = False
        self.watch.stop()
        self.expire.stop()
        self.hide()

    # The ring on the code shows the hold while it is up and the corner ring stands in for it while it is hidden
    def poll_hold(self):
        if not self.pads.abxy_held():
            self.hold_start, self.hold_done = None, False
            progress = 0.0
        elif self.hold_done:
            progress = 0.0
        else:
            self.hold_start = self.hold_start or time.monotonic()
            progress = min(1.0, (time.monotonic() - self.hold_start) / PAIR_HOLD_SECONDS)
        if progress >= 1:
            self.hold_done, progress = True, 0.0
            if self.isVisible():
                self.hide()
            else:
                self.bring_back()
        self.meter.set_progress(progress)
        self.corner.set_progress(progress)
        self.corner.move(self.mapToGlobal(self.meter.pos()))
        self.corner.setVisible(not self.isVisible() and progress > 0)

    def check_connected(self):
        try:
            with open(self.log, "rb") as f:
                f.seek(self.log_from)
                if b"CLIENT CONNECTED" in f.read():
                    self.end_code()
        except OSError:
            pass

    # The window never takes the focus until the PIN box is clicked, so typing reaches the game until then
    def eventFilter(self, watched, event):
        if (
            watched is getattr(self, "pin_box", None)
            and event.type() == QEvent.Type.MouseButtonPress
            and self.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        ):
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
            self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
            self.show()
            self.activateWindow()
            self.pin_box.setFocus()
        return super().eventFilter(watched, event)

    def send_pin(self):
        pin = self.pin_box.text()
        self.pin_box.clear()
        self.hint.setText("Pairing...")

        def work():
            try:
                core.pair_phone(pin)
                self.status.emit("Paired. Choose Desktop in Moonlight")
            except core.SuiteError as e:
                self.status.emit(f"Couldn't pair: {e}")

        threading.Thread(target=work, daemon=True).start()

    def closeEvent(self, event):
        self.active = False
        self.pads.close()
        self.corner.close()
        super().closeEvent(event)


def pair_code_main():
    if core.NO_PAIR_CODE.exists():
        return 0
    if not core.WINDOWS:
        os.environ["QT_QPA_PLATFORM"] = "xcb"
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    try:
        window = PairCode()
    except core.SuiteError as e:
        print(f"No pairing code: {e}", file=sys.stderr)
        return 1
    window.destroyed.connect(app.quit)
    window.show()
    return app.exec()


# KDE on Wayland keeps an active fullscreen window above all others so there the banner runs as its own X11 process
def separate_banner():
    return not core.WINDOWS and bool(os.environ.get("WAYLAND_DISPLAY")) and bool(os.environ.get("DISPLAY"))


class BannerProcess(QObject):
    def __init__(self, event):
        super().__init__()
        self.session = event.get("session")
        self.args = [os.path.abspath(__file__), "--banner", json.dumps(event)]
        self.proc = QProcess(self)
        self.proc.finished.connect(lambda *_: self.deleteLater())
        self.proc.errorOccurred.connect(lambda error: error == QProcess.ProcessError.FailedToStart and self.deleteLater())

    def show(self):
        self.proc.start(PYTHON, self.args)

    def close(self):
        self.proc.terminate()


def banner_main(event):
    os.environ["QT_QPA_PLATFORM"] = "xcb"
    app = QApplication([])
    banner = Banner(event)
    banner.destroyed.connect(app.quit)
    banner.show()
    return app.exec()


@functools.cache
def app_icon():
    icon = QIcon.fromTheme("input-gaming")
    if icon.isNull():
        icon = QIcon()
        for png in sorted(ICONS.glob("controller-*.png")):
            icon.addFile(str(png))
    return QApplication.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon) if icon.isNull() else icon


# The tray shows this instead of the controller while updates wait, drawn as an arrow in a circle without an icon theme
@functools.cache
def update_icon():
    icon = QIcon.fromTheme("system-software-update")
    if not icon.isNull():
        return icon
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#2e7d32"))
    painter.drawEllipse(2, 2, 60, 60)
    painter.setBrush(QColor("white"))
    painter.drawRect(26, 13, 12, 21)
    painter.drawPolygon(QPolygon([QPoint(15, 31), QPoint(49, 31), QPoint(32, 51)]))
    painter.end()
    return QIcon(pixmap)


SCREEN_MARGIN = 2


# Moves and shrinks a window's frame (x, y, width, height) to sit inside a screen's usable area, and returns the frame
def fit_rect(frame, area):
    x, y, width, height = frame
    left, top, area_width, area_height = area
    width, height = min(width, area_width), min(height, area_height)
    return (min(max(x, left), left + area_width - width), min(max(y, top), top + area_height - height), width, height)


# Keeps every window and dialog inside the part of its screen the taskbar leaves free, when it opens, when the resolution or
# the screens change and when it moves to another screen, so no title bar or button ever ends up out of reach
class ScreenFit(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.watched = set()
        app.installEventFilter(self)
        app.screenAdded.connect(self.watch_screen)
        app.screenRemoved.connect(lambda _screen: QTimer.singleShot(0, self.fit_all))
        for screen in app.screens():
            self.watch_screen(screen)

    def watch_screen(self, screen):
        screen.availableGeometryChanged.connect(lambda _area: self.fit_all())
        self.fit_all()

    @staticmethod
    def fits(widget):
        return widget.isWidgetType() and widget.isWindow() and widget.windowType() in (Qt.WindowType.Window, Qt.WindowType.Dialog)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Show and self.fits(obj):
            handle = obj.windowHandle()
            if handle is not None and id(handle) not in self.watched:
                self.watched.add(id(handle))
                handle.screenChanged.connect(lambda _screen, w=obj: QTimer.singleShot(0, lambda: self.fit(w)))
            # Once shown the window has its frame and place, which the title bar and borders count in
            QTimer.singleShot(0, lambda w=obj: self.fit(w))
        return False

    def fit_all(self):
        for widget in self.app.topLevelWidgets():
            if self.fits(widget) and widget.isVisible():
                self.fit(widget)

    @staticmethod
    def fit(widget):
        try:
            if not widget.isVisible() or widget.isMaximized() or widget.isFullScreen():
                return
        except RuntimeError:
            return
        screen = widget.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        # Windows draws the frame a pixel past what Qt counts, so a small margin keeps it clear of the taskbar
        area = screen.availableGeometry().adjusted(SCREEN_MARGIN, SCREEN_MARGIN, -SCREEN_MARGIN, -SCREEN_MARGIN)
        frame = widget.frameGeometry()
        x, y, width, height = fit_rect((frame.x(), frame.y(), frame.width(), frame.height()), (area.x(), area.y(), area.width(), area.height()))
        extra_width, extra_height = frame.width() - widget.width(), frame.height() - widget.height()
        if (width, height) != (frame.width(), frame.height()):
            # A window whose layout can't go that small still keeps its minimum, and is then kept to the top left
            widget.setMinimumSize(min(widget.minimumWidth(), width - extra_width), min(widget.minimumHeight(), height - extra_height))
            widget.resize(width - extra_width, height - extra_height)
        if (x, y) != (frame.x(), frame.y()):
            widget.move(x, y)


def tip(text):
    return "\n".join(textwrap.fill(line, TIP_CHARS) for line in text.splitlines())


# A control with a ? button beside it that shows its longer explanation
def with_details(control, title, details):
    holder = QWidget()
    line = QHBoxLayout(holder)
    line.setContentsMargins(0, 0, 0, 0)
    line.setSpacing(4)
    line.addWidget(control)
    more = QPushButton("?")
    more.setObjectName(f"{control.objectName()}-details")
    more.setAccessibleName(f"More about {title}")
    more.setToolTip("Shows more about this setting")
    more.clicked.connect(lambda: QMessageBox.information(holder, title, details))
    line.addWidget(more)
    return holder


def add_captions(layout, c):
    for text, style in ((c.description, ""), (c.full_note, "; font-style: italic")):
        if text:
            label = QLabel(text)
            label.setWordWrap(True)
            label.setStyleSheet("color: palette(placeholder-text)" + style)
            layout.addWidget(label)


class ClickLabel(QLabel):
    clicked = Signal()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()


# A column of text that wraps in whatever width the controls pinned to the right border leave it
def text_beside(row, c):
    text = QVBoxLayout()
    text.setSpacing(0)
    name = ClickLabel(c.name)
    name.setWordWrap(True)
    # Keeps about 20 letters a line beside wide controls such as the power state lists
    name.setMinimumWidth(name.fontMetrics().averageCharWidth() * 20)
    text.addWidget(name)
    add_captions(text, c)
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 4, 0, 4)
    layout.addLayout(text, 1)
    return layout, text, name


# A scroll area that is never narrower than its content, so nothing in it slides past the right border
class WideEnoughScroll(QScrollArea):
    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        if self.widget():
            edges = self.verticalScrollBar().sizeHint().width() + 2 * self.frameWidth()
            hint.setWidth(self.widget().minimumSizeHint().width() + edges)
        return hint

    def eventFilter(self, obj, event):
        if obj is self.widget() and event.type() == QEvent.Type.LayoutRequest:
            self.updateGeometry()
        return super().eventFilter(obj, event)


# A spin box the scroll wheel only changes once it has been clicked so scrolling the window passes over it
class WheelSafeSpinBox(QSpinBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


# A list the scroll wheel only changes once it has been clicked, for the same reason
class WheelSafeComboBox(QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


class ScriptRow(QWidget):
    def __init__(self, c, on_toggle):
        super().__init__()
        self.c = c
        self.on_toggle = on_toggle
        self.box = QCheckBox()
        self.box.setAccessibleName(c.name)
        self.box.setObjectName(c.key)
        self.box.clicked.connect(lambda checked: on_toggle(c, checked))
        layout, text, self.name = text_beside(self, c)
        layout.setContentsMargins(6, 4, 0, 4)
        # The name turns the part on and off too, as a checkbox's own text would
        self.name.clicked.connect(self.box.click)
        # Settings under the checkbox that show while the part is on
        self.extras = []
        if c.key == "phone-screen":
            pair = QPushButton("Pair a phone")
            pair.setObjectName(f"{c.key}-pair")
            pair.setToolTip(tip("Pairs a phone with a PIN"))
            pair.clicked.connect(self.pair_phone)
            self.extras.append(
                with_details(
                    pair, "Pair a phone", "In Moonlight HTPC on the phone, select this PC. Then select Pair a phone here and enter the PIN it shows."
                )
            )
            code = QCheckBox("Show the pairing QR code when a game starts")
            code.setObjectName(f"{c.key}-code")
            code.setChecked(not core.NO_PAIR_CODE.exists())
            code.setToolTip(tip("Shows a QR code for a new phone when a game starts"))
            code.toggled.connect(self.show_pair_code)
            self.extras.append(code)
            self.paired = Probe()
            self.paired.finished.connect(self.phone_paired)
        if c.key == "phone-screen":
            lower = QCheckBox("Lower laptop screen to 1024x768")
            lower.setObjectName(f"{c.key}-lower")
            lower.setChecked(not core.FULL_PANEL.exists())
            lower.setToolTip(tip("Sends the phone a smaller picture"))
            lower.toggled.connect(self.lower_panel)
            self.extras.append(
                with_details(
                    lower,
                    "Lower laptop screen",
                    "While the laptop screen shows the bottom screen, it switches to 1024x768 so the bottom screen fills "
                    "the picture sent to the phone, with less to send over the network. "
                    "Clear it to keep the laptop screen at full resolution.",
                )
            )
        if c.key == "phone-screen":
            both = QCheckBox("Show both screens on the phone")
            both.setObjectName(f"{c.key}-both")
            both.setChecked(core.BOTH_SCREENS.exists())
            both.setToolTip(tip("DS and 3DS games show both screens in portrait"))
            both.toggled.connect(self.both_screens)
            self.extras.append(
                with_details(
                    both,
                    "Show both screens",
                    "DS and 3DS games show both screens on the phone in portrait, for games played by touch. Hold the phone "
                    "upright in Moonlight HTPC. Clear it to show the bottom screen alone in landscape. Wii U games always "
                    "show the GamePad screen." + (" It needs the virtual screen under Sunshine." if core.WINDOWS else ""),
                )
            )
            games = QPushButton("Choose screens for each game")
            games.setObjectName(f"{c.key}-games")
            games.setToolTip(tip("Sets the phone's screens for single games"))
            games.clicked.connect(self.choose_phone_games)
            self.extras.append(games)
        if c.key == "phone-screen":
            import phone_hotspot

            self.hotspot = QCheckBox("Use a WiFi network for the phone")
            self.hotspot.setObjectName(f"{c.key}-hotspot")
            self.hotspot.setChecked(phone_hotspot.wanted() and phone_hotspot.ready())
            self.hotspot.setToolTip(tip("Streams to the phone over this PC's own WiFi"))
            self.hotspot.clicked.connect(self.phone_hotspot)
            self.extras.append(
                with_details(
                    self.hotspot,
                    "WiFi network for the phone",
                    "While a game shows its bottom screen on the phone, this PC runs its own WiFi network for it once the "
                    "game is downloaded, so the stream doesn't go through the router. Moonlight HTPC joins it by itself "
                    "when you select this PC, and a paired phone needs no new QR code."
                    + (" Turning it on asks for administrator permission once." if core.WINDOWS else " Turning it on asks for your password once."),
                )
            )
            self.hotspot_done = Probe()
            self.hotspot_done.finished.connect(self.phone_hotspot_done)
            page = QPushButton("Open Sunshine page")
            page.setObjectName(f"{c.key}-page")
            page.setToolTip(tip("Opens Sunshine's settings and paired phones"))
            page.clicked.connect(self.open_sunshine_page)
            self.extras.append(
                with_details(
                    page,
                    "Sunshine page",
                    "Opens the page of the suite's own Sunshine, for its settings and paired phones. Its sign in is the "
                    "suite's own, and the password is copied for you. With no game open, Sunshine runs for "
                    f"{core.SUNSHINE_PAGE_MINUTES} minutes for the page.",
                )
            )
            self.page_ready = Probe()
            self.page_ready.finished.connect(self.sunshine_page_ready)
        self.sgdb = None
        if core.SGDB_KEY in c.spec.params:
            self.sgdb = QPushButton()
            self.sgdb.setObjectName(f"{c.key}-sgdb")
            self.sgdb.setToolTip(tip("Lets the shortcuts get their art"))
            self.sgdb.clicked.connect(self.change_sgdb_key)
            self.extras.append(self.sgdb)
        # The window connects this, since the sync runs in the background and can open the save chooser
        self.sync_now = None
        if c.key == "save-sync":
            self.sync_now = QPushButton("Sync all saves")
            self.sync_now.setObjectName(f"{c.key}-now")
            self.sync_now.setToolTip(tip("Syncs every save now"))
            self.extras.append(self.sync_now)
            self.show_log = QPushButton("Show sync log")
            self.show_log.setObjectName(f"{c.key}-log")
            self.show_log.setToolTip(tip("Shows save sync as it happens"))
            self.show_log.clicked.connect(lambda: SyncLog.open(self))
            self.extras.append(self.show_log)
            notices = QCheckBox("Show sync notifications")
            notices.setObjectName(f"{c.key}-notices")
            notices.setChecked(sync_notices.is_on())
            notices.setToolTip(tip("Shows sync and download progress, and reminds you about games not synced"))
            notices.toggled.connect(sync_notices.turn)
            unsynced = len(sync_notices.details()[0]) if sync_notices.is_on() else 0
            self.show_unsynced = QPushButton(f"Show sync status ({unsynced})" if unsynced else "Show sync status")
            self.show_unsynced.setObjectName(f"{c.key}-status")
            self.show_unsynced.setToolTip(tip("Lists the games whose saves aren't synced yet"))
            self.show_unsynced.clicked.connect(lambda: SyncStatus.open(self))
            self.extras += [notices, self.show_unsynced]
        self.fill_art = None
        if c.key == "steam-games":
            self.fill_art = QPushButton("Fill in missing art")
            self.fill_art.setObjectName(f"{c.key}-art")
            self.fill_art.setToolTip(tip("Downloads art for games that have none. Steam restarts."))
            self.extras.append(self.fill_art)
            import steam_games

            auto = QCheckBox("Find new games automatically")
            auto.setObjectName(f"{c.key}-auto")
            auto.setChecked(not steam_games.NO_AUTO_SCAN.exists())
            auto.setToolTip(tip("Looks for new games every 15 minutes"))
            auto.toggled.connect(self.auto_scan)
            # The window connects this since the scan runs in the background and fills the add games button
            self.scan = QPushButton("Manual scan")
            self.scan.setObjectName(f"{c.key}-scan")
            self.scan.setToolTip(tip("Lists games that have no Steam shortcut"))
            self.list_games = QPushButton("Update shared game list")
            self.list_games.setObjectName(f"{c.key}-list")
            self.list_games.setToolTip(tip("Finds every game and save on the shared folder, for all your PCs"))
            self.extras += [auto, self.scan, self.list_games]
        if c.key == "emulator-settings":
            import bezels

            prefs = bezels.read_prefs()
            self.bezels_on = QCheckBox("Show console bezels")
            self.bezels_on.setObjectName(f"{c.key}-bezels")
            self.bezels_on.setChecked(prefs["on"])
            self.bezels_on.setToolTip(tip("Fills the black bars in NES, SNES and N64 games with console art"))
            self.bezel_region = WheelSafeComboBox()
            self.bezel_region.setObjectName(f"{c.key}-region")
            self.bezel_region.setAccessibleName("Console region")
            for key, name in bezels.REGIONS.items():
                self.bezel_region.addItem(name, key)
            self.bezel_region.setCurrentIndex(self.bezel_region.findData(prefs["region"]))
            self.bezel_region.setEnabled(prefs["on"])
            self.bezel_region.setToolTip(tip("Which region's consoles the art shows"))
            self.bezels_done = Probe()
            self.bezels_done.finished.connect(self.bezels_changed)
            self.bezels_on.toggled.connect(self.change_bezels)
            self.bezel_region.activated.connect(self.change_bezels)
            self.extras += [self.bezels_on, self.bezel_region]
        if c.key == "power-saving":
            import power_saving

            prefs = power_saving.read_prefs()
            how = power_saving.method()
            offered = power_saving.states(how)
            self.power_always = QCheckBox("All the time")
            self.power_always.setObjectName(f"{c.key}-always")
            self.power_always.setChecked(prefs["always"])
            self.power_always.setToolTip(tip("Uses one power state whatever is running"))
            self.power_states = {}
            for key in ("always", *power_saving.ACTIVITIES):
                box = WheelSafeComboBox()
                box.setObjectName(f"{c.key}-{key}-state")
                box.setAccessibleName(f"Power state {power_saving.ACTIVITIES.get(key, 'all the time').lower()}")
                box.addItem("Don't change", power_saving.KEEP)
                for value, name in offered:
                    box.addItem(name, value)
                saved = prefs["states"][key]
                found = box.findData(power_saving.target(how, saved) if saved and how else saved)
                box.setCurrentIndex(max(found, 0))
                box.activated.connect(self.change_power_saving)
                self.power_states[key] = box
            self.power_states["gaming"].setToolTip(tip("The games HTPC Suite added to Steam, and Minecraft."))
            self.power_states["watching"].setToolTip(tip("Switchfin and any app marked Media in Choose apps."))
            self.power_states["idle"].setToolTip(tip("Everything else, such as the Steam menus."))
            self.power_steam = QCheckBox("Include Steam games")
            self.power_steam.setObjectName(f"{c.key}-steam-games")
            self.power_steam.setChecked(prefs["steam_games"])
            self.power_steam.setToolTip(tip("Counts other Steam games as gaming too"))
            self.power_always.toggled.connect(self.change_power_saving)
            self.power_steam.toggled.connect(self.change_power_saving)
            self.extras += [self.power_always, self.power_states["always"]]
            for key, label in power_saving.ACTIVITIES.items():
                line = QWidget()
                row = QHBoxLayout(line)
                row.setContentsMargins(0, 0, 0, 0)
                name = QLabel(label)
                name.setBuddy(self.power_states[key])
                row.addWidget(name)
                row.addWidget(self.power_states[key])
                self.extras.append(line)
                if key == "gaming":
                    self.extras.append(self.power_steam)
            self.show_power_choices()
            self.power_apps = QPushButton("Choose apps")
            self.power_apps.setObjectName(f"{c.key}-apps")
            self.power_apps.setToolTip(tip("Marks Steam apps as games, media or neither"))
            self.power_apps.clicked.connect(self.choose_power_apps)
            self.extras.append(self.power_apps)
        if c.key == "rom-stream":
            limit = WheelSafeSpinBox()
            limit.setObjectName(f"{c.key}-limit")
            limit.setRange(1, 1000)
            limit.setPrefix("Cache limit ")
            limit.setSuffix(" GB")
            limit.setAccessibleName("Cache limit in GB")
            limit.setValue(rom_stream.limit_gb())
            limit.setKeyboardTracking(False)
            limit.setToolTip(tip("Space for streamed games. The ones played longest ago go first."))
            limit.valueChanged.connect(rom_stream.set_limit_gb)
            self.extras.append(limit)
            choose = QPushButton("Choose games to keep")
            choose.setObjectName(f"{c.key}-choose")
            choose.setToolTip(tip("Keeps games on this PC to play without the network"))
            choose.clicked.connect(lambda: KeepGames(self).exec())
            self.extras.append(choose)
            clear = QPushButton("Clear cache")
            clear.setObjectName(f"{c.key}-clear")
            clear.clicked.connect(self.clear_cache)
            self.extras.append(clear)
            # How much the cache holds now, read from the status the cache service rewrites every two seconds
            self.cache_used = QLabel()
            self.cache_used.setObjectName(f"{c.key}-used")
            self.cache_used.setWordWrap(True)
            text.addWidget(self.cache_used)
            self.cache_timer = QTimer(self)
            self.cache_timer.timeout.connect(self.show_cache_used)
        controls = QVBoxLayout()
        for w in (self.box, *self.extras):
            controls.addWidget(w, 0, Qt.AlignmentFlag.AlignRight)
        controls.addStretch()
        layout.addLayout(controls)
        # Where the phone or the share connects, shown while the part is on and read again each time since it can change
        self.where = None
        if c.key in ("phone-screen", "rom-share"):
            self.where = QLabel()
            self.where.setObjectName(f"{c.key}-where")
            self.where.setWordWrap(True)
            self.where.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            text.addWidget(self.where)
        # Off parts that will ask nothing when turned on get a green tint and this line
        self.ready = QLabel("\u2713 Ready to turn on, nothing to fill in")
        self.ready.setObjectName(f"{c.key}-ready")
        self.ready.setWordWrap(True)
        self.ready.hide()
        text.addWidget(self.ready)
        self.setObjectName("part-row")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        text.addStretch()

    def show_state(self, enabled, busy, behind=False):
        self.box.setChecked(enabled)
        self.box.setEnabled(not busy)
        ready = not enabled and not busy and not self.c.params
        if ready != self.ready.isVisibleTo(self):
            self.ready.setVisible(ready)
            self.setStyleSheet("#part-row { background: rgba(16, 185, 129, 0.16); border-radius: 6px; }" if ready else "")
        for w in self.extras:
            w.setVisible(enabled and not busy)
        if self.sgdb:
            self.sgdb.setText(("Change" if core.SGDB_KEY.unless_exists.exists() else "Add") + " SteamGridDB key")
        if self.c.key == "rom-stream":
            self.cache_used.setVisible(enabled and not busy)
            if enabled and not busy:
                self.show_cache_used()
                self.cache_timer.start(CACHE_CHECK_MS)
            else:
                self.cache_timer.stop()
        # Filled in once the part is on, since the share has no link to read while it is still turning on
        if self.where:
            self.where.setVisible(enabled and not busy)
            if enabled and not busy:
                self.where.setText(core.share_where() if self.c.key == "rom-share" else core.phone_where())

    def show_cache_used(self):
        status = rom_stream.read_json(rom_stream.STATUS)
        if time.time() - status.get("time", 0) > CACHE_FRESH:
            self.cache_used.setText("Cache size unknown, since the cache service isn't running")
        elif "used" not in status:
            self.cache_used.setText("Cache size shows once the cache service restarts on this update")
        else:
            self.cache_used.setText(f"{size_text(status['used'])} of {size_text(status['limit'])} used")

    def clear_cache(self):
        if confirm(
            self,
            "Clear the game cache?",
            "This deletes every game copy kept on this PC, including games you chose to keep. Games that are open keep their copies.",
            "Clear cache",
        ):
            rom_stream.CLEAR.touch()

    def show_pair_code(self, on):
        if on:
            core.NO_PAIR_CODE.unlink(missing_ok=True)
        else:
            core.PHONE_SETTINGS.mkdir(parents=True, exist_ok=True)
            core.NO_PAIR_CODE.touch()

    def lower_panel(self, on):
        if on:
            core.FULL_PANEL.unlink(missing_ok=True)
        else:
            core.PHONE_SETTINGS.mkdir(parents=True, exist_ok=True)
            core.FULL_PANEL.touch()

    def both_screens(self, on):
        if on:
            core.PHONE_SETTINGS.mkdir(parents=True, exist_ok=True)
            core.BOTH_SCREENS.touch()
        else:
            core.BOTH_SCREENS.unlink(missing_ok=True)

    def choose_phone_games(self):
        dialog = PhoneGames(self, core.dual_screen_games(), core.phone_game_choices(), core.BOTH_SCREENS.exists(), core.touch_games())
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        for name, choice in dialog.choices().items():
            core.set_phone_game(name, choice)

    def auto_scan(self, on):
        import steam_games

        if on:
            steam_games.NO_AUTO_SCAN.unlink(missing_ok=True)
        else:
            steam_games.NO_AUTO_SCAN.touch()

    def choose_power_apps(self):
        import power_saving

        prefs = power_saving.read_prefs()
        dialog = PowerApps(self, power_saving.markable_apps(), prefs["apps"])
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        for appid, kind in dialog.choices().items():
            power_saving.set_app_kind(appid, kind)
        self.change_power_saving()

    # All the time takes over from the three activities, and Include Steam games only matters to gaming
    def show_power_choices(self):
        always = self.power_always.isChecked()
        self.power_states["always"].setEnabled(always)
        for key in ("gaming", "watching", "idle"):
            self.power_states[key].setEnabled(not always)
        self.power_steam.setEnabled(not always)

    def change_power_saving(self, *_):
        self.show_power_choices()
        try:
            core.set_power_saving(
                self.power_always.isChecked(), {k: box.currentData() for k, box in self.power_states.items()}, self.power_steam.isChecked()
            )
        except core.SuiteError as e:
            QMessageBox.warning(self, APP_NAME, str(e))

    # In the background, since a region's art may need downloading
    def change_bezels(self, *_):
        on, region = self.bezels_on.isChecked(), self.bezel_region.currentData()
        self.bezel_region.setEnabled(on)

        def work():
            try:
                core.set_bezels(on, region)
                self.bezels_done.finished.emit("")
            except core.SuiteError as e:
                self.bezels_done.finished.emit(str(e))

        threading.Thread(target=work, daemon=True).start()

    def bezels_changed(self, error):
        if error:
            QMessageBox.warning(self, APP_NAME, error)

    # In the background, since pairing waits for Sunshine to start and for the phone to ask
    def pair_phone(self):
        pin, ok = QInputDialog.getText(self, APP_NAME, "Enter the PIN Moonlight HTPC shows on the phone")
        if not ok or not pin.strip():
            return

        def work():
            try:
                core.pair_phone(pin)
                self.paired.finished.emit("")
            except core.SuiteError as e:
                self.paired.finished.emit(str(e))

        threading.Thread(target=work, daemon=True).start()

    # In the background, since Sunshine takes a few seconds to start when no game is open
    def open_sunshine_page(self):
        def work():
            try:
                self.page_login = core.open_sunshine_page()
                self.page_ready.finished.emit("")
            except core.SuiteError as e:
                self.page_ready.finished.emit(str(e))

        threading.Thread(target=work, daemon=True).start()

    def sunshine_page_ready(self, error):
        if error:
            QMessageBox.warning(self, APP_NAME, f"Couldn't open Sunshine's page: {error}")
            return
        QApplication.clipboard().setText(self.page_login["password"])
        QDesktopServices.openUrl(QUrl(core.SUNSHINE_WEB))
        QMessageBox.information(
            self,
            APP_NAME,
            f"Sign in as {self.page_login['username']}. The password is copied, so paste it in. Your browser warns about "
            "Sunshine's own certificate the first time, which is safe to accept for this PC's page.",
        )

    # In the background, since turning it on or off on Linux waits for the password prompt
    def phone_hotspot(self, on):
        self.hotspot.setEnabled(False)

        def work():
            try:
                core.set_phone_hotspot(on)
                self.hotspot_done.finished.emit("")
            except core.SuiteError as e:
                self.hotspot_done.finished.emit(str(e))

        threading.Thread(target=work, daemon=True).start()

    def phone_hotspot_done(self, error):
        import phone_hotspot

        self.hotspot.setEnabled(True)
        self.hotspot.setChecked(phone_hotspot.wanted() and phone_hotspot.ready())
        if error:
            QMessageBox.warning(self, APP_NAME, f"Couldn't change the phone's WiFi network: {error}")

    def phone_paired(self, error):
        if error:
            QMessageBox.warning(self, APP_NAME, f"Couldn't pair the phone: {error}")
        else:
            QMessageBox.information(self, APP_NAME, "The phone is paired. Open it in Moonlight HTPC while a DS or 3DS game runs.")

    def change_sgdb_key(self):
        text, ok = QInputDialog.getText(self, APP_NAME, core.SGDB_KEY.prompt.replace(" (optional, ", " ("), QLineEdit.EchoMode.Password)
        if not ok or not text.strip():
            return
        core.save_secret(core.SGDB_KEY.unless_exists, text)
        self.sgdb.setText("Change SteamGridDB key")
        if confirm(
            self, "Download the missing art now?", "Steam closes for a moment while the art is added, then reopens in Big Picture.", "Download art"
        ):
            self.on_toggle(self.c, True, {})


class ProgramRow(QWidget):
    def __init__(self, c, on_toggle):
        super().__init__()
        self.c = c
        self.on_toggle = on_toggle
        self.button = QPushButton("Install")
        self.button.setObjectName(c.key)
        self.button.clicked.connect(lambda: on_toggle(c, True))
        self.trash = QToolButton()
        self.trash.setObjectName(f"{c.key}-uninstall")
        self.trash.setIcon(QIcon.fromTheme("user-trash", QApplication.style().standardIcon(QStyle.StandardPixmap.SP_TrashIcon)))
        self.trash.setToolTip(f"Uninstall {c.name}")
        self.trash.clicked.connect(lambda: on_toggle(c, False))
        layout, text, _ = text_beside(self, c)
        # Settings under the program that show while it's installed
        self.extras = []
        if c.key == "sunshine":
            self.virtual = QCheckBox("Use a virtual screen when this PC has one screen")
            self.virtual.setObjectName(f"{c.key}-virtual-screen")
            self.virtual.setToolTip(tip("Gives the phone a screen of its own"))
            details = "Gives the bottom screen of a DS, 3DS or Wii U game a screen of its own that only the phone shows, while the game runs. " + (
                "It installs a display driver, so Windows asks for administrator rights when you turn it on or off. "
                "Without it, the phone shows this PC's screen."
                if core.WINDOWS
                else "Clear it to keep the bottom screen in the game's own window."
            )
            self.virtual.clicked.connect(self.virtual_screen)
            self.virtual_done = Probe()
            self.virtual_done.finished.connect(self.virtual_screen_done)
            holder = with_details(self.virtual, "Virtual screen", details)
            self.extras.append(holder)
            text.addWidget(holder)
            self.show_virtual_screen()
        layout.addWidget(self.button)
        layout.addWidget(self.trash)

    def show_virtual_screen(self):
        import virtual_screen

        self.virtual.setChecked(virtual_screen.wanted() and virtual_screen.ready())

    # In the background, since the driver download and the administrator prompt take a while
    def virtual_screen(self, on):
        import virtual_screen

        self.virtual.setEnabled(False)

        def work():
            try:
                virtual_screen.turn(on)
                self.virtual_done.finished.emit("")
            except (core.SuiteError, OSError) as e:
                self.virtual_done.finished.emit(str(e))

        threading.Thread(target=work, daemon=True).start()

    def virtual_screen_done(self, error):
        self.virtual.setEnabled(True)
        self.show_virtual_screen()
        if error:
            QMessageBox.warning(self, APP_NAME, f"Couldn't change the virtual screen: {error}")

    def show_state(self, installed, busy, behind=False):
        for w in self.extras:
            w.setVisible(installed and not busy)
        if self.extras and self.virtual.isEnabled():
            self.show_virtual_screen()
        if busy:
            self.button.setText("Installing..." if installed else "Uninstalling...")
        else:
            self.button.setText(("Update" if behind else "Installed") if installed else "Install")
        self.button.setEnabled((behind or not installed) and not busy)
        self.trash.setVisible(installed and not busy)

    # A program waits while another one installs, and its button says so until its turn comes
    def show_turn(self, enable, waiting):
        doing, waits = ("Installing...", "Waiting to install...") if enable else ("Uninstalling...", "Waiting to uninstall...")
        self.button.setText(waits if waiting else doing)


# Brings results from the background check back to the window's thread
class Probe(QObject):
    finished = Signal(object)


class Window(QWidget):
    def __init__(self, tray_available):
        super().__init__()
        self.tray_available = tray_available
        self.quitting = False
        self.told_tray = False
        self.busy = {}
        self.states = {}
        self.probe = Probe()
        self.probe.finished.connect(self.probed)
        self.probing = False
        self.probe_again = None
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        self.resize(520, 760)
        self.rows = {c.key: (ProgramRow if c.program else ScriptRow)(c, self.toggle) for c in core.AVAILABLE}
        if getattr(self.rows.get("save-sync"), "sync_now", None):
            self.rows["save-sync"].sync_now.clicked.connect(self.sync_saves_now)
        self.rows["steam-games"].fill_art.clicked.connect(self.fill_in_art)
        self.rows["steam-games"].scan.clicked.connect(self.scan_games)
        self.rows["steam-games"].list_games.clicked.connect(self.update_game_list)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.add_games = QPushButton()
        self.add_games.setObjectName("add-new-games")
        self.add_games.setToolTip(tip("Steam restarts while the shortcuts are added"))
        self.add_games.clicked.connect(self.add_new_games)
        self.add_games.hide()
        self.remove_games = QPushButton()
        self.remove_games.setObjectName("remove-missing-games")
        self.remove_games.setToolTip(tip("Lists games no longer in the shared folder"))
        self.remove_games.clicked.connect(self.pick_removals)
        self.remove_games.hide()
        self.removals_seen = 0
        self.bad_files = QPushButton()
        self.bad_files.setObjectName("game-file-problems")
        self.bad_files.setToolTip(tip("Shows which game files can't be added to Steam and why"))
        self.bad_files.clicked.connect(self.show_bad_files)
        self.bad_files.hide()
        self.save_conflicts = QPushButton()
        self.save_conflicts.setObjectName("save-conflicts")
        self.save_conflicts.clicked.connect(self.choose_saves)
        self.save_conflicts.hide()
        self.conflicts_seen = set()
        self.pending_seen = 0
        self.accounts_seen = set()
        self.key_rejected_seen = False
        self.behind = set()
        self.suite_behind = 0
        self.add_ons_behind = {}
        self.notified = set()
        self.update_all = QPushButton()
        self.update_all.setObjectName("update-all")
        self.update_all.setToolTip(tip("Steam might restart to update its shortcuts"))
        self.update_all.clicked.connect(lambda: self.update_parts(sorted(self.behind)))
        self.update_all.hide()
        self.update_suite = QPushButton()
        self.update_suite.setObjectName("update-suite")
        self.update_suite.setToolTip(tip("Reinstalls the newest HTPC Suite"))
        self.update_suite.clicked.connect(self.run_suite_update)
        self.update_suite.hide()
        restart = QPushButton("Restart services")
        restart.setObjectName("restart-services")
        restart.setToolTip(tip("Restarts the background services and reconnects the share"))
        restart.clicked.connect(self.restart_services)
        restart.setVisible(not core.WINDOWS)
        check = QPushButton("Check for updates")
        check.setObjectName("check-updates")
        check.clicked.connect(lambda: self.check_updates())
        where = QPushButton("Where things are")
        where.setObjectName("where-things-are")
        where.setToolTip(tip("Shows the folders and logs the suite uses"))
        where.clicked.connect(lambda: SuitePaths.open(self))
        whats_new = QPushButton("What's new")
        whats_new.setObjectName("whats-new")
        whats_new.setToolTip(tip("Shows what changed in each update"))
        whats_new.clicked.connect(lambda: Changelog.open(self))
        self.channel = WheelSafeComboBox()
        self.channel.setObjectName("update-channel")
        self.channel.addItems([name.capitalize() for name in core.CHANNELS])
        self.channel.setCurrentIndex(list(core.CHANNELS).index(core.update_channel()))
        self.channel.setToolTip(tip("Stable gets tested releases. Nightly gets every change and might break."))
        self.channel.activated.connect(self.change_channel)
        self.released = {}
        self.channels_checked = Probe()
        self.channels_checked.finished.connect(self.show_released)
        threading.Thread(target=self.check_channels, daemon=True).start()
        self.pause = QCheckBox("Pause update checks")
        self.pause.setObjectName("pause-updates")
        self.pause.setChecked(core.updates_paused())
        self.pause.setToolTip(tip("Stops automatic update checks"))
        self.pause.clicked.connect(self.pause_updates)
        quit_button = QPushButton("Close HTPC Suite")
        quit_button.clicked.connect(self.quit)

        body = QWidget()
        inner = QVBoxLayout(body)
        for group in core.GROUPS:
            label = QLabel(group)
            font = QFont(label.font())
            font.setBold(True)
            label.setFont(font)
            inner.addWidget(label)
            for c in core.AVAILABLE:
                if c.group == group:
                    inner.addWidget(self.rows[c.key])
            inner.addSpacing(8)
        inner.addStretch()
        self.scroll = WideEnoughScroll()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(body)
        self.checklist = QLabel()
        self.checklist.setObjectName("setup-checklist")
        self.checklist.setWordWrap(True)
        self.checklist.linkActivated.connect(lambda key: self.scroll.ensureWidgetVisible(self.rows[key]))
        self.checklist.hide()
        layout = QVBoxLayout(self)
        layout.addWidget(self.checklist)
        layout.addWidget(self.scroll, 1)
        layout.addWidget(self.update_suite)
        layout.addWidget(self.update_all)
        layout.addWidget(self.add_games)
        layout.addWidget(self.remove_games)
        layout.addWidget(self.bad_files)
        layout.addWidget(self.save_conflicts)
        layout.addWidget(self.status)
        # Three rows, so the bar fits a window as narrow as the parts above it
        for left, right in (
            ((restart, check, where), ()),
            ((whats_new, QLabel("Update channel"), self.channel), ()),
            ((self.pause,), (quit_button,)),
        ):
            buttons = QHBoxLayout()
            for w in left:
                buttons.addWidget(w)
            buttons.addStretch()
            for w in right:
                buttons.addWidget(w)
            layout.addLayout(buttons)

        self.tray_actions = {}
        self.menu = QMenu()
        self.update_now = QAction("Update now", self.menu)
        self.update_now.setObjectName("update-now")
        self.update_now.triggered.connect(self.update_everything)
        self.update_now.setVisible(False)
        self.menu.addAction(self.update_now)
        self.conflicts_action = QAction("Save conflicts", self.menu)
        self.conflicts_action.triggered.connect(self.choose_saves)
        self.conflicts_action.setVisible(False)
        self.menu.addAction(self.conflicts_action)
        self.menu.addSeparator()
        for group in core.GROUPS:
            parts = [c for c in core.SCRIPTS if c.group == group]
            if not parts:
                continue
            submenu = self.menu.addMenu(group)
            for c in parts:
                action = QAction(c.name, submenu, checkable=True)
                action.triggered.connect(lambda checked, c=c: self.toggle(c, checked))
                submenu.addAction(action)
                self.tray_actions[c.key] = action
        self.menu.addSeparator()
        self.menu.addAction("Show", lambda: self.show_window())
        self.menu.addAction("Check for updates", lambda: self.check_updates())
        self.menu.addAction("Close HTPC Suite", self.quit)
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip(APP_NAME)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self.tray_activated)
        if tray_available:
            self.tray.show()
        self.show_status("Checking which parts are on...")
        self.refresh()
        self.pending_timer = QTimer(self)
        self.pending_timer.timeout.connect(self.check_pending)
        self.pending_timer.start(PENDING_CHECK_MS)
        self.saves_on, self.saves_tried = None, 0.0
        self.save_timer = QTimer(self)
        self.save_timer.timeout.connect(self.sync_saves)
        self.save_timer.start(SAVE_SYNC_MS)
        QTimer.singleShot(PENDING_CHECK_MS, self.sync_saves)
        # Issues from before the tray started were already logged, so only new ones are shown
        self.events_pos = steam_input_check.events_end()
        self.add_on_logs = [(a, steam_input_check.events_end(a.error_log)) for a in core.add_ons.ADD_ONS if a.error_log]
        self.banner = None
        self.update_banner_due = None
        self.game_timer = QTimer(self)
        self.game_timer.timeout.connect(self.check_game)
        self.game_timer.start(GAME_CHECK_MS)
        self.notice_watcher = sync_notices.Watcher()
        self.notifier = sync_notices.Notifier(self.tray, self.notice_button)
        self.notice_timer = QTimer(self)
        self.notice_timer.timeout.connect(self.check_notices)
        self.notice_timer.start(NOTICE_CHECK_MS)
        self.check_pending()
        self.update_timer = QTimer(self)
        self.update_timer.timeout.connect(self.timed_check)
        self.update_timer.start(UPDATE_CHECK_MS)
        QTimer.singleShot(FIRST_UPDATE_CHECK_MS, self.timed_check)

    # Keeps the status to its last few lines with the whole text in its tooltip when cut
    def show_status(self, text):
        lines = text.splitlines()
        self.status.setText("\n".join(lines[-STATUS_LINES:]))
        self.status.setToolTip(tip(text) if len(lines) > STATUS_LINES else "")

    # Shows the button for games the ROM link timer found while Steam was open
    # and how an update the tray started went, since the installer restarts the tray before it finishes
    def check_pending(self):
        result = core.take_update_result()
        if result:
            self.show_status(result)
            if self.tray.isVisible():
                failed = "couldn't" in result.lower() or "could not" in result.lower()
                self.tray.showMessage(APP_NAME, result, QSystemTrayIcon.MessageIcon.Warning if failed else app_icon())
        self.check_removals()
        self.check_bad_files()
        if "shortcuts" in self.busy:
            return
        import steam_games

        games = steam_games.pending()
        try:
            fresh = steam_games.new_accounts()
        except (OSError, ValueError):
            fresh = []
        try:
            gone = {t for titles in steam_games.gone().values() for t in titles.values()}
        except (OSError, ValueError):
            gone = set()
        if games:
            self.add_games.setText(f"Add {len(games)} new game{'s' if len(games) != 1 else ''} to Steam")
            self.add_games.setEnabled(True)
            if len(games) > self.pending_seen and self.tray.isVisible():
                self.tray.showMessage(
                    APP_NAME,
                    f"New games in the shared folder: {', '.join(games[:3])}"
                    + (" and more" if len(games) > 3 else "")
                    + ". Open HTPC Suite to add them to Steam.",
                    app_icon(),
                )
        elif fresh:
            self.add_games.setText(
                "Add the games to the new Steam account" if len(fresh) == 1 else f"Add the games to {len(fresh)} new Steam accounts"
            )
            self.add_games.setEnabled(True)
        elif gone:
            self.add_games.setText(f"Choose what happens to {len(gone)} game{'s' if len(gone) != 1 else ''} deleted in Steam")
            self.add_games.setEnabled(True)
        if set(fresh) - self.accounts_seen and self.tray.isVisible():
            users = save_sync.steam_users()
            names = ", ".join(users.get(a, {}).get("name") or a for a in fresh)
            self.tray.showMessage(
                APP_NAME, f"The Steam account {names} is new on this PC. Open HTPC Suite to add the games, groups and art to it.", app_icon()
            )
        self.pending_seen = len(games)
        self.accounts_seen = set(fresh)
        self.add_games.setVisible(bool(games or fresh or gone))
        rejected = steam_games.key_rejected()
        if rejected and not self.key_rejected_seen and self.tray.isVisible():
            self.tray.showMessage(APP_NAME, steam_games.REJECTED_TEXT + ".", QSystemTrayIcon.MessageIcon.Warning)
        self.key_rejected_seen = rejected
        self.check_conflicts()

    # Save sync's first sync starts as soon as it's on, however it was turned on, and tries again every minute until
    # it's done, since the share can still be out of reach right after a start
    def start_first_sync(self):
        try:
            on = save_sync.ON.stat().st_mtime
        except OSError:
            on = None
        if on != self.saves_on or time.monotonic() - self.saves_tried > PENDING_CHECK_MS / 1000:
            self.saves_on, self.saves_tried = on, time.monotonic()
            if on and not save_sync.status().get("first_done", True):
                self.sync_saves()

    # The background sync skips itself while a game runs, so this only ever starts it
    def sync_saves(self):
        if "saves" in self.busy or not save_sync.ON.exists():
            return
        proc = QProcess(self)
        self.busy["saves"] = proc
        proc.finished.connect(lambda *_: self.saves_synced(proc))
        proc.errorOccurred.connect(lambda *_: self.saves_synced(proc))
        proc.start(PYTHON, [SAVE_SYNC, "background"])

    def saves_synced(self, proc, key="saves"):
        if self.busy.get(key) is proc:
            del self.busy[key]
            proc.deleteLater()
        # A first sync that stepped aside for a game goes on after it
        if key != "saves" and not save_sync.status().get("first_done", True):
            self.sync_saves()
        self.check_conflicts()

    # Gets the saves of a game that waits for them (see save_sync.hold)
    def fetch_saves(self):
        request = save_sync.read_json(save_sync.FETCH_REQUEST)
        try:
            save_sync.FETCH_REQUEST.unlink()
        except OSError:
            return
        if not request.get("only"):
            return
        proc = QProcess(self)
        self.busy["saves-fetch"] = proc
        proc.finished.connect(lambda *_: self.saves_synced(proc, "saves-fetch"))
        proc.errorOccurred.connect(lambda *_: self.saves_synced(proc, "saves-fetch"))
        proc.start(PYTHON, [SAVE_SYNC, "fetch", ",".join(request["only"]), request.get("name", "")])

    # Takes the save sync a game hands over as it closes (see save_sync.hand_off_after_game), or the one a force closed
    # game never handed over, and shows Steam Input issues
    def check_game(self):
        self.start_first_sync()
        self.fetch_saves()
        request = save_sync.read_json(save_sync.AFTER_GAME_REQUEST)
        try:
            save_sync.AFTER_GAME_REQUEST.unlink()
        except OSError:
            only = save_sync.ended_game()
        else:
            only = request.get("only") or []
        if only is not None:
            proc = QProcess(self)
            self.busy["saves-after"] = proc
            proc.finished.connect(lambda *_: self.saves_synced(proc, "saves-after"))
            proc.errorOccurred.connect(lambda *_: self.saves_synced(proc, "saves-after"))
            proc.start(PYTHON, [SAVE_SYNC, "after-game", ",".join(only)])
        self.check_power()
        # A banner about a game goes when the game closes. An update banner has no game and waits for its own timer
        if self.banner and self.banner.session and not steam_input_check.session_running(self.banner.session):
            self.banner.close()
        events, self.events_pos = steam_input_check.read_events(self.events_pos)
        for index, (add_on, pos) in enumerate(self.add_on_logs):
            errors, pos = steam_input_check.add_on_events(add_on, pos)
            self.add_on_logs[index] = (add_on, pos)
            events += errors
        # An update banner never covers a game, so it waits until Steam is in front with nothing playing
        if self.update_banner_due and not self.banner and steam_input_check.steam_in_front() and not save_sync.playing():
            events.append(steam_input_check.update_event(self.update_banner_due))
            self.update_banner_due = None
        for event in events:
            # An update banner's news already went out as a notification from show_updates
            if self.tray.isVisible() and event.get("session"):
                steps = event.get("steps") or []
                self.tray.showMessage(
                    event.get("title", "Steam Input issue"),
                    event.get("detail", "") + (f" Next: {steps[0]}" if steps else ""),
                    QSystemTrayIcon.MessageIcon.Warning,
                )
            if self.banner:
                self.banner.close()
            self.banner = BannerProcess(event) if separate_banner() else Banner(event)
            self.banner.destroyed.connect(lambda *_, b=self.banner: setattr(self, "banner", None) if self.banner is b else None)
            self.banner.show()

    # Switches power saving as games and media apps start and stop. A failure is shown once until it works again
    def check_power(self):
        import power_saving

        try:
            power_saving.tick()
            self.power_error = ""
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            if str(e) != getattr(self, "power_error", "") and self.tray.isVisible():
                self.tray.showMessage(APP_NAME, f"Set power state couldn't switch the power mode: {e}", QSystemTrayIcon.MessageIcon.Warning)
            self.power_error = str(e)

    # Syncs every save now even when the timer would wait, but never while a game has its saves open
    def sync_saves_now(self):
        button = self.rows["save-sync"].sync_now
        if save_sync.playing() or save_sync.emulator_running():
            QMessageBox.information(self, APP_NAME, "Close the game first, since its saves are open while it runs.")
            return
        if "saves-now" in self.busy:
            return
        # A background sync that is already running holds the lock, and this one waits for it to finish
        proc = QProcess(self)
        self.busy["saves-now"] = proc
        button.setEnabled(False)
        button.setText("Syncing saves")
        self.show_status("Syncing every save with the shared folder")
        proc.finished.connect(lambda *_: self.saves_synced_now(proc))
        proc.errorOccurred.connect(lambda *_: self.saves_synced_now(proc))
        proc.start(PYTHON, [SAVE_SYNC, "sync"])

    def saves_synced_now(self, proc):
        if self.busy.get("saves-now") is not proc:
            return
        del self.busy["saves-now"]
        button = self.rows["save-sync"].sync_now
        button.setEnabled(True)
        button.setText("Sync all saves")
        out = bytes(proc.readAllStandardOutput()).decode(errors="replace").strip().splitlines()
        proc.deleteLater()
        try:
            report = json.loads(out[-1]) if out else None
        except ValueError:
            report = None
        self.show_status(sync_summary(report))
        self.check_conflicts()
        if save_sync.status()["conflicts"]:
            self.choose_saves()

    def check_conflicts(self):
        conflicts = save_sync.status()["conflicts"]
        count = len(conflicts)
        text = f"Choose which save to keep ({count})" if count == 1 else f"Choose which saves to keep ({count})"
        self.save_conflicts.setText(text)
        self.save_conflicts.setVisible(bool(count))
        self.conflicts_action.setText(text)
        self.conflicts_action.setVisible(bool(count))
        new = set(conflicts) - self.conflicts_seen
        if new and sync_notices.is_on() and self.notifier.gdbus:
            names = ", ".join(sorted(save_name(k) for k in new))
            text = f"Two PCs changed the same save: {names}. Both copies are kept until you choose one."
            self.notifier.show(sync_notices.notice("conflicts", "Choose which save to keep", text, buttons=[("choose", "Choose saves")]))
        elif new and self.tray.isVisible():
            names = ", ".join(sorted(save_name(k) for k in new))
            self.tray.showMessage(
                APP_NAME,
                f"Two PCs changed the same save: {names}. Both copies are kept until you choose one in HTPC Suite.",
                QSystemTrayIcon.MessageIcon.Warning,
            )
        self.conflicts_seen = set(conflicts)

    # Shows save sync and the game downloads as notifications while the checkbox under save sync is on
    def check_notices(self):
        if not sync_notices.is_on():
            return
        progress = save_sync.read_json(save_sync.PROGRESS)
        alive = bool(progress) and not progress.get("done") and save_sync.pid_alive(progress.get("pid", 0))
        stream = rom_stream.read_json(rom_stream.STATUS)
        # The copy service writes its status every 2 s, so an old one belongs to a service that stopped
        if time.time() - stream.get("time", 0) > 30:
            stream = {}
        reminded = sync_notices.read_reminded()
        before = dict(reminded)
        notices = self.notice_watcher.tick(time.time(), progress, alive, stream, sync_notices.account_unsynced(), save_sync.playing(), reminded)
        if reminded != before:
            sync_notices.write_reminded(reminded)
        for n in notices:
            self.notifier.show(n)
        button = getattr(self.rows.get("save-sync"), "show_unsynced", None)
        if button is not None:
            count = len(sync_notices.details()[0])
            button.setText(f"Show sync status ({count})" if count else "Show sync status")

    def notice_button(self, key, button):
        if button == "details":
            SyncStatus.open(self)
        elif button == "sync":
            self.sync_saves_now()
        elif button == "choose":
            self.choose_saves()
        elif button in ("pause", "resume"):
            if button == "pause":
                rom_stream.PAUSED.touch()
            else:
                rom_stream.PAUSED.unlink(missing_ok=True)

    def choose_saves(self):
        if SaveConflicts(self).exec() == QDialog.DialogCode.Accepted:
            self.check_conflicts()
            self.sync_saves()

    # Games a full scan no longer finds wait here, since a link only goes once someone confirms it
    def check_removals(self):
        links = rom_links.removals()
        if links:
            self.remove_games.setText(f"Review {len(links)} missing game{'s' if len(links) != 1 else ''}")
            if len(links) > self.removals_seen and self.tray.isVisible():
                self.tray.showMessage(APP_NAME, "Some games are no longer in the shared folder. Open HTPC Suite to review them.", app_icon())
        self.removals_seen = len(links)
        self.remove_games.setVisible(bool(links) and "removals" not in self.busy)

    # Game files that can not get a shortcut keep a button until it is selected or the files are replaced
    # The tray warns once about each file and a file that fails again brings the button back
    def check_bad_files(self):
        import game_list
        import steam_games

        files = game_list.problems()
        n = len(files)
        self.bad_files.setText(f"{n} game file{'s' if n != 1 else ''} can't be added to Steam")
        state = steam_games.read_json(steam_games.WARNED)
        dismissed = set(state.get("dismissed", []))
        self.bad_files.setVisible(bool(set(files) - dismissed))
        warned = state.get("files", [])
        new = [os.path.basename(f) for f in files if f not in warned]
        if new and not self.tray.isVisible():
            return
        if new:
            names = ", ".join(new[:3]) + (" and more" if len(new) > 3 else "")
            self.tray.showMessage(APP_NAME, f"Can't be added to Steam: {names}. Open HTPC Suite to see why.", QSystemTrayIcon.MessageIcon.Warning)
        if sorted(files) != warned:
            steam_games.write_json(steam_games.WARNED, {"files": sorted(files), "dismissed": sorted(dismissed & set(files))})

    def show_bad_files(self):
        import game_list
        import steam_games

        fix = "Replace each one with a working copy or delete it, and then select Update shared game list."
        self.show_status("\n".join([*game_list.problem_lines(), fix]))
        state = steam_games.read_json(steam_games.WARNED)
        steam_games.write_json(steam_games.WARNED, {**state, "dismissed": sorted(game_list.problems())})
        self.bad_files.hide()

    def pick_removals(self):
        picker = RemoveGames(self, rom_links.removals())
        links = picker.checked() if picker.exec() == QDialog.DialogCode.Accepted else []
        if not links or "removals" in self.busy:
            return
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.busy["removals"] = proc
        self.remove_games.hide()
        self.follow(proc, "Backing up and removing links...")
        proc.finished.connect(lambda code, _status: self.removals_done(proc, code))
        proc.errorOccurred.connect(lambda _err: self.removals_done(proc, -1))
        proc.start(PYTHON, ["-u", ROM_LINKS, "--remove", *links])

    def removals_done(self, proc, code):
        if self.busy.get("removals") is not proc:
            return
        del self.busy["removals"]
        lines = [l for l in self.all_output(proc).splitlines() if l.strip()]
        self.show_status("Finished removing links" if code == 0 else (lines[-1] if lines else proc.errorString()))
        proc.deleteLater()
        self.check_removals()

    def add_new_games(self):
        import steam_games

        if steam_games.pending():
            self.pick_games()
        elif not steam_games.new_accounts() and (gone := steam_games.gone()):
            self.ask_deleted(sorted({t for titles in gone.values() for t in titles.values()}, key=str.lower))
        else:
            self.write_shortcuts(
                "Adding the games to the new Steam account...",
                "Games added to the new Steam account",
                "Couldn't add the games to the new Steam account",
            )

    # Asks once about games deleted in Steam, and remembers the answer on this PC
    def ask_deleted(self, titles):
        import steam_games

        box = DeletedGames(self, titles)
        box.exec()
        if box.clickedButton() is box.back:
            self.write_shortcuts("Putting the games back in Steam...", "Games put back in Steam", "Couldn't put the games back", ["put-back"])
        elif box.clickedButton() is box.leave:
            steam_games.leave_out()
            self.check_pending()

    # Finds every game and save on the shared folder and writes the lists all PCs read
    def update_game_list(self):
        if "game-list" in self.busy:
            return
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.busy["game-list"] = proc
        self.rows["steam-games"].list_games.setEnabled(False)
        self.follow(proc, "Updating the shared game list...")
        proc.finished.connect(lambda code, _status: self.game_list_updated(proc, code))
        proc.errorOccurred.connect(lambda _err: self.game_list_updated(proc, -1))
        proc.start(PYTHON, ["-u", GAME_LIST])

    def game_list_updated(self, proc, code):
        if self.busy.get("game-list") is not proc:
            return
        del self.busy["game-list"]
        self.rows["steam-games"].list_games.setEnabled(True)
        text = self.all_output(proc)
        proc.deleteLater()
        self.show_status(text if code == 0 else text or f"Couldn't update the shared game list: {proc.errorString()}")
        self.check_bad_files()

    # Offers the games without a Steam shortcut and adds only the ones picked, with their art
    def pick_games(self):
        import steam_games

        try:
            games = steam_games.missing()
            bare = steam_games.artless()
        except (OSError, ValueError) as e:
            self.show_status(f"Couldn't look for games without Steam shortcuts: {e}")
            return
        if not games and bare:
            n = f"{len(bare)} game{'s' if len(bare) != 1 else ''}"
            self.write_shortcuts(
                f"Filling in the missing art of {n}...", "Missing game art filled in", "Couldn't fill in the missing game art", ["add"]
            )
            return
        if not games:
            self.show_status(self.games_without_shortcuts() or "Every game already has a Steam shortcut and art")
            return
        picker = AddGames(self, games)
        titles = picker.checked() if picker.exec() == QDialog.DialogCode.Accepted else []
        if titles:
            n = f"{len(titles)} game{'s' if len(titles) != 1 else ''}"
            self.write_shortcuts(f"Adding {n} to Steam...", f"{n} added to Steam", "Couldn't add the games to Steam", ["add", *titles])

    # Why games can't get a shortcut yet, and how old the shared game list is once that matters
    def games_without_shortcuts(self):
        import game_list
        import steam_games

        try:
            rows = [(t, why) for t, _, why in steam_games.results() if why and why not in steam_games.QUIET]
            shared = game_list.local()
        except (OSError, ValueError) as e:
            return f"Couldn't check which games have no Steam shortcut: {e}"
        lines = steam_games.skipped_lines(rows) + game_list.problem_lines(shared)
        if shared and (days := game_list.age_days(shared)) >= game_list.OLD_DAYS:
            lines.append(f"The shared game list is {days:.0f} days old. Select Update shared game list to refresh it.")
        return "\n".join(lines)

    def scan_games(self):
        if "scan" in self.busy:
            return
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.busy["scan"] = proc
        self.rows["steam-games"].scan.setEnabled(False)
        self.follow(proc, "Looking for new games...")
        proc.finished.connect(lambda code, _status: self.games_scanned(proc, code))
        proc.errorOccurred.connect(lambda _err: self.games_scanned(proc, -1))
        proc.start(PYTHON, ["-u", ROM_LINKS, "--scan"])

    def games_scanned(self, proc, code):
        if self.busy.get("scan") is not proc:
            return
        del self.busy["scan"]
        self.rows["steam-games"].scan.setEnabled(True)
        lines = [l for l in self.all_output(proc).splitlines() if l.strip()]
        proc.deleteLater()
        if code != 0:
            self.show_status(f"Couldn't look for new games: {lines[-1] if lines else proc.errorString()}")
            return
        self.pick_games()

    def fill_in_art(self):
        self.write_shortcuts("Filling in missing game art...", "Missing game art filled in", "Couldn't fill in the missing game art")

    # HTPC Settings hands these commands on, since Steam can't close while it runs this window
    def leave_to_steam(self, argv, stdin=""):
        return False

    # Writes every shortcut and fetches any missing art, which closes Steam for a moment
    def write_shortcuts(self, heading, done, failed, args=("apply",)):
        if "shortcuts" in self.busy or self.leave_to_steam([STEAM_GAMES, *args]):
            return
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.busy["shortcuts"] = proc
        self.add_games.setEnabled(False)
        self.rows["steam-games"].fill_art.setEnabled(False)
        self.follow(proc, heading)
        proc.finished.connect(lambda code, _status: self.shortcuts_written(proc, code, done, failed))
        proc.errorOccurred.connect(lambda _err: self.shortcuts_written(proc, -1, done, failed))
        proc.start(PYTHON, ["-u", STEAM_GAMES, *args])

    # Shows the output of a running command under its heading in the status as lines arrive
    def follow(self, proc, heading):
        proc.output = b""

        def read():
            proc.output += bytes(proc.readAll())
            self.show_status(heading + "\n" + proc.output.decode(errors="replace").strip())

        self.show_status(heading)
        proc.readyReadStandardOutput.connect(read)

    @staticmethod
    def all_output(proc):
        return (proc.output + bytes(proc.readAll())).decode(errors="replace").strip()

    def shortcuts_written(self, proc, code, done, failed):
        if self.busy.get("shortcuts") is not proc:
            return
        del self.busy["shortcuts"]
        self.rows["steam-games"].fill_art.setEnabled(True)
        import steam_games

        lines = [l for l in self.all_output(proc).splitlines() if l.strip()]
        if code == 0 and steam_games.key_rejected():
            done = f"{done} with only the art already on this PC. {steam_games.REJECTED_TEXT}"
        self.show_status(done if code == 0 else f"{failed}: {lines[-1] if lines else proc.errorString()}")
        proc.deleteLater()
        self.check_pending()

    # The checks run winget and reach the network, so they run off the window's thread and clicks keep working meanwhile
    def refresh(self, check_suite=False):
        if self.probing:
            self.probe_again = bool(self.probe_again) or check_suite
            return
        self.probing = True

        def work():
            result = {"check_suite": check_suite}
            try:
                result["states"] = core.all_states()
                # While checks are paused, only updates that a check by hand found stay listed until they are installed
                look = check_suite or not core.updates_paused()
                result["behind"] = core.outdated() if look else core.outdated() & self.behind if self.behind else set()
                if check_suite:
                    try:
                        result["suite"] = core.suite_behind()
                    except core.SuiteError as e:
                        result["suite_error"] = str(e)
                    result["add_ons"], result["add_on_problems"] = core.add_ons_behind()
            except Exception as e:  # anything that breaks a probe is shown rather than ending the thread silently
                result["error"] = str(e)
            self.probe.finished.emit(result)

        threading.Thread(target=work, daemon=True).start()

    def restart_services(self):
        if "restart-services" in self.busy:
            return
        cache = os.path.ismount(rom_stream.MOUNT)
        if cache:
            rom_stream.RESTART.touch()
        later = " The game cache restarts once no game is open." if cache else ""
        proc = QProcess(self)
        self.busy["restart-services"] = proc
        self.show_status("Restarting services...")

        def done(code):
            if self.busy.get("restart-services") is not proc:
                return
            del self.busy["restart-services"]
            error = bytes(proc.readAllStandardError()).decode(errors="replace").strip()
            said = bytes(proc.readAllStandardOutput()).decode(errors="replace").strip()
            self.show_status(
                ("Services restarted." if code == 0 else f"Couldn't restart every service: {error or proc.errorString()}")
                + (f" {said}." if said else "")
                + later
            )
            proc.deleteLater()
            self.refresh()

        proc.finished.connect(lambda code, _status: done(code))
        proc.errorOccurred.connect(lambda _err: done(-1))
        # The shared ROM folder mounts as a system unit, and its reconnect unit brings back an automount that gave up.
        # The suite's polkit rule lets this user start that one unit without a password
        heal = "systemctl start --no-ask-password htpc-share-heal.service || code=$?; " if os.path.exists(core.HELPER) else ""
        proc.start("bash", ["-c", f'code=0; systemctl --user try-restart "$@" || code=$?; {heal}exit $code', "restart", *SERVICES])

    def check_channels(self):
        self.channels_checked.finished.emit({name: core.channel_released(name) for name in core.CHANNELS})

    # A channel with no release stays in the list dimmed, so selecting it can say why it can't be used
    def show_released(self, released):
        self.released = released
        dim = self.palette().color(self.palette().ColorGroup.Disabled, self.palette().ColorRole.Text)
        for index, name in enumerate(core.CHANNELS):
            if released[name] is False:
                self.channel.setItemData(index, dim, Qt.ItemDataRole.ForegroundRole)
                self.channel.setItemData(index, "No release available", Qt.ItemDataRole.ToolTipRole)

    def change_channel(self, index):
        name = list(core.CHANNELS)[index]
        if self.released.get(name) is False:
            self.channel.setCurrentIndex(list(core.CHANNELS).index(core.update_channel()))
            QMessageBox.warning(
                self, APP_NAME, f"No {name.capitalize()} release is available yet, so this PC stays on {core.update_channel().capitalize()}."
            )
            return
        core.set_update_channel(name)
        self.check_updates()

    def timed_check(self):
        if not core.updates_paused():
            self.refresh(check_suite=True)

    # Pausing also takes away what was already found, and turning checks back on looks right away
    def pause_updates(self, on):
        core.pause_updates(on)
        if on:
            self.suite_behind, self.add_ons_behind, self.behind = 0, {}, set()
            self.update_suite.hide()
            self.show_status("Update checks are paused")
            self.refresh()
        else:
            self.check_updates()

    def check_updates(self):
        self.show_window(refresh=False)
        self.show_status("Checking for updates...")
        self.refresh(check_suite=True)

    def probed(self, result):
        self.probing = False
        if "error" in result:
            self.show_status(f"Couldn't check which parts are on: {result['error']}")
        else:
            self.states, self.behind = result["states"], result["behind"]
            for c in core.AVAILABLE:
                if c.key not in self.busy:
                    self.show_state(c, self.states[c.key])
            self.show_checklist()
            # The tray app and HTPC Settings share the choice
            self.pause.setChecked(core.updates_paused())
            names = [core.BY_KEY[k].name for k in sorted(self.behind)]
            self.update_all.setText(f"Update {len(names)} part{'s' if len(names) != 1 else ''}: {', '.join(names)}")
            self.update_all.setEnabled(not self.updating())
            self.update_all.setVisible(bool(names))
            if self.status.text() == "Checking which parts are on...":
                self.show_status("")
            if result["check_suite"]:
                self.suite_behind, self.add_ons_behind = result.get("suite", 0), result["add_ons"]
                self.show_check(names, result.get("suite_error"), result["add_on_problems"])
            self.show_updates()
        again, self.probe_again = self.probe_again, None
        if again is not None:
            self.refresh(again)

    # Lists the setup steps still to do until every one is on, each a link to its part
    def show_checklist(self):
        steps = core.setup_steps(self.states)
        left = [c for c, done in steps if not done]
        self.checklist.setVisible(bool(left))
        lines = [f'{"✔" if done else "○"} <a href="{c.key}">{html.escape(c.name)}</a>' for c, done in steps]
        self.checklist.setText(f"<b>Set up this PC</b> ({len(steps) - len(left)} of {len(steps)} done)<br>" + "<br>".join(lines))

    def suite_updates(self):
        suite = self.suite_behind
        return ([f"HTPC Suite ({suite} new change{'s' if suite != 1 else ''})"] if suite else []) + list(self.add_ons_behind.values())

    def show_check(self, names, suite_error, add_on_problems):
        suite = self.suite_updates()
        self.update_suite.setText(f"Update {' and '.join(suite)}")
        self.update_suite.setEnabled(not self.updating())
        self.update_suite.setVisible(bool(suite))
        found = suite + names
        text = f"Updates available: {', '.join(found)}" if found else "Everything is up to date"
        if suite_error:
            text += f". Couldn't check for HTPC Suite updates: {suite_error}"
        for problem in add_on_problems:
            text += f". {problem}"
        self.show_status(text)

    # Swaps the tray icon while anything has an update and sends one notification for each new one
    def show_updates(self):
        found = self.suite_updates() + [core.BY_KEY[k].name for k in sorted(self.behind)]
        keys = ({"suite"} if self.suite_behind else set()) | {f"add-on {key}" for key in self.add_ons_behind} | self.behind
        self.update_now.setText(f"Update now: {', '.join(found)}" if len(found) < 4 else f"Update now ({len(found)} updates)")
        self.update_now.setVisible(bool(found))
        self.update_now.setEnabled(not self.updating())
        # HTPC Settings shows the same list
        core.write_json(core.SHARE / "updates.json", {"found": found, "time": time.time()})
        self.tray.setIcon(update_icon() if found else app_icon())
        self.tray.setToolTip(f"{APP_NAME}: updates available for {', '.join(found)}" if found else APP_NAME)
        if keys - self.notified and self.tray.isVisible():
            self.tray.showMessage(
                APP_NAME, f"Updates are ready for {', '.join(found)}. To install them, right-click the tray icon and select Update now.", app_icon()
            )
        # The same news over Big Picture, which hides Windows notifications. check_game shows it once Steam is in front
        if keys - self.notified:
            self.update_banner_due = found
        elif not found:
            self.update_banner_due = None
        self.notified = keys

    def updating(self):
        return any(k in self.busy for k in ("update-all", "update", "suite"))

    # The one click update from the tray menu, which runs without opening the window
    def update_everything(self):
        if self.updating() or not confirm_updates(self, sorted(self.behind)):
            return
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.busy["update-all"] = proc
        self.update_now.setEnabled(False)
        self.update_all.setEnabled(False)
        self.update_suite.setEnabled(False)
        self.tray.setToolTip(f"{APP_NAME}: updating...")
        self.show_status("Updating everything...")
        proc.finished.connect(lambda code, _status: self.updated_everything(proc, code))
        proc.errorOccurred.connect(lambda _err: self.updated_everything(proc, -1))
        proc.start(PYTHON, [CLI, "--update-all", "--confirmed"])

    def updated_everything(self, proc, code):
        if self.busy.get("update-all") is not proc:
            return
        del self.busy["update-all"]
        lines = [l for l in bytes(proc.readAll()).decode(errors="replace").splitlines() if l.strip()]
        # Every part that failed, since the last line is often the installer starting, which hid the failures before it
        problems = [l for l in lines if l.startswith("Couldn't")]
        text = "\n".join(lines) if code == 0 else ("\n".join(problems) or (lines[-1] if lines else f"Couldn't update: {proc.errorString()}"))
        self.show_status(text)
        if self.tray.isVisible():
            self.tray.showMessage(APP_NAME, text or "Everything is up to date", app_icon() if code == 0 else QSystemTrayIcon.MessageIcon.Warning)
        self.update_all.setEnabled(True)
        self.update_suite.setEnabled(True)
        proc.deleteLater()
        self.refresh(check_suite=True)

    def run_suite_update(self):
        if self.updating():
            return
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.busy["suite"] = proc
        self.update_suite.setEnabled(False)
        self.show_status("Updating HTPC Suite...")
        proc.finished.connect(lambda code, _status: self.suite_updated(proc, code))
        proc.errorOccurred.connect(lambda _err: self.suite_updated(proc, -1))
        proc.start(PYTHON, [CLI, "--update-suite"])

    def suite_updated(self, proc, code):
        if self.busy.get("suite") is not proc:
            return
        del self.busy["suite"]
        lines = [l for l in bytes(proc.readAll()).decode(errors="replace").splitlines() if l.strip()]
        self.show_status(lines[-1] if lines else ("HTPC Suite updated" if code == 0 else f"Couldn't update HTPC Suite: {proc.errorString()}"))
        self.update_suite.setEnabled(True)
        proc.deleteLater()

    # Runs the update for the given parts and the Steam shortcut check that follows it
    def update_parts(self, keys):
        if self.updating() or not keys or not confirm_updates(self, keys):
            return
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.busy["update"] = proc
        self.update_all.setEnabled(False)
        self.show_status(f"Updating {', '.join(core.BY_KEY[k].name for k in keys)}...")
        proc.finished.connect(lambda code, _status: self.updated(proc, code))
        proc.errorOccurred.connect(lambda _err: self.updated(proc, -1))
        proc.start(PYTHON, [CLI, "--update", ",".join(keys), "--confirmed"])

    def updated(self, proc, code):
        if self.busy.get("update") is not proc:
            return
        del self.busy["update"]
        lines = [l for l in bytes(proc.readAll()).decode(errors="replace").splitlines() if l.strip()]
        self.show_status("\n".join(lines) if code == 0 else (lines[-1] if lines else f"Couldn't update: {proc.errorString()}"))
        proc.deleteLater()
        self.refresh()

    def show_state(self, c, enabled):
        busy = c.key in self.busy
        self.rows[c.key].show_state(enabled, busy, c.key in self.behind)
        action = self.tray_actions.get(c.key)
        if action:
            action.setChecked(enabled)
            action.setEnabled(not busy)

    def toggle(self, c, enable, params=None):
        if c.key in self.busy:
            return
        if enable and c.program and c.key in self.behind:
            self.update_parts([c.key])
            return
        change = core.existing_change(c, "enable" if enable else "disable")
        verb = "Uninstall" if not enable and c.program else "Turn on" if enable else "Turn off"
        keep = "Keep it on" if not enable and c.key in core.SHARE_SETUP_LOSS else None
        if (change or verb == "Uninstall") and not confirm(self, f"{verb} {c.name}?", change or "Your settings for it are kept.", verb, keep):
            self.show_state(c, self.states.get(c.key, False))
            return
        first = enable and core.needed_first(c)
        if first:
            if confirm(
                self,
                f"Turn on {first.name} first?",
                f"{c.name} needs {first.name}, which {first.description[0].lower()}{first.description[1:]}.",
                f"Turn on {first.name}",
            ):
                self.toggle(first, True)
            self.show_state(c, self.states.get(c.key, False))
            return
        if params is None and enable and c.params:
            params = ask_params(self, c)
            if params is None:
                self.show_state(c, self.states.get(c.key, False))
                return
        flag = "--enable" if enable else "--disable"
        command = [CLI, flag, c.key, "--params-stdin", "--confirmed"]
        if c.key in core.CLOSES_STEAM and self.leave_to_steam(command, json.dumps(params or {})):
            self.show_state(c, self.states.get(c.key, False))
            return
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.busy[c.key] = proc
        # A switch left busy with no step running can't be selected again until the suite restarts
        try:
            self.show_state(c, enable)
            verbs = ("Installing", "Uninstalling") if c.program else ("Turning on", "Turning off")
            self.follow(proc, f"{verbs[0] if enable else verbs[1]} {c.name}...")
            if c.program:
                turn = self.rows[c.key].show_turn
                proc.readyReadStandardOutput.connect(lambda: turn(enable, core.waits_for_turn(proc.output.decode(errors="replace"))))
            proc.finished.connect(lambda code, _status: self.done(c, enable, proc, code))
            proc.errorOccurred.connect(lambda _err: self.done(c, enable, proc, -1))
            proc.start(PYTHON, ["-u", *command])
            proc.write(json.dumps(params or {}).encode())
            proc.closeWriteChannel()
        except Exception as e:  # noqa: BLE001 whatever stops the step from starting is shown and the switch freed
            del self.busy[c.key]
            self.show_status(f"Couldn't change {c.name}: {e}")
            self.show_state(c, self.states.get(c.key, False))

    def done(self, c, enable, proc, code):
        if self.busy.get(c.key) is not proc:
            return
        del self.busy[c.key]
        output = core.without_turns(self.all_output(proc))
        # The command checks the new state itself and fails when it did not stick, so its exit code is enough here
        if code == 0:
            self.show_status(output or c.name)
            self.states[c.key] = enable
        else:
            lines = [l for l in output.splitlines() if l.strip()]
            reason = lines.pop() if lines else proc.errorString() or f"exit code {code}"
            lines.append(reason if reason.startswith("Couldn't") else f"Couldn't change {c.name}: {reason}")
            self.show_status("\n".join(lines))
        self.show_state(c, self.states.get(c.key, False))
        proc.deleteLater()
        self.refresh()

    def show_window(self, refresh=True):
        if refresh:
            self.refresh()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    # Windows sends a click and then a double click for one double click, so a double click only ever opens the window
    def tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.hide() if self.isVisible() else self.show_window()
        elif reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.show_window()

    def closeEvent(self, event):
        if self.quitting or not self.tray_available:
            event.accept()
            QApplication.quit()
            return
        event.ignore()
        self.hide()
        if not self.told_tray:
            self.told_tray = True
            self.tray.showMessage(
                APP_NAME,
                "HTPC Suite is still running in the system tray. On Windows, it might be under Show hidden icons. To close it, select Close HTPC Suite.",
                app_icon(),
            )

    def quit(self):
        self.quitting = True
        import power_saving

        try:
            power_saving.release()
        except (OSError, subprocess.SubprocessError):
            pass
        self.tray.hide()
        QApplication.quit()


# One line about how a sync went, from the report save_sync.py prints
def sync_summary(report):
    if not report:
        return "Save sync is busy or could not run, so try again in a minute"
    if report.get("offline"):
        return "The shared folder is out of reach, so saves will sync once it is back"
    if report.get("errors"):
        return f"Save sync: {report['errors'][-1]}"
    parts = [f"{len(report[k])} {word}" for k, word in (("pulled", "brought in"), ("pushed", "sent"), ("conflicts", "to choose")) if report.get(k)]
    return f"Saves: {', '.join(parts)}" if parts else "Saves are up to date"


def save_name(key):
    name, rel = key.split("/", 1)
    return f"{rel.rsplit('/', 1)[-1]} ({name})"


def when(seconds):
    import datetime

    return datetime.datetime.fromtimestamp(seconds).strftime("%b %d, %I:%M %p").replace(" 0", " ")


def size_text(size):
    return f"{size / (1 << 30):.1f} GB" if size >= 1 << 30 else f"{size / (1 << 20):.0f} MB"


def playtime_text(minutes):
    if not minutes:
        return "Not played"
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"


# Tiles of the tall Steam art with the name and size underneath, six across
TILE = QSize(120, 180)
TILE_CELL = QSize(140, 252)
TILE_COLUMNS = 6


def check_all(games, state):
    for i in range(games.count()):
        games.item(i).setCheckState(state)


class DeletedGames(QMessageBox):
    def __init__(self, parent, titles):
        super().__init__(parent)
        one = len(titles) == 1
        self.setWindowTitle("Games deleted in Steam")
        self.setText(f"{titles[0]} was deleted in Steam." if one else f"{len(titles)} games were deleted in Steam.")
        names = "" if one else ", ".join(titles[:8]) + (" and more" if len(titles) > 8 else "") + ".\n\n"
        files = "The game file and saves are" if one else "The game files and saves are"
        self.setInformativeText(f"{names}{files} still there. You can add left out games later with Manual scan.")
        self.back = self.addButton("Put back", QMessageBox.ButtonRole.AcceptRole)
        self.leave = self.addButton("Leave out", QMessageBox.ButtonRole.DestructiveRole)
        self.setDefaultButton(self.addButton("Ask later", QMessageBox.ButtonRole.RejectRole))


# A checklist of the games without a Steam shortcut, all ticked to start
class AddGames(QDialog):
    def __init__(self, parent, games):
        super().__init__(parent)
        self.setWindowTitle("Add games to Steam")
        layout = QVBoxLayout(self)
        intro = QLabel(
            "These games have no Steam shortcut, and all of them are selected. Clear any you don't want to add. Steam closes for a moment while their "
            "shortcuts and art go in, then reopens in Big Picture."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.games = QListWidget()
        self.games.setObjectName("add-games")
        for title, new in games:
            item = QListWidgetItem(title + (" (new)" if new else ""))
            item.setData(Qt.ItemDataRole.UserRole, title)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            item.setToolTip("New on the shared folder" if new else "In the game list but not in Steam, for example after you removed it there")
            self.games.addItem(item)
        layout.addWidget(self.games, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Add to Steam")
        clear_all = buttons.addButton("Clear all", QDialogButtonBox.ButtonRole.ActionRole)
        clear_all.setObjectName("add-games-none")
        clear_all.clicked.connect(self.clear_all)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(460, 520)

    def clear_all(self):
        check_all(self.games, Qt.CheckState.Unchecked)

    def checked(self):
        items = (self.games.item(i) for i in range(self.games.count()))
        return [item.data(Qt.ItemDataRole.UserRole) for item in items if item.checkState() == Qt.CheckState.Checked]


# Sizes the dropdown column and the rows to the dropdowns at the current text size
def fit_boxes(table, boxes):
    sizes = []
    for box in boxes:
        box.ensurePolished()
        sizes.append(box.sizeHint())
    if sizes:
        table.setColumnWidth(1, max(size.width() for size in sizes) + 48)
        table.verticalHeader().setDefaultSectionSize(max(size.height() for size in sizes) + 4)


# Each Steam app with what power saving counts it as, where Default keeps the suite's own sorting
class PowerApps(QDialog):
    DEFAULTS = {"gaming": "Default (game)", "watching": "Default (media)", "idle": "Default (neither)", "steam": "Default (Steam game)"}

    def __init__(self, parent, apps, marks):
        import power_saving

        super().__init__(parent)
        self.setWindowTitle("Choose what each app counts as")
        layout = QVBoxLayout(self)
        intro = QLabel(
            "Set power state counts Switchfin as media, the games HTPC Suite added as games, and "
            "everything else as Steam games. Change any app here, such as a media app you added to Steam yourself."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.table = QTableWidget(len(apps), 2)
        self.table.setObjectName("power-apps")
        self.table.setHorizontalHeaderLabels(["App", "Counts as"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.boxes = {}
        for i, (appid, name, default) in enumerate(apps):
            self.table.setItem(i, 0, QTableWidgetItem(name))
            box = WheelSafeComboBox()
            box.setAccessibleName(f"{name} counts as")
            box.addItem(self.DEFAULTS.get(default, "Default"), None)
            for key, label in power_saving.APP_KINDS.items():
                box.addItem(label, key)
            box.setCurrentIndex(max(0, box.findData(marks.get(str(appid)))))
            self.table.setCellWidget(i, 1, box)
            self.boxes[appid] = box
        fit_boxes(self.table, self.boxes.values())
        layout.addWidget(self.table, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(520, 560)

    # What each app is set to, with None for Default
    def choices(self):
        return {appid: box.currentData() for appid, box in self.boxes.items()}


# Both screens or the bottom screen for each DS and 3DS game, over the Show both screens default
class PhoneGames(QDialog):
    LABELS = {"both": "Both screens", "bottom": "Bottom screen"}

    def __init__(self, parent, games, choices, both, touch=frozenset()):
        super().__init__(parent)
        self.setWindowTitle("Choose screens for each game")
        layout = QVBoxLayout(self)
        intro = QLabel(
            "Choose what the phone shows for each DS and 3DS game. Both screens suits games played by touch, with the "
            "phone held upright. Games on the touch list (touch-games.txt in the HTPC Suite folder on the game share) "
            "show both screens by default. A change applies the next time the game starts."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        if not games:
            none = QLabel("No DS or 3DS games are in Steam yet.")
            none.setWordWrap(True)
            layout.addWidget(none)
        self.table = QTableWidget(len(games), 2)
        self.table.setObjectName("phone-games")
        self.table.setHorizontalHeaderLabels(["Game", "Phone shows"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.boxes = {}
        default = f"Default ({self.LABELS['both' if both else 'bottom'].lower()})"
        touch_default = "Default (both screens, touch game)"
        for i, (name, title) in enumerate(games):
            self.table.setItem(i, 0, QTableWidgetItem(title))
            box = WheelSafeComboBox()
            box.setAccessibleName(f"{title} phone shows")
            box.addItem(touch_default if core.touch_key(name) in touch else default, None)
            for key, label in self.LABELS.items():
                box.addItem(label, key)
            box.setCurrentIndex(max(0, box.findData(choices.get(name))))
            self.table.setCellWidget(i, 1, box)
            self.boxes[name] = box
        fit_boxes(self.table, self.boxes.values())
        layout.addWidget(self.table, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(520, 560)

    # Each game's choice by ROM file name, with None for Default
    def choices(self):
        return {name: box.currentData() for name, box in self.boxes.items()}


# A checklist of links whose games are gone, with nothing selected so removing one is always a choice
class RemoveGames(QDialog):
    def __init__(self, parent, links):
        super().__init__(parent)
        self.setWindowTitle("Review missing games")
        layout = QVBoxLayout(self)
        intro = QLabel(
            "These games are no longer in the shared folder. Select the links to remove. "
            "HTPC Suite backs up their saves and Steam details first, and your saves stay where they are."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.games = QListWidget()
        self.games.setObjectName("remove-games")
        for link in links:
            item = QListWidgetItem(os.path.basename(link))
            item.setData(Qt.ItemDataRole.UserRole, link)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            item.setToolTip(link)
            self.games.addItem(item)
        layout.addWidget(self.games, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Remove links")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        select_all = buttons.addButton("Select all", QDialogButtonBox.ButtonRole.ActionRole)
        select_all.setObjectName("remove-games-all")
        select_all.clicked.connect(self.select_all)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(460, 520)

    def select_all(self):
        check_all(self.games, Qt.CheckState.Checked)

    def checked(self):
        items = (self.games.item(i) for i in range(self.games.count()))
        return [item.data(Qt.ItemDataRole.UserRole) for item in items if item.checkState() == Qt.CheckState.Checked]


# Streamed games as tiles, where the ones picked stay on this PC, most played first
class KeepGames(QDialog):
    sized = Signal(str, object)
    drawn = Signal(str, object)

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Choose games to keep")
        self.limit = rom_stream.limit_gb() << 30
        layout = QVBoxLayout(self)
        intro = QLabel(
            f"Select the games that stay on this PC so they play without the network. They count toward the "
            f"{rom_stream.limit_gb()} GB cache limit, and recently played games share the rest."
            if not core.WINDOWS
            else f"Select the games that stay on this PC so they play without the network. They're copied as soon as "
            f"you save and count toward the {rom_stream.limit_gb()} GB limit, and recently played games share the rest."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        status = rom_stream.read_json(rom_stream.STATUS)
        copying = {f"{g['system']}/{g['game']}": g["percent"] for g in status.get("games", [])}
        kept = {f"{k['system']}/{k['game']}": k["size"] for k in status.get("kept", [])}
        self.chosen = set(rom_stream.chosen())
        self.sizes = dict(kept)
        self.tiles = QListWidget()
        self.tiles.setObjectName("keep-games")
        self.tiles.setViewMode(QListWidget.ViewMode.IconMode)
        self.tiles.setIconSize(TILE)
        self.tiles.setGridSize(TILE_CELL)
        self.tiles.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.tiles.setMovement(QListWidget.Movement.Static)
        self.tiles.setWordWrap(True)
        self.tiles.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.tiles.itemClicked.connect(self.flip)
        QShortcut(QKeySequence(Qt.Key.Key_Space), self.tiles, lambda: self.flip(self.tiles.currentItem()))
        self.items, self.names, self.art = {}, {}, {}
        files = []
        for rel, minutes, name, art in rom_stream.steam_games_played():
            if rel in kept:
                where = "Kept" if rel in self.chosen else "Recently played"
            elif rel in copying:
                where = f"Copying, {copying[rel]}% done"
            else:
                where = "Plays from the shared folder" if core.WINDOWS else "Streams from the network"
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, rel)
            item.setToolTip(f"{name}\n{playtime_text(minutes)}\n{where}")
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
            self.tiles.addItem(item)
            self.items[rel], self.names[rel] = item, name
            self.art[rel] = None
            self.draw(rel)
            if art:
                files.append((rel, art))
        bar = self.tiles.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent)
        # Five tiles across at least, unless the screen itself is narrower
        screen = (parent.screen() if parent else None) or QApplication.primaryScreen()
        room = screen.availableGeometry().width() - 60 if screen else 1 << 20
        self.tiles.setMinimumWidth(min(5 * TILE_CELL.width() + bar + 2 * self.tiles.frameWidth() + 4, room))
        self.resize(TILE_COLUMNS * TILE_CELL.width() + bar + 2 * self.tiles.frameWidth() + 30, 640)
        layout.addWidget(self.tiles, 1)
        self.total = QLabel()
        self.total.setObjectName("keep-total")
        layout.addWidget(self.total)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.sized.connect(self.show_size)
        self.drawn.connect(self.show_art)
        self.update_total()
        self.stopped = False
        self.finished.connect(self.stop)
        missing = sorted((rel for rel in self.items if rel not in self.sizes), key=lambda rel: rel not in self.chosen)
        threading.Thread(target=self.measure, args=(missing,), daemon=True).start()
        threading.Thread(target=self.load_art, args=(files,), daemon=True).start()

    def stop(self):
        self.stopped = True

    # Sizes come from the share, which can be slow or away, so they fill in as they arrive
    def measure(self, rels):
        for rel in rels:
            if self.stopped:
                return
            try:
                size = sum(f[1] for f in rom_stream.files_of(rom_stream.SOURCE, rel))
            except OSError:
                size = None
            self.sized.emit(rel, size)

    # Art is read off the GUI thread as images, since a big library takes a moment to load
    def load_art(self, files):
        for rel, path in files:
            if self.stopped:
                return
            image = QImage(str(path))
            if not image.isNull():
                self.drawn.emit(rel, image.scaled(TILE, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def show_art(self, rel, image):
        self.art[rel] = QPixmap.fromImage(image)
        self.draw(rel)

    def show_size(self, rel, size):
        self.sizes[rel] = size
        self.draw(rel)
        self.update_total()

    # The art, or a plain card until it loads, with a frame and a check mark on games picked to keep
    def draw(self, rel):
        item = self.items[rel]
        size = self.sizes.get(rel)
        size = "..." if rel not in self.sizes else "Unknown" if size is None else size_text(size)
        item.setText("\n".join(self.name_lines(self.names[rel]) + [size]))
        tile = QPixmap(TILE)
        tile.fill(Qt.GlobalColor.transparent)
        p = QPainter(tile)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        art = self.art[rel]
        if art:
            p.drawPixmap((TILE.width() - art.width()) // 2, (TILE.height() - art.height()) // 2, art)
        else:
            p.fillRect(tile.rect(), self.palette().mid())
        if rel in self.chosen:
            accent = self.palette().highlight().color()
            p.setPen(QPen(accent, 6))
            p.drawRect(tile.rect().adjusted(3, 3, -3, -3))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(accent)
            p.drawEllipse(TILE.width() - 34, 8, 26, 26)
            p.setPen(QPen(self.palette().highlightedText().color(), 3))
            p.drawPolyline(QPolygon([QPoint(TILE.width() - 28, 21), QPoint(TILE.width() - 23, 27), QPoint(TILE.width() - 14, 15)]))
        p.end()
        item.setIcon(QIcon(tile))
        item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{self.names[rel]}, {'kept' if rel in self.chosen else 'not kept'}")

    # The name in at most two lines that fit under the art, so the size always shows below it
    def name_lines(self, name):
        fm, width = self.tiles.fontMetrics(), TILE_CELL.width() - 10
        lines = []
        for word in name.split():
            if lines and fm.horizontalAdvance(f"{lines[-1]} {word}") <= width:
                lines[-1] += f" {word}"
            else:
                lines.append(word)
        if len(lines) > 2:
            lines = [lines[0], " ".join(lines[1:])]
        return [fm.elidedText(line, Qt.TextElideMode.ElideRight, width) for line in lines]

    def flip(self, item):
        if item is None:
            return
        rel = item.data(Qt.ItemDataRole.UserRole)
        self.chosen ^= {rel}
        self.draw(rel)
        self.update_total()

    def checked(self):
        return [rel for rel in self.items if rel in self.chosen]

    def update_total(self, *_):
        picked = self.checked()
        used = sum(self.sizes.get(rel) or 0 for rel in picked)
        over = used > self.limit
        text = f"{len(picked)} game{'s' if len(picked) != 1 else ''} kept, {size_text(used)} of {size_text(self.limit)}"
        if any(rel not in self.sizes for rel in picked):
            text += ". Some sizes are still being checked"
        if over:
            text += ". Unpick some games or raise the cache limit to save"
        self.total.setText(text)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(not over)

    def save(self):
        # Chosen games the list does not show stay chosen
        rom_stream.set_chosen([rel for rel in self.chosen if rel not in self.items] + self.checked())
        self.accept()


# The folders and logs worth knowing about as group, name and path, for this platform
def important_paths():
    windows = core.WINDOWS
    suite_repo = core.read_json(core.SOURCE).get("repo")
    paths = [
        ("HTPC Suite", "Installed suite, its state and logs", core.SHARE),
        ("HTPC Suite", "Settings", core.CONFIG),
        ("HTPC Suite", "Suite git checkout", Path(suite_repo) if suite_repo else None),
        ("HTPC Suite", "Suite update log", core.UPDATE_LOG),
        ("HTPC Suite", "Parts turned on and off", core.parts_log()),
        ("Errors", "Popup history", steam_input_check.EVENTS),
        ("Errors", "Save sync log", save_sync.LOG),
    ]
    if windows:
        paths += [
            ("Errors", "Game launch log", steam_input_check.PLAY_LOG),
            ("Errors", "Steam Input log", steam_input_check.RESULTS),
            ("Errors", "L3 + R3 close log", steam_input_check.L3R3_LOG),
        ]
    else:
        paths += [
            ("Errors", "Game cache log", rom_stream.LOG),
        ]
    paths += [
        ("Games and saves", "Shared ROM folder", core.ROM_SHARE_LINK),
        ("Games and saves", "Shared saves", save_sync.REMOTE),
        ("Games and saves", "Save backups", save_sync.BACKUPS),
        ("Games and saves", "ROM link rules", core.CONFIG / "rom-links.toml"),
    ]
    if not windows:
        paths.append(("Games and saves", "Game cache", rom_stream.CACHE))
    for a in core.add_ons.ADD_ONS:
        paths += a.paths()
    return [(group, name, path) for group, name, path in paths if path is not None]


# A path link opens only on Ctrl+click so a plain click can still select the text to copy
def open_on_ctrl(url):
    if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier:
        QDesktopServices.openUrl(QUrl(url))


# Each path can be selected and copied, and Open shows the folder, or the folder holding a file
class SuitePaths(QDialog):
    window = None

    # Built again on every open so a log made since the last look no longer reads as not there yet
    @classmethod
    def open(cls, parent):
        if cls.window is not None:
            cls.window.deleteLater()
        cls.window = cls(parent.window())
        cls.window.show()
        cls.window.raise_()
        cls.window.activateWindow()

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Where things are")
        self.links = []
        self.resize(820, 560)
        body = QWidget()
        grid = QFormLayout(body)
        group = None
        for heading, name, path in important_paths():
            if heading != group:
                group = heading
                label = QLabel(heading)
                font = QFont(label.font())
                font.setBold(True)
                label.setFont(font)
                grid.addRow(label)
            row = QHBoxLayout()
            # A look inside the shared ROM folder hangs while its server is out of reach so those paths are not checked
            remote = path == core.ROM_SHARE_LINK or core.ROM_SHARE_LINK in path.parents
            if remote:
                note, folder, target = " (network share, not checked)", path, path
            else:
                there = path.exists()
                note = "" if there else " (not there yet)"
                folder = path if path.is_dir() else path.parent
                target = path if there else folder
            url = QUrl.fromLocalFile(str(target)).toString()
            shown = QLabel()
            self.links.append((shown, url, str(path), note))
            shown.setToolTip(f"Ctrl+click to open {target}")
            shown.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.LinksAccessibleByMouse)
            shown.setWordWrap(True)
            shown.linkActivated.connect(open_on_ctrl)
            row.addWidget(shown, 1)
            open_button = QPushButton("Open")
            open_button.setToolTip(f"Opens {folder}")
            open_button.setEnabled(remote or folder.exists())
            open_button.clicked.connect(lambda _=False, f=folder: QDesktopServices.openUrl(QUrl.fromLocalFile(str(f))))
            row.addWidget(open_button)
            grid.addRow(name, row)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        layout = QVBoxLayout(self)
        layout.addWidget(scroll, 1)
        close = QPushButton("Close")
        close.clicked.connect(self.hide)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(close)
        layout.addLayout(buttons)

        self.show_links(False)

    # Paths read as plain text and show as links while Ctrl is held
    def show_links(self, on):
        color = self.palette().link().color().name() if on else self.palette().windowText().color().name()
        line = "underline" if on else "none"
        for label, url, path, note in self.links:
            label.setText(f'<a href="{html.escape(url)}" style="color: {color}; text-decoration: {line}">{html.escape(path)}</a>{note}')
            label.setCursor(Qt.CursorShape.PointingHandCursor if on else Qt.CursorShape.IBeamCursor)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Control:
            self.show_links(True)
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Control:
            self.show_links(False)
        super().keyReleaseEvent(event)

    def changeEvent(self, event):
        if event.type() == QEvent.Type.ActivationChange and not self.isActiveWindow():
            self.show_links(False)
        super().changeEvent(event)


# One row per save both machines changed, with when each copy was last written
# Follows the save sync log while it's open, keeping to the end unless scrolled up to read something
class Changelog(QDialog):
    FILE = Path(__file__).with_name("CHANGELOG.md")
    window = None

    # Built again on every open so a tray left running through an update shows the new notes
    @classmethod
    def open(cls, parent):
        if cls.window is not None:
            cls.window.deleteLater()
        cls.window = cls(parent.window())
        cls.window.show()
        cls.window.raise_()
        cls.window.activateWindow()

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("What's new")
        self.resize(720, 560)
        layout = QVBoxLayout(self)
        self.text = QTextBrowser()
        self.text.setOpenExternalLinks(True)
        try:
            self.text.setMarkdown(self.FILE.read_text(encoding="utf-8"))
        except OSError:
            self.text.setPlainText("The changelog isn't on this PC yet. Updating the suite adds it.")
        layout.addWidget(self.text, 1)
        buttons = QHBoxLayout()
        buttons.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        buttons.addWidget(close)
        layout.addLayout(buttons)


class SyncLog(QDialog):
    LINES = 500
    window = None

    @classmethod
    def open(cls, parent):
        if cls.window is None:
            cls.window = cls(parent.window())
        cls.window.show()
        cls.window.raise_()
        cls.window.activateWindow()

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Save sync log")
        self.resize(720, 420)
        layout = QVBoxLayout(self)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.text.setFont(QFont("Consolas" if sys.platform == "win32" else "monospace"))
        layout.addWidget(self.text, 1)
        buttons = QHBoxLayout()
        folder = QPushButton("Open the log folder")
        folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(save_sync.LOG.parent))))
        buttons.addWidget(folder)
        buttons.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(self.hide)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self.seen = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.reload)
        self.timer.start(1000)
        self.reload()

    def showEvent(self, event):
        self.timer.start(1000)
        self.reload()
        super().showEvent(event)

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def reload(self):
        try:
            info = save_sync.LOG.stat()
            stamp = (info.st_size, info.st_mtime_ns)
        except OSError:
            stamp = None
        if stamp == self.seen:
            return
        self.seen = stamp
        try:
            lines = save_sync.LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-self.LINES :]
        except OSError:
            lines = ["Save sync hasn't written anything yet"]
        bar = self.text.verticalScrollBar()
        at_end = bar.value() >= bar.maximum() - 2
        self.text.setPlainText("\n".join(lines))
        if at_end:
            bar.setValue(bar.maximum())


# The games whose saves aren't synced, from the list save sync keeps while sync notices are on
class SyncStatus(QDialog):
    window = None

    @classmethod
    def open(cls, parent):
        if cls.window is None:
            cls.window = cls(parent.window())
        cls.window.fill()
        cls.window.show()
        cls.window.raise_()
        cls.window.activateWindow()

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Sync status")
        self.resize(560, 360)
        layout = QVBoxLayout(self)
        self.intro = QLabel()
        self.intro.setWordWrap(True)
        layout.addWidget(self.intro)
        self.body = QWidget()
        self.rows = QVBoxLayout(self.body)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.body)
        # Each game is a focus stop instead, so a controller moves one game per press
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        layout.addWidget(scroll, 1)
        buttons = QHBoxLayout()
        self.sync = QPushButton("Sync all saves")
        self.sync.clicked.connect(self.sync_all)
        buttons.addWidget(self.sync)
        buttons.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(self.hide)
        buttons.addWidget(close)
        layout.addLayout(buttons)

    def sync_all(self):
        window = self.parent()
        if hasattr(window, "sync_saves_now"):
            window.sync_saves_now()

    def fill(self):
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        who = save_sync.status()["account_name"]
        account = f"Saves for the Steam account {who}. " if who else ""
        if not sync_notices.is_on():
            self.intro.setText("Turn on Show sync notifications under save sync to keep track of the games that aren't synced.")
            self.rows.addStretch()
            return
        found, unsynced = sync_notices.details()
        checked = f"Last checked {when(unsynced['time'])}." if unsynced.get("time") else "Not checked yet."
        if unsynced.get("offline"):
            checked += " The shared folder couldn't be reached then."
        if not found:
            self.intro.setText(f"{account}Every game's saves are synced. {checked}")
        else:
            self.intro.setText(f"{account}These games have saves on this PC that aren't on the shared folder yet. {checked}")
        first = None
        for name, what, label, since in found:
            row = QWidget()
            row.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            line = QVBoxLayout(row)
            line.setContentsMargins(4, 4, 4, 4)
            text = QLabel(f"<b>{html.escape(name)}</b><br>{html.escape(what)}" + (f"<br>{label} {when(since)}" if since else ""))
            text.setWordWrap(True)
            line.addWidget(text)
            self.rows.addWidget(row)
            first = first or row
        self.setWindowTitle(f"Sync status ({len(found)})" if found else "Sync status")
        # Focus starts on the first game, so the list reads from the top and A never starts a sync by itself
        QTimer.singleShot(0, (first or self.sync).setFocus)
        self.rows.addStretch()


class SaveConflicts(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Choose which saves to keep")
        self.resize(560, 360)
        layout = QVBoxLayout(self)
        who = save_sync.status()["account_name"]
        intro = QLabel(
            (f"Saves for the Steam account {who}. " if who else "")
            + "This PC and another PC both changed these saves since they last synced. The copy you don't "
            "keep stays in the HTPC Suite save-backups folder for 30 days."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        everything = QHBoxLayout()
        for label, keep in (("Keep all from this PC", "here"), ("Use all shared copies", "shared")):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, keep=keep: self.pick_all(keep))
            everything.addWidget(b)
        everything.addStretch()
        layout.addLayout(everything)
        body = QWidget()
        rows = QVBoxLayout(body)
        for key, c in sorted(save_sync.status()["conflicts"].items()):
            rows.addWidget(self.row(key, c))
        rows.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)
        buttons = QHBoxLayout()
        buttons.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        layout.addLayout(buttons)

    def row(self, key, c):
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 4, 0, 4)
        text = QLabel(f"<b>{save_name(key)}</b><br>This PC: {when(c['here_time'])}<br>Shared: {when(c['shared_time'])}")
        text.setWordWrap(True)
        line.addWidget(text, 1)
        for label, keep in (("Keep this PC's", "here"), ("Use shared copy", "shared")):
            b = QPushButton(label)
            b.setObjectName(f"{keep}:{key}")
            b.clicked.connect(lambda _=False, keep=keep: self.pick([key], keep, row))
            line.addWidget(b)
        return row

    ASK_ALL = {"here": ("Keep this PC's copy of all {} saves?", "Keep all"), "shared": ("Use the shared copy of all {} saves?", "Use all")}

    def pick_all(self, keep):
        keys = list(save_sync.status()["conflicts"])
        title, verb = self.ASK_ALL[keep]
        if confirm(self, title.format(len(keys)), "The other copies go to the save-backups folder for 30 days.", verb):
            self.pick(keys, keep)

    def pick(self, keys, keep, row=None):
        try:
            save_sync.resolve_keys(keys, keep)
        except save_sync.SyncBusy as e:
            QMessageBox.information(self, APP_NAME, f"{e}.")
            return
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"Couldn't change that save: {e}")
            return
        if row is not None:
            row.hide()
        if not save_sync.status()["conflicts"]:
            self.accept()


# Asks before a change with a button named for the action and Cancel as the default
def confirm(parent, title, text, verb, keep=None):
    box = QMessageBox(QMessageBox.Icon.Warning, APP_NAME, title, parent=parent)
    box.setInformativeText(text)
    go = box.addButton(verb, QMessageBox.ButtonRole.DestructiveRole if keep else QMessageBox.ButtonRole.AcceptRole)
    stay = box.addButton(keep, QMessageBox.ButtonRole.RejectRole) if keep else box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(stay)
    box.setEscapeButton(stay)
    box.exec()
    return box.clickedButton() is go


# Updates that change programs or files from before HTPC Suite are listed and confirmed together
def confirm_updates(parent, keys):
    changes = [text for text in (core.existing_change(core.BY_KEY[k], "update") for k in keys) if text]
    return not changes or confirm(parent, "Update programs that were already installed?", "\n\n".join(changes), "Update")


# Adds a box's suggestions once they arrive, so a slow lookup never holds the dialog up
def fill_choices(dialog, box, choices):
    probe = Probe(dialog)

    def add(names):
        typed = box.currentText()
        box.addItems(names)
        box.setEditText(typed)

    probe.finished.connect(add)
    threading.Thread(target=lambda: probe.finished.emit(choices()), daemon=True).start()


def ask_params(parent, c):
    dialog = QDialog(parent)
    dialog.setWindowTitle(c.name)
    dialog.setMinimumWidth(560)
    form = QFormLayout(dialog)
    intro, problem_of = core.PARAM_FORMS.get(c.spec.params, ("", None))
    if intro:
        label = QLabel(intro)
        label.setWordWrap(True)
        form.addRow(label)
    edits = {}
    for p in c.params:
        if p.choices:
            box = WheelSafeComboBox()
            box.setEditable(True)
            edit = box.lineEdit()
            fill_choices(dialog, box, p.choices)
        else:
            box = edit = QLineEdit()
        edit.setObjectName(p.name)
        edit.setPlaceholderText(p.example)
        if p.secret:
            edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow(p.prompt, box)
        edits[p.name] = edit
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Turn on")
    error = QLabel()
    error.setWordWrap(True)
    error.setStyleSheet("color: #c42b1c")
    error.hide()
    form.addRow(error)

    # Fills the form from the htpc-share.zip that share-setup made on the PC with the games
    def use_share_file():
        path = QFileDialog.getOpenFileName(dialog, "Choose the share file", str(Path.home()), "Share files (*.zip)")[0]
        if not path:
            return
        password, entered = QInputDialog.getText(
            dialog, "Share file password", "Enter the password share-setup showed for this file.", QLineEdit.EchoMode.Password
        )
        if not entered:
            return
        try:
            details = core.read_share_file(path, password)
        except core.SuiteError as e:
            error.setText(str(e))
            error.show()
            return
        error.hide()
        for name, value in details.items():
            edits[name].setText(value)

    if c.spec.params == core.SHARE_PARAMS:
        share_file = QPushButton("Use a share file...")
        share_file.setToolTip("Fill in the details from the htpc-share.zip that share-setup made on the PC with the games")
        share_file.clicked.connect(use_share_file)
        form.insertRow(1 if intro else 0, share_file)

    # Keeps the dialog open with what was typed while the details have a problem
    def check():
        problem = problem_of and problem_of({f: e.text() for f, e in edits.items()})
        if problem:
            error.setText(problem)
            error.show()
        else:
            dialog.accept()

    buttons.accepted.connect(check)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    return {f: e.text() for f, e in edits.items()}


# Asks the running copy to show its window, or with b"check" to look for updates now, giving it a few seconds in case it
# is still starting. Returns whether a running copy got it
def show_running(message=b"show", tries=20):
    for _ in range(tries):
        socket = QLocalSocket()
        socket.connectToServer(INSTANCE_KEY)
        if socket.waitForConnected(250):
            socket.write(message)
            socket.waitForBytesWritten(500)
            socket.disconnectFromServer()
            return True
        time.sleep(0.25)
    return False


# What a message from another copy asks for. Anything else, like an older copy's, shows the window
def on_message(window, data):
    if data.strip() == b"check":
        window.timed_check()
    else:
        window.show_window()


def run(hidden):
    if core.WINDOWS:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    os.environ["HTPC_SUITE_ASKED_BY"] = "the suite window"
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setDesktopFileName("htpc-suite")
    app.setQuitOnLastWindowClosed(False)
    app.screen_fit = ScreenFit(app)
    # Only the copy holding the lock runs, and a lock whose process died is taken over, so two launches at once
    # or one during another's start up never leave two tray apps
    core.SHARE.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(core.SHARE / "tray.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        if not hidden:
            show_running()
        return 0
    QLocalServer.removeServer(INSTANCE_KEY)
    server = QLocalServer()
    server.listen(INSTANCE_KEY)
    window = Window(QSystemTrayIcon.isSystemTrayAvailable())
    if sys.stdin and sys.stdin.isatty():
        signal.signal(signal.SIGINT, lambda *_: window.quit())
        # Runs a Python no-op every quarter second during the Qt loop so pending Ctrl+C signals get handled
        ticker = QTimer()
        ticker.timeout.connect(lambda: None)
        ticker.start(250)

    def on_connection():
        socket = server.nextPendingConnection()
        socket.waitForReadyRead(1000)
        on_message(window, bytes(socket.readAll()))
        socket.deleteLater()

    server.newConnection.connect(on_connection)
    if not hidden or not window.tray_available:
        window.show()
    return app.exec()


if __name__ == "__main__" and sys.argv[1:2] == ["--banner"]:
    sys.exit(banner_main(json.loads(sys.argv[2])))
if __name__ == "__main__" and sys.argv[1:2] == ["--pair-code"]:
    sys.exit(pair_code_main())
