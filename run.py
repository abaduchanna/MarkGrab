import sys


def selftest(out_path: str) -> int:
    """`MarkGrab.exe --selftest result.txt`: checks the packaged parts without opening a window."""
    lines = []
    try:
        import yt_dlp
        from markgrab import engine, sniff
        lines.append(f"yt_dlp {yt_dlp.version.__version__}")
        lines.append(f"ffmpeg_dir {engine.ffmpeg_dir()}")
        import curl_cffi
        lines.append(f"curl_cffi {curl_cffi.__version__}")
        lines.append(f"playwright {sniff.browser_available()}")
        s = sniff.browser_sniff("data:text/html,<video src='http://x.test/a.mp4'></video>", wait_s=1)
        lines.append(f"browser_sniff_ran {s.direct}")
        lines.append("OK")
    except Exception as e:  # report, never crash silently
        lines.append(f"ERROR {type(e).__name__}: {e}")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--selftest":
        sys.exit(selftest(sys.argv[2]))
    from markgrab.app import main
    sys.exit(main())
