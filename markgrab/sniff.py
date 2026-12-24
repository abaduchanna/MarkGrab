"""Video detection for pages yt-dlp has no extractor for.

Tier 1 (static_sniff): read the HTML and pull out every place a video URL can hide.
Tier 2 (browser_sniff): open the page in a real (headless) Edge/Chrome, press play and watch the
network, which finds streams that only appear after JavaScript runs."""
from __future__ import annotations

import html
import json
import re
import threading
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from . import ads

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")
VIDEO_EXT = ("mp4", "m3u8", "mpd", "webm", "mov", "m4v", "mkv", "flv", "ogv")
_URL_RE = re.compile(r"https?://[^\s\"'<>\\)\]}]+?\.(?:%s)(?:\?[^\s\"'<>\\)\]}]*)?" % "|".join(VIDEO_EXT), re.I)
_SEGMENT = re.compile(r"\.(ts|m4s|aac|vtt|srt|jpg|jpeg|png|gif|webp|css|js)(\?|$)", re.I)


@dataclass
class Sniffed:
    direct: list[str] = field(default_factory=list)  # URLs that are the media itself
    embeds: list[str] = field(default_factory=list)  # iframes / player pages to try next
    durs: dict[str, float] = field(default_factory=dict)  # seconds, where the browser could read them
    skipped: set[str] = field(default_factory=set)  # found in an ad container: the text scan must not re-add them

    def add_direct(self, u: str) -> None:
        if u and u not in self.direct and u not in self.skipped and not ads.is_ad_url(u):
            self.direct.append(u)

    def add_embed(self, u: str) -> None:
        if u and u not in self.embeds and urlsplit(u).scheme in ("http", "https") and not ads.is_ad_url(u):
            self.embeds.append(u)


def fetch(url: str, referer: str | None = None, timeout: int = 25, proxy: str | None = None) -> tuple[str, str]:
    """Return (final_url, text). Uses browser-like TLS (curl_cffi) when available."""
    headers = {"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
               "Accept-Language": "en-US,en;q=0.9"}
    if referer:
        headers["Referer"] = referer
    try:
        from curl_cffi import requests as cr
        r = cr.get(url, headers=headers, impersonate="chrome", timeout=timeout, allow_redirects=True,
                   proxies={"http": proxy, "https": proxy} if proxy else None)
        return str(r.url), r.text
    except ImportError:
        import urllib.request
        req = urllib.request.Request(url, headers=headers)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy} if proxy else {}))
        with opener.open(req, timeout=timeout) as r:
            return r.geturl(), r.read().decode(r.headers.get_content_charset() or "utf-8", "ignore")


class _Tags(HTMLParser):
    def __init__(self, base: str, out: Sniffed):
        super().__init__(convert_charrefs=True)
        self.base, self.out = base, out
        self._ld = False
        self._ld_buf: list[str] = []

    def _abs(self, v: str | None) -> str:
        return urljoin(self.base, v.strip()) if v and not v.strip().startswith(("blob:", "data:")) else ""

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): v for k, v in attrs if v is not None}
        if tag in ("video", "source", "iframe", "embed") and ads.is_ad_attr(a.get("class"), a.get("id")):
            self.out.skipped.add(self._abs(a.get("src")))
            return  # an ad container
        if tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key in ("og:video", "og:video:url", "og:video:secure_url", "twitter:player:stream"):
                self.out.add_direct(self._abs(a.get("content")))
            elif key in ("twitter:player", "og:video:iframe"):
                self.out.add_embed(self._abs(a.get("content")))
        elif tag in ("video", "source", "audio") or tag == "track":
            for k in ("src", "data-src", "data-video", "data-video-src", "data-mp4", "data-hls", "data-stream"):
                u = self._abs(a.get(k))
                if u and tag != "track":
                    self.out.add_direct(u)
        elif tag in ("iframe", "embed"):
            self.out.add_embed(self._abs(a.get("src") or a.get("data-src")))
        elif tag == "a":
            u = self._abs(a.get("href"))
            if u and urlsplit(u).path.lower().endswith(tuple("." + e for e in VIDEO_EXT)):
                self.out.add_direct(u)
        elif tag == "link" and "video" in (a.get("type") or ""):
            self.out.add_direct(self._abs(a.get("href")))
        elif tag == "script" and "ld+json" in (a.get("type") or ""):
            self._ld, self._ld_buf = True, []
        for k, v in a.items():  # lazy players: data-* attributes holding a media URL
            if k.startswith("data-") and v and _URL_RE.fullmatch(urljoin(self.base, v)):
                self.out.add_direct(urljoin(self.base, v))

    def handle_data(self, data):
        if self._ld:
            self._ld_buf.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self._ld:
            self._ld = False
            try:
                self._json_ld(json.loads("".join(self._ld_buf)))
            except ValueError:
                pass

    def _json_ld(self, node):
        if isinstance(node, list):
            for n in node:
                self._json_ld(n)
        elif isinstance(node, dict):
            for k in ("contentUrl", "url"):
                v = node.get(k)
                if node.get("@type") == "VideoObject" and isinstance(v, str):
                    self.out.add_direct(self._abs(v))
            if isinstance(node.get("embedUrl"), str):
                self.out.add_embed(self._abs(node["embedUrl"]))
            for v in node.values():
                if isinstance(v, (dict, list)):
                    self._json_ld(v)


