#!/usr/bin/env python3
# Live test that starts a kept game through Steam, closes it like L3 + R3 and checks the close, the session and the PC after
# Usage: live.py EMULATOR [--game NAME] [--play SECONDS] [--close-bottom] [--json FILE]
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import steam_input_check as sic
import suite_core as core

HOME = Path.home()
REPO = Path(__file__).resolve().parents[2]
OUT = core.SHARE / "live-test"
CLOSE_TIMEOUT = 20
EMULATORS = {
    "azahar": {
        "case": "EMU-02",
        "system": "3DS ROMs",
        "process": "azahar",
        "window": "azahar",
        "log": HOME / ".local/share/azahar-emu/log/azahar_log.txt",
        "data": HOME / ".local/share/azahar-emu",
        "dual": True,
        "game_title": r" \| ",
        "second_title": r"Secondary Window",
    },
    "melonds": {
        "case": "EMU-02",
        "system": "NDS ROMs",
        "process": "melonDS",
        "window": "melonDS",
        "log": None,
        "data": HOME / ".var/app/net.kuribo64.melonDS/htpc",
        "dual": True,
        "game_title": r"\[w1\]",
        "second_title": r"\[w2\]",
    },
    "cemu": {
        "case": "EMU-02",
        "system": "Wii U ROMs",
        "process": "cemu",
        "window": "Cemu",
        "game": "Pikmin 3",
        "log": HOME / ".var/app/info.cemu.Cemu/data/Cemu/log.txt",
        "data": HOME / ".var/app/info.cemu.Cemu/htpc",
        "dual": True,
        "game_title": r"FPS|Title",
        "second_title": r"GamePad View",
    },
}


def run(args, timeout=10):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def words(name):
    return set(re.findall(r"[a-z0-9]+", Path(name).stem.lower().split("(")[0])) - {"the", "of", "and", "usa", "u"}


# The kept game of the system with a Steam shortcut, as name and game id
def kept_game(system):
    status = core.read_json(core.SHARE / "rom-stream-status.json", {})
    shortcuts = sic.shortcuts()
    kept = sorted(status.get("kept", []), key=lambda entry: not entry.get("chosen"))
    for entry in kept:
        if entry["system"] != system:
            continue
        wanted = words(entry["game"])
        for name, gameid in shortcuts.items():
            if wanted and words(name) == wanted:
                return name, gameid
    raise SystemExit(f"no kept {system} game has a Steam shortcut, so keep one first with Choose games to keep")


def pids(name):
    return [int(pid) for pid in run(["pgrep", "-u", str(os.getuid()), "-x", name]).stdout.split()]


def windows(name):
    return run(["xdotool", "search", "--onlyvisible", "--class", name]).stdout.split()


def is_game_title(emulator, title):
    return bool(re.search(emulator["game_title"], title)) and not re.search(emulator["second_title"], title)


def game_or_second(emulator, title):
    return is_game_title(emulator, title) or bool(emulator.get("second_title") and re.search(emulator["second_title"], title))


# The bottom screen window, which the owner may have focused when pressing L3 + R3
def second_window(emulator):
    for window in windows(emulator["window"]):
        if re.search(emulator["second_title"], run(["xdotool", "getwindowname", window]).stdout.strip()):
            return window
    return None


# The window titled with the game, since emulators also show helper and second screen windows
def main_window(emulator):
    found = windows(emulator["window"])
    for window in found:
        if is_game_title(emulator, run(["xdotool", "getwindowname", window]).stdout.strip()):
            return window
    return found[-1] if found else None


# The process's cgroup and parents, which show whether it still belongs to the Steam launch
def lineage(pid):
    try:
        lines = [Path(f"/proc/{pid}/cgroup").read_text().strip()]
    except OSError:
        return "gone"
    while pid and pid > 1:
        try:
            stat = Path(f"/proc/{pid}/stat").read_text()
        except OSError:
            break
        lines.append(f"{pid} {stat.split('(')[1].split(')')[0]}")
        pid = int(stat.split(") ")[1].split()[1])
    return " < ".join(lines)


