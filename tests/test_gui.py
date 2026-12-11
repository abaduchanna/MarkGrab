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
