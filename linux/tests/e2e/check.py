#!/usr/bin/env python3
# End to end checks run as the tester user inside the e2e container
# Takes one phase name install gui after-reboot or uninstall
import os
import subprocess
import sys
import time
from pathlib import Path

import dbus

SRC = Path("/src/linux")
KIOSK_SRC = Path("/youtube-tv-kiosk")
HOME = Path.home()
USER = os.environ["USER"]
BIN = HOME / ".local/bin/htpc-suite"
SHARE = HOME / ".local/share/htpc-suite"
SNI_LOG = Path("/tmp/sni-items")
TITLE = "^HTPC Suite$"
BAK = ".htpc-suite.bak"
STEAM_AUTOSTART = HOME / ".config/autostart/steam.desktop"
MY_STEAM = "[Desktop Entry]\nName=My own Steam entry\n"
KIOSK = HOME / ".local/bin/youtube-tv-kiosk.sh"
DEV_KIOSK = HOME / "dev/youtube-tv-kiosk.sh"
UBLOCK = HOME / ".var/app/com.brave.Browser/data/ublock-origin"
ES_SYSTEMS = HOME / "ES-DE/custom_systems/es_systems.xml"
DENY = Path("/tmp/pkexec-deny")
os.environ["DISPLAY"] = ":99"

EXPECTED = {
    "l3r3-quit": True,
    "steam-autostart": False,
    "youtube-tv-kiosk": True,
    "es-de": True,
    "autologin": True,
    "usb-wake": False,
    "controller-wake": True,
    "ballin-symlink": True,
    "powercap": False,
}
NAMES = {
    "l3r3-quit": "L3 + R3 quit",
    "steam-autostart": "Steam Big Picture at login",
    "youtube-tv-kiosk": "YouTube TV kiosk",
    "es-de": "ES-DE emulator rules",
    "autologin": "Autologin",
    "usb-wake": "USB wake",
    "controller-wake": "Controller wake rule",
    "ballin-symlink": "Emulation drive link",
    "powercap": "CPU power readings",
}
passed = 0


def check(cond, what):
    global passed
    if not cond:
        print(f"FAIL {what}", flush=True)
        sys.exit(1)
    passed += 1
    print(f"ok   {what}", flush=True)


