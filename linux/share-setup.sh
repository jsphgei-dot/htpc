#!/usr/bin/env bash
# Shares a games folder on this PC with the other HTPC Suite PCs and writes htpc-share.zip with what they need
# Usage: bash share-setup.sh [folder] [--name ROMs] or bash share-setup.sh --undo
# Saved as share-uninstall.sh it only undoes the share
set -euo pipefail
if ! command -v python3 >/dev/null; then
  echo "share-setup needs python3, which Bazzite, Fedora and Mint include" >&2
  exit 1
fi
if [ "$(id -u)" -ne 0 ]; then
  echo "share-setup changes system settings, so it asks for your password"
  exec sudo bash "$0" "$@"
fi
case "$(basename "$0")" in
  share-uninstall*) set -- --undo "$@" ;;
esac
exec python3 -I -c "$(cat <<'PY'
import argparse
import json
import os
import pwd
import re
import secrets
import shutil
import socket
import string
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

STATE = Path("/etc/htpc-share/state.json")
CONF = Path("/etc/samba/smb.conf")
BEGIN = "# htpc-share begin"
END = "# htpc-share end"
ACCOUNT = "htpc-share"
TAILSCALE = ("100.64.0.0/10", "fd7a:115c:a1e0::/48")
LAN = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
CONSOLES = ("3DS ROMs", "NDS ROMs", "GBA ROMs", "NES ROMs", "SNES ROMs", "N64 ROMs/Keep", "Wii ROMs", "PS2 ROMs", "Wii U ROMs")
WRITABLE = ("Saves", "HTPC Suite")
PATH = "/usr/sbin:/usr/bin:/sbin:/bin"


class ShareError(Exception):
    pass


def run(cmd, stdin=None):
    env = {"PATH": PATH, "LANG": "C.UTF-8", "DEBIAN_FRONTEND": "noninteractive"}
    return subprocess.run(cmd, input=stdin, capture_output=True, text=True, env=env, check=False)


def check(cmd, what, stdin=None):
    out = run(cmd, stdin)
    if out.returncode != 0:
        lines = (out.stderr or out.stdout).strip().splitlines()
        raise ShareError(f"{what} failed: {lines[-1] if lines else f'exit {out.returncode}'}")
    return out


def has(tool):
    return shutil.which(tool, path=PATH) is not None


def ask(question):
    return input(f"{question} [Y/n] ").strip().lower() in ("", "y", "yes")


def save(state):
    STATE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    STATE.touch(mode=0o600)
    STATE.write_text(json.dumps(state, indent=1))


def load():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def new_password():
    while True:
        password = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(20))
        if any(c.islower() for c in password) and any(c.isupper() for c in password) and any(c.isdigit() for c in password):
            return password


def zip_password():
    letters = "abcdefghjkmnpqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(letters) for _ in range(4)) for _ in range(2))


def without_block(text):
    out, inside = [], False
    for line in text.splitlines(keepends=True):
        if line.strip() == BEGIN:
            inside = True
        elif inside:
            inside = line.strip() != END
        else:
            out.append(line)
    return "".join(out)


def share_block(folder, name):
    hosts = " ".join((*LAN, *TAILSCALE, "127.0.0.1"))
    lines = (
        BEGIN,
        f"[{name}]",
        f"   path = {folder}",
        f"   valid users = {ACCOUNT}",
        "   guest ok = no",
        "   read only = no",
        "   force create mode = 0660",
        "   force directory mode = 0770",
        f"   hosts allow = {hosts}",
        "   hosts deny = ALL",
        END,
    )
    return "\n".join(lines) + "\n"


def install_samba():
    if has("smbd"):
        return
    if has("rpm-ostree"):
        raise ShareError("this system is image based and has no Samba, so it has to come with the image")
    if has("dnf"):
        check(["dnf", "install", "-y", "samba"], "installing Samba")
    elif has("apt-get"):
        run(["apt-get", "update"])
        check(["apt-get", "install", "-y", "samba"], "installing Samba")
    else:
        raise ShareError("there is no dnf or apt to install Samba with")


def label_pattern(folder):
    return re.escape(folder) + "(/.*)?"


# Labels only this folder for Samba and never the whole system through a boolean
def label(folder, state):
    if not has("getenforce") or run(["getenforce"]).stdout.strip() != "Enforcing":
        return
    state["selinux"] = "semanage" if has("semanage") else "chcon"
    save(state)
    if state["selinux"] == "semanage":
        check(["semanage", "fcontext", "-a", "-t", "samba_share_t", label_pattern(folder)], "labelling the folder for Samba")
        check(["restorecon", "-R", folder], "labelling the folder for Samba")
    else:
        check(["chcon", "-R", "-t", "samba_share_t", folder], "labelling the folder for Samba")
    try:
        context = os.getxattr(folder, "security.selinux").decode()
    except OSError:
        context = ""
    if "samba_share_t" not in context:
        raise ShareError("the folder's drive can't carry SELinux labels. Move the games to a Linux formatted drive")


