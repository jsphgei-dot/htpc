# Starts an emulator from a Steam shortcut fullscreen, and with a second screen gives that screen the DS or 3DS bottom screen
# or the Wii U GamePad view while the game stays on the main one, and streams it to a phone when Phone bottom screen is
# on. Usage: play.py "<emulator exe>" [its arguments]
import os
import re
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import emulator_settings as es  # noqa: E402
import laptop_panel  # noqa: E402
import save_sync  # noqa: E402
import screens  # noqa: E402
import steam_input_check as sic  # noqa: E402
import virtual_screen  # noqa: E402
from suite_common import SHARE, read_json, write_json  # noqa: E402

STATE = SHARE / "play-split.json"
# The Lower laptop screen to 1024x768 checkbox, cleared
FULL_PANEL = virtual_screen.core.FULL_PANEL
# The save folders each emulator plays from, so only those sync before a game. Steam only counts an emulator as part of the
# game when it starts soon after Steam starts play.py (11 s did, 30 s didn't), and Steam Input gives an emulator it doesn't
# count its Desktop configuration, so the pad does nothing in it
SAVE_SETS = {
    "melonds.exe": ("melonds",),
    "dolphin.exe": ("dolphin-gc", "dolphin-wii"),
    "pcsx2-qt.exe": ("pcsx2",),
    "azahar.exe": ("azahar",),
    "cemu.exe": ("cemu",),
    "retroarch.exe": ("retroarch",),
}


# Per emulator: the fullscreen flags, the settings that split off the bottom screen, and how to tell that window apart
def emulators(exe):
    return {
        "melonds.exe": (
            ["-f"],
            [
                (
                    es.melonds_toml(exe),
                    "toml",
                    {
                        ("Instance0.Window0", "ScreenSizing"): "4",
                        ("Instance0.Window0", "ScreenLayout"): "0",
                        ("Instance0.Window1", "Enabled"): "true",
                        ("Instance0.Window1", "ScreenSizing"): "5",
                        ("Instance0.Window1", "ScreenLayout"): "0",
                    },
                )
            ],
            lambda t: t.startswith("[w2]"),
        ),
        "azahar.exe": (["-f"], [(es.azahar_ini(), "qt", {("Layout", "layout_option"): "4"})], lambda t: t.endswith("Secondary Window")),
        "cemu.exe": (["-f"], "cemu", lambda t: t.startswith("GamePad View")),
        "dolphin.exe": (["-C", "Dolphin.Display.Fullscreen=True"], [], None),
        "pcsx2-qt.exe": (["-fullscreen"], [], None),
        "retroarch.exe": (["-f"], [], None),
    }.get(Path(exe).name.lower(), ([], [], None))


# Azahar's three cameras in its settings, and the phone's camera each one shows. A camera the owner chose stays
PHONE_CAMERAS = {"inner": "front", "outer_left": "back", "outer_right": "back"}
AZAHAR_PHONE_MIC = "6"


# The settings that point Azahar at the phone's cameras, microphone and motion, which it gets from the suite's Sunshine
def phone_media(path):
    text = path.read_text(encoding="utf-8-sig") if path.exists() else ""

    def current(section, key):
        return (es.read_value(text, section, key, "qt") or "").strip('"')

    wanted = {}
    for camera, source in PHONE_CAMERAS.items():
        if current("Camera", f"camera_{camera}_name") in ("", "blank"):
            wanted.update({("Camera", f"camera_{camera}_name"): "phone", ("Camera", f"camera_{camera}_config"): source})
    # Azahar can save the number in a form only Qt reads, but always says whether it is the default
    if all(current("Audio", f"{key}\\default") != "false" for key in ("input_type", "input_device")):
        wanted[("Audio", "input_type")] = AZAHAR_PHONE_MIC
    motion = "profiles\\1\\motion_device"
    # Azahar can save its mouse motion as if someone chose it so that counts as no choice
    if (current("Controls", motion) or "engine:motion_emu").startswith("engine:motion_emu"):
        wanted[("Controls", motion)] = "engine:cemuhookudp"
        wanted.update(es.azahar_profile_count(path))
    return wanted


