"""Persistent job queue (SQLite). This is what makes resume work: finished links stay 'done'
and are dropped from the queue on the next run; interrupted ones go back to 'pending'."""
from __future__ import annotations

import os
import sqlite3
import threading
from datetime import datetime, timezone

PENDING, RUNNING, DONE, FAILED, NOMEDIA = "pending", "running", "done", "failed", "nomedia"


def data_dir() -> str:
    d = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "MarkGrab")
    os.makedirs(d, exist_ok=True)
    return d


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class State:
    def __init__(self, path: str | None = None):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path or os.path.join(data_dir(), "state.db"), check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS jobs(key TEXT PRIMARY KEY, url TEXT, title TEXT, source TEXT,"
            " status TEXT, path TEXT, error TEXT, attempts INTEGER DEFAULT 0, updated TEXT)"
        )
        self._db.execute("CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status)")  # counts() runs every second
        self._db.execute("UPDATE jobs SET status=? WHERE status=?", (PENDING, RUNNING))  # crash recovery
        self._db.commit()

    def _run(self, sql: str, args: tuple = ()):
        with self._lock:
            cur = self._db.execute(sql, args)
            self._db.commit()
            return cur.fetchall()

    def add(self, key: str, url: str, title: str, source: str) -> None:
        self._run("INSERT OR IGNORE INTO jobs(key,url,title,source,status,updated) VALUES(?,?,?,?,?,?)",
                  (key, url, title, source, PENDING, _now()))

    def add_many(self, items: list[tuple[str, str, str, str]]) -> tuple[int, int]:
        """One transaction for thousands of links. Returns (new, already_done)."""
        with self._lock:
            done = {k for (k,) in self._db.execute("SELECT key FROM jobs WHERE status=?", (DONE,))}
            known = {k for (k,) in self._db.execute("SELECT key FROM jobs")}
            fresh = [(k, u, t, s, PENDING, _now()) for k, u, t, s in items if k not in known]
            self._db.executemany("INSERT OR IGNORE INTO jobs(key,url,title,source,status,updated) VALUES(?,?,?,?,?,?)", fresh)
            self._db.commit()
            return len(fresh), sum(1 for k, *_ in items if k in done)

    def status(self, key: str) -> str | None:
        rows = self._run("SELECT status FROM jobs WHERE key=?", (key,))
        return rows[0][0] if rows else None

    def set(self, key: str, status: str, path: str = "", error: str = "") -> None:
        bump = 1 if status in (FAILED, NOMEDIA) else 0
        self._run("UPDATE jobs SET status=?, path=?, error=?, attempts=attempts+?, updated=? WHERE key=?",
                  (status, path, error, bump, _now(), key))

    def requeue(self, statuses: tuple[str, ...]) -> int:
        marks = ",".join("?" * len(statuses))
        with self._lock:
            cur = self._db.execute(f"UPDATE jobs SET status='{PENDING}', error='' WHERE status IN ({marks})", statuses)
            self._db.commit()
            return cur.rowcount

    def requeue_keys(self, keys: list[str]) -> int:
        """Put these links back in the queue, whatever state they are in (used to download finished ones again)."""
        n = 0
        with self._lock:
            for i in range(0, len(keys), 500):
                part = keys[i:i + 500]
                cur = self._db.execute(f"UPDATE jobs SET status='{PENDING}', error='' WHERE status!='{RUNNING}' AND key IN "
                                       f"({','.join('?' * len(part))})", part)
                n += cur.rowcount
            self._db.commit()
        return n

    def count_unreachable(self) -> int:
        return self._run("SELECT COUNT(*) FROM jobs WHERE status=? AND error LIKE 'Site unreachable%'", (FAILED,))[0][0]

    def rows(self, statuses: tuple[str, ...] | None = None) -> list[tuple]:
        sql = "SELECT key,url,title,source,status,path,error FROM jobs"
        if statuses:
            sql += " WHERE status IN (%s)" % ",".join("?" * len(statuses))
        return self._run(sql + " ORDER BY rowid", statuses or ())

    def counts(self) -> dict[str, int]:
        return dict(self._run("SELECT status, COUNT(*) FROM jobs GROUP BY status"))

    def clear(self) -> None:
        self._run("DELETE FROM jobs")
