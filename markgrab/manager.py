"""Runs the queue: up to 32 links at once, pause/resume, skips links already downloaded."""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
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
        self._pool: ThreadPoolExecutor | None = None
        self._lock = threading.Lock()
        self._active = 0

    # ---- queue building ----------------------------------------------------------------
    def add_links(self, links: list[Link]) -> tuple[int, int]:
        """Returns (new, already_done). Links finished in an earlier run are dropped, not queued."""
        return self.db.add_many([(normalize_url(l.url), l.url, l.title, l.source) for l in links])

    # ---- run control -------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self._active > 0

    def start(self) -> int:
        """Start (or resume). Only unfinished jobs are submitted. Returns how many."""
        if self.running:
            return 0
        jobs = self.db.rows((st.PENDING,))
        if not jobs:
            return 0
        self._cancel = threading.Event()
        engine.reset_breaker()
        workers = max(1, min(self.cfg.workers, MAX_WORKERS))
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="mg")
        with self._lock:
            self._active = len(jobs)
        for key, url, title, *_ in jobs:
            self._pool.submit(self._run, key, url, title, self._cancel)
        return len(jobs)

    def pause(self) -> None:
        """Stop everything. Partial files stay on disk and continue on the next start()."""
        self._cancel.set()  # queued jobs return at once, running ones stop at their next progress tick
        if self._pool:
            self._pool.shutdown(wait=False)

    def retry_failed(self) -> None:
        self.db.requeue((st.FAILED, st.NOMEDIA))

    # ---- worker --------------------------------------------------------------------------
    def _run(self, key: str, url: str, title: str, cancel: threading.Event) -> None:
        try:
            if cancel.is_set():
                return
            self.db.set(key, st.RUNNING)
            self.on_update(key, st.RUNNING, 0, "starting", "")
            last = [0.0]

            def progress(pct: float, text: str) -> None:
                now = time.monotonic()
                if now - last[0] > 0.25 or pct >= 99:  # keep the UI thread calm at 32 jobs
                    last[0] = now
                    self.on_update(key, st.RUNNING, pct, text, "")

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
        finally:
            with self._lock:
                self._active -= 1
                idle = self._active <= 0
            if idle and self.on_idle:
                self.on_idle()
