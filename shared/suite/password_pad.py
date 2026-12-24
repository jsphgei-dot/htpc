# The password window sudo opens through SUDO_ASKPASS on Linux, typed with the controller or a keyboard
# Its keyboard copies Steam's own on screen keyboard and it prints the password for sudo and keeps it nowhere else
import functools
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PySide6.QtCore import QEvent, QRect, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QColor, QFont, QPainter  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QAbstractButton,
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

import settings_tv  # noqa: E402

pads = settings_tv.steam_update

# Steam's keyboard rows as key, shifted key, width in tenths of a letter key and the pad button that presses it
ROWS = [
    [("`", "~", 5, "")] + [(key, top, 10, "") for key, top in zip("1234567890-=", "!@#$%^&*()_+")] + [("Backspace", "", 17, "X")],
    [("Tab", "", 12, "")] + [(key, "", 10, "") for key in "qwertyuiop"] + [(key, top, 10, "") for key, top in zip("[]\\", "{}|")],
    [("Caps", "", 13, "L3")]
    + [(key, "", 10, "") for key in "asdfghjkl"]
    + [(key, top, 10, "") for key, top in zip(";'", ':"')]
    + [("Enter", "", 19, "R2")],
    [("Shift", "", 20, "L2")]
    + [(key, "", 10, "") for key in "zxcvbnm"]
    + [(key, top, 10, "") for key, top in zip(",./", "<>?")]
    + [("Shift", "", 22, "L2")],
    [("Show", "", 12, ""), ("Space", "", 82, "Y"), ("◀", "", 12, ""), ("▶", "", 12, ""), ("Paste", "", 12, ""), ("Cancel", "", 12, "")],
]
# Steam puts these names and badges along the bottom of the key, and Space shows only its badge
LOW = {"Tab", "Caps", "Shift", "Enter", "Space"}
NAMED = {"Backspace", "Tab", "Caps", "Enter", "Shift", "Show", "Hide", "Space", "◀", "▶", "Paste", "Cancel"}
# Steam's keyboard size on a 1080 line screen, centered along the bottom
PANEL_WIDTH = 1148
KEY_HEIGHT = 59
# Steam's keyboard colors, sampled from its own window, with the shifted characters lightened to pass WCAG contrast
STEAM_COLORS = {"panel": "#23262e", "key": "#0e141b", "named": "#000000", "shifted": "#8b929a", "on": "#1a9fff"}
# The suite's high contrast theme, white edges and text on black
CONTRAST_COLORS = {"panel": "#ffffff", "key": "#000000", "named": "#000000", "shifted": "#ffffff", "on": "#ffd400"}
PICKED = "#ffffff"
TEXT = "#ffffff"
# A key press Steam's desktop layout makes from a pad button within this many seconds of it is the same press
SAME_PRESS_S = 0.2
# How often the keyboards' Caps Lock lights are read
LIGHT_MS = 200
LIGHTS = Path("/sys/class/leds")
RETRY_NOTE = "That password didn't work. Try again."
CLEARED_NOTE = "The password is cleared. Cancel again to close this window."


# Where the answers so far are noted: the caller's own file, or one per sudo process
def answers_note():
    if os.environ.get("HTPC_SUITE_ASKPASS_NOTE"):
        return Path(os.environ["HTPC_SUITE_ASKPASS_NOTE"])
    folder = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir())
    for old in folder.glob("htpc-suite-askpass-*"):
        try:
            if time.time() - old.stat().st_mtime > 600:
                old.unlink()
        except OSError:
            pass
    return folder / f"htpc-suite-askpass-{os.getppid()}"


# Sudo starts this program again after a wrong password, so an earlier answer means this is a retry
def first_try(note):
    try:
        return not note.read_text().strip()
    except OSError:
        return True


# Notes only that a password was given or the window was canceled, never the password
def add_answer(note, answer):
    try:
        with open(note, "a", encoding="utf-8") as f:
            f.write(answer + "\n")
    except OSError:
        pass


# Whether Caps Lock is on, from the lights of the connected keyboards, or None when none has a light
def caps_light():
    found = None
    for light in LIGHTS.glob("*capslock/brightness"):
        try:
            found = bool(int(light.read_text())) or bool(found)
        except (OSError, ValueError):
            pass
    return found


