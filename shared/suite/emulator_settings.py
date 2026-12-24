# Couch settings for the Windows emulators: Steam Input pads as players 1 to 4, fullscreen, and no first run prompts
# Only the keys listed here are changed, and the value each had before is kept so switching off puts it back
import functools
import hashlib
import itertools
import os
import re
import shutil
from pathlib import Path

import bezels
from suite_common import HOME, LOCALAPPDATA, PROGRAM_DATA, PROGRAMS, SHARE, download, read_json, write_json

RECORD = SHARE / "emulator-settings.json"
APPDATA = Path(os.environ.get("APPDATA") or HOME / "AppData/Roaming")
FOLDER_PROFILE = "{5E6C858F-0E22-4760-9AFE-EA3317B67173}"
FOLDER_DOCUMENTS = "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}"


# A folder as Windows itself reports it, or None when it can't say
def known_folder(folder_id):
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]

    guid, path = GUID(), ctypes.c_wchar_p()
    ole32, shell32 = ctypes.windll.ole32, ctypes.windll.shell32
    ole32.CLSIDFromString.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(GUID)]
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole32.CoTaskMemFree.restype = None
    shell32.SHGetKnownFolderPath.argtypes = [
        ctypes.POINTER(GUID),
        wintypes.DWORD,
        wintypes.HANDLE,
        ctypes.POINTER(ctypes.c_wchar_p),
    ]
    if ole32.CLSIDFromString(folder_id, ctypes.byref(guid)) != 0:
        return None
    if shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(path)) != 0:
        return None
    try:
        return path.value
    finally:
        ole32.CoTaskMemFree(path)


# Windows lets people move Documents to another drive, and emulators follow that move. The moved folder only counts
# while HOME is the real profile, so a run with a test HOME can never reach the owner's real files
def documents_dir(known=known_folder, home=HOME):
    profile, documents = known(FOLDER_PROFILE), known(FOLDER_DOCUMENTS)
    if profile and documents and os.path.normcase(os.path.normpath(profile)) == os.path.normcase(os.path.normpath(home)):
        return Path(documents)
    return Path(home) / "Documents"


DOCUMENTS = documents_dir()

# How each file style writes a key: separator, whether a section is needed, and how a value is quoted
STYLES = {
    "ini": (" = ", lambda v: v),
    "qt": ("=", lambda v: v),
    "cfg": (" = ", lambda v: f'"{v}"'),
    "toml": (" = ", lambda v: v),
}


def _section_span(lines, section):
    if section is None:
        start = 0
    else:
        head = f"[{section}]"
        start = next((i + 1 for i, line in enumerate(lines) if line.strip() == head), None)
        if start is None:
            return None
    end = next((i for i in range(start, len(lines)) if lines[i].lstrip().startswith("[")), len(lines)) if section else len(lines)
    return start, end


def _key_line(lines, span, key, sep):
    pattern = re.compile(r"^\s*" + re.escape(key) + r"\s*" + re.escape(sep.strip()) + r"\s?(.*)$")
    for i in range(*span):
        m = pattern.match(lines[i])
        if m:
            return i, m.group(1)
    return None, None


def read_value(text, section, key, style):
    lines = text.splitlines()
    span = _section_span(lines, section)
    if span is None:
        return None
    return _key_line(lines, span, key, STYLES[style][0])[1]


# Whether a key still has the program's default: unset, one of the defaults, or a Qt key its \default marks so
def at_default(path, section, key, style, defaults):
    text = Path(path).read_text(encoding="utf-8-sig") if Path(path).exists() else ""
    if style == "qt" and read_value(text, section, f"{key}\\default", style) == "true":
        return True
    value = read_value(text, section, key, style)
    return value is None or any(_same(value.strip('"'), d) for d in defaults)


def _same(value, default):
    try:
        return float(value) == float(default)
    except ValueError:
        return value == default


# The display adapters Windows has a driver for
DISPLAY_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"


@functools.cache
def nvidia_gpu():
    if os.name != "nt":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, DISPLAY_CLASS) as adapters:
            for i in itertools.count():
                try:
                    name = winreg.EnumKey(adapters, i)
                except OSError:
                    return False
                try:
                    with winreg.OpenKey(adapters, name) as adapter:
                        if "nvidia" in str(winreg.QueryValueEx(adapter, "DriverDesc")[0]).lower():
                            return True
                except OSError:
                    continue
    except OSError:
        return False


# On an NVIDIA card games draw at twice the console's resolution, while the owner hasn't chosen a scale
UPSCALE = "2"


def upscale(path, style, keys):
    if not nvidia_gpu():
        return {}
    return {(s, k): value for (s, k), (value, defaults) in keys.items() if at_default(path, s, k, style, defaults)}


# Sets or, with value None, removes one key and returns the new text
def set_value(text, section, key, value, style):
    sep, _ = STYLES[style]
    lines = text.splitlines()
    span = _section_span(lines, section)
    if span is None:
        if value is None:
            return text
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"[{section}]")
        span = (len(lines), len(lines))
    i, _ = _key_line(lines, span, key, sep)
    if value is None:
        if i is not None:
            del lines[i]
    elif i is not None:
        lines[i] = f"{key}{sep}{value}"
    else:
        lines.insert(span[1] if section else len(lines), f"{key}{sep}{value}")
    return "\n".join(lines) + "\n"


