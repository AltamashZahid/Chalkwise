"""Build the Windows installer:  .venv\\Scripts\\python.exe tools\\build_windows.py

1. regenerates the icon and the sample lesson PDF
2. PyInstaller -> dist\\PDF Reader\\  (the app folder, Python included)
3. Inno Setup  -> dist\\PDFReader-Setup-<version>.exe
"""
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSION = "0.1.0"


def iscc() -> str:
    for p in (os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Inno Setup 6", "ISCC.exe"),
              r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe", r"C:\Program Files\Inno Setup 6\ISCC.exe"):
        if os.path.exists(p):
            return p
    found = shutil.which("ISCC")
    if found:
        return found
    sys.exit("Inno Setup 6 not found. Install it with:  winget install JRSoftware.InnoSetup --scope user")


def run(cmd):
    print(">", " ".join(f'"{c}"' if " " in c else c for c in cmd), flush=True)
    subprocess.run(cmd, check=True, cwd=ROOT)


def main():
    py = sys.executable
    run([py, os.path.join("tools", "make_icon.py")])
    run([py, os.path.join("tools", "make_sample_lesson.py")])
    run([py, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", "dist", "--workpath",
         os.path.join("build", "pyinstaller"), os.path.join("tools", "pdf_reader.spec")])
    app_dir = os.path.join(ROOT, "dist", "PDF Reader")
    size = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(app_dir) for f in fs)
    print(f"app folder: {size / 1e6:.0f} MB")
    run([iscc(), f"/DAppVersion={VERSION}", os.path.join("tools", "installer.iss")])
    setup = os.path.join(ROOT, "dist", f"PDFReader-Setup-{VERSION}.exe")
    print(f"\ninstaller: {setup}  ({os.path.getsize(setup) / 1e6:.0f} MB)")


if __name__ == "__main__":
    main()
