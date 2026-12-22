#!/usr/bin/env python3
# Tray app and command line that install programs and switch each part of the htpc suite on or off
import argparse
import getpass
import json
import sys

import suite_core as core

APP_NAME = "HTPC Suite"
INSTANCE_KEY = f"htpc-suite-{getpass.getuser()}"


def prompt_params(c):
    params = c.params
    if not params:
        return {}
    if not sys.stdin.isatty():
        required = [p.name for p in params if p.required]
        if required:
            raise core.SuiteError(f"{c.name} needs {', '.join(required)}, so pass them as JSON with --params-stdin")
        return {}
    print(f"{c.name} needs a few details")
    answers = {}
    for p in params:
        if p.example:
            print(f"  {p.example}")
        answers[p.name] = (getpass.getpass if p.secret else input)(f"  {p.prompt}: ")
    return answers


def cli_list():
    states = core.all_states()
    behind = core.outdated()
    for group in core.GROUPS:
        print(group)
        for c in core.AVAILABLE:
            if c.group == group:
                print(f"  {'on ' if states[c.key] else 'off'}  {c.key:<18} {c.name}" + ("  (update available)" if c.key in behind else ""))


def cli_check():
    behind = sorted(core.outdated())
    for key in behind:
        print(f"{core.BY_KEY[key].name} has an update. To install it, run htpc-suite --update")
    if not behind:
        print("Every part that's on is up to date")
    try:
        count = core.suite_behind()
        print(
            f"HTPC Suite is {count} change{'s' if count != 1 else ''} behind. To update it, run htpc-suite --update-suite"
            if count
            else "HTPC Suite is up to date"
        )
    except core.SuiteError as e:
        print(f"Couldn't check for HTPC Suite updates: {e}")
    newer, problems = core.add_ons_behind()
    for name in newer.values():
        print(f"{name} has an update. To install it, run htpc-suite --update-suite")
    for problem in problems:
        print(problem)
    return 0


def cli_update(keys, confirmed):
    unknown = [k for k in keys if k not in core.BY_KEY]
    for key in unknown:
        print(f"{key} isn't a part on this platform. To see the parts, run htpc-suite --list", file=sys.stderr)
    if keys and len(unknown) == len(keys):
        return 1
    problems = core.update(keys, confirmed)
    for p in problems:
        print(f"Couldn't update {p}", file=sys.stderr)
    return 1 if problems or unknown else 0


# What the tray's one click update runs: the parts first, then the suite, whose installer restarts the tray
def cli_update_all(confirmed):
    problems = core.update(confirmed=confirmed)
    for p in problems:
        print(f"Couldn't update {p}", file=sys.stderr)
    # The installer restarts the tray, which shows its result, so it carries these too or they would be lost
    core.save_update_problems(problems)
    try:
        if not core.update_suite():
            core.save_update_problems([])
    except (core.SuiteError, OSError) as e:
        core.save_update_problems([])
        print(f"Couldn't update HTPC Suite: {e}", file=sys.stderr)
        problems.append(str(e))
    return 1 if problems else 0


# A change to something that was there before HTPC Suite needs --confirmed or a yes at the terminal
def allowed(c, action, confirmed):
    change = core.existing_change(c, action)
    if not change or confirmed:
        return True
    print(change)
    if sys.stdin.isatty():
        return input("Continue? [y/N] ").strip().lower() in ("y", "yes")
    print(f"Skipped {c.name}. Run it again with --confirmed to allow this change.")
    return False


def cli_switch(keys, enable, params_stdin, confirmed):
    params = json.load(sys.stdin) if params_stdin else None
    failed = False
    states = core.all_states()
    for key in keys:
        c = core.BY_KEY.get(key)
        if not c:
            print(f"{key} isn't a part on this platform. To see the parts, run htpc-suite --list", file=sys.stderr)
            failed = True
            continue
        if states[key] != enable and not allowed(c, "enable" if enable else "disable", confirmed):
            continue
        try:
            core.set_state(c, enable, params if params is not None else (prompt_params(c) if enable else {}), states[key])
            word = ("is installed" if enable else "is uninstalled") if c.program else ("is on" if enable else "is off")
            print(f"{c.name} {word}")
        except (core.SuiteError, OSError) as e:
            print(f"Couldn't change {c.name}: {e}", file=sys.stderr)
            failed = True
    return 1 if failed else 0


