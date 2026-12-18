# Records everything about a game started by play.py, to find out when Steam Input doesn't reach the emulator and why
#   play.log                  every step of every session, with the seconds since play.py started
#   steam-input.log           one line per session (attached or not, the controller layout Steam used, the timings) and
#                             a line for each issue with its next steps
#   steam-input-events.jsonl  the issues to show, which the tray turns into a notification and a banner over the game
#
# What Steam's own logs (logs\gameprocess_log.txt and logs\controller.txt in the Steam folder) showed up to 4 November 2026:
# * Steam lists each process it counts as part of a game: "AppID <game id> adding PID <pid> as a tracked process". play.py
#   always is. The emulator only sometimes is: melonDS in 2 of 9 launches, both started 11 s after play.py, and Cemu never
# * Steam names the controller layout it switches to: "Queueing activation for controller: 0 app: <id>", where the id is
#   the shortcut's appid as a signed number for the game's own layout, 413080 for Desktop, 443510 or 769 for Steam's menus
# * Pokemon White: melonDS not tracked, and the Desktop layout came on while it had the focus, so the pad did nothing.
#   Mario Kart DS: melonDS tracked, the game's own layout, and the pad worked
# * Kirby 64 in Cemu worked though Cemu was never tracked, since Cemu reads the pad through XInput (see SDL_READERS)
import datetime
import json
import os
import re
import sys
import threading
import time
from pathlib import Path, PureWindowsPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
from suite_common import LOCALAPPDATA, SHARE, WINDOWS, read_json, write_json  # noqa: E402

PLAY_LOG = SHARE / "play.log"
RESULTS = SHARE / "steam-input.log"
EVENTS = SHARE / "steam-input-events.jsonl"
SESSION = SHARE / "play-session.json"
L3R3_LOG = LOCALAPPDATA / "l3r3-quit" / "l3r3-quit.log"
# The YouTube TV kiosk keeps its own error log and the tray shows each new error as a banner
KIOSK_ERRORS = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "youtube-tv-kiosk" / "errors.jsonl"
KIOSK_STEPS = [
    "In the HTPC Suite tray app, press Update now or switch the YouTube TV kiosk off and on again.",
    "Then start YouTube TV again.",
]
LOG_BYTES = 2_000_000

DESKTOP = 413080
LAYOUTS = {DESKTOP: "Desktop", 443510: "Big Picture", 769: "Steam menus"}
# melonDS and Azahar read pads through SDL, which only got input through the layout Steam applied to the game. The other
# emulators are set to read XInput (emulator_settings.py), which reaches the controller whatever layout Steam is on
SDL_READERS = {"melonds.exe", "azahar.exe"}
# Steam lists a process it counts within a second or two of it starting, so one still missing after this long never is
TRACK_GRACE = 20
# Seconds an emulator can have no window left before it counts as closed (L3 + R3 closes its window) but still running
LINGER = 20
# Seconds an emulator's window can be open before never having had the focus counts as an issue
FOCUS_GRACE = 30
# Steam passes through the Desktop layout for a moment as a game opens, so only staying on it this long counts as an issue
DESKTOP_GRACE = 5
# An emulator with no window this long after starting is probably stuck (Azahar hung 0.23 s into starting on 4 November
# 2026, with no window, so L3 + R3 couldn't close it and Big Picture sat on its launch screen, whose "B to abort" never
# reached Steam while another window had the focus). play.py ends it at NO_WINDOW_END, which clears that screen. Every
# emulator here shows its first window within 1 to 7 s of starting
NO_WINDOW = 45
NO_WINDOW_END = 120
# Popup titles. Anything not listed is about the controller, so it's a Steam Input issue
TITLES = {"no_window": "Game stuck starting", "never_focused": "Game behind another window", "game_missing": "Couldn't start"}
PAD_EVERY = 5
STEAM_ENV = re.compile(r"^(steam|sdl_)", re.I)
SECRET = re.compile(r"token|key|pass|secret|auth", re.I)

_write = threading.Lock()


def append(path, text):
    with _write:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size > LOG_BYTES:
                path.replace(path.with_name(path.name + ".old"))
            with open(path, "a", encoding="utf-8") as f:
                f.write(text + "\n")
        except OSError:
            pass


def stamp():
    return f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S.%f}"[:-3]


def steam_dir():
    if WINDOWS:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                return Path(winreg.QueryValueEx(k, "SteamPath")[0])
        except OSError:
            return Path(r"C:\Program Files (x86)\Steam")
    return Path.home() / ".steam/steam"