def run(*cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def wait_for(fn, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.2)
    return False


def onoff(want):
    return "on" if want else "off"


def unit_state(unit, user=False):
    return run("systemctl", *(["--user"] if user else []), "is-enabled", unit).stdout.strip()


def unit_active(unit, user=False):
    return run("systemctl", *(["--user"] if user else []), "is-active", unit).stdout.strip() == "active"


def switchfin_installed():
    return run("flatpak", "info", "fun.dragonfly.switchfin").returncode == 0


def system_state(key):
    if key == "l3r3-quit":
        return unit_state("l3r3-quit.service", user=True) == "enabled"
    if key == "steam-autostart":
        return STEAM_AUTOSTART.exists()
    if key == "youtube-tv-kiosk":
        return os.path.lexists(KIOSK)
    if key == "es-de":
        return ES_SYSTEMS.exists()
    if key == "autologin":
        p = Path("/etc/plasmalogin.conf")
        return p.exists() and f"User={USER}" in p.read_text()
    if key == "usb-wake":
        return unit_state("usb-wake.service") == "enabled"
    if key == "controller-wake":
        return Path("/etc/udev/rules.d/99-controller-wakeup.rules").exists()
    if key == "ballin-symlink":
        return unit_state("ballin-symlink.path") == "enabled"
    if key == "powercap":
        return Path("/etc/udev/rules.d/99-powercap.rules").exists()


def window_visible():
    return run("xdotool", "search", "--onlyvisible", "--name", TITLE).returncode == 0


def start_display():
    if run("pgrep", "-x", "Xvfb").returncode != 0:
        subprocess.Popen(["Xvfb", ":99", "-screen", "0", "1280x800x24"], stderr=subprocess.DEVNULL)
    SNI_LOG.unlink(missing_ok=True)
    SNI_LOG.touch()
    subprocess.Popen([sys.executable, str(SRC / "tests/e2e/sni_watcher.py"), str(SNI_LOG)])
    check(wait_for(lambda: run("xdotool", "getdisplaygeometry").returncode == 0), "virtual display is up")
    bus = dbus.SessionBus()
    check(wait_for(lambda: bus.name_has_owner("org.kde.StatusNotifierWatcher")), "fake tray host is up")


def tray_from_log():
    service, _, path = SNI_LOG.read_text().split()[-1].partition("/")
    return Tray(service, "/" + (path or "StatusNotifierItem"))


def start_app(*args):
    proc = subprocess.Popen([str(BIN), *args])
    check(wait_for(lambda: SNI_LOG.read_text().strip() != ""), "app registered its tray icon")
    return proc, tray_from_log()


class Tray:
    def __init__(self, service, path):
        bus = dbus.SessionBus()
        self.item = bus.get_object(service, path)
        props = dbus.Interface(self.item, dbus.PROPERTIES_IFACE)
        self.tooltip = props.Get("org.kde.StatusNotifierItem", "ToolTip")
        menu_path = props.Get("org.kde.StatusNotifierItem", "Menu")
        self.menu = dbus.Interface(bus.get_object(service, menu_path), "com.canonical.dbusmenu")

    def click(self):
        dbus.Interface(self.item, "org.kde.StatusNotifierItem").Activate(0, 0)

    def entries(self):
        self.menu.AboutToShow(0)
        _, (_, _, children) = self.menu.GetLayout(0, -1, [])
        found = {}
        for cid, props, _ in children:
            label = str(props.get("label", "")).replace("_", "").replace("&", "")
            found[label] = (int(cid), props)
        return found

    def checked(self, name):
        return int(self.entries()[name][1].get("toggle-state", 0)) == 1

    def trigger(self, name):
        cid = self.entries()[name][0]
        self.menu.Event(cid, "clicked", dbus.String("", variant_level=1), dbus.UInt32(0))


def send_close():
    from Xlib import X, display, protocol

    wid = int(run("xdotool", "search", "--onlyvisible", "--name", TITLE).stdout.split()[0])
    d = display.Display()
    win = d.create_resource_object("window", wid)
    protocols = d.intern_atom("WM_PROTOCOLS")
    delete = d.intern_atom("WM_DELETE_WINDOW")
    event = protocol.event.ClientMessage(window=win, client_type=protocols, data=(32, [delete, X.CurrentTime, 0, 0, 0]))
    win.send_event(event, event_mask=X.NoEventMask)
    d.flush()


def phase_install():
    STEAM_AUTOSTART.parent.mkdir(parents=True, exist_ok=True)
    STEAM_AUTOSTART.write_text(MY_STEAM)
    DEV_KIOSK.parent.mkdir(parents=True, exist_ok=True)
    DEV_KIOSK.write_text("# dev checkout\n")
    KIOSK.parent.mkdir(parents=True, exist_ok=True)
    KIOSK.symlink_to(DEV_KIOSK)

    out = run("bash", str(SRC / "install.sh"), "--kiosk-zip", "/kiosk-release.zip")
    print(out.stdout + out.stderr)
    check(out.returncode == 0, "installer exits cleanly")
    check("Installing the htpc suite" in out.stdout, "first run is treated as an install")
    check(BIN.exists() and os.access(BIN, os.X_OK), "htpc-suite launcher installed")
    auto = (HOME / ".config/autostart/htpc-suite.desktop").read_text()
    check(f"Exec={BIN} --hidden" in auto, "tray app autostarts hidden at login")
    check((HOME / ".local/share/applications/htpc-suite.desktop").exists(), "app menu entry installed")
    check("%h/.local/bin/l3r3-quit.py" in (HOME / ".config/systemd/user/l3r3-quit.service").read_text(), "user unit uses the home of whoever installs it")
    ballin = run("cat", "/etc/systemd/system/ballin-symlink.service").stdout
    check(f"/run/media/{USER}/Ballin" in ballin and "redacted" not in ballin, "ballin link templated to this user")
    rule = run("sudo", "cat", "/etc/polkit-1/rules.d/49-htpc-suite.rules").stdout
    check(f'subject.user == "{USER}"' in rule, "polkit rule scoped to this user")
    helper = run("stat", "-c", "%U %a", "/usr/local/libexec/htpc-suite-helper").stdout.split()
    check(helper == ["root", "755"], "helper is root owned and not writable by the user")

    staged = SHARE / "files/youtube-tv-kiosk"
    check((staged / "youtube-tv-kiosk.sh").read_bytes() == (KIOSK_SRC / "linux/youtube-tv-kiosk.sh").read_bytes(), "kiosk staged from the sibling checkout")
    check((staged / "inject.js").read_bytes() == (KIOSK_SRC / "shared/inject.js").read_bytes(), "kiosk page script staged")
    check((staged / "youtube-tv-adlog").exists(), "kiosk log reader staged")
    check((staged / "ublock-origin/manifest.json").exists(), "uBlock Origin downloaded from the kiosk release")
    wrapper = (SHARE / "files/es-de/retroarch-xcb-wrapper.sh").read_text()
    check(str(HOME) in wrapper and "/home/user" not in wrapper, "retroarch wrapper templated to this user")

    for key in ("l3r3-quit", "es-de", "autologin", "usb-wake", "controller-wake", "ballin-symlink", "powercap"):
        check(not system_state(key), f"{key} stays off after install")
    check(not switchfin_installed(), "Switchfin not installed without asking")
    check(STEAM_AUTOSTART.read_text() == MY_STEAM, "existing Steam autostart left alone")
    check(KIOSK.is_symlink() and DEV_KIOSK.read_text() == "# dev checkout\n", "existing kiosk symlink left alone")
    check(Path("/etc/plasmalogin.conf").read_text().startswith("# distro default"), "login config untouched")
    check(not Path(f"/etc/plasmalogin.conf{BAK}").exists(), "no login config backup until autologin is switched on")

    run("sudo", "systemctl", "stop", "polkit")
    out = run("sudo", "timeout", "3", "/usr/lib/polkit-1/polkitd")
    log = out.stdout + out.stderr
    check("Entering main event loop" in log and "Error" not in log, "polkit compiles the rule without errors")
    bad = run("sudo", "/usr/local/libexec/htpc-suite-helper", "enable", "../../etc/shadow")
    check(bad.returncode == 2, "helper rejects unknown components")


def phase_gui():
    start_display()
    proc, tray = start_app("--hidden")
    check("HTPC Suite" in str(tray.tooltip), "tray tooltip names the app")
    time.sleep(1)
    check(not window_visible(), "starts hidden in the tray")
    tray.click()
    check(wait_for(window_visible), "tray click opens the window")
    tray.click()
    check(wait_for(lambda: not window_visible()), "tray click again hides it")

    second = run(str(BIN), timeout=15)
    check(second.returncode == 0, "second launch exits instead of starting a duplicate")
    check(wait_for(window_visible), "second launch brings up the running window")
    send_close()
    check(wait_for(lambda: not window_visible()), "closing the window hides it")
    time.sleep(1)
    check(proc.poll() is None, "app keeps running in the tray after close")

    for key in NAMES:
        check(tray.checked(NAMES[key]) == system_state(key), f"tray menu shows {key} state")
    for key in ("l3r3-quit", "autologin", "usb-wake", "powercap"):
        tray.trigger(NAMES[key])
        check(wait_for(lambda: system_state(key)), f"tray menu turns {key} on")
        check(wait_for(lambda: tray.checked(NAMES[key])), f"tray menu shows {key} on")
    check(Path(f"/etc/plasmalogin.conf{BAK}").read_text().startswith("# distro default"), "switching autologin on backs up the login config")
    check(wait_for(lambda: unit_active("l3r3-quit.service", user=True)), "l3r3-quit started")
    for key in ("usb-wake", "powercap"):
        tray.trigger(NAMES[key])
        check(wait_for(lambda: not system_state(key)), f"tray menu turns {key} back off")

    drive_window()

    tray.click()
    check(wait_for(window_visible), "window reopens from the tray")
    for key, want in EXPECTED.items():
        check(wait_for(lambda: tray.checked(NAMES[key]) == want), f"running app reflects {key} after refresh")
    tray.trigger("Quit")
    check(wait_for(lambda: proc.poll() is not None), "quit from the tray menu exits")


def drive_window():
    from PySide6.QtWidgets import QApplication, QMessageBox

    sys.path.insert(0, str(SHARE))
    import htpc_suite

    app = QApplication.instance() or QApplication([])
    win = htpc_suite.Window(tray_available=False)
    win.show()

    def settle():
        end = time.time() + 20
        while win.busy and time.time() < end:
            app.processEvents()
            time.sleep(0.05)
        app.processEvents()

    def click(key, want):
        win.rows[key].box.click()
        settle()
        check(system_state(key) == want, f"window checkbox turns {key} {onoff(want)}")
        check(win.rows[key].box.isChecked() == want, f"checkbox shows {key} {onoff(want)}")

    click("steam-autostart", False)
    check(Path(f"{STEAM_AUTOSTART}{BAK}").read_text() == MY_STEAM, "switching off keeps the existing Steam entry as a backup")
    click("steam-autostart", True)
    check("bigpicture" in STEAM_AUTOSTART.read_text(), "switching on installs the suite Steam entry")
    click("steam-autostart", False)

    click("youtube-tv-kiosk", False)
    check(Path(f"{KIOSK}{BAK}").is_symlink(), "kiosk symlink kept as a backup")
    click("youtube-tv-kiosk", True)
    check(not KIOSK.is_symlink() and KIOSK.read_bytes() == (KIOSK_SRC / "linux/youtube-tv-kiosk.sh").read_bytes(), "kiosk launcher installed")
    check(os.access(KIOSK, os.X_OK) and (HOME / ".local/bin/inject.js").exists(), "kiosk launcher executable with its page script")
    check((UBLOCK / "manifest.json").exists(), "uBlock Origin placed for Brave")
    check((HOME / "youtube-tv.gamecontroller.amgp").exists(), "kiosk controller profile placed")
    check(DEV_KIOSK.read_text() == "# dev checkout\n", "the symlinked dev checkout was never written through")
    check("still needs the flatpaks" in win.status.text(), "window warns that the kiosk flatpaks are missing")

    click("es-de", True)
    click("es-de", False)
    check(not (HOME / "bin/retroarch-xcb-wrapper.sh").exists(), "ES-DE switch off removes the wrapper")
    click("es-de", True)

    for key in ("controller-wake", "ballin-symlink"):
        click(key, True)
        click(key, False)
        click(key, True)
    click("autologin", False)
    check(Path("/etc/plasmalogin.conf").read_text().startswith("# distro default"), "turning autologin off restores the original login config")
    click("autologin", True)

    row = win.rows["switchfin"]
    check(row.button.text() == "Install" and row.button.isEnabled() and not row.trash.isVisibleTo(win), "Switchfin offers an install button")
    row.button.click()
    settle()
    check(switchfin_installed(), "install button installs Switchfin")
    check("install --user" in (HOME / ".flatpak-calls").read_text(), "Switchfin installs per user without root")
    check(row.button.text() == "Installed" and not row.button.isEnabled(), "install button greys out once installed")
    check(row.trash.isVisibleTo(win), "trash icon appears once installed")
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.No)
    row.trash.click()
    settle()
    check(switchfin_installed(), "declining the confirm keeps Switchfin")
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
    row.trash.click()
    settle()
    check(not switchfin_installed(), "trash icon uninstalls Switchfin")
    check(row.button.text() == "Install" and row.button.isEnabled() and not row.trash.isVisibleTo(win), "install button comes back after uninstall")
    row.button.click()
    settle()
    check(switchfin_installed(), "Switchfin installed again")

    DENY.touch()
    win.rows["usb-wake"].box.click()
    settle()
    check(not system_state("usb-wake") and not win.rows["usb-wake"].box.isChecked(), "failed elevation leaves usb-wake off")
    check("Could not change" in win.status.text(), "failed elevation is reported in the window")
    DENY.unlink()
    win.quitting = True
    win.close()
    for key, want in EXPECTED.items():
        check(system_state(key) == want, f"{key} is {onoff(want)} before reboot")