def cli_provision(confirmed):
    try:
        channel, steps = core.provision_plan()
        if channel:
            core.set_update_channel(channel)
            print(f"Update channel: {channel.capitalize()}")
        core.apply_profile_choices()
    except (core.SuiteError, OSError, ValueError) as e:
        print(f"Couldn't read the setup profile: {e}", file=sys.stderr)
        return 1
    failed = provision_pass(steps, confirmed)
    if failed:
        print("Trying the parts that failed once more")
        failed = provision_pass(failed, confirmed)
    return 1 if failed else 0


# Turns on the parts of a setup profile that are off, and returns the ones that failed
def provision_pass(steps, confirmed):
    failed = []
    states = core.all_states()
    for c, params in steps:
        if states[c.key]:
            print(f"{c.name} {'is already installed' if c.program else 'is already on'}")
            continue
        if not allowed(c, "enable", confirmed):
            continue
        try:
            first = core.needed_first(c)
            if first:
                core.set_state(first, True)
                print(f"{first.name} is on")
            core.set_state(c, True, params, False)
            print(f"{c.name} {'is installed' if c.program else 'is on'}")
        except (core.SuiteError, OSError) as e:
            print(f"Couldn't change {c.name}: {e}", file=sys.stderr)
            failed.append((c, params))
    return failed


def cli_save_profile():
    try:
        missing = core.save_profile()
    except (core.SuiteError, OSError, ValueError) as e:
        print(f"Couldn't save the setup profile: {e}", file=sys.stderr)
        return 1
    print(f"Saved this PC's setup to {core.PROVISION}")
    for key, name in missing:
        secret = any(p.name == name and p.secret for p in core.BY_KEY[key].spec.params)
        print(f"Add {name} under [{key}] in {core.CREDENTIALS if secret else core.PROVISION}, since the suite can't read the saved one back")
    return 0


def keys_arg(value):
    return [k for k in value.split(",") if k]