# The new lines of a log since the last look, starting from its end when made, so only this session's lines are read
class Tail:
    def __init__(self, path):
        self.path = Path(path)
        self.pos = self.size()
        self.rest = ""

    def size(self):
        try:
            return self.path.stat().st_size
        except OSError:
            return 0

    def lines(self):
        size = self.size()
        if size < self.pos:
            self.pos, self.rest = 0, ""  # Steam started the log again
        if size == self.pos:
            return []
        try:
            with open(self.path, "rb") as f:
                f.seek(self.pos)
                data = f.read(size - self.pos)
        except OSError:
            return []
        self.pos = size
        parts = (self.rest + data.decode("utf-8", "replace")).split("\n")
        self.rest = parts.pop()
        return [p.rstrip("\r") for p in parts]


STEAM_LINE = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] (.*)$")
TRACKED = re.compile(r"^AppID (\d+) adding PID (\d+) as a tracked process")
UNTRACKED = re.compile(r"^AppID (\d+) no longer tracking PID (\d+), exit code (-?\d+)")
ACTIVATION = re.compile(r"^Queueing activation for controller: (\d+) app: (-?\d+)")
STOPPED = re.compile(r"^Remove (-?\d+) from running list")


def steam_text(line):
    m = STEAM_LINE.match(line)
    return m[2] if m else line


# The id Steam's controller log uses for a game: a shortcut's 64 bit game id carries its appid in the top 32 bits, which
# the controller log writes as a signed number (game id 9508070012892479488 is app -2081197235)
def layout_id(gameid):
    gameid = int(gameid)
    if gameid < 1 << 32:
        return gameid
    appid = gameid >> 32
    return appid - (1 << 32) if appid >= 1 << 31 else appid


def game_name(args):
    for a in args:
        p = PureWindowsPath(a)
        if p.suffix and not a.startswith("-"):
            return p.parent.name if p.name.lower() == "title.tmd" else p.stem
    return ""


def pid_alive(pid):
    import save_sync

    return bool(pid) and save_sync.pid_alive(pid)


# What the session looks at on the system, kept apart so tests can stand in for it
class Probe:
    def __init__(self):
        import screens

        self.screens = screens

    def foreground(self):
        return self.screens.foreground()[1]

    def process_name(self, pid):
        return self.screens.process_name(pid)

    def windows(self, pids):
        return [title for _, title in self.screens.windows(pids)]

    # XInput slots with a controller in them. Steam Input's virtual pads take slots too while a game has its layout
    def pads(self):
        import ctypes

        state = (ctypes.c_byte * 16)()
        try:
            xinput = ctypes.windll.xinput1_4
        except OSError:
            return None
        return [n for n in range(4) if xinput.XInputGetState(n, state) == 0]


