"""Runs the queue: up to 32 links at once, pause/resume, skips links already downloaded.

N worker threads pull from one deque, so starting a 50,000-link queue is instant (no per-link
future) and pausing leaves the unstarted links 'pending' in the database."""
from __future__ import annotations

import collections
import threading
import time
from typing import Callable

from . import engine, state as st
from .bookmarks import Link, normalize_url

# on_update(key, status, percent, text, path)
Update = Callable[[str, str, float, str, str], None]
MAX_WORKERS = 32


class Manager:
    def __init__(self, db: st.State, cfg: engine.Config, on_update: Update,
                 on_idle: Callable[[], None] | None = None, download_fn=engine.download):
        self.db, self.cfg, self.on_update, self.on_idle = db, cfg, on_update, on_idle
        self._download = download_fn
        self._cancel = threading.Event()
        self._lock = threading.Lock()
        self._queue: collections.deque = collections.deque()
        self._state = {"alive": 0, "active": set()}  # per run, so threads of a stopped run never touch the next run
        self.parts: dict[str, list[float]] = {}  # key -> fraction done of each chunk, for the UI

    # ---- queue building ----------------------------------------------------------------
    def add_links(self, links: list[Link]) -> tuple[int, int]:
        """Returns (new, already_done). Links finished in an earlier run are dropped, not queued."""
        return self.db.add_many([(normalize_url(l.url), l.url, l.title, l.source) for l in links])

    # ---- run control -------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self._state["alive"] > 0 and not self._cancel.is_set()

    def start(self) -> int:
        """Start (or resume). Only unfinished jobs are queued. Returns how many."""
        if self.running:
            return 0
        jobs = self.db.rows((st.PENDING,))
        if not jobs:
            return 0
        self._cancel = threading.Event()
        self._state = {"alive": 0, "active": set()}
        engine.reset_breaker()
        self._queue = collections.deque((k, u, t) for k, u, t, *_ in jobs)
        n = max(1, min(self.cfg.workers, MAX_WORKERS, len(jobs)))
        with self._lock:
            self._state["alive"] = n
        for _ in range(n):
            self._spawn()
        return len(jobs)

    def _spawn(self) -> None:
        threading.Thread(target=self._worker, args=(self._cancel, self._state, self._queue), daemon=True).start()

    def set_workers(self, n: int) -> None:
        """Apply a new 'downloads at once' value to the run that is going now (more at once starts them now,
        fewer lets the extra ones finish their current link and stop)."""
        n = max(1, min(n, MAX_WORKERS))
        with self._lock:
            if not self.running:
                return
            add = min(n - self._state["alive"], len(self._queue))
            if add > 0:
                self._state["alive"] += add
                for _ in range(add):
                    self._spawn()

    def pause(self) -> None:
        """Stop now. Running links go back to Queued at once; partial files stay and continue on the next start()."""
        was_running = self.running
        self._cancel.set()  # network reads stop at their next chunk; the UI does not wait for them
        if not was_running:
            return
        with self._lock:
            keys = list(self._state["active"])
            self._state["active"].clear()
            self._state["alive"] = 0
        for k in keys:
            self.parts.pop(k, None)
            self.db.set(k, st.PENDING)
            self.on_update(k, st.PENDING, 0, "paused", "")
        if self.on_idle:
            self.on_idle()

    stop = pause

    def retry_failed(self) -> int:
        """Put failed links back in the queue. While a run is going they are picked up by it right away."""
        rows = self.db.rows((st.FAILED, st.NOMEDIA))
        n = self.db.requeue((st.FAILED, st.NOMEDIA))
        for k, *_ in rows:
            self.on_update(k, st.PENDING, 0, "", "")
        if rows and self.running:
            self.add_jobs([k for k, *_ in rows])
        return n

    def add_jobs(self, keys: list[str]) -> None:
        """Hand links that are Queued in the database to the run that is going now."""
        want = set(keys)
        jobs = [(k, u, t) for k, u, t, *_ in self.db.rows((st.PENDING,)) if k in want]
        with self._lock:
            self._queue.extend(jobs)
        self.set_workers(self.cfg.workers)

    # ---- worker --------------------------------------------------------------------------
    def _worker(self, cancel: threading.Event, state: dict, queue: collections.deque) -> None:
        retired = False
        try:
            while not cancel.is_set():
                with self._lock:
                    if not queue:
                        return
                    if state["alive"] > max(1, min(self.cfg.workers, MAX_WORKERS)):  # 'downloads at once' was lowered
                        state["alive"] -= 1
                        retired = True
                        return
                    key, url, title = queue.popleft()
                self._run(key, url, title, cancel, state)
        finally:
            with self._lock:
                if not retired:
                    state["alive"] -= 1
                idle = state["alive"] <= 0
            if idle and not cancel.is_set() and self.on_idle:  # a stopped run already told the UI
                self.on_idle()

    def _run(self, key: str, url: str, title: str, cancel: threading.Event, state: dict) -> None:
        with self._lock:
            if cancel.is_set():  # paused between taking the link and starting it: it stays Queued
                return
            state["active"].add(key)
        self.db.set(key, st.RUNNING)
        self.on_update(key, st.RUNNING, 0, "starting", "")
        last = [0.0]

        def progress(pct: float, text: str, parts: list[float] | None = None) -> None:
            if cancel.is_set():
                return
            if parts:
                self.parts[key] = parts
            now = time.monotonic()
            if now - last[0] > 0.25 or pct >= 99:  # keep the UI thread calm at 32 jobs
                last[0] = now
                self.on_update(key, st.RUNNING, pct, text, "")

        try:
            self._attempts(key, url, title, cancel, progress, state)
        finally:
            with self._lock:
                state["active"].discard(key)
            self.parts.pop(key, None)

    def _release(self, key: str, state: dict) -> bool:
        """True if this link is still ours to update. False when pause() already put it back in the queue."""
        with self._lock:
            return key in state["active"]

    def _attempts(self, key: str, url: str, title: str, cancel: threading.Event, progress, state: dict) -> None:
        for attempt in range(3):
            try:
                paths = self._download(url, title, key, self.cfg, cancel, progress)
                self.db.set(key, st.DONE, path=paths[0])
                self.on_update(key, st.DONE, 100, "done" if len(paths) == 1 else f"done ({len(paths)} videos)", paths[0])
                return
            except engine.Cancelled:
                return  # pause() has already returned this link to the queue
            except engine.Unreachable as e:  # blocked/offline site: retrying now will not help
                if self._release(key, state):
                    self.db.set(key, st.FAILED, error="Site unreachable. " + str(e)[:300])
                    self.on_update(key, st.FAILED, 0, "site unreachable", "")
                return
            except engine.NoMedia as e:
                if self._release(key, state):
                    self.db.set(key, st.NOMEDIA, error=str(e))
                    self.on_update(key, st.NOMEDIA, 0, "no video found", "")
                return
            except Exception as e:  # network hiccup etc: back off and retry
                if cancel.is_set():
                    return
                if attempt == 2 or cancel.wait(2 ** attempt * 2):
                    if not cancel.is_set() and self._release(key, state):
                        self.db.set(key, st.FAILED, error=f"{type(e).__name__}: {str(e)[:200]}")
                        self.on_update(key, st.FAILED, 0, "failed", "")
                    return