# Applies one file's wanted keys and records what each was before, unless the suite set it already
def patch_file(path, style, wanted, record):
    path = Path(path)
    text = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    before = record.setdefault(str(path), {"style": style, "keys": {}, "created": not path.exists(), "sections": []})
    if style == "qt":
        # Qt settings ignore a value while its \default companion says true. An array's size is a count, not a setting
        wanted = {**wanted, **{(s, f"{k}\\default"): "false" for s, k in wanted if not k.endswith("\\size")}}
    lines = text.splitlines()
    for section in {s for s, _ in wanted if s} - set(before.get("sections", [])):
        if _section_span(lines, section) is None:
            before.setdefault("sections", []).append(section)
    for (section, key), value in wanted.items():
        name = f"{section or ''}\t{key}"
        # A count stays when the settings go, since the program saves its own entries under it
        if name not in before["keys"] and not (style == "qt" and key.endswith("\\size")):
            before["keys"][name] = read_value(text, section, key, style)
        text = set_value(text, section, key, STYLES[style][1](value), style)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def restore_file(path, saved):
    path = Path(path)
    if saved.get("created"):
        path.unlink(missing_ok=True)
        return
    if not path.exists():
        return
    text = path.read_text(encoding="utf-8-sig")
    for name, old in saved["keys"].items():
        section, key = name.split("\t", 1)
        text = set_value(text, section or None, key, old, saved["style"])
    # Sections the suite added go again once nothing else was put in them
    lines = text.splitlines()
    for section in saved.get("sections", []):
        span = _section_span(lines, section)
        if span and not any(line.strip() for line in lines[span[0] : span[1]]):
            start = span[0] - 1
            if start > 0 and not lines[start - 1].strip():
                start -= 1
            del lines[start : span[1]]
    text = "\n".join(lines) + "\n" if lines else ""
    path.write_text(text, encoding="utf-8")


# Dolphin --------------------------------------------------------------------------------------------------------------


# The suite's own portable Dolphin keeps its data in the suite's data folder, apart from any Dolphin the owner runs
SUITE_DOLPHIN = PROGRAMS / "dolphin"


def dolphin_dir():
    if (SUITE_DOLPHIN / "portable.txt").exists():
        return PROGRAM_DATA / "dolphin"
    return dolphin_shared_dir()


# Where every other Dolphin on this PC keeps its data, the owner's own included
def dolphin_shared_dir():
    import winreg

    exe_dir = LOCALAPPDATA / "Programs/Dolphin-x64"
    if (exe_dir / "portable.txt").exists():
        return exe_dir / "User"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Dolphin Emulator") as k:
            return Path(winreg.QueryValueEx(k, "UserConfigPath")[0])
    except OSError:
        pass
    docs = DOCUMENTS / "Dolphin Emulator"
    return docs if docs.is_dir() else APPDATA / "Dolphin Emulator"


def gc_pad(n):
    pad = f"XInput/{n}/Gamepad"
    keys = {
        "Device": pad,
        "Buttons/A": "`Button A`",
        "Buttons/B": "`Button B`",
        "Buttons/X": "`Button X`",
        "Buttons/Y": "`Button Y`",
        "Buttons/Z": "`Shoulder R`",
        "Buttons/Start": "Start",
        "Main Stick/Up": "`Left Y+`",
        "Main Stick/Down": "`Left Y-`",
        "Main Stick/Left": "`Left X-`",
        "Main Stick/Right": "`Left X+`",
        "C-Stick/Up": "`Right Y+`",
        "C-Stick/Down": "`Right Y-`",
        "C-Stick/Left": "`Right X-`",
        "C-Stick/Right": "`Right X+`",
        "Triggers/L": "`Trigger L`",
        "Triggers/R": "`Trigger R`",
        "Triggers/L-Analog": "`Trigger L`",
        "Triggers/R-Analog": "`Trigger R`",
        "D-Pad/Up": "`Pad N`",
        "D-Pad/Down": "`Pad S`",
        "D-Pad/Left": "`Pad W`",
        "D-Pad/Right": "`Pad E`",
        "Rumble/Motor": "`Motor L` | `Motor R`",
    }
    return {(f"GCPad{n + 1}", k): v for k, v in keys.items()}


