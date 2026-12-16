# The phone hotspot: the PC's own WiFi network for Moonlight HTPC while a dual screen game runs. Streaming through the
# home router made the video stall whenever the phone was touched, since the router queued the video behind the phone's
# touch upload; straight from the PC it stayed smooth (TODO.md, tested 2026-12-15). Moonlight HTPC joins it by itself
# when the PC is tapped, with the name and password the pairing QR code handed over.
#
# On Linux the hotspot runs on a second WiFi interface beside the home connection (htpcap0, made by the helper's udev
# rule, since adding an interface needs root) as a NetworkManager connection the user may start without a password. On
# Windows it is the Mobile hotspot, whose own name, password and state are put back afterwards.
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
BEFORE = core.PHONE_SETTINGS / "hotspot-before.json"
CONNECTION = "htpc-phone-hotspot"
# The firewall zone the helper installs: DHCP, DNS and Sunshine's streaming ports, nothing else
ZONE = "htpc-phone"
INTERFACE_PREFIX = "htpcap"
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


# The second WiFi interface the helper's udev rule makes, or None before the hotspot was set up (Linux)
def ap_interface():
    found = sorted(p.name for p in Path("/sys/class/net").glob(f"{INTERFACE_PREFIX}*"))
    return found[0] if found else None


def ready():
    return core.WINDOWS or ap_interface() is not None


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
    return any(g.get("copying") for g in status.get("games") or [])