class Session:
    def __init__(self, exe, args, probe=None, steam_logs=None, clock=time.monotonic, env=None):
        self.clock = clock
        self.t0 = clock()
        self.exe = str(exe)
        self.args = list(args)
        self.emulator = Path(exe).name.lower()
        self.name = Path(exe).stem
        self.game = game_name(args) or self.name
        self.id = f"{datetime.datetime.now():%m%d-%H%M%S}-{os.getpid()}"
        self.probe = probe
        self.env = os.environ if env is None else env
        logs = Path(steam_logs) if steam_logs else steam_dir() / "logs"
        self.process_log, self.controller_log, self.l3r3_log = Tail(logs / "gameprocess_log.txt"), Tail(logs / "controller.txt"), Tail(L3R3_LOG)
        self.my_pids = {os.getpid(), os.getppid()}
        try:
            self.gameid = int(self.env.get("SteamGameId", "")) or None
        except ValueError:
            self.gameid = None
        self.emu_pid = None
        self.spawned = None
        self.sync_seconds = None
        self.tracked = None
        self.layouts = []
        # Each controller's layout right now and when Steam switched it there
        self.layout_now = {}
        self.focused = False
        self.focus_since = 0
        self.focus_owner = None
        self.focus_seen = None
        self.window_at = None
        self.titles = ()
        self.windowless_since = None
        self.pads = None
        self.samples = 0
        self.seen = set()
        self.issues = {}
        self.exit_code = None
        self.emulator_exit = None
        self.ended = False

    def elapsed(self):
        return self.clock() - self.t0

    def note(self, text):
        append(PLAY_LOG, f"{stamp()} [{self.id}] +{self.elapsed():6.1f}s {text}")

    def sdl(self):
        return self.emulator in SDL_READERS

    # Logs how the game was started, and a session before it that never finished (play.py ended from outside)
    def start(self):
        before = read_json(SESSION)
        if before and before.get("pid") != os.getpid() and not pid_alive(before.get("pid")):
            text = (
                f"the session before ({before.get('game')}, {before.get('id')}) never finished: play.py was ended from "
                "outside before it could log the end, such as by Stop in Steam, a crash or the PC turning off"
            )
            self.note(text)
            append(RESULTS, f"{stamp()} {before.get('game')} ({before.get('emulator')}): {text}")
        write_json(SESSION, {"id": self.id, "pid": os.getpid(), "game": self.game, "emulator": self.name, "since": time.time()})
        self.note(f"=== {self.game} in {self.name} ===")
        self.note(f"command: {self.exe} {' '.join(self.args)}")
        self.note(
            f"play.py PID {os.getpid()}, parent PID {os.getppid()}"
            + (f" ({self.probe.process_name(os.getppid())})" if self.probe else "")
            + f", python {sys.executable}"
        )
        self.note(f"working folder {os.getcwd()}")
        # Steam's device lists run to thousands of characters, so long values are cut. SDL_GAMECONTROLLER_IGNORE_DEVICES is
        # how Steam tells SDL programs like melonDS to leave the real pad to Steam Input and read only its virtual one
        env = {
            k: ("(hidden)" if SECRET.search(k) else v if len(v) <= 120 else f"{v[:100]}... ({len(v)} characters)")
            for k, v in self.env.items()
            if STEAM_ENV.match(k)
        }
        self.note(
            "Steam and SDL settings passed in: "
            + (json.dumps(env, sort_keys=True) if env else "none, so Steam didn't start this or the launch went through something that dropped them")
        )
        self.note(
            f"{self.name} reads pads through "
            + (
                "SDL, so it only gets the controller through Steam Input's layout"
                if self.sdl()
                else "XInput, so it gets the controller on any layout"
            )
        )
        if self.gameid:
            self.note(f"Steam game id {self.gameid}, controller layout id {layout_id(self.gameid)}")

    def started(self, pid):
        self.emu_pid = pid
        self.spawned = self.elapsed()
        write_json(SESSION, {**read_json(SESSION), "emulator_pid": pid})
        self.note(
            f"{self.name} started as PID {pid}, {self.spawned:.1f}s after play.py"
            + (f" (the save sync before it took {self.sync_seconds:.1f}s)" if self.sync_seconds is not None else "")
        )

    # Steam goes back to the Desktop layout once the emulator closes, which is no issue
    def exited(self, code):
        self.focused = False
        self.emulator_exit = self.elapsed()
        self.note(f"{self.name} exited with code {code}")

    def poll(self):
        for line in self.process_log.lines():
            self.process_line(steam_text(line))
        for line in self.controller_log.lines():
            self.controller_line(steam_text(line))
        for line in self.l3r3_log.lines():
            if line.strip():
                self.note(f"L3 + R3 helper: {line.split('  ', 1)[-1].strip()}")

    def process_line(self, text):
        m = TRACKED.match(text)
        if m:
            gameid, pid = int(m[1]), int(m[2])
            if self.gameid is None and pid in self.my_pids:
                self.gameid = gameid
                self.note(f"Steam game id {gameid} (from its process log), controller layout id {layout_id(gameid)}")
            if pid == self.emu_pid and self.tracked is None:
                self.tracked = self.elapsed()
                self.note(f"Steam attached to {self.name} (PID {pid}) {self.tracked - (self.spawned or 0):.1f}s after it started")
            elif gameid == self.gameid:
                self.note(f"Steam counts PID {pid} as part of the game")
            return
        m = UNTRACKED.match(text)
        if m and int(m[1]) == self.gameid:
            self.note(f"Steam stopped counting PID {m[2]} (exit code {m[3]})")
            return
        m = STOPPED.match(text)
        if m and self.gameid and int(m[1]) == layout_id(self.gameid):
            self.ended = True
            self.note("Steam ended the game session")

    def controller_line(self, text):
        m = ACTIVATION.match(text)
        if m:
            app = int(m[2])
            ours = self.gameid and app == layout_id(self.gameid)
            name = "the game's own" if ours else LAYOUTS.get(app, f"app {app}'s")
            self.layouts.append((self.elapsed(), app, self.focused))
            self.layout_now[m[1]] = (app, self.elapsed())
            self.note(f"Steam switched controller {m[1]} to {name} layout" + (f" while {self.name} had the focus" if self.focused else ""))
            return
        # Anything else about this game, or about Steam Input going on or off, once per session
        ids = {str(layout_id(self.gameid)), str(self.gameid >> 32)} if self.gameid and self.gameid >= 1 << 32 else set()
        key = re.sub(r"\d+", "#", text)
        if key not in self.seen and (any(i in text for i in ids) or re.search(r"steam input|disabled|unsupported|failed", text, re.I)):
            self.seen.add(key)
            self.note(f"Steam controller log: {text}")

    # Called about once a second while the emulator runs
    def sample(self):
        self.samples += 1
        pids = {self.emu_pid} if self.emu_pid else set()
        if self.probe and self.emulator_exit is None:
            fg = self.probe.foreground()
            focused = fg in pids
            owner = self.name if focused else (self.probe.process_name(fg) or f"PID {fg}")
            if owner != self.focus_owner:
                self.note(f"focus on {owner}")
                self.focus_owner = owner
            if focused and not self.focused:
                self.focus_since = self.elapsed()
            self.focused = focused
            if focused and self.focus_seen is None:
                self.focus_seen = self.elapsed()
            titles = tuple(sorted(self.probe.windows(pids))) if pids else ()
            if titles != self.titles:
                self.note(f"{self.name} windows: " + (", ".join(repr(t) for t in titles) or "none"))
                self.titles = titles
            if titles and self.window_at is None:
                self.window_at = self.elapsed()
                self.note(f"{self.name} showed its first window {self.window_at - (self.spawned or 0):.1f}s after it started")
            if titles:
                self.windowless_since = None
            elif self.window_at is not None and self.windowless_since is None:
                self.windowless_since = self.elapsed()
            if self.samples % PAD_EVERY == 1:
                pads = self.probe.pads()
                if pads != self.pads:
                    self.note(
                        "XInput controllers in slots " + (", ".join(str(p + 1) for p in pads) if pads else "none")
                        if pads is not None
                        else "XInput can't be read"
                    )
                    self.pads = pads
        self.poll()
        self.check()

    # Seconds since the emulator started while it has never shown a window, or 0
    def never_shown(self):
        return 0 if self.spawned is None or self.window_at is not None else self.elapsed() - self.spawned

    # Seconds the emulator has had no window after having one, or 0
    def windowless(self):
        return 0 if self.windowless_since is None else self.elapsed() - self.windowless_since

    # A controller that has stayed on the Desktop layout while the game has the focus. On 20 November 2026 Steam went through
    # Desktop to the game's own layout within a millisecond as melonDS opened, and the banner said the game had no controller
    def stuck_on_desktop(self):
        if not self.focused:
            return False
        now = self.elapsed()
        return any(app == DESKTOP and now - max(since, self.focus_since) >= DESKTOP_GRACE for app, since in self.layout_now.values())

    def check(self):
        sync = f" The save sync before the game took {self.sync_seconds:.0f}s." if self.sync_seconds else ""
        if self.spawned is not None and self.tracked is None and "not_tracked" not in self.issues and self.elapsed() - self.spawned > TRACK_GRACE:
            late = f"{self.name} started {self.spawned:.0f}s after Steam launched the game.{sync}"
            if self.sdl():
                self.issue(
                    "not_tracked",
                    f"Steam didn't attach to {self.name}, so the controller is on Steam's Desktop layout and may do nothing in the game. {late}",
                    [
                        "Close the game with L3 + R3 and start it again from Steam. Its saves are synced now, so it "
                        "starts sooner, and Steam attached in the launches that started within about 11 s.",
                        "If it happens again, look in play.log in %LOCALAPPDATA%\\htpc-suite for how long each step took.",
                    ],
                )
            else:
                self.issue(
                    "not_tracked",
                    f"Steam didn't attach to {self.name}. It reads XInput, so the controller should still work. {late}",
                    [],
                    popup=False,
                )
        if (
            self.spawned is not None
            and self.window_at is None
            and self.emulator_exit is None
            and "no_window" not in self.issues
            and self.elapsed() - self.spawned > NO_WINDOW
        ):
            self.issue(
                "no_window",
                f"{self.name} started {NO_WINDOW}s ago but hasn't shown a window, so it may be stuck. L3 + R3 can't close a program with no window.",
                [
                    "Press the Steam button, then Stop (the X) on the game.",
                    f"If you wait, HTPC Suite ends {self.name} itself {NO_WINDOW_END}s after it started.",
                    f"Then start the game again. If it keeps happening, check {self.name}'s own log.",
                ],
            )
        # Steam gives the controller to the focused window only, so an emulator that never gets the focus never gets the pad.
        # A pad test on 4 November 2026 ran 80 s with a terminal in front and melonDS behind it, and no press reached it
        if (
            self.window_at is not None
            and self.focus_seen is None
            and "never_focused" not in self.issues
            and self.emulator_exit is None
            and self.elapsed() - self.window_at > FOCUS_GRACE
        ):
            self.issue(
                "never_focused",
                f"{self.name} has been open {FOCUS_GRACE}s but never had the focus "
                f"({self.focus_owner} has it), so Steam keeps the controller away from it.",
                [
                    f"Press the Steam button and choose Resume game, or select {self.name}'s window.",
                    "If it keeps happening, look in play.log for what had the focus.",
                ],
            )
        if "desktop_layout" not in self.issues and self.stuck_on_desktop():
            if self.sdl():
                self.issue(
                    "desktop_layout",
                    f"Steam put the controller on its Desktop layout while {self.name} had the focus, so the game gets no controller input.",
                    [
                        "Close the game with L3 + R3 and start it again from Steam.",
                        "If the controller works in the menus of Big Picture but never in this game, check the "
                        "shortcut's controller settings in Steam: Steam Input should be on (Default or Enabled).",
                    ],
                )
            else:
                self.issue(
                    "desktop_layout",
                    f"Steam put the controller on its Desktop layout while {self.name} had the focus. "
                    "It reads XInput, so the game should still get input, but the sticks may "
                    "also move the mouse.",
                    [],
                    popup=False,
                )

    def issue(self, kind, detail, steps, popup=True, remove_link=None):
        event = {
            "time": time.time(),
            "session": self.id,
            "kind": kind,
            "game": self.game,
            "emulator": self.name,
            "title": f"{TITLES.get(kind, 'Steam Input issue')}: {self.game}",
            "detail": detail,
            "steps": steps,
            "gameid": self.gameid,
            "popup": popup,
        }
        # Its banner has to outlast this session, which ends as soon as the game can't start
        if remove_link:
            event.update(remove_link=remove_link, session=None)
        self.issues[kind] = event
        self.note(f"ISSUE {kind}: {detail}")
        append(RESULTS, f"{stamp()} {self.game} ({self.name}): ISSUE {kind}: {detail}" + "".join(f" Next {n}: {s}" for n, s in enumerate(steps, 1)))
        if popup:
            append(EVENTS, json.dumps(event))

    def finish(self, exit_code=None, failed=None):
        self.poll()
        self.exit_code = exit_code
        if failed:
            self.note(f"play.py failed: {failed}")
        while_playing = [
            LAYOUTS.get(app, "the game's own" if self.gameid and app == layout_id(self.gameid) else f"app {app}'s")
            for _, app, focused in self.layouts
            if focused
        ]
        parts = [
            "ISSUE " + ", ".join(self.issues) if self.issues else "OK",
            "attached to Steam "
            + (
                f"{self.tracked - self.spawned:.1f}s after starting"
                if self.tracked is not None
                else "never"
                if self.spawned is not None
                else "(emulator never started)"
            ),
            "layout while playing: " + (", ".join(dict.fromkeys(while_playing)) if while_playing else "no switch seen"),
            "sync before " + (f"{self.sync_seconds:.1f}s" if self.sync_seconds is not None else "skipped"),
            "emulator started " + (f"+{self.spawned:.1f}s" if self.spawned is not None else "never"),
            "first window " + (f"+{self.window_at:.1f}s" if self.window_at is not None else "never"),
            f"ran {self.elapsed():.0f}s",
            f"exit code {exit_code}" + (f", failed: {failed}" if failed else ""),
        ]
        summary = "; ".join(parts)
        self.note(f"=== finished: {summary}")
        append(RESULTS, f"{stamp()} {self.game} ({self.name}): {summary}")
        SESSION.unlink(missing_ok=True)


