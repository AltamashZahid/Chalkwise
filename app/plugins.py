"""Plugin system: every *.py file in the plugins/ folder becomes a menu entry.

A plugin is a plain Python file that defines:

    NAME = "My plugin"            # menu label (optional, defaults to file name)
    DESCRIPTION = "What it does"  # tooltip (optional)
    SHORTCUT = "Ctrl+Alt+W"       # keyboard shortcut (optional)

    def run(api):                 # required
        ...

`api` is a PluginAPI (below). Changes a plugin makes to the document are
recorded as one undo step automatically.
"""
from __future__ import annotations

import importlib.util
import os
import traceback
from dataclasses import dataclass
from typing import Callable

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QInputDialog, QMessageBox, QPlainTextEdit, QVBoxLayout


@dataclass
class Plugin:
    name: str
    description: str
    path: str
    run: Callable
    shortcut: str | None = None


class PluginManager:
    def __init__(self, folder: str):
        self.folder = folder
        self.plugins: list[Plugin] = []
        self.errors: list[str] = []

    def load_all(self) -> None:
        self.plugins, self.errors = [], []
        os.makedirs(self.folder, exist_ok=True)
        for fname in sorted(os.listdir(self.folder)):
            if not fname.endswith(".py") or fname.startswith("_"):
                continue
            path = os.path.join(self.folder, fname)
            stem = fname[:-3]
            try:
                spec = importlib.util.spec_from_file_location(f"pdfreader_plugin_{stem}", path)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                run = getattr(mod, "run", None)
                if not callable(run):
                    raise AttributeError("plugin has no run(api) function")
                self.plugins.append(Plugin(
                    name=getattr(mod, "NAME", stem.replace("_", " ").title()),
                    description=getattr(mod, "DESCRIPTION", ""),
                    path=path, run=run, shortcut=getattr(mod, "SHORTCUT", None),
                ))
            except Exception:
                self.errors.append(f"{fname}:\n{traceback.format_exc()}")


class PluginAPI:
    """The object handed to plugins and to the Python console as `api`."""

    def __init__(self, window):
        self._win = window

    # --- document access -------------------------------------------------
    @property
    def pdf(self):
        """The app's PdfDocument wrapper (add_markup, add_note, replace_span, ...)."""
        return self._win.pdf

    @property
    def doc(self):
        """The raw pymupdf.Document - full PyMuPDF power."""
        return self._win.pdf.doc

    @property
    def path(self) -> str | None:
        return self._win.pdf.path

    @property
    def page_index(self) -> int:
        return self._win.view.current_page

    @property
    def page(self):
        """The pymupdf.Page currently shown."""
        return self.doc[self.page_index] if self.doc else None

    @property
    def selected_text(self) -> str:
        return self._win.view.selected_text()

    @property
    def color(self) -> tuple:
        """Current annotation colour as (r, g, b) floats 0..1."""
        return self._win.view.color

    # --- UI helpers ------------------------------------------------------
    def goto_page(self, i: int) -> None:
        self._win.view.goto_page(i)

    def open(self, path: str) -> None:
        self._win.open_file(path)

    def message(self, text: str, title: str = "Plugin") -> None:
        QMessageBox.information(self._win, title, str(text))

    def ask_text(self, prompt: str, default: str = "", title: str = "Plugin") -> str | None:
        text, ok = QInputDialog.getText(self._win, title, prompt, text=default)
        return text if ok else None

    def confirm(self, question: str, title: str = "Plugin") -> bool:
        return QMessageBox.question(self._win, title, question) == QMessageBox.StandardButton.Yes

    def show_text(self, text: str, title: str = "Output") -> None:
        dlg = QDialog(self._win)
        dlg.setWindowTitle(title)
        dlg.resize(640, 480)
        edit = QPlainTextEdit(str(text))
        edit.setReadOnly(True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        copy = buttons.addButton("Copy", QDialogButtonBox.ButtonRole.ActionRole)
        copy.clicked.connect(lambda: self.copy(edit.toPlainText()))
        buttons.rejected.connect(dlg.reject)
        lay = QVBoxLayout(dlg)
        lay.addWidget(edit)
        lay.addWidget(buttons)
        dlg.exec()

    def copy(self, text: str) -> None:
        QGuiApplication.clipboard().setText(str(text))

    def status(self, text: str, ms: int = 4000) -> None:
        self._win.statusBar().showMessage(str(text), ms)

    def log(self, *args) -> None:
        """Print to the Python console panel."""
        self._win.console.write(" ".join(str(a) for a in args) + "\n")