# Wii games get a Wii Remote with Nunchuk on each pad, the layout most Wii games expect
def wiimote(n):
    keys = {
        "Device": f"XInput/{n}/Gamepad",
        "Source": "1",
        "Extension": "Nunchuk",
        "Buttons/A": "`Button A`",
        "Buttons/B": "`Trigger R`",
        "Buttons/1": "`Button X`",
        "Buttons/2": "`Button Y`",
        "Buttons/-": "Back",
        "Buttons/+": "Start",
        "Buttons/Home": "`Thumb R`",
        "D-Pad/Up": "`Pad N`",
        "D-Pad/Down": "`Pad S`",
        "D-Pad/Left": "`Pad W`",
        "D-Pad/Right": "`Pad E`",
        "Shake/X": "`Button B`",
        "Shake/Y": "`Button B`",
        "Shake/Z": "`Button B`",
        "IR/Up": "`Right Y+`",
        "IR/Down": "`Right Y-`",
        "IR/Left": "`Right X-`",
        "IR/Right": "`Right X+`",
        "Nunchuk/Stick/Up": "`Left Y+`",
        "Nunchuk/Stick/Down": "`Left Y-`",
        "Nunchuk/Stick/Left": "`Left X-`",
        "Nunchuk/Stick/Right": "`Left X+`",
        "Nunchuk/Buttons/C": "`Shoulder L`",
        "Nunchuk/Buttons/Z": "`Trigger L`",
        "Rumble/Motor": "`Motor L`",
    }
    return {(f"Wiimote{n + 1}", k): v for k, v in keys.items()}


# Wii games played with the Wii Remote on its side, by the first three letters of the game's id
SIDEWAYS_GAMES = ("RK5",)  # Kirby's Epic Yarn


# The Wii Remote held sideways, with the left stick as its directional pad too
def sideways_wiimote(n):
    keys = {
        "Device": f"XInput/{n}/Gamepad",
        "Source": "1",
        "Extension": "None",
        "Options/Sideways Wiimote": "True",
        "Buttons/2": "`Button A`",
        "Buttons/1": "`Button B`",
        "Buttons/A": "`Button X`",
        "Buttons/B": "`Trigger R`",
        "Buttons/-": "Back",
        "Buttons/+": "Start",
        "Buttons/Home": "`Thumb R`",
        "D-Pad/Up": "`Pad N` | `Left Y+`",
        "D-Pad/Down": "`Pad S` | `Left Y-`",
        "D-Pad/Left": "`Pad W` | `Left X-`",
        "D-Pad/Right": "`Pad E` | `Left X+`",
        "Shake/X": "`Button Y`",
        "Shake/Y": "`Button Y`",
        "Shake/Z": "`Button Y`",
        "IR/Up": "`Right Y+`",
        "IR/Down": "`Right Y-`",
        "IR/Left": "`Right X-`",
        "IR/Right": "`Right X+`",
        "Rumble/Motor": "`Motor L`",
    }
    return {("Profile", k): v for k, v in keys.items()}


def sideways_files(folder):
    profiles = folder / "Config/Profiles/Wiimote"
    files = [(profiles / f"htpc-sideways-{n + 1}.ini", "ini", sideways_wiimote(n)) for n in range(2)]
    chosen = {("Controls", f"WiimoteProfile{n + 1}"): f"htpc-sideways-{n + 1}" for n in range(2)}
    return files + [(folder / f"GameSettings/{game}.ini", "ini", chosen) for game in SIDEWAYS_GAMES]


def dolphin_files():
    config = dolphin_dir() / "Config"
    main = {("Core", f"SIDevice{n}"): "6" for n in range(4)}
    # Memory card slot A is a GCI folder (8), one save file per game, so save sync and the game lock work per game
    main[("Core", "SlotA")] = "8"
    main.update(
        {
            ("Display", "Fullscreen"): "True",
            ("Interface", "ConfirmStop"): "False",
            ("Analytics", "PermissionAsked"): "True",
            ("Analytics", "Enabled"): "False",
        }
    )
    pads, motes = {}, {}
    for n in range(4):
        pads.update(gc_pad(n))
        motes.update(wiimote(n))
    # Hybrid ubershaders compile shaders in the background instead of pausing the game each time a new effect shows up
    gfx = {("Settings", "ShaderCompilationMode"): "2", ("Settings", "WaitForShadersBeforeStarting"): "True"}
    gfx.update(upscale(config / "GFX.ini", "ini", {("Settings", "InternalResolution"): (UPSCALE, ("1",))}))
    return [
        (config / "Dolphin.ini", "ini", main),
        (config / "GCPadNew.ini", "ini", pads),
        (config / "WiimoteNew.ini", "ini", motes),
        (config / "GFX.ini", "ini", gfx),
        *sideways_files(config.parent),
    ]


# PCSX2 ----------------------------------------------------------------------------------------------------------------


# The suite's own portable PCSX2 keeps everything in the suite's data folder. shared=True gives where every other PCSX2
# on this PC keeps its data
def pcsx2_dir(shared=False):
    if not shared and (PROGRAMS / "pcsx2/portable.txt").exists():
        return PROGRAM_DATA / "pcsx2"
    exe_dir = Path(r"C:\Program Files\PCSX2")
    if (exe_dir / "portable.ini").exists() or (exe_dir / "portable.txt").exists():
        return exe_dir
    return DOCUMENTS / "PCSX2"