# Issues written after pos, and where the next look starts. Only whole lines count, since play.py may be mid write
def read_events(pos, path=None):
    path = path or EVENTS
    try:
        size = path.stat().st_size
    except OSError:
        return [], 0
    if size < pos:
        pos = 0
    if size == pos:
        return [], pos
    with open(path, "rb") as f:
        f.seek(pos)
        data = f.read(size - pos)
    end = data.rfind(b"\n") + 1
    events = []
    for line in data[:end].decode("utf-8", "replace").splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    return events, pos + end


# New kiosk errors as tray events with the suite's steps for fixing the kiosk
def kiosk_events(pos):
    errors, pos = read_events(pos, KIOSK_ERRORS)
    return [
        {
            "time": e.get("time"),
            "session": None,
            "title": e.get("title", "YouTube TV couldn't start"),
            "detail": e.get("detail", ""),
            "steps": KIOSK_STEPS,
        }
        for e in errors
    ], pos


# Steam (Big Picture or its desktop window) has the focus. Windows notifications don't show over Big Picture, so the tray
# shows update notices as a banner once Steam is in front
STEAM_PROGRAMS = {"steam.exe", "steamwebhelper.exe"}


def steam_in_front():
    if not WINDOWS:
        return False
    import screens

    return screens.process_name(screens.foreground()[1]) in STEAM_PROGRAMS


