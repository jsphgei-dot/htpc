# The console art RetroArch shows on the black bars, with the choice of region and a way to turn it off
import re
import threading

from suite_common import SHARE, read_json, write_json

PREFS = SHARE / "bezels.json"
REGIONS = {"american": "American", "japanese": "Japanese"}
DEFAULT_REGION = "american"
# One change at a time, since the window applies each in the background
LOCK = threading.Lock()

# Core: region: overlay, its image, scale, aspect adjust and RetroArch's aspect index (0 is 4:3, 15 is 8:7).
# EmuDeck's snes.png is the Super Famicom. The American SNES art has an 8:7 opening. The N64 has one design
_N64 = ("N64.cfg", "n64.png", "1.065000", "-0.025000", "0")
ART = {
    "Mesen": {
        "american": ("nes.cfg", "nes.png", "1.055000", "0.000000", "0"),
        "japanese": ("famicom.cfg", "famicom.png", "1.055000", "0.000000", "0"),
    },
    "Snes9x": {
        "american": ("snes87.cfg", "SNES87.png", "1.057000", "0.000000", "15"),
        "japanese": ("snes.cfg", "snes.png", "1.055000", "0.000000", "0"),
    },
    "Mupen64Plus-Next": {"american": _N64, "japanese": _N64},
}
# Only overrides showing this art follow the choice, so a bezel someone added themselves is left alone
KNOWN = {art[0].lower() for regions in ART.values() for art in regions.values()}
_OVERLAY = re.compile(r'^\s*input_overlay\s*=\s*"?([^"\r\n]*)', re.MULTILINE)


def read_prefs():
    saved = read_json(PREFS)
    region = saved.get("region")
    return {"on": saved.get("on", True) is not False, "region": region if region in REGIONS else DEFAULT_REGION}


def save_prefs(on, region):
    if region not in REGIONS:
        raise ValueError(f"unknown region {region}")
    write_json(PREFS, {"on": bool(on), "region": region})


def is_default(prefs):
    return prefs["on"] and prefs["region"] == DEFAULT_REGION


# The settings for one core. Turned off, the picture goes back to plain 4:3 with nothing beside it
def wanted(core, prefs, folder):
    if not prefs["on"]:
        return {"input_overlay_enable": "false", "aspect_ratio_index": "0"}
    overlay, _, scale, adjust, aspect = ART[core][prefs["region"]]
    keys = {
        "input_overlay": f"{str(folder).rstrip('/')}/{overlay}",
        "input_overlay_enable": "true",
        "input_overlay_auto_scale": "false",
        "input_overlay_opacity": "0.700000",
        "input_overlay_scale_landscape": scale,
        "input_overlay_aspect_adjust_landscape": adjust,
        "input_overlay_hide_in_menu": "true",
        "input_overlay_hide_when_gamepad_connected": "false",
        "aspect_ratio_index": aspect,
        "video_scale_integer": "false",
    }
    if core == "Mupen64Plus-Next":
        keys["video_crop_overscan"] = "false"
    return keys


# A content or game override beats the core override, so each one showing the suite's art has to follow the choice
def overrides(folder):
    found = []
    for path in sorted(folder.glob("*.cfg")) if folder.is_dir() else []:
        match = _OVERLAY.search(path.read_text(encoding="utf-8-sig", errors="replace"))
        if match and match.group(1).strip().replace("\\", "/").rsplit("/", 1)[-1].lower() in KNOWN:
            found.append(path)
    return found


def write_keys(path, keys):
    text = path.read_text(encoding="utf-8-sig")
    for key, value in keys.items():
        line = f'{key} = "{value}"'
        text, count = re.subn(rf"^\s*{re.escape(key)}\s*=.*$", lambda _, new=line: new, text, count=1, flags=re.MULTILINE)
        if not count:
            text = f"{text.rstrip()}\n{line}\n" if text.strip() else f"{line}\n"
    path.write_text(text, encoding="utf-8")
