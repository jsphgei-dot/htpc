# Serves controller motion to Azahar and Cemu on Windows, as evdevhook2 does on Linux: the gyro and accelerometer of
# each pad SDL reads (Switch Pro, Joy-Con, DualShock 4, DualSense) go out over the DSU (cemuhook) protocol on 127.0.0.1
import ctypes
import math
import os
import socket
import struct
import sys
import time
import zlib

from suite_common import SHARE

PORT = 26760
SDL_DLL = SHARE / "motion" / "SDL3.dll"
# A game streaming its bottom screen to a phone writes its PID here, since Sunshine serves the phone's motion on this port
PAUSED = SHARE / "motion-paused"
LOG = SHARE / "motion-server.log"
PID = SHARE / "motion-server.pid"
SLOTS = 4
# A client asks for data again every few seconds, so one that stops asking has gone
SUBSCRIBED_FOR = 5.0

PROTOCOL = 1001
VERSION, PORTS, DATA = 0x100000, 0x100001, 0x100002
CONNECTED, FULL_GYRO = 2, 2
# DSU's own names for how a pad is connected, from SDL's
CONNECTION = {1: 1, 2: 2}
GRAVITY = 9.80665
SENSOR_ACCEL, SENSOR_GYRO = 1, 2
INIT_GAMEPAD = 0x2000


def log(text):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%H:%M:%S')} {text}\n")


# One server message: the header, with the checksum taken over the whole packet while its own field is zero
def packet(kind, body, server_id):
    data = bytearray(b"DSUS" + struct.pack("<HHII", PROTOCOL, len(body) + 4, 0, server_id) + struct.pack("<I", kind) + body)
    data[8:12] = struct.pack("<I", zlib.crc32(data))
    return bytes(data)


# A client message as (kind, body), or None for anything that isn't one
def parse(data):
    if len(data) < 20 or data[:4] != b"DSUC":
        return None
    _, length, crc, _ = struct.unpack_from("<HHII", data, 4)
    if len(data) < 16 + length:
        return None
    data = bytearray(data[: 16 + length])
    data[8:12] = b"\0\0\0\0"
    if zlib.crc32(data) != crc:
        return None
    return struct.unpack_from("<I", data, 16)[0], bytes(data[20:])


# The part every port and data reply starts with. Each slot has its own made up address, which clients match pads by
def slot_info(slot, connection):
    return struct.pack("<BBBB6sB", slot, CONNECTED, FULL_GYRO, CONNECTION.get(connection, 0), bytes(5) + bytes([slot + 1]), 0)


def empty_slot(slot):
    return struct.pack("<BBBB6sB", slot, 0, 0, 0, bytes(6), 0)


# SDL reads motion in m/s² and rad/s with Y up; DSU wants g and degrees/s the way a DualShock 4 reports them. Azahar and
# Cemu turn both into the same motion, which is where these signs come from
def to_dsu(accel, gyro):
    ax, ay, az = (-v / GRAVITY for v in accel)
    pitch, yaw, roll = math.degrees(gyro[0]), -math.degrees(gyro[1]), -math.degrees(gyro[2])
    return ax, ay, az, pitch, yaw, roll


# A data reply: the pad, with sticks centred and no buttons, since the emulators take those from the pad themselves
def data_body(slot, connection, number, micros, motion):
    return slot_info(slot, connection) + struct.pack("<BI8B12x12xQ6f", 1, number & 0xFFFFFFFF, 0, 0, 0, 0, 128, 128, 128, 128, micros, *motion)


# The slots a data request asks for: all of them, one by number, or one by its address
def requested_slots(body):
    if len(body) < 8:
        return []
    flags, slot, mac = body[0], body[1], body[2:8]
    if flags == 0:
        return list(range(SLOTS))
    found = []
    if flags & 1 and slot < SLOTS:
        found.append(slot)
    if flags & 2 and mac[:5] == bytes(5) and 1 <= mac[5] <= SLOTS:
        found.append(mac[5] - 1)
    return found


# Whether a game streaming to a phone holds the port, which a game killed before it could say so no longer does
def paused():
    try:
        pid = int(PAUSED.read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return False
    return process_alive(pid)


def process_alive(pid):
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x00100000 | 0x1000, False, pid)
    if not handle:
        return False
    try:
        return kernel.WaitForSingleObject(ctypes.c_void_p(handle), 0) == 0x102
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


