# What the HTPC Settings shortcut in Steam opens: every suite setting full screen, laid out like Big Picture's settings
# and driven by the controller. It holds the suite window's own rows, so each setting works as it does on the desktop
import contextlib
import functools
import math
import os
import shutil
import struct
import subprocess
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPoint, QPropertyAnimation, QRect, Qt, QTimer, QUrl  # noqa: E402
from PySide6.QtGui import QColor, QDesktopServices, QFont, QFontDatabase, QKeyEvent, QPainter, QPalette, QPen  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QAbstractButton,
    QAbstractItemView,
    QAbstractScrollArea,
    QAbstractSlider,
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

import steam_update  # noqa: E402
import suite_core as core  # noqa: E402
import suite_gui  # noqa: E402
from suite_common import read_json, write_json  # noqa: E402

TITLE = "HTPC Settings"
HERE = Path(__file__).resolve().parent
PREFS = core.SHARE / "settings-tv.json"
# The switch pictures and sound effects the window makes for itself
MADE = core.SHARE / "settings-tv"
# Big Picture's own colors, and a high contrast set with a yellow focus
THEMES = {
    "normal": {
        "background": "#1f232b",
        "sidebar": "#14171c",
        "line": "#2d323b",
        "text": "#ffffff",
        "dim": "#8b929a",
        "focus": "#3d4450",
        "focus_text": "#ffffff",
        "accent": "#1a9fff",
        "button": "#3a3f48",
        "field": "#32373f",
        "list": "#191c22",
        "chosen": "#2a2f38",
        "disabled": "#5c636c",
        "off": "#4b525c",
        "knob": "#c7cbd1",
        "border": "none",
        "ring": 3,
    },
    "contrast": {
        "background": "#000000",
        "sidebar": "#000000",
        "line": "#ffffff",
        "text": "#ffffff",
        "dim": "#ffffff",
        "focus": "#ffd400",
        "focus_text": "#000000",
        "accent": "#ffd400",
        "button": "#000000",
        "field": "#000000",
        "list": "#000000",
        "chosen": "#333333",
        "disabled": "#a0a0a0",
        "off": "#ffffff",
        "knob": "#000000",
        "border": "2px solid #ffffff",
        "ring": 5,
    },
}
# Pixel sizes on a 1080 line screen, scaled to the real screen and the chosen text size
BODY = 28
CAPTION = 23
HEADING = 46
SIDEBAR_TEXT = 30
TEXT_SIZES = {"Default": 1.0, "Large": 1.25, "Largest": 1.5}
REPEAT_AFTER_MS = 400
REPEAT_EVERY_MS = 120
MOVE_MS = 140
FADE_MS = 180
MOVES = steam_update.PAD_UP | steam_update.PAD_DOWN | steam_update.PAD_LEFT | steam_update.PAD_RIGHT
# Each sound as notes of frequency in hertz and length in milliseconds, with its loudness
SOUNDS = {
    "move": ([(1320, 30)], 0.12),
    "page": ([(1100, 40)], 0.14),
    "select": ([(880, 40), (1320, 70)], 0.16),
    "back": ([(660, 40), (440, 70)], 0.16),
    "on": ([(990, 40), (1480, 60)], 0.16),
    "off": ([(990, 40), (740, 60)], 0.16),
    "edge": ([(220, 60)], 0.18),
}
RATE = 44100


def read_prefs():
    saved = read_json(PREFS)
    size = saved.get("text_size")
    return {
        "text_size": size if size in TEXT_SIZES else "Default",
        "contrast": saved.get("contrast") is True,
        "reduce_motion": saved.get("reduce_motion") is True,
        "sounds": saved.get("sounds", True) is not False,
    }


@functools.cache
def font_family():
    families = set(QFontDatabase.families())
    for name in ("Motiva Sans", "Segoe UI", "Noto Sans", "Cantarell", "DejaVu Sans"):
        if name in families:
            return name
    return QApplication.font().family()


def write_tone(path, notes, loudness):
    frames = bytearray()
    for frequency, ms in notes:
        count = RATE * ms // 1000
        for n in range(count):
            fade = min(1.0, n / (RATE * 0.003)) * math.exp(-4.0 * n / count)
            frames += struct.pack("<h", int(32767 * loudness * fade * math.sin(2 * math.pi * frequency * n / RATE)))
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(bytes(frames))


