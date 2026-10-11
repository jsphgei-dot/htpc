#!/usr/bin/env python3
# Tray app that installs programs and turns each script of the htpc suite on or off
# Every switch reads and writes real system state so choices survive reboots
import getpass
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QProcess
from PySide6.QtGui import QAction, QFont, QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QStyle,
    QSystemTrayIcon,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

APP_NAME = "HTPC Suite"
INSTANCE_KEY = f"htpc-suite-{os.getuid()}"
HELPER = "/usr/local/libexec/htpc-suite-helper"
HOME = Path.home()
SHARE = HOME / ".local/share/htpc-suite"
FILES = SHARE / "files"
OWNED = SHARE / "owned"
BACKUP = ".htpc-suite.bak"
FLATHUB = "https://dl.flathub.org/repo/flathub.flatpakrepo"
BIOS_NOTE = "Needs USB wake from S3 sleep enabled in the BIOS or UEFI setup"


@dataclass(frozen=True)
class Component:
    key: str
    name: str
    description: str
    kind: str
    target: str = ""
    note: str = ""
    files: tuple = ()
    needs: tuple = ()


PROGRAMS = [
    Component(
        "switchfin",
        "Switchfin",
        "Jellyfin client built for controllers",
        "flatpak",
        "fun.dragonfly.switchfin",
        "Add it to Steam as a non Steam game after installing",
    ),
]

SCRIPTS = [
    Component(
        "l3r3-quit",
        "L3 + R3 quit",
        "Pressing both sticks closes the focused window",
        "user-unit",
        "l3r3-quit.service",
    ),
    Component(
        "steam-autostart",
        "Steam Big Picture at login",
        "Starts Steam straight into Big Picture",
        "user-files",
        files=(("steam.desktop", ".config/autostart/steam.desktop", 0o644),),
    ),
    Component(
        "youtube-tv-kiosk",
        "YouTube TV kiosk",
        "Lets the Steam shortcut start youtube.com/tv in kiosk mode Brave",
        "user-files",
        note="Needs the Brave and AntiMicroX flatpaks",
        needs=("com.brave.Browser", "io.github.antimicrox.antimicrox"),
        files=(
            ("youtube-tv-kiosk.sh", ".local/bin/youtube-tv-kiosk.sh", 0o755),
            ("youtube-tv-adlog", ".local/bin/youtube-tv-adlog", 0o755),
            ("inject.js", ".local/bin/inject.js", 0o644),
            ("youtube-tv.gamecontroller.amgp", "youtube-tv.gamecontroller.amgp", 0o644),
            ("ublock-origin", ".var/app/com.brave.Browser/data/ublock-origin", 0o755),
        ),
    ),
    Component(
        "es-de",
        "ES-DE emulator rules",
        "Custom ES-DE systems and the RetroArch wrapper that keeps ES-DE waiting",
        "user-files",
        files=(
            ("es_systems.xml", "ES-DE/custom_systems/es_systems.xml", 0o644),
            ("es_find_rules.xml", "ES-DE/custom_systems/es_find_rules.xml", 0o644),
            ("retroarch-xcb-wrapper.sh", "bin/retroarch-xcb-wrapper.sh", 0o755),
        ),
    ),
    Component(
        "autologin",
        "Autologin",
        "Logs straight into Plasma at boot",
        "system-file",
        "/etc/plasmalogin.conf",
    ),
    Component(
        "usb-wake",
        "USB wake",
        "Lets USB devices wake this machine from sleep",
        "system-unit",
        "usb-wake.service",
        BIOS_NOTE,
    ),
    Component(
        "controller-wake",
        "Controller wake rule",
        "Lets the wired controller wake this machine from sleep",
        "system-file",
        "/etc/udev/rules.d/99-controller-wakeup.rules",
        BIOS_NOTE,
    ),
    Component(
        "ballin-symlink",
        "Emulation drive link",
        "Links the external emulation drive to the path EmuDeck expects",
        "system-unit",
        "ballin-symlink.path",
    ),
    Component(
        "powercap",
        "CPU power readings",
        "Lets performance overlays read CPU energy without root",
        "system-file",
        "/etc/udev/rules.d/99-powercap.rules",
    ),
]

COMPONENTS = PROGRAMS + SCRIPTS