# What an update banner says, made here so the tray and its tests share it
def update_event(found):
    return {
        "title": "HTPC Suite updates",
        "session": None,
        "detail": f"Updates are ready for {', '.join(found)}.",
        "steps": [
            "To install them, open HTPC Settings from your Steam library and select Update now.",
            "On the desktop, Update now in the HTPC Suite tray menu does the same.",
        ],
    }


# Whether the game a popup is about is still open: its session file goes when play.py finishes, and a killed play.py
# leaves one whose process is gone
def session_running(session_id):
    current = read_json(SESSION)
    return bool(current) and current.get("id") == session_id and pid_alive(current.get("pid"))


def events_end(path=None):
    try:
        return (path or EVENTS).stat().st_size
    except OSError:
        return 0


# Testing -----------------------------------------------------------------------------------------------------------------
# Usage: steam_input_check.py test "<game>" [--delay N] [--play S] | pad "<game>" "<steps>" | report [N] | shortcuts
#   pad        the same, but presses buttons on a virtual pad through Steam Input and screenshots each step (see pad())
#   test       starts the game's Steam shortcut the way Big Picture does, lets it run, closes the emulator the way
#              L3 + R3 does, waits for Steam to end the session and prints the session's timeline and result
#   --delay N  play.py waits N more seconds before starting the emulator, to see when Steam stops attaching
#   --play S   seconds to leave the game running after its first window (default 15)
#   report     the last N session results (default 20)
TEST = SHARE / "play-test.json"
# Steam reads a shortcut's game id as its appid in the top 32 bits and this flag in the bottom ones
SHORTCUT_FLAG = 0x02000000