def session_ended(steam_log, steam_pos, gameid):
    for line in sic.new_lines(steam_log, steam_pos)[0]:
        match = sic.STOPPED.match(sic.steam_text(line))
        if match and int(match[1]) == sic.layout_id(gameid):
            return True
    return False


def panel_state():
    panels = list(Path("/sys/class/drm").glob("*eDP*/enabled"))
    tv = any(p.read_text().strip() == "connected" for p in Path("/sys/class/drm").glob("*HDMI*/status"))
    return (panels[0].read_text().strip() if panels else "none"), tv


def sink_muted():
    return "[MUTED]" in run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"]).stdout


def set_sink_mute(on):
    run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1" if on else "0"])


# Thread states and stacks of a stuck process, read before anything closes it
def capture(pid, folder):
    lines = []
    for task in sorted(Path(f"/proc/{pid}/task").glob("*")):
        try:
            name = (task / "comm").read_text().strip()
            state = (task / "stat").read_text().split(") ")[1].split()[0]
            lines.append(f"{task.name} {name} {state} {(task / 'wchan').read_text()}")
        except OSError:
            continue
    (folder / "threads.txt").write_text("\n".join(lines))
    stacks = run(["gdb", "-p", str(pid), "-batch", "-ex", f"set sysroot /proc/{pid}/root", "-ex", "thread apply all bt"], timeout=90)
    (folder / "stacks.txt").write_text(stacks.stdout + stacks.stderr)


def titles(name):
    return [run(["xdotool", "getwindowname", window]).stdout.strip() for window in windows(name)]


# KWin's own record of the focused window, since XWayland gives the emulator several X windows whose ids don't match.
# Matched by KWin's window id, as the focus can come before the game's name is in the title
def kwin_focus(emulator, since):
    events = window_events(kwin_journal(since))
    games = {event.split(" pid ")[0].split()[-1] for event in events if " pid " in event and game_or_second(emulator, event.split('"', 1)[-1])}
    focus = [event.split(" ", 2)[2] for event in events if event.split(" ", 2)[1] == "focus"]
    last = focus[-1] if focus else ""
    return last, len(last.split()) > 1 and last.split()[1] in games


# The suite's window rules keep bottom windows from taking focus, so this runs L3 + R3's own close script as if one had
def bottom_close_script(emulator):
    source = (REPO / "linux/bin/l3r3-quit.py").read_text()
    script = source.split('CLOSE_APP_SCRIPT = """', 1)[1].split('"""', 1)[0]
    finder = "const active = workspace.windowList().find(function (w) { return /EMULATOR/i.test(w.resourceClass) && /TITLE/.test(w.caption); });"
    return script.replace(
        "const active = workspace.activeWindow;", finder.replace("EMULATOR", re.escape(emulator["window"])).replace("TITLE", emulator["second_title"])
    )


def close_like_l3r3(emulator, window, since, bottom=False):
    if bottom:
        kwin_once("htpc-l3r3-bottom", bottom_close_script(emulator))
        return "L3 + R3's KWin close script, with the bottom window as the focused one"
    run(["xdotool", "windowactivate", window], timeout=3)
    time.sleep(1)
    active, on_game = kwin_focus(emulator, since)
    if on_game:
        run(
            [
                "busctl",
                "--user",
                "call",
                "org.kde.kglobalaccel",
                "/component/kwin",
                "org.kde.kglobalaccel.Component",
                "invokeShortcut",
                "s",
                "Window Close",
            ]
        )
        return "KWin Window Close on the focused game, as L3 + R3"
    run(["xdotool", "windowquit", window])
    return f"close request to the game window, since KWin had the focus on {active[:100] or 'nothing it logged'}"