def _enabled_units(units, user):
    if not units:
        return set()
    cmd = ["systemctl"] + (["--user"] if user else []) + ["is-enabled", *units]
    lines = subprocess.run(cmd, capture_output=True, text=True).stdout.splitlines()
    return {unit for unit, state in zip(units, lines) if state.strip() == "enabled"}


def installed_flatpaks():
    if not shutil.which("flatpak"):
        return set()
    cmd = ["flatpak", "list", "--app", "--columns=application"]
    return set(subprocess.run(cmd, capture_output=True, text=True).stdout.split())


# Checks every component with one systemctl call per scope and one flatpak call
def all_states(components=None):
    components = components or COMPONENTS
    units = {kind: [c.target for c in components if c.kind == kind] for kind in ("user-unit", "system-unit")}
    on = _enabled_units(units["user-unit"], user=True) | _enabled_units(units["system-unit"], user=False)
    if any(c.kind == "flatpak" for c in components):
        on |= installed_flatpaks()
    return {c.key: c.target in on if c.kind in ("user-unit", "system-unit", "flatpak") else _file_state(c) for c in components}


def is_enabled(c):
    return all_states([c])[c.key]


def _file_state(c):
    if c.kind == "user-files":
        return os.path.lexists(HOME / c.files[0][1])
    if c.key == "autologin":
        return _autologin_user(c.target) == getpass.getuser()
    return Path(c.target).exists()


def _autologin_user(conf):
    try:
        lines = Path(conf).read_text().splitlines()
    except OSError:
        return None
    section = None
    for line in lines:
        line = line.strip()
        if line.startswith("["):
            section = line
        elif section == "[Autologin]" and line.startswith("User="):
            return line.split("=", 1)[1]
    return None


# User files flip in process so they return None here
def toggle_command(c, enable):
    verb = "enable" if enable else "disable"
    if c.kind == "flatpak":
        if enable:
            script = (
                f"flatpak remote-add --user --if-not-exists flathub {FLATHUB} && "
                f"flatpak install --user -y --noninteractive flathub {c.target}"
            )
            return ["sh", "-c", script]
        script = (
            f"flatpak uninstall --user -y --noninteractive {c.target} || "
            f"flatpak uninstall --system -y --noninteractive {c.target}"
        )
        return ["sh", "-c", script]
    if c.kind == "user-unit":
        return ["systemctl", "--user", verb, "--now", c.target]
    if c.kind == "user-files":
        return None
    return ["pkexec", HELPER, verb, c.key]


def _owned():
    try:
        return set(OWNED.read_text().splitlines())
    except OSError:
        return set()


def _save_owned(owned):
    OWNED.parent.mkdir(parents=True, exist_ok=True)
    OWNED.write_text("".join(f"{p}\n" for p in sorted(owned)))