def write_switches(theme):
    # A switch that is on keeps showing on a focus highlight of its own color
    same = theme["accent"] == theme["focus"]
    focused = (theme["focus_text"], theme["focus"]) if same else (theme["accent"], "#ffffff")
    for name, fill, knob, x in (
        ("on", theme["accent"], "#ffffff", 47),
        ("on-focus", *focused, 47),
        ("off", theme["off"], theme["knob"], 17),
    ):
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="34"><rect width="64" height="34" rx="17" fill="{fill}"/>'
            f'<circle cx="{x}" cy="17" r="13" fill="{knob}"/></svg>'
        )
        (MADE / f"{name}-{theme['accent'][1:]}.svg").write_text(svg, encoding="utf-8")


def style_sheet(scale, theme):
    def px(n):
        return f"{max(1, round(n * scale))}px"

    t = theme
    switch = [(MADE / f"{name}-{t['accent'][1:]}.svg").as_posix() for name in ("on", "off", "on-focus")]
    return f"""
    * {{ font-family: "{font_family()}"; font-size: {px(BODY)}; color: {t["text"]}; }}
    QWidget#shell, QDialog, QMessageBox, QScrollArea, QScrollArea > QWidget > QWidget, QStackedWidget {{
        background: {t["background"]};
    }}
    QWidget#sidebar, QWidget#footer {{ background: {t["sidebar"]}; }}
    QWidget#footer {{ border-top: 1px solid {t["line"]}; }}
    QLabel {{ background: transparent; }}
    QLabel#brand {{ font-size: {px(SIDEBAR_TEXT)}; font-weight: bold; padding: {px(28)} {px(28)} {px(16)} {px(28)}; }}
    QLabel#heading {{ font-size: {px(HEADING)}; font-weight: bold; padding: {px(40)} 0 {px(10)} 0; }}
    QLabel#notice, QLabel#help, QLabel#caption {{ color: {t["dim"]}; font-size: {px(CAPTION)}; }}
    QLabel#hints {{ font-size: {px(CAPTION)}; }}
    QFrame#rule {{ background: {t["line"]}; }}
    QPushButton {{
        background: {t["button"]}; border: {t["border"]}; border-radius: {px(6)}; padding: {px(14)} {px(26)};
        margin: {px(4)} {px(8)} {px(4)} 0; text-align: left;
    }}
    QWidget#sidebar QPushButton {{
        font-size: {px(SIDEBAR_TEXT)}; border: none; padding: {px(10)} {px(24)}; margin: 0 {px(14)};
        background: transparent; color: {t["dim"]};
    }}
    QWidget#sidebar QPushButton:checked {{ color: {t["text"]}; background: {t["chosen"]}; }}
    QPushButton:focus, QWidget#sidebar QPushButton:focus, QCheckBox:focus, QComboBox:focus, QSpinBox:focus,
    QLineEdit:focus, QToolButton:focus {{
        background: {t["focus"]}; color: {t["focus_text"]}; outline: none;
    }}
    QPushButton:disabled, QCheckBox:disabled {{ color: {t["disabled"]}; }}
    QCheckBox {{ spacing: {px(20)}; padding: {px(12)} {px(10)}; border-radius: {px(6)}; }}
    QCheckBox::indicator {{ width: {px(64)}; height: {px(34)}; }}
    QCheckBox::indicator:checked {{ image: url({switch[0]}); }}
    QCheckBox::indicator:unchecked {{ image: url({switch[1]}); }}
    QCheckBox::indicator:checked:focus {{ image: url({switch[2]}); }}
    QComboBox, QSpinBox, QLineEdit {{
        background: {t["field"]}; border: 1px solid {t["line"]}; border-radius: {px(6)}; padding: {px(10)} {px(18)};
        min-height: {px(44)};
    }}
    QComboBox QAbstractItemView {{
        background: {t["chosen"]}; selection-background-color: {t["focus"]}; selection-color: {t["focus_text"]};
    }}
    QListWidget, QTableWidget, QTextBrowser, QTextEdit, QPlainTextEdit {{
        background: {t["list"]}; border: 1px solid {t["line"]}; border-radius: {px(6)};
    }}
    QListWidget::item, QTableWidget::item {{ padding: {px(10)}; }}
    QListWidget::item:selected, QTableWidget::item:selected {{ background: {t["focus"]}; color: {t["focus_text"]}; }}
    QListWidget::indicator, QTableWidget::indicator {{ width: {px(30)}; height: {px(30)}; }}
    QToolButton {{ qproperty-iconSize: {px(40)} {px(40)}; padding: {px(8)}; border-radius: {px(6)}; background: transparent; }}
    QHeaderView::section {{ background: {t["sidebar"]}; border: none; padding: {px(8)}; }}
    QScrollBar:vertical {{ background: transparent; width: {px(10)}; }}
    QScrollBar::handle:vertical {{ background: {t["off"]}; border-radius: {px(5)}; min-height: {px(40)}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
    QToolTip {{ background: {t["sidebar"]}; color: {t["text"]}; border: 1px solid {t["line"]}; }}
    """


