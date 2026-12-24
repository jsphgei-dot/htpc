#!/usr/bin/env python3
# Ranks the jobs that read from the game share through a note per job in a folder, on Linux and Windows alike
# An outranked job slows to a trickle until the jobs above it end, and the newest job goes first within one priority
import json
import os
import threading
import time
from pathlib import Path

from suite_common import SHARE

JOBS = SHARE / "share-jobs"
# Lower numbers go first
SAVES, PLAYING, KEEP = 0, 1, 2
# A job that moves data touches its note this often, and a note untouched for MAX_AGE counts for nothing
BEAT = 60
MAX_AGE = 6 * 3600
# Bytes per second an outranked job still moves
TRICKLE = 256 << 10
# How often an outranked job checks whether it may speed up again
STEP = 0.5
# The notes are read at most this often
RESCAN = 1.0
# How long an ending job keeps trying to delete its note while another job reads it, which Windows refuses
LET_GO = 1.0


def alive(pid):
    import save_sync

    return save_sync.pid_alive(pid)


class Job:
    """One job reading from the share, which other jobs can see while it runs"""

    def __init__(self, priority, what, log=None, jobs=None):
        self.priority, self.what, self.log = priority, what, log
        self.jobs = Path(jobs or JOBS)
        self.started = time.time_ns()
        self.path = self.jobs / f"{os.getpid()}-{self.started}.json"
        self.done = threading.Event()
        self.scanned = self.touched = 0
        self.above = None
        self.slowed = None

    def __enter__(self):
        try:
            self.jobs.mkdir(parents=True, exist_ok=True)
            note = {"priority": self.priority, "started": self.started, "pid": os.getpid(), "what": self.what}
            self.path.write_text(json.dumps(note))
        except OSError:
            pass
        self.touched = time.monotonic()
        return self

    def __exit__(self, *_):
        self.done.set()
        # An empty note ranks above nothing, so one that can't be deleted holds no other job back
        try:
            if self.path.exists():
                self.path.write_text("")
        except OSError:
            pass
        until = time.monotonic() + LET_GO
        while True:
            try:
                return self.path.unlink(missing_ok=True)
            except OSError:
                if time.monotonic() > until:
                    return
            time.sleep(0.02)

    # What the highest job above this one is doing, or None, read from the notes at most once a second
    def outranked(self):
        now = time.monotonic()
        if self.scanned and now - self.scanned < RESCAN:
            return self.above
        self.scanned = now
        best = None
        try:
            notes = list(self.jobs.glob("*.json"))
        except OSError:
            notes = []
        for p in notes:
            if p == self.path:
                continue
            try:
                other = json.loads(p.read_text())
                rank = (int(other["priority"]), -int(other["started"]))
                if time.time() - p.stat().st_mtime > MAX_AGE or not alive(int(other["pid"])):
                    p.unlink(missing_ok=True)
                    continue
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if rank < (self.priority, -self.started) and (best is None or rank < best[0]):
                best = (rank, other.get("what") or "another job")
        self.above = best and best[1]
        return self.above

    # Called after each piece the job moved. While outranked it waits long enough to stay at the trickle rate, and it
    # returns early once nothing outranks it
    def took(self, size, cancel=None):
        if time.monotonic() - self.touched > BEAT:
            self.touched = time.monotonic()
            try:
                os.utime(self.path)
            except OSError:
                pass
        wait = cancel or self.done
        owed = size / TRICKLE
        while owed > 0:
            above = self.outranked()
            if above != self.slowed:
                if self.log:
                    self.log(f"{self.what} slowed down for {above}" if above else f"{self.what} is back to full speed")
                self.slowed = above
            if not above or wait.wait(min(STEP, owed)):
                return
            owed -= STEP
