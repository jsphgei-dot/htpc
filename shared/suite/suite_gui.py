# Tray icon and window for the htpc suite that run the htpc-suite command for every change
import json
import os
import sys

from PySide6.QtCore import QProcess
from PySide6.QtGui import QAction, QFont, QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMenu,
    QMessageBox, QPushButton, QScrollArea, QStyle, QSystemTrayIcon, QToolButton, QVBoxLayout, QWidget,
)

import suite_core as core
from htpc_suite import APP_NAME, INSTANCE_KEY

CLI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "htpc_suite.py")


def app_icon():
    icon = QIcon.fromTheme("input-gaming")
    return QApplication.style().standardIcon(QStyle.SP_ComputerIcon) if icon.isNull() else icon

def add_captions(layout, c, indent=0):
    for text, style in ((c.description, ""), (c.note, "; font-style: italic")):
        if text:
            label = QLabel(text)
            label.setWordWrap(True)
            label.setStyleSheet("color: palette(placeholder-text)" + style)
            label.setContentsMargins(indent, 0, 0, 0)
            layout.addWidget(label)

class ScriptRow(QWidget):
    def __init__(self, c, on_toggle):
        super().__init__()
        self.box = QCheckBox(c.name)
        self.box.setObjectName(c.key)
        self.box.clicked.connect(lambda checked: on_toggle(c, checked))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(0)
        layout.addWidget(self.box)
        add_captions(layout, c, indent=26)

    def show_state(self, enabled, busy):
        self.box.setChecked(enabled)
        self.box.setEnabled(not busy)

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
        self.trash.setIcon(QIcon.fromTheme("user-trash", QApplication.style().standardIcon(QStyle.SP_TrashIcon)))
        self.trash.setToolTip(f"Uninstall {c.name}")
        self.trash.clicked.connect(self.confirm_uninstall)
        text = QVBoxLayout()
        text.setSpacing(0)
        text.addWidget(QLabel(c.name))
        add_captions(text, c)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.addLayout(text, 1)
        layout.addWidget(self.button)
        layout.addWidget(self.trash)

    def confirm_uninstall(self):
        if QMessageBox.question(self, APP_NAME, f"Uninstall {self.c.name}? Its settings are kept.") == QMessageBox.Yes:
            self.on_toggle(self.c, False)

    def show_state(self, installed, busy):
        if busy:
            self.button.setText("Installing..." if installed else "Removing...")
        else:
            self.button.setText("Installed" if installed else "Install")
        self.button.setEnabled(not installed and not busy)
        self.trash.setVisible(installed and not busy)

class Window(QWidget):
    def __init__(self, tray_available):
        super().__init__()
        self.tray_available = tray_available
        self.quitting = False
        self.busy = {}
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        self.resize(520, 760)
        self.rows = {c.key: (ProgramRow if c.program else ScriptRow)(c, self.toggle) for c in core.AVAILABLE}
        self.status = QLabel()
        self.status.setWordWrap(True)
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.refresh)
        quit_button = QPushButton("Quit")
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
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        layout = QVBoxLayout(self)
        layout.addWidget(scroll, 1)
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
        for c in core.SCRIPTS:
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
        states = core.all_states()
        for c in core.AVAILABLE:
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
        params = {}
        if enable and c.params:
            params = ask_params(self, c)
            if params is None:
                self.show_state(c, core.is_enabled(c))
                return
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.MergedChannels)
        self.busy[c.key] = proc
        self.show_state(c, enable)
        verbs = ("Installing", "Uninstalling") if c.program else ("Enabling", "Disabling")
        self.status.setText(f"{verbs[0] if enable else verbs[1]} {c.name}...")
        proc.finished.connect(lambda code, _status: self.done(c, enable, proc, code))
        proc.errorOccurred.connect(lambda _err: self.done(c, enable, proc, -1))
        flag = "--enable" if enable else "--disable"
        proc.start(sys.executable, [CLI, flag, c.key, "--params-stdin"])
        proc.write(json.dumps(params).encode())
        proc.closeWriteChannel()

    def done(self, c, enable, proc, code):
        if self.busy.get(c.key) is not proc:
            return
        del self.busy[c.key]
        output = bytes(proc.readAll()).decode(errors="replace").strip()
        state = core.is_enabled(c)
        if state == enable and code == 0:
            self.status.setText(output or c.name)
        else:
            lines = [l for l in output.splitlines() if l.strip()]
            reason = lines[-1] if lines else proc.errorString() or f"exit {code}"
            self.status.setText(reason if reason.startswith("Could not") else f"Could not change {c.name}: {reason}")
        self.show_state(c, state)
        proc.deleteLater()

    def show_window(self):
        self.refresh()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.hide() if self.isVisible() else self.show_window()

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


def ask_params(parent, c):
    dialog = QDialog(parent)
    dialog.setWindowTitle(c.name)
    form = QFormLayout(dialog)
    edits = {}
    for p in c.params:
        edit = QLineEdit()
        edit.setObjectName(p.name)
        if p.secret:
            edit.setEchoMode(QLineEdit.Password)
        form.addRow(p.prompt, edit)
        edits[p.name] = edit
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    if dialog.exec() != QDialog.Accepted:
        return None
    return {f: e.text() for f, e in edits.items()}


def run(hidden):
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setDesktopFileName("htpc-suite")
    app.setQuitOnLastWindowClosed(False)
    socket = QLocalSocket()
    socket.connectToServer(INSTANCE_KEY)
    if socket.waitForConnected(500):
        socket.write(b"show")
        socket.waitForBytesWritten(500)
        socket.disconnectFromServer()
        return 0
    QLocalServer.removeServer(INSTANCE_KEY)
    server = QLocalServer()
    server.listen(INSTANCE_KEY)
    window = Window(QSystemTrayIcon.isSystemTrayAvailable())

    def on_connection():
        server.nextPendingConnection().deleteLater()
        window.show_window()

    server.newConnection.connect(on_connection)
    if not hidden or not window.tray_available:
        window.show()
    return app.exec()