# Logs every window event KWin sees, with titles only for the emulator so the owner's other windows stay private
WINDOW_LOG_SCRIPT = """
const tag = "htpc-winlog";
const match = /EMULATOR/i;
function own(w) { return match.test(w.resourceClass) || match.test(w.resourceName); }
function name(w) {
    if (!w) { return "none"; }
    const id = String(w.internalId).slice(1, 9);
    return own(w) ? `${w.resourceClass} ${id} pid ${w.pid} "${w.caption}"` : `${w.resourceClass} ${id}`;
}
function place(w) {
    const g = w.frameGeometry;
    return `${g.x},${g.y} ${g.width}x${g.height} on ${w.output ? w.output.name : "?"}`;
}
function say(text) { console.warn(`${tag} ${text}`); }
function watch(w) {
    if (!own(w)) { return; }
    w.captionChanged.connect(function () { say(`title ${name(w)}`); });
    w.frameGeometryChanged.connect(function () { say(`moved ${name(w)} to ${place(w)}`); });
    w.fullScreenChanged.connect(function () { say(`full screen ${w.fullScreen} ${name(w)}`); });
    w.minimizedChanged.connect(function () { say(`minimized ${w.minimized} ${name(w)}`); });
    w.outputChanged.connect(function () { say(`screen ${name(w)} now ${place(w)}`); });
}
workspace.windowAdded.connect(function (w) { say(`opened ${name(w)} at ${place(w)}${w.fullScreen ? " full screen" : ""}`); watch(w); });
workspace.windowRemoved.connect(function (w) { say(`closed ${name(w)}`); });
workspace.windowActivated.connect(function (w) { say(`focus ${name(w)}`); });
workspace.screensChanged.connect(function () { say(`screens ${workspace.screens.map(function (s) { return s.name; }).join(" ")}`); });
say(`start, screens ${workspace.screens.map(function (s) { return s.name; }).join(" ")}, focus ${name(workspace.activeWindow)}`);
for (const w of workspace.windowList()) { if (own(w)) { say(`already open ${name(w)} at ${place(w)}`); watch(w); } }
"""


# Windows on one screen from bottom to top, with the shell's own named, so a taskbar drawn over the game shows
STACK_SCRIPT = """
const shown = workspace.stackingOrder.filter(function (w) { return w.output && w.output.name.indexOf("OUTPUT") === 0 && !w.minimized; });
console.warn("htpc-winlog stack " + shown.map(function (w) {
    return String(w.internalId).slice(1, 9) + " " + w.resourceClass + (w.fullScreen ? " full" : "") + (w.dock ? " dock" : "");
}).join(" < "));
"""


def kwin(method, *args, path="/Scripting"):
    interface = "org.kde.kwin.Script" if path != "/Scripting" else "org.kde.kwin.Scripting"
    command = ["gdbus", "call", "--session", "--dest", "org.kde.KWin", "--object-path", path, "--method", f"{interface}.{method}", *args]
    return run(command).stdout


def start_window_log(folder, window_class):
    script = folder / "window-log.js"
    script.write_text(WINDOW_LOG_SCRIPT.replace("EMULATOR", re.escape(window_class)))
    kwin("unloadScript", "htpc-winlog")
    number = re.search(r"\d+", kwin("loadScript", str(script), "htpc-winlog"))
    if number:
        kwin("run", path=f"/Scripting/Script{number.group()}")
    return bool(number)


# Loads a KWin script, runs it once and unloads it
def kwin_once(name, source):
    with tempfile.NamedTemporaryFile("w", suffix=".js") as script:
        script.write(source)
        script.flush()
        kwin("unloadScript", name)
        number = re.search(r"\d+", kwin("loadScript", script.name, name))
        if number:
            kwin("run", path=f"/Scripting/Script{number.group()}")
            time.sleep(0.5)
        kwin("unloadScript", name)


def log_stack(folder, output):
    kwin_once("htpc-stack", STACK_SCRIPT.replace("OUTPUT", output))


