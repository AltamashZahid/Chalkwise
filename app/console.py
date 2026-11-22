"""Dockable Python console: run scripts against the open PDF."""
from __future__ import annotations

import contextlib
import io
import traceback

import pymupdf
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDockWidget, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

EXAMPLE = """\
# Python console - Ctrl+Enter to run.
# Available: api, doc (pymupdf.Document), page (current pymupdf.Page), pymupdf
# Document changes are undoable with Ctrl+Z.

print("Pages:", doc.page_count)
print(page.get_text()[:300])

# Example: highlight every 'the' on this page
# for r in page.search_for("the"):
#     page.add_highlight_annot(r)
"""


class ConsoleDock(QDockWidget):
    def __init__(self, api, parent=None):
        super().__init__("Python console", parent)
        self.setObjectName("ConsoleDock")
        self.api = api
        self.ns: dict = {"pymupdf": pymupdf, "fitz": pymupdf}

        from .osutil import mono_font
        mono = mono_font(10)
        self.editor = QPlainTextEdit(EXAMPLE)
        self.editor.setFont(mono)
        self.editor.setTabStopDistance(32)
        self.output = QPlainTextEdit()
        self.output.setFont(mono)
        self.output.setReadOnly(True)
        self.output.setPlaceholderText("Output appears here")

        run = QPushButton("Run  (Ctrl+Enter)")
        run.clicked.connect(self.run)
        clear = QPushButton("Clear output")
        clear.clicked.connect(self.output.clear)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Script"))
        bar.addStretch()
        bar.addWidget(clear)
        bar.addWidget(run)

        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.editor)
        split.addWidget(self.output)
        split.setSizes([260, 140])

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addLayout(bar)
        lay.addWidget(split)
        self.setWidget(body)

        QShortcut(QKeySequence("Ctrl+Return"), self.editor, self.run)

    def write(self, text: str) -> None:
        self.output.moveCursor(self.output.textCursor().MoveOperation.End)
        self.output.insertPlainText(text)
        self.output.ensureCursorVisible()

    def run(self) -> None:
        code = self.editor.textCursor().selectedText().replace(" ", "\n") or self.editor.toPlainText()
        self.ns.update(api=self.api, doc=self.api.doc, page=self.api.page)
        buf = io.StringIO()
        with self.api.pdf.transaction():
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                try:
                    exec(compile(code, "<console>", "exec"), self.ns)
                except Exception:
                    traceback.print_exc()
        self.write(buf.getvalue() or "(done)\n")
