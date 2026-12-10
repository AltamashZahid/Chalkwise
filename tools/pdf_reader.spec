# PyInstaller recipe for the app folder.  Build with:  python tools/build_windows.py  (or build_linux.py)
# -*- mode: python ; coding: utf-8 -*-
import os
import sys

from PyInstaller.utils.hooks import collect_all, collect_data_files

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

datas = [
    (os.path.join(ROOT, "app", "lesson", "prompt.md"), os.path.join("app", "lesson")),
    (os.path.join(ROOT, "app", "study", "glossary.json"), os.path.join("app", "study")),
    (os.path.join(ROOT, "app", "study", "tessdata", "eng.traineddata"), os.path.join("app", "study", "tessdata")),
    (os.path.join(ROOT, "app", "resources"), os.path.join("app", "resources")),
    (os.path.join(ROOT, "plugins"), "plugins"),
    (os.path.join(ROOT, "samples"), "samples"),
]
binaries = []
hiddenimports = ["app.lesson.ai", "app.lesson.dialog", "app.welcome", "app.readaloud",
                 "app.study.dialogs", "app.study.brief", "app.study.notes", "app.study.cite", "app.study.glossary",
                 "app.study.ocr", "app.study.flashcards", "app.study.flashcard_view"]
if sys.platform == "win32":
    hiddenimports += ["keyring.backends.Windows"]
    NAME = "PDF Reader"
else:
    # Linux: Secret Service (GNOME Keyring / KWallet) through D-Bus
    hiddenimports += ["keyring.backends.SecretService", "keyring.backends.kwallet", "secretstorage", "jeepney"]
    NAME = "chalkwise"

# packages with data files / native parts that PyInstaller can't discover by itself
for pkg in ("piper", "faster_whisper", "ctranslate2", "onnxruntime", "imageio_ffmpeg", "tokenizers"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h
datas += collect_data_files("certifi")

excludes = [
    "tkinter", "torch", "IPython", "jupyter", "pytest", "PyInstaller",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick", "PySide6.QtWebChannel",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.Qt3DExtras", "PySide6.QtQuick3D", "PySide6.QtCharts",
    "PySide6.QtDataVisualization", "PySide6.QtGraphs", "PySide6.QtLocation", "PySide6.QtPositioning",
    "PySide6.QtBluetooth", "PySide6.QtNfc", "PySide6.QtSensors", "PySide6.QtSerialPort", "PySide6.QtRemoteObjects",
    "PySide6.QtScxml", "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtDesigner", "PySide6.QtHelp", "PySide6.QtPdf",
    "PySide6.QtPdfWidgets", "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtQuickWidgets",
    "matplotlib.backends.backend_tkagg", "matplotlib.backends.backend_qtagg", "matplotlib.backends.backend_webagg",
]

a = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=NAME,
    icon=os.path.join(ROOT, "app", "resources", "icon.ico"),
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name=NAME, upx=False)
