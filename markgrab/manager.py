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
        self._alive = 0
        self.parts: dict[str, list[float]] = {}  # key -> fraction done of each chunk, for the UI

    # ---- queue building ----------------------------------------------------------------
    def add_links(self, links: list[Link]) -> tuple[int, int]:
        """Returns (new, already_done). Links finished in an earlier run are dropped, not queued."""
        return self.db.add_many([(normalize_url(l.url), l.url, l.title, l.source) for l in links])

    # ---- run control -------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self._alive > 0

    def start(self) -> int:
        """Start (or resume). Only unfinished jobs are queued. Returns how many."""
        if self.running:
            return 0
        jobs = self.db.rows((st.PENDING,))
        if not jobs:
            return 0
        self._cancel = threading.Event()
        engine.reset_breaker()
        self._queue = collections.deque((k, u, t) for k, u, t, *_ in jobs)
        workers = max(1, min(self.cfg.workers, MAX_WORKERS, len(jobs)))
        with self._lock:
            self._alive = workers
        for i in range(workers):
            threading.Thread(target=self._worker, args=(self._cancel,), name=f"mg-{i}", daemon=True).start()
        return len(jobs)

    def pause(self) -> None:
        """Stop everything. Partial files stay on disk and continue on the next start()."""
        self._cancel.set()  # running jobs stop at their next progress tick; unstarted ones stay pending

    def retry_failed(self) -> int:
        return self.db.requeue((st.FAILED, st.NOMEDIA))

    # ---- worker --------------------------------------------------------------------------
    def _worker(self, cancel: threading.Event) -> None:
        try:
            while not cancel.is_set():
                with self._lock:
                    if not self._queue:
                        return
                    key, url, title = self._queue.popleft()
                self._run(key, url, title, cancel)
        finally:
            with self._lock:
                self._alive -= 1
                idle = self._alive <= 0
            if idle and self.on_idle:
                self.on_idle()

    def _run(self, key: str, url: str, title: str, cancel: threading.Event) -> None:
        self.db.set(key, st.RUNNING)
        self.on_update(key, st.RUNNING, 0, "starting", "")
        last = [0.0]

        def progress(pct: float, text: str, parts: list[float] | None = None) -> None:
            if parts:
                self.parts[key] = parts
            now = time.monotonic()
            if now - last[0] > 0.25 or pct >= 99:  # keep the UI thread calm at 32 jobs
                last[0] = now
                self.on_update(key, st.RUNNING, pct, text, "")

        try:
            self._attempts(key, url, title, cancel, progress)
        finally:
            self.parts.pop(key, None)

    def _attempts(self, key: str, url: str, title: str, cancel: threading.Event, progress) -> None:
        for attempt in range(3):
            try:
                paths = self._download(url, title, key, self.cfg, cancel, progress)
                self.db.set(key, st.DONE, path=paths[0])
                self.on_update(key, st.DONE, 100, "done" if len(paths) == 1 else f"done ({len(paths)} videos)", paths[0])
                return
            except engine.Cancelled:
                self.db.set(key, st.PENDING)
                self.on_update(key, st.PENDING, 0, "paused", "")
                return
            except engine.Unreachable as e:  # blocked/offline site: retrying now will not help
                self.db.set(key, st.FAILED, error="Site unreachable. " + str(e)[:300])
                self.on_update(key, st.FAILED, 0, "site unreachable", "")
                return
            except engine.NoMedia as e:
                self.db.set(key, st.NOMEDIA, error=str(e))
                self.on_update(key, st.NOMEDIA, 0, "no video found", "")
                return
            except Exception as e:  # network hiccup etc: back off and retry
                if attempt == 2 or cancel.wait(2 ** attempt * 2):
                    if cancel.is_set():
                        self.db.set(key, st.PENDING)
                        self.on_update(key, st.PENDING, 0, "paused", "")
                    else:
                        self.db.set(key, st.FAILED, error=f"{type(e).__name__}: {str(e)[:200]}")
                        self.on_update(key, st.FAILED, 0, "failed", "")
                    return
