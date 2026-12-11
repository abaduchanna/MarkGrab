# MarkGrab

Download the videos from your browser bookmarks. Pick your browsers, MarkGrab reads the bookmarks, removes duplicates, finds the video on each page and saves it as an mp4 of 720p or lower.

Windows desktop app, built with PySide6 (Qt) and yt-dlp.

**Site:** https://abaduchanna.github.io/MarkGrab/ 
**Download:** [latest release](https://github.com/abaduchanna/MarkGrab/releases/latest) (`MarkGrab_Setup.exe`, installs for your user, no admin needed)

## What it does

- **Reads bookmarks** from Chrome, Edge, Brave, Opera, Opera GX, Vivaldi and Firefox, per profile. You tick the profiles you want. An exported bookmarks `.html` file also works.
- **Removes duplicates.** `www.`, `m.`, tracking parameters (`utm_*`, `fbclid`, ...), `#fragments`, trailing slashes, and `youtu.be` / `/shorts/` forms of the same YouTube video count as one link.
- **Two speed controls, set with a preset, a slider or a box.** *Downloads at once* is how many different links run together (1 to 32), so you can keep your network from being exhausted. *Chunks per file* is how many parallel connections one file uses (1 to 32). Plain http files are split into byte ranges, HLS/DASH streams into fragments. The Progress column shows one segment per chunk, and links over the limit wait as *Queued*.
- **Saves mp4, 720p at most.** Adaptive streams are capped at 720p; a larger file or another container is converted with ffmpeg.
- **Resumes.** The queue is stored in `%APPDATA%\MarkGrab\state.db`. Pause or close the app and unfinished downloads continue from their partial files. Links finished earlier are not queued again.

## Finding the video

A page is not given up on after the first try. For each link MarkGrab runs these steps in order and stops at the first one that produces a file:

1. yt-dlp on the page URL (1800+ site extractors and its generic HTML5/HLS/DASH finder).
2. The page HTML: `og:video`, `<video>` / `<source>`, JSON-LD `contentUrl`, media URLs inside inline scripts, and player iframes (followed two levels deep).
3. A hidden Edge/Chrome window (Deep detection, on by default): opens the page, presses play and watches the network for `.m3u8`, `.mpd` and `.mp4` responses.

No tool can guarantee every page. DRM-protected video and players that only expose in-memory (blob/MSE) streams are not supported.

## If a site will not open

If your network or ISP blocks a site, MarkGrab reports **Site unreachable**, not "no video found", and skips the rest of that site's links after three failures. Turn on a VPN, or put a proxy in Settings (for example `socks5://127.0.0.1:1080`), then press **Retry problems**.

## Run from source

```powershell
python -m venv --system-site-packages .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python run.py
```

ffmpeg must be on `PATH` (or in a `bin` folder next to the app).

## Build the installer

Needs [Inno Setup 6](https://jrsoftware.org/isinfo.php) and ffmpeg on `PATH`.

```powershell
.\build.ps1
```

This renders the icon, builds the app with PyInstaller and writes `installer\MarkGrab_Setup.exe`. `MarkGrab.exe --selftest result.txt` checks that yt-dlp, ffmpeg and the browser sniffer work inside the packaged build.

## Tests

```powershell
.\.venv\Scripts\python -m pytest -q tests
```

Covers the bookmark readers, de-duplication, the 720p cap, inline-script and iframe detection, blocked-site handling, 32-way concurrency, and pause/resume.

## Responsible use

Download only videos you have the right to save, and follow each site's terms. MarkGrab does not bypass DRM.

## License

[MIT](LICENSE)