def ps2_pad(n):
    x = f"XInput-{n}/"
    keys = {
        "Type": "DualShock2",
        "Up": "DPadUp",
        "Right": "DPadRight",
        "Down": "DPadDown",
        "Left": "DPadLeft",
        "Triangle": "Y",
        "Circle": "B",
        "Cross": "A",
        "Square": "X",
        "Select": "Back",
        "Start": "Start",
        "L1": "LeftShoulder",
        "L2": "+LeftTrigger",
        "R1": "RightShoulder",
        "R2": "+RightTrigger",
        "L3": "LeftStick",
        "R3": "RightStick",
        "LUp": "-LeftY",
        "LRight": "+LeftX",
        "LDown": "+LeftY",
        "LLeft": "-LeftX",
        "RUp": "-RightY",
        "RRight": "+RightX",
        "RDown": "+RightY",
        "RLeft": "-RightX",
        "LargeMotor": "LargeMotor",
        "SmallMotor": "SmallMotor",
    }
    return {(f"Pad{n + 1}", k): (v if k == "Type" else x + v) for k, v in keys.items()}


# Two players, since players 3 and 4 need the multitap that some games trip over
def pcsx2_files(bios=None):
    wanted = {
        ("InputSources", "XInput"): "true",
        ("InputSources", "SDL"): "false",
        # Without its settings version PCSX2 asks to reset everything to defaults
        ("UI", "SettingsVersion"): "1",
        ("UI", "SetupWizardIncomplete"): "false",
        ("UI", "StartFullscreen"): "true",
        ("UI", "HideMouseCursor"): "true",
        ("UI", "ConfirmShutdown"): "false",
    }
    if bios:
        wanted[("Folders", "Bios")] = str(bios)
    for n in range(2):
        wanted.update(ps2_pad(n))
    ini = pcsx2_dir() / "inis/PCSX2.ini"
    wanted.update(upscale(ini, "ini", {("EmuCore/GS", "upscale_multiplier"): (UPSCALE, ("1",))}))
    return [(ini, "ini", wanted)]


# melonDS --------------------------------------------------------------------------------------------------------------

# melonDS reads raw SDL joysticks: a button index, a hat (0x100 | dir) and an axis direction can share one value
MELONDS_PAD = {
    "A": 1,
    "B": 0,
    "X": 3,
    "Y": 2,
    "L": 4,
    "R": 5,
    "Select": 6,
    "Start": 7,
    "Up": 0x01110101,
    "Down": 0x01010104,
    "Left": 0x00110108,
    "Right": 0x00010102,
}


# The official Windows build keeps its config next to the exe, so the real file behind winget's link is used
def melonds_toml(exe):
    folder = Path(os.path.realpath(exe)).parent
    return (folder / "portable" if (folder / "portable").is_dir() else folder) / "melonDS.toml"


MELONDS_SAVES = HOME / "Emulation/saves/melonds/saves"


def melonds_files(exe):
    wanted = {("Instance0", "JoystickID"): "0"}
    wanted.update({("Instance0.Joystick", k): str(v) for k, v in MELONDS_PAD.items()})
    # Hybrid, a large screen with both screens small beside it
    wanted.update({("Instance0.Window0", "ScreenSizing"): "3", ("Instance0.Window0", "ScreenLayout"): "3"})
    toml = melonds_toml(exe)
    text = toml.read_text(encoding="utf-8-sig") if toml.exists() else ""
    if read_value(text, "Instance0", "SaveFilePath", "toml") in (None, "", '""'):
        wanted[("Instance0", "SaveFilePath")] = f'"{MELONDS_SAVES.as_posix()}"'
    # Only OpenGL (renderer 1) scales, so the software renderer, the default, gives way to it
    scale = upscale(toml, "toml", {("3D.GL", "ScaleFactor"): (UPSCALE, ("1",)), ("3D", "Renderer"): ("1", ("0",))})
    if ("3D.GL", "ScaleFactor") in scale:
        wanted.update(scale)
    return [(toml, "toml", wanted)]


# Copies saves melonDS wrote beside its games into the save folder, never replacing one already there
def copy_melonds_saves():
    from rom_keep import KEPT

    for path in [*(HOME / "Emulation/roms/nds").glob("*.sav"), *KEPT.rglob("*.sav")]:
        dest = MELONDS_SAVES / path.name
        if path.is_symlink() or dest.exists():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)


# Azahar ---------------------------------------------------------------------------------------------------------------

AZAHAR_PAD = {
    "button_a": "button:1",
    "button_b": "button:0",
    "button_x": "button:3",
    "button_y": "button:2",
    "button_up": "button:11",
    "button_down": "button:12",
    "button_left": "button:13",
    "button_right": "button:14",
    "button_l": "button:9",
    "button_r": "button:10",
    "button_start": "button:6",
    "button_select": "button:4",
    "button_home": "button:5",
    "button_zl": "axis:4,direction:+,threshold:0.5",
    "button_zr": "axis:5,direction:+,threshold:0.5",
    "circle_pad": "axis_x:0,axis_y:1,deadzone:0.1",
    "c_stick": "axis_x:2,axis_y:3,deadzone:0.1",
}


