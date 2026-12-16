# The per part probes smoke.py runs. Each reads only and names the TESTING.md case it stands for
import os
import re
import shutil
import time

import suite_core as core
from smoke import Skip, check, recent_errors, run

SHARE_TIMEOUT = 8


def need(condition, problem):
    if not condition:
        raise AssertionError(problem)


def log_is_clean(path, words=("error", "failed", "traceback", "couldn't")):
    errors = recent_errors(path, words)
    need(not errors, f"{len(errors)} error lines in {path.name} today, last: {errors[-1].strip()[:160] if errors else ''}")


@check("INS-13")
def installed_build_matches_checkout():
    source = core.source()
    repo = source["repo"]
    head = run(["git", "-C", repo, "rev-parse", "HEAD"]).stdout.strip()
    branch = "origin/" + core.update_channel()
    behind = run(["git", "-C", repo, "rev-list", "--count", f"{source['commit']}..{branch}"]).stdout.strip()
    need(behind in ("", "0"), f"the installed build is {behind} commits behind {branch} as last fetched")
    need(source["commit"] == head, f"the installed build {source['commit'][:7]} isn't the checkout's {head[:7]}")
    return f"{head[:7]} on {core.update_channel()}"


@check("INS-11")
def last_update_left_no_problems():
    problems = core.SHARE / "suite-update.problems"
    need(not problems.exists() or not problems.read_text(encoding="utf-8").strip(), "suite-update.problems lists a failed part")
    log_is_clean(core.SHARE / "steam-update.log", ("couldn't update", "a game stayed open"))


@check("TRY-05")
def tray_runs_without_crashes():
    crash = core.SHARE / "tray-crash.log"
    need(not crash.exists() or time.time() - crash.stat().st_mtime > 86400, "tray-crash.log has a crash from the last day")
    if core.WINDOWS:
        listing = run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\").CommandLine"]).stdout
    else:
        listing = run(["pgrep", "-u", str(os.getuid()), "-af", "htpc_suite[.]py"]).stdout
    need("htpc_suite.py" in listing, "the tray app isn't running")


@check("TRY-06")
def runtime_has_its_modules():
    import PySide6.QtNetwork  # noqa: F401
    import PySide6.QtWidgets  # noqa: F401
    import tomllib  # noqa: F401

    if not core.WINDOWS:
        import evdev  # noqa: F401


@check("SHR-02", "rom-share")
def share_lists_games():
    link = core.ROM_SHARE_LINK
    need(os.path.lexists(link), f"{link} is missing")
    entries = os.listdir(link)
    need(entries, "the share is mounted but empty")
    return f"{len(entries)} folders"


@check("SGM-01", "steam-games")
def steam_shortcuts_point_at_real_programs():
    import steam_games

    need(steam_games.is_applied(), "the shortcut record says they aren't in place")
    stale = steam_games.stale()
    need(not stale, f"{len(stale)} shortcuts point at moved programs: {', '.join(map(str, stale[:5]))}")


@check("SAV-02", "save-sync")
def save_sync_has_an_account_and_no_conflicts():
    import save_sync

    state = save_sync.status()
    need(state["on"], "save-sync-on is missing")
    need(state["account"], "no Steam account chosen for save sync")
    need(not state["conflicts"], f"{len(state['conflicts'])} save conflicts wait for a choice")
    log_is_clean(save_sync.LOG, ("share dropped", "no steam account", "failed", "traceback"))
    return f"last sync {state['last_sync']}"


@check("RPO-01", "remote-play-off")
def remote_play_stays_off():
    need(not core.RemotePlayOff.outdated([core.BY_KEY["remote-play-off"]]), "an account has Remote Play turned back on")


@check("INS-09", "youtube-tv-kiosk")
def kiosk_has_brave_and_antimicrox():
    missing = core.missing_needs(core.BY_KEY["youtube-tv-kiosk"])
    need(not missing, f"missing {', '.join(missing)}")


@check("PHN-01", "phone-screen")
def sunshine_is_installed():
    need(core.SUNSHINE_APP.exists(), f"{core.SUNSHINE_APP} is missing")


@check("PWR-01", "power-saving")
def power_saving_has_a_method():
    import power_saving

    method = power_saving.method()
    need(method, "no way to switch power profiles was found")
    return method


