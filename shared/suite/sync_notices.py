# Shows save sync and game download progress as notifications, and reminds about games whose saves aren't on the share.
# Watcher decides what to show from what save sync and the copy service write, and Notifier shows it
import re
import shutil
import string
import subprocess
import time
from pathlib import Path

import save_sync
from suite_common import SHARE, WINDOWS, read_json, write_json

ON = save_sync.NOTICES_ON
# When each game was last brought up in a reminder
SEEN = SHARE / "sync-notices.json"
# A save sync shows its progress once it moved a save or ran this long, so the quick check every 15 minutes stays quiet
SHOW_AFTER = 10
# A finished notice stays this long
DONE_MS = 5000
# Games still not synced are brought up again after this long
REMIND_HOURS = 24
# The first reminder after the tray starts waits for the first sync, or this long when none comes
LOGIN_WAIT = 300
NAMES_SHOWN = 3


def is_on():
    return ON.exists()


def turn(on):
    if on:
        ON.parent.mkdir(parents=True, exist_ok=True)
        ON.touch()
    else:
        ON.unlink(missing_ok=True)


# The game's name as its file has it when the suite saw that, since the index keeps names in lower case
def game_name(key, known=None):
    return (known or {}).get(key) or string.capwords(Path(key).stem)


def size(n):
    gb = n / (1 << 30)
    return f"{gb:.1f} GB" if gb >= 1 else f"{n / (1 << 20):.0f} MB"


def names(keys, known=None):
    shown = [game_name(k, known) for k in keys[:NAMES_SHOWN]]
    more = len(keys) - len(shown)
    if more:
        return ", ".join(shown) + f" and {more} more"
    return shown[0] if len(shown) == 1 else ", ".join(shown[:-1]) + f" and {shown[-1]}"


def counts(p):
    parts = []
    if p.get("pushed"):
        parts.append(f"{p['pushed']} sent")
    if p.get("pulled"):
        parts.append(f"{p['pulled']} brought in")
    return ", ".join(parts)


def notice(key, title, body, percent=None, buttons=(), expire=0):
    return {"key": key, "title": title, "body": body, "percent": percent, "buttons": list(buttons), "expire": expire}


def close(key):
    return {"key": key, "close": True}