def _remove(path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _copy(src, dest, mode):
    dest.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        shutil.copytree(src, dest)
    else:
        shutil.copyfile(src, dest)
        dest.chmod(mode)


def _same(src, dest):
    if src.is_dir() or not dest.is_file() or dest.is_symlink():
        return False
    return src.read_bytes() == dest.read_bytes()


def _files(c):
    for name, rel, mode in c.files:
        src = FILES / c.key / name
        if src.exists():
            yield src, HOME / rel, mode


# Anything already there that the suite does not own is kept as a backup for uninstall
def set_user_files(c, enable):
    if enable and not any(_files(c)):
        raise OSError("nothing staged for it, so rerun install.sh")
    owned = _owned()
    for src, dest, mode in _files(c):
        backup = Path(f"{dest}{BACKUP}")
        if os.path.lexists(dest):
            if str(dest) not in owned and not os.path.lexists(backup):
                dest.rename(backup)
            else:
                _remove(dest)
        owned.discard(str(dest))
        if enable:
            _copy(src, dest, mode)
            owned.add(str(dest))
    _save_owned(owned)


def refresh_user_files():
    owned = _owned()
    for c in SCRIPTS:
        for src, dest, mode in _files(c):
            if str(dest) in owned or _same(src, dest):
                _remove(dest)
                _copy(src, dest, mode)
                owned.add(str(dest))
    _save_owned(owned)


def release_user_files():
    owned = _owned()
    for c in SCRIPTS:
        for _, rel, _ in c.files:
            dest = HOME / rel
            backup = Path(f"{dest}{BACKUP}")
            if str(dest) in owned:
                _remove(dest)
            if os.path.lexists(backup) and not os.path.lexists(dest):
                backup.rename(dest)
    OWNED.unlink(missing_ok=True)


class ScriptRow(QWidget):
    def __init__(self, component, on_toggle):
        super().__init__()
        self.box = QCheckBox(component.name)
        self.box.setObjectName(component.key)
        self.box.clicked.connect(lambda checked: on_toggle(component, checked))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(0)
        layout.addWidget(self.box)
        add_captions(layout, component, indent=26)

    def show_state(self, enabled, busy):
        self.box.setChecked(enabled)
        self.box.setEnabled(not busy)


class ProgramRow(QWidget):
    def __init__(self, component, on_toggle):
        super().__init__()
        self.component = component
        self.on_toggle = on_toggle
        self.button = QPushButton("Install")
        self.button.setObjectName(component.key)
        self.button.clicked.connect(lambda: on_toggle(component, True))
        self.trash = QToolButton()
        self.trash.setObjectName(f"{component.key}-uninstall")
        self.trash.setIcon(QIcon.fromTheme("user-trash", QApplication.style().standardIcon(QStyle.SP_TrashIcon)))
        self.trash.setToolTip(f"Uninstall {component.name}")
        self.trash.clicked.connect(self.confirm_uninstall)

        text = QVBoxLayout()
        text.setSpacing(0)
        text.addWidget(QLabel(component.name))
        add_captions(text, component)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.addLayout(text, 1)
        layout.addWidget(self.button)
        layout.addWidget(self.trash)

    def confirm_uninstall(self):
        answer = QMessageBox.question(
            self,
            APP_NAME,
            f"Uninstall {self.component.name}? Its settings are kept.",
        )
        if answer == QMessageBox.Yes:
            self.on_toggle(self.component, False)

    def show_state(self, installed, busy):
        available = shutil.which("flatpak") is not None
        if busy:
            self.button.setText("Installing..." if installed else "Removing...")
        else:
            self.button.setText("Installed" if installed else "Install")
        self.button.setEnabled(available and not installed and not busy)
        self.button.setToolTip("" if available else "Flatpak is not installed")
        self.trash.setVisible(installed and not busy)


def add_captions(layout, component, indent=0):
    for text, style in ((component.description, ""), (component.note, "; font-style: italic")):
        if text:
            label = QLabel(text)
            label.setWordWrap(True)
            label.setStyleSheet("color: palette(placeholder-text)" + style)
            label.setContentsMargins(indent, 0, 0, 0)
            layout.addWidget(label)


def heading(text):
    label = QLabel(text)
    font = QFont(label.font())
    font.setBold(True)
    label.setFont(font)
    return label


class Window(QWidget):
    def __init__(self, tray_available):
        super().__init__()
        self.tray_available = tray_available
        self.quitting = False
        self.busy = {}
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        self.rows = {c.key: ProgramRow(c, self.toggle) for c in PROGRAMS}
        self.rows.update({c.key: ScriptRow(c, self.toggle) for c in SCRIPTS})
        self.status = QLabel()
        self.status.setWordWrap(True)
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.refresh)
        quit_button = QPushButton("Quit")
        quit_button.clicked.connect(self.quit)

        layout = QVBoxLayout(self)
        for title, group in (("Programs", PROGRAMS), ("Scripts", SCRIPTS)):
            layout.addWidget(heading(title))
            for c in group:
                layout.addWidget(self.rows[c.key])
            layout.addSpacing(8)
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        buttons.addWidget(refresh)
        buttons.addStretch()
        buttons.addWidget(quit_button)
        layout.addLayout(buttons)

        self.tray_actions = {}
        self.menu = QMenu()
        self.menu.addAction("Show", self.show_window)
        self.menu.addSeparator()
        for c in SCRIPTS:
            action = QAction(c.name, self.menu, checkable=True)
            action.triggered.connect(lambda checked, c=c: self.toggle(c, checked))
            self.menu.addAction(action)
            self.tray_actions[c.key] = action
        self.menu.addSeparator()
        self.menu.addAction("Quit", self.quit)
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip(APP_NAME)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self.tray_activated)
        if tray_available:
            self.tray.show()
        self.refresh()

    def refresh(self):
        states = all_states()
        for c in COMPONENTS:
            if c.key not in self.busy:
                self.show_state(c, states[c.key])

    def show_state(self, c, enabled):
        busy = c.key in self.busy
        self.rows[c.key].show_state(enabled, busy)
        action = self.tray_actions.get(c.key)
        if action:
            action.setChecked(enabled)
            action.setEnabled(not busy)

    def toggle(self, c, enable):
        if c.key in self.busy:
            return
        cmd = toggle_command(c, enable)
        if cmd is None:
            try:
                set_user_files(c, enable)
                self.status.setText(self.done_text(c, enable))
            except OSError as e:
                self.status.setText(f"Could not change {c.name}: {e}")
            self.show_state(c, is_enabled(c))
            return
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        self.busy[c.key] = proc
        self.show_state(c, enable)
        self.status.setText(f"{self.verb(c, enable, ing=True)} {c.name}...")
        proc.finished.connect(lambda code, _status: self.done(c, enable, proc, code))
        proc.errorOccurred.connect(lambda _err: self.done(c, enable, proc, -1))
        proc.start(cmd[0], cmd[1:])

    def verb(self, c, enable, ing=False):
        if c.kind == "flatpak":
            words = ("Installing", "Uninstalling") if ing else ("installed", "uninstalled")
        else:
            words = ("Enabling", "Disabling") if ing else ("enabled", "disabled")
        return words[0] if enable else words[1]

    def done_text(self, c, enable):
        text = f"{c.name} {self.verb(c, enable)}"
        if c.needs and enable:
            missing = sorted(set(c.needs) - installed_flatpaks())
            if missing:
                text += f" but it still needs the flatpaks {' and '.join(missing)}"
        return text

    def done(self, c, enable, proc, code):
        if self.busy.get(c.key) is not proc:
            return
        del self.busy[c.key]
        output = bytes(proc.readAll()).decode(errors="replace").strip()
        state = is_enabled(c)
        if state == enable:
            self.status.setText(self.done_text(c, enable))
        else:
            reason = output.splitlines()[-1] if output else proc.errorString() or f"exit {code}"
            self.status.setText(f"Could not change {c.name}: {reason}")
        self.show_state(c, state)
        proc.deleteLater()

    def show_window(self):
        self.refresh()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            if self.isVisible():
                self.hide()
            else:
                self.show_window()

    def closeEvent(self, event):
        if self.quitting or not self.tray_available:
            event.accept()
            QApplication.quit()
            return
        event.ignore()
        self.hide()

    def quit(self):
        self.quitting = True
        self.tray.hide()
        QApplication.quit()