# melonDS takes the phone's microphone only in the suite's patched build (melonds-htpc), as the Phone device under External
# input. Another input type the owner chose stays
def melonds_phone_mic(path):
    import suite_core as core

    if "-htpc" not in core.Release.installed(core.BY_KEY["melonds"]):
        return {}
    text = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    if (es.read_value(text, "Mic", "InputType", "toml") or "1") != "1":
        return {}
    return {("Mic", "InputType"): "1", ("Mic", "Device"): '"Phone"'}


# Cemu takes the phone's microphone for the GamePad only in the suite's patched build (cemu-htpc), as the Phone device.
# A microphone the owner chose stays. Gives the settings text and what to put back
def cemu_phone_mic(text):
    import suite_core as core

    old = es.xml_get(text, "InputDevice")
    if old or "-htpc" not in core.Release.installed(core.BY_KEY["cemu"]):
        return text, {}
    text = re.sub(r"\n?[ \t]*<InputDevice\s*/>", "", text, count=1)
    line = f"<InputDevice>{CEMU_PHONE_MIC}</InputDevice>"
    if old is not None:
        text = es.xml_set(text, "InputDevice", CEMU_PHONE_MIC)
    elif "<Audio>" in text:
        text = text.replace("<Audio>", f"<Audio>\n        {line}", 1)
    else:
        text = text.replace("</content>", f"    <Audio>\n        {line}\n    </Audio>\n</content>", 1)
    return text, {"InputDevice": old}


CEMU_PHONE_MIC = "phone"
CEMU_NEW = '<?xml version="1.0" encoding="UTF-8"?>\n<content>\n</content>\n'


# What a game streaming to the phone takes from it, by emulator
PHONE_MEDIA = {"azahar.exe": phone_media, "melonds.exe": melonds_phone_mic}


# On the virtual screen, which only the phone shows, the bottom screen is a second copy, so the main screen keeps the
# layout with both screens, as on Linux
HYBRID = {
    "melonds.exe": {("Instance0.Window0", "ScreenSizing"): "3", ("Instance0.Window0", "ScreenLayout"): "3"},
    "azahar.exe": {("Layout", "secondary_display_layout"): "2"},
}
# With both screens on the phone, the second window stacks the top screen over the bottom one
STACKED = {
    "melonds.exe": {("Instance0.Window1", "ScreenSizing"): "0"},
    "azahar.exe": {("Layout", "secondary_display_layout"): "5"},
}


def hybrid(exe, files, both=False):
    name = Path(exe).name.lower()
    if name not in HYBRID or files == "cemu":
        return files
    # Azahar's own layout setting stays as the owner has it
    extra = {**HYBRID[name], **(STACKED[name] if both else {})}
    return [(path, style, {**({} if name == "azahar.exe" else wanted), **extra}) for path, style, wanted in files]


# A Wii U game's GamePad screen is a full 16:9 screen, not a small DS or 3DS one
def gamepad_screen(exe):
    return Path(exe).name.lower() == "cemu.exe"


# The virtual screen a game needs: upright for both screens on the phone, whatever screens the PC has, landscape for the
# bottom screen on a PC with one screen, or None. A Wii U game always shows its GamePad screen alone, at 16:9
def virtual_size(exe, args, alone):
    import suite_core as core

    game = next((Path(a).name for a in reversed(args) if not a.startswith("-")), "")
    if Path(exe).name.lower() in STACKED and core.wants_both(game):
        return virtual_screen.TALL
    if not alone:
        return None
    return virtual_screen.WIDE if gamepad_screen(exe) else virtual_screen.SIZE