def phase_after_reboot():
    for key, want in EXPECTED.items():
        check(system_state(key) == want, f"{key} still {onoff(want)} after reboot")
    check(switchfin_installed(), "Switchfin still installed after reboot")
    check(unit_active("ballin-symlink.path"), "ballin path watcher started at boot")
    check(not unit_active("usb-wake.service"), "usb-wake did not run at boot")

    start_display()
    proc, tray = start_app("--hidden")
    for key, want in EXPECTED.items():
        check(tray.checked(NAMES[key]) == want, f"app shows {key} {onoff(want)} after reboot")
    phase_update(proc)


def main_pid(unit):
    return run("systemctl", "--user", "show", "-p", "MainPID", "--value", unit).stdout.strip()


def phase_update(old_app):
    app_py = SHARE / "htpc_suite.py"
    quit_py = HOME / ".local/bin/l3r3-quit.py"
    tampered = [app_py, quit_py, KIOSK, ES_SYSTEMS]
    for path in tampered:
        path.write_text(path.read_text() + "\n# stale\n")
    run("systemctl", "--user", "start", "l3r3-quit.service")
    old_pid = main_pid("l3r3-quit.service")
    check(old_pid != "0", "l3r3-quit running before the update")
    SNI_LOG.write_text("")

    out = run("bash", str(SRC / "install.sh"), "--kiosk-zip", "/kiosk-release.zip")
    print(out.stdout + out.stderr)
    check(out.returncode == 0, "rerunning the installer exits cleanly")
    check("Updating the htpc suite" in out.stdout, "rerun is treated as an update")
    check(app_py.read_bytes() == (SRC / "suite/htpc_suite.py").read_bytes(), "update refreshes the tray app")
    check(quit_py.read_bytes() == (SRC / "bin/l3r3-quit.py").read_bytes(), "update refreshes l3r3-quit")
    check(KIOSK.read_bytes() == (KIOSK_SRC / "linux/youtube-tv-kiosk.sh").read_bytes(), "update refreshes the switched on kiosk")
    check("# stale" not in ES_SYSTEMS.read_text(), "update refreshes the switched on ES-DE rules")
    check(not STEAM_AUTOSTART.exists(), "update leaves a switched off script off")
    check(Path(f"{STEAM_AUTOSTART}{BAK}").read_text() == MY_STEAM, "update keeps the backup of an existing file")
    check(not any(Path(f"{p}{BAK}").exists() for p in (app_py, quit_py)), "update does not back up its own older files")
    check(wait_for(lambda: old_app.poll() is not None), "update stops the old tray app")
    check(wait_for(lambda: SNI_LOG.read_text().strip() != ""), "update starts the new tray app in the tray")
    time.sleep(1)
    check(not window_visible(), "restarted tray app stays hidden")
    new_pid = main_pid("l3r3-quit.service")
    check(new_pid not in ("0", old_pid), "update restarts a running l3r3-quit")
    for key, want in EXPECTED.items():
        check(system_state(key) == want, f"update keeps {key} {onoff(want)}")
    tray = tray_from_log()
    for key, want in EXPECTED.items():
        check(tray.checked(NAMES[key]) == want, f"updated app shows {key} {onoff(want)}")
    tray.trigger("Quit")