def main():
    parser = argparse.ArgumentParser(description="Install programs and turn HTPC Suite parts on or off")
    parser.add_argument("--list", action="store_true", help="show every part and whether it's on")
    parser.add_argument("--enable", type=keys_arg, metavar="KEYS", help="install or turn on these parts (comma-separated)")
    parser.add_argument("--disable", type=keys_arg, metavar="KEYS", help="uninstall or turn off these parts (comma-separated)")
    parser.add_argument("--all", action="store_true", help="install and turn on every part for this platform")
    parser.add_argument(
        "--update",
        type=keys_arg,
        nargs="?",
        const=[],
        metavar="KEYS",
        help="update the parts that are on and out of date, or only the given ones, and keep Steam pointed at them",
    )
    parser.add_argument("--check", action="store_true", help="list parts with updates and check whether HTPC Suite itself has updates")
    parser.add_argument(
        "--update-suite", action="store_true", help="pull the newest HTPC Suite and its add-ons into their checkouts and install them"
    )
    parser.add_argument("--update-all", action="store_true", help="update the parts, then HTPC Suite and its add-ons")
    parser.add_argument(
        "--channel", nargs="?", const="", choices=["", *core.CHANNELS], help="show the update channel, or set it to stable or nightly"
    )
    parser.add_argument("--confirmed", action="store_true", help="allow changes to programs and files that were on this PC before HTPC Suite")
    parser.add_argument(
        "--provision",
        action="store_true",
        help="turn on the parts in ~/.config/htpc-suite/provision.toml with the details there and in credentials.toml",
    )
    parser.add_argument(
        "--save-profile", action="store_true", help="write this PC's parts, details and choices as the setup profile --provision uses"
    )
    parser.add_argument("--params-stdin", action="store_true", help="read details like the share's user name and password as JSON from stdin")
    parser.add_argument("--patched-azahar", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--refresh-files", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--repoint-steam", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--steam-job", metavar="FILE", help=argparse.SUPPRESS)
    parser.add_argument("--save-sgdb-key", action="store_true", help="read a SteamGridDB API key from stdin and save it")
    parser.add_argument("--reset", action="store_true", help="undo everything HTPC Suite changed")
    parser.add_argument("--hidden", action="store_true", help="start in the system tray")
    parser.add_argument("--check-now", action="store_true", help="ask the running tray app to check for updates now")
    parser.add_argument("--pair-code", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--phone-hotspot", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    # The phone's WiFi network for one game, started by ds-phone-screen: up once the game's download is done, down when
    # ds-phone-screen stops this process at the game's close
    if args.phone_hotspot:
        import signal
        import threading

        import phone_hotspot

        done = threading.Event()
        signal.signal(signal.SIGTERM, lambda *_: done.set())
        signal.signal(signal.SIGINT, lambda *_: done.set())
        phone_hotspot.run_for_game(done, note=lambda line: print(line, flush=True))
        return 0

    # The phone pairing QR code over a game, started by ds-phone-screen
    if args.pair_code:
        import suite_gui

        return suite_gui.pair_code_main()
    if args.patched_azahar:
        core.install_patched_azahar()
        return 0
    if args.refresh_files:
        core.retire_vnc()
        core.retire_emudeck_hook()
        core.move_phone_settings()
        core.refresh_user_files()
        core.refresh_phone_screen()
        core.refresh_settings()
        core.place_configs()
        core.place_launchers()
        return 0
    if args.repoint_steam:
        return core.repoint_when_steam_is_free()
    if args.steam_job:
        return core.finish_steam_job(args.steam_job)
    if args.save_sgdb_key:
        core.save_secret(core.SGDB_KEY.unless_exists, sys.stdin.read())
        return 0
    if args.reset:
        problems = core.reset()
        for p in problems:
            print(f"Couldn't undo the change to {p}", file=sys.stderr)
        return 1 if problems else 0
    if args.save_profile:
        return cli_save_profile()
    if args.provision:
        return cli_provision(args.confirmed)
    if args.list:
        cli_list()
        return 0
    if args.channel is not None:
        if args.channel:
            core.set_update_channel(args.channel)
        print(f"Update channel: {core.update_channel().capitalize()}")
        return 0
    if args.update is not None:
        return cli_update(args.update, args.confirmed)
    if args.check:
        return cli_check()
    if args.update_all:
        return cli_update_all(args.confirmed)
    if args.update_suite:
        try:
            core.update_suite()
        except (core.SuiteError, OSError) as e:
            print(f"Couldn't update HTPC Suite: {e}", file=sys.stderr)
            return 1
        return 0
    enable = core.every_part() if args.all else args.enable
    if enable or args.disable:
        codes = [cli_switch(keys, on, args.params_stdin, args.confirmed) for keys, on in ((enable, True), (args.disable, False)) if keys]
        return max(codes)
    if args.check_now:
        return check_now()
    return start_tray(args.hidden)


# The deb and rpm packages run this for each signed in user after an upgrade, so the new version is offered at once. With
# no tray app running there is nothing to tell, and the next one checks soon after it starts
def check_now():
    from PySide6.QtCore import QCoreApplication

    import suite_gui

    app = QCoreApplication.instance() or QCoreApplication(sys.argv[:1])  # noqa: F841 Qt wants one for its sockets
    told = suite_gui.show_running(b"check", tries=1)
    print("Asked HTPC Suite to check for updates" if told else "HTPC Suite isn't running, so it checks for updates when it starts")
    return 0


TRAY_CRASH_LOG = core.SHARE / "tray-crash.log"


# pythonw and autostart have no console, so a tray app that can't start (a broken PySide6 on 20 November 2026) used to
# vanish without a word. The traceback goes to a log and a popup that needs no Qt says where it is
def start_tray(hidden):
    try:
        import suite_gui

        return suite_gui.run(hidden)
    except Exception:  # noqa: BLE001 anything that stops the tray must be reported, whatever it is
        import time
        import traceback

        text = traceback.format_exc()
        try:
            with open(TRAY_CRASH_LOG, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\n{text}\n")
        except OSError:
            pass
        report_crash(f"{APP_NAME} couldn't start: {text.strip().splitlines()[-1]}\n\nDetails are in {TRAY_CRASH_LOG}")
        return 1


def report_crash(message):
    print(message, file=sys.stderr)
    try:
        if core.WINDOWS:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, message, APP_NAME, 0x10)
        elif core.shutil.which("notify-send"):
            core.run(["notify-send", "--urgency=critical", APP_NAME, message])
    except Exception:  # noqa: BLE001 the log already has it, so a popup that fails changes nothing
        pass


if __name__ == "__main__":
    sys.exit(main())