def split(exe, files):
    record = {}
    if files == "cemu":
        path = es.cemu_dir(exe) / "settings.xml"
        text = path.read_text(encoding="utf-8-sig") if path.exists() else CEMU_NEW
        keys = {"open_pad": es.xml_get(text, "open_pad")}
        text = es.xml_set(text, "open_pad", "true")
        if phone_on():
            text, mic = cemu_phone_mic(text)
            keys.update(mic)
        record[str(path)] = {"style": "xml", "keys": keys, "created": not path.exists()}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    else:
        for path, style, wanted in files:
            es.patch_file(path, style, wanted, record)
            media = PHONE_MEDIA.get(Path(exe).name.lower())
            if media and phone_on():
                es.patch_file(path, style, media(path), record)
    write_json(STATE, record)


# With one screen the layout stays, and Azahar, melonDS and Cemu still get what they take from the phone
def phone_only(exe, files):
    if files == "cemu":
        if not phone_on():
            return
        path = es.cemu_dir(exe) / "settings.xml"
        text, mic = cemu_phone_mic(path.read_text(encoding="utf-8-sig") if path.exists() else CEMU_NEW)
        if mic:
            created = not path.exists()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            write_json(STATE, {str(path): {"style": "xml", "keys": mic, "created": created}})
        return
    media = PHONE_MEDIA.get(Path(exe).name.lower())
    if not media or not phone_on():
        return
    record = {}
    for path, style, _ in files:
        es.patch_file(path, style, media(path), record)
    write_json(STATE, record)


# Whether games show their bottom screen on the phone
def phone_on():
    import suite_core as core

    return core.SUNSHINE_APP.exists() and (core.SUNSHINE_CONFIG / "sunshine.conf").exists() and not core.PHONE_OFF.exists()


# The screen the phone shows for a dual screen game: the second one, or the only one, which then holds both game screens
def phone_rect(match, shown):
    if match is None or not shown:
        return None
    return shown[1] if len(shown) > 1 else shown[0]


# Puts the single screen settings back, also after a run that was killed before it could
def unsplit():
    record = read_json(STATE)
    for path, saved in record.items():
        (es.restore_xml if saved["style"] == "xml" else es.restore_file)(path, saved)
    STATE.unlink(missing_ok=True)


# Keeps the bottom screen window covering the second screen while the emulator settles, since games resize it as they load
# On the virtual screen, melonDS's menu bar goes above the top edge: it hides the bar only in its own full screen (BUG-79)
MENU_BAR = {"melonds.exe": 25}


def place(pids, match, rect, stop, bar=0):
    hwnd = screens.wait_window(pids, match, timeout=120)
    steady = 0
    if hwnd:
        screens.plain(hwnd)
    while hwnd and not stop.is_set() and steady < 20:
        above = round(bar * screens.scale(hwnd)) if bar else 0
        wanted = (rect[0], rect[1] - above, rect[2], rect[3] + above)
        if screens.window_rect(hwnd) != wanted:
            screens.cover(hwnd, wanted)
            steady = 0
        else:
            steady += 1
        time.sleep(0.5)


# Where a game window belongs on the main screen, or None when it's fine where it is. One at least as big as the screen, or
# a borderless one covering nearly all of it, was meant to be fullscreen and is put exactly on it, since an emulator can go
# fullscreen from a window it saved off to one side (melonDS once came up at 0,1 and 1360x726 on a 1360x768 screen, with
# the taskbar showing below it), and a smaller one partly off the screen moves back inside it
NEARLY = 0.9


def placement(rect, screen, framed=True):
    x, y, width, height = rect
    left, top, screen_width, screen_height = screen
    if rect == screen:
        return None
    if (width >= screen_width and height >= screen_height) or (not framed and width >= screen_width * NEARLY and height >= screen_height * NEARLY):
        return "cover", screen
    width, height = min(width, screen_width), min(height, screen_height)
    fitted = (min(max(x, left), left + screen_width - width), min(max(y, top), top + screen_height - height), width, height)
    return None if fitted == rect else ("move", fitted)


# Keeps every emulator window on the main screen while the game settles, since games resize their windows as they load
# The bottom screen window that place() puts on a second screen is skipped
SETTLE_CHECKS = 20