def azahar_ini(shared=False):
    if not shared and (PROGRAMS / "azahar/user").is_dir():
        return PROGRAM_DATA / "azahar/config/qt-config.ini"
    portable = Path(r"C:\Program Files\Azahar\user")
    return (portable if portable.is_dir() else APPDATA / "Azahar") / "config/qt-config.ini"


# guid 0 and port 0 mean the first controller of any kind, which is Steam Input's first pad
def azahar_files():
    wanted = {("Controls", f"profiles\\1\\{k}"): f'"engine:sdl,api:controller,guid:0,port:0,{v}"' for k, v in AZAHAR_PAD.items()}
    wanted.update(
        {
            ("UI", "fullscreen"): "true",
            ("UI", "confirmClose"): "false",
            ("UI", "check_for_update_on_start"): "false",
            ("UI", "hideInactiveMouse"): "true",
            ("UI", "firstStart"): "false",
            # Vulkan, and shaders compiled in the background so a new effect doesn't stop the game, as on Linux
            ("Renderer", "graphics_api"): "2",
            ("Renderer", "async_shader_compilation"): "true",
            # Hybrid, a large top screen with both screens small beside it
            ("Layout", "layout_option"): "5",
            # Motion from the motion server, a controller's or the phone's, as on Linux
            ("Controls", "profiles\\1\\motion_device"): "engine:cemuhookudp",
        }
    )
    path = azahar_ini()
    wanted.update(upscale(path, "qt", {("Renderer", "resolution_factor"): (UPSCALE, ("1",))}))
    return [(path, "qt", {**wanted, **azahar_profile_count(path)})]


# Azahar reads no profile from a file without the profiles count, and saves its keyboard defaults over the pad. So a
# change to profile 1 brings the count when the file has none
def azahar_profile_count(path):
    text = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    return {} if read_value(text, "Controls", "profiles\\size", "qt") else {("Controls", "profiles\\size"): "1"}


# Cemu -----------------------------------------------------------------------------------------------------------------


def cemu_dir(exe):
    folder = Path(os.path.realpath(exe)).parent
    if (folder / "portable").is_dir():
        return folder / "portable"
    return folder if (folder / "settings.xml").exists() else APPDATA / "Cemu"


# XInput button codes in Cemu's profiles, Nintendo style like Cemu's own defaults (Wii U A is the Xbox B button)
CEMU_FACE = {1: 13, 2: 12, 3: 15, 4: 14, 5: 8, 6: 9, 7: 42, 8: 43, 9: 4, 10: 5}
CEMU_REST = [0, 1, 2, 3, 6, 7, 39, 45, 44, 38, 41, 47, 46, 40]


# Where Azahar and Cemu look for a motion server: Motion controls for a controller, or the suite's Sunshine while a phone shows
# the bottom screen
MOTION_PORT = 26760


def cemu_profile(n):
    kind = "Wii U GamePad" if n == 0 else "Wii U Pro Controller"
    first = 11 if n == 0 else 12
    mapping = dict(CEMU_FACE)
    mapping.update({first + i: code for i, code in enumerate(CEMU_REST)})
    motion = (
        " <controller>\n  <api>DSUController</api>\n  <uuid>0</uuid>\n  <display_name>Controller 1</display_name>\n  <motion>true</motion>\n"
        f"  <ip>127.0.0.1</ip>\n  <port>{MOTION_PORT}</port>\n  <mappings />\n </controller>\n"
    )
    extra = motion if n == 0 else ""
    entries = "".join(f"   <entry><mapping>{m}</mapping><button>{b}</button></entry>\n" for m, b in sorted(mapping.items()))
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<emulated_controller>\n'
        f" <type>{kind}</type>\n{extra} <controller>\n  <api>XInput</api>\n  <uuid>{n}</uuid>\n  <display_name>Controller {n + 1}</display_name>\n"
        f"  <mappings>\n{entries}  </mappings>\n </controller>\n</emulated_controller>\n"
    )


# Vulkan (Graphic/api 1), since Cemu's default OpenGL drew wrong colors or a white or blue screen on Intel graphics
CEMU_SETTINGS = {
    "fullscreen": "true",
    "check_update": "false",
    "vk_warning": "true",
    "gp_download": "true",
    "fullscreen_menubar": "false",
    "Graphic/api": "1",
}


# A section/tag key is a tag inside that section, which is added with the tag when it's missing
def xml_set(text, tag, value):
    if "/" in tag:
        section, inner = tag.split("/", 1)
        m = re.search(r"<" + section + r">(.*?)</" + section + ">", text, re.DOTALL)
        if m:
            body = m.group(1)
            if value is not None and not re.search(r"<" + inner + r">[^<]*</" + inner + ">", body):
                body = body.rstrip(" ") + f"        <{inner}>{value}</{inner}>\n    "
            else:
                body = xml_set(body, inner, value)
            return text[: m.start(1)] + body + text[m.end(1) :]
        if value is None:
            return text
        return text.replace("</content>", f"    <{section}>\n        <{inner}>{value}</{inner}>\n    </{section}>\n</content>", 1)
    if value is None:
        return re.sub(r"\n?\s*<" + tag + r">[^<]*</" + tag + ">", "", text, count=1)
    if re.search(r"<" + tag + r">[^<]*</" + tag + ">", text):
        # A function, since re.sub reads a replacement string's backslashes as escapes and a Windows path has them
        return re.sub(r"<" + tag + r">[^<]*</" + tag + ">", lambda _: f"<{tag}>{value}</{tag}>", text, count=1)
    return text.replace("</content>", f"    <{tag}>{value}</{tag}>\n</content>", 1)


