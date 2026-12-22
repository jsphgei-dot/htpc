#!/usr/bin/env python3
# End to end checks run as the tester user inside the e2e container
# Takes one phase name install cli gui after-reboot or uninstall
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path


SRC = Path("/src/linux")
SUITE_SRC = Path("/src/shared/suite")
sys.path.insert(0, str(SUITE_SRC))
import steam_games  # noqa: E402
import vdf  # noqa: E402

# A made up add-on in place of a real one, which keeps the add-on loader and staging tested
ADD_ON_SRC = Path("/src/linux/tests/e2e/couch-tv")
HOME = Path.home()
USER = os.environ["USER"]
BIN = HOME / ".local/bin/htpc-suite"
SHARE = HOME / ".local/share/htpc-suite"
CONFIG = HOME / ".config/htpc-suite"
SNI_LOG = Path("/tmp/sni-items")
TITLE = "^HTPC Suite$"
BAK = ".htpc-suite.bak"
STEAM_AUTOSTART = HOME / ".config/autostart/steam.desktop"
# Plasma's login screen has one config the suite backs up, while LightDM and SDDM get a drop in of the suite's
# own next to the distribution's config, which stays untouched
PLASMA_LOGIN = Path("/etc/plasmalogin.conf")
if PLASMA_LOGIN.exists():
    DROPIN = DISTRO_LOGIN = USER_KEY = None
elif Path("/etc/lightdm").is_dir():
    DROPIN = Path("/etc/lightdm/lightdm.conf.d/90-htpc-suite-autologin.conf")
    DISTRO_LOGIN, USER_KEY = Path("/etc/lightdm/lightdm.conf.d/70-linuxmint.conf"), "autologin-user"
else:
    DROPIN = Path("/etc/sddm.conf.d/zz-htpc-suite-autologin.conf")
    DISTRO_LOGIN, USER_KEY = Path("/etc/sddm.conf.d/kde_settings.conf"), "User"
DROP_IN_LOGIN = DROPIN is not None
MY_STEAM = "[Desktop Entry]\nName=My own Steam entry\n"
TV = HOME / ".local/bin/couch-tv.sh"
DEV_TV = HOME / "dev/couch-tv.sh"
KWINRULES = HOME / ".config/kwinrulesrc"
MY_KWIN = "[General]\ncount=1\nrules=mine\n\n[mine]\nDescription=Mine\nwmclass=foo\n"
DENY = Path("/tmp/pkexec-deny")
FLATPAKS = HOME / ".flatpak-stub"
CEMU = HOME / ".config/Cemu/settings.xml"
CEMU_PROFILE = HOME / ".var/app/info.cemu.Cemu/htpc/config/Cemu/settings.xml"
MY_CEMU = "<mine/>\n"
CEMU_APPIMAGE = HOME / "Applications/Cemu.AppImage"
EMUDECK = HOME / ".config/EmuDeck/settings.sh"
COUCH = HOME / ".local/bin/htpc-couch.sh"
ROMS = HOME / "Emulation/roms"
FAKE_SHARE = HOME / "fake-share"
HAND_ROM = ROMS / "nes/Hand Made.nes"
STEAM_USER = HOME / ".local/share/Steam/userdata/4242/config"
GRID = STEAM_USER / "grid"
WIPEOUT, SMASH, MY_GAME = 2404586707, 2851778552, 2222222222
# Linux shortcuts the suite places get ids of their own, made from the manifest's
SUITE_WIPEOUT, SMASH = steam_games.local_id(WIPEOUT), steam_games.local_id(SMASH)
OLD_WIPEOUT_EXE = '"/old/azahar.sh" "/old/Wipeout 3.cci"'
WHERE = HOME / "Emulation/roms-share"
FSTAB_LINE = "//oldserver/ROMs /home/tester/Emulation/roms-share cifs"
API = 8765
os.environ["HTPC_SUITE_SGDB"] = f"http://127.0.0.1:{API}/sgdb"

