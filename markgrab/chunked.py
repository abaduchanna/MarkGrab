"""Multi-connection download for plain HTTP files: one file is split into byte ranges and the
ranges are fetched in parallel (up to 32). Installed into yt-dlp as the downloader for http/https.
Servers without Range support, small files and impersonated requests use the stock downloader.
HLS/DASH streams are already fragmented: yt-dlp fetches those fragments in parallel itself."""
from __future__ import annotations

import json
import os
import threading
import time

from yt_dlp import downloader as _dl
from yt_dlp.downloader.http import HttpFD
from yt_dlp.networking import Request
from yt_dlp.utils.networking import HTTPHeaderDict

MIN_PART = 1 << 20  # never make parts smaller than 1 MiB
READ = 1 << 18


class ChunkedHttpFD(HttpFD):
    def real_download(self, filename, info_dict):
        n = int(self.params.get("markgrab_chunks") or 1)
        if n <= 1 or info_dict.get("request_data") or info_dict.get("impersonate") or info_dict.get("is_live"):
            return super().real_download(filename, info_dict)
        headers = HTTPHeaderDict({"Accept-Encoding": "identity"}, info_dict.get("http_headers"))
        headers.pop("Range", None)
        url = info_dict["url"]
        total = self._probe(url, headers)
        if not total or total < 2 * MIN_PART:
            return super().real_download(filename, info_dict)
        n = max(1, min(n, total // MIN_PART))
        size = -(-total // n)
        bounds = [(i * size, min((i + 1) * size, total) - 1) for i in range(n) if i * size < total]
        tmp = self.temp_name(filename)
        side = tmp + ".parts"
        pos = self._resume(tmp, side, url, total, bounds)
        stop, errors, lock = threading.Event(), [], threading.Lock()

        def part(i):
            lo, hi = bounds[i]
            for attempt in range(6):
                if stop.is_set() or lo + pos[i] > hi:
                    return
                try:
                    req = Request(url, headers=HTTPHeaderDict(headers, {"Range": f"bytes={lo + pos[i]}-{hi}"}))
                    resp = self.ydl.urlopen(req)
                    if getattr(resp, "status", 206) != 206:
                        raise OSError(f"server ignored Range (status {resp.status})")
                    with open(tmp, "r+b") as f:
                        f.seek(lo + pos[i])
                        while not stop.is_set() and lo + pos[i] <= hi:
                            buf = resp.read(min(READ, hi - lo - pos[i] + 1))
                            if not buf:
                                break
                            f.write(buf)
                            pos[i] += len(buf)
                    resp.close()
                except Exception as e:  # retry this part from where it stopped
                    if attempt == 5:
                        with lock:
                            errors.append(e)
                        stop.set()
                        return
                    time.sleep(min(2 ** attempt, 8))

        threads = [threading.Thread(target=part, args=(i,), daemon=True) for i in range(len(bounds))]
        started, base = time.time(), sum(pos)
        for t in threads:
            t.start()
        try:
            while any(t.is_alive() for t in threads):
                time.sleep(0.25)
                done = sum(pos)
                dt = max(time.time() - started, 0.001)
                speed = (done - base) / dt
                self._hook_progress({
                    "status": "downloading", "downloaded_bytes": done, "total_bytes": total, "tmpfilename": tmp,
                    "filename": filename, "eta": (total - done) / speed if speed else None, "speed": speed,
                    "elapsed": dt,
                    "markgrab_parts": [pos[i] / (bounds[i][1] - bounds[i][0] + 1) for i in range(len(bounds))],
                }, info_dict)
        except BaseException:  # cancel (hook raised) or Ctrl-C: keep progress for resume
            stop.set()
            for t in threads:
                t.join()
            self._save(side, url, total, bounds, pos)
            raise
        for t in threads:
            t.join()
        if errors or sum(pos) < total:
            self._save(side, url, total, bounds, pos)
            raise errors[0] if errors else OSError("download ended early")
        if os.path.exists(side):
            os.remove(side)
        self.try_rename(tmp, filename)
        self._hook_progress({"status": "finished", "downloaded_bytes": total, "total_bytes": total,
                             "filename": filename, "elapsed": time.time() - started}, info_dict)
        return True

    def _probe(self, url, headers):
        try:
            resp = self.ydl.urlopen(Request(url, headers=HTTPHeaderDict(headers, {"Range": "bytes=0-0"})))
            rng = resp.headers.get("Content-Range", "")
            status = getattr(resp, "status", 0)
            resp.close()
            if status == 206 and "/" in rng:
                return int(rng.rsplit("/", 1)[1])
        except Exception:
            pass
        return 0

    @staticmethod
    def _resume(tmp, side, url, total, bounds):
        pos = [0] * len(bounds)
        try:
            with open(side, encoding="utf-8") as f:
                s = json.load(f)
            if s["url"] == url and s["total"] == total and s["n"] == len(bounds) and os.path.getsize(tmp) == total:
                return s["pos"]
        except (OSError, ValueError, KeyError):
            pass
        with open(tmp, "wb") as f:
            f.truncate(total)
        return pos

    @staticmethod
    def _save(side, url, total, bounds, pos):
        try:
            with open(side, "w", encoding="utf-8") as f:
                json.dump({"url": url, "total": total, "n": len(bounds), "pos": pos}, f)
        except OSError:
            pass


def install() -> None:
    _dl.PROTOCOL_MAP["http"] = ChunkedHttpFD
    _dl.PROTOCOL_MAP["https"] = ChunkedHttpFD