def xml_get(text, tag):
    if "/" in tag:
        section, inner = tag.split("/", 1)
        m = re.search(r"<" + section + r">(.*?)</" + section + ">", text, re.DOTALL)
        return xml_get(m.group(1), inner) if m else None
    m = re.search(r"<" + tag + r">([^<]*)</" + tag + ">", text)
    return m.group(1) if m else None


# A settings.xml written before Cemu's first start also skips its getting started dialog, so it names the mlc folder too
def patch_cemu(exe, record):
    folder = cemu_dir(exe)
    path = folder / "settings.xml"
    created = not path.exists()
    text = path.read_text(encoding="utf-8-sig") if path.exists() else '<?xml version="1.0" encoding="UTF-8"?>\n<content>\n</content>\n'
    wanted = dict(CEMU_SETTINGS)
    if created:
        wanted["mlc_path"] = str(folder / "mlc01")
        (folder / "mlc01").mkdir(parents=True, exist_ok=True)
    saved = record.setdefault(str(path), {"style": "xml", "keys": {}, "created": created})
    for tag, value in wanted.items():
        saved["keys"].setdefault(tag, xml_get(text, tag))
        text = xml_set(text, tag, value)
    # Cemu reads a settings.xml without an audio device as no device at all, so a new one names the default
    if "<TVDevice>" not in text and saved["created"]:
        text = text.replace(
            "</content>", "    <Audio>\n        <TVDevice>default</TVDevice>\n        <TVVolume>50</TVVolume>\n    </Audio>\n</content>", 1
        )
    folder.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    for n in range(4):
        profile = folder / "controllerProfiles" / f"controller{n}.xml"
        if str(profile) not in record:
            backup = profile.with_name(profile.name + ".htpc-suite.bak")
            if profile.exists():
                profile.replace(backup)
            record[str(profile)] = {"style": "whole", "backup": str(backup) if backup.exists() else None}
        profile.parent.mkdir(parents=True, exist_ok=True)
        profile.write_text(cemu_profile(n), encoding="utf-8")


def restore_xml(path, saved):
    path = Path(path)
    if saved.get("created"):
        path.unlink(missing_ok=True)
        return
    if path.exists():
        text = path.read_text(encoding="utf-8-sig")
        for tag, old in saved["keys"].items():
            text = xml_set(text, tag, old)
        path.write_text(text, encoding="utf-8")


def restore_whole(path, saved):
    Path(path).unlink(missing_ok=True)
    if saved.get("backup") and Path(saved["backup"]).exists():
        Path(saved["backup"]).replace(path)


# RetroArch ------------------------------------------------------------------------------------------------------------

RETROARCH = Path(r"C:\RetroArch-Win64")
SUITE_RETROARCH = PROGRAMS / "retroarch"


# The suite's own RetroArch keeps its retroarch.cfg next to its exe, with the folders it fills linked to the suite's
# data folder. shared=True gives the RetroArch winget or the installer put in place
def retroarch_dir(shared=False):
    if not shared and (SUITE_RETROARCH / "retroarch.exe").exists():
        return SUITE_RETROARCH
    return RETROARCH


# A ":\" path is the folder next to retroarch.exe, which is where the suite links each of these to its data folder
RETROARCH_DIRS = {
    "savefile_directory": "saves",
    "savestate_directory": "states",
    "system_directory": "system",
    "libretro_directory": "cores",
    "rgui_config_directory": "config",
    "playlist_directory": "playlists",
    "thumbnails_directory": "thumbnails",
    "input_remapping_directory": "remaps",
    "screenshot_directory": "screenshots",
    "core_assets_directory": "downloads",
}


# A retroarch.cfg copied from the owner's RetroArch can name the owner's folders, which would make the suite's copy
# save into them. Each install points them back at the suite's own folders
def own_retroarch_dirs(cfg):
    text = cfg.read_text(encoding="utf-8-sig") if cfg.exists() else ""
    for key, folder in RETROARCH_DIRS.items():
        text = set_value(text, None, key, STYLES["cfg"][1](f":\\{folder}"), "cfg")
    cfg.write_text(text, encoding="utf-8")