# Whether a desktop shell window is stacked above the game's bottom window on the bottom screen
def shell_above(events, second_id):
    stacks = [event.split(" stack ", 1)[1] for event in events if " stack " in event]
    if not stacks or not second_id:
        return None, stacks[-1] if stacks else "no stacking order logged"
    order = stacks[-1].split(" < ")
    game = next((index for index, entry in enumerate(order) if entry.startswith(second_id)), None)
    above = [entry for entry in order[(game or 0) + 1 :] if "plasmashell" in entry] if game is not None else []
    return bool(above), stacks[-1]


def kwin_journal(since):
    return run(["journalctl", "--user", "--since", since, "-o", "short-precise", "--no-pager", "_COMM=kwin_wayland"]).stdout.splitlines()


# The window script's lines as time and event
def window_events(journal):
    return [line.split("htpc-winlog ", 1)[0].split()[2] + " " + line.split("htpc-winlog ", 1)[1] for line in journal if "htpc-winlog " in line]


def stop_window_log(folder, since):
    kwin("unloadScript", "htpc-winlog")
    journal = kwin_journal(since)
    events = window_events(journal)
    (folder / "windows.log").write_text("\n".join(events) + "\n")
    (folder / "kwin.log").write_text("\n".join(line for line in journal if "htpc-winlog" not in line) + "\n")
    return len(events)


# Each emulator window by KWin id with its latest title, place and full screen changes, since titles can change
# after the last move
def window_places(events):
    found = {}
    for event in events:
        if " pid " not in event:
            continue
        window = found.setdefault(event.split(" pid ")[0].split()[-1], {"title": "", "place": "", "flips": 0})
        if '"' in event:
            window["title"] = event.split('"')[1]
        place = re.search(r"(?: at | to | now )(-?\d+,-?\d+ \d+x\d+ on \S+)", event)
        if place:
            window["place"] = place[1]
        if " full screen " in event:
            window["flips"] += 1
    return found


# Desktop shell windows such as a taskbar that KWin put on the bottom screen and that are still open
def desktop_on(events, output):
    shell = {}
    for event in events:
        parts = event.split()
        if len(parts) > 3 and parts[2] == "plasmashell":
            if parts[1] == "opened" and f"on {output}" in event:
                shell[parts[3]] = event.split(" at ", 1)[-1]
            elif parts[1] == "closed":
                shell.pop(parts[3], None)
    return [f"plasmashell at {place}" for place in shell.values()]


# Screens that are on, as name to x, y, width and height, and the one KDE treats as primary
def screen_places():
    listing = re.sub(r"\x1b\[[0-9;]*m", "", run(["kscreen-doctor", "-o"]).stdout)
    places = {}
    for block in re.split(r"^Output: ", listing, flags=re.M)[1:]:
        name = block.split()[1]
        place = re.search(r"Geometry: (-?\d+),(-?\d+) (\d+)x(\d+)", block)
        if place and not re.search(r"^\s+disabled$", block, re.M):
            places[name] = tuple(int(number) for number in place.groups())
            if re.search(r"^\s+priority 1$", block, re.M):
                places["primary"] = name
    return places


def overlapping(places):
    names = sorted(places)
    pairs = []
    for index, first in enumerate(names):
        for second in names[index + 1 :]:
            ax, ay, aw, ah = places[first]
            bx, by, bw, bh = places[second]
            if ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah:
                pairs.append(f"{first} {places[first]} and {second} {places[second]}")
    return pairs