# Ends the running server, found by the PID it wrote and checked by its command line, so no other program is touched
def stop():
    try:
        pid = int(PID.read_text())
    except (OSError, ValueError):
        return
    import subprocess

    ask = f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine"
    line = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ask], check=False, capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW
    ).stdout
    if "motion_server.py" in line:
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], check=False, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    PID.unlink(missing_ok=True)


# Makes way for a game's Sunshine, which serves the phone's motion on the same port: the server closes it within a second
# and opens it again once this process ends or calls resume
def pause_for(pid, wait=3.0):
    PAUSED.write_text(str(pid), encoding="ascii")
    end = time.monotonic() + wait
    while time.monotonic() < end:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            try:
                s.bind(("127.0.0.1", PORT))
                return True
            except OSError:
                pass
        time.sleep(0.2)
    return False


def resume():
    PAUSED.unlink(missing_ok=True)


class Sdl:
    def __init__(self, path):
        lib = ctypes.CDLL(str(path))
        p, b, u, i, f = ctypes.c_void_p, ctypes.c_bool, ctypes.c_uint32, ctypes.c_int, ctypes.POINTER(ctypes.c_float)
        for name, result, args in (
            ("SDL_SetHint", b, [ctypes.c_char_p, ctypes.c_char_p]),
            ("SDL_Init", b, [u]),
            ("SDL_GetError", ctypes.c_char_p, []),
            ("SDL_PumpEvents", None, []),
            ("SDL_FlushEvents", None, [u, u]),
            ("SDL_GetGamepads", ctypes.POINTER(u), [ctypes.POINTER(i)]),
            ("SDL_free", None, [p]),
            ("SDL_OpenGamepad", p, [u]),
            ("SDL_CloseGamepad", None, [p]),
            ("SDL_GamepadConnected", b, [p]),
            ("SDL_GetGamepadName", ctypes.c_char_p, [p]),
            ("SDL_GamepadHasSensor", b, [p, i]),
            ("SDL_SetGamepadSensorEnabled", b, [p, i, b]),
            ("SDL_GetGamepadSensorData", b, [p, i, f, i]),
            ("SDL_GetGamepadConnectionState", i, [p]),
        ):
            fn = getattr(lib, name)
            fn.restype, fn.argtypes = result, args
            setattr(self, name[4:], fn)
        # The server has no window, so without this SDL would read pads only while it had the focus
        self.SetHint(b"SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", b"1")
        if not self.Init(INIT_GAMEPAD):
            raise OSError(f"SDL didn't start ({self.GetError().decode(errors='replace')})")

    def gamepads(self):
        count = ctypes.c_int()
        ids = self.GetGamepads(ctypes.byref(count))
        try:
            return [ids[n] for n in range(count.value)] if ids else []
        finally:
            self.free(ids)

    def read(self, pad, sensor):
        values = (ctypes.c_float * 3)()
        return tuple(values) if self.GetGamepadSensorData(pad, sensor, values, 3) else None