# Lets the share account read the games and change only the suite's own folders
def grant(folder, owner, state):
    if not has("setfacl"):
        raise ShareError("setfacl is missing, so install the acl package and run this again")
    state["acl"] = True
    save(state)
    try:
        check(["setfacl", "-R", "-m", f"u:{ACCOUNT}:rX,d:u:{ACCOUNT}:rX", folder], "letting the share read the games")
    except ShareError:
        raise ShareError("the folder's drive doesn't support Linux permissions. Move the games to a Linux formatted drive")
    for name in WRITABLE:
        rules = f"u:{ACCOUNT}:rwX,d:u:{ACCOUNT}:rwX,u:{owner}:rwX,d:u:{owner}:rwX"
        check(["setfacl", "-R", "-m", rules, os.path.join(folder, name)], f"letting the share change {name}")
    parent = os.path.dirname(folder)
    while parent != "/":
        if not os.stat(parent).st_mode & 0o001:
            state.setdefault("parents", []).append(parent)
            save(state)
            check(["setfacl", "-m", f"u:{ACCOUNT}:x", parent], "letting the share reach the folder")
        parent = os.path.dirname(parent)


def firewall():
    if has("firewall-cmd") and run(["firewall-cmd", "--state"]).returncode == 0:
        return "firewalld"
    if has("ufw") and "Status: active" in run(["ufw", "status"]).stdout:
        return "ufw"
    return ""


# The zones of the Tailscale interface and of the connection the default route takes
def firewalld_zones():
    route = run(["ip", "route", "show", "default"]).stdout.split()
    zones = set()
    for device in ("tailscale0", route[route.index("dev") + 1] if "dev" in route else ""):
        found = run(["firewall-cmd", f"--get-zone-of-interface={device}"]) if device else None
        if found and found.returncode == 0 and found.stdout.strip():
            zones.add(found.stdout.strip())
    return sorted(zones) or [run(["firewall-cmd", "--get-default-zone"]).stdout.strip()]


def open_firewall(state):
    state["firewall"] = firewall()
    state["rules"] = []
    if state["firewall"] == "firewalld":
        for zone in firewalld_zones():
            for source in (*LAN, *TAILSCALE):
                family = "ipv6" if ":" in source else "ipv4"
                rule = f'rule family="{family}" source address="{source}" service name="samba" accept'
                if run(["firewall-cmd", "--permanent", f"--zone={zone}", f"--query-rich-rule={rule}"]).returncode == 0:
                    continue
                state["rules"].append([zone, rule])
                save(state)
                for permanent in ([], ["--permanent"]):
                    check(["firewall-cmd", *permanent, f"--zone={zone}", f"--add-rich-rule={rule}"], "opening the firewall")
    elif state["firewall"] == "ufw":
        for source in (*LAN, *TAILSCALE):
            rule = ["allow", "from", source, "to", "any", "port", "445", "proto", "tcp"]
            if "Skipping" not in check(["ufw", *rule], "opening the firewall").stdout:
                state["rules"].append(rule)
                save(state)


def start_samba(state):
    service = "smb.service" if run(["systemctl", "cat", "smb.service"]).returncode == 0 else "smbd.service"
    state["service"] = service
    state["service_enabled"] = run(["systemctl", "is-enabled", "--quiet", service]).returncode != 0
    state["service_started"] = run(["systemctl", "is-active", "--quiet", service]).returncode != 0
    save(state)
    check(["systemctl", "enable", "--now", service], "starting Samba")
    run(["systemctl", "reload-or-restart", service])


def tailscale_name():
    if not has("tailscale"):
        return ""
    try:
        status = json.loads(run(["tailscale", "status", "--json"]).stdout)
    except ValueError:
        return ""
    if status.get("BackendState") != "Running":
        return ""
    return (status.get("Self") or {}).get("DNSName", "").split(".")[0]


def set_up_tailscale():
    if not has("tailscale") and ask("Install Tailscale so the other PCs can reach this one away from home?"):
        out = subprocess.run(["sh", "-c", "curl -fsSL https://tailscale.com/install.sh | sh"], check=False)
        if out.returncode != 0:
            print("Couldn't install Tailscale. Get it from https://tailscale.com/download and run this again")
    if not has("tailscale"):
        return ""
    run(["systemctl", "enable", "--now", "tailscaled"])
    if not tailscale_name() and ask("Sign in to Tailscale now?"):
        subprocess.run(["tailscale", "up"], check=False)
    return tailscale_name()


def lan_address():
    words = run(["ip", "-4", "route", "get", "1.1.1.1"]).stdout.split()
    return words[words.index("src") + 1] if "src" in words else ""