def test(key, play, game=None, close_bottom=False):
    emulator = EMULATORS[key]
    folder = OUT / time.strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True)
    result = {"emulator": key, "case": emulator["case"], "checks": {}, "folder": str(folder)}
    checks = result["checks"]

    def note(name, ok, detail=""):
        checks[name] = {"ok": ok, "detail": detail}
        print(f"{'PASS' if ok else 'FAIL'}  {name:24} {detail}", flush=True)

    if pids(emulator["process"]) or windows(emulator["window"]):
        raise SystemExit(f"{key} is already running, so the test won't start another")
    game = game or emulator.get("game")
    name, gameid = sic.find_game(game) if game else kept_game(emulator["system"])
    result["game"] = name
    print(f"Testing {key} with {name} (game id {gameid})", flush=True)
    was_muted = sink_muted()
    panel_before = panel_state()
    steam_log = sic.steam_dir() / "logs/gameprocess_log.txt"
    steam_pos = sic.Tail(steam_log).pos
    started = time.time()
    since = time.strftime("%Y-%m-%d %H:%M:%S")
    set_sink_mute(True)
    window_log = start_window_log(folder, emulator["window"])
    try:
        subprocess.Popen(["steam", f"steam://rungameid/{gameid}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        window, pid = None, None
        while time.time() - started < 90 and not window:
            time.sleep(1)
            window = main_window(emulator)
        pid = (pids(emulator["process"]) or [None])[0]
        result["lineage_at_start"] = lineage(pid)
        print(f"lineage at start: {result['lineage_at_start']}", flush=True)
        note("window", bool(window), f"after {time.time() - started:.0f}s, PID {pid}" if window else "no window within 90s")
        if not window:
            return result
        time.sleep(play)
        if emulator["dual"]:
            chosen = run(["journalctl", "--user", "--since", since, "-t", "ds-bottom-screen", "-o", "cat", "--no-pager"]).stdout.strip().splitlines()
            placed = [line for line in chosen if line.startswith("bottom screen on the")]
            note("bottom screen", bool(placed), placed[-1] if placed else (chosen[-1] if chosen else "ds-bottom-screen logged nothing"))
            places = screen_places()
            primary = places.pop("primary", "none")
            note("tv stays primary", primary.startswith("HDMI") or primary.startswith("DP"), f"primary is {primary}")
            overlaps = overlapping(places)
            note("screens apart", not overlaps, "; ".join(overlaps) or ", ".join(f"{name} at {x},{y}" for name, (x, y, w, h) in places.items()))
            if window_log:
                events = window_events(kwin_journal(since))
                bottom_output = "eDP-1" if "laptop panel" in (placed[-1] if placed else "") else "Virtual-"
                log_stack(folder, bottom_output)
                events = window_events(kwin_journal(since))
                game_windows = window_places(events)
                main = [w for w in game_windows.values() if is_game_title(emulator, w["title"])]
                second = [w for w in game_windows.values() if re.search(emulator["second_title"], w["title"])]
                note(
                    "main window placed",
                    bool(main) and "on Virtual-" not in main[-1]["place"] and "on eDP-1" not in main[-1]["place"],
                    f"{main[-1]['title']} at {main[-1]['place']}" if main else "no game window in the log",
                )
                note(
                    "bottom window placed",
                    bool(second) and f"on {bottom_output}" in second[-1]["place"] and second[-1]["flips"] < 6,
                    f"{second[-1]['title']} at {second[-1]['place']}, {second[-1]['flips']} full screen changes"
                    if second
                    else "no second window in the log",
                )
                second_id = next((key for key, w in game_windows.items() if re.search(emulator["second_title"], w["title"])), None)
                covered, stack = shell_above(events, second_id)
                note(
                    "bottom screen uncovered", covered is False, f"{'; '.join(desktop_on(events, bottom_output)) or 'no shell window'}, stack {stack}"
                )
        note("still running", bool(pids(emulator["process"])), f"after {play}s of play")
        result["lineage_before_close"] = lineage(pid)
        print(f"lineage before close: {result['lineage_before_close']}", flush=True)
        early = session_ended(steam_log, steam_pos, gameid)
        note("steam session kept", not early, "Steam ended the session while the game still ran" if early else "")
        if close_bottom:
            note("bottom window found", bool(second_window(emulator)), "")
        how = close_like_l3r3(emulator, window, since, close_bottom)
        closed_at = time.time()
        print(f"close sent: {how}", flush=True)
        time.sleep(3)
        if pid in pids(emulator["process"]):
            print(f"windows 3s after the close: {titles(emulator['window'])}", flush=True)
        while time.time() - closed_at < CLOSE_TIMEOUT and (pid in pids(emulator["process"]) or windows(emulator["window"])):
            time.sleep(0.5)
        close_time = time.time() - closed_at
        clean = pid not in pids(emulator["process"]) and not windows(emulator["window"])
        note("close", clean, f"{close_time:.1f}s with {how}" if clean else f"still open after {CLOSE_TIMEOUT}s, evidence in {folder}")
        if not clean and pid:
            capture(pid, folder)
            os.kill(pid, signal.SIGKILL)
        # A large core can take about 10 s to appear
        time.sleep(12)
        cores = run(["coredumpctl", "list", "--since", since, "--no-pager", "--no-legend"], timeout=20).stdout.strip().splitlines()
        own = [line for line in cores if emulator["process"] in line.split()[-2].lower()]
        for line in cores:
            if line not in own:
                print(f"another program crashed during the run: {line[:150]}", flush=True)
        note("no crash", not own, own[-1][:150] if own else "")
        dialogs = pids("zenity") + pids("kwin_killer_hel")
        note("no dialog", not dialogs, f"PIDs {dialogs} left open for a look" if dialogs else "")
        ended = None
        while time.time() - closed_at < 60 and ended is None:
            if session_ended(steam_log, steam_pos, gameid):
                ended = time.time() - closed_at
            else:
                time.sleep(1)
        note("steam session ended", ended is not None, f"{ended:.1f}s after the close" if ended is not None else "not within 60s")
        if emulator["dual"]:
            panel, tv = panel_state()
            want = "disabled" if tv else panel_before[0]
            note("laptop panel", panel == want, f"{panel}, {'TV connected' if tv else 'no TV'}, wanted {want}")
        log = emulator["log"]
        critical = [line for line in log.read_text(errors="replace").splitlines() if "<Critical>" in line] if log and log.exists() else []
        note("emulator log", not critical, critical[-1][:150] if critical else "")
        changed = run(["find", str(emulator["data"]), "-newermt", f"@{started}", "-type", "f", "-not", "-path", "*/log/*"]).stdout.split()
        result["changed_files"] = changed
        print(f"files changed in {emulator['data']}: {len(changed)}", flush=True)
    finally:
        leftover = main_window(emulator)
        if leftover and pids(emulator["process"]) and "close" not in checks:
            print(f"the harness stopped early, so it closes the game it started: {close_like_l3r3(emulator, leftover, since)}", flush=True)
        if window_log:
            time.sleep(1)
            print(f"window events: {stop_window_log(folder, since)} in {folder / 'windows.log'}", flush=True)
        set_sink_mute(was_muted)
        props = HOME / ".local/state/wireplumber/stream-properties"
        stream_muted = props.exists() and re.search(emulator["process"] + r'[^\n]*"mute":true', props.read_text(), re.I)
        note("sound left as found", sink_muted() == was_muted and not stream_muted, "")
    return result


def main():
    key = sys.argv[1]
    play = float(sys.argv[sys.argv.index("--play") + 1]) if "--play" in sys.argv else 20
    game = sys.argv[sys.argv.index("--game") + 1] if "--game" in sys.argv else None
    result = test(key, play, game, "--close-bottom" in sys.argv)
    failed = [name for name, c in result["checks"].items() if not c["ok"]]
    print(f"\nRESULT {key}: {'PASS' if not failed else 'FAIL ' + ', '.join(failed)}")
    if "--json" in sys.argv:
        Path(sys.argv[sys.argv.index("--json") + 1]).write_text(json.dumps(result, indent=1))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