# Its own autoconfig maps every XInput pad, so it only needs fullscreen and a controller way back to its menu
def retroarch_files():
    wanted = {
        (None, "video_fullscreen"): "true",
        (None, "input_joypad_driver"): "xinput",
        (None, "input_autodetect_enable"): "true",
        (None, "input_max_users"): "4",
        (None, "input_menu_toggle_gamepad_combo"): "4",
        (None, "pause_on_disconnect"): "true",
    }
    cfg = retroarch_dir() / "retroarch.cfg"
    if retroarch_dir() == RETROARCH and not cfg.exists() and (APPDATA / "RetroArch/retroarch.cfg").exists():
        cfg = APPDATA / "RetroArch/retroarch.cfg"
    # Super Game Boy games keep their colors but lose the border, which would cover the Game Boy bezel
    sgb = (retroarch_config_dir(cfg) / "mGBA/gb.opt", "cfg", {(None, "mgba_sgb_borders"): "OFF"})
    return [(cfg, "cfg", wanted), sgb]


CORES = "https://buildbot.libretro.com/nightly/windows/x86_64/latest/{}.dll.zip"


# Fetches the cores the Steam shortcuts name, which RetroArch otherwise only gets from its Online Updater
def fetch_cores(names, record):
    import zipfile

    for name in sorted(names):
        dest = retroarch_dir() / "cores" / f"{name}.dll"
        if dest.exists():
            continue
        archive = SHARE / "downloads" / f"{name}.dll.zip"
        download(CORES.format(name), archive)
        with zipfile.ZipFile(archive) as z:
            z.extract(f"{name}.dll", dest.parent)
        archive.unlink()
        record.setdefault("cores", []).append(str(dest))
        print(f"  RetroArch core {name}")


# The cores the manifest's Windows launch lines load
def wanted_cores(manifest):
    names = set()
    for system in manifest.get("systems", {}).values():
        names.update(re.findall(r"cores/(\w+_libretro)\.dll", system.get("windows", {}).get("options", "")))
    return names


# The console bezels, in the region picked in the suite window. They are EmuDeck's GPL art, so they are fetched from a
# fixed commit and checked rather than kept in this repo
BEZEL_URL = (
    "https://raw.githubusercontent.com/dragoonDorise/EmuDeck/52258a6544835433c30ff036bfe34cf33e74a6a7"
    "/configs/org.libretro.RetroArch/config/retroarch/overlays/pegasus/{}"
)
BEZEL_FILES = {
    "nes.cfg": "221e59ff8aa379c75d6af3218730427a1fcd380aed6766e205bfd6375072c89b",
    "nes.png": "1fd150ee803a06ed02557f205fe47ec2193ef0f3f513a09971d211551c79778a",
    "famicom.cfg": "a6e24f81ac5aa29285e454ab83e90c16b3b9babefcd160c28fb61497db28f42b",
    "famicom.png": "fa6c35a5d9b8ff7b17c6e47bf0c527bba3f3413555cfe5d0591f6281e648caab",
    "snes87.cfg": "a92dc172eeca8c19ed66533bda5b180474d606875cae5cb914dcff5e74bd9e95",
    "SNES87.png": "7dedf25b6a92f37645563378f3711f66728369d758070e13b14680285c5fb60f",
    "snes.cfg": "4b791bdd5b2eaae0bd8ed702f76c0d02478992ee358104030c5214bed313c1ae",
    "snes.png": "02dafaac6c230d29385ed0f652d13aa572dacb22c77fc12a78bf1f475c12f36d",
    "N64.cfg": "1c85fd4bb8c5699508daeb3b1ffd7431c40972579cc1ab4ebb3abab6e48db8da",
    "n64.png": "253d920996914824a8a9f0a9bbf328ce263ea8878fd24b22448a93b133e2af53",
    "gb.cfg": "4a23853e78b1aae6c6d967bf1aca622631a5a48895531ff8a58b560b492c86bf",
    "gb.png": "4881686e1aec20cd602a82ba98920b342997d44dcc2d9a1279bc1da222c830c7",
    "gbc.cfg": "2cfc423337c50f6ee5001a07924a3b9704fc59e15819b85401bdb377747b0a23",
    "gbc.png": "a826f76d73b3146033496c9e08b7df3cc811722d41317f8ac65cd6acc0f8b8c2",
}


# Where RetroArch reads core overrides, which can be moved in its settings
def retroarch_config_dir(cfg):
    text = cfg.read_text(encoding="utf-8-sig") if cfg.exists() else ""
    value = (read_value(text, None, "rgui_config_directory", "cfg") or "").strip().strip('"')
    if not value or value == "default":
        return cfg.parent / "config"
    if value.startswith((":\\", ":/")):
        return cfg.parent / value[2:]
    return Path(value)


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


# Keeps the art in its own folder so an overlay the owner added is never replaced or removed
def fetch_bezel(name, folder, record):
    dest = folder / name
    if dest.exists() and _sha256(dest) == BEZEL_FILES[name]:
        return
    part = folder / f"{name}.download"
    download(BEZEL_URL.format(name), part)
    if _sha256(part) != BEZEL_FILES[name]:
        part.unlink()
        raise ValueError(f"{name} doesn't match its checksum")
    os.replace(part, dest)
    if str(dest) not in record.setdefault("bezels", []):
        record["bezels"].append(str(dest))