# One launch only, so a test can never slow down a real game later
def take_test_delay():
    test = read_json(TEST)
    TEST.unlink(missing_ok=True)
    if not test or time.time() - test.get("since", 0) > 300:
        return 0
    return float(test.get("delay", 0))


def shortcuts():
    import save_sync
    import steam_games
    import vdf

    acct = save_sync.steam_account()
    _, items = steam_games.read_shortcuts(steam_games.steam_root() / "userdata" / str(acct)) if acct else (None, {})
    return {s.get("AppName", s.get("appname", "")): (vdf.unsigned(s["appid"]) << 32) | SHORTCUT_FLAG for s in items.values() if "appid" in s}


def find_game(query):
    games = shortcuts()
    exact = [n for n in games if n.lower() == query.lower()]
    found = exact or [n for n in games if query.lower() in n.lower()]
    if len(found) != 1:
        raise SystemExit(f"{len(found)} shortcuts match {query!r}: {', '.join(sorted(found)[:10]) or 'none'}")
    return found[0], games[found[0]]


def new_lines(path, pos):
    try:
        with open(path, "rb") as f:
            f.seek(pos)
            data = f.read()
    except OSError:
        return [], pos
    end = data.rfind(b"\n") + 1
    return data[:end].decode("utf-8", "replace").splitlines(), pos + end


# Lines read past a match wait here for the next wait_for, so none are lost
_waiting = []


def wait_for(path, pos, pattern, timeout, lines):
    end = time.monotonic() + timeout
    while True:
        while _waiting:
            line = _waiting.pop(0)
            lines.append(line)
            print(line, flush=True)
            if re.search(pattern, line):
                return True, pos
        if time.monotonic() >= end:
            return False, pos
        got, pos = new_lines(path, pos)
        _waiting.extend(got)
        if not got:
            time.sleep(0.5)


# The same message the L3 + R3 helper sends the focused window (Alt+F4)
def close_like_l3r3(pid):
    import ctypes

    import screens

    hwnd, fg = screens.foreground()
    targets = [hwnd] if fg == pid else [h for h, _ in screens.windows({pid})][:1]
    for h in targets:
        ctypes.windll.user32.PostMessageW(h, 0x0112, 0xF060, 0)  # WM_SYSCOMMAND, SC_CLOSE
    return len(targets)


def test(query, delay=0.0, play=15.0, during=None):
    name, gameid = find_game(query)
    print(f"Testing {name}: game id {gameid}, controller layout id {layout_id(gameid)}" + (f", {delay}s extra delay" if delay else ""))
    if delay:
        write_json(TEST, {"delay": delay, "since": time.time()})
    pos = Tail(PLAY_LOG).pos
    steam_pos = Tail(steam_dir() / "logs/gameprocess_log.txt").pos
    lines = []
    os.startfile(f"steam://rungameid/{gameid}")
    ok, pos = wait_for(PLAY_LOG, pos, r"=== .* ===$", 60, lines)
    if not ok:
        TEST.unlink(missing_ok=True)
        print("RESULT: play.py never started, so Steam didn't launch the shortcut")
        return 2
    ok, pos = wait_for(PLAY_LOG, pos, r"showed its first window|=== finished", 240, lines)
    if ok and "=== finished" not in lines[-1]:
        if during:
            # The session log keeps printing while the test presses buttons
            stop, box = threading.Event(), {"pos": pos}

            def follow():
                while not stop.is_set():
                    _, box["pos"] = wait_for(PLAY_LOG, box["pos"], r"(?!)", 1, lines)

            follower = threading.Thread(target=follow, daemon=True)
            follower.start()
            try:
                during()
            finally:
                stop.set()
                follower.join()
            pos = box["pos"]
        else:
            _, pos = wait_for(PLAY_LOG, pos, r"=== finished", play, lines)
        if not any("=== finished" in line for line in lines):
            pid = read_json(SESSION).get("emulator_pid")
            closed = close_like_l3r3(pid) if pid else 0
            print(f"--- test closed {closed} window(s) of PID {pid} the way L3 + R3 does", flush=True)
    closed_at = time.monotonic()
    ok = any("=== finished" in line for line in lines)
    if not ok:
        ok, pos = wait_for(PLAY_LOG, pos, r"=== finished", 120, lines)
    ended = None
    while time.monotonic() - closed_at < 60:
        if any(
            STOPPED.match(steam_text(line)) and int(STOPPED.match(steam_text(line))[1]) == layout_id(gameid)
            for line in new_lines(steam_dir() / "logs/gameprocess_log.txt", steam_pos)[0]
        ):
            ended = time.monotonic() - closed_at
            break
        time.sleep(0.5)
    print("RESULT: " + (next((line.split("=== finished: ", 1)[1] for line in lines if "=== finished: " in line), "play.py didn't finish")))
    print(
        "RESULT: Steam ended the session "
        + (f"{ended:.1f}s after the emulator was closed" if ended is not None else "NOT within 60s of the emulator closing")
    )
    return 0 if ok and ended is not None else 1


