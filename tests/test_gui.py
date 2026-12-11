import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")


@pytest.fixture
def win(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    from PySide6.QtWidgets import QApplication
    from markgrab import app as A, state as st
    q = QApplication.instance() or QApplication([])
    w = A.Window()
    w.out.setText(str(tmp_path / "out"))
    w.mgr._download = lambda url, title, key, cfg, cancel, progress: [key + ".mp4"]
    yield q, w, st
    w.mgr.pause()


def pump(q, cond, secs=5):
    end = time.time() + secs
    while time.time() < end and not cond():
        q.processEvents()
        time.sleep(0.01)
    q.processEvents()
    return cond()


def add(w, st, n):
    for i in range(n):
        w.db.add(f"s{i}.com/v", f"https://s{i}.com/v", f"t{i}", "t")
    w._reload()


def test_start_runs_the_queue(win):
    q, w, st = win
    add(w, st, 5)
    assert w.start_btn.isEnabled() and "5" in w.start_btn.text()
    w._start()  # this raised AttributeError once (proxy field vs filter model)
    assert pump(q, lambda: w.db.counts() == {st.DONE: 5})
    assert pump(q, lambda: not w.mgr.running)


def test_start_disabled_when_nothing_waits(win):
    q, w, st = win
    assert not w.start_btn.isEnabled()
    assert "No links yet" in w.empty_title.text()


def test_retry_requeues_problems_and_reports_count(win):
    q, w, st = win
    add(w, st, 3)
    w.db.set("s0.com/v", st.FAILED, error="Site unreachable. x")
    w.db.set("s1.com/v", st.NOMEDIA, error="none")
    w._reload()
    assert w.retry_btn.isEnabled() and not w.banner.isHidden()
    w._retry()
    assert "2 problem links" in w.status.text()
    assert w.db.counts() == {st.PENDING: 3}
    w._retry()
    assert "No problem links" in w.status.text()


def test_tabs_and_search_filter_rows(win):
    q, w, st = win
    add(w, st, 4)
    w.db.set("s0.com/v", st.DONE, path="a.mp4")
    w._reload()
    w.model.rows[0]["old"] = False
    w._set_filter("Finished")
    assert w.proxy.rowCount() == 1
    w._set_filter("All")
    w._set_search("s2.com")
    assert w.proxy.rowCount() == 1


def test_rail_switches_pages_and_shows_counts(win):
    q, w, st = win
    add(w, st, 3)
    w.db.set("s0.com/v", st.FAILED, error="boom")
    w._reload()
    assert w.tab_btns["Unfinished"].count == 3 and w.tab_btns["Problems"].count == 1
    w.tab_btns["Settings"].click()
    assert w.pages.currentIndex() == 2
    w.tab_btns["Sources"].click()
    assert w.pages.currentIndex() == 1
    w.tab_btns["Problems"].click()  # a list click returns to the downloads page and filters it
    assert w.pages.currentIndex() == 0 and w.proxy.mode == "Problems" and w.proxy.rowCount() == 1
    assert w.title.text() == "Problems"


def test_presets_and_custom_values_stay_in_sync(win):
    q, w, st = win
    w.preset_btns[0].click()
    assert (w.par_box.value(), w.chunk_box.value()) == (2, 4) and w.preset_btns[0].isChecked()
    w.preset_btns[2].click()
    assert (w.par.value(), w.chunk.value()) == (32, 32) and "1,024" in w.conn_hint.text()
    w.par_box.setValue(5)  # no preset matches 5 x 32
    assert not any(b.isChecked() for b in w.preset_btns) and w.par.value() == 5


def test_live_speed_and_connections_readout(win):
    q, w, st = win
    add(w, st, 2)
    w.mgr.parts["s0.com/v"] = [0.1] * 8
    w.model.apply({"s0.com/v": (st.RUNNING, 10, "2.5 MB/s", ""), "s1.com/v": (st.RUNNING, 5, "1.5 MB/s", "")})
    w._refresh()
    assert w.s_speed.text() == "4.0 MB/s" and w.s_conn.text() == "9"  # 8 chunks + 1 plain connection
    w.model.apply({"s0.com/v": (st.DONE, 100, "", "a.mp4")})
    assert w.model.totals() == (1.5, 1)


def test_select_all_and_none_sources(win):
    q, w, st = win
    w._set_all(False)
    assert w._checked_sources() == w.files
    w._set_all(True)
    assert len(w._checked_sources()) == len(w.src_checks) + len(w.files)


def test_pause_and_stop_are_instant_and_requeue_running_links(win):
    q, w, st = win
    import threading
    gate = threading.Event()

    def slow(url, title, key, cfg, cancel, progress):
        progress(10, "1 MB/s")
        while not cancel.is_set():
            time.sleep(0.01)
        raise A_cancel()

    from markgrab import engine
    A_cancel = engine.Cancelled
    w.mgr._download = slow
    add(w, st, 6)
    w.par.setValue(3)
    w._start()
    assert pump(q, lambda: w.counts.get(st.RUNNING, 0) == 3 or w.db.counts().get(st.RUNNING, 0) == 3)
    t0 = time.monotonic()
    w._pause()
    assert time.monotonic() - t0 < 0.5
    c = w.db.counts()
    assert c.get(st.RUNNING, 0) == 0 and c.get(st.PENDING, 0) == 6
    assert not w.mgr.running
    w._start()
    assert pump(q, lambda: w.db.counts().get(st.RUNNING, 0) == 3)
    t0 = time.monotonic()
    w._stop()
    assert time.monotonic() - t0 < 0.5
    assert w.db.counts().get(st.RUNNING, 0) == 0 and not w.mgr.running
    gate.set()


def test_retry_stays_enabled_while_running_and_joins_the_run(win):
    q, w, st = win
    from markgrab import engine
    add(w, st, 4)
    keys = [r[0] for r in w.db.rows((st.PENDING,))]
    w.db.set(keys[0], st.FAILED, error="x")
    w.db.set(keys[1], st.FAILED, error="x")
    w._reload()

    def slow(url, title, key, cfg, cancel, progress):
        while not cancel.is_set():
            time.sleep(0.01)
        raise engine.Cancelled()

    w.mgr._download = slow
    w.par.setValue(1)
    w._start()
    assert pump(q, lambda: w.db.counts().get(st.RUNNING, 0) == 1)
    assert w.retry_btn.isEnabled()
    w._retry()
    assert w.db.counts().get(st.FAILED, 0) == 0
    w._pause()


def test_save_button_applies_settings_at_once(win, tmp_path):
    q, w, st = win
    w.par.setValue(7)
    w.chunk.setValue(5)
    w.ads.setChecked(False)
    w.out.setText(str(tmp_path / "newout"))
    w.save_btn.click()
    assert (w.cfg.workers, w.cfg.chunks, w.cfg.skip_ads) == (7, 5, False)
    assert w.cfg.out_dir == str(tmp_path / "newout") and os.path.isdir(w.cfg.out_dir)
    assert "Saved" in w.save_note.text()
    assert str(w.settings.value("workers")) == "7"


def test_window_and_app_icons_exist(win):
    q, w, st = win
    from markgrab import app as A
    assert not A.app_icon().isNull() and not w.windowIcon().isNull()


def test_finished_view_ticks_select_all_and_requeue(win):
    q, w, st = win
    add(w, st, 4)
    keys = [r[0] for r in w.db.rows((st.PENDING,))]
    for k in keys[:3]:
        w.db.set(k, st.DONE, path="x.mp4")
    w._reload()
    assert not w.pickbar.isVisibleTo(w)
    w.tab_btns["Finished"].click()
    assert w.pickbar.isVisibleTo(w) and w.proxy.rowCount() == 3 and w.delegate.checkable
    w.pick_all.click()
    assert len(w.model.checked) == 3 and w.requeue_btn.isEnabled()
    w.pick_all.click()
    assert not w.model.checked and not w.requeue_btn.isEnabled()
    w.model.checked.add(keys[0])
    w._picked()
    w._requeue_checked()
    assert w.db.counts().get(st.DONE, 0) == 2 and w.db.counts().get(st.PENDING, 0) == 2
    assert w.proxy.rowCount() == 2