def crc_update(crc, byte):
    return zlib.crc32(bytes([byte]), crc ^ 0xFFFFFFFF) ^ 0xFFFFFFFF


def update_keys(keys, byte):
    keys[0] = crc_update(keys[0], byte)
    keys[1] = ((keys[1] + (keys[0] & 0xFF)) * 134775813 + 1) & 0xFFFFFFFF
    keys[2] = crc_update(keys[2], keys[1] >> 24)


# Writes a zip with the classic zip password that File Explorer and every unzip tool can open
def write_zip(path, password, files):
    entries, central = b"", b""
    stamp = time.localtime()
    dos_time = stamp.tm_hour << 11 | stamp.tm_min << 5 | stamp.tm_sec // 2
    dos_date = (stamp.tm_year - 1980) << 9 | stamp.tm_mon << 5 | stamp.tm_mday
    for name, data in files.items():
        keys = [0x12345678, 0x23456789, 0x34567890]
        for byte in password.encode():
            update_keys(keys, byte)
        crc = zlib.crc32(data)
        plain = secrets.token_bytes(11) + bytes([crc >> 24]) + data
        secret = bytearray()
        for byte in plain:
            temp = (keys[2] | 2) & 0xFFFF
            secret.append(byte ^ ((temp * (temp ^ 1)) >> 8) & 0xFF)
            update_keys(keys, byte)
        encoded = name.encode()
        fields = struct.pack("<HHHHHIIIHH", 20, 1, 0, dos_time, dos_date, crc, len(secret), len(data), len(encoded), 0)
        offset = len(entries)
        entries += b"PK\x03\x04" + fields + encoded + bytes(secret)
        central += b"PK\x01\x02" + struct.pack("<H", 20) + fields + struct.pack("<HHHII", 0, 0, 0, 0, offset) + encoded
    end = b"PK\x05\x06" + struct.pack("<HHHHIIH", 0, 0, len(files), len(files), len(central), len(entries), 0)
    path.write_bytes(entries + central + end)


def setup_text(pc, server, lan, name, user, password, folder):
    other = f" (on the home network also {lan})" if lan and lan != server else ""
    return f"""HTPC Suite game share

The games folder {folder} on {pc} is shared as {name}. Keep this file private, since it holds the password the other PCs use for the share.

On each PC that plays from it:
1. Install HTPC Suite from https://github.com/jsphgei-dot/htpc-suite
2. Install Tailscale from https://tailscale.com/download and sign in with the same account as {pc}. You can skip this when every PC stays on the same home network.
3. In HTPC Suite, turn on Shared ROM folder, select Use a share file, choose htpc-share.zip and enter its password.

To type the details in instead:
Server: {server}{other}
Share name: {name}
User name: {user}
Password: {password}

Put games in the console folders, like 3DS ROMs and NDS ROMs. The other PCs can only read the games, and can change only the Saves and HTPC Suite folders, where the suite keeps saves and its own files.
Keep {pc} awake while people play, since a sleeping PC can't start new games.
To stop sharing, run share-setup again with --undo.
"""


def undo(state):
    if CONF.exists() and BEGIN in CONF.read_text():
        CONF.write_text(without_block(CONF.read_text()))
    if state.get("service_started"):
        run(["systemctl", "stop", state["service"]])
    elif state.get("service"):
        run(["systemctl", "try-reload-or-restart", state["service"]])
    if state.get("service_enabled"):
        run(["systemctl", "disable", state["service"]])
    for rule in state.get("rules", []):
        if state.get("firewall") == "firewalld":
            for permanent in ([], ["--permanent"]):
                run(["firewall-cmd", *permanent, f"--zone={rule[0]}", f"--remove-rich-rule={rule[1]}"])
        else:
            run(["ufw", "delete", *rule])
    folder, owner = state.get("folder"), state.get("owner")
    if state.get("acl") and folder:
        run(["setfacl", "-R", "-x", f"u:{ACCOUNT},d:u:{ACCOUNT}", folder])
        for name in WRITABLE:
            path = os.path.join(folder, name)
            run(["chown", "-R", f"--from={ACCOUNT}", f"{owner}:", path])
            run(["setfacl", "-R", "-x", f"u:{owner},d:u:{owner}", path])
    for parent in state.get("parents", []):
        run(["setfacl", "-x", f"u:{ACCOUNT}", parent])
    if state.get("selinux") == "semanage":
        run(["semanage", "fcontext", "-d", label_pattern(folder)])
    if state.get("selinux"):
        run(["restorecon", "-R", folder])
    if state.get("smbpasswd"):
        run(["smbpasswd", "-x", ACCOUNT])
    if state.get("user_created"):
        run(["userdel", ACCOUNT])
    STATE.unlink(missing_ok=True)


