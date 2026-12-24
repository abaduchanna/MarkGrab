"""Download one link as an mp4 of at most 720p. Layered so a page is never given up on early:

  1. yt-dlp on the page URL      (1800+ sites + its generic HTML5/HLS/DASH finder)
  2. static HTML sniff            (og:video, <video>, JSON-LD, URLs inside inline scripts, iframes)
  3. real-browser network sniff   (JavaScript players that only reveal the stream after play)
Whatever tier finds media, the result is checked with ffprobe and forced to mp4 / <=720p."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlsplit

import yt_dlp
from yt_dlp.utils import DownloadCancelled

from concurrent.futures import ThreadPoolExecutor

from . import ads, chunked, sniff

chunked.install()  # plain http(s) files download as up to 32 parallel byte ranges

NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
FFMPEG = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"


class NoMedia(Exception):
    """Every detection tier ran and none found a downloadable video."""


class Cancelled(Exception):
    pass


class Unreachable(Exception):
    """The site itself could not be reached (blocked by ISP/firewall, DNS, timeout). Not 'no video'."""


_NET_ERR = re.compile(r"10054|10060|10061|timed out|timeout|Connection (aborted|refused|reset)|getaddrinfo|"
                      r"Name or service|Failed to perform|Recv failure|SSL|unreachable|Max retries|Temporary failure|"
                      r"RemoteDisconnected|EOF occurred", re.I)
_host_fails: dict[str, int] = {}
_host_lock = threading.Lock()
BREAKER = 3  # after this many unreachable links from one site, skip its other links fast


def reset_breaker() -> None:
    with _host_lock:
        _host_fails.clear()
    with _pre_lock:
        _pre.clear()


_pre: dict[str, tuple[bool, str]] = {}  # host -> (reachable, reason), one probe per host per run
_pre_lock = threading.Lock()
_pre_host_locks: dict[str, threading.Lock] = {}


def _preflight(url: str) -> None:
    """Open one TCP+TLS connection to the host (6 s). A blocked site fails here, once, instead of
    every link spending 30+ seconds in retries. All links of the same host share the one probe."""
    import socket
    import ssl
    s = urlsplit(url)
    host = s.hostname or ""
    if not host:
        return
    with _pre_lock:
        hl = _pre_host_locks.setdefault(host, threading.Lock())
    with hl:
        with _pre_lock:
            known = _pre.get(host)
        if known is None:
            ok, why = True, ""
            try:
                port = s.port or (443 if s.scheme == "https" else 80)
                with socket.create_connection((host, port), timeout=6) as sock:
                    if s.scheme == "https":
                        ssl.create_default_context().wrap_socket(sock, server_hostname=host).close()
            except ssl.SSLCertVerificationError:
                pass  # reachable; yt-dlp/curl deal with certificates themselves
            except (OSError, ssl.SSLError) as e:
                ok, why = False, f"{type(e).__name__}: {e}"[:140]
            with _pre_lock:
                _pre[host] = known = (ok, why)
    if not known[0]:
        raise Unreachable(f"{host}: {known[1]}")


@dataclass
class Config:
    out_dir: str
    workers: int = 32  # different links downloaded at the same time
    chunks: int = 32  # parallel connections (byte ranges / fragments) per file
    max_height: int = 720
    cookies_browser: str | None = None  # "firefox" / "chrome" / "edge" / "opera": for logged-in videos
    proxy: str | None = None  # e.g. "http://127.0.0.1:8080" or "socks5://127.0.0.1:1080" (VPN/proxy app)
    use_browser_sniff: bool = True
    max_playlist: int = 25
    skip_ads: bool = True  # prefer the real video over ads, pre-rolls and short previews


def ffmpeg_dir() -> str | None:
    here = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else __file__)
    for d in (os.path.join(here, "bin"), os.path.join(os.path.dirname(here), "bin"), here):
        if os.path.isfile(os.path.join(d, FFMPEG)):
            return d
    exe = shutil.which("ffmpeg")
    return os.path.dirname(exe) if exe else None


def _safe(name: str, limit: int = 110) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", name or "").strip(" .")
    return re.sub(r"\s+", " ", name)[:limit].strip() or "video"


def _format(h: int) -> str:
    return (f"bv*[height<={h}][ext=mp4]+ba[ext=m4a]/bv*[height<={h}]+ba/"
            f"b[height<={h}][ext=mp4]/b[height<={h}]/worst")


Progress = Callable[[float, str], None]  # percent 0-100, status text


def _ydl(url: str, cfg: Config, cancel: threading.Event, progress: Progress, outtmpl: str,
         referer: str | None, playlist: bool) -> list[str]:
    def hook(d):
        if cancel.is_set():
            raise DownloadCancelled()
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            if total:
                pct = 100.0 * d.get("downloaded_bytes", 0) / total
            elif d.get("fragment_count"):
                pct = 100.0 * d.get("fragment_index", 0) / d["fragment_count"]
            else:
                pct = 0.0
            speed = d.get("speed")
            text = f"{speed / 1e6:.1f} MB/s" if speed else "downloading"
            parts = d.get("markgrab_parts")
            progress(min(pct, 99.0), text, parts) if parts else progress(min(pct, 99.0), text)
        elif d.get("status") == "finished":
            progress(99.0, "finishing")

    opts = {
        "outtmpl": outtmpl, "format": _format(cfg.max_height), "merge_output_format": "mp4",
        "noplaylist": not playlist, "playlistend": cfg.max_playlist, "quiet": True, "no_warnings": True,
        "noprogress": True, "progress_hooks": [hook], "windowsfilenames": True, "retries": 5,
        "fragment_retries": 10, "concurrent_fragment_downloads": max(1, cfg.chunks),
        "markgrab_chunks": cfg.chunks, "continuedl": True,
        "socket_timeout": 20, "extractor_retries": 2, "ignoreerrors": False, "paths": {"home": cfg.out_dir},
        "http_headers": {"User-Agent": sniff.UA, **({"Referer": referer} if referer else {})},
    }
    if (d := ffmpeg_dir()):
        opts["ffmpeg_location"] = d
    if cfg.cookies_browser:
        opts["cookiesfrombrowser"] = (cfg.cookies_browser,)
    if cfg.proxy:
        opts["proxy"] = cfg.proxy
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except DownloadCancelled:
        raise Cancelled()
    entries = info.get("entries") if info and info.get("_type") == "playlist" else [info]
    paths = []
    for e in entries or []:
        for r in (e or {}).get("requested_downloads") or []:
            if r.get("filepath") and os.path.isfile(r["filepath"]):
                paths.append(r["filepath"])
    if not paths:
        raise NoMedia("yt-dlp finished but produced no file")
    return paths


def _probe(path: str) -> tuple[int, str, bool]:
    """(height, container extension, has_video)."""
    ff = ffmpeg_dir()
    exe = os.path.join(ff, FFMPEG) if ff else "ffmpeg"  # only ffmpeg is bundled: read its stream banner
    ext = os.path.splitext(path)[1].lstrip(".").lower()
    try:
        r = subprocess.run([exe, "-hide_banner", "-i", path], capture_output=True, text=True, errors="ignore",
                           timeout=60, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return 0, ext, True
    sizes = re.findall(r"Video:[^\n]*?,\s*(\d{2,5})x(\d{2,5})", r.stderr)
    return max((int(h) for _w, h in sizes), default=0), ext, "Video:" in r.stderr


_DUR = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")


def _duration_of(args: list[str], timeout: int) -> float | None:
    """Ask ffmpeg for the length of a file or stream. None when unknown (live streams, errors)."""
    ff = ffmpeg_dir()
    exe = os.path.join(ff, FFMPEG) if ff else "ffmpeg"
    try:
        r = subprocess.run([exe, "-hide_banner", *args], capture_output=True, text=True, errors="ignore",
                           timeout=timeout, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = _DUR.search(r.stderr)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else None


def file_duration(path: str) -> float | None:
    return _duration_of(["-i", path], 60)


def stream_duration(url: str, referer: str | None = None, proxy: str | None = None) -> float | None:
    args = ["-user_agent", sniff.UA]
    if referer:
        args += ["-referer", referer]
    if proxy and proxy.startswith("http"):
        args += ["-http_proxy", proxy]
    return _duration_of(args + ["-i", url], 20)


def _rm(path: str) -> None:
    for p in (path, path + ".parts"):
        try:
            os.remove(p)
        except OSError:
            pass


def enforce(path: str, cfg: Config) -> str:
    """Guarantee mp4 and height <= max_height, whichever tier produced the file."""
    height, ext, has_video = _probe(path)
    if not has_video or (ext == "mp4" and height <= cfg.max_height):
        return path
    ff = ffmpeg_dir()
    exe = os.path.join(ff, FFMPEG) if ff else "ffmpeg"
    final = os.path.splitext(path)[0] + ".mp4"
    tmp = os.path.splitext(path)[0] + ".enforce.mp4"
    if height <= cfg.max_height:  # only the container is wrong: try a lossless remux first
        cmd = [exe, "-y", "-v", "error", "-i", path, "-c", "copy", "-movflags", "+faststart", tmp]
        if subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW).returncode == 0 and os.path.isfile(tmp):
            os.replace(tmp, final)
            if final != path:
                os.remove(path)
            return final
    vf = f"scale=-2:'min({cfg.max_height},ih)'"
    cmd = [exe, "-y", "-v", "error", "-i", path, "-vf", vf, "-c:v", "libx264", "-preset", "veryfast",
           "-crf", "23", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", tmp]
    r = subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW)
    if r.returncode != 0 or not os.path.isfile(tmp):
        raise NoMedia("could not convert to 720p mp4: " + r.stderr.decode(errors="ignore")[-200:])
    os.replace(tmp, final)
    if final != path:
        os.remove(path)
    return final


def _tmpl(title: str, key: str) -> str:
    return f"{_safe(title)} [{hashlib.sha1(key.encode()).hexdigest()[:8]}].%(ext)s"


def download(url: str, title: str, key: str, cfg: Config, cancel: threading.Event, progress: Progress) -> list[str]:
    """Returns file paths. Raises NoMedia / Unreachable / Cancelled."""
    host = urlsplit(url).hostname or ""
    with _host_lock:
        if _host_fails.get(host, 0) >= BREAKER:
            raise Unreachable(f"{host} is not reachable from this network (skipped after {BREAKER} failures). "
                              "Turn on your VPN or set a proxy in Settings, then Retry problems.")
    try:
        if not cfg.proxy:  # with a proxy the proxy does the connecting; we cannot probe it from here
            _preflight(url)
        paths = _tiers(url, title, key, cfg, cancel, progress)
    except Unreachable:
        with _host_lock:
            _host_fails[host] = _host_fails.get(host, 0) + 1
        raise
    with _host_lock:
        _host_fails[host] = 0
    return paths


def _tiers(url: str, title: str, key: str, cfg: Config, cancel: threading.Event, progress: Progress) -> list[str]:
    got = _find(url, title, key, cfg, cancel, progress)
    return _skip_short(got, url, title, key, cfg, cancel, progress) if cfg.skip_ads else got


def _skip_short(got: list[str], url: str, title: str, key: str, cfg: Config, cancel: threading.Event,
                progress: Progress) -> list[str]:
    """Ads and previews are short. Drop short clips when longer ones were found; when only a short clip was
    found, look once more on the page for a longer video before settling for it."""
    durs = {p: file_duration(p) for p in got}
    keep = [p for p, d in durs.items() if d is None or d >= ads.AD_MAX_S]
    if keep:
        for p in got:
            if p not in keep:
                _rm(p)
        return keep
    progress(1, "short clip, looking for the main video")
    try:
        page, html_text = sniff.fetch(url, proxy=cfg.proxy)
        cands = [u for u in sniff.static_sniff(page, html_text).direct[:8] if not ads.is_ad_url(u)]
        with ThreadPoolExecutor(4) as ex:
            lens = list(ex.map(lambda u: stream_duration(u, page, cfg.proxy), cands))
    except Exception:
        return got
    tmpl = _tmpl(title or "video", key).replace("].%(ext)s", "] main.%(ext)s")
    for u in [u for u, d in zip(cands, lens) if d and d >= ads.AD_MAX_S][:3]:
        if cancel.is_set():
            raise Cancelled()
        try:
            new = [enforce(p, cfg) for p in _ydl(u, cfg, cancel, progress, tmpl, page, False)]
        except Cancelled:
            raise
        except Exception:
            continue
        for p in got:
            _rm(p)
        out = []
        for p in new:  # the temporary " main" name is only there so it cannot collide with the clip just removed
            final = p.replace(" main.", ".")
            try:
                os.replace(p, final)
                out.append(final)
            except OSError:
                out.append(p)
        return out
    return got


def _find(url: str, title: str, key: str, cfg: Config, cancel: threading.Event, progress: Progress) -> list[str]:
    """Run the detection tiers in order."""
    os.makedirs(cfg.out_dir, exist_ok=True)
    errors: list[str] = []
    seen: set[str] = set()

    def attempt(target: str, referer: str | None, own_name: bool, playlist: bool = False) -> list[str] | None:
        if target in seen:
            return None
        seen.add(target)
        tmpl = _tmpl(title or "video", key) if own_name else "%(title).110B [%(id)s].%(ext)s"
        try:
            return [enforce(p, cfg) for p in _ydl(target, cfg, cancel, progress, tmpl, referer, playlist)]
        except Cancelled:
            raise
        except Exception as e:  # keep going: the next tier may still work
            errors.append(f"{type(e).__name__}: {str(e)[:160]}")
            return None

    def order(cands: list[str], page: str, known: dict[str, float]) -> list[str]:
        """Drop ad URLs, then try the long candidates first and the short ones (ads, previews) last."""
        if not cfg.skip_ads:
            return cands
        all_ = cands
        cands = [u for u in cands if not ads.is_ad_url(u)]
        if not cands:
            return all_  # the filter must never leave nothing to try: a false positive would mean no download
        if len(cands) < 2:
            return cands + [u for u in all_ if u not in cands]
        with ThreadPoolExecutor(4) as ex:
            durs = list(ex.map(lambda u: known.get(u) or stream_duration(u, page, cfg.proxy), cands))
        long_ = [u for u, d in zip(cands, durs) if d is None or d >= ads.AD_MAX_S]
        short = [u for u, d in zip(cands, durs) if d is not None and d < ads.AD_MAX_S]
        if short and long_:
            progress(1, "skipping ads")
        return long_ + short + [u for u in all_ if u not in cands]

    def try_sniffed(s: sniff.Sniffed, page: str, depth: int) -> list[str] | None:
        for cand in order(s.direct[:8], page, s.durs)[:8]:
            progress(1, "found stream")
            if (got := attempt(cand, page, own_name=True)):
                return got
        if depth < 2:
            for emb in [e for e in s.embeds if not (cfg.skip_ads and ads.is_ad_url(e))][:4]:  # player iframes: let yt-dlp try them, then sniff them too
                progress(1, "embedded player")
                if (got := attempt(emb, page, own_name=False)):
                    return got
                try:
                    if (got := try_sniffed(sniff.static_sniff(emb, proxy=cfg.proxy), emb, depth + 1)):
                        return got
                except Exception as e:
                    errors.append(f"embed: {str(e)[:100]}")
        return None

    progress(0, "identifying")
    if (got := attempt(url, None, own_name=False, playlist=True)):  # tier 1
        return got
    if cancel.is_set():
        raise Cancelled()
    page, s = url, sniff.Sniffed()
    try:  # tier 2
        progress(1, "reading page")
        page, html_text = sniff.fetch(url, proxy=cfg.proxy)
        s = sniff.static_sniff(page, html_text)
        if (got := try_sniffed(s, page, 0)):
            return got
    except Exception as e:
        errors.append(f"page: {str(e)[:120]}")
    page_fetched = page != url or bool(s.direct or s.embeds) or not any(e.startswith("page:") for e in errors)
    unreachable = bool(errors) and all(_NET_ERR.search(e) for e in errors)
    if unreachable and not page_fetched:  # the page itself can't be opened: a browser won't do better
        raise Unreachable("; ".join(errors[-2:]))
    if cfg.use_browser_sniff and sniff.browser_available() and not cancel.is_set():  # tier 3
        progress(1, "browser check")
        b = sniff.browser_sniff(url, cancel=cancel, proxy=cfg.proxy)
        b.direct = [u for u in b.direct if u not in s.direct]
        if (got := try_sniffed(b, url, 0)):
            return got
    if unreachable:
        raise Unreachable("; ".join(errors[-2:]))
    raise NoMedia("; ".join(errors[-3:]) or "no video found on this page")