def settle(pids, skip, screen, stop, wait=120):
    end, steady, seen = time.monotonic() + wait, 0, False
    while not stop.is_set() and steady < SETTLE_CHECKS:
        moved = False
        for hwnd, title in screens.windows(pids):
            if (skip and skip(title)) or screens.minimized_or_maximized(hwnd):
                continue
            seen = True
            where = placement(screens.window_rect(hwnd), screen, screens.framed(hwnd))
            if where:
                (screens.cover if where[0] == "cover" else screens.move)(hwnd, where[1])
                moved = True
        if not seen and time.monotonic() > end:
            return
        steady = steady + 1 if seen and not moved else 0
        time.sleep(0.5)


# Windows doesn't let a new program take the focus from a window someone used moments ago (a terminal a test was started
# from on 4 November 2026 kept it, and melonDS opened behind it). Steam only gives the controller to the focused game, so
# once the emulator's main window shows, it's brought to the front, a few times if something keeps the focus
def take_focus(pids, skip, stop, session, wait=180, tries=5):
    end = time.monotonic() + wait
    while not stop.is_set() and time.monotonic() < end:
        main = next((h for h, title in screens.windows(pids) if not (skip and skip(title)) and not screens.minimized_or_maximized(h)), None)
        if main:
            break
        stop.wait(0.5)
    else:
        return
    for attempt in range(1, tries + 1):
        if stop.is_set():
            return
        _, pid = screens.foreground()
        if pid in pids:
            if attempt > 1:
                session.note(f"{session.name} has the focus after {attempt - 1} tr{'y' if attempt == 2 else 'ies'}")
            return
        session.note(f"{screens.process_name(pid) or 'nothing'} has the focus, so {session.name} is brought to the front")
        screens.bring_to_front(main)
        stop.wait(1)
    session.note(f"{session.name} couldn't take the focus after {tries} tries")


# The phone bottom screen: while the game runs, the suite's Sunshine streams the second screen, where place() put the
# bottom screen, or the only screen, to Moonlight HTPC on the phone, and the pairing QR code shows over the game. Like
# ds-phone-screen on Linux. It starts after the emulator, so loading the suite's code never holds up Steam attaching to
# the game. Sunshine sends touch on the phone to the screen it captures, so touch needs no mapping here
def phone_stream(exe, rect, stop, session):
    import suite_core as core

    if not phone_on():
        return
    name = screens.device_name(rect)
    if not name:
        session.note(f"no screen name for {rect}, so the bottom screen isn't streamed to the phone")
        return
    # A Sunshine left on for its page (Open Sunshine page in the suite) holds the ports, so it makes way. Only the suite's
    # own, found by where its program is
    for pid, path in core.windows_sunshines():
        if core._own_sunshine_path(path):
            core.run(["taskkill", "/PID", str(pid), "/F"])
            session.note(f"stopped the suite's Sunshine (PID {pid}) left on for its page")
    lines = [f"output_name = {name}"]
    # Sunshine hands the phone motion to Azahar and Cemu itself since a pad it makes could take a player
    lines += ["controller = disabled", f"phone_motion_port = {es.MOTION_PORT}"]
    import phone_hotspot

    # Phones already paired learn the PC's own WiFi network from Sunshine, so joining it needs no new QR code
    if phone_hotspot.wanted() and phone_hotspot.ready():
        lines += [f"hotspot_file = {phone_hotspot.SETTINGS}", f"hotspot_address = {phone_hotspot.ADDRESS}"]
    conf = core.SUNSHINE_CONFIG / "run.conf"
    conf.write_text((core.SUNSHINE_CONFIG / "sunshine.conf").read_text(encoding="utf-8") + "".join(f"{line}\n" for line in lines), encoding="utf-8")
    import motion_server

    # The controller motion server makes way, and comes back with the game's end even if this process is killed
    if not motion_server.pause_for(os.getpid()):
        session.note(f"port {es.MOTION_PORT} stayed taken, so the phone's motion may not reach the game")
    sun = core.start_sunshine(conf)
    job = screens.tie_to_me(sun._handle)  # noqa: F841 kept open so Windows ends Sunshine with this process
    session.note(f"Sunshine (PID {sun.pid}) streams {name} {rect[2]}x{rect[3]} to the phone")
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    code = subprocess.Popen([str(pythonw if pythonw.exists() else sys.executable), str(Path(__file__).with_name("htpc_suite.py")), "--pair-code"])
    code_job = screens.tie_to_me(code._handle)  # noqa: F841 the code lasts as long as the game, and no longer
    # The PC's own WiFi network for the phone (the Mobile hotspot), up once the game's download is done and down with the game
    hotspot = threading.Thread(target=guarded, args=(phone_hotspot.run_for_game, session, stop, session.note), daemon=True)
    hotspot.start()
    stop.wait()
    hotspot.join(60)
    if code.poll() is None:
        code.terminate()
    core.stop_sunshine(sun)
    motion_server.resume()
    session.note(f"Sunshine stopped with the game (exit {sun.returncode})")