def setup(account, folder, name, password):
    owner = account.pw_name
    if not os.path.isdir(folder) or any(ch in folder for ch in "\n\r\t\\%") or folder.strip() != folder:
        raise ShareError(f"{folder} is not a folder Samba can share")
    if os.stat(folder).st_uid != account.pw_uid or folder in ("/", os.path.realpath(account.pw_dir)):
        raise ShareError("share a folder of your own inside your home or on your own drive, not your whole home")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,79}", name):
        raise ShareError("the share name can only have letters, numbers, spaces, dots, dashes and underscores")
    install_samba()
    text = CONF.read_text() if CONF.exists() else ""
    if re.search(rf"^\s*\[{re.escape(name)}\]\s*$", without_block(text), re.M | re.I):
        raise ShareError(f"Samba already has a share named {name}. Run this again with --name and another name")
    state = {"owner": owner, "folder": folder, "name": name, "password": password}
    save(state)
    if run(["id", ACCOUNT]).returncode != 0:
        state["user_created"] = True
        save(state)
        nologin = shutil.which("nologin", path=PATH) or "/bin/false"
        check(["useradd", "--system", "--no-create-home", "--home-dir", "/nonexistent", "--shell", nologin, ACCOUNT], "adding the share account")
    for sub in (*CONSOLES, *WRITABLE):
        path = Path(folder, sub)
        for part in reversed((path, *path.parents)):
            if not part.exists():
                part.mkdir()
                os.chown(part, account.pw_uid, account.pw_gid)
    grant(folder, owner, state)
    label(folder, state)
    CONF.parent.mkdir(parents=True, exist_ok=True)
    CONF.write_text(without_block(text).rstrip("\n") + "\n" + share_block(folder, name))
    if has("testparm") and run(["testparm", "-s"]).returncode != 0:
        raise ShareError("Samba doesn't accept its settings with the share added")
    state["smbpasswd"] = True
    save(state)
    check(["smbpasswd", "-s", "-a", ACCOUNT], "setting the share password", f"{password}\n{password}\n")
    check(["smbpasswd", "-e", ACCOUNT], "turning on the share account")
    open_firewall(state)
    start_samba(state)
    state["done"] = True
    save(state)


def main():
    parser = argparse.ArgumentParser(prog="share-setup.sh", description="Share a games folder with the other HTPC Suite PCs")
    parser.add_argument("folder", nargs="?", help="the folder that holds your games")
    parser.add_argument("--name", default="", help="the share name, ROMs by default")
    parser.add_argument("--undo", action="store_true", help="stop sharing and take back every change this made")
    args = parser.parse_args()
    owner = os.environ.get("SUDO_USER", "")
    if not owner or owner == "root":
        sys.exit("Run share-setup as your own user, not as root")
    old = load()
    try:
        if args.undo:
            if not old:
                print("This PC has no game share from share-setup, so there is nothing to undo.")
                return
            undo(old)
            print("The share is off and its settings are back as they were. The folders it made and Tailscale stay.")
            return
        account = pwd.getpwnam(owner)
        home = account.pw_dir
        folder = args.folder or old.get("folder") or input("Folder that holds your games: ").strip()
        if folder.startswith("~"):
            folder = home + folder[1:]
        folder = os.path.realpath(folder)
        name = args.name or old.get("name") or "ROMs"
        password = old.get("password") or new_password()
        # A finished share of the same folder stays as it is and only gets a new zip
        if not (old.get("done") and (old.get("folder"), old.get("name")) == (folder, name)):
            undo(old)
            try:
                setup(account, folder, name, password)
            except Exception:
                undo(load())
                raise
        pc = socket.gethostname().split(".")[0]
        tailscale = set_up_tailscale()
        lan = lan_address()
        server = tailscale or lan or pc
        details = {"format": "htpc-share 1", "server": server, "share": name, "username": ACCOUNT, "password": password}
        unlock = zip_password()
        out = Path(home, "htpc-share.zip")
        write_zip(out, unlock, {
            "htpc-share.json": json.dumps(details, indent=1).encode(),
            "HTPC share setup.txt": setup_text(pc, server, lan, name, ACCOUNT, password, folder).encode(),
        })
        os.chown(out, account.pw_uid, account.pw_gid)
        os.chmod(out, 0o600)
    except (ShareError, KeyError) as e:
        sys.exit(f"Couldn't share the folder: {e}")
    print(f"\n{folder} is shared as \\\\{server}\\{name}")
    print(f"The details for the other PCs are in {out}")
    print(f"Its password is {unlock}")
    print("Carry it over on a USB stick or with Tailscale's file sending, and delete it once every PC is set up.")
    if not tailscale:
        print("Tailscale isn't signed in, so only PCs on this home network can reach the share. Run this again after signing in.")
    print(f"Keep {pc} awake while people play, since a sleeping PC can't start new games.")


main()
PY
)" "$@"