# Turns what save sync and the copy service report into notices. Each call gets the newest of each and what changed
# since the last one, and returns the notices to show, update or close
class Watcher:
    def __init__(self, now=None):
        self.started = now if now is not None else time.time()
        self.shown = set()
        self.speed = {}
        self.offline_told = False
        self.login_done = False
        self.seen_done = None

    # progress: save_sync.PROGRESS, alive: whether its sync still runs. stream: rom_stream.STATUS. unsynced: the
    # account's save_sync.UNSYNCED. playing: a game runs, so only what can wait for it waits. reminded: SEEN's contents
    def tick(self, now, progress, alive, stream, unsynced, playing, reminded):
        out = []
        out += self.saves(now, progress, alive, playing)
        out += self.downloads(now, stream, playing)
        if not playing:
            told = self.offline(unsynced)
            out += told or self.remind(now, unsynced, reminded)
        return out

    def saves(self, now, p, alive, playing):
        if not p:
            return []
        if p.get("done"):
            if p["done"] == self.seen_done or "saves" not in self.shown:
                self.seen_done = p["done"]
                return []
            self.seen_done = p["done"]
            self.shown.discard("saves")
            if p.get("offline"):
                return [
                    notice(
                        "saves",
                        "Saves didn't sync",
                        "The shared folder can't be reached. Your saves stay on this PC until it's back.",
                        expire=DONE_MS,
                    )
                ]
            moved = counts(p)
            return [notice("saves", "Saves synced", f"{moved[0].upper()}{moved[1:]}." if moved else "Nothing changed.", expire=DONE_MS)]
        if not alive and "saves" in self.shown:
            self.shown.discard("saves")
            return [close("saves")]
        if not alive or playing or p.get("before_game"):
            return []
        if not (p.get("pushed") or p.get("pulled") or now - p.get("started", now) >= SHOW_AFTER):
            return []
        self.shown.add("saves")
        total, checked = p.get("total") or 0, p.get("checked") or 0
        body = f"{checked} of {total} saves checked" if total else "Looking for changed saves"
        moved = counts(p)
        body += f", {moved}." if moved else "."
        return [notice("saves", "Syncing saves", body, round(100 * checked / total) if total else None, [("details", "Show details")])]

    def downloads(self, now, stream, playing):
        out = []
        games = {g["game"]: g for g in (stream or {}).get("games", []) if g.get("copying")}
        kept = {g["game"] for g in (stream or {}).get("kept", [])}
        paused = bool((stream or {}).get("paused"))
        for name, g in games.items():
            key = f"copy:{name}"
            done, total = g.get("done", 0), g.get("total", 0)
            if not total or done >= total:
                continue
            last = self.speed.get(name)
            rate = last[2] if last else 0.0
            if last and now > last[0]:
                fresh = max(0.0, (done - last[1]) / (now - last[0]))
                rate = fresh if not rate else 0.7 * rate + 0.3 * fresh
            self.speed[name] = (now, done, rate)
            if playing:
                continue
            self.shown.add(key)
            body = f"{size(done)} of {size(total)}"
            if paused:
                body += ", paused."
            elif rate > 0:
                body += f", {size(rate)}/s, about {max(1, round((total - done) / rate / 60))} min left."
            else:
                body += "."
            button = ("resume", "Resume downloads") if paused else ("pause", "Pause downloads")
            out.append(notice(key, f"Downloading {game_name(name)}", body, round(100 * done / total), [button]))
        going = {name for name, g in games.items() if g.get("total") and g.get("done", 0) < g["total"]}
        for key in sorted(k for k in self.shown if k.startswith("copy:") and k[5:] not in going):
            self.shown.discard(key)
            self.speed.pop(key[5:], None)
            finished = key[5:] in kept or (key[5:] in games and games[key[5:]].get("total"))
            if finished and not playing:
                out.append(notice(key, f"Downloaded {game_name(key[5:])}", "It now plays from this PC.", expire=DONE_MS))
            else:
                out.append(close(key))
        return out

    def offline(self, u):
        if not u:
            return []
        waiting = bool(u.get("games")) or bool(u.get("unchecked"))
        if u.get("offline") and waiting and not self.offline_told:
            self.offline_told = True
            return [notice("offline", "Saves are waiting on this PC", "The shared folder can't be reached. They're sent when it's back.")]
        if self.offline_told and not u.get("offline") and not waiting:
            self.offline_told = False
            return [notice("offline", "All saves synced", "The shared folder is back, and every save is on it.", expire=DONE_MS)]
        return []

    # Once after the tray starts, then each game again after REMIND_HOURS while it's still not synced
    def remind(self, now, u, reminded):
        if not u:
            return []
        if not self.login_done:
            if u.get("time", 0) < self.started and now - self.started < LOGIN_WAIT:
                return []
            self.login_done = True
            due = list(u.get("games", {})) + [g for g in u.get("unchecked", {}) if g not in u.get("games", {})]
        else:
            due = [g for g in list(u.get("games", {})) + list(u.get("unchecked", {})) if now - reminded.get(g, 0) >= REMIND_HOURS * 3600]
            due = list(dict.fromkeys(due))
        if not due:
            return []
        for g in due:
            reminded[g] = now
        unchecked_only = all(g not in u.get("games", {}) for g in due)
        known = u.get("names")
        title = f"{game_name(due[0], known)} hasn't synced" if len(due) == 1 else f"{len(due)} games haven't synced"
        if unchecked_only:
            body = f"A newer save from another PC may be missing for {names(due, known)}."
        elif any(u.get("games", {}).get(g, {}).get("conflict") for g in due):
            body = f"Choose which save to keep for {names(due, known)}, or its newest save stays only on this PC."
        else:
            body = f"The newest saves of {names(due, known)} are only on this PC."
        return [notice("remind", title, body, buttons=[("sync", "Sync now"), ("details", "Show details")])]


def read_reminded():
    return read_json(SEEN).get("games", {})


def write_reminded(reminded):
    try:
        write_json(SEEN, {"games": reminded})
    except OSError:
        pass


def account_unsynced():
    acct = save_sync.read_owner()
    return read_json(save_sync.account_dir(acct) / save_sync.UNSYNCED) if acct else {}


