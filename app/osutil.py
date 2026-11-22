"""The few things that differ between Windows, Linux and macOS, in one place."""
from __future__ import annotations

import os
import sys

WINDOWS = os.name == "nt"
MAC = sys.platform == "darwin"
LINUX = sys.platform.startswith("linux")

# Fonts tried in order; Qt and matplotlib use the first one that is installed.
UI_FONTS = ["Segoe UI", "Inter", "Noto Sans", "Ubuntu", "Cantarell", "DejaVu Sans", "Helvetica", "Arial"]


def data_dir() -> str:
    """Where downloaded voices and caches live (kept across runs, never in the install folder).
    Windows: %LOCALAPPDATA%\\PDFReader, Linux: $XDG_DATA_HOME/chalkwise (~/.local/share/chalkwise),
    macOS: ~/Library/Application Support/Chalkwise."""
    if WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        d = os.path.join(base, "PDFReader")
    elif MAC:
        d = os.path.expanduser("~/Library/Application Support/Chalkwise")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
        d = os.path.join(base, "chalkwise")
    os.makedirs(d, exist_ok=True)
    return d


def multimedia_error() -> str | None:
    """None if Qt's audio module loads; otherwise why not. On Linux it needs the PulseAudio client
    library (libpulse0), which PipeWire and PulseAudio desktops already have."""
    try:
        import PySide6.QtMultimedia  # noqa: F401
        return None
    except ImportError as e:
        if LINUX and "libpulse" in str(e):
            return "Sound is off: install the PulseAudio client library (sudo apt install libpulse0)"
        return f"Sound is off: {e}"


def open_path(path: str) -> bool:
    """Open a file or folder with the desktop's default app (Explorer, Files/Dolphin, Finder…)."""
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    return QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(path)))


def ui_font(point_size: float | None = None):
    from PySide6.QtGui import QFont
    f = QFont()
    f.setFamilies(UI_FONTS)
    if point_size:
        f.setPointSizeF(point_size)
    return f


def mono_font(point_size: float | None = None):
    from PySide6.QtGui import QFont, QFontDatabase
    f = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    f.setFamilies(["Consolas", "Cascadia Mono", "JetBrains Mono", "DejaVu Sans Mono", "Liberation Mono",
                   "Menlo", f.family()])
    if point_size:
        f.setPointSizeF(point_size)
    return f
