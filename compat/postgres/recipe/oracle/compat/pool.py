"""A pool of fresh databases for the isolated checks.

Creating a database takes about 50 ms on PostgreSQL and 4 to 11 seconds on
YugabyteDB. A check that waits for its own database spends most of its time
there. The pool keeps `size` databases ready on every side, made by
`creators` threads, and one thread drops the used ones in the background.
No database is used by two checks.
"""
import itertools
import os
import queue
import threading
import time

import psycopg

from compat import db, replay
from compat.alone import InfrastructureError, _Unverified, infrastructure

PUT_WAIT_S = 0.2  # how often a blocked creator checks whether the pool is closing


def _create(subject: str, name: str) -> None:
    """Drop a stale database of that name, then create it, on every side."""
    for side in db.SIDES:
        full = f"{db.base_db(subject, side)}_{name}"
        db.drop_db(subject, side, full)
        db.ensure_db(subject, side, full)


def _drop(subject: str, name: str) -> None:
    for side in db.SIDES:
        try:
            db.drop_db(subject, side, f"{db.base_db(subject, side)}_{name}")
        except psycopg.Error:
            pass  # the next pool's creator drops a stale name before using it


def wanted(subject: str) -> bool:
    """Whether a subject's checks use the pool: POOL=0 or POOL=1 when set,
    else the subject's own setting."""
    env = os.environ.get("POOL")
    if env in ("0", "1"):
        return env == "1"
    return db.SUBJECTS[subject].pool


class Pool:
    def __init__(self, subject: str, size: int = 2, creators: int = 2, create=None):
        self.subject = subject
        self.prefix = f"pool_{os.getpid()}_"
        self.create = create or _create
        self.ready = queue.Queue(maxsize=size)
        self.used = queue.Queue()
        self._numbers = itertools.count()
        self._lock = threading.Lock()
        self._out = set()  # taken and not yet handed back
        self._stop = threading.Event()
        self._creators = [threading.Thread(target=self._fill, daemon=True) for _ in range(creators)]
        self._dropper = threading.Thread(target=self._drain, daemon=True)
        for t in self._creators:
            t.start()
        self._dropper.start()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _name(self) -> str:
        with self._lock:
            return f"{self.prefix}{next(self._numbers)}"

    def _make(self, name: str):
        """The name once its databases exist, or the error take() raises."""
        deadline = time.time() + replay.reconnect_wait_s(self.subject)
        while True:
            try:
                self.create(self.subject, name)
                return name
            except psycopg.Error as e:
                first = str(e).splitlines()[0][:200] if str(e) else type(e).__name__
                if infrastructure(str(e)):
                    return InfrastructureError(f"creating a fresh database: {first}")
                if time.time() > deadline or self._stop.is_set():
                    return _Unverified("transient", f"couldn't create a fresh database: {first}")
            time.sleep(1)

    def _fill(self) -> None:
        while not self._stop.is_set():
            name = self._name()
            try:
                item = self._make(name)
            except Exception as e:  # a bug in create: take() raises it instead of waiting forever
                item = e
            if not isinstance(item, str):
                self.used.put(name)  # a failed create may leave part of it behind
            while not self._stop.is_set():
                try:
                    self.ready.put(item, timeout=PUT_WAIT_S)
                    break
                except queue.Full:
                    continue
            else:
                if isinstance(item, str):
                    self.used.put(item)

    def _drain(self) -> None:
        while True:
            name = self.used.get()
            if name is None:
                return
            _drop(self.subject, name)

    def take(self) -> str:
        """A fresh database's name suffix: `f"{db.base_db(subject, side)}_{name}"` on each side."""
        item = self.ready.get()
        if isinstance(item, Exception):
            raise item
        with self._lock:
            self._out.add(item)
        return item

    def done(self, name: str) -> None:
        """Hand a used database to the dropper."""
        with self._lock:
            self._out.discard(name)
        self.used.put(name)

    def close(self) -> None:
        """Stop making databases and drop every one the pool made."""
        self._stop.set()
        for t in self._creators:
            t.join()
        while True:
            try:
                item = self.ready.get_nowait()
            except queue.Empty:
                break
            if isinstance(item, str):
                self.used.put(item)
        with self._lock:
            for name in sorted(self._out):
                self.used.put(name)  # a check that raised never handed its database back
            self._out.clear()
        self.used.put(None)
        self._dropper.join()