if not core.WINDOWS:

    def unit_active(name, user=True):
        scope = ["--user"] if user else []
        state = run(["systemctl", *scope, "is-active", name]).stdout.strip()
        need(state == "active", f"{name} is {state}")
        restarts = run(["systemctl", *scope, "show", name, "-p", "NRestarts", "--value"]).stdout.strip()
        need(int(restarts or 0) < 5, f"{name} restarted {restarts} times")

    @check("EMU-07")
    def emulators_are_in_the_suite_installation():
        flatpaks = [c for c in core.AVAILABLE if c.spec.kind == "flatpak" and core.is_enabled(c)]
        if not flatpaks:
            raise Skip("no Flatpak parts are on")
        listing = run(["flatpak", "list", "--installation=htpc-suite", "--app", "--columns=application,branch,origin"]).stdout
        refs = [line.split("\t") for line in listing.splitlines()]
        missing = [c.key for c in flatpaks if not any(ref[0] == c.spec.target for ref in refs)]
        need(not missing, f"not in the htpc-suite installation: {', '.join(missing)}")
        doubled = sorted({ref[0] for ref in refs if sum(other[0] == ref[0] for other in refs) > 1})
        need(not doubled, f"more than one branch installed: {', '.join(doubled)}")
        return f"{len(flatpaks)} apps"

    @check("DKL-02", "decky-loader")
    def decky_loader_runs():
        unit_active("plugin_loader", user=False)

    @check("LNK-01", "rom-links", timeout=200)
    def rom_links_dry_run_is_clean():
        last = run(["journalctl", "--user", "-u", "rom-links.service", "-n", "20", "-o", "cat", "--no-pager"]).stdout
        lines = [line for line in last.splitlines() if "games linked" in line or "not mounted" in line]
        need(not lines or "not mounted" not in lines[-1], "the last timed run found the share unmounted and changed nothing")
        result = run([shutil.which("htpc-rom-links") or "htpc-rom-links", "--dry-run"], timeout=190)
        output = (result.stdout + result.stderr).strip()
        if "not mounted or is empty" in output:
            raise Skip("the share is away")
        need(result.returncode == 0, output.splitlines()[-1] if output else f"exit {result.returncode}")
        return output.splitlines()[-1][:100] if output else ""

    @check("STR-01", "rom-stream")
    def stream_cache_is_alive():
        unit_active("htpc-stream.service")
        status = core.read_json(core.SHARE / "rom-stream-status.json", {})
        age = time.time() - status.get("time", 0)
        need(age < 30, f"rom-stream-status.json is {age:.0f}s old, so the service is stuck")
        log_is_clean(core.SHARE / "rom-stream.log", ("tidy failed", "could not list", "traceback"))
        return f"{len(status.get('kept', []))} games kept"

    @check("WIN-02", "window-rules")
    def window_rules_listed():
        need(core.is_enabled(core.BY_KEY["window-rules"]), "a suite window rule is missing from kwinrulesrc")

    @check("CCH-01", "emudeck-couch")
    def emudeck_hook_in_place():
        couch = core.HOME / ".config/EmuDeck/htpc-couch.sh"
        need(couch.exists(), f"{couch} is missing")
        need(run(["bash", "-n", str(couch)]).returncode == 0, "htpc-couch.sh has a syntax error")

    @check("MOT-01", "motion")
    def motion_server_runs():
        unit_active("htpc-motion.service")

    @check("L3R-01", "l3r3-quit")
    def quit_helper_runs():
        unit_active("l3r3-quit.service")

    @check("SCR-01", "screen-on")
    def screen_stays_on():
        need(core.is_enabled(core.BY_KEY["screen-on"]), "KDE dims or turns off the screen when idle")

    @check("KSK-05", "youtube-tv-kiosk")
    def kiosk_logged_no_errors_today():
        import steam_input_check

        path = steam_input_check.KIOSK_ERRORS
        if not path.exists() or time.time() - path.stat().st_mtime > 86400:
            return "no errors today"
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        raise AssertionError(f"{len(lines)} kiosk errors logged, last: {lines[-1][:160]}")

    @check("DKP-01", "decky-panel")
    def decky_panel_installed():
        need(core.is_enabled(core.BY_KEY["decky-panel"]), "the HTPC Suite plugin isn't in Decky's plugins")

    @check("USB-02", "usb-wake")
    def usb_wake_unit_not_failed():
        state = run(["systemctl", "is-failed", "usb-wake.service"]).stdout.strip()
        need(state != "failed", "usb-wake.service failed")

    @check("SAU-01", "steam-autostart")
    def steam_starts_at_sign_in():
        entry = core.HOME / ".config/autostart/steam.desktop"
        command = next((line[5:].split()[0] for line in entry.read_text().splitlines() if line.startswith("Exec=")), "")
        need(shutil.which(command), f"the autostart command {command} doesn't exist")

    @check("ALG-02", "autologin")
    def signs_in_by_itself():
        need(core.is_enabled(core.BY_KEY["autologin"]), "automatic sign in doesn't name this user")