EXPECTED = {
    "l3r3-quit": True,
    "steam-autostart": False,
    "couch-tv": True,
    "autologin": True,
    "usb-wake": False,
    "controller-wake": True,
    "rom-share": True,
    "rom-links": True,
    "steam-games": True,
    "emulator-settings": True,
    "phone-screen": True,
    "window-rules": True,
}
NAMES = {
    "l3r3-quit": "L3 + R3 close",
    "steam-autostart": "Steam Big Picture at sign in",
    "couch-tv": "Couch TV",
    "autologin": "Automatic sign in",
    "usb-wake": "USB wake",
    "controller-wake": "Controller wake rule",
    "rom-share": "Shared ROM folder",
    "rom-links": "ROM library links",
    "steam-games": "Steam game shortcuts",
    "emulator-settings": "Emulator settings",
    "phone-screen": "Phone bottom screen",
    "window-rules": "Emulator window rules",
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


def installer(*args, stdin=None):
    out = run("bash", str(SRC / "install.sh"), *args, input=stdin)
    print(out.stdout + out.stderr)
    return out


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


SUITE_FLATPAK_CONF = Path("/etc/flatpak/installations.d/htpc-suite.conf")


def access(app):
    try:
        return (SHARE / "flatpak-access" / app).read_text().split()
    except OSError:
        return []


def elevator_answers():
    import socket

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        try:
            s.connect("/run/htpc-suite/elevator.sock")
        except OSError:
            return False
    return True


def flatpak_installed(app):
    return run("flatpak", "info", app).returncode == 0


def share_unit():
    return run("systemd-escape", "--path", str(WHERE)).stdout.strip()


def shortcuts():
    data = vdf.loads((STEAM_USER / "shortcuts.vdf").read_bytes())["shortcuts"]
    return {s["appid"] & 0xFFFFFFFF: s for s in data.values()}


def system_state(key):
    if key == "l3r3-quit":
        return unit_state("l3r3-quit.service", user=True) == "enabled"
    if key == "steam-autostart":
        return STEAM_AUTOSTART.exists()
    if key == "couch-tv":
        return os.path.lexists(TV)
    if key == "autologin":
        if DROP_IN_LOGIN:
            return DROPIN.exists() and f"{USER_KEY}={USER}" in DROPIN.read_text()
        return PLASMA_LOGIN.exists() and f"User={USER}" in PLASMA_LOGIN.read_text()
    if key == "usb-wake":
        return unit_state("usb-wake.service") == "enabled"
    if key == "controller-wake":
        return Path("/etc/udev/rules.d/99-controller-wakeup.rules").exists()
    if key == "rom-share":
        return unit_state(f"{share_unit()}.automount") in ("enabled", "generated")
    if key == "rom-links":
        return unit_state("rom-links.timer", user=True) == "enabled"
    if key == "steam-games":
        return run(str(HOME / ".local/bin/htpc-steam-games"), "status").returncode == 0
    if key == "emulator-settings":
        owned = SHARE / "owned"
        return owned.exists() and str(CEMU_PROFILE) in owned.read_text().splitlines()
    if key == "phone-screen":
        return (HOME / ".local/bin/ds-bottom-screen").exists()
    if key == "window-rules":
        return KWINRULES.exists() and "cemu-tv" in kwin_rules()


def kwin_rules():
    lines = KWINRULES.read_text().splitlines()
    for key in ("Order=", "rules="):
        for line in lines:
            if line.startswith(key):
                return line[len(key) :].split(",")
    return []


# Serves the SteamGridDB answers and art files the suite asks for
class FakeApi(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, kind="application/json", code=200):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        parts = url.path.strip("/").split("/")
        base = f"http://127.0.0.1:{API}"
        if parts[0] == "files":
            return self.reply(f"file {parts[1]}".encode(), "application/octet-stream")
        if parts[0] != "sgdb":
            return self.reply({}, code=404)
        if self.headers.get("Authorization") != "Bearer testkey":
            return self.reply({"success": False}, code=401)
        if parts[1] == "search":
            term = urllib.parse.unquote(parts[3])
            return self.reply({"data": [{"id": 999, "name": term}]})
        if parts[1] in ("grids", "heroes", "logos", "icons") and parts[2] == "game":
            game = int(parts[3])
            query = urllib.parse.parse_qs(url.query)
            tall = "600x900" in query.get("dimensions", [""])[0]
            first = game * 10 + (1 if tall else 0)
            ids = [first, 51971, 713295, 126476, 82922, 91712]
            ext = "jpg" if parts[1] == "heroes" else "png"
            return self.reply({"data": [{"id": i, "url": f"{base}/files/art-{i}.{ext}"} for i in ids]})
        return self.reply({}, code=404)


def start_api():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", API), FakeApi)
    threading.Thread(target=server.serve_forever, daemon=True).start()


def window_visible():
    return run("xdotool", "search", "--onlyvisible", "--name", TITLE).returncode == 0


WATCHER = "org.kde.StatusNotifierWatcher"
ITEM = "org.kde.StatusNotifierItem"
MENU = "com.canonical.dbusmenu"


# Strips busctl's type and data wrapping from every value, so a reply reads like plain Python values
def plain(value):
    if isinstance(value, dict) and set(value) == {"type", "data"}:
        return plain(value["data"])
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    return value


# A session bus call through busctl, which every container has with systemd, so the checks need no D-Bus bindings
# built for the suite's own Python
def bus(*args):
    # The -- keeps a negative argument like GetLayout's -1 from reading as an option
    out = run("busctl", "--user", "--json=short", "--", *args)
    if out.returncode != 0:
        raise RuntimeError(f"busctl {' '.join(args)}: {out.stderr.strip()}")
    return plain(json.loads(out.stdout)) if out.stdout.strip() else None


def watcher_up():
    try:
        return bus("call", "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameHasOwner", "s", WATCHER) == [True]
    except RuntimeError:
        return False


def start_display():
    os.environ["DISPLAY"] = ":99"
    if run("pgrep", "-x", "Xvfb").returncode != 0:
        subprocess.Popen(["Xvfb", ":99", "-screen", "0", "1280x800x24"], stderr=subprocess.DEVNULL)
    SNI_LOG.unlink(missing_ok=True)
    SNI_LOG.touch()
    # The stand in tray host needs D-Bus and GLib bindings the suite's own Python doesn't have, and no suite code
    subprocess.Popen(["/usr/bin/python3", str(SRC / "tests/e2e/sni_watcher.py"), str(SNI_LOG)])
    check(wait_for(lambda: run("xdotool", "getdisplaygeometry").returncode == 0), "virtual display is up")
    check(wait_for(watcher_up), "fake tray host is up")


def tray_from_log():
    service, _, path = SNI_LOG.read_text().split()[-1].partition("/")
    return Tray(service, "/" + (path or "StatusNotifierItem"))


def start_app(*args):
    proc = subprocess.Popen([str(BIN), *args])
    check(wait_for(lambda: SNI_LOG.read_text().strip() != ""), "app registered its tray icon")
    return proc, tray_from_log()


class Tray:
    def __init__(self, service, path):
        self.service, self.path = service, path
        self.tooltip = bus("get-property", service, path, ITEM, "ToolTip")
        self.menu = bus("get-property", service, path, ITEM, "Menu")

    def click(self):
        bus("call", self.service, self.path, ITEM, "Activate", "ii", "0", "0")

    def entries(self):
        bus("call", self.service, self.menu, MENU, "AboutToShow", "i", "0")
        _, (_, _, children) = bus("call", self.service, self.menu, MENU, "GetLayout", "iias", "0", "-1", "0")
        found = {}
        # Part toggles sit in one submenu per group
        while children:
            cid, props, sub = children.pop()
            label = str(props.get("label", "")).replace("_", "").replace("&", "")
            found[label] = (int(cid), props)
            children.extend(sub)
        return found

    def checked(self, name):
        return int(self.entries()[name][1].get("toggle-state", 0)) == 1

    # The app greys an item out while its change is still running
    def ready(self, name):
        return bool(self.entries()[name][1].get("enabled", True))

    def trigger(self, name):
        cid = self.entries()[name][0]
        bus("call", self.service, self.menu, MENU, "Event", "isvu", str(cid), "clicked", "s", "", "0")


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


def write(path, text, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(mode)


def seed_steam():
    entries = {
        "0": {"appid": vdf.signed(MY_GAME), "appname": "My Game", "exe": '"/usr/bin/true"', "StartDir": "/usr/bin/", "LaunchOptions": "", "tags": {}},
        "1": {
            "appid": vdf.signed(WIPEOUT),
            "appname": "Wipeout 3",
            "exe": OLD_WIPEOUT_EXE,
            "StartDir": "/old",
            "LaunchOptions": "",
            "tags": {"0": "Nintendo 3DS - Azahar (Standalone)"},
        },
    }
    STEAM_USER.mkdir(parents=True, exist_ok=True)
    (STEAM_USER / "shortcuts.vdf").write_bytes(vdf.dumps({"shortcuts": entries}))
    write(GRID / f"{WIPEOUT}p.png", "OLD")


def tv_script():
    return (ADD_ON_SRC / "couch-tv.sh").read_text().replace("@HOME@", str(HOME))


def phase_install():
    shutil.copytree(ADD_ON_SRC, SHARE / "add-ons/couch-tv")
    write(STEAM_AUTOSTART, MY_STEAM)
    write(DEV_TV, "# dev checkout\n")
    TV.parent.mkdir(parents=True, exist_ok=True)
    TV.symlink_to(DEV_TV)
    write(FLATPAKS, "org.libretro.RetroArch\norg.azahar_emu.Azahar\n")
    write(CEMU, MY_CEMU)
    write(CEMU_APPIMAGE, "appimage", 0o755)
    write(EMUDECK, "emudeck=1\n")
    write(HAND_ROM, "rom")
    # The pinned Sunshine already unpacked, since the container has no network to download it
    pin = next(line.split()[1] for line in (SUITE_SRC / "release-pins").read_text().splitlines() if line.startswith("sunshine "))
    write(SHARE / "sunshine/app/AppRun", "#!/bin/sh\n", 0o755)
    write(SHARE / "sunshine/release", pin + "\n")
    # What an older suite left for the phone bottom screen over VNC, which the update takes away
    write(HOME / ".config/ds-bottom-screen/x11vnc.pass", "pass")
    write(KWINRULES, MY_KWIN)
    seed_steam()

    out = installer()
    check(out.returncode == 0, "installer exits cleanly")
    check("Installing the htpc suite" in out.stdout, "first run is treated as an install")
    check(BIN.exists() and os.access(BIN, os.X_OK), "htpc-suite launcher installed")
    for cmd in ("htpc-rom-links", "htpc-steam-games", "htpc-game-list"):
        check(os.access(HOME / ".local/bin" / cmd, os.X_OK), f"{cmd} command installed")
    auto = (HOME / ".config/autostart/htpc-suite.desktop").read_text()
    check(f"Exec={BIN} --hidden" in auto, "tray app autostarts hidden at login")
    check((HOME / ".local/share/applications/htpc-suite.desktop").exists(), "app menu entry installed")
    check(
        "%h/.local/bin/l3r3-quit.py" in (HOME / ".config/systemd/user/l3r3-quit.service").read_text(),
        "user unit uses the home of whoever installs it",
    )
    rule = run("sudo", "cat", "/etc/polkit-1/rules.d/49-htpc-suite.rules").stdout
    check(f'subject.user == "{USER}"' in rule, "polkit rule scoped to this user")
    helper = run("stat", "-c", "%U %a", "/usr/local/libexec/htpc-suite-helper").stdout.split()
    check(helper == ["root", "755"], "helper is root owned and not writable by the user")

    check((SHARE / "files/couch-tv/couch-tv.sh").read_text() == tv_script(), "add-on staged with this user's paths")
    check('title = "Couch TV"' in (SHARE / "files/config/steam-games.toml").read_text(), "add-on shortcuts added to the shipped list")
    check((SHARE / "files/window-rules/htpc-window-rules.kwinrules").exists(), "window rules staged")
    pcsx2 = (SHARE / "files/emulator-settings/PCSX2.ini").read_text()
    check(f"Bios = {HOME}/Emulation/bios" in pcsx2 and "@HOME@" not in pcsx2, "emulator settings templated to this user")
    for name in ("rom-links.toml", "steam-games.toml"):
        check((CONFIG / name).read_bytes() == (SHARE / "files/config" / name).read_bytes(), f"{name} placed for editing")

    for key in (
        "l3r3-quit",
        "autologin",
        "usb-wake",
        "controller-wake",
        "window-rules",
        "rom-links",
        "steam-games",
        "emulator-settings",
        "phone-screen",
    ):
        check(not system_state(key), f"{key} stays off after install")
    check(system_state("rom-share"), "an existing fstab share mount shows the shared folder as on")
    check_share_guard("an existing fstab share")
    check(
        not flatpak_installed("fun.dragonfly.switchfin") and not flatpak_installed("org.DolphinEmu.dolphin-emu"),
        "no programs installed without asking",
    )
    check(STEAM_AUTOSTART.read_text() == MY_STEAM, "existing Steam autostart left alone")
    check(TV.is_symlink() and DEV_TV.read_text() == "# dev checkout\n", "existing symlink left alone")
    check(CEMU.read_text() == MY_CEMU and CEMU_APPIMAGE.exists(), "existing emulator settings and AppImages left alone")
    check(KWINRULES.read_text() == MY_KWIN, "existing KWin rules untouched")
    check(login_config_untouched(), "login config untouched")
    check(not Path(f"{PLASMA_LOGIN}{BAK}").exists(), "no login config backup until autologin is switched on")

    run("sudo", "systemctl", "stop", "polkit")
    out = run("sudo", "timeout", "3", "/usr/lib/polkit-1/polkitd")
    log = out.stdout + out.stderr
    check("Entering main event loop" in log and "Error" not in log, "polkit compiles the rule without errors")
    bad = run("sudo", "/usr/local/libexec/htpc-suite-helper", "enable", "../../etc/shadow")
    check(bad.returncode == 2, "helper rejects unknown components")


# A share mount that failed at boot must never leave its automount given up for good
def check_share_guard(what):
    name = share_unit()
    limit = run("systemctl", "show", "-p", "StartLimitIntervalUSec", f"{name}.mount").stdout.strip()
    check(limit == "StartLimitIntervalUSec=0", f"{what} has no start limit to give up on")
    check(unit_state("htpc-share-heal.timer") == "enabled", f"{what} gets the timer that reconnects it")
    # An unprivileged container can't run automount units at all, so there only the attempt to start one is checked
    works = run("systemctl", "is-active", f"{name}.automount").stdout.strip() == "active"
    run("sudo", "systemctl", "stop", f"{name}.automount")
    out = run("sudo", "/usr/local/libexec/htpc-suite-helper", "heal-share")
    state = run("systemctl", "is-active", f"{name}.automount").stdout.strip()
    # The timer and game launches run it as a service, where no pkexec or sudo says whose share it is
    service = run("systemctl", "show", "-p", "Environment", "htpc-share-heal.service").stdout
    check(f"PKEXEC_UID={os.getuid()}" in service, f"{what} reconnect service knows whose share it is ({service.strip()})")
    run("sudo", "systemctl", "start", "htpc-share-heal.service")
    log = run("sudo", "journalctl", "-u", "htpc-share-heal.service", "-n", "20", "--no-pager").stdout
    check("cannot tell which user" not in log and "no such user" not in log, f"{what} reconnect service finds the user's share")
    if not works:
        check(f"{name}.automount" in out.stderr, f"{what} is started again after its automount stopped (the container can't run automounts)")
        return
    check(
        out.returncode == 0 and "Reconnected" in out.stdout and state == "active",
        f"{what} comes back after its automount stopped ({out.returncode} {state} {out.stderr.strip()})",
    )
    out = run("sudo", "/usr/local/libexec/htpc-suite-helper", "heal-share")
    check(out.returncode == 0 and not out.stdout.strip(), f"{what} is left alone while it works")


def fake_share():
    files = [
        "3DS ROMs/Smash Bros 4.cci",
        "3DS ROMs/Wipeout 3.cci",
        "3DS ROMs/notes.txt",
        "NDS ROMs/Mario Kart/MARIOKARTDS_AMCP01_00.nds",
        "NDS ROMs/DSi_Bios/bios.nds",
        "N64 ROMs/Keep/Mario Kart 64 (U) [!].z64",
        "N64 ROMs/Full Set.z64",
        "Wii U ROMs/PIKMIN 3 [Game] [000500001012bd00]/title.tmd",
        "Wii U ROMs/PIKMIN 3 [Update] [0005000e1012bd00]/title.tmd",
        "Wii U ROMs/Super Mario Maker Media [Game] [000500001f600700]/title.tmd",
    ]
    for rel in files:
        write(FAKE_SHARE / rel, rel)


# The distribution's own login config is never changed: Plasma's is backed up and put back, LightDM's never touched
def login_config_untouched():
    if DROP_IN_LOGIN:
        return DISTRO_LOGIN.read_text().startswith("# distro default") and not DROPIN.exists()
    return PLASMA_LOGIN.read_text().startswith("# distro default")


def login_config_kept_aside():
    if DROP_IN_LOGIN:
        return DISTRO_LOGIN.read_text().startswith("# distro default") and DROPIN.exists()
    return Path(f"{PLASMA_LOGIN}{BAK}").read_text().startswith("# distro default")


# The container has no Tailscale, so a stand in service shows what the switch does to it
def check_tailscale():
    out = installer("--enable", "tailscale-startup", "--confirmed")
    check(out.returncode != 0 and "isn't installed" in out.stdout + out.stderr, "Tailscale at startup says when Tailscale isn't installed")
    unit = "[Service]\nExecStart=/usr/bin/sleep infinity\n[Install]\nWantedBy=multi-user.target\n"
    subprocess.run(["sudo", "tee", "/etc/systemd/system/tailscaled.service"], input=unit, text=True, stdout=subprocess.DEVNULL, check=True)
    run("sudo", "systemctl", "daemon-reload")
    name = "tailscaled.service"
    out = installer("--enable", "tailscale-startup", "--confirmed")
    check(out.returncode == 0 and unit_state(name) == "enabled" and unit_active(name), "Tailscale at startup turns its service on")
    out = installer("--disable", "tailscale-startup", "--confirmed")
    check(out.returncode == 0 and unit_state(name) == "disabled" and unit_active(name), "turning it off leaves the running Tailscale connected")
    check(installer("--enable", "tailscale-startup", "--confirmed").returncode == 0, "Tailscale at startup turns on again")


def phase_cli():
    start_api()
    out = run("bash", str(SRC / "install.sh"), "--list")
    print(out.stdout)
    check(
        out.returncode == 0 and re.search(r"off\s+dolphin", out.stdout) and re.search(r"off\s+retroarch", out.stdout),
        "installer lists every part with its state, and a RetroArch the owner installed isn't the suite's",
    )

    out = installer("--enable", "dolphin,melonds,retroarch,emulator-settings,phone-screen", "--sgdb-key", "testkey", "--confirmed")
    check(out.returncode == 0, "installer switches on parts by name")
    check(flatpak_installed("org.DolphinEmu.dolphin-emu"), "installer installs Dolphin")
    calls = (HOME / ".flatpak-calls").read_text()
    check(SUITE_FLATPAK_CONF.exists(), "the suite's own Flatpak installation is set up")
    check(
        "install --installation=htpc-suite -y --noninteractive flathub org.DolphinEmu.dolphin-emu" in calls,
        "Dolphin goes into the suite's installation",
    )
    check(access("org.DolphinEmu.dolphin-emu") == ["--filesystem=~/Emulation"], "Dolphin gets access to the Emulation folder")
    check(
        "install --installation=htpc-suite -y --noninteractive flathub org.libretro.RetroArch" in calls
        and not any(line.startswith(("override --user", "uninstall --user", "update --user")) for line in calls.splitlines()),
        "the RetroArch that was already installed is left alone next to the suite's own",
    )
    check(access("net.kuribo64.melonDS") == ["--filesystem=~/Emulation", "--nosocket=wayland", "--socket=x11"], "melonDS runs through XWayland")
    check(CEMU_PROFILE.read_text() == (SHARE / "files/emulator-settings/settings.xml").read_text(), "emulator settings placed in the suite's profile")
    check(CEMU.read_text() == MY_CEMU and not Path(f"{CEMU}{BAK}").exists(), "existing emulator settings left alone")
    check(not CEMU_APPIMAGE.exists() and Path(f"{CEMU_APPIMAGE}{BAK}").exists(), "EmuDeck AppImage moved aside so the flatpak runs")
    check(EMUDECK.read_text() == "emudeck=1\n", "EmuDeck settings left alone")
    check(COUCH.exists(), "couch fixes placed beside htpc-emu")
    check(os.access(HOME / ".local/bin/ds-phone-screen", os.X_OK), "phone bottom screen script placed")
    check(
        "ds-phone-screen.service" in run("systemctl", "--user", "list-unit-files", "ds-phone-screen.service").stdout,
        "phone share unit known to systemd",
    )
    conf = (SHARE / "sunshine/config/sunshine.conf").read_text()
    check("capture = kwin" in conf and "capture_cursor = disabled" in conf, "phone bottom screen writes the Sunshine settings")
    check(not (HOME / ".config/ds-bottom-screen/x11vnc.pass").exists(), "old VNC password taken away")
    key = CONFIG / "steamgriddb.key"
    check(key.read_text().strip() == "testkey" and oct(key.stat().st_mode & 0o777) == "0o600", "SteamGridDB key saved readable only by this user")

    out = installer("--disable", "emulator-settings", "--confirmed")
    check(
        out.returncode == 0 and not CEMU_PROFILE.exists() and CEMU.read_text() == MY_CEMU and CEMU_APPIMAGE.read_text() == "appimage",
        "switching emulator settings off deletes the profile and puts the AppImage back",
    )
    installer("--enable", "emulator-settings", "--confirmed")
    check(system_state("emulator-settings"), "emulator settings back on")

    check_tailscale()

    out = installer("--rom-share", "//fileserver/ROMs", stdin="tester\nsecret\n")
    check(out.returncode == 0, "installer sets up the shared folder from a share path")
    unit = Path("/etc/systemd/system") / share_unit()
    mount = Path(f"{unit}.mount").read_text()
    check("What=//fileserver/ROMs" in mount and f"Where={WHERE}" in mount, "mount unit points at the share")
    check(
        f"uid={os.getuid()}" in mount and "credentials=/etc/htpc-suite/rom-share.cred" in mount,
        "mount is owned by this user and keeps the login apart",
    )
    cred = run("sudo", "stat", "-c", "%U %a", "/etc/htpc-suite/rom-share.cred").stdout.split()
    check(cred == ["root", "600"], "share login is only readable by root")
    check("password=secret" in run("sudo", "cat", "/etc/htpc-suite/rom-share.cred").stdout, "share login saved")
    check("secret" not in mount, "password stays out of the mount unit")
    check(unit_state(f"{share_unit()}.automount") == "enabled", "share mounts on use")
    check_share_guard("the suite's share")
    fstab = Path("/etc/fstab").read_text()
    check(f"#htpc-suite# {FSTAB_LINE}" in fstab, "the old fstab mount is set aside")
    out = installer("--disable", "rom-share", "--confirmed")
    check(out.returncode == 0 and not Path(f"{unit}.mount").exists(), "switching the shared folder off removes its units")
    check(run("sudo", "test", "-e", "/etc/htpc-suite/rom-share.cred").returncode != 0, "switching it off removes the login")
    check(not system_state("rom-share"), "shared folder shows off")
    check(unit_state("htpc-share-heal.timer") not in ("enabled", "static"), "switching it off removes the reconnect timer")

    fake_share()
    conf = CONFIG / "rom-links.toml"
    conf.write_text(conf.read_text().replace('share = "~/Emulation/roms-share"', f'share = "{FAKE_SHARE}"'))
    out = installer("--enable", "rom-links", "--confirmed")
    check(out.returncode == 0 and system_state("rom-links"), "ROM link timer switched on")
    run("systemctl", "--user", "start", "rom-links.service")
    n3ds = ROMS / "n3ds/Super Smash Bros. for Nintendo 3DS.cci"
    check(wait_for(lambda: n3ds.is_symlink()), "renamed 3DS game linked")
    check(os.readlink(n3ds) == str(FAKE_SHARE / "3DS ROMs/Smash Bros 4.cci"), "link points into the share")
    check((ROMS / "nds/Mario Kart DS.nds").is_symlink(), "DS game in its own folder linked by its rename")
    check(not any((ROMS / "nds").glob("bios*")), "DSi BIOS folder left out")
    check((ROMS / "n64/Mario Kart 64 (U) [!].z64").is_symlink() and not (ROMS / "n64/Full Set.z64").exists(), "only the curated N64 folder is linked")
    check((ROMS / "wiiu/roms/Pikmin 3").is_symlink(), "Wii U game folder linked")
    check(len(list((ROMS / "wiiu/roms").iterdir())) == 1, "Wii U updates and data titles left out")
    check(not (ROMS / "n3ds/notes.txt").exists(), "files that are not games left out")
    (FAKE_SHARE / "N64 ROMs/Keep/Mario Kart 64 (U) [!].z64").unlink()
    run("systemctl", "--user", "start", "rom-links.service")
    gone = ROMS / "n64/Mario Kart 64 (U) [!].z64"
    removals = SHARE / "rom-links-removals.json"
    check(wait_for(lambda: removals.exists() and "Mario Kart 64" in removals.read_text()), "a game gone from the share waits for review")
    check(os.path.lexists(gone), "a scan keeps the link of a game gone from the share")
    check(run(str(HOME / ".local/bin/htpc-rom-links"), "--dead", str(gone)).returncode == 0, "starting that game can tell it is really gone")
    check(
        run(str(HOME / ".local/bin/htpc-rom-links"), "--remove", str(gone)).returncode == 0 and not os.path.lexists(gone),
        "a confirmed removal takes the link away",
    )
    check(any((SHARE / "removed-game-links").glob("*/game.json")), "a removed link leaves a backup of the game's details")
    check(HAND_ROM.read_text() == "rom", "hand made ROM files left alone")

    subprocess.run(["setsid", "-f", "steam"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    check(wait_for(lambda: run("pgrep", "-x", "steam").returncode == 0), "fake Steam running")
    out = installer("--enable", "steam-games", "--confirmed")
    check(out.returncode == 0, "Steam game shortcuts switched on")
    calls = Path("/tmp/steam-calls").read_text()
    check("-shutdown" in calls and "-silent -bigpicture" in calls, "Steam closed for the write and started again in Big Picture")
    found = shortcuts()
    check(found[MY_GAME]["appname"] == "My Game", "a shortcut the suite does not manage is kept")
    check(
        found[SUITE_WIPEOUT]["appname"] == "Wipeout 3 (Nintendo 3DS)"
        and found[SUITE_WIPEOUT]["exe"] == f'"{HOME}/.local/bin/htpc-emu"'
        and found[SUITE_WIPEOUT]["LaunchOptions"] == f'org.azahar_emu.Azahar "{ROMS}/n3ds/Wipeout 3.cci"',
        "a game gets the suite's own shortcut, named after its collection too since one of the owner's has its name",
    )
    check(found[WIPEOUT]["exe"] == OLD_WIPEOUT_EXE, "a shortcut for the same game that was already there is left alone")
    check(found[SMASH]["appname"] == "Super Smash Bros. for Nintendo 3DS", "a linked game gets its pinned title")
    check(found[SMASH]["tags"] == {"0": "Nintendo 3DS - Azahar (Standalone)"}, "new shortcut sorted into its system")
    check(not any("Mario Kart 64" in s["exe"] for s in found.values()), "no shortcut for a game that is not linked")
    check(
        re.search(r'title = "Super Smash Bros. for Nintendo 3DS"[^\[]*sgdb = 999', (CONFIG / "steam-games.toml").read_text()),
        "an unpinned game gets its SteamGridDB match written to the manifest",
    )
    check((GRID / f"{WIPEOUT}p.png").read_text() == "OLD", "art already in Steam is kept")
    check((GRID / f"{SUITE_WIPEOUT}_hero.jpg").read_text() == "file art-51971.jpg", "pinned art downloaded")
    check((GRID / f"{SMASH}p.png").read_text() == "file art-9991.png", "matched game gets top art")
    check(found[SMASH]["icon"].endswith(f"{SMASH}_icon.png"), "shortcut icon points at its art")
    out = installer("--disable", "steam-games", "--confirmed")
    found = shortcuts()
    check(out.returncode == 0 and SMASH not in found and SUITE_WIPEOUT not in found, "switching shortcuts off removes the ones it added")
    check(
        found[WIPEOUT]["exe"] == OLD_WIPEOUT_EXE and found[MY_GAME]["appname"] == "My Game", "switching shortcuts off keeps the ones that were there"
    )
    check(
        not (GRID / f"{SMASH}p.png").exists() and (GRID / f"{WIPEOUT}p.png").read_text() == "OLD",
        "switching shortcuts off removes its art and keeps the old art",
    )
    out = installer("--enable", "steam-games", "--confirmed")
    check(out.returncode == 0 and system_state("steam-games"), "Steam game shortcuts back on")

    listed = run(str(HOME / ".local/bin/htpc-game-list"), "scan")
    check(listed.returncode == 0, "the shared game list is written")
    shared = json.loads((FAKE_SHARE / "HTPC Suite/games.json").read_text())["games"]
    check({"Wipeout 3", "Mario Kart DS", "Pikmin 3"} <= {g["title"] for g in shared.values() if g["active"]}, "it lists the games on the share")
    check(run(str(HOME / ".local/bin/htpc-game-list"), "scan").returncode == 0, "a second scan works")
    again = json.loads((FAKE_SHARE / "HTPC Suite/games.json").read_text())["games"]
    changed = {k: (shared.get(k), again.get(k)) for k in {*shared, *again} if shared.get(k) != again.get(k)}
    check(not changed, f"a second scan changes no game{changed or ''}")
    games = str(HOME / ".local/bin/htpc-steam-games")
    check(run(str(HOME / ".local/bin/htpc-rom-links")).returncode == 0, "the links follow the shared list")
    entries = vdf.loads((STEAM_USER / "shortcuts.vdf").read_bytes())
    kept = {k: s for k, s in entries["shortcuts"].items() if s["appid"] & 0xFFFFFFFF != SMASH}
    (STEAM_USER / "shortcuts.vdf").write_bytes(vdf.dumps({"shortcuts": kept}))
    check("Super Smash Bros. for Nintendo 3DS" in run(games, "deleted").stdout, "a game deleted in Steam is noticed")
    run(games, "leave-out")
    run(games, "apply")
    check(SMASH not in shortcuts() and not run(games, "deleted").stdout.strip(), "a left out game stays out and isn't asked about again")
    out = run(games, "add", "Super Smash Bros. for Nintendo 3DS")
    check(out.returncode == 0 and SMASH in shortcuts(), "a left out game can be added again")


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
    for key in ("l3r3-quit", "autologin", "usb-wake"):
        tray.trigger(NAMES[key])
        check(wait_for(lambda: system_state(key), 30), f"tray menu turns {key} on")
        check(wait_for(lambda: tray.checked(NAMES[key])), f"tray menu shows {key} on")
        check(wait_for(lambda: tray.ready(NAMES[key]), 30), f"tray menu finishes turning {key} on")
    check(login_config_kept_aside(), "switching autologin on keeps the distribution's login config")
    check(wait_for(lambda: unit_active("l3r3-quit.service", user=True)), "l3r3-quit started")
    for key in ("usb-wake",):
        tray.trigger(NAMES[key])
        check(wait_for(lambda: not system_state(key), 30), f"tray menu turns {key} back off")

    drive_window()

    tray.click()
    check(wait_for(window_visible), "window reopens from the tray")
    for key, want in EXPECTED.items():
        check(wait_for(lambda: tray.checked(NAMES[key]) == want), f"running app reflects {key} after refresh")
    tray.trigger("Close HTPC Suite")
    check(wait_for(lambda: proc.poll() is not None), "quit from the tray menu exits")


def drive_window():
    from PySide6.QtWidgets import QApplication

    sys.path.insert(0, str(SHARE))
    import suite_gui

    app = QApplication.instance() or QApplication([])
    win = suite_gui.Window(tray_available=False)
    win.show()

    # The window reads part states on a thread, so a click before that lands would flip the wrong way
    def settle():
        end = time.time() + 30
        while (win.busy or win.probing) and time.time() < end:
            app.processEvents()
            time.sleep(0.05)
        app.processEvents()

    def click(key, want):
        win.rows[key].box.click()
        settle()
        check(system_state(key) == want, f"window checkbox turns {key} {onoff(want)}")
        check(win.rows[key].box.isChecked() == want, f"checkbox shows {key} {onoff(want)}")

    settle()
    click("steam-autostart", False)
    check(Path(f"{STEAM_AUTOSTART}{BAK}").read_text() == MY_STEAM, "switching off keeps the existing Steam entry as a backup")
    click("steam-autostart", True)
    check("bigpicture" in STEAM_AUTOSTART.read_text(), "switching on installs the suite Steam entry")
    click("steam-autostart", False)

    click("couch-tv", False)
    check(Path(f"{TV}{BAK}").is_symlink(), "add-on symlink kept as a backup")
    click("couch-tv", True)
    check(not TV.is_symlink() and TV.read_text() == tv_script(), "add-on script installed")
    check(os.access(TV, os.X_OK), "add-on script executable")
    check(DEV_TV.read_text() == "# dev checkout\n", "the symlinked dev checkout was never written through")
    check(
        flatpak_installed("org.example.Browser") and flatpak_installed("org.example.Mapper"),
        "switching the add-on's part on installs the programs it needs",
    )

    click("window-rules", True)
    check(
        kwin_rules()[:6] == ["melonds-bottom-screen", "azahar-bottom-screen", "azahar-tv", "melonds-fullscreen", "cemu-gamepad-screen", "cemu-tv"]
        and kwin_rules()[-1] == "mine",
        "window rules merged ahead of an existing rule",
    )
    click("window-rules", False)
    check(kwin_rules() == ["mine"] and "Description=Mine" in KWINRULES.read_text(), "switching window rules off keeps the existing rule")
    click("window-rules", True)

    for key in ("controller-wake",):
        click(key, True)
        click(key, False)
        click(key, True)
    click("autologin", False)
    check(login_config_untouched(), "turning autologin off restores the original login config")
    click("autologin", True)

    asked = []
    suite_gui.ask_params = lambda parent, c: None
    win.rows["rom-share"].box.click()
    settle()
    check(not system_state("rom-share") and not win.rows["rom-share"].box.isChecked(), "cancelling the share details leaves the shared folder off")
    suite_gui.ask_params = lambda parent, c: (
        asked.append(c.key) or {"server": "fileserver", "share": "ROMs", "username": "tester", "password": "secret"}
    )
    click("rom-share", True)
    check(asked == ["rom-share"], "window asks for the share details")

    where = win.rows["phone-screen"].where
    check(
        system_state("phone-screen") and where.isVisibleTo(win) and "Moonlight" in where.text(),
        "phone bottom screen row shows where Moonlight finds the PC",
    )

    # Sync all saves runs a full sync, says how it went and opens the chooser when saves conflict
    import save_sync

    fake = HOME / "fake-save-sync.py"
    write(fake, 'print(\'{"pulled": ["melonds/a.sav"], "pushed": [], "conflicts": ["melonds/b.sav"], "errors": [], "offline": false}\')\n')
    conflict = {"melonds/b.sav": {"here_time": 1, "shared_time": 2}}
    chosen = []
    saved = (suite_gui.SAVE_SYNC, save_sync.playing, save_sync.emulator_running, save_sync.status)
    suite_gui.SAVE_SYNC = str(fake)
    save_sync.playing = lambda: False
    save_sync.emulator_running = lambda *a: False
    save_sync.status = lambda: {"on": True, "account": "1", "account_name": "", "pending": False, "last_sync": None, "conflicts": conflict}
    win.choose_saves = lambda: chosen.append(True)
    win.rows["save-sync"].sync_now.click()
    settle()
    check(
        "1 brought in" in win.status.text() and chosen and win.rows["save-sync"].sync_now.isEnabled(),
        "Sync all saves reports the sync and opens the save chooser for conflicts",
    )
    del win.choose_saves

    # Turning save sync on starts the first sync by itself, and a game waiting for its saves has them fetched
    ran = HOME / "save-sync-ran"
    write(fake, f"import sys\nopen({str(ran)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n")
    was_on, state = save_sync.ON.exists(), {"conflicts": {}, "first_done": False}
    save_sync.status = lambda: state
    save_sync.ON.parent.mkdir(parents=True, exist_ok=True)
    save_sync.ON.touch()
    win.saves_on = None
    win.check_game()
    settle()
    check(ran.exists() and ran.read_text() == "background\n", "turning save sync on starts the first sync")
    win.check_game()
    settle()
    soon = ran.read_text()
    win.saves_tried -= 61
    win.check_game()
    settle()
    check(soon == "background\n" and ran.read_text() == "background\n" * 2, "a first sync that isn't done tries again after a minute")
    state["first_done"] = True
    save_sync.write_json(save_sync.FETCH_REQUEST, {"only": ["melonds"], "name": "Kart"})
    win.check_game()
    settle()
    check(
        ran.read_text().endswith("fetch melonds Kart\n") and not save_sync.FETCH_REQUEST.exists(), "the tray app fetches the saves a game waits for"
    )
    banner = suite_gui.Banner({"title": "Saves", "detail": "Not here yet", "steps": [], "play_anyway": True})
    banner.findChild(suite_gui.QPushButton, "play-anyway").click()
    check(save_sync.play_anyway(), "Play anyway on the message lets the next start through")
    save_sync.PLAY_ANYWAY.unlink(missing_ok=True)
    if not was_on:
        save_sync.ON.unlink()
    suite_gui.SAVE_SYNC, save_sync.playing, save_sync.emulator_running, save_sync.status = saved

    row = win.rows["switchfin"]
    check(row.button.text() == "Install" and row.button.isEnabled() and not row.trash.isVisibleTo(win), "Switchfin offers an install button")
    row.button.click()
    settle()
    check(flatpak_installed("fun.dragonfly.switchfin"), "install button installs Switchfin")
    check(
        "install --installation=htpc-suite -y --noninteractive flathub fun.dragonfly.switchfin" in (HOME / ".flatpak-calls").read_text(),
        "Switchfin installs into the suite's own installation",
    )
    check(row.button.text() == "Installed" and not row.button.isEnabled(), "install button greys out once installed")
    check(row.trash.isVisibleTo(win), "trash icon appears once installed")
    check(win.rows["dolphin"].button.text() == "Installed", "programs installed from the installer show as installed")
    suite_gui.confirm = lambda *a, **k: False
    row.trash.click()
    settle()
    check(flatpak_installed("fun.dragonfly.switchfin"), "declining the confirm keeps Switchfin")
    suite_gui.confirm = lambda *a, **k: True
    row.trash.click()
    settle()
    check(not flatpak_installed("fun.dragonfly.switchfin"), "trash icon uninstalls Switchfin")
    check(row.button.text() == "Install" and row.button.isEnabled() and not row.trash.isVisibleTo(win), "install button comes back after uninstall")
    row.button.click()
    settle()
    check(flatpak_installed("fun.dragonfly.switchfin"), "Switchfin installed again")

    # Switchfin's installs went through the root helper, and the elevator they started would answer without asking
    run("sudo", "pkill", "-f", "/usr/local/share/htpc-suite/elevator.py")
    check(wait_for(lambda: not elevator_answers()), "the elevator from earlier steps has stopped")
    DENY.touch()
    # Without the password window the suite asks through pkexec, whose stub refuses while DENY is there
    askpass = HOME / ".local/bin/htpc-suite-askpass"
    askpass.rename(f"{askpass}.off")
    win.rows["usb-wake"].box.click()
    settle()
    Path(f"{askpass}.off").rename(askpass)
    check(not system_state("usb-wake") and not win.rows["usb-wake"].box.isChecked(), "failed elevation leaves usb-wake off")
    check("Couldn't change" in win.status.text(), "failed elevation is reported in the window")
    DENY.unlink()
    win.quitting = True
    win.close()
    for key, want in EXPECTED.items():
        check(system_state(key) == want, f"{key} is {onoff(want)} before reboot")


def phase_after_reboot():
    for key, want in EXPECTED.items():
        check(system_state(key) == want, f"{key} still {onoff(want)} after reboot")
    check(flatpak_installed("fun.dragonfly.switchfin") and flatpak_installed("org.DolphinEmu.dolphin-emu"), "programs still installed after reboot")
    check(not unit_active("usb-wake.service"), "usb-wake did not run at boot")
    check(unit_active("tailscaled.service"), "Tailscale started with the PC")
    check(unit_state("rom-links.timer", user=True) == "enabled" and unit_active("rom-links.timer", user=True), "ROM link timer running after reboot")

    start_display()
    proc, tray = start_app("--hidden")
    for key, want in EXPECTED.items():
        check(wait_for(lambda: tray.checked(NAMES[key]) == want), f"app shows {key} {onoff(want)} after reboot")
    phase_update(proc)


def main_pid(unit):
    return run("systemctl", "--user", "show", "-p", "MainPID", "--value", unit).stdout.strip()


def phase_update(old_app):
    app_py = SHARE / "htpc_suite.py"
    quit_py = HOME / ".local/bin/l3r3-quit.py"
    tampered = [app_py, quit_py, TV]
    for path in tampered:
        path.write_text(path.read_text() + "\n# stale\n")
    CEMU_PROFILE.write_text(CEMU_PROFILE.read_text() + "<!-- changed in Cemu -->\n")
    run("systemctl", "--user", "start", "l3r3-quit.service")
    old_pid = main_pid("l3r3-quit.service")
    check(old_pid != "0", "l3r3-quit running before the update")
    SNI_LOG.write_text("")

    out = installer()
    check(out.returncode == 0, "rerunning the installer exits cleanly")
    check("Updating the htpc suite" in out.stdout, "rerun is treated as an update")
    check(app_py.read_bytes() == (SUITE_SRC / "htpc_suite.py").read_bytes(), "update refreshes the tray app")
    check(quit_py.read_bytes() == (SRC / "bin/l3r3-quit.py").read_bytes(), "update refreshes l3r3-quit")
    check(TV.read_text() == tv_script(), "update refreshes the switched on add-on")
    check("changed in Cemu" in CEMU_PROFILE.read_text(), "update keeps changes made inside an emulator")
    check(f'share = "{FAKE_SHARE}"' in (CONFIG / "rom-links.toml").read_text(), "update keeps an edited ROM link config")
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
        check(wait_for(lambda: tray.checked(NAMES[key]) == want), f"updated app shows {key} {onoff(want)}")
    tray.trigger("Close HTPC Suite")


def phase_update_safety():
    # A bundle the suite's Azahar key didn't sign never reaches flatpak as root
    fake = Path("/tmp/not-azahar.flatpak")
    fake.write_text("not the release")
    sig = Path("/tmp/not-azahar.flatpak.sig")
    sig.write_text("not a signature")
    out = run("sudo", "/usr/local/libexec/htpc-suite-helper", "flatpak-bundle", str(fake), str(sig))
    check(out.returncode != 0 and "signed" in out.stderr, "the root helper refuses a bundle the suite's key didn't sign")

    # A real update whose installer fails goes back to the commit before it and runs the old installer again
    root = Path("/tmp/rollback")
    repo = root / "htpc"
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir()
    shutil.copytree("/src", repo)
    git = lambda *a: run("git", "-C", str(repo), "-c", "user.email=t@example.invalid", "-c", "user.name=t", *a)
    git("init", "-q", "-b", "main")
    git("add", "-A")
    git("commit", "-qm", "good")
    good = git("rev-parse", "HEAD").stdout.strip()
    script = repo / "linux/install.sh"
    script.write_text(script.read_text().replace("set -euo pipefail", "set -euo pipefail\nexit 7", 1))
    git("commit", "-qam", "bad")
    bad = git("rev-parse", "HEAD").stdout.strip()
    plan = Path("/tmp/rollback-plan.json")
    result, skip, log = Path("/tmp/rollback-result"), Path("/tmp/rollback-skip.json"), Path("/tmp/rollback.log")
    plan.write_text(
        json.dumps(
            {
                "repos": [{"repo": str(repo), "branch": "main", "from": good, "to": bad}],
                "command": ["bash", str(script), "--from-tray"],
                "health": [str(BIN), "--list"],
                "log": str(log),
                "result": str(result),
                "skip": str(skip),
            }
        )
    )
    out = run(sys.executable, str(SHARE / "update_guard.py"), str(plan))
    check(out.returncode == 1 and git("rev-parse", "HEAD").stdout.strip() == good, "a failed update moves the checkout back")
    check("went back to the previous version" in result.read_text(), "a failed update says it went back")
    check(json.loads(skip.read_text()) == {str(repo): bad}, "the version that failed isn't offered again")
    check(run(str(BIN), "--list").returncode == 0, "the suite still runs after going back")
    check(installer().returncode == 0, "the normal install is put back after the test")


def phase_uninstall():
    out = run("bash", str(SRC / "install.sh"), "--uninstall")
    print(out.stdout + out.stderr)
    check(out.returncode == 0, "uninstall exits cleanly")
    check(not BIN.exists() and not SHARE.exists(), "launcher and staged files removed")
    check(not (HOME / ".local/bin/htpc-rom-links").exists() and not (HOME / ".local/bin/htpc-steam-games").exists(), "suite commands removed")
    check(not (HOME / ".config/autostart/htpc-suite.desktop").exists(), "tray autostart removed")
    check(not Path("/usr/local/libexec/htpc-suite-helper").exists(), "helper removed")
    check(run("sudo", "test", "-e", "/etc/polkit-1/rules.d/49-htpc-suite.rules").returncode != 0, "polkit rule removed")
    check(not Path("/etc/systemd/system/usb-wake.service").exists(), "system units removed")
    check(unit_state("tailscaled.service") == "disabled", "a Tailscale startup the suite turned on is off again")
    check(not Path("/etc/udev/rules.d/99-controller-wakeup.rules").exists(), "udev rules removed")
    check(login_config_untouched(), "original login config restored")
    check(not Path(f"{PLASMA_LOGIN}{BAK}").exists(), "login config backup cleaned up")
    check(unit_state("l3r3-quit.service", user=True) not in ("enabled", "static"), "l3r3-quit unit gone")
    check(unit_state("rom-links.timer", user=True) not in ("enabled", "static", "disabled"), "ROM link timer gone")
    check(STEAM_AUTOSTART.read_text() == MY_STEAM, "existing Steam entry restored")
    check(TV.is_symlink() and TV.resolve() == DEV_TV, "add-on symlink to the dev checkout restored")
    check(DEV_TV.read_text() == "# dev checkout\n", "dev checkout untouched")
    check(kwin_rules() == ["mine"] and not Path(f"{KWINRULES}{BAK}").exists(), "window rules taken out and the existing rule kept")
    check(
        not flatpak_installed("fun.dragonfly.switchfin") and not flatpak_installed("org.DolphinEmu.dolphin-emu"),
        "programs the suite installed are removed",
    )
    check(flatpak_installed("org.libretro.RetroArch"), "a program that was already installed is kept")
    check(not SUITE_FLATPAK_CONF.exists() and not Path("/var/lib/htpc-suite/flatpak").exists(), "the suite's own Flatpak installation is removed")
    check(CEMU.read_text() == MY_CEMU and CEMU_APPIMAGE.read_text() == "appimage", "emulator settings and AppImages put back")
    check(EMUDECK.read_text() == "emudeck=1\n" and not COUCH.exists(), "EmuDeck settings untouched and couch fixes removed")
    check(not (HOME / ".local/bin/ds-bottom-screen").exists(), "phone bottom screen scripts removed")
    fstab = Path("/etc/fstab").read_text()
    check(FSTAB_LINE in fstab and "#htpc-suite#" not in fstab, "the old fstab share mount is back")
    check(not list(Path("/etc/systemd/system").glob(f"{share_unit()}.*")), "share mount units removed")
    check(run("sudo", "test", "-e", "/etc/htpc-suite/rom-share.cred").returncode != 0, "share login removed")
    found = shortcuts()
    check(set(found) == {MY_GAME, WIPEOUT} and found[WIPEOUT]["exe"] == OLD_WIPEOUT_EXE, "Steam shortcuts back how they were")
    check((GRID / f"{WIPEOUT}p.png").read_text() == "OLD" and not (GRID / f"{SUITE_WIPEOUT}_hero.jpg").exists(), "Steam art back how it was")
    check((CONFIG / "rom-links.toml").exists(), "an edited ROM link config is kept")
    check((ROMS / "n3ds/Super Smash Bros. for Nintendo 3DS.cci").is_symlink(), "the linked library is left in place")
    check(HAND_ROM.read_text() == "rom", "hand made ROM files untouched")


phase = {
    "install": phase_install,
    "cli": phase_cli,
    "gui": phase_gui,
    "after-reboot": phase_after_reboot,
    "update-safety": phase_update_safety,
    "uninstall": phase_uninstall,
}[sys.argv[1]]
phase()
print(f"{sys.argv[1]}: {passed} checks passed", flush=True)
