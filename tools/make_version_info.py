"""Write build_cache/version_info.txt, the Windows version resource PyInstaller puts in MarkGrab.exe."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from markgrab import __version__

nums = tuple(int(n) for n in __version__.split(".")) + (0,)
fields = {
    "CompanyName": "3SVerse",
    "FileDescription": "MarkGrab - bookmark video downloader",
    "FileVersion": __version__,
    "InternalName": "MarkGrab",
    "LegalCopyright": "Copyright (c) 2026 3SVerse",
    "OriginalFilename": "MarkGrab.exe",
    "ProductName": "MarkGrab",
    "ProductVersion": __version__,
}
strings = ", ".join(f"StringStruct({k!r}, {v!r})" for k, v in fields.items())
os.makedirs(os.path.join(ROOT, "build_cache"), exist_ok=True)
with open(os.path.join(ROOT, "build_cache", "version_info.txt"), "w", encoding="utf-8") as f:
    f.write(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={nums}, prodvers={nums}, mask=0x3F, flags=0, OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('040904B0', [{strings}])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])])
""")