class Server:
    def __init__(self, sdl, server_id):
        self.sdl, self.server_id = sdl, server_id
        self.sock = None
        self.slots = [None] * SLOTS  # (SDL id, pad, connection) for each pad with motion
        self.checked = set()  # SDL ids already opened and found without motion, or in a slot
        self.clients = {}  # address: {slot: when it last asked}
        self.sensing = set()
        self.number = 0

    def open_port(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind(("127.0.0.1", PORT))
        except OSError:
            sock.close()
            return False
        sock.setblocking(False)
        self.sock = sock
        log(f"serving motion on 127.0.0.1:{PORT}")
        return True

    def close_port(self, why):
        if self.sock:
            self.sock.close()
            self.sock = None
            self.clients.clear()
            log(f"port closed: {why}")

    def refresh_pads(self):
        for slot, held in enumerate(self.slots):
            if held and not self.sdl.GamepadConnected(held[1]):
                self.sdl.CloseGamepad(held[1])
                self.checked.discard(held[0])
                self.sensing.discard(slot)
                self.slots[slot] = None
                log(f"slot {slot + 1} is free")
        present = set(self.sdl.gamepads())
        self.checked &= present
        for pad_id in present - self.checked:
            self.checked.add(pad_id)
            pad = self.sdl.OpenGamepad(pad_id)
            if not pad:
                continue
            if not (self.sdl.GamepadHasSensor(pad, SENSOR_ACCEL) and self.sdl.GamepadHasSensor(pad, SENSOR_GYRO)):
                self.sdl.CloseGamepad(pad)
                continue
            if None not in self.slots:
                self.sdl.CloseGamepad(pad)
                continue
            slot = self.slots.index(None)
            self.slots[slot] = (pad_id, pad, self.sdl.GetGamepadConnectionState(pad))
            log(f"slot {slot + 1}: {(self.sdl.GetGamepadName(pad) or b'a pad').decode(errors='replace')}")

    def answer(self, data, address):
        message = parse(data)
        if not message:
            return
        kind, body = message
        if kind == VERSION:
            self.sock.sendto(packet(VERSION, struct.pack("<HH", PROTOCOL, 0), self.server_id), address)
        elif kind == PORTS and len(body) >= 4:
            count = min(struct.unpack_from("<i", body)[0], SLOTS, len(body) - 4)
            for slot in body[4 : 4 + max(count, 0)]:
                held = self.slots[slot] if slot < SLOTS else None
                info = slot_info(slot, held[2]) if held else empty_slot(slot)
                self.sock.sendto(packet(PORTS, info + b"\0", self.server_id), address)
        elif kind == DATA:
            now = time.monotonic()
            wanted = self.clients.setdefault(address, {})
            for slot in requested_slots(body):
                wanted[slot] = now

    # Sensors stay on only while some client wants that slot, which spares wireless pads' batteries
    def wanted_slots(self):
        now = time.monotonic()
        for address in list(self.clients):
            self.clients[address] = {s: t for s, t in self.clients[address].items() if now - t < SUBSCRIBED_FOR}
            if not self.clients[address]:
                del self.clients[address]
        return {s for slots in self.clients.values() for s in slots}

    def send_motion(self):
        wanted = self.wanted_slots()
        for slot, held in enumerate(self.slots):
            on = held is not None and slot in wanted
            if held and on != (slot in self.sensing):
                for sensor in (SENSOR_ACCEL, SENSOR_GYRO):
                    self.sdl.SetGamepadSensorEnabled(held[1], sensor, on)
                (self.sensing.add if on else self.sensing.discard)(slot)
            if not on:
                continue
            accel, gyro = self.sdl.read(held[1], SENSOR_ACCEL), self.sdl.read(held[1], SENSOR_GYRO)
            if accel is None or gyro is None:
                continue
            self.number += 1
            body = data_body(slot, held[2], self.number, time.perf_counter_ns() // 1000, to_dsu(accel, gyro))
            reply = packet(DATA, body, self.server_id)
            for address, slots in self.clients.items():
                if slot in slots:
                    try:
                        self.sock.sendto(reply, address)
                    except OSError:
                        pass

    def step(self):
        while self.sock:
            try:
                data, address = self.sock.recvfrom(1024)
            except (BlockingIOError, ConnectionResetError):
                break
            self.answer(data, address)
        self.sdl.PumpEvents()
        self.sdl.FlushEvents(0, 0xFFFFFFFF)
        if self.sock:
            self.send_motion()

    def run(self):
        last_check = 0.0
        while True:
            now = time.monotonic()
            if now - last_check >= 1.0:
                last_check = now
                self.refresh_pads()
                if paused():
                    self.close_port("a game streams to a phone, which serves its own motion")
                elif not self.sock:
                    self.open_port()
            self.step()
            time.sleep(0.004 if self.clients else 0.05)


# One server for each sign in: a second one quits
def first_instance():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    first_instance.handle = kernel.CreateMutexW(None, False, "Local\\htpc-motion-server")
    return ctypes.get_last_error() != 183


def main():
    if not first_instance():
        return 0
    LOG.write_text("", encoding="utf-8")
    try:
        sdl = Sdl(SDL_DLL)
    except OSError as e:
        log(f"can't read controllers: {e}")
        return 1
    PID.write_text(str(os.getpid()), encoding="ascii")
    log(f"started, PID {os.getpid()}")
    Server(sdl, struct.unpack("<I", os.urandom(4))[0]).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