# The games of the account on this PC that aren't synced, for the details window: (name, what's wrong, label, time)
def details():
    u = account_unsynced()
    rows = []
    for key, g in sorted(u.get("games", {}).items(), key=lambda i: -i[1].get("changed", 0)):
        if g.get("conflict"):
            what = "Two PCs changed its save. Choose which to keep."
        else:
            what = f"{g['files']} save files not sent" if g["files"] != 1 else "1 save file not sent"
        rows.append((game_name(key, u.get("names")), what, "Save changed", g.get("changed") or None))
    for key, since in sorted(u.get("unchecked", {}).items(), key=lambda i: -i[1]):
        if key not in u.get("games", {}):
            rows.append((game_name(key, u.get("names")), "A newer save from another PC may be missing", "Started", since))
    return rows, u


# Shows notices. Linux sends them to the desktop's notification service with gdbus, so one per job updates in place,
# shows a progress bar and has buttons. Without gdbus, and on Windows, the tray icon's messages show the start and end
class Notifier:
    def __init__(self, tray=None, on_button=None):
        self.tray = tray
        self.on_button = on_button
        self.ids = {}
        self.told = set()
        self.gdbus = None if WINDOWS else shutil.which("gdbus")
        self.receiver = None
        if self.gdbus and on_button:
            self.listen()

    def listen(self):
        from PySide6.QtCore import SLOT, QObject, Slot
        from PySide6.QtDBus import QDBusConnection

        notifier = self

        class Receiver(QObject):
            @Slot("uint", str)
            def action(self, nid, key):
                notifier.pressed(nid, key)

            @Slot("uint", "uint")
            def closed(self, nid, _reason):
                notifier.ids = {k: v for k, v in notifier.ids.items() if v != nid}

        self.receiver = Receiver()
        bus = QDBusConnection.sessionBus()
        path, iface = "/org/freedesktop/Notifications", "org.freedesktop.Notifications"
        bus.connect("", path, iface, "ActionInvoked", self.receiver, SLOT("action(uint,QString)"))
        bus.connect("", path, iface, "NotificationClosed", self.receiver, SLOT("closed(uint,uint)"))

    def pressed(self, nid, button):
        key = next((k for k, v in self.ids.items() if v == nid), None)
        if key is not None and self.on_button:
            self.on_button(key, button)

    def show(self, n):
        if n.get("close"):
            nid = self.ids.pop(n["key"], None)
            self.told.discard(n["key"])
            if nid and self.gdbus:
                self.call("CloseNotification", f"uint32 {nid}")
            return
        if self.gdbus:
            self.send(n)
        elif n["key"] not in self.told or n.get("expire"):
            # The tray can't update a message, so only a job's first and last notices show
            self.told.add(n["key"])
            if n.get("expire"):
                self.told.discard(n["key"])
            if self.tray is not None and self.tray.isVisible():
                self.tray.showMessage(n["title"], n["body"])

    def send(self, n):
        actions = "[" + ", ".join(text(x) for key, label in n.get("buttons", []) for x in (key, label)) + "]"
        hints = "{}" if n.get("percent") is None else "{'value': <int32 %d>}" % int(n["percent"])
        out = self.call(
            "Notify",
            text("HTPC Suite"),
            f"uint32 {self.ids.get(n['key'], 0)}",
            text("htpc-suite"),
            text(n["title"]),
            text(n["body"]),
            actions,
            hints,
            f"int32 {n.get('expire') or 0}",
        )
        nid = parse_id(out)
        if n.get("expire"):
            self.ids.pop(n["key"], None)
        elif nid:
            self.ids[n["key"]] = nid

    def call(self, method, *args):
        command = [self.gdbus, "call", "--session", "--timeout", "3", "--dest", "org.freedesktop.Notifications"]
        command += ["--object-path", "/org/freedesktop/Notifications", "--method", f"org.freedesktop.Notifications.{method}", *args]
        try:
            return subprocess.run(command, capture_output=True, text=True, timeout=3).stdout
        except (OSError, subprocess.SubprocessError):
            return ""


# A string as GVariant text, so gdbus never reads a name like 1942 as a number
def text(value):
    return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"


def parse_id(out):
    m = re.search(r"uint32 (\d+)", out)
    return int(m.group(1)) if m else 0