def focusable(widget, inside):
    if widget is not inside and not inside.isAncestorOf(widget):
        return False
    if not widget.isVisible() or not widget.isEnabled() or isinstance(widget, (QLabel, QScrollArea)):
        return False
    if isinstance(widget.parentWidget(), (QAbstractSpinBox, QComboBox)):
        return False
    return bool(widget.focusPolicy() & Qt.FocusPolicy.TabFocus)


# The controls of an area in reading order, top to bottom and then left to right
def in_order(inside):
    found = [widget for widget in inside.findChildren(QWidget) if focusable(widget, inside)]
    if focusable(inside, inside):
        found.append(inside)

    spots = {}
    for widget in found:
        corner = widget.mapTo(inside, widget.rect().topLeft()) if widget is not inside else widget.rect().topLeft()
        spots[widget] = QRect(corner, widget.size())

    # Controls whose heights overlap share a line and go left to right
    lines = []
    for widget in sorted(found, key=lambda w: spots[w].top()):
        place = spots[widget]
        if lines and place.top() < lines[-1][0]:
            lines[-1][1].append(widget)
            lines[-1][0] = max(lines[-1][0], place.top() + place.height() // 2)
        else:
            lines.append([place.top() + place.height() // 2, [widget]])
    return [widget for _, line in lines for widget in sorted(line, key=lambda w: spots[w].left())]


# The next or previous control on screen in the area, or None at either end
def step_focus(current, inside, forward):
    order = in_order(inside)
    if current not in order:
        return order[0] if order else None
    index = order.index(current) + (1 if forward else -1)
    return order[index] if 0 <= index < len(order) else None


# RB jumps past a long list to the next button outside any list and LB back to the top
def dialog_end(dialog, forward, focus=None):
    order = in_order(dialog)
    if not forward:
        return order[0] if order else None
    start = order.index(focus) + 1 if focus in order else 0
    for widget in order[start:] + order[:start]:
        holder = widget.parentWidget()
        while holder is not None and holder is not dialog and not isinstance(holder, QAbstractScrollArea):
            holder = holder.parentWidget()
        if isinstance(widget, QAbstractButton) and holder is dialog:
            return widget
    return order[-1] if order else None


def first_focusable(inside):
    order = in_order(inside)
    return order[0] if order else None


class Sounds:
    def __init__(self):
        self.on = True
        self.playing = []
        self.player = None if core.WINDOWS else shutil.which("pw-play") or shutil.which("paplay")
        MADE.mkdir(parents=True, exist_ok=True)
        for name, (notes, loudness) in SOUNDS.items():
            path = MADE / f"{name}.wav"
            if not path.exists():
                write_tone(path, notes, loudness)

    def play(self, name):
        if not self.on:
            return
        path = str(MADE / f"{name}.wav")
        if core.WINDOWS:
            import winsound

            winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            return
        self.playing = [proc for proc in self.playing if proc.poll() is None]
        if self.player and len(self.playing) < 4:
            self.playing.append(subprocess.Popen([self.player, path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))


# The highlight that slides to the focused control, drawn over the window that holds it
class FocusRing(QWidget):
    def __init__(self, parent, look):
        super().__init__(parent)
        self.look = look
        self.target = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.motion = QPropertyAnimation(self, b"geometry", self)
        self.motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.hide()

    def place(self, widget):
        if widget is None or not widget.isVisible():
            return None
        pad = round(6 * self.look.scale)
        window = self.parentWidget()
        spot = QRect(widget.mapTo(window, widget.rect().topLeft()), widget.size()).adjusted(-pad, -pad, pad, pad)
        view = widget.parentWidget()
        while view is not None and view is not window and not isinstance(view, QAbstractScrollArea):
            view = view.parentWidget()
        if isinstance(view, QAbstractScrollArea) and view.viewport().isAncestorOf(widget):
            port = view.viewport()
            shown = QRect(port.mapTo(window, port.rect().topLeft()), port.size()).adjusted(-pad, -pad, pad, pad)
            spot = spot.intersected(shown)
        return spot

    def follow(self, widget, animate=True):
        if self.target is not widget:
            if self.target is not None:
                with contextlib.suppress(RuntimeError):
                    self.target.removeEventFilter(self)
            if widget is not None:
                widget.installEventFilter(self)
        self.target = widget
        spot = self.place(widget)
        if spot is None:
            self.hide()
            return
        self.raise_()
        self.motion.stop()
        if animate and self.isVisible() and not self.look.prefs["reduce_motion"]:
            self.motion.setDuration(MOVE_MS)
            self.motion.setStartValue(self.geometry())
            self.motion.setEndValue(spot)
            self.motion.start()
        else:
            self.setGeometry(spot)
        self.show()

    def snap(self):
        if self.target is not None:
            with contextlib.suppress(RuntimeError):
                self.follow(self.target, animate=False)

    # A dialog that goes full screen after focus lands lays its controls out again, so the ring moves with them
    def eventFilter(self, obj, event):
        if obj is self.target and event.type() in (QEvent.Type.Resize, QEvent.Type.Move):
            QTimer.singleShot(0, self.snap)
        return False

    def paintEvent(self, _event):
        theme = self.look.theme
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = max(2, round(theme["ring"] * self.look.scale))
        glow = QColor(theme["accent"])
        glow.setAlpha(70)
        painter.setPen(QPen(glow, width * 2))
        inner = self.rect().adjusted(width, width, -width, -width)
        painter.drawRoundedRect(inner, 10, 10)
        painter.setPen(QPen(QColor(theme["accent"]), width))
        painter.drawRoundedRect(inner, 10, 10)


# The colors, sizes and sounds the window uses, which the Accessibility page changes while it runs
class Look:
    def __init__(self, app):
        self.app = app
        self.prefs = read_prefs()
        self.sounds = Sounds()
        self.apply()

    def apply(self):
        prefs = self.prefs
        self.theme = THEMES["contrast" if prefs["contrast"] else "normal"]
        screen = self.app.primaryScreen().geometry()
        self.scale = max(screen.height() / 1080, 0.6) * TEXT_SIZES[prefs["text_size"]]
        self.sounds.on = prefs["sounds"]
        write_switches(self.theme)
        font = QFont(font_family())
        font.setPixelSize(round(BODY * self.scale))
        self.app.setFont(font)
        # The suite window's captions use the placeholder color
        palette = self.app.palette()
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(self.theme["dim"]))
        palette.setColor(QPalette.ColorRole.WindowText, QColor(self.theme["text"]))
        self.app.setPalette(palette)
        self.app.setStyleSheet(style_sheet(self.scale, self.theme))
        for widget in self.app.allWidgets():
            if isinstance(widget, FocusRing):
                widget.update()

    def change(self, key, value):
        self.prefs[key] = value
        write_json(PREFS, self.prefs)
        self.apply()


# The suite window kept off screen, whose rows and buttons the settings pages hold. It leaves save syncs, banners and
# update results to the tray app
class SuiteParts(suite_gui.Window):
    def __init__(self):
        core.take_update_result = lambda: None
        super().__init__(False)

    def sync_saves(self):
        pass

    def check_game(self):
        pass

    def check_notices(self):
        pass

    # Opened from Steam, this window closes and the command runs once Steam sees it gone, then Big Picture comes back
    def leave_to_steam(self, argv, stdin=""):
        import steam_games

        if not steam_games.in_update_shortcut():
            return False
        if self.busy:
            self.show_status("Wait for the other changes to finish, then try again. HTPC Settings closes for this one.")
            return True
        try:
            core.run_when_steam_is_free(argv, stdin)
        except OSError as e:
            self.show_status(f"Couldn't start the change: {e}")
            return True
        self.show_status("HTPC Settings closes while Steam restarts...")
        QApplication.quit()
        return True

    def show_window(self, refresh=True):
        if refresh:
            self.refresh()


class Shell(QWidget):
    def __init__(self, parts, look):
        super().__init__()
        self.parts = parts
        self.look = look
        self.setObjectName("shell")
        self.setWindowTitle(TITLE)
        self.setWindowIcon(suite_gui.app_icon())
        self.pages = QStackedWidget()
        self.tabs = []
        self.rules = {}
        self.sidebar = QWidget()
        self.sidebar.setObjectName("sidebar")
        self.side = QVBoxLayout(self.sidebar)
        self.side.setContentsMargins(0, 0, 0, 0)
        self.side.setSpacing(4)
        brand = QLabel(TITLE)
        brand.setObjectName("brand")
        self.side.addWidget(brand)

        self.notice = parts.status
        self.notice.setObjectName("notice")
        updates = self.button("Update now", "Checks for new versions of the suite and its programs, and installs them all")
        updates.clicked.connect(lambda: parts.update_everything())
        parts.install_updates = self.run_updates
        find = parts.findChild(QPushButton, "check-updates")
        find.setToolTip(suite_gui.tip("Looks for new versions of the suite and its programs"))
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        parts.probe.finished.connect(self.summarize)
        status = [
            self.summary,
            parts.checklist,
            parts.add_games,
            parts.remove_games,
            parts.bad_files,
            parts.save_conflicts,
            parts.findChild(QPushButton, "restart-services"),
        ]
        self.add_page("Status", status)
        for group in core.GROUPS:
            self.add_page(group, [parts.rows[c.key] for c in core.AVAILABLE if c.group == group])
        self.add_page(
            "Updates", [updates, find, self.labeled("Update channel", parts.channel), parts.pause, parts.findChild(QPushButton, "whats-new")]
        )
        self.add_page("Accessibility", self.accessibility())
        self.add_page("About", [parts.findChild(QPushButton, "where-things-are")])
        self.side.addStretch()
        close = QPushButton("Close")
        close.setToolTip(suite_gui.tip("Closes HTPC Settings and goes back to Steam"))
        close.clicked.connect(self.close)
        self.side.addWidget(close)
        self.side.addSpacing(30)
        parts.offers_updates = False
        parts.update_button.hide()

        self.heading = QLabel()
        self.heading.setObjectName("heading")
        content = QVBoxLayout()
        content.setContentsMargins(60, 0, 60, 0)
        content.addWidget(self.heading)
        content.addWidget(self.notice)
        content.addWidget(self.pages, 1)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self.sidebar, 3)
        body.addLayout(content, 9)

        footer = QWidget()
        footer.setObjectName("footer")
        bar = QHBoxLayout(footer)
        bar.setContentsMargins(40, 14, 40, 14)
        self.help = QLabel()
        self.help.setObjectName("help")
        self.help.setWordWrap(True)
        hints = QLabel("Ⓐ  Select      Ⓑ  Back      LB  RB  Change page")
        hints.setObjectName("hints")
        hints.setAccessibleName("A selects, B goes back, and the shoulder buttons change the page")
        bar.addWidget(self.help, 1)
        bar.addSpacing(30)
        bar.addWidget(hints)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(body, 1)
        layout.addWidget(footer)
        self.describe()
        self.open_page(0, animate=False)
        QApplication.instance().focusChanged.connect(self.focus_moved)

    def button(self, text, hint):
        widget = QPushButton(text)
        widget.setToolTip(suite_gui.tip(hint))
        return widget

    def labeled(self, text, control, hint=""):
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        label = QLabel(text)
        label.setBuddy(control)
        line.addWidget(label)
        line.addStretch()
        line.addWidget(control)
        control.setAccessibleName(text)
        if hint:
            control.setToolTip(suite_gui.tip(hint))
        return row

    def accessibility(self):
        prefs = self.look.prefs
        size = suite_gui.WheelSafeComboBox()
        size.addItems(list(TEXT_SIZES))
        size.setCurrentText(prefs["text_size"])
        size.activated.connect(lambda _index: self.restyle("text_size", size.currentText()))
        widgets = [self.labeled("Text size", size, "Makes every word bigger")]
        for key, name, hint in (
            ("contrast", "High contrast", "White text on black with a yellow highlight"),
            ("reduce_motion", "Reduce motion", "Changes pages without sliding or fading"),
            ("sounds", "Sound effects", "Plays a short sound when you move, select or go back"),
        ):
            box = QCheckBox(name)
            box.setChecked(prefs[key])
            box.setToolTip(suite_gui.tip(hint))
            box.toggled.connect(lambda on, k=key: self.restyle(k, on))
            widgets.append(box)
        return widgets

    def summarize(self, _result=None):
        states = self.parts.states
        on = [c.name for c in core.AVAILABLE if states.get(c.key)]
        lines = [f"{len(on)} of {len(core.AVAILABLE)} parts are on."]
        found = read_json(core.SHARE / "updates.json").get("found") or []
        none = "Update checks are paused." if core.updates_paused() else "Everything is up to date."
        lines.append(f"Updates are ready for {', '.join(found)}. Go to Updates to install them." if found else none)
        self.summary.setText("\n".join(lines))

    def restyle(self, key, value):
        self.look.change(key, value)
        QTimer.singleShot(0, self.snap_ring)

    def add_page(self, name, widgets):
        page = QWidget()
        rows = QVBoxLayout(page)
        rows.setContentsMargins(0, 10, 24, 40)
        rows.setSpacing(18)
        for widget in widgets:
            if widget is None:
                continue
            if isinstance(widget, QWidget) and not isinstance(widget, QLabel):
                widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
            rows.addWidget(widget)
            # Made inside the page, since a line with no parent showed as its own window for a moment on Windows
            rule = QFrame(page)
            rule.setObjectName("rule")
            rule.setFixedHeight(1)
            rule.setVisible(not widget.isHidden())
            rows.addWidget(rule)
            self.rules[widget] = rule
            widget.installEventFilter(self)
        rows.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll.setWidget(page)
        scroll.verticalScrollBar().valueChanged.connect(self.snap_ring)
        index = self.pages.addWidget(scroll)
        tab = QPushButton(name)
        tab.setCheckable(True)
        tab.setAccessibleName(f"{name} page")
        tab.clicked.connect(lambda _checked, n=index: self.enter_page(n))
        self.side.addWidget(tab)
        self.tabs.append(tab)

    # A row's line under it shows and hides with the row
    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.Show, QEvent.Type.Hide) and obj in self.rules:
            self.rules[obj].setVisible(not obj.isHidden())
        return False

    # Gives every control a screen reader description from its hint
    def describe(self):
        for widget in self.findChildren(QWidget):
            if widget.toolTip() and not widget.accessibleDescription():
                widget.setAccessibleDescription(" ".join(widget.toolTip().split()))

    def open_page(self, index, animate=True):
        if self.tabs[index].isChecked() and self.pages.currentIndex() == index:
            return
        for number, tab in enumerate(self.tabs):
            tab.setChecked(number == index)
        self.pages.setCurrentIndex(index)
        self.heading.setText(self.tabs[index].text())
        if animate and not self.look.prefs["reduce_motion"]:
            page = self.pages.currentWidget()
            fade = QGraphicsOpacityEffect(page)
            page.setGraphicsEffect(fade)
            anim = QPropertyAnimation(fade, b"opacity", page)
            anim.setDuration(FADE_MS)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim.finished.connect(lambda: page.setGraphicsEffect(None))
            anim.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)

    def enter_page(self, index):
        self.open_page(index)
        target = first_focusable(self.pages.currentWidget())
        (target or self.tabs[index]).setFocus(Qt.FocusReason.TabFocusReason)

    def current_tab(self):
        return self.tabs[self.pages.currentIndex()]

    def in_sidebar(self, widget):
        return widget is not None and self.sidebar.isAncestorOf(widget)

    def ring_for(self, window):
        ring = window.findChild(FocusRing, options=Qt.FindChildOption.FindDirectChildrenOnly)
        return ring or FocusRing(window, self.look)

    def snap_ring(self):
        focus = QApplication.focusWidget()
        if focus is not None:
            self.ring_for(focus.window()).snap()

    def focus_moved(self, _old, new):
        if new is None:
            return
        if new in self.tabs:
            self.open_page(self.tabs.index(new))
        parent = new.parentWidget()
        while parent is not None and not isinstance(parent, QScrollArea):
            parent = parent.parentWidget()
        if parent is not None:
            # Keeps clear space around the control even when it already fits, since a longer hint makes the page shorter
            top = new.mapTo(parent.widget(), QPoint()).y()
            for edge in (top + new.height(), top):
                parent.ensureVisible(0, edge, 0, 160)
            parent.horizontalScrollBar().setValue(0)
        hint = new.toolTip() or (new.parentWidget().toolTip() if new.parentWidget() else "")
        self.help.setText(" ".join(hint.split()))
        self.ring_for(new.window()).follow(new)

    # Runs once the check found updates, and any change to a program from before the suite got a yes
    def run_updates(self):
        if self.parts.busy:
            self.parts.show_status("Wait for the other changes to finish, then select Update now again.")
            return
        command = [str(HERE / "steam_update.py"), "--confirmed"]
        if core.WINDOWS:
            subprocess.Popen([suite_gui.PYTHON, *command], cwd=str(HERE))
            QApplication.quit()
            return
        os.execv(sys.executable, [sys.executable, *command])

    def closeEvent(self, event):
        event.accept()
        QApplication.quit()


