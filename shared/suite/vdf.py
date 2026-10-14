# Reads and writes the binary VDF format Steam uses for shortcuts.vdf
import struct
import zlib

MAP, STRING, INT, END = 0, 1, 2, 8


def _cstr(data, i):
    end = data.index(b"\0", i)
    return data[i:end].decode("utf-8", "replace"), end + 1


def _read_map(data, i):
    out = {}
    while data[i] != END:
        kind = data[i]
        key, i = _cstr(data, i + 1)
        if kind == MAP:
            out[key], i = _read_map(data, i)
        elif kind == STRING:
            out[key], i = _cstr(data, i)
        elif kind == INT:
            out[key] = struct.unpack_from("<i", data, i)[0]
            i += 4
        else:
            raise ValueError(f"unknown VDF field type {kind} at {i}")
    return out, i + 1


def loads(data):
    return _read_map(data, 0)[0] if data else {}


def dumps(m):
    out = bytearray()
    for key, value in m.items():
        name = str(key).encode() + b"\0"
        if isinstance(value, dict):
            out += bytes([MAP]) + name + dumps(value)
        elif isinstance(value, int):
            out += bytes([INT]) + name + struct.pack("<i", value)
        else:
            out += bytes([STRING]) + name + str(value).encode() + b"\0"
    return bytes(out + bytes([END]))


# Matches the shortcut ID Steam and Steam ROM Manager derive from the quoted exe and the name
def shortcut_id(exe, name):
    return (zlib.crc32((exe + name).encode()) & 0xFFFFFFFF) | 0x80000000


def signed(n):
    return n - (1 << 32) if n >= 1 << 31 else n


def unsigned(n):
    return n & 0xFFFFFFFF
