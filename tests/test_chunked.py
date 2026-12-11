import hashlib
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import yt_dlp

from markgrab import chunked

DATA = os.urandom(9 * 1024 * 1024 + 123)
RANGES: list[str] = []


class H(BaseHTTPRequestHandler):
    support_range = True

    def log_message(self, *a):
        pass

    def do_GET(self):
        rng = self.headers.get("Range")
        if rng and self.support_range:
            RANGES.append(rng)
            a, b = re.match(r"bytes=(\d+)-(\d*)", rng).groups()
            a, b = int(a), int(b) if b else len(DATA) - 1
            body = DATA[a:b + 1]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {a}-{b}/{len(DATA)}")
        else:
            body = DATA
            self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class NoRange(H):
    support_range = False


def serve(handler):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def fetch(srv, out, chunks):
    chunked.install()
    opts = {"quiet": True, "no_warnings": True, "outtmpl": str(out / "f.%(ext)s"), "markgrab_chunks": chunks,
            "format": "best"}
    url = f"http://127.0.0.1:{srv.server_port}/clip.mp4"
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(url, download=True)
    return info["requested_downloads"][0]["filepath"]


def test_file_is_split_into_parallel_ranges(tmp_path):
    RANGES.clear()
    srv = serve(H)
    path = fetch(srv, tmp_path, 8)
    srv.shutdown()
    assert hashlib.sha256(open(path, "rb").read()).digest() == hashlib.sha256(DATA).digest()
    starts = {r.split("=")[1].split("-")[0] for r in RANGES if r != "bytes=0-0"}
    assert len(starts) == 8  # 8 distinct byte ranges requested
    assert not [p for p in os.listdir(tmp_path) if p.endswith(".parts")]


def test_server_without_range_falls_back(tmp_path):
    srv = serve(NoRange)
    path = fetch(srv, tmp_path, 8)
    srv.shutdown()
    assert open(path, "rb").read() == DATA