else:

    @check("EST-01", "emulator-settings")
    def emulator_settings_current():
        import emulator_settings
        import steam_games

        need(emulator_settings.is_applied(), "the settings record isn't on")
        record = core.read_json(emulator_settings.RECORD, {})
        new = sorted(set(emulator_settings.installed(steam_games.find_exe)) - set(record.get("emulators", [])))
        need(not new, f"no settings yet for {', '.join(new)}")
        need(record.get("stamp") == emulator_settings.wanted_stamp(), "the settings are from an older suite")
        need(not record.get("bezels_pending"), "bezels are still waiting to be added")

    @check("EMU-05")
    def portable_emulators_are_in_programs():
        releases = [c for c in core.AVAILABLE if c.spec.kind == "release" and core.Release.installed(c)]
        missing = []
        for c in releases:
            exe = getattr(c.spec, "exe", None)
            if not core.Release.installed(c) or (exe and not (core.Release.folder(c) / exe).exists()):
                missing.append(c.key)
        need(not missing, f"not in the suite's programs folder: {', '.join(missing)}")
        return f"{len(releases)} programs"

    def task_ran_fine(name):
        listing = run(["schtasks", "/Query", "/TN", name, "/V", "/FO", "LIST"]).stdout
        need(listing, f"the task {name} is missing")
        result = next((line.split(":", 1)[1].strip() for line in listing.splitlines() if line.startswith("Last Result")), "")
        need(result in ("0", "267009", "267011", ""), f"{name} last ended with {result}")

    @check("LNK-03", "rom-links", timeout=200)
    def rom_links_task_and_dry_run():
        import sys

        task_ran_fine("HTPC ROM links")

        result = run([sys.executable, str(core.SHARE / "rom_links.py"), "--dry-run"], timeout=190)
        output = (result.stdout + result.stderr).strip()
        if "not mounted or is empty" in output:
            raise Skip("the share is away")
        need(result.returncode == 0, output.splitlines()[-1] if output else f"exit {result.returncode}")
        return output.splitlines()[-1][:100] if output else ""

    @check("L3R-01", "l3r3-quit")
    def quit_helper_runs():
        task_ran_fine("L3R3 Quit")
        listing = run(["tasklist", "/FI", "IMAGENAME eq l3r3-quit.exe"]).stdout
        need("l3r3-quit.exe" in listing, "l3r3-quit.exe isn't running")
        import steam_input_check

        log_is_clean(steam_input_check.L3R3_LOG, ("exception", "error"))

    @check("PLY-01")
    def recent_launches_attached():
        import steam_input_check

        log_is_clean(steam_input_check.PLAY_LOG, ("play.py failed", "traceback"))

    @check("DEV-01", "developer-mode")
    def developer_mode_on():
        need(core.is_enabled(core.BY_KEY["developer-mode"]), "developer mode is off")

    @check("GBR-01", "game-bar-off")
    def game_bar_stays_off():
        need(core.is_enabled(core.BY_KEY["game-bar-off"]), "a Game Bar setting is back on")

    @check("SAU-02", "steam-autostart")
    def steam_starts_in_big_picture():
        value = core.RunKey.read("Steam") or ""
        need("-bigpicture" in value, "the Run key doesn't start Big Picture")
        need(os.path.isfile(value.split('"')[1]), "the Run key's Steam path doesn't exist")

    @check("CWK-01", "controller-wake")
    def a_controller_can_wake():
        armed = run(["powercfg", "/devicequery", "wake_armed"]).stdout
        need(re.search(core.CONTROLLERS, armed, re.I), "no controller may wake the PC (is one plugged in?)")

    @check("VGB-01", "vigembus")
    def test_pad_driver_ready():
        need("RUNNING" in run(["sc", "query", "ViGEmBus"]).stdout, "the ViGEmBus service isn't running")
        import vgamepad  # noqa: F401
