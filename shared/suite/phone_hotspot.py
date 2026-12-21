# The phone hotspot: the PC's own WiFi network for Moonlight HTPC while a dual screen game runs. Streaming through the
# home router made the video stall whenever the phone was touched, since the router queued the video behind the phone's
# touch upload; straight from the PC it stayed smooth (TODO.md, tested 2026-12-15). Moonlight HTPC joins it by itself
# when the PC is tapped, with the name and password the pairing QR code handed over.
#
# On Linux it is an access point that a wpa_supplicant of its own runs beside the home connection, started through the
# helper's htpc-phone-hotspot.service, which the user may start without a password. On Windows it is the Mobile
# hotspot, whose own name, password and state are put back afterwards.
import json
import os
import re
import secrets
import socket
import subprocess
import time
from pathlib import Path

import suite_core as core

SETTINGS = core.PHONE_SETTINGS / "hotspot.json"
OFF = core.PHONE_SETTINGS / "hotspot-off"
# The owner's own Mobile hotspot settings while the suite has it (Windows)
BEFORE = core.PHONE_SETTINGS / "hotspot.json.before"
# The NetworkManager connection older versions made, removed when the hotspot is turned off
CONNECTION = "htpc-phone-hotspot"
UNIT = "htpc-phone-hotspot.service"
# The helper's switch for the hotspot and where its root side leaves the last error (Linux)
HELPER_ON = Path("/usr/local/share/htpc-suite/phone-hotspot-on")
ERROR = Path("/run/sunshine-hotspot/error")
# Where the phone finds the PC on the hotspot: NetworkManager's shared network and Windows' Mobile hotspot always use these
ADDRESS = "192.168.137.1" if core.WINDOWS else "10.42.0.1"
# A download status older than this is from a cache that stopped, so it holds nothing up
STATUS_FRESH = 30


def wanted():
    return not OFF.exists() and not core.PHONE_OFF.exists()


# The hotspot's name and password, made once per PC and kept, so a pairing QR code can hand them over before it is up
def details():
    try:
        saved = json.loads(SETTINGS.read_text(encoding="utf-8"))
        if 1 <= len(saved["ssid"]) <= 32 and 8 <= len(saved["password"]) <= 63:
            return saved
    except (OSError, ValueError, KeyError, TypeError):
        pass
    name = re.sub(r"[^0-9A-Za-z]", "", socket.gethostname()) or "PC"
    saved = {"ssid": f"HTPC {name}"[:32], "password": secrets.token_urlsafe(12)}
    core.PHONE_SETTINGS.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS.with_suffix(".new")
    tmp.write_text(json.dumps(saved), encoding="utf-8")
    if not core.WINDOWS:
        os.chmod(tmp, 0o600)
    tmp.replace(SETTINGS)
    return saved


# The firewall rule the Windows helper adds, without which the phone joins the network and gets no answer from Sunshine
FIREWALL_RULE = "htpc-suite-phone-hotspot"
FIREWALL_RULES = r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules"


def firewall_open():
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, FIREWALL_RULES) as key:
            return "|Active=TRUE|" in winreg.QueryValueEx(key, FIREWALL_RULE)[0]
    except OSError:
        return False


def ready():
    return firewall_open() if core.WINDOWS else HELPER_ON.exists()


# Whether the streaming cache is still copying a game. The hotspot shares the radio with the home connection, so it
# waits for the copy (the owner's call): nobody needs to join before the game is on the PC
def downloading():
    import rom_stream

    try:
        status = json.loads(rom_stream.STATUS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if time.time() - float(status.get("time") or 0) > STATUS_FRESH:
        return False
    # A finished copy stays listed while its game is open
    return any(g.get("copying") and g.get("percent", 0) < 100 for g in status.get("games") or [])


def nmcli(*args, timeout=30):
    return subprocess.run(["nmcli", *args], capture_output=True, text=True, timeout=timeout)


def systemctl(action):
    return subprocess.run(["systemctl", action, UNIT], capture_output=True, text=True, timeout=90)


def start():
    if core.WINDOWS:
        return _windows_start()
    if not ready():
        return "the hotspot isn't set up on this PC (turn Use a WiFi network for the phone off and on again)"
    details()
    started = systemctl("start")
    if started.returncode != 0:
        try:
            reason = ERROR.read_text(encoding="utf-8").strip()
        except OSError:
            reason = (started.stderr or started.stdout).strip()
        return f"couldn't start the hotspot: {reason}"
    return None


def stop():
    if core.WINDOWS:
        return _windows_stop()
    systemctl("stop")
    return None


# Turning the hotspot off leaves nothing behind
def remove():
    if core.WINDOWS:
        _windows_stop()
    else:
        try:
            systemctl("stop")
            nmcli("connection", "delete", CONNECTION)
        except (OSError, subprocess.SubprocessError):
            pass


# Waits for a running copy to finish, then starts the hotspot, until stop_event is set. Returns what went wrong, if anything
def run_for_game(stop_event, note=print):
    if not wanted():
        return
    if not ready():
        note("ISSUE: the phone's WiFi network isn't set up on this PC, so turn on Use a WiFi network for the phone")
        return
    waited = False
    while downloading():
        if not waited:
            note("the hotspot waits for the game's download to finish")
            waited = True
        if stop_event.wait(3):
            return
    problem = start()
    if problem:
        note(problem)
        return
    note(f"hotspot {details()['ssid']} is up, the phone finds this PC at {ADDRESS}")
    stop_event.wait()
    stop()
    note("hotspot stopped with the game")


# Windows: the Mobile hotspot through sunshine-htpc's own script, which keeps the owner's settings beside the file
WINDOWS_SCRIPT = core.SUNSHINE / "app/scripts/sunshine-hotspot.ps1"
OLD_BEFORE = core.PHONE_SETTINGS / "hotspot-before.json"


def _windows(action):
    if not WINDOWS_SCRIPT.exists():
        return "this Sunshine build has no hotspot script, so update the suite"
    # Older versions kept the owner's settings in the same form under another name
    if OLD_BEFORE.exists() and not BEFORE.exists():
        OLD_BEFORE.replace(BEFORE)
    command = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(WINDOWS_SCRIPT), action, str(SETTINGS)]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=90, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as e:
        return str(e)
    if done.returncode != 0:
        last = (done.stderr or done.stdout).strip().splitlines()
        return f"couldn't {action} the Mobile hotspot: {last[-1] if last else f'exit {done.returncode}'}"
    return None


def _windows_start():
    details()
    return _windows("start")


def _windows_stop():
    return _windows("stop")
