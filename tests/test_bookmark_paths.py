"""Browser folders differ per operating system; check each layout from any machine."""
import os

import pytest

from markgrab import bookmarks


@pytest.mark.parametrize("platform, chrome, firefox", [
    ("darwin", ("Library", "Application Support", "Google", "Chrome"),
     ("Library", "Application Support", "Firefox", "Profiles")),
    ("linux", (".config", "google-chrome"), (".mozilla", "firefox")),
])
def test_unix_roots(monkeypatch, platform, chrome, firefox):
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(bookmarks, "_HOME", "home")
    chromium, opera, ff = bookmarks._roots(platform)
    assert dict(chromium)["Chrome"] == os.path.join("home", *chrome)
    assert [n for n, _ in opera] == ["Opera", "Opera GX"]
    assert ff == os.path.join("home", *firefox)


def test_windows_roots(monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", "L")
    monkeypatch.setenv("APPDATA", "R")
    chromium, opera, ff = bookmarks._roots("win32")
    assert dict(chromium)["Chrome"] == os.path.join("L", "Google", "Chrome", "User Data")
    assert dict(chromium)["Edge"] == os.path.join("L", "Microsoft", "Edge", "User Data")
    assert dict(opera)["Opera GX"] == os.path.join("R", "Opera Software", "Opera GX Stable")
    assert ff == os.path.join("R", "Mozilla", "Firefox", "Profiles")
