"""Build the Linux packages (run on Linux, x86_64):  .venv/bin/python tools/build_linux.py

1. regenerates the icon and the sample lesson PDF
2. PyInstaller -> dist/chalkwise/  (the app folder, Python included)
3. dist/Chalkwise-<version>-x86_64.AppImage   one file: chmod +x and double-click
4. dist/chalkwise-<version>-linux-x86_64.tar.gz   the app folder + install.sh (menu entry, icon,
   "Open with" for PDFs, ~/.local only, no sudo)

Needs desktop-file-utils (sudo apt install desktop-file-utils). appimagetool is downloaded once
into build/ (pinned version). It runs with
APPIMAGE_EXTRACT_AND_RUN=1, so FUSE isn't needed (works in containers and WSL too).
"""
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSION = "0.2.0"
APPIMAGETOOL = "https://github.com/AppImage/appimagetool/releases/download/1.9.0/appimagetool-x86_64.AppImage"

DESKTOP = """[Desktop Entry]
Type=Application
Name=Chalkwise
GenericName=PDF Reader and Lesson Maker
Comment=Read, draw on and narrate PDFs; make animated lessons
Exec={exec} %f
Icon=chalkwise
Terminal=false
Categories=Office;Viewer;
MimeType=application/pdf;
Keywords=pdf;annotate;draw;lesson;animation;replay;
StartupWMClass=chalkwise
"""

APPRUN = """#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/lib/chalkwise/chalkwise" "$@"
"""

INSTALL_SH = """#!/bin/sh
# Installs Chalkwise for this user only (no sudo):
#   app      -> ~/.local/opt/chalkwise
#   command  -> ~/.local/bin/chalkwise
#   menu     -> ~/.local/share/applications/chalkwise.desktop  (+ "Open with" for PDFs)
# Remove again with:  ./install.sh --uninstall
set -e
HERE="$(dirname "$(readlink -f "$0")")"
OPT="$HOME/.local/opt/chalkwise"
BIN="$HOME/.local/bin"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICONS="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/256x256/apps"

if [ "$1" = "--uninstall" ]; then
  rm -rf "$OPT" "$BIN/chalkwise" "$APPS/chalkwise.desktop" "$ICONS/chalkwise.png"
  command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" || true
  echo "Chalkwise removed. (Your voices and settings stay in ~/.local/share/chalkwise and ~/.config/PdfReader.)"
  exit 0
fi

mkdir -p "$OPT" "$BIN" "$APPS" "$ICONS"
rm -rf "$OPT"
cp -r "$HERE/chalkwise" "$OPT"
ln -sf "$OPT/chalkwise" "$BIN/chalkwise"
cp "$HERE/chalkwise.png" "$ICONS/chalkwise.png"
sed "s|@EXEC@|$OPT/chalkwise|" "$HERE/chalkwise.desktop" > "$APPS/chalkwise.desktop"
command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" 2>/dev/null || true
echo "Chalkwise installed. Find it in your app menu, or run: chalkwise"
case ":$PATH:" in *":$BIN:"*) ;; *) echo "(Add $BIN to your PATH to use the 'chalkwise' command.)";; esac
"""


def run(cmd, **kw):
    print(">", " ".join(f'"{c}"' if " " in c else c for c in cmd), flush=True)
    subprocess.run(cmd, check=True, cwd=ROOT, **kw)


def write(path, text, executable=False):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    if executable:
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def appimagetool() -> str:
    path = os.path.join(ROOT, "build", "appimagetool-x86_64.AppImage")
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        print("downloading appimagetool…", flush=True)
        urllib.request.urlretrieve(APPIMAGETOOL, path + ".part")
        os.replace(path + ".part", path)
        os.chmod(path, 0o755)
    return path


def main():
    if not sys.platform.startswith("linux"):
        sys.exit("Run this on Linux (on Windows use tools/build_windows.py).")
    if not shutil.which("desktop-file-validate"):
        sys.exit("appimagetool needs desktop-file-validate:  sudo apt install desktop-file-utils")
    py = sys.executable
    run([py, os.path.join("tools", "make_icon.py")])
    run([py, os.path.join("tools", "make_sample_lesson.py")])
    run([py, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", "dist", "--workpath",
         os.path.join("build", "pyinstaller"), os.path.join("tools", "pdf_reader.spec")])
    app_dir = os.path.join(ROOT, "dist", "chalkwise")
    size = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(app_dir) for f in fs
               if not os.path.islink(os.path.join(d, f)))
    print(f"app folder: {size / 1e6:.0f} MB")
    icon = os.path.join(ROOT, "app", "resources", "icon.png")

    # ---- AppImage
    appdir = os.path.join(ROOT, "build", "Chalkwise.AppDir")
    shutil.rmtree(appdir, ignore_errors=True)
    shutil.copytree(app_dir, os.path.join(appdir, "usr", "lib", "chalkwise"), symlinks=True)
    write(os.path.join(appdir, "AppRun"), APPRUN, executable=True)
    write(os.path.join(appdir, "chalkwise.desktop"), DESKTOP.format(exec="chalkwise"))
    shutil.copy(icon, os.path.join(appdir, "chalkwise.png"))
    shutil.copy(icon, os.path.join(appdir, ".DirIcon"))
    out = os.path.join(ROOT, "dist", f"Chalkwise-{VERSION}-x86_64.AppImage")
    run([appimagetool(), "--no-appstream", appdir, out], env={**os.environ, "APPIMAGE_EXTRACT_AND_RUN": "1",
                                                              "ARCH": "x86_64"})
    print(f"\nAppImage: {out}  ({os.path.getsize(out) / 1e6:.0f} MB)")

    # ---- tar.gz with install.sh
    stage = os.path.join(ROOT, "build", "tarball", f"chalkwise-{VERSION}")
    shutil.rmtree(os.path.dirname(stage), ignore_errors=True)
    os.makedirs(stage)
    shutil.copytree(app_dir, os.path.join(stage, "chalkwise"), symlinks=True)
    shutil.copy(icon, os.path.join(stage, "chalkwise.png"))
    write(os.path.join(stage, "chalkwise.desktop"), DESKTOP.format(exec="@EXEC@"))
    write(os.path.join(stage, "install.sh"), INSTALL_SH, executable=True)
    tgz = os.path.join(ROOT, "dist", f"chalkwise-{VERSION}-linux-x86_64.tar.gz")
    with tarfile.open(tgz, "w:gz") as t:
        t.add(stage, arcname=os.path.basename(stage))
    print(f"tarball:  {tgz}  ({os.path.getsize(tgz) / 1e6:.0f} MB)")


if __name__ == "__main__":
    main()
