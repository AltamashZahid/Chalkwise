"""PDF Reader - entry point.  Usage:  python main.py [file.pdf]"""
import os
import sys

if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "--ocr-worker":
    # background text recognition for Study > Make scanned pages searchable (no window)
    from app.study.ocr import worker_main
    sys.exit(worker_main(sys.argv[2:]))

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from app.main_window import ICON, MainWindow


def main() -> int:
    if os.name == "nt":
        # own taskbar icon/group instead of python.exe's
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PDFReader.App")
        except Exception:
            pass
    if "--selftest" in sys.argv:
        from app.selftest import run
        i = sys.argv.index("--selftest")
        return run(sys.argv[i + 1] if len(sys.argv) > i + 1 else None)
    if sys.platform.startswith("linux") and os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("QT_QPA_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = "wayland;xcb"   # native Wayland; X11 only as a fallback
    app = QApplication(sys.argv)
    app.setApplicationName("PDF Reader")
    app.setStyle("Fusion")
    if sys.platform.startswith("linux"):
        # matches chalkwise.desktop: Wayland/X11 docks show our icon and name, not "python"
        app.setDesktopFileName("chalkwise")
    if os.path.exists(ICON):
        app.setWindowIcon(QIcon(ICON))
    win = MainWindow()
    win.show()
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        win.open_file(sys.argv[1])
    else:
        QTimer.singleShot(500, win.show_welcome)   # first launch only
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