# Controller test ----------------------------------------------------------------------------------------------------------
# steam_input_check.py pad "<game>" "<steps>" presses buttons on a ViGEm virtual Xbox 360 pad, which Steam Input reads like a
# real one, so the presses reach the game through the same layout a person's would. Steps are comma separated: a button
# (A B X Y START BACK UP DOWN LEFT RIGHT LB RB) or seconds to wait. A screenshot is saved after every step. The last button
# is the check: the screen is watched 1.5 s without input, then after that press, and it should change a lot more.
# Read the screenshots too, since a screen that animates by itself or a press that does nothing on that screen fools the
# numbers (the first Pokemon White run said "not controllable" from an intro screen where Down does nothing).
# Pokemon White: "20,A,4,A,45,A" (two A presses into the intro, then a cutscene that A can't skip, then the title screen
# animates by itself, and A there opens the Continue / New Game menu without choosing anything)
PAD_SHOTS = SHARE / "pad-test"
PAD_BUTTONS = {
    "A": "A",
    "B": "B",
    "X": "X",
    "Y": "Y",
    "START": "START",
    "BACK": "BACK",
    "UP": "DPAD_UP",
    "DOWN": "DPAD_DOWN",
    "LEFT": "DPAD_LEFT",
    "RIGHT": "DPAD_RIGHT",
    "LB": "LEFT_SHOULDER",
    "RB": "RIGHT_SHOULDER",
}


def parse_steps(text):
    steps = []
    for token in (t.strip().upper() for t in text.split(",") if t.strip()):
        if re.fullmatch(r"\d+(\.\d+)?", token):
            steps.append(("wait", float(token)))
        elif token in PAD_BUTTONS:
            steps.append(("press", token))
        else:
            raise SystemExit(f"unknown step {token!r}: use seconds or one of {', '.join(PAD_BUTTONS)}")
    return steps


class Screen:
    def __init__(self):
        from PySide6.QtGui import QGuiApplication

        self.app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])

    # Only the emulator's own window counts, so nothing else on screen (a terminal someone types in) moves the numbers
    def grab(self, path):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication, QImage

        import screens

        screen = QGuiApplication.primaryScreen()
        pid = read_json(SESSION).get("emulator_pid")
        main = next((h for h, _ in screens.windows({pid})), None) if pid else None
        if main:
            x, y, w, h = screens.window_rect(main)
            ratio = screen.devicePixelRatio()
            img = screen.grabWindow(0, int(x / ratio), int(y / ratio), int(w / ratio), int(h / ratio)).toImage()
        else:
            img = screen.grabWindow(0).toImage()
        img.save(str(path))
        small = img.scaled(160, 100, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation).convertToFormat(
            QImage.Format.Format_Grayscale8
        )
        return bytes(small.constBits())[: 160 * 100]


# How different two screens are, 0 (the same) to 255 (black against white), on average per pixel
def change(a, b):
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a) if a and b else -1.0


