# Root side of the elevator: started once through pkexec, it runs the suite helper's own commands for one user
# so a setup asks for the password once instead of at every step
# It only ever runs htpc-suite-helper, only for the user who started it, and quits after IDLE seconds without a request
import json
import os
import socket
import subprocess
import sys
import time

HELPER = "/usr/local/libexec/htpc-suite-helper"
RUN = "/run/htpc-suite"
SOCKET = f"{RUN}/elevator.sock"
IDLE = 300
# It stops after this long even while busy, so root access never stays open indefinitely
MAX_LIFE = 1800
# A request is a JSON line with the helper's arguments and what goes to its stdin, like the share login
MAX_REQUEST = 1 << 20


def answer(conn, rc, out="", err=""):
    conn.sendall((json.dumps({"rc": rc, "stdout": out, "stderr": err}) + "\n").encode())


def handle(conn, uid):
    # The request is read before any answer, since closing on unread data resets the connection and the
    # caller would never see why it was turned down
    data = b""
    while not data.endswith(b"\n") and len(data) < MAX_REQUEST:
        chunk = conn.recv(65536)
        if not chunk:
            break
        data += chunk
    creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
    peer_uid = int.from_bytes(creds[4:8], sys.byteorder)
    if peer_uid != uid:
        answer(conn, 126, err="the elevator only runs requests from the user who started it")
        return
    try:
        request = json.loads(data)
        args = [str(a) for a in request["args"]]
        stdin = str(request.get("stdin") or "")
    except (ValueError, KeyError, TypeError):
        answer(conn, 2, err="the elevator got a request it can't read")
        return
    # The helper checks its own arguments, and serve is left out so the elevator never starts another of itself
    if not args or args[0] == "serve":
        answer(conn, 2, err="not a helper action")
        return
    env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "PKEXEC_UID": str(uid), "LANG": "C.UTF-8"}
    done = subprocess.run([HELPER, *args], input=stdin, capture_output=True, text=True, env=env)
    answer(conn, done.returncode, done.stdout, done.stderr)


def main():
    if os.geteuid() != 0:
        sys.exit("the elevator runs as root through sudo or pkexec")
    uid = int(os.environ.get("PKEXEC_UID") or sys.argv[1])
    os.makedirs(RUN, mode=0o755, exist_ok=True)
    os.chmod(RUN, 0o755)
    # Another elevator that still answers keeps running and this one leaves
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.connect(SOCKET)
        return
    except OSError:
        pass
    finally:
        probe.close()
    try:
        os.unlink(SOCKET)
    except FileNotFoundError:
        pass
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old = os.umask(0o177)
    server.bind(SOCKET)
    os.umask(old)
    os.chown(SOCKET, uid, -1)
    os.chmod(SOCKET, 0o600)
    server.listen(4)
    # Tells the starter it is ready, through the pipe pkexec passes on
    print("ready", flush=True)
    started = last = time.monotonic()
    try:
        while time.monotonic() - last < IDLE and time.monotonic() - started < MAX_LIFE:
            server.settimeout(max(1.0, min(IDLE - (time.monotonic() - last), MAX_LIFE - (time.monotonic() - started))))
            try:
                conn, _ = server.accept()
            except socket.timeout:
                continue
            with conn:
                conn.settimeout(30)
                try:
                    handle(conn, uid)
                except OSError:
                    pass
            last = time.monotonic()
    finally:
        server.close()
        try:
            os.unlink(SOCKET)
        except FileNotFoundError:
            pass


if __name__ == "__main__":
    main()