# Steam starts play.py, which has no window, so Resume game in Big Picture has nothing to hand the focus back to and the
# emulator stays behind. Whenever the focus leaves Steam for anything but the emulator, its main window comes back to the front
STEAM = {"steam.exe", "steamwebhelper.exe"}


def refocus(pids, skip, stop):
    from_steam = False
    while not stop.is_set():
        hwnd, pid = screens.foreground()
        if pid in pids:
            from_steam = False
        elif screens.process_name(pid) in STEAM:
            from_steam = True
        elif from_steam:
            main = next((h for h, title in screens.windows(pids) if not (skip and skip(title)) and not screens.minimized_or_maximized(h)), None)
            if main:
                screens.bring_to_front(main)
            from_steam = False
        stop.wait(0.5)


# The emulator gets its environment passed explicitly. Steam's gameprocess_log showed it counting the emulator as part of
# the game only then (melonDS on 3 November 2026, and the Cemu launches before it that inherited it were never tracked),
# and an untracked emulator gets Steam Input's Desktop configuration whenever it has the focus, so the pad does nothing
# in it. SDL is also told to keep pad input when the emulator isn't the active window; Steam Input sends the pad to Steam
# itself while its menu is open, so the game never sees menu presses
#
# SDL's Raw Input pad driver is off too. On 4 November 2026 it hung Azahar 0.12 s into starting, before any window, on
# every launch and even started by hand, while SDL_JOYSTICK_RAWINPUT=0 let it start at once. It only adds separate
# triggers for Xbox pads, which SDL reads through XInput without it, and Steam Input's virtual pads come through XInput
def launch_env():
    return {**os.environ, "SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS": "1", "SDL_JOYSTICK_RAWINPUT": "0"}


# A save sync problem is written to its log and never keeps a game from starting or closing
def sync_saves(step):
    try:
        step()
    except Exception as e:  # noqa: BLE001
        save_sync.log(f"sync around a game failed: {e}")


# Follows the session for steam_input_check once a second. An emulator whose windows are all gone (L3 + R3 closes the
# focused one) but that keeps running would keep Steam showing the game as playing, so it's ended after a while
def watch(proc, session, stop):
    while not stop.is_set():
        try:
            session.sample()
            if proc.poll() is None and session.windowless() > sic.LINGER:
                session.note(f"{session.name} has had no window for {sic.LINGER}s but is still running, so play.py ends it")
                proc.terminate()
                return
            if proc.poll() is None and session.never_shown() > sic.NO_WINDOW_END:
                session.note(f"{session.name} never showed a window in {sic.NO_WINDOW_END}s, so it's stuck and play.py ends it")
                proc.terminate()
                return
        except Exception as e:  # noqa: BLE001 logging must never stop the game
            session.note(f"watching failed: {e!r}")
        stop.wait(1)


# Runs a side job of the launch, writing its failure to the log, since a side job must never stop the game
def guarded(job, session, *args):
    try:
        job(*args)
    except Exception as e:  # noqa: BLE001
        session.note(f"{job.__name__} failed: {e!r}")