def pad(query, steps_text):
    steps = parse_steps(steps_text)
    try:
        import vgamepad as vg  # pyright: ignore[reportMissingImports]

        gamepad = vg.VX360Gamepad()
    except Exception as e:  # noqa: BLE001
        raise SystemExit(f"no virtual pad ({e}). Turn on Virtual test controller in HTPC Suite, which installs vgamepad too")
    gamepad.update()
    folder = PAD_SHOTS / time.strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True, exist_ok=True)
    screen = Screen()
    result = {}
    print("--- virtual Xbox 360 pad made, giving Steam 5s to detect it", flush=True)
    time.sleep(5)

    # Steam only hands the pad to the focused window, so each press first brings the emulator to the front and checks it
    def focus_game():
        import screens

        pid = read_json(SESSION).get("emulator_pid")
        if not pid:
            return False
        if screens.foreground()[1] != pid:
            main = next((h for h, _ in screens.windows({pid}) if not screens.minimized_or_maximized(h)), None)
            if main:
                screens.bring_to_front(main)
                time.sleep(0.5)
        return screens.foreground()[1] == pid

    def press(name):
        if not focus_game():
            result["unfocused"] = result.get("unfocused", 0) + 1
            print(f"--- WARNING: {name} pressed while the game didn't have the focus, so Steam won't pass it on", flush=True)
            if name == result.get("check_button"):
                result["check_unfocused"] = True
        button = getattr(vg.XUSB_BUTTON, "XUSB_GAMEPAD_" + PAD_BUTTONS[name])
        gamepad.press_button(button=button)
        gamepad.update()
        time.sleep(0.15)
        gamepad.release_button(button=button)
        gamepad.update()

    def during():
        last = max((i for i, (kind, _) in enumerate(steps) if kind == "press"), default=None)
        before = screen.grab(folder / "00-start.png")
        for n, (kind, value) in enumerate(steps, 1):
            if n - 1 == last:
                # The game is in front for both the before and after screenshots, so a window moving can't pass for a press
                focus_game()
                time.sleep(1.0)
                base = screen.grab(folder / f"{n:02}-before-check.png")
                time.sleep(1.5)
                idle = change(base, screen.grab(folder / f"{n:02}-idle.png"))
                result["check_button"] = value
                if not focus_game():
                    result["check_unfocused"] = True
                press(value)
                time.sleep(1.0)
                import screens

                if screens.foreground()[1] != read_json(SESSION).get("emulator_pid"):
                    result["check_unfocused"] = True
                moved = change(base, screen.grab(folder / f"{n:02}-{value.lower()}-check.png"))
                result.update(idle=idle, moved=moved, button=value)
                print(f"--- check {value}: the screen changed {idle:.2f} by itself in 1.5s and {moved:.2f} after the press", flush=True)
                continue
            if kind == "wait":
                time.sleep(value)
                shot = screen.grab(folder / f"{n:02}-waited-{value:g}s.png")
            else:
                press(value)
                time.sleep(1.0)
                shot = screen.grab(folder / f"{n:02}-{value.lower()}.png")
            print(f"--- step {n} {value if kind == 'press' else f'wait {value:g}s'}: the screen changed {change(before, shot):.2f}", flush=True)
            before = shot

    code = test(query, play=0, during=during)
    del gamepad
    # The number is a hint. Animated title screens and small menus fooled it in both directions on 4 November 2026, so the
    # before-check and check screenshots decide
    ok = "moved" in result and result["moved"] > max(1.0, result["idle"] * 5) and not result.get("check_unfocused")
    if not any(kind == "press" for kind, _ in steps):
        print(f"RESULT: look only run, nothing pressed. Read the screenshots to choose the steps: {folder}")
        return code
    if "moved" not in result:
        print(f"RESULT: the steps didn't reach the check. Screenshots in {folder}")
    elif result.get("check_unfocused"):
        print(
            f"RESULT: INCONCLUSIVE, the game didn't have the focus for the check, so nothing is proven either way. "
            f"Keep the PC untouched while a pad test runs. Screenshots in {folder}"
        )
    else:
        print(
            f"RESULT: the {result['button']} press changed the screen {result['moved']:.2f} against {result['idle']:.2f} "
            f"by itself, "
            + ("a clear change" if ok else "too close to call from the numbers")
            + f". Compare the before-check and check screenshots to decide: {folder}"
        )
    if result.get("unfocused"):
        print(f"RESULT: {result['unfocused']} press(es) went out while the game didn't have the focus")
    return code if ok else 1


def report(count=20):
    try:
        lines = RESULTS.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    print("\n".join(lines[-count:]) or "No sessions logged yet")
    return 0


def main(argv):
    cmd = argv[0] if argv else "report"
    if cmd == "test" and len(argv) > 1:
        opts = {"--delay": 0.0, "--play": 15.0}
        rest = argv[2:]
        for i in range(0, len(rest) - 1, 2):
            if rest[i] in opts:
                opts[rest[i]] = float(rest[i + 1])
        return test(argv[1], opts["--delay"], opts["--play"])
    if cmd == "pad" and len(argv) > 2:
        return pad(argv[1], argv[2])
    if cmd == "report":
        return report(int(argv[1]) if len(argv) > 1 else 20)
    if cmd == "shortcuts":
        for n, g in sorted(shortcuts().items()):
            print(f"{g:>20}  {n}")
        return 0
    print('usage: steam_input_check.py test "<game>" [--delay N] [--play S] | pad "<game>" "<steps>" | report [N] | shortcuts', file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
