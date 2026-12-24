# Build MarkGrab_Setup.exe: icon -> PyInstaller app -> Inno Setup installer.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = ".\.venv\Scripts\python.exe"

& $py tools\make_icon.py
& $py tools\make_version_info.py  # publisher, product and version shown in the EXE's Properties

# ffmpeg is bundled by the installer (not PyInstaller). Use the one on PATH.
$ff = (Get-Command ffmpeg -ErrorAction Stop).Source
New-Item -ItemType Directory -Force build_cache\bin | Out-Null
Copy-Item $ff build_cache\bin\ffmpeg.exe -Force

& $py -m PyInstaller --noconfirm --clean --windowed --noupx --version-file build_cache\version_info.txt --name MarkGrab --icon assets\markgrab.ico --add-data "assets\markgrab.ico;assets" `
    --collect-submodules yt_dlp --collect-data yt_dlp --collect-all curl_cffi --collect-all playwright `
    --exclude-module tkinter --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtQuick `
    --exclude-module PySide6.Qt3DCore --exclude-module PySide6.QtCharts --exclude-module PySide6.QtMultimedia `
    run.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

$iscc = (Get-ChildItem "$env:LOCALAPPDATA\Programs\Inno Setup*\ISCC.exe", "C:\Program Files*\Inno Setup*\ISCC.exe" `
    -ErrorAction SilentlyContinue | Select-Object -First 1).FullName
if (-not $iscc) { throw "Inno Setup not found (winget install JRSoftware.InnoSetup)" }
& $iscc installer.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
Get-Item installer\MarkGrab_Setup.exe | Select-Object Name, @{n = "MB"; e = { [int]($_.Length / 1MB) } }
