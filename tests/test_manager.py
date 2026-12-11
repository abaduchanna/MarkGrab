import threading
import time

from markgrab import engine, state as st
from markgrab.bookmarks import Link
from markgrab.manager import Manager


def make(tmp_path, fn, workers=32):
    db = st.State(str(tmp_path / "s.db"))
    events, idle = [], threading.Event()
    m = Manager(db, engine.Config(out_dir=str(tmp_path), workers=workers),
                lambda *a: events.append(a), idle.set, download_fn=fn)
    return db, m, events, idle


def links(n):
    return [Link(f"https://site{i}.com/v", f"t{i}", "t") for i in range(n)]


def test_runs_32_at_once(tmp_path):
    cur = peak = 0
    lock = threading.Lock()

    def fn(url, title, key, cfg, cancel, progress):
        nonlocal cur, peak
        with lock:
            cur += 1
            peak = max(peak, cur)
        time.sleep(1.5)
        with lock:
            cur -= 1
        return [f"{key}.mp4"]

    db, m, _, idle = make(tmp_path, fn)
    m.add_links(links(40))
    assert m.start() == 40
    assert idle.wait(30)
    assert peak == 32 and db.counts() == {st.DONE: 40}


def test_pause_then_resume_skips_done(tmp_path):
    started = threading.Event()

    def slow(url, title, key, cfg, cancel, progress):
        started.set()
        while not cancel.is_set():
            time.sleep(0.02)
        raise engine.Cancelled()

    db, m, _, idle = make(tmp_path, slow, workers=2)
    db.add("done.com/x", "https://done.com/x", "d", "t")
    db.set("done.com/x", st.DONE, path="a.mp4")
    new, already = m.add_links([Link("https://done.com/x/", "d", "t")] + links(3))
    assert (new, already) == (3, 1)
    m.start(); started.wait(5); m.pause()
    assert idle.wait(5)
    assert db.counts() == {st.DONE: 1, st.PENDING: 3}  # interrupted jobs go back to pending

    idle.clear()
    m._download = lambda url, title, key, cfg, cancel, progress: [key + ".mp4"]
    assert m.start() == 3  # the finished one is not re-queued
    assert idle.wait(5) and db.counts() == {st.DONE: 4}


def test_nomedia_and_retry(tmp_path):
    def fn(*a):
        raise engine.NoMedia("nothing")

    db, m, _, idle = make(tmp_path, fn)
    m.add_links(links(2)); m.start(); assert idle.wait(5)
    assert db.counts() == {st.NOMEDIA: 2}
    idle.clear(); m.retry_failed()
    assert m.start() == 2
