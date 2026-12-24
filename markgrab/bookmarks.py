"""Find browser profiles and read their bookmarks (Chrome, Edge, Brave, Opera, Opera GX,
Vivaldi, Firefox) plus exported bookmark .html files. Read-only: files are copied first."""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_HOME = os.path.expanduser("~")


def _roots(platform: str) -> tuple[list[tuple[str, str]], list[tuple[str, str]], str]:
    """(Chromium roots, Opera profile folders, Firefox profiles folder) for one operating system.
    Chromium roots hold one folder per profile; Opera keeps Bookmarks directly in its folder."""
    names = ("Chrome", "Edge", "Brave", "Vivaldi", "Chromium")
    if platform == "win32":
        base, roaming = os.environ.get("LOCALAPPDATA", ""), os.environ.get("APPDATA", "")
        dirs = ("Google/Chrome/User Data", "Microsoft/Edge/User Data", "BraveSoftware/Brave-Browser/User Data",
                "Vivaldi/User Data", "Chromium/User Data")
        opera = (os.path.join(roaming, "Opera Software", "Opera Stable"),
                 os.path.join(roaming, "Opera Software", "Opera GX Stable"))
        firefox = os.path.join(roaming, "Mozilla", "Firefox", "Profiles")
    elif platform == "darwin":
        base = os.path.join(_HOME, "Library", "Application Support")
        dirs = ("Google/Chrome", "Microsoft Edge", "BraveSoftware/Brave-Browser", "Vivaldi", "Chromium")
        opera = (os.path.join(base, "com.operasoftware.Opera"), os.path.join(base, "com.operasoftware.OperaGX"))
        firefox = os.path.join(base, "Firefox", "Profiles")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(_HOME, ".config")
        dirs = ("google-chrome", "microsoft-edge", "BraveSoftware/Brave-Browser", "vivaldi", "chromium")
        opera = (os.path.join(base, "opera"), os.path.join(base, "opera-gx"))
        firefox = os.path.join(_HOME, ".mozilla", "firefox")
    chromium = [(n, os.path.join(base, *d.split("/"))) for n, d in zip(names, dirs)]
    return chromium, list(zip(("Opera", "Opera GX"), opera)), firefox


_CHROMIUM, _OPERA, _FIREFOX_ROOT = _roots(sys.platform)


@dataclass(frozen=True)
class Source:
    browser: str
    profile: str
    path: str  # Bookmarks json, places.sqlite or .html file
    kind: str  # chromium | firefox | html

    @property
    def label(self) -> str:
        return f"{self.browser} - {self.profile}"


@dataclass(frozen=True)
class Link:
    url: str
    title: str
    source: str


def _profile_name(profile_dir: str, fallback: str) -> str:
    try:
        with open(os.path.join(profile_dir, "Preferences"), encoding="utf-8") as f:
            return json.load(f).get("profile", {}).get("name") or fallback
    except (OSError, ValueError):
        return fallback


def list_sources() -> list[Source]:
    out: list[Source] = []
    for browser, root in _CHROMIUM:
        if not os.path.isdir(root):
            continue
        for d in sorted(os.listdir(root)):
            pdir = os.path.join(root, d)
            bm = os.path.join(pdir, "Bookmarks")
            if os.path.isfile(bm):
                out.append(Source(browser, _profile_name(pdir, d), bm, "chromium"))
    for browser, pdir in _OPERA:
        bm = os.path.join(pdir, "Bookmarks")
        if os.path.isfile(bm):
            out.append(Source(browser, "Default", bm, "chromium"))
    for db in sorted(glob.glob(os.path.join(_FIREFOX_ROOT, "*", "places.sqlite"))):
        name = os.path.basename(os.path.dirname(db)).split(".", 1)[-1]
        out.append(Source("Firefox", name, db, "firefox"))
    return out


def html_source(path: str) -> Source:
    return Source("File", os.path.basename(path), path, "html")


def _is_web(url: str) -> bool:
    return url.lower().startswith(("http://", "https://"))


def _walk_chromium(node: dict, source: str, out: list[Link]) -> None:
    if node.get("type") == "url" and _is_web(node.get("url", "")):
        out.append(Link(node["url"], node.get("name", ""), source))
    for child in node.get("children", []) or []:
        _walk_chromium(child, source, out)


def _read_chromium(src: Source) -> list[Link]:
    with open(src.path, encoding="utf-8") as f:
        roots = json.load(f).get("roots", {})
    out: list[Link] = []
    for node in roots.values():
        if isinstance(node, dict):
            _walk_chromium(node, src.label, out)
    return out


def _read_firefox(src: Source) -> list[Link]:
    # The live DB is locked while Firefox runs: copy it (and its WAL) to a temp dir first.
    tmp = tempfile.mkdtemp(prefix="markgrab_ff_")
    try:
        dst = os.path.join(tmp, "places.sqlite")
        shutil.copy2(src.path, dst)
        for ext in ("-wal", "-shm"):
            if os.path.isfile(src.path + ext):
                shutil.copy2(src.path + ext, dst + ext)
        con = sqlite3.connect(dst)
        try:
            rows = con.execute(
                "SELECT p.url, COALESCE(b.title, p.title, '') FROM moz_bookmarks b "
                "JOIN moz_places p ON b.fk = p.id WHERE b.type = 1"
            ).fetchall()
        finally:
            con.close()
        return [Link(u, t or "", src.label) for u, t in rows if _is_web(u)]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class _NetscapeParser(HTMLParser):
    def __init__(self, source: str):
        super().__init__()
        self.source, self.links = source, []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href:
            if _is_web(self._href):
                self.links.append(Link(self._href, "".join(self._text).strip(), self.source))
            self._href = None


def _read_html(src: Source) -> list[Link]:
    with open(src.path, encoding="utf-8", errors="ignore") as f:
        p = _NetscapeParser(src.label)
        p.feed(f.read())
    return p.links


def read_links(src: Source) -> list[Link]:
    return {"chromium": _read_chromium, "firefox": _read_firefox, "html": _read_html}[src.kind](src)


# ---- de-duplication -------------------------------------------------------------------

_TRACKING = re.compile(r"^(utm_.+|fbclid|gclid|igshid|mc_eid|si|feature|ref|ref_src|spm)$", re.I)


def normalize_url(url: str) -> str:
    """Key used to decide two bookmarks are the same page."""
    s = urlsplit(url.strip())
    host = (s.hostname or "").lower()
    if host.startswith("www.") or host.startswith("m."):
        host = host.split(".", 1)[1]
    if host == "youtu.be":  # youtu.be/ID -> youtube.com/watch?v=ID
        return f"youtube.com/watch?v={s.path.strip('/')}"
    if host.endswith("youtube.com") and s.path.startswith("/shorts/"):
        return f"youtube.com/watch?v={s.path.split('/')[2]}"
    query = sorted((k, v) for k, v in parse_qsl(s.query, keep_blank_values=True) if not _TRACKING.match(k))
    if host.endswith("youtube.com") and s.path == "/watch":  # keep only the video id
        query = [(k, v) for k, v in query if k == "v"]
    path = s.path.rstrip("/") or ""
    port = f":{s.port}" if s.port and s.port not in (80, 443) else ""
    return urlunsplit(("", host + port, path, urlencode(query), "")).lstrip("/")


def dedupe(links: list[Link]) -> tuple[list[Link], int]:
    seen: dict[str, Link] = {}
    for link in links:
        seen.setdefault(normalize_url(link.url), link)
    return list(seen.values()), len(links) - len(seen)
