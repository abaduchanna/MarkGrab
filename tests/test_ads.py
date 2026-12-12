import os

from markgrab import ads, engine, sniff


def test_ad_urls_are_recognised_and_real_ones_are_not():
    for u in ("https://pubads.g.doubleclick.net/gampad/ads?x=1", "https://cdn.site.com/vast/tag.xml",
              "https://cdn.site.com/media/preroll_01.mp4", "https://s.exoclick.com/a.mp4", "https://x.com/ads/v.mp4"):
        assert ads.is_ad_url(u), u
    for u in ("https://cdn.site.com/videos/holiday-trip.mp4", "https://cdn.site.com/upload/loader.mp4",
              "https://cdn.site.com/hls/master.m3u8", "https://cdn.site.com/shadow/road.mp4"):
        assert not ads.is_ad_url(u), u


def test_ad_containers_are_recognised():
    assert ads.is_ad_attr("player ad-container") and ads.is_ad_attr("preroll") and ads.is_ad_attr(None, "ads_slot")
    assert not ads.is_ad_attr("video-player main", "shadow", "head")


def test_static_sniff_ignores_video_in_ad_container_and_ad_urls():
    html = ('<div><video class="main" src="/real.mp4"></video><video class="ad-slot" src="/promo-ad.mp4"></video>'
            '<video src="https://ads.doubleclick.net/spot.mp4"></video></div>')
    s = sniff.static_sniff("https://site.test/p", html)
    assert s.direct == ["https://site.test/real.mp4"]


def _cfg(tmp):
    return engine.Config(out_dir=str(tmp))


def test_short_clips_are_dropped_when_a_longer_video_exists(tmp_path, monkeypatch):
    long_, short = tmp_path / "long.mp4", tmp_path / "ad.mp4"
    long_.write_bytes(b"x")
    short.write_bytes(b"x")
    monkeypatch.setattr(engine, "file_duration", lambda p: 600.0 if p.endswith("long.mp4") else 12.0)
    got = engine._skip_short([str(short), str(long_)], "https://s.test/p", "t", "k", _cfg(tmp_path),
                             __import__("threading").Event(), lambda *a: None)
    assert got == [str(long_)] and not short.exists() and long_.exists()


def test_a_lone_short_clip_is_replaced_by_the_main_video_found_on_the_page(tmp_path, monkeypatch):
    ad = tmp_path / "t [x].mp4"
    ad.write_bytes(b"x")
    monkeypatch.setattr(engine, "file_duration", lambda p: 15.0)
    monkeypatch.setattr(sniff, "fetch", lambda url, proxy=None: (url, "<video src='/main.mp4'></video>"))
    monkeypatch.setattr(engine, "stream_duration", lambda u, r=None, p=None: 900.0)

    def fake_ydl(url, cfg, cancel, progress, tmpl, referer, playlist):
        path = tmp_path / tmpl.replace("%(ext)s", "mp4")
        path.write_bytes(b"main")
        return [str(path)]

    monkeypatch.setattr(engine, "_ydl", fake_ydl)
    monkeypatch.setattr(engine, "enforce", lambda p, cfg: p)
    got = engine._skip_short([str(ad)], "https://s.test/p", "t", "k", _cfg(tmp_path),
                             __import__("threading").Event(), lambda *a: None)
    assert len(got) == 1 and os.path.isfile(got[0]) and " main" not in got[0] and not ad.exists()


def test_a_lone_short_clip_is_kept_when_nothing_longer_exists(tmp_path, monkeypatch):
    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"x")
    monkeypatch.setattr(engine, "file_duration", lambda p: 20.0)
    monkeypatch.setattr(sniff, "fetch", lambda url, proxy=None: (url, "<p>nothing</p>"))
    got = engine._skip_short([str(clip)], "https://s.test/p", "t", "k", _cfg(tmp_path),
                             __import__("threading").Event(), lambda *a: None)
    assert got == [str(clip)] and clip.exists()


def test_normal_urls_are_not_mistaken_for_ads():
    for u in ("https://cdn.x.com/hls/1/master.m3u8?token=abc&ad=0", "https://v.site.com/pixel-art/play.mp4",
              "https://cdn.x.com/media/banner/1/index.m3u8", "https://x.com/tracking-tips/v.mp4",
              "https://x.com/sponsored-by/v.mp4"):
        assert not ads.is_ad_url(u), u