def phase_uninstall():
    out = run("bash", str(SRC / "install.sh"), "--uninstall")
    print(out.stdout + out.stderr)
    check(out.returncode == 0, "uninstall exits cleanly")
    check(not BIN.exists() and not SHARE.exists(), "launcher and staged files removed")
    check(not (HOME / ".config/autostart/htpc-suite.desktop").exists(), "tray autostart removed")
    check(not Path("/usr/local/libexec/htpc-suite-helper").exists(), "helper removed")
    check(run("sudo", "test", "-e", "/etc/polkit-1/rules.d/49-htpc-suite.rules").returncode != 0, "polkit rule removed")
    check(not Path("/etc/systemd/system/usb-wake.service").exists(), "system units removed")
    check(not Path("/etc/udev/rules.d/99-controller-wakeup.rules").exists(), "udev rules removed")
    check(Path("/etc/plasmalogin.conf").read_text().startswith("# distro default"), "original login config restored")
    check(not Path(f"/etc/plasmalogin.conf{BAK}").exists(), "login config backup cleaned up")
    check(unit_state("l3r3-quit.service", user=True) not in ("enabled", "static"), "l3r3-quit unit gone")
    check(STEAM_AUTOSTART.read_text() == MY_STEAM, "existing Steam entry restored")
    check(KIOSK.is_symlink() and KIOSK.resolve() == DEV_KIOSK, "kiosk symlink to the dev checkout restored")
    check(DEV_KIOSK.read_text() == "# dev checkout\n", "dev checkout untouched")
    check(not ES_SYSTEMS.exists() and not (HOME / "bin/retroarch-xcb-wrapper.sh").exists(), "ES-DE rules removed")
    check(not UBLOCK.exists(), "uBlock Origin copy removed")
    check(switchfin_installed(), "Switchfin left installed")


phase = {"install": phase_install, "gui": phase_gui, "after-reboot": phase_after_reboot, "uninstall": phase_uninstall}[sys.argv[1]]
phase()
print(f"{sys.argv[1]}: {passed} checks passed", flush=True)