# Turns controller presses and the arrow keys into moves between the controls, like Big Picture
class Navigator(QObject):
    KEYS = {
        Qt.Key.Key_Up: "up",
        Qt.Key.Key_Down: "down",
        Qt.Key.Key_Left: "left",
        Qt.Key.Key_Right: "right",
        Qt.Key.Key_Return: "select",
        Qt.Key.Key_Enter: "select",
        Qt.Key.Key_Escape: "back",
        Qt.Key.Key_PageUp: "previous",
        Qt.Key.Key_PageDown: "next",
    }
    BUTTONS = (
        (steam_update.PAD_UP, "up"),
        (steam_update.PAD_DOWN, "down"),
        (steam_update.PAD_LEFT, "left"),
        (steam_update.PAD_RIGHT, "right"),
        (steam_update.PAD_A, "select"),
        (steam_update.PAD_B, "back"),
        (steam_update.PAD_LB, "previous"),
        (steam_update.PAD_RB, "next"),
    )
    POPUP_KEYS = {"up": Qt.Key.Key_Up, "down": Qt.Key.Key_Down, "select": Qt.Key.Key_Return, "back": Qt.Key.Key_Escape}

    def __init__(self, shell, pads=None):
        super().__init__()
        self.shell = shell
        self.sounds = shell.look.sounds
        self.sending = False
        self.held = 0
        self.started = 0
        self.last_repeat = 0
        self.clock = 0
        self.pads = pads if pads is not None else steam_update.PadButtons()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(steam_update.POLL_MS)
        QApplication.instance().installEventFilter(self)

    # The presses since the last look, with a held direction repeating after a pause
    def presses(self):
        self.clock += steam_update.POLL_MS
        hit = self.pads.newly()
        held = 0
        for buttons in self.pads.buttons.values():
            held |= buttons
        moving = held & MOVES
        if hit & MOVES or moving != self.held:
            self.held, self.started, self.last_repeat = moving, self.clock, self.clock
        elif moving and self.clock - self.started >= REPEAT_AFTER_MS and self.clock - self.last_repeat >= REPEAT_EVERY_MS:
            hit |= moving
            self.last_repeat = self.clock
        return hit

    def poll(self):
        hit = self.presses()
        for bit, action in self.BUTTONS:
            if hit & bit:
                # A dialog run from inside the poll would hold its timer and leave the pad dead until the dialog closes
                QTimer.singleShot(0, functools.partial(self.act, action))

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.Type.Show and isinstance(obj, QDialog) and not isinstance(obj, QMessageBox):
            obj.setWindowState(obj.windowState() | Qt.WindowState.WindowFullScreen)
        if kind != QEvent.Type.KeyPress or self.sending or obj is not QApplication.focusWidget():
            return False
        action = self.KEYS.get(event.key())
        if action is None:
            return False
        if isinstance(obj, (QLineEdit, QTextEdit, QAbstractSpinBox)) and action in ("left", "right"):
            return False
        self.act(action)
        return True

    def send(self, widget, key):
        self.sending = True
        try:
            for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                QApplication.sendEvent(widget, QKeyEvent(kind, key, Qt.KeyboardModifier.NoModifier))
        finally:
            self.sending = False

    def move_to(self, target):
        if target is None:
            self.sounds.play("edge")
            return
        target.setFocus(Qt.FocusReason.TabFocusReason)
        self.sounds.play("move")

    def act(self, action):
        shell = self.shell
        popup = QApplication.activePopupWidget()
        if popup is not None:
            if action in self.POPUP_KEYS:
                self.send(popup.focusWidget() or popup, self.POPUP_KEYS[action])
                self.sounds.play(action if action in ("select", "back") else "move")
            return
        window = QApplication.activeWindow()
        dialog = QApplication.activeModalWidget() or (window if isinstance(window, QDialog) else None)
        focus = QApplication.focusWidget()
        if dialog is not None:
            area = dialog
        elif focus is None or not shell.isAncestorOf(focus):
            shell.current_tab().setFocus(Qt.FocusReason.TabFocusReason)
            return
        else:
            area = shell.sidebar if shell.in_sidebar(focus) else shell.pages.currentWidget()
        if focus is None or not area.isAncestorOf(focus):
            self.move_to(first_focusable(area))
            return
        if action in ("previous", "next"):
            if dialog is None:
                index = (shell.pages.currentIndex() + (1 if action == "next" else -1)) % len(shell.tabs)
                shell.tabs[index].setFocus(Qt.FocusReason.TabFocusReason)
                self.sounds.play("page")
            else:
                self.move_to(dialog_end(dialog, action == "next", focus))
        elif action in ("up", "down"):
            if isinstance(focus, QAbstractScrollArea) and not isinstance(focus, QComboBox):
                if self.nudge(focus, Qt.Key.Key_Up if action == "up" else Qt.Key.Key_Down):
                    return
            self.move_to(step_focus(focus, area, action == "down"))
        elif action in ("left", "right"):
            if isinstance(focus, QAbstractItemView) and self.nudge(focus, Qt.Key.Key_Left if action == "left" else Qt.Key.Key_Right):
                return
            if isinstance(focus, (QAbstractSpinBox, QAbstractSlider)):
                self.send(focus, Qt.Key.Key_Down if action == "left" else Qt.Key.Key_Up)
                self.sounds.play("move")
            elif dialog is not None:
                self.move_to(step_focus(focus, area, action == "right"))
            elif action == "left" and not shell.in_sidebar(focus):
                self.move_to(shell.current_tab())
            elif action == "right" and focus in shell.tabs:
                shell.enter_page(shell.tabs.index(focus))
                self.sounds.play("select")
            else:
                self.sounds.play("edge")
        elif action == "select":
            self.select(focus)
        elif action == "back":
            self.sounds.play("back")
            if dialog is not None:
                dialog.reject()
            elif shell.in_sidebar(focus):
                shell.close()
            else:
                shell.current_tab().setFocus(Qt.FocusReason.TabFocusReason)

    # Moves inside a list or scroll area and says whether anything moved, so its edge passes the focus on
    def nudge(self, widget, key):
        before = self.position(widget)
        self.send(widget, key)
        if self.position(widget) == before:
            return False
        self.sounds.play("move")
        return True

    @staticmethod
    def position(widget):
        if isinstance(widget, QAbstractItemView):
            return widget.currentIndex().row(), widget.currentIndex().column(), widget.verticalScrollBar().value()
        if isinstance(widget, QAbstractScrollArea):
            return widget.verticalScrollBar().value()
        return widget.value()

    def select(self, focus):
        if focus in self.shell.tabs:
            self.shell.enter_page(self.shell.tabs.index(focus))
            self.sounds.play("select")
        elif isinstance(focus, QComboBox):
            focus.showPopup()
            self.sounds.play("select")
        elif isinstance(focus, (QLineEdit, QTextEdit, QAbstractSpinBox)) and not getattr(focus, "isReadOnly", lambda: False)():
            QDesktopServices.openUrl(QUrl("steam://open/keyboard"))
            self.sounds.play("select")
        elif isinstance(focus, QAbstractButton):
            focus.click()
            if focus.isCheckable():
                self.sounds.play("on" if focus.isChecked() else "off")
            else:
                self.sounds.play("select")
        elif isinstance(focus, QAbstractItemView):
            item = focus.currentIndex()
            checkable = item.isValid() and item.flags() & Qt.ItemFlag.ItemIsUserCheckable
            self.send(focus, Qt.Key.Key_Space if checkable else Qt.Key.Key_Return)
            self.sounds.play("select")


def main():
    if core.WINDOWS:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(suite_gui.APP_ID + ".Settings")
    os.environ["HTPC_SUITE_ASKED_BY"] = TITLE
    app = QApplication(sys.argv)
    app.setApplicationName(TITLE)
    app.setDesktopFileName("htpc-suite")
    look = Look(app)
    parts = SuiteParts()
    shell = Shell(parts, look)
    navigator = Navigator(shell)
    shell.showFullScreen()
    shell.current_tab().setFocus(Qt.FocusReason.TabFocusReason)
    if core.WINDOWS:
        import screens

        def to_front():
            screens.bring_to_front(int(shell.winId()))

        QTimer.singleShot(0, to_front)
    code = app.exec()
    navigator.timer.stop()
    return code


if __name__ == "__main__":
    sys.exit(main())
