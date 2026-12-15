# Backend of the HTPC Suite panel in Steam, run by Decky Loader as the user and never as root
# It only calls the suite's own commands and reads the status files they write
import asyncio
import json
import os
import time

import decky

HOME = decky.DECKY_USER_HOME
SHARE = os.path.join(HOME, ".local/share/htpc-suite")
BIN = os.path.join(HOME, ".local/bin")
SAVE_SYNC = os.path.join(BIN, "htpc-save-sync")
SUITE = os.path.join(BIN, "htpc-suite")
BOTTOM = os.path.join(BIN, "ds-bottom-screen")
CLEAR = os.path.join(SHARE, "rom-stream-clear")
# The cache service rewrites its status every two seconds, so an older file means it is not running
STREAM_FRESH = 15
POLL = 30


# The suite's commands want the desktop session, since an update restarts the tray app
def session_env():
    run = f"/run/user/{os.getuid()}"
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH", "LD_LIBRARY_PATH")}
    env.update(
        HOME=HOME,
        PATH=f"{BIN}:/usr/local/bin:/usr/bin:/bin",
        XDG_RUNTIME_DIR=run,
        DBUS_SESSION_BUS_ADDRESS=f"unix:path={run}/bus",
        DISPLAY=os.environ.get("DISPLAY", ":0"),
    )
    if os.path.exists(os.path.join(run, "wayland-0")):
        env["WAYLAND_DISPLAY"] = "wayland-0"
    return env


async def run(*args, timeout=600):
    proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, env=session_env())
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        return -1, "The command took too long and was stopped. Try again."
    return proc.returncode, out.decode(errors="replace").strip()


def read_json(name):
    try:
        with open(os.path.join(SHARE, name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def last_json(text):
    for line in reversed(text.splitlines()):
        try:
            return json.loads(line)
        except ValueError:
            continue
    return None


class Plugin:
    async def status(self):
        if not os.path.exists(SAVE_SYNC):
            return {"installed": False, "saves": None, "stream": None, "updates": None, "phone": None}
        code, out = await run(SAVE_SYNC, "status", timeout=30)
        saves = json.loads(out) if code == 0 and out.startswith("{") else None
        stream = read_json("rom-stream-status.json")
        if stream and time.time() - stream.get("time", 0) > STREAM_FRESH:
            stream = None
        return {"installed": True, "saves": saves, "stream": stream, "updates": read_json("updates.json"), "phone": await self.phone()}

    async def phone(self):
        if not os.path.exists(BOTTOM):
            return None
        settings = os.path.join(HOME, ".config/htpc-suite/phone-screen")
        both = os.path.exists(os.path.join(settings, "both-screens"))
        # The game the launcher started, by its ROM file name, and its own choice over the default
        game = ""
        try:
            with open(os.path.join(HOME, ".config/ds-bottom-screen/current-game")) as f:
                game = f.read().strip()
        except OSError:
            pass
        choice = ""
        try:
            with open(os.path.join(settings, "games")) as f:
                for line in f:
                    mode, _, name = line.rstrip("\n").partition(" ")
                    if name == game:
                        choice = mode
        except OSError:
            pass
        if os.path.exists(os.path.join(settings, "off")):
            return {"on": False, "sharing": False, "virtual": False, "both": both, "game": game, "choice": choice}
        _, out = await run("systemctl", "--user", "is-active", "ds-phone-screen", "ds-virtual-screen", timeout=10)
        sharing, virtual = (out.splitlines() + ["", ""])[:2]
        return {"on": True, "sharing": sharing == "active", "virtual": virtual == "active", "both": both, "game": game, "choice": choice}

    async def set_phone(self, on):
        code, _ = await run(BOTTOM, "on" if on else "off", timeout=10)
        return code == 0

    # What DS and 3DS games show on the phone by default: both screens in portrait, or the bottom screen alone
    async def set_both(self, on):
        code, _ = await run(BOTTOM, "both", "on" if on else "off", timeout=10)
        return code == 0

    # The running game's own choice: both, bottom, or default to follow the default. It applies from the game's next start
    async def set_game_screens(self, choice):
        phone = await self.phone()
        if not phone or not phone["game"] or choice not in ("both", "bottom", "default"):
            return False
        code, _ = await run(BOTTOM, "game", choice, phone["game"], timeout=10)
        return code == 0

    # The cache service deletes every kept copy when it sees this file
    async def clear_cache(self):
        open(CLEAR, "a").close()
        return True

    async def sync_now(self):
        code, out = await run(SAVE_SYNC, "sync", timeout=300)
        return last_json(out) or {"errors": [out or f"Couldn't sync saves (exit code {code}). Try again."]}

    async def resolve(self, key, keep):
        if keep not in ("here", "shared"):
            return False
        code, _ = await run(SAVE_SYNC, "resolve", key, keep, timeout=60)
        return code == 0

    async def resolve_all(self, keep):
        if keep not in ("here", "shared"):
            return False
        code, _ = await run(SAVE_SYNC, "resolve-all", keep, timeout=120)
        return code == 0

    async def update_now(self):
        code, out = await run(SUITE, "--update-all", timeout=3600)
        return out or ("Everything is up to date" if code == 0 else f"Couldn't update (exit code {code}). Try again from HTPC Suite on the desktop.")

    # Toasts for save conflicts and updates the panel has not mentioned yet
    async def watch(self):
        seen_conflicts, seen_updates = set(), set()
        while True:
            try:
                s = await self.status()
                conflicts = set((s["saves"] or {}).get("conflicts", {}))
                if conflicts - seen_conflicts:
                    await decky.emit("conflicts", sorted(conflicts - seen_conflicts))
                seen_conflicts = conflicts
                found = set((s["updates"] or {}).get("found", []))
                if found - seen_updates:
                    await decky.emit("updates", sorted(found))
                seen_updates = found
            except Exception as e:  # noqa: BLE001
                decky.logger.warning(f"status check failed: {e!r}")
            await asyncio.sleep(POLL)

    async def _main(self):
        self.task = asyncio.get_event_loop().create_task(self.watch())

    async def _unload(self):
        self.task.cancel()