# One override per core, so a game with no bezel is untouched. A failed download leaves that system as it was and is
# tried again the next time the settings are checked
def bezel_files(cfg, record):
    prefs = bezels.read_prefs()
    folder = cfg.parent / "overlays/htpc-suite"
    config = retroarch_config_dir(cfg)
    files, record["bezels_pending"] = [], False
    for (core, content), regions in bezels.ART.items():
        own = config / core / f"{content or core}.cfg"
        if prefs["on"]:
            overlay, image = regions[prefs["region"]][:2]
            try:
                fetch_bezel(overlay, folder, record)
                fetch_bezel(image, folder, record)
            except (OSError, ValueError) as e:
                record["bezels_pending"] = True
                print(f"  RetroArch bezel for {content or core} not fetched: {e}")
                continue
        keys = {(None, k): v for k, v in bezels.wanted((core, content), prefs, folder.as_posix()).items()}
        targets = bezels.overrides(config / core, content)
        if own not in targets and (prefs["on"] or own.exists()):
            targets.insert(0, own)
        files += [(path, "cfg", keys) for path in targets]
    return files


# Applies a new region or the bezel checkbox straight away, keeping the values to put back when the part is turned off
def apply_bezels():
    record = read_json(RECORD)
    if not record.get("on") or "retroarch.exe" not in record.get("emulators", []):
        return
    for path, style, wanted in bezel_files(retroarch_files()[0][0], record):
        patch_file(path, style, wanted, record)
    write_json(RECORD, record)
    if record["bezels_pending"]:
        raise OSError("the art couldn't be downloaded, so it will be tried again later")


# Everything together -------------------------------------------------------------------------------------------------

EXES = ("Dolphin.exe", "pcsx2-qt.exe", "retroarch.exe", "melonDS.exe", "azahar.exe", "Cemu.exe")


def installed(find_exe):
    return sorted(e for e in EXES if find_exe(e))


# Stands for the settings this suite wants, so a newer suite's settings apply on update
def wanted_stamp():
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


# Emulators installed since the settings were applied still need theirs, and so does every one after a suite update
def missing(find_exe):
    record = read_json(RECORD)
    return record.get("on", False) and bool(
        set(installed(find_exe)) - set(record.get("emulators", [])) or record.get("stamp") != wanted_stamp() or record.get("bezels_pending", False)
    )


# True when PCSX2 has no BIOS where its settings look and bios does, as when the shared folder came after the settings
def bios_waiting(find_exe, bios):
    if not bios or not find_exe("pcsx2-qt.exe"):
        return False
    folder = pcsx2_dir()
    ini = folder / "inis/PCSX2.ini"
    text = ini.read_text(encoding="utf-8-sig") if ini.exists() else ""
    now = folder / (read_value(text, "Folders", "Bios", "ini") or "bios")
    try:
        return not any(p.is_file() for p in now.iterdir()) and any(p.is_file() for p in Path(bios).iterdir())
    except OSError:
        return not now.is_dir() and Path(bios).is_dir()


# Emulators that aren't installed are skipped, and each one is set up the next time this runs after it is
def apply(find_exe, manifest, bios=None):
    record = read_json(RECORD)
    record["emulators"] = installed(find_exe)
    files = []
    if find_exe("Dolphin.exe"):
        files += dolphin_files()
    if find_exe("pcsx2-qt.exe"):
        files += pcsx2_files(bios)
    if find_exe("retroarch.exe"):
        retroarch = retroarch_files()
        files += retroarch + bezel_files(retroarch[0][0], record)
        fetch_cores(wanted_cores(manifest), record)
    melonds = find_exe("melonDS.exe")
    if melonds:
        melonds = melonds_files(melonds)
        if ("Instance0", "SaveFilePath") in melonds[0][2]:
            copy_melonds_saves()
        files += melonds
    if find_exe("azahar.exe"):
        files += azahar_files()
    # A config the suite set before and no longer uses, like the owner's own Dolphin.ini once the suite runs its own
    # Dolphin, gets the owner's values back
    targets = {str(Path(path)) for path, _, _ in files}
    for path, saved in list(record.items()):
        if isinstance(saved, dict) and saved.get("style") in STYLES and path not in targets:
            restore_file(path, saved)
            del record[path]
    for path, style, wanted in files:
        patch_file(path, style, wanted, record)
    if find_exe("Cemu.exe"):
        patch_cemu(find_exe("Cemu.exe"), record)
    record["on"] = True
    record["stamp"] = wanted_stamp()
    write_json(RECORD, record)


def is_applied():
    return read_json(RECORD).get("on", False)


def remove():
    record = read_json(RECORD)
    for path, saved in record.items():
        if not isinstance(saved, dict) or "style" not in saved:
            continue
        if saved["style"] == "xml":
            restore_xml(path, saved)
        elif saved["style"] == "whole":
            restore_whole(path, saved)
        else:
            restore_file(path, saved)
    for core in record.get("cores", []):
        Path(core).unlink(missing_ok=True)
    for bezel in record.get("bezels", []):
        Path(bezel).unlink(missing_ok=True)
    if record.get("bezels"):
        folder = Path(record["bezels"][0]).parent
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
    RECORD.unlink(missing_ok=True)
