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
            raise core.SuiteError(f"{c.name} needs {', '.join(required)} so pass --params-stdin with JSON")
        return {}
    print(f"{c.name} needs a few details")
    return {p.name: (getpass.getpass if p.secret else input)(f"  {p.prompt}: ") for p in params}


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
        print(f"{core.BY_KEY[key].name} has an update, run htpc-suite --update")
    if not behind:
        print("Every part that is on is up to date")
    try:
        count = core.suite_behind()
        print(f"HTPC Suite is {count} change{'s' if count != 1 else ''} behind, run htpc-suite --update-suite" if count
              else "HTPC Suite is up to date")
    except core.SuiteError as e:
        print(f"Could not check HTPC Suite itself: {e}")
    try:
        kiosk = core.kiosk_behind()
        print(f"The YouTube TV kiosk has an update ({kiosk}), run htpc-suite --update-suite" if kiosk
              else "The YouTube TV kiosk is up to date")
    except core.SuiteError as e:
        print(f"Could not check the YouTube TV kiosk: {e}")
    return 0


def cli_update(keys):
    unknown = [k for k in keys if k not in core.BY_KEY]
    for key in unknown:
        print(f"unknown component {key} for this platform, see --list", file=sys.stderr)
    if keys and len(unknown) == len(keys):
        return 1
    problems = core.update(keys)
    for p in problems:
        print(f"Could not update {p}", file=sys.stderr)
    return 1 if problems or unknown else 0


# What the tray's one click update runs: the parts first, then the suite and kiosk, whose installer restarts the tray
def cli_update_all():
    problems = core.update()
    for p in problems:
        print(f"Could not update {p}", file=sys.stderr)
    try:
        core.update_suite()
    except (core.SuiteError, OSError) as e:
        print(f"Could not update HTPC Suite: {e}", file=sys.stderr)
        problems.append(str(e))
    return 1 if problems else 0


def cli_switch(keys, enable, params_stdin):
    params = json.load(sys.stdin) if params_stdin else None
    failed = False
    states = core.all_states()
    for key in keys:
        c = core.BY_KEY.get(key)
        if not c:
            print(f"unknown component {key} for this platform, see --list", file=sys.stderr)
            failed = True
            continue
        try:
            core.set_state(c, enable, params if params is not None else (prompt_params(c) if enable else {}), states[key])
            word = ("installed" if enable else "uninstalled") if c.program else ("on" if enable else "off")
            print(f"{c.name} {word}")
            missing = core.missing_needs(c) if enable else []
            if missing:
                print(f"  {c.name} still needs {' and '.join(missing)}")
        except (core.SuiteError, OSError) as e:
            print(f"Could not change {c.name}: {e}", file=sys.stderr)
            failed = True
    return 1 if failed else 0


def keys_arg(value):
    return [k for k in value.split(",") if k]


def main():
    parser = argparse.ArgumentParser(description="Install programs and switch htpc suite parts on or off")
    parser.add_argument("--list", action="store_true", help="show every part and whether it is on")
    parser.add_argument("--enable", type=keys_arg, metavar="KEYS", help="comma separated parts to install or switch on")
    parser.add_argument("--disable", type=keys_arg, metavar="KEYS", help="comma separated parts to uninstall or switch off")
    parser.add_argument("--all", action="store_true", help="install and switch on every part for this platform")
    parser.add_argument("--update", type=keys_arg, nargs="?", const=[], metavar="KEYS",
                        help="update the parts that are on and out of date, or only the given ones, and keep Steam pointed at them")
    parser.add_argument("--check", action="store_true", help="list parts with updates and whether HTPC Suite itself is behind")
    parser.add_argument("--update-suite", action="store_true",
                        help="pull the newest HTPC Suite and YouTube TV kiosk into their checkouts and install them")
    parser.add_argument("--update-all", action="store_true", help="update the parts, then HTPC Suite and the YouTube TV kiosk")
    parser.add_argument("--params-stdin", action="store_true", help="read details like the share login as JSON on stdin")
    parser.add_argument("--refresh-files", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--save-sgdb-key", action="store_true", help="read a SteamGridDB API key on stdin and save it")
    parser.add_argument("--reset", action="store_true", help="put back everything the suite changed")
    parser.add_argument("--hidden", action="store_true", help="start in the tray")
    args = parser.parse_args()

    if args.refresh_files:
        core.refresh_user_files()
        core.place_configs()
        return 0
    if args.save_sgdb_key:
        core.save_secret(core.SGDB_KEY.unless_exists, sys.stdin.read())
        return 0
    if args.reset:
        problems = core.reset()
        for p in problems:
            print(f"Could not put back {p}", file=sys.stderr)
        return 1 if problems else 0
    if args.list:
        cli_list()
        return 0
    if args.update is not None:
        return cli_update(args.update)
    if args.check:
        return cli_check()
    if args.update_all:
        return cli_update_all()
    if args.update_suite:
        try:
            core.update_suite()
        except (core.SuiteError, OSError) as e:
            print(f"Could not update HTPC Suite: {e}", file=sys.stderr)
            return 1
        return 0
    enable = [c.key for c in core.AVAILABLE] if args.all else args.enable
    if enable or args.disable:
        codes = [cli_switch(keys, on, args.params_stdin) for keys, on in ((enable, True), (args.disable, False)) if keys]
        return max(codes)
    import suite_gui

    return suite_gui.run(args.hidden)


if __name__ == "__main__":
    sys.exit(main())