def after_game(session, only):
    if not save_sync.ON.exists():
        return
    started = time.monotonic()
    if save_sync.hand_off_after_game(only):
        session.note(f"the tray took the save sync after the game ({time.monotonic() - started:.1f}s), so Steam can end the session now")
    else:
        session.note("the tray didn't take the save sync after the game, so it runs here and Steam shows the game as playing until it finishes")
        sync_saves(lambda: save_sync.after_game(only))
        session.note(f"save sync after the game took {time.monotonic() - started:.1f}s")


# Steam only attaches to a program that starts running within about 11 s of the game's launch (10 s did and 15 s didn't
# on 4 November 2026, and one made at once but kept paused for 47 s wasn't, though the overlay loaded into it), and an
# emulator it hasn't attached to gets the Desktop layout, so the pad does nothing in melonDS. So the save sync before a
# game has to be quick (see save_sync.before_game)
GAME_LOOK = 8
# How long a starting game slows the copies already running, so its first reads and its own copy go first
LAUNCH_HOLD = 60


# The game file in the Emulation folder, or None
def game_file(args):
    return next((a for a in reversed(args) if Path(a).is_relative_to(Path.home() / "Emulation")), None)


# The game file when it isn't there, or None. A share too busy to answer within GAME_LOOK seconds starts the game
# anyway, since Steam attaches only to a game that starts within about 11 s
def missing_game(args, note=None):
    game = game_file(args)
    if not game:
        return None
    found = []
    t = threading.Thread(target=lambda: found.append(os.path.exists(game)), daemon=True)
    t.start()
    t.join(GAME_LOOK)
    if not found:
        if note:
            note(f"the share didn't answer for {game} within {GAME_LOOK}s, so the game starts without checking it's there")
        return None
    return None if found[0] else game


# Slows the other copies from the share for LAUNCH_HOLD seconds, through share_priority's notes
def hold_share(game, note):
    import share_priority

    job = share_priority.Job(share_priority.PLAYING, f"the start of {Path(game).stem}")
    job.__enter__()
    timer = threading.Timer(LAUNCH_HOLD, job.__exit__)
    timer.daemon = True
    timer.start()
    note(f"other copies from the share slow down for {LAUNCH_HOLD}s while the game starts")
    return job


# The link behind a missing game when a scan of the connected share confirms the game is gone, or None
def gone_link(game):
    import rom_links

    found = []

    def look():
        try:
            found.append(rom_links.dead_link(rom_links.load(rom_links.DEFAULT_CONFIG), game))
        except (OSError, ValueError):
            pass

    t = threading.Thread(target=look, daemon=True)
    t.start()
    t.join(GAME_LOOK)
    return found[0] if found else None


def run(exe, args, session):
    if game_file(args):
        hold_share(game_file(args), session.note)
    game = missing_game(args, session.note)
    link = gone_link(game) if game else None
    if link:
        session.issue(
            "game_missing",
            "This game is no longer in the shared ROM folder.",
            [
                "Remove the link to back up its saves and Steam details first. Your saves stay where they are.",
                "Keep the link if the game is coming back.",
            ],
            remove_link=link,
        )
        return 1
    if game:
        session.issue(
            "game_missing",
            f"The game file can't be reached, so it may be on a shared ROM folder that isn't connected right now: {game}",
            [
                "Check that the PC sharing the ROM folder is on and connected.",
                "In the HTPC Suite tray app, press Restart services, then start the game again.",
            ],
        )
        return 1
    unsplit()
    laptop_panel.put_back()
    flags, files, match = emulators(exe)
    # Asked for before the save sync, so both take their time at once
    count = len(screens.screens()) if match is not None else 0
    phone = bool(count and phone_on())
    panel = phone and laptop_panel.free()
    virtual = virtual_screen.start(session.note, lambda: virtual_size(exe, args, count == 1 and not panel)) if phone else None
    try:
        return play(exe, args, session, flags, files, match, virtual, panel)
    finally:
        laptop_panel.put_back()
        if virtual:
            virtual.close()