# The home connection's channel, so the hotspot shares it: this card runs a hotspot beside a connection only on one
# channel (iw list: managed plus AP, #channels <= 1). With no connection, 2.4 GHz channel 6, which every card may send on
def home_channel():
    try:
        out = subprocess.run(["iw", "dev"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        out = ""
    name = kind = None
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("Interface "):
            name, kind = line.split()[1], None
        elif line.startswith("type "):
            kind = line.split()[1]
        elif line.startswith("channel ") and kind == "managed" and name and not name.startswith(INTERFACE_PREFIX):
            m = re.match(r"channel (\d+) \((\d+) MHz\)", line)
            if m:
                channel, freq = int(m[1]), int(m[2])
                return ("a" if freq > 4900 else "bg"), channel
    return "bg", 6


def nmcli(*args, timeout=30):
    return subprocess.run(["nmcli", *args], capture_output=True, text=True, timeout=timeout)


def start():
    if core.WINDOWS:
        return _windows_start()
    iface = ap_interface()
    if not iface:
        return "the hotspot isn't set up on this PC (turn Use a WiFi network for the phone off and on again)"
    band, channel = home_channel()
    d = details()
    # Made again each time, so a changed channel, name or password always applies
    nmcli("connection", "delete", CONNECTION)
    added = nmcli(
        "connection", "add", "type", "wifi", "ifname", iface, "con-name", CONNECTION, "autoconnect", "no",
        "ssid", d["ssid"], "mode", "ap", "802-11-wireless.band", band, "802-11-wireless.channel", str(channel),
        "ipv4.method", "shared", "ipv6.method", "disabled", "connection.zone", ZONE,
        "wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk", d["password"],
    )  # fmt: skip
    if added.returncode != 0:
        return f"couldn't make the hotspot: {(added.stderr or added.stdout).strip()}"
    up = nmcli("connection", "up", CONNECTION, timeout=60)
    if up.returncode != 0:
        return f"couldn't start the hotspot: {(up.stderr or up.stdout).strip()}"
    return None


def stop():
    if core.WINDOWS:
        return _windows_stop()
    nmcli("connection", "down", CONNECTION)
    return None


# Turning the hotspot off leaves nothing behind
def remove():
    if core.WINDOWS:
        _windows_stop()
    else:
        try:
            nmcli("connection", "delete", CONNECTION)
        except (OSError, subprocess.SubprocessError):
            pass


# Waits for a running copy to finish, then starts the hotspot, until stop_event is set. Returns what went wrong, if anything
def run_for_game(stop_event, note=print):
    if not wanted() or not ready():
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


# Windows: the Mobile hotspot through its WinRT API, from Windows PowerShell, which reads WinRT types without any
# package. The name and password go in the environment, so they stay out of the command line
WINDOWS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$methods = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 }
$asTaskResult = $methods | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
$asTaskAction = $methods | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' } | Select-Object -First 1
function Await($op, $type) { $t = $asTaskResult.MakeGenericMethod($type).Invoke($null, @($op)); $null = $t.Wait(-1); $t.Result }
function AwaitAction($op) { $t = $asTaskAction.Invoke($null, @($op)); $null = $t.Wait(-1) }
$null = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager, Windows.Networking.NetworkOperators, ContentType = WindowsRuntime]
$null = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult, Windows.Networking.NetworkOperators, ContentType = WindowsRuntime]
$connection = [Windows.Networking.Connectivity.NetworkInformation, Windows.Networking.Connectivity, ContentType = WindowsRuntime]::GetInternetConnectionProfile()
if ($null -eq $connection) { throw 'this PC has no network connection for the Mobile hotspot to share' }
$m = [Windows.Networking.NetworkOperators.NetworkOperatorTetheringManager]::CreateFromConnectionProfile($connection)
$config = $m.GetCurrentAccessPointConfiguration()
$result = @{ on = ($m.TetheringOperationalState -eq 'On'); ssid = $config.Ssid; password = $config.Passphrase; status = '' }
switch ($env:HTPC_HOTSPOT_ACTION) {
    'start' {
        if ($config.Ssid -ne $env:HTPC_HOTSPOT_SSID -or $config.Passphrase -ne $env:HTPC_HOTSPOT_PASSWORD) {
            if ($result.on) { $null = Await ($m.StopTetheringAsync()) ([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult]) }
            $config.Ssid = $env:HTPC_HOTSPOT_SSID
            $config.Passphrase = $env:HTPC_HOTSPOT_PASSWORD
            AwaitAction ($m.ConfigureAccessPointAsync($config))
        }
        if ($m.TetheringOperationalState -ne 'On') {
            $r = Await ($m.StartTetheringAsync()) ([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult])
            $result.status = "$($r.Status) $($r.AdditionalErrorMessage)".Trim()
        } else { $result.status = 'Success' }
    }
    'stop' {
        if ($m.TetheringOperationalState -eq 'On') {
            $r = Await ($m.StopTetheringAsync()) ([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult])
            $result.status = "$($r.Status)"
        } else { $result.status = 'Success' }
        if ($env:HTPC_HOTSPOT_SSID) {
            $config.Ssid = $env:HTPC_HOTSPOT_SSID
            $config.Passphrase = $env:HTPC_HOTSPOT_PASSWORD
            AwaitAction ($m.ConfigureAccessPointAsync($config))
        }
        if ($env:HTPC_HOTSPOT_ON -eq '1') {
            $r = Await ($m.StartTetheringAsync()) ([Windows.Networking.NetworkOperators.NetworkOperatorTetheringOperationResult])
            $result.status = "$($r.Status)"
        }
    }
}
$result | ConvertTo-Json -Compress
"""


def _windows(action, ssid="", password="", on=False):
    env = dict(os.environ, HTPC_HOTSPOT_ACTION=action, HTPC_HOTSPOT_SSID=ssid, HTPC_HOTSPOT_PASSWORD=password, HTPC_HOTSPOT_ON="1" if on else "")
    try:
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", "-"],
            input=WINDOWS_SCRIPT,
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as e:
        return None, str(e)
    lines = [line for line in done.stdout.splitlines() if line.strip().startswith("{")]
    if done.returncode != 0 or not lines:
        last = (done.stderr or done.stdout).strip().splitlines()
        return None, last[-1] if last else f"exit {done.returncode}"
    try:
        return json.loads(lines[-1]), None
    except ValueError:
        return None, lines[-1]


def _windows_start():
    d = details()
    state, error = _windows("state")
    if error:
        return f"couldn't read the Mobile hotspot: {error}"
    # The owner's own settings are kept once, so a second game doesn't save the suite's as theirs
    if not BEFORE.exists() and (state["ssid"], state["password"]) != (d["ssid"], d["password"]):
        core.PHONE_SETTINGS.mkdir(parents=True, exist_ok=True)
        BEFORE.write_text(json.dumps({"on": state["on"], "ssid": state["ssid"], "password": state["password"]}), encoding="utf-8")
    result, error = _windows("start", d["ssid"], d["password"])
    if error:
        return f"couldn't start the Mobile hotspot: {error}"
    if not str(result.get("status", "")).startswith("Success"):
        return f"the Mobile hotspot didn't start: {result.get('status')}"
    return None


def _windows_stop():
    try:
        before = json.loads(BEFORE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        before = None
    if before:
        _, error = _windows("stop", before.get("ssid") or "", before.get("password") or "", bool(before.get("on")))
    else:
        _, error = _windows("stop")
    if error:
        return f"couldn't stop the Mobile hotspot: {error}"
    BEFORE.unlink(missing_ok=True)
    return None