def _unescape(text: str) -> str:
    text = text.replace("\\/", "/").replace("\\u002F", "/").replace("\\u0026", "&").replace("\\x2F", "/")
    return html.unescape(text)


def rank(urls: list[str]) -> list[str]:
    def score(u: str) -> int:
        p = urlsplit(u).path.lower()
        s = 0
        if p.endswith(".m3u8") or p.endswith(".mpd"):
            s += 30  # adaptive streams: we can cap them at 720p
        elif p.endswith(".mp4"):
            s += 20
        if re.search(r"(preview|thumb|teaser|trailer|sample|intro|logo|banner|loop)", u, re.I):
            s -= 15
        if "master" in p or "playlist" in p or "index" in p:
            s += 5
        return -s
    return sorted((u for u in urls if not _SEGMENT.search(urlsplit(u).path)), key=score)


def static_sniff(page_url: str, page_html: str | None = None, proxy: str | None = None) -> Sniffed:
    out = Sniffed()
    if page_html is None:
        page_url, page_html = fetch(page_url, proxy=proxy)
    _Tags(page_url, out).feed(page_html)
    text = _unescape(page_html)
    for m in _URL_RE.finditer(text):  # URLs inside inline JS / JSON configs
        out.add_direct(m.group(0).rstrip(".,;"))
    # protocol-relative and relative paths in quotes: "//cdn/x.mp4", "/media/x.m3u8", "x.mp4"
    for m in re.finditer(r"""["']((?!https?:)[^"'\s<>(){}]+?\.(?:%s)(?:\?[^"'\s]*)?)["']""" % "|".join(VIDEO_EXT),
                         text, re.I):
        out.add_direct(urljoin(page_url, m.group(1)))
    out.direct = rank(out.direct)
    return out


# ---- tier 2: real browser -------------------------------------------------------------

_browser_slots = threading.Semaphore(3)  # headless browsers are heavy; cap them
_MEDIA_CT = ("video/", "application/vnd.apple.mpegurl", "application/x-mpegurl", "application/dash+xml")
_SKIP_SELECTORS = [".ytp-ad-skip-button", ".ytp-skip-ad-button", ".videoAdUiSkipButton", ".jw-skip", ".vjs-skip-button",
                   ".ima-skip", "#skip-button", "[class*='skip-ad' i]", "[class*='skipad' i]", "[class*='ad-skip' i]",
                   "[id*='skip-ad' i]", "[class*='skip' i][class*='ad' i]"]
_AD_PLAYING = (".vjs-ad-playing, .jw-flag-ads, .ima-ad-container, .ad-showing, .videoAdUi, .ytp-ad-player-overlay, "
               ".plyr--ad-playing, .jw-flag-ads-vpaid, [class*='ad-playing' i], [class*='ads-playing' i]")  # player states only
