# The virtual screen: a screen nobody sees that holds a dual screen game's bottom screen for the phone when the PC has only
# one screen. On Linux KWin and krfb make it (ds-bottom-screen). On Windows it's the suite's display driver from
# virtual-display-htpc, which shows a screen only while a game holds its pipe open, so a crash can't leave one behind
import shutil
import threading
import time

import suite_core as core

# The switch under Sunshine, which ds-bottom-screen reads too
OFF = core.PHONE_SETTINGS / "no-virtual-screen"
SIZE = (1024, 768)
# Held upright, for both screens of a DS or 3DS game
TALL = (768, 1024)
# The Wii U GamePad's own 16:9 screen, at full resolution
WIDE = (1920, 1080)
REPO = "jsphgei-dot/virtual-display-htpc"
ASSET = "virtual-display-htpc-x64.zip"
# Where the elevated helper finds the download, and what it leaves in the registry once the driver is in
DOWNLOAD = core.SHARE / "downloads" / "virtual-screen"
REGISTRY = r"SOFTWARE\HTPC\VirtualDisplay"
DEVICE = "HTPC virtual screen"
PIPE = r"\\.\pipe\HtpcVirtualDisplayPipe"
# How long a game waits for its screen, since Steam has to see the emulator within about 11 s
WAIT = 5


# The release and SHA-256 this suite version installs
def pin():
    for line in core._read_text(core.RELEASE_PINS).splitlines():
        words = line.split()
        if len(words) == 3 and words[0] == "virtual-screen":
            return words[1], words[2].lower()
    return "", ""


def wanted():
    return not OFF.exists()


# The driver release on this PC, or "" without one
def installed():
    if not core.WINDOWS:
        return ""
    return core.Registry.read(REGISTRY, "Release", "HKEY_LOCAL_MACHINE") or ""


def ready():
    return bool(installed()) if core.WINDOWS else True


# Downloads the driver and has the helper check, trust and install it, which asks for administrator rights once
def install():
    tag, digest = pin()
    if not tag:
        raise core.SuiteError("this suite version names no virtual screen release, so update the suite and try again")
    if installed() == tag:
        return
    shutil.rmtree(DOWNLOAD, ignore_errors=True)
    try:
        path = DOWNLOAD / ASSET
        core.download(f"https://github.com/{REPO}/releases/download/{tag}/{ASSET}", path)
        if core._digest(path) != digest:
            raise core.SuiteError("the virtual screen download isn't the one this suite version names, so it wasn't installed")
        core.elevate(["enable", "virtual-screen"])
    except OSError as e:
        raise core.SuiteError(f"couldn't download the virtual screen ({e}), so check your network and try again")
    finally:
        shutil.rmtree(DOWNLOAD, ignore_errors=True)
    if installed() != tag:
        raise core.SuiteError("Windows didn't take the virtual screen driver")


def remove():
    if installed():
        core.elevate(["disable", "virtual-screen"])


# The checkbox under Sunshine. The choice is saved only once the change worked
def turn(on):
    core.PHONE_SETTINGS.mkdir(parents=True, exist_ok=True)
    if on:
        if core.WINDOWS:
            install()
        OFF.unlink(missing_ok=True)
    else:
        remove()
        OFF.touch()


# The screen one game holds, on its own thread so the save sync before a game runs at the same time. choose gives the size
# there, since it may read the game share, or None when the game needs no virtual screen
class Screen:
    def __init__(self, note, choose=lambda: SIZE):
        self.note, self.choose, self.size, self.name = note, choose, None, None
        self.pipe, self.shown, self.closed = None, False, False
        self.lock = threading.Lock()
        self.started = time.monotonic()
        self.thread = threading.Thread(target=self.show, daemon=True)
        self.thread.start()

    def show(self):
        try:
            import screens

            self.size = self.choose()
            if not self.size:
                return
            pipe = open(PIPE, "r+b", buffering=0)  # noqa: SIM115 held for the whole game
            self.pipe = pipe
            pipe.write("SHOW {} {} 60".format(*self.size).encode("utf-16-le"))
            if pipe.read(64).decode("utf-16-le", "replace") != "SHOWN":
                raise OSError("the driver couldn't make it")
            self.name = screens.place_beside(DEVICE, self.size, self.started + WAIT)
            self.shown = True
        except Exception as e:  # noqa: BLE001 the game starts without it
            self.note(f"no virtual screen: {e}")
        if self.closed:
            self.drop()

    # Whether the screen is there, waiting for what is left of WAIT
    def wait(self):
        self.thread.join(max(0, self.started + WAIT - time.monotonic()))
        if not self.shown:
            self.close()
        return self.shown

    # A thread still waiting for the driver closes the pipe itself, since closing it from here would wait too
    def close(self):
        self.closed = True
        if not self.thread.is_alive():
            self.drop()

    def drop(self):
        with self.lock:
            pipe, self.pipe = self.pipe, None
        if pipe:
            pipe.close()


# The virtual screen for a dual screen game, or None when it isn't wanted or installed
def start(note, choose=lambda: SIZE):
    return Screen(note, choose) if core.WINDOWS and wanted() and ready() else None