def app_icon():
    icon = QIcon.fromTheme("input-gaming")
    if icon.isNull():
        icon = QApplication.style().standardIcon(QStyle.SP_ComputerIcon)
    return icon


def ping_running_instance():
    socket = QLocalSocket()
    socket.connectToServer(INSTANCE_KEY)
    if not socket.waitForConnected(500):
        return False
    socket.write(b"show")
    socket.waitForBytesWritten(500)
    socket.disconnectFromServer()
    return True


def main():
    if "--refresh-files" in sys.argv:
        refresh_user_files()
        return 0
    if "--release-files" in sys.argv:
        release_user_files()
        return 0
    if "--install" in sys.argv:
        key = sys.argv[sys.argv.index("--install") + 1]
        program = next(c for c in PROGRAMS if c.key == key)
        return subprocess.run(toggle_command(program, True)).returncode

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setDesktopFileName("htpc-suite")
    app.setQuitOnLastWindowClosed(False)

    if ping_running_instance():
        return 0
    QLocalServer.removeServer(INSTANCE_KEY)
    server = QLocalServer()
    server.listen(INSTANCE_KEY)

    window = Window(QSystemTrayIcon.isSystemTrayAvailable())

    def on_connection():
        server.nextPendingConnection().deleteLater()
        window.show_window()

    server.newConnection.connect(on_connection)
    if "--hidden" not in sys.argv or not window.tray_available:
        window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