# One key drawn the way Steam draws it, with its shifted character above and its pad button in a badge
class Key(QAbstractButton):
    def __init__(self, name, top, button, scale, badge_right, colors):
        super().__init__()
        self.colors = colors
        self.on = False
        self.name = name
        self.top = top
        self.button = button
        self.scale = scale
        self.badge_right = badge_right
        self.picked = False
        self.upper = False
        self.swapped = False
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMinimumHeight(round(KEY_HEIGHT * scale))
        self.setAccessibleName(name)

    # The character the key types now, and the smaller one above it, which goes while Shift is on
    def label(self):
        if self.swapped and self.top:
            return self.top
        if self.upper and len(self.name) == 1 and self.name.isalpha():
            return self.name.upper()
        return self.name

    def small_label(self):
        return "" if self.swapped else self.top

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = self.rect().adjusted(3, 3, -3, -3)
        if self.picked:
            background = PICKED
        elif self.name in NAMED and self.name != "Space":
            background = self.colors["named"]
        else:
            background = self.colors["key"]
        painter.fillRect(box, QColor(background))
        if self.on:
            painter.fillRect(box.adjusted(0, box.height() - round(5 * self.scale), 0, 0), QColor(self.colors["on"]))
        ink = QColor("#000000" if self.picked else TEXT)
        font = QFont(self.font())
        pad = round(8 * self.scale)
        center = Qt.AlignmentFlag.AlignCenter
        if self.name in NAMED and self.button:
            # Caps and the left Shift put the name on the left and the badge on the right, like Steam
            size = round(24 * self.scale)
            width = size if len(self.button) == 1 else round(size * 1.4)
            low = self.name in LOW
            row = Qt.AlignmentFlag.AlignBottom if low else Qt.AlignmentFlag.AlignVCenter
            spot = QRect(0, box.bottom() - pad - size if low else box.center().y() - size // 2, width, size)
            if self.badge_right:
                spot.moveRight(box.right() - pad)
                alignment = Qt.AlignmentFlag.AlignLeft | row
            else:
                spot.moveLeft(box.left() + pad)
                alignment = Qt.AlignmentFlag.AlignRight | row
            self.draw_badge(painter, spot)
            font.setPixelSize(round(17 * self.scale))
            painter.setFont(font)
            painter.setPen(ink)
            if self.name != "Space":
                painter.drawText(box.adjusted(pad, 0, -pad, -pad), alignment, self.label())
        elif self.name in LOW:
            font.setPixelSize(round(17 * self.scale))
            painter.setFont(font)
            painter.setPen(ink)
            painter.drawText(box.adjusted(pad, 0, -pad, -pad), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, self.label())
        elif self.name in NAMED:
            font.setPixelSize(round(17 * self.scale))
            painter.setFont(font)
            painter.setPen(ink)
            painter.drawText(box, center, self.label())
        elif self.small_label():
            font.setPixelSize(round(15 * self.scale))
            painter.setFont(font)
            painter.setPen(QColor("#000000" if self.picked else self.colors["shifted"]))
            painter.drawText(box.adjusted(0, pad // 2, 0, -box.height() // 2), center, self.small_label())
            font.setPixelSize(round(24 * self.scale))
            painter.setFont(font)
            painter.setPen(ink)
            painter.drawText(box.adjusted(0, box.height() // 3, 0, 0), center, self.label())
        else:
            # A shifted symbol is larger and alone on its key
            font.setPixelSize(round((34 if self.top else 26) * self.scale))
            painter.setFont(font)
            painter.setPen(ink)
            painter.drawText(box, center, self.label())

    # A white badge with the button in black, round for a face button and squared for the others
    def draw_badge(self, painter, spot):
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#000000" if self.picked else "#ffffff"))
        if len(self.button) == 1:
            painter.drawEllipse(spot)
        else:
            painter.drawRoundedRect(spot, spot.height() / 5, spot.height() / 5)
        font = QFont(self.font())
        font.setPixelSize(round(13 * self.scale))
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor("#ffffff" if self.picked else "#000000"))
        painter.drawText(spot, Qt.AlignmentFlag.AlignCenter, self.button)


# Draws its own text cursor, since Qt draws none in a field without the focus
class PasswordField(QLineEdit):
    def __init__(self, color, width):
        super().__init__()
        self.cursor_color = QColor(color)
        self.cursor_width = width

    def paintEvent(self, event):
        super().paintEvent(event)
        spot = self.cursorRect()
        painter = QPainter(self)
        painter.fillRect(QRect(spot.center().x(), spot.top(), self.cursor_width, spot.height()), self.cursor_color)


class PasswordPad(QDialog):
    def __init__(self, look, retry, pad_reader=None):
        super().__init__()
        self.look = look
        self.shifted = False
        # The real keyboard's Shift keys held down, its Caps Lock, and the Caps Lock light when last read
        self.held = set()
        self.light = caps_light()
        self.lock = bool(self.light)
        self.caps = self.lock
        self.last_pad = 0.0
        self.setWindowTitle("HTPC Suite password")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        scale = look.scale
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        top = QVBoxLayout()
        margin = round(80 * scale)
        top.setContentsMargins(margin, round(40 * scale), margin, round(30 * scale))
        heading = QLabel("Enter your password")
        heading.setObjectName("heading")
        top.addWidget(heading)
        help_text = QLabel(
            "HTPC Suite needs it to change system files. Select keys with A. X deletes, Y adds a space, "
            "L2 is Shift, L3 is Caps, R2 presses Enter and B cancels."
        )
        help_text.setObjectName("help")
        help_text.setWordWrap(True)
        top.addWidget(help_text)
        self.note = QLabel(RETRY_NOTE if retry else "")
        self.note.setStyleSheet(f"color: {look.theme['text']}; font-weight: bold;")
        top.addSpacing(round(16 * scale))
        top.addWidget(self.note)
        self.field = PasswordField(look.theme["text"], max(2, round(3 * scale)))
        self.field.setEchoMode(QLineEdit.EchoMode.Password)
        self.field.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.field.setAccessibleName("Password")
        top.addWidget(self.field)
        column.addLayout(top)
        column.addStretch()
        panel = QWidget()
        panel.setObjectName("keyboard")
        colors = CONTRAST_COLORS if look.theme is settings_tv.THEMES["contrast"] else STEAM_COLORS
        panel.setStyleSheet(f"QWidget#keyboard {{ background: {colors['panel']}; }}")
        panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        rows_box = QVBoxLayout(panel)
        edge = round(6 * scale)
        rows_box.setContentsMargins(edge, edge, edge, edge)
        rows_box.setSpacing(0)
        self.rows = []
        for keys in ROWS:
            line = QHBoxLayout()
            line.setSpacing(0)
            row = []
            for name, shifted, width, button in keys:
                badge_right = name == "Caps" or (name == "Shift" and not row)
                key = Key(name, shifted, button, scale, badge_right, colors)
                key.clicked.connect(functools.partial(self.press_key, key))
                line.addWidget(key, width)
                row.append(key)
            rows_box.addLayout(line)
            self.rows.append(row)
        panel.setFixedWidth(round(PANEL_WIDTH * scale))
        column.addWidget(panel, 0, Qt.AlignmentFlag.AlignHCenter)
        self.picked = (0, 0)
        self.pick(2, 5)
        self.set_case()
        self.light_timer = QTimer(self)
        self.light_timer.timeout.connect(self.read_light)
        self.light_timer.start(LIGHT_MS)
        self.pads = pad_reader if pad_reader is not None else pads.PadButtons()
        self.navigator = PadReader(self)
        QApplication.instance().installEventFilter(self)

    def key(self, row_index, column_index):
        return self.rows[row_index][column_index]

    def pick(self, row_index, column_index):
        old = self.key(*self.picked)
        old.picked = False
        old.update()
        self.picked = (row_index, column_index)
        key = self.key(row_index, column_index)
        key.picked = True
        key.update()

    # Moves to the key beside the picked one, and up or down to the key in that row nearest the picked key's middle
    def move(self, action):
        row_index, column_index = self.picked
        if action in ("left", "right"):
            step = 1 if action == "right" else -1
            column_index = min(max(column_index + step, 0), len(self.rows[row_index]) - 1)
        else:
            middle = self.key(row_index, column_index).geometry().center().x()
            row_index = (row_index + (1 if action == "down" else -1)) % len(self.rows)
            nearest = 0
            nearest_gap = None
            for index, key in enumerate(self.rows[row_index]):
                gap = abs(key.geometry().center().x() - middle)
                if nearest_gap is None or gap < nearest_gap:
                    nearest, nearest_gap = index, gap
            column_index = nearest
        self.pick(row_index, column_index)
        self.look.sounds.play("move")

    # Follows Caps Lock when its light changes, however it was pressed
    def read_light(self):
        light = caps_light()
        if light != self.light:
            self.light = light
            if light is not None:
                self.set_lock(light)

    def set_lock(self, on):
        if on != self.lock:
            self.lock = self.caps = on
            self.set_case()

    def set_case(self):
        shifted = self.shifted or bool(self.held)
        for row in self.rows:
            for key in row:
                key.upper = shifted != self.caps
                key.swapped = shifted
                key.on = (key.name == "Shift" and shifted) or (key.name == "Caps" and self.caps)
                key.update()

    def press_key(self, key):
        if key.name in NAMED:
            self.press_named(key.name)
            return
        self.field.insert(key.label())
        if self.shifted:
            self.shifted = False
            self.set_case()
        self.look.sounds.play("select")

    def press_named(self, name):
        if name == "Shift":
            self.shifted = not self.shifted
            self.set_case()
        elif name == "Caps":
            self.caps = not self.caps
            self.set_case()
        elif name == "Space":
            self.field.insert(" ")
        elif name == "Tab":
            self.field.insert("\t")
        elif name == "Backspace":
            self.field.backspace()
        elif name == "◀":
            self.field.cursorBackward(False)
        elif name == "▶":
            self.field.cursorForward(False)
        elif name == "Paste":
            self.field.paste()
        elif name in ("Show", "Hide"):
            hidden = self.field.echoMode() == QLineEdit.EchoMode.Password
            self.field.setEchoMode(QLineEdit.EchoMode.Normal if hidden else QLineEdit.EchoMode.Password)
            show = self.rows[-1][0]
            show.name = "Hide" if hidden else "Show"
            show.update()
        elif name == "Cancel" and self.field.text():
            self.field.clear()
            self.note.setText(CLEARED_NOTE)
        elif name == "Cancel":
            self.look.sounds.play("back")
            self.reject()
            return
        elif name == "Enter":
            if self.field.text():
                self.accept()
            return
        self.look.sounds.play("select")

    def act(self, action):
        if action in ("up", "down", "left", "right"):
            self.move(action)
        elif action == "select":
            self.press_key(self.key(*self.picked))
        elif action in BUTTON_KEYS:
            self.press_named(BUTTON_KEYS[action])

    # Keyboard keys type and move as well, except the ones Steam makes from a pad press the pad reader already took
    # Shift and Caps Lock change the keys on screen
    def eventFilter(self, obj, event):
        # Another window gets the release of a Shift held as this one loses the focus
        if event.type() == QEvent.Type.WindowDeactivate and obj is self and self.held:
            self.held.clear()
            self.set_case()
        if event.type() not in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease) or not self.isActiveWindow():
            return False
        key = event.key()
        pressed = event.type() == QEvent.Type.KeyPress
        if key == Qt.Key.Key_Shift:
            if not event.isAutoRepeat():
                (self.held.add if pressed else self.held.discard)(event.nativeScanCode())
                self.set_case()
            return True
        if not pressed:
            return False
        if key == Qt.Key.Key_CapsLock:
            if not event.isAutoRepeat():
                self.set_lock(not self.lock)
            return True
        # A typed letter shows whether Caps Lock is on, for a keyboard with no light
        text = event.text()
        if len(text) == 1 and text.lower() != text.upper():
            self.set_lock(text.isupper() != bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
        action = settings_tv.Navigator.KEYS.get(key)
        if action is not None and action not in ("previous", "next"):
            if action == "select":
                action = "enter"
            QTimer.singleShot(int(SAME_PRESS_S * 1000), functools.partial(self.key_action, action, time.monotonic()))
        elif key == Qt.Key.Key_Backspace:
            self.field.backspace()
        elif event.text() and event.text().isprintable():
            self.field.insert(event.text())
        else:
            return False
        return True

    def key_action(self, action, pressed):
        if abs(self.last_pad - pressed) < SAME_PRESS_S:
            return
        self.act(action)

    def done(self, result):
        self.navigator.timer.stop()
        self.light_timer.stop()
        QApplication.instance().removeEventFilter(self)
        super().done(result)


# The keys the pad's other buttons press, as on Steam's keyboard
BUTTON_KEYS = {"back": "Cancel", "delete": "Backspace", "space": "Space", "shift": "Shift", "caps": "Caps", "enter": "Enter"}


# The pad reading and held direction repeat of HTPC Settings, with the buttons Steam's keyboard uses
class PadReader(settings_tv.Navigator):
    # The directions, A and B of HTPC Settings, with Steam's keyboard buttons in place of the bumpers
    BUTTONS = settings_tv.Navigator.BUTTONS[:6] + (
        (pads.PAD_X, "delete"),
        (pads.PAD_Y, "space"),
        (pads.PAD_LT, "shift"),
        (pads.PAD_L3, "caps"),
        (pads.PAD_RT, "enter"),
    )

    def __init__(self, pad):
        self.pad = pad
        super().__init__(pad, pad.pads)
        QApplication.instance().removeEventFilter(self)

    def act(self, action):
        self.pad.last_pad = time.monotonic()
        self.pad.act(action)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("HTPC Suite password")
    app.setDesktopFileName("htpc-suite")
    look = settings_tv.Look(app)
    note = answers_note()
    pad = PasswordPad(look, not first_try(note))
    pad.showFullScreen()
    if pad.exec() != QDialog.DialogCode.Accepted:
        add_answer(note, "canceled")
        return 1
    add_answer(note, "answered")
    sys.stdout.write(pad.field.text() + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