def play(exe, args, session, flags, files, match, virtual, panel=False):
    started, report = time.monotonic(), []
    # The game is the last argument naming a file, so save sync can check only that game's saves
    game = next((a for a in reversed(args) if not a.startswith("-") and Path(a).suffix), None)
    sync_saves(lambda: report.append(save_sync.before_game(os.getpid(), SAVE_SETS.get(Path(exe).name.lower()), game)))
    session.sync_seconds = time.monotonic() - started if save_sync.ON.exists() else None
    late = bool(report and report[0] and report[0].get("late"))
    session.note(
        "save sync before the game "
        + (f"took {session.sync_seconds:.1f}s" if session.sync_seconds is not None else "is off")
        + (f", stopped at its {save_sync.GAME_DEADLINE}s limit so Steam still attaches, and the rest syncs after the game" if late else "")
    )
    if report and report[0] and report[0].get("hold"):
        session.note("the game's saves aren't on this PC yet, so it doesn't start")
        return 1
    # The phone's screen is the virtual one even beside a second real one
    beside = screens.named_rect(virtual.name) if virtual and virtual.wait() else None
    shown = screens.screens()
    # Beside a TV the laptop screen is the bottom screen, unless the phone shows both
    # The GamePad screen keeps the laptop screen at its full resolution
    lit = laptop_panel.show(FULL_PANEL.exists() or gamepad_screen(exe), session.note) if panel and not beside else None
    if lit:
        shown = screens.screens()
    if beside or lit:
        shown = [shown[0], beside or lit]
    both = bool(beside and virtual.size == virtual_screen.TALL)
    two = match is not None and len(shown) > 1
    session.note(
        f"screens {shown}"
        + (
            f", {'both screens' if both else 'bottom screen'} split onto the {'virtual' if beside else 'laptop' if lit else 'second'} one"
            if two
            else ""
        )
    )
    if beside:
        files = hybrid(exe, files, both)
    if two:
        split(exe, files)
    elif phone_rect(match, shown):
        phone_only(exe, files)
    args = [f for f in flags if f not in args] + args
    delay = sic.take_test_delay()
    if delay:
        session.note(f"TEST: waiting {delay}s before starting {session.name}, as steam_input_check.py test asked")
        time.sleep(delay)
    try:
        proc = subprocess.Popen([exe] + args, cwd=os.getcwd(), env=launch_env())
        session.started(proc.pid)
        job = screens.tie_to_me(proc._handle)  # noqa: F841 kept open so Windows ends the emulator with this process
        stop = threading.Event()
        phone = None
        if two:
            bar = MENU_BAR.get(Path(exe).name.lower(), 0) if beside or lit else 0
            threading.Thread(target=place, args=({proc.pid}, match, shown[1], stop, bar), daemon=True).start()
        rect = phone_rect(match, shown)
        if rect:
            phone = threading.Thread(target=guarded, args=(phone_stream, session, exe, rect, stop, session), daemon=True)
            phone.start()
        if shown:
            threading.Thread(target=settle, args=({proc.pid}, match if two else None, shown[0], stop), daemon=True).start()
        threading.Thread(target=take_focus, args=({proc.pid}, match if two else None, stop, session), daemon=True).start()
        threading.Thread(target=refocus, args=({proc.pid}, match if two else None, stop), daemon=True).start()
        threading.Thread(target=watch, args=(proc, session, stop), daemon=True).start()
        code = proc.wait()
        stop.set()
        session.exited(code)
        if phone:
            phone.join(15)
    finally:
        unsplit()
        laptop_panel.put_back()
        after_game(session, SAVE_SETS.get(Path(exe).name.lower()))
    return code


def main(argv):
    screens.real_pixels()
    exe, args = argv[0], argv[1:]
    session = sic.Session(exe, args, probe=sic.Probe())
    session.start()
    code, failed = None, None
    try:
        code = run(exe, args, session)
        return code
    except BaseException as e:
        failed = "".join(traceback.format_exception(e)).strip().replace("\n", " | ")
        raise
    finally:
        session.finish(code, failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
