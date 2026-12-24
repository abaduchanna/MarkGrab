import functools
import http.server
import os
import subprocess
import threading

import pytest

from markgrab import engine, sniff

FF = engine.ffmpeg_dir()
pytestmark = pytest.mark.skipif(FF is None, reason="ffmpeg not found")

PAGES = {
    "direct.html": '<html><body><video><source src="/v1080.mp4" type="video/mp4"></video></body></html>',
    "script.html": '<html><script>var cfg={"file":"http:\\/\\/HOST\\/v1080.mp4?x=1"};</script></html>',
    "embed.html": '<html><iframe src="/player.html"></iframe></html>',
    "player.html": '<html><body><script>player.load("/v1080.mp4")</script></body></html>',
    "nothing.html": "<html><body><p>just text</p></body></html>",
}


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    root = tmp_path_factory.mktemp("www")
    subprocess.run([os.path.join(FF, engine.FFMPEG), "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=1920x1080:d=2:r=15",
                    "-f", "lavfi", "-i", "sine=d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    "-shortest", str(root / "v1080.mp4")], check=True)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    host = f"127.0.0.1:{srv.server_address[1]}"
    for name, body in PAGES.items():
        (root / name).write_text(body.replace("HOST", host))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://{host}"
    srv.shutdown()


def run(url, tmp_path, browser=False):
    cfg = engine.Config(out_dir=str(tmp_path), use_browser_sniff=browser)
    return engine.download(url, "Test Clip", url, cfg, threading.Event(), lambda p, t: None)


@pytest.mark.parametrize("page", ["direct.html", "script.html", "embed.html"])
def test_finds_video_and_caps_720(server, tmp_path, page):
    paths = run(f"{server}/{page}", tmp_path)
    assert len(paths) == 1 and paths[0].endswith(".mp4")
    height, ext, has_video = engine._probe(paths[0])
    assert has_video and 0 < height <= 720 and ext == "mp4"


def test_no_video_page_raises(server, tmp_path):
    with pytest.raises(engine.NoMedia):
        run(f"{server}/nothing.html", tmp_path)


def test_blocked_site_is_unreachable_not_no_video(tmp_path):
    engine.reset_breaker()
    for _ in range(engine.BREAKER):  # closed port = connection refused, like an ISP block
        with pytest.raises(engine.Unreachable):
            run("http://127.0.0.1:1/video", tmp_path)
    with pytest.raises(engine.Unreachable, match="skipped"):  # breaker now skips the host instantly
        run("http://127.0.0.1:1/other", tmp_path)
    engine.reset_breaker()


def test_static_sniff_finds_inline_and_iframe(server):
    s = sniff.static_sniff(f"{server}/script.html")
    assert any(u.endswith("v1080.mp4?x=1") for u in s.direct)
    assert sniff.static_sniff(f"{server}/embed.html").embeds == [f"{server}/player.html"]
