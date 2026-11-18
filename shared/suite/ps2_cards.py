# Turns PCSX2 memory card files into folder memory cards, so each game's save is its own folder that syncs on its own
# Builds the folder next to the card and swaps it in only when it is complete, and keeps the card file as a backup
# PCSX2 counts a folder card as formatted only with _pcsx2_superblock, the card's first block, so that is copied over
import datetime
import os
import re
import shutil
import struct
from pathlib import Path

MAGIC = b"Sony PS2 Memory Card Format "
BACKUP = ".htpc-suite.bak"
BUILDING = ".htpc-converting"
SUPERBLOCK = "_pcsx2_superblock"
BLOCK = 8192
JST = datetime.timezone(datetime.timedelta(hours=9))
EXISTS, DIRECTORY = 0x8000, 0x0020


class CardError(Exception):
    pass


class Card:
    """Reads the files of a formatted PS2 memory card image, with or without the 16 error correction bytes per page"""

    def __init__(self, data):
        if data[: len(MAGIC)] != MAGIC:
            raise CardError("not a formatted card")
        self.data = data
        self.page_len, self.ppc = struct.unpack_from("<HH", data, 0x28)
        self.clusters, self.alloc_offset, _, self.root = struct.unpack_from("<IIII", data, 0x30)
        pages = self.clusters * self.ppc
        if self.page_len != 512 or self.ppc != 2 or not pages:
            raise CardError("unusual card layout")
        if len(data) == pages * (self.page_len + 16):
            self.raw = self.page_len + 16
        elif len(data) == pages * self.page_len:
            self.raw = self.page_len
        else:
            raise CardError("card size does not match its layout")
        self.per = self.page_len * self.ppc // 4
        ifc = [c for c in struct.unpack_from("<32I", data, 0x50) if c]
        self.fat = []
        for c in ifc:
            for f in struct.unpack(f"<{self.per}I", self.cluster(c)):
                if f == 0xFFFFFFFF:
                    break
                self.fat.append(f)

    def page(self, n):
        return self.data[n * self.raw : n * self.raw + self.page_len]

    def cluster(self, n):
        if n >= self.clusters:
            raise CardError("cluster outside the card")
        return b"".join(self.page(n * self.ppc + i) for i in range(self.ppc))

    # The first erase block without its error correction bytes, which is what PCSX2 keeps as the folder card superblock
    def superblock(self):
        return b"".join(self.page(i) for i in range(BLOCK // self.page_len))

    def next_cluster(self, n):
        fat_cluster = self.fat[n // self.per]
        return struct.unpack_from("<I", self.cluster(fat_cluster), (n % self.per) * 4)[0]

    def chain(self, start, need):
        out, c = [], start
        while len(out) < need:
            out.append(c)
            e = self.next_cluster(c)
            if e == 0xFFFFFFFF or not e & 0x80000000:
                break
            c = e & 0x7FFFFFFF
        if len(out) < need:
            raise CardError("a file ends before its length")
        return out

    def read(self, first, length):
        size = self.page_len * self.ppc
        need = (length + size - 1) // size
        blob = b"".join(self.cluster(self.alloc_offset + c) for c in self.chain(first, need)) if need else b""
        return blob[:length]

    def entries(self, first, count):
        blob = self.read(first, count * 512)
        for i in range(count):
            e = blob[i * 512 : (i + 1) * 512]
            mode, length = struct.unpack_from("<HxxI", e, 0)
            name = e[0x40:0x60].split(b"\0")[0].decode("ascii", "replace")
            if name in (".", "..") or not mode & EXISTS:
                continue
            yield {
                "name": name,
                "dir": bool(mode & DIRECTORY),
                "length": length,
                "first": struct.unpack_from("<I", e, 0x10)[0],
                "modified": ps2_time(e[0x18:0x20]),
            }

    def root_entries(self):
        count = struct.unpack_from("<I", self.read(self.root, 512), 4)[0]
        return self.entries(self.root, count)

    # Every save folder with its files as name, bytes and modified time, which is all a folder card needs
    def saves(self):
        out = []
        for d in self.root_entries():
            if not d["dir"]:
                raise CardError(f"a loose file {d['name']} at the top of the card")
            files = []
            for f in self.entries(d["first"], d["length"]):
                if f["dir"]:
                    raise CardError(f"a folder inside the save {d['name']}")
                files.append((f["name"], self.read(f["first"], f["length"]), f["modified"]))
            out.append((d["name"], d["modified"], files))
        return out


def ps2_time(raw):
    sec, minute, hour, day, month = raw[1:6]
    year = struct.unpack_from("<H", raw, 6)[0]
    try:
        return datetime.datetime(year, month, day, hour, minute, sec, tzinfo=JST).timestamp()
    except ValueError:
        return None


def safe_name(name):
    if not name or name in (".", "..") or re.search(r'[\\/:*?"<>|\x00-\x1f]', name):
        raise CardError(f"a name a folder card cannot hold: {name!r}")
    return name


def is_blank(data):
    return not data.strip(b"\xff") or not data.strip(b"\0")


# Card files PCSX2 is set to use, from its slot settings in the memory card folder
# A slot the ini never mentions keeps PCSX2's default of McdNNN.ps2 switched on, and an empty file name means no card
def slot_cards(ini, folder):
    names = []
    try:
        text = Path(ini).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return []
    for n, slot in enumerate(("Slot1", "Slot2"), 1):
        on = re.search(rf"^[ \t]*{slot}_Enable[ \t]*=[ \t]*(\w+)", text, re.M)
        name = re.search(rf"^[ \t]*{slot}_Filename[ \t]*=[ \t]*(.*?)[ \t]*$", text, re.M)
        name = name.group(1) if name else f"Mcd{n:03}.ps2"
        if name and (not on or on.group(1).lower() == "true"):
            names.append(Path(folder) / name)
    return names


def convert(path):
    """Turns one card file into a folder card and returns how many saves it held, or None when it was already a folder"""
    path = Path(path)
    if path.is_dir() or not path.is_file():
        return None
    data = path.read_bytes()
    building = path.with_name(path.name + BUILDING)
    shutil.rmtree(building, ignore_errors=True)
    building.mkdir()
    try:
        if is_blank(data):
            saves = []
        else:
            card = Card(data)
            saves = card.saves()
            (building / SUPERBLOCK).write_bytes(card.superblock())
        for name, modified, files in saves:
            folder = building / safe_name(name)
            folder.mkdir()
            for fname, content, when in files:
                target = folder / safe_name(fname)
                target.write_bytes(content)
                if when:
                    os.utime(target, (when, when))
            if modified:
                os.utime(folder, (modified, modified))
        # Read back before the swap, so a write that went wrong never replaces the card
        for name, _, files in saves:
            for fname, content, _ in files:
                if (building / name / fname).read_bytes() != content:
                    raise CardError(f"{name}/{fname} did not read back the same")
    except BaseException:
        shutil.rmtree(building, ignore_errors=True)
        raise
    backup = path.with_name(path.name + BACKUP)
    if backup.exists():
        backup = path.with_name(f"{path.name}.{datetime.datetime.now():%Y%m%d%H%M%S}{BACKUP}")
    os.replace(path, backup)
    os.replace(building, path)
    return len(saves)
