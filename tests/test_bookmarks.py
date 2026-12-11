import json
import sqlite3

from markgrab import bookmarks as bm


def test_normalize_collapses_variants():
    a = bm.normalize_url("https://www.youtube.com/watch?v=abc&utm_source=x&t=5")
    b = bm.normalize_url("https://youtu.be/abc")
    c = bm.normalize_url("https://m.youtube.com/shorts/abc")
    assert a == b == c
    assert bm.normalize_url("https://Example.com/a/#frag") == bm.normalize_url("http://example.com/a")
    assert bm.normalize_url("https://x.com/a?b=1&c=2") == bm.normalize_url("https://x.com/a?c=2&b=1")


def test_dedupe_counts_removed():
    links = [bm.Link("https://a.com/x/", "1", "s"), bm.Link("https://www.a.com/x", "2", "s"),
             bm.Link("https://b.com", "3", "s")]
    out, removed = bm.dedupe(links)
    assert len(out) == 2 and removed == 1 and out[0].title == "1"


def test_chromium_reader(tmp_path):
    data = {"roots": {"bookmark_bar": {"type": "folder", "children": [
        {"type": "url", "name": "T", "url": "https://v.com/1"},
        {"type": "folder", "children": [{"type": "url", "name": "J", "url": "javascript:void(0)"},
                                        {"type": "url", "name": "U", "url": "http://v.com/2"}]}]}}}
    p = tmp_path / "Bookmarks"
    p.write_text(json.dumps(data), encoding="utf-8")
    links = bm.read_links(bm.Source("Chrome", "P", str(p), "chromium"))
    assert [l.url for l in links] == ["https://v.com/1", "http://v.com/2"]


def test_firefox_reader(tmp_path):
    p = tmp_path / "places.sqlite"
    con = sqlite3.connect(p)
    con.execute("create table moz_places(id integer primary key, url text, title text)")
    con.execute("create table moz_bookmarks(id integer primary key, type int, fk int, title text)")
    con.execute("insert into moz_places values(1,'https://f.com/v','t'),(2,'place:folder=1','x')")
    con.execute("insert into moz_bookmarks values(1,1,1,'Vid'),(2,1,2,'bad'),(3,2,NULL,'folder')")
    con.commit(); con.close()
    links = bm.read_links(bm.Source("Firefox", "p", str(p), "firefox"))
    assert [(l.url, l.title) for l in links] == [("https://f.com/v", "Vid")]


def test_html_reader(tmp_path):
    p = tmp_path / "b.html"
    p.write_text('<DL><DT><A HREF="https://h.com/a">Hello</A><DT><A HREF="ftp://x">no</A></DL>')
    links = bm.read_links(bm.html_source(str(p)))
    assert [(l.url, l.title) for l in links] == [("https://h.com/a", "Hello")]