_JS_AD_PLAYING = "(s) => [...document.querySelectorAll(s)].some(e => e.offsetParent !== null || e.clientWidth > 0)"
_JS_SKIP = """(sels) => {
  for (const s of sels) { const e = document.querySelector(s); if (e) { e.click(); return true; } }
  const t = [...document.querySelectorAll('button,[role=button],a,div')].find(
      e => e.children.length < 3 && /^\\s*skip( ad| ads| in \\d+)?\\s*(>|»)?\\s*$/i.test(e.textContent || ''));
  if (t) { t.click(); return true; }
  return false; }"""
_PLAY_SELECTORS = ["button[aria-label*='play' i]", ".vjs-big-play-button", ".plyr__control--overlaid",
                   ".jw-icon-display", ".ytp-large-play-button", "[class*='play-button' i]",
                   "[class*='play_btn' i]", "[class*='btn-play' i]", "video"]


def _ad_playing(page) -> bool:
    try:
        return any(fr.evaluate(_JS_AD_PLAYING, _AD_PLAYING) for fr in page.frames)
    except Exception:
        return False


def _skip_ads(page) -> None:
    for fr in page.frames:  # skip buttons usually live inside the player iframe
        try:
            fr.evaluate(_JS_SKIP, _SKIP_SELECTORS)
        except Exception:
            pass


def browser_available() -> bool:
    try:
        import playwright.sync_api  # noqa: F401
        return True
    except ImportError:
        return False


def browser_sniff(url: str, wait_s: float = 6.0, cancel: threading.Event | None = None,
                  proxy: str | None = None) -> Sniffed:
    out = Sniffed()
    ad_urls: set[str] = set()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return out
    with _browser_slots, sync_playwright() as p:
        browser = None
        for channel in ("msedge", "chrome"):  # use the browser already on the PC: no download
            try:
                browser = p.chromium.launch(channel=channel, headless=True,
                                            proxy={"server": proxy} if proxy else None)
                break
            except Exception:
                continue
        if browser is None:
            return out
        try:
            ctx = browser.new_context(user_agent=UA, viewport={"width": 1280, "height": 800}, ignore_https_errors=True)
            page = ctx.new_page()

            ad_now = [False]  # True while the player is showing an ad

            def on_response(r):
                try:
                    ct = (r.headers.get("content-type") or "").lower()
                    path = urlsplit(r.url).path.lower()
                    if any(ct.startswith(c) for c in _MEDIA_CT) or path.endswith((".m3u8", ".mpd", ".mp4", ".webm")):
                        if not _SEGMENT.search(path):
                            ad_urls.add(r.url) if ad_now[0] else out.add_direct(r.url)
                except Exception:
                    pass

            page.on("response", on_response)
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(1500)
            page.mouse.wheel(0, 600)
            page.evaluate("document.querySelectorAll('video').forEach(v=>{v.muted=true;v.play().catch(()=>{})})")
            for sel in _PLAY_SELECTORS:
                if cancel is not None and cancel.is_set():
                    break
                try:
                    page.click(sel, timeout=400, force=True, no_wait_after=True)
                except Exception:
                    pass
            start = time.monotonic()
            while time.monotonic() - start < wait_s + 25:  # click "Skip ad", and wait out ads that cannot be skipped
                if cancel is not None and cancel.is_set():
                    break
                ad_now[0] = _ad_playing(page)
                if ad_now[0]:
                    _skip_ads(page)
                elif time.monotonic() - start >= wait_s:
                    break
                page.wait_for_timeout(500)
            ad_now[0] = False
            for src, dur in page.evaluate("[...document.querySelectorAll('video')].map(v=>"
                                          "[v.currentSrc||v.src, isFinite(v.duration)?v.duration:0])"):
                if src and src.startswith("http") and src not in ad_urls:
                    out.add_direct(src)
                    if dur:
                        out.durs[src] = dur
            for src in page.evaluate("[...document.querySelectorAll('source')].map(v=>v.src)"):
                if src and src.startswith("http") and src not in ad_urls:
                    out.add_direct(src)
            for fr in page.frames:  # player iframes become next-hop candidates
                if fr.url.startswith("http") and fr.url != page.url:
                    out.add_embed(fr.url)
        except Exception:
            pass
        finally:
            browser.close()
    out.direct = rank([u for u in out.direct if u not in ad_urls] or list(ad_urls))  # all flagged as ads: try them anyway
    return out
