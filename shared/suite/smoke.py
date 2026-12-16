#!/usr/bin/env python3
# Read only smoke test of the parts this PC should have on, by TESTING.md case. It starts and writes nothing
# Usage: smoke.py [--json FILE]
import concurrent.futures
import hashlib
import json
import os
import subprocess
import sys
import time

import suite_core as core

PROBE_TIMEOUT = 30
PROFILE = core.CONFIG / "provision.toml"
CHECKS = []


class Skip(Exception):
    pass


def check(case, part=None, timeout=PROBE_TIMEOUT):
    def register(probe):
        CHECKS.append((case, part, probe, timeout))
        return probe

    return register


def run(args, timeout=10):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


# The anonymous device id TESTING.md uses for this PC
def device_id():
    if core.WINDOWS:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as key:
            machine = winreg.QueryValueEx(key, "MachineGuid")[0]
    else:
        machine = open("/etc/machine-id").read().strip()
    return hashlib.sha256(f"htpc-suite:{machine}".encode()).hexdigest()[:8]


# Lines from the last day of a log that look like errors
def recent_errors(path, words=("error", "failed", "traceback", "couldn't")):
    try:
        if time.time() - path.stat().st_mtime > 86400:
            return []
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]
    except OSError:
        return []
    return [line for line in lines if any(word in line.lower() for word in words)]


# The parts the setup profile lists, or None on a PC without one
def wanted_parts():
    if not PROFILE.exists():
        return None
    import tomllib

    return set(tomllib.loads(PROFILE.read_text(encoding="utf-8")).get("parts", []))


# Part states without winget, whose export writes a file and takes up to 40 s on Windows
def cheap_states():
    slow = [c for c in core.AVAILABLE if c.spec.kind == "winget" or c.spec.legacy_winget]
    states = core.all_states([c for c in core.AVAILABLE if c not in slow])
    for c in slow:
        if c.spec.kind != "winget":
            states[c.key] = bool(core.Release.installed(c) or core.Release.legacy(c))
        elif c.key == "steam":
            import steam_games

            states[c.key] = (steam_games.steam_root() / "steam.exe").exists()
        else:
            states[c.key] = c.key == "vigembus" and "ViGEmBus" in run(["sc", "query", "ViGEmBus"]).stdout
    return states


@check("INS-02")
def parts_match_the_profile():
    states = cheap_states()
    wanted = wanted_parts()
    if wanted is None:
        raise Skip(f"no profile, so the {sum(states.values())} parts that are on are tested")
    off = sorted(key for key in wanted if not states.get(key))
    extra = sorted(key for key, on in states.items() if on and key not in wanted)
    if off:
        raise AssertionError(f"the profile wants these on, but they're off: {', '.join(off)}")
    return f"all {len(wanted)} profile parts on" + (f", also on: {', '.join(extra)}" if extra else "")


@check("INS-09")
def parts_have_what_they_need():
    states = cheap_states()
    missing = {c.key: core.missing_needs(c) for c in core.AVAILABLE if states[c.key]}
    missing = {key: needs for key, needs in missing.items() if needs}
    if missing:
        raise AssertionError("; ".join(f"{key} lacks {', '.join(needs)}" for key, needs in missing.items()))


def run_one(part, probe, timeout, states, pool):
    if part and not states.get(part):
        return "SKIP", "part is off" if part in states else "part isn't on this platform"
    started = time.time()
    future = pool.submit(probe)
    try:
        note = future.result(timeout=timeout)
        return "PASS", f"{note or ''} ({time.time() - started:.1f}s)".strip()
    except concurrent.futures.TimeoutError:
        return "FAIL", f"no answer in {timeout}s"
    except Skip as e:
        return "SKIP", str(e)
    except Exception as e:
        return "FAIL", f"{type(e).__name__}: {e}"


def main():
    sys.modules["smoke"] = sys.modules[__name__]
    import smoke_probes  # noqa: F401

    states = cheap_states()
    wanted = wanted_parts()
    if wanted is not None:
        # Treats a part the profile wants as on so its probes run and fail when it is off
        states = {key: on or key in wanted for key, on in states.items()}
    results = []
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=4)
    for case, part, probe, timeout in CHECKS:
        status, note = run_one(part, probe, timeout, states, pool)
        results.append({"case": case, "part": part, "check": probe.__name__, "status": status, "note": note})
        print(f"{status:4}  {case:7} {part or '':20} {probe.__name__:42} {note}", flush=True)
    counts = {status: sum(1 for r in results if r["status"] == status) for status in ("PASS", "FAIL", "SKIP")}
    print(f"\n{counts['PASS']} passed, {counts['FAIL']} failed, {counts['SKIP']} skipped on {device_id()}")
    if "--json" in sys.argv:
        path = sys.argv[sys.argv.index("--json") + 1]
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"device": device_id(), "time": time.strftime("%F %T"), "results": results}, f, indent=1)
    sys.stdout.flush()
    # Exits without waiting for a probe still stuck on a share
    os._exit(1 if counts["FAIL"] else 0)


if __name__ == "__main__":
    main()
