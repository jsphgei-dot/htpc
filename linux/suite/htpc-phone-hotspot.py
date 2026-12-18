#!/usr/bin/python3
# Root side of the phone's WiFi network run by htpc-phone-hotspot.service, an access point beside the home connection.
# It has a wpa_supplicant of its own without D-Bus, since NetworkManager removes any network it finds on the system's
# one that it did not start, and dnsmasq hands out addresses
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

ON = Path("/usr/local/share/htpc-suite/phone-hotspot-on")
STATE_DIR = Path("/run/htpc-phone-hotspot")
CONFIG = STATE_DIR / "wpa.conf"
ERROR = STATE_DIR / "error"
# Keeps NetworkManager off the interface, or it would use it for the home WiFi (BUG-114)
UNMANAGED = Path("/run/NetworkManager/conf.d/90-htpc-phone-hotspot.conf")
IFACE = "htpcap0"
ADDRESS = "10.42.0.1"
ZONE = "htpc-phone"
# With no home connection, 2.4 GHz channel 6, which every card may send on
FALLBACK_FREQUENCY = 2437


def run(*args, timeout=10):
    subprocess.run(args, check=True, capture_output=True, text=True, timeout=timeout)


# A step whose failure must not stop the rest, such as one for a program this PC does not have
def attempt(*args, timeout=10):
    if shutil.which(args[0]):
        try:
            subprocess.run(args, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            pass


# The name and password, read from the user's own file without following a link, since root reads it
def settings(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        home_owner = os.stat(Path(path).parents[3]).st_uid
        if not stat.S_ISREG(info.st_mode) or info.st_uid != home_owner or info.st_size > 4096:
            raise RuntimeError("the hotspot settings file isn't the user's own")
        saved = json.loads(os.read(fd, 4096).decode("utf-8"))
    finally:
        os.close(fd)
    ssid, password = saved.get("ssid"), saved.get("password")
    if not (isinstance(ssid, str) and re.fullmatch(r"[ -~]{1,32}", ssid)):
        raise RuntimeError("the hotspot name must be 1 to 32 characters")
    if not (isinstance(password, str) and re.fullmatch(r"[ -~]{8,63}", password)):
        raise RuntimeError("the hotspot password must be 8 to 63 characters")
    return ssid, password


# The home WiFi interface and its frequency, since this card runs a second network beside a connection only on the
# same channel (iw list: #channels <= 1)
def home():
    out = subprocess.run(["iw", "dev"], capture_output=True, text=True, timeout=5).stdout
    name = kind = None
    first = None
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("Interface "):
            name, kind = line.split()[1], None
        elif line.startswith("type "):
            kind = line.split(None, 1)[1]
            if kind == "managed" and first is None and not name.startswith("p2p-"):
                first = name
        elif line.startswith("channel ") and kind == "managed" and name and not name.startswith("p2p-"):
            found = re.match(r"channel \d+ \((\d+) MHz\)", line)
            if found:
                return name, int(found[1])
    if first is None:
        raise RuntimeError("this PC has no WiFi card")
    return first, FALLBACK_FREQUENCY


# The name and key as hex, so no character in either can end its line or quote
def supplicant_config(ssid, password, frequency):
    key = hashlib.pbkdf2_hmac("sha1", password.encode(), ssid.encode(), 4096, 32).hex()
    return (
        "p2p_disabled=1\nnetwork={\n"
        f"ssid={ssid.encode().hex()}\npsk={key}\nmode=2\nfrequency={frequency}\n"
        "key_mgmt=WPA-PSK\nproto=RSN\npairwise=CCMP\n}\n"
    )


def is_up():
    try:
        return Path(f"/sys/class/net/{IFACE}/operstate").read_text().strip() == "up"
    except OSError:
        return False


def start(settings_path):
    if not ON.exists():
        raise RuntimeError("Use a WiFi network for the phone is off on this PC")
    ssid, password = settings(settings_path)
    base, frequency = home()
    if base == IFACE:
        raise RuntimeError("the home WiFi is on the phone's interface, restart this PC")
    stop()
    UNMANAGED.parent.mkdir(parents=True, exist_ok=True)
    UNMANAGED.write_text(f"[device-htpc-phone-hotspot]\nmatch-device=interface-name:{IFACE}\nmanaged=0\n")
    attempt("nmcli", "general", "reload", "conf")
    run("iw", "dev", base, "interface", "add", IFACE, "type", "__ap")
    CONFIG.unlink(missing_ok=True)
    with open(os.open(CONFIG, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as config:
        config.write(supplicant_config(ssid, password, frequency))
    # Stays in the unit with dnsmasq, so systemd ends both on stop
    supplicant = subprocess.Popen(["wpa_supplicant", "-D", "nl80211", "-i", IFACE, "-c", str(CONFIG)])
    for _ in range(60):
        if is_up():
            break
        if supplicant.poll() is not None:
            raise RuntimeError(f"wpa_supplicant ended with {supplicant.returncode}")
        time.sleep(0.25)
    else:
        raise RuntimeError("the phone's network didn't come up")
    run("ip", "address", "add", f"{ADDRESS}/24", "dev", IFACE)
    attempt("firewall-cmd", f"--zone={ZONE}", f"--change-interface={IFACE}", timeout=20)
    # Addresses only with no router or name server
    run(
        "dnsmasq", "--conf-file=/dev/null", f"--interface={IFACE}", "--bind-interfaces", "--except-interface=lo",
        "--port=0", "--leasefile-ro", "--pid-file=", "--dhcp-authoritative", "--dhcp-option=3", "--dhcp-option=6",
        "--dhcp-range=10.42.0.10,10.42.0.250,255.255.255.0,12h",
    )  # fmt: skip


def stop():
    if Path(f"/sys/class/net/{IFACE}").exists():
        attempt("firewall-cmd", f"--zone={ZONE}", f"--remove-interface={IFACE}", timeout=20)
        attempt("iw", "dev", IFACE, "del")
    CONFIG.unlink(missing_ok=True)
    if UNMANAGED.exists():
        UNMANAGED.unlink()
        attempt("nmcli", "general", "reload", "conf")


def main():
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    STATE_DIR.mkdir(mode=0o755, exist_ok=True)
    try:
        if action == "start" and len(sys.argv) == 3:
            ERROR.unlink(missing_ok=True)
            start(sys.argv[2])
        elif action == "stop":
            stop()
        else:
            print("usage: htpc-phone-hotspot.py start SETTINGS | stop", file=sys.stderr)
            return 2
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        message = str(error)
        if isinstance(error, subprocess.CalledProcessError) and error.stderr:
            message = f"{error.cmd[0]} said: {error.stderr.strip()}"
        ERROR.write_text(message + "\n")
        print(message, file=sys.stderr)
        if action == "start":
            stop()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
