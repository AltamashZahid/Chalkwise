"""Study windows: case brief (options, progress, viewer), legal glossary, notes export."""
from __future__ import annotations

import html
import os

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QProgressDialog,
                               QPushButton, QSpinBox, QSplitter, QTextBrowser, QVBoxLayout)

from . import brief as B
from . import glossary, notes


def _need_doc(main) -> bool:
    if not main.pdf.is_open:
        QMessageBox.information(main, "Study", "Open a PDF first.")
        return False
    return True


def _stem(main) -> str:
    return os.path.splitext(os.path.basename(main.pdf.path or "Document"))[0]


def _start_dir(main) -> str:
    return os.path.dirname(main.pdf.path) if main.pdf.path else os.path.expanduser("~")


# ================================================================== case brief
class BriefOptions(QDialog):
    """Page range + what it will cost, before anything is sent."""

    def __init__(self, main, model: str):
        super().__init__(main)
        self.main, self.model = main, model
        doc = main.pdf.doc
        self.setWindowTitle("Case brief with AI")
        n = doc.page_count
        self.first = QSpinBox(minimum=1, maximum=n, value=1)
        self.last = QSpinBox(minimum=1, maximum=n, value=n)
        self.first.valueChanged.connect(self._update)
        self.last.valueChanged.connect(self._update)
        rng = QHBoxLayout()
        rng.addWidget(self.first)
        rng.addWidget(QLabel("to"))
        rng.addWidget(self.last)
        rng.addStretch()
        self.info = QLabel(wordWrap=True)
        intro = QLabel("Claude reads the judgment and writes a brief: facts, issues, rules, holding, reasoning, "
                       "dissent and obiter, and key quotes. Every point links to its page and paragraph.",
                       wordWrap=True)
        form = QFormLayout()
        form.addRow("Pages", rng)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.go = self.buttons.addButton("Make the brief", QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        lay.addLayout(form)
        lay.addWidget(self.info)
        lay.addWidget(self.buttons)
        self.setMinimumWidth(460)
        self._update()

    def range(self) -> tuple[int, int]:
        a, b = self.first.value() - 1, self.last.value() - 1
        return min(a, b), max(a, b)

    def _update(self):
        from ..lesson.ai import MODELS
        a, b = self.range()
        chars = B.text_amount(self.main.pdf.doc, a, b)
        tokens, cost = B.estimate(chars, self.model)
        model = dict(MODELS).get(self.model, self.model).split(" — ")[0]
        if chars < 200:
            self.info.setText("<b>These pages have no text layer</b> (it looks like a scan, i.e. pictures of "
                              "pages), so the AI can't read them. Run <b>Study &rarr; Make scanned pages "
                              "searchable</b> (Ctrl+Shift+O) first; it's free and works offline.")
            self.go.setEnabled(False)
        elif tokens > B.MAX_INPUT_TOKENS:
            self.info.setText(f"That's about {tokens:,} tokens, more than the AI can read at once. "
                              "Choose a smaller page range.")
            self.go.setEnabled(False)
        else:
            self.info.setText(f"About {chars // 6:,} words. Estimated cost with {model}: <b>${cost:.2f}</b> "
                              f"(your own API key). Usually takes one to three minutes.")
            self.go.setEnabled(True)


class BriefView(QDialog):
    def __init__(self, main, brief: dict, cost: float | None = None, stored: bool = False):
        super().__init__(main)
        self.main, self.brief = main, brief
        self.setWindowTitle(f"Case brief · {brief.get('case_name') or main.pdf.title}")
        self.resize(760, 820)
        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        self.view.anchorClicked.connect(self._link)
        self.view.document().setDefaultStyleSheet("a { color: #2563eb; text-decoration: none; }")
        self.view.setHtml(B.to_html(brief, B.page_index(main.pdf.doc)))
        note = QLabel()
        if cost is not None:
            note.setText(f"Cost: ${cost:.2f}. Click a page reference to jump to it.")
        else:
            note.setText("Saved in this PDF. Click a page reference to jump to it.")
        note.setStyleSheet("color:#6b7280")

        b_copy = QPushButton("Copy as text")
        b_copy.clicked.connect(self._copy)
        b_md = QPushButton("Save as Markdown…")
        b_md.clicked.connect(self._save_md)
        b_pdf = QPushButton("Save as PDF…")
        b_pdf.clicked.connect(self._save_pdf)
        self.b_keep = QPushButton("Keep it in this PDF")
        self.b_keep.setToolTip("Attach the brief to the PDF, so it opens again with Study → Case brief")
        self.b_keep.clicked.connect(self._keep)
        self.b_keep.setEnabled(not stored)
        b_new = QPushButton("Make a new one…")
        b_new.clicked.connect(self._again)
        b_close = QPushButton("Close")
        b_close.clicked.connect(self.close)
        row = QHBoxLayout()
        for b in (b_copy, b_md, b_pdf, self.b_keep):
            row.addWidget(b)
        row.addStretch()
        row.addWidget(b_new)
        row.addWidget(b_close)
        lay = QVBoxLayout(self)
        lay.addWidget(self.view, 1)
        lay.addWidget(note)
        lay.addLayout(row)

    def _link(self, url: QUrl):
        s = url.toString()
        if s.startswith("page:"):
            self.main.view.goto_page(int(s[5:]), True)
        else:
            QDesktopServices.openUrl(url)

    def _copy(self):
        QGuiApplication.clipboard().setText(B.to_markdown(self.brief))
        self.main.view.toast.show_message("Brief copied")

    def _save_md(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save brief", os.path.join(
            _start_dir(self.main), f"{_stem(self.main)} - brief.md"), "Markdown (*.md);;Text (*.txt)")
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(B.to_markdown(self.brief))
            self.main.view.toast.show_message("Brief saved")

    def _save_pdf(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save brief", os.path.join(
            _start_dir(self.main), f"{_stem(self.main)} - brief.pdf"), "PDF (*.pdf)")
        if path:
            try:
                B.save_pdf(self.brief, path)
            except Exception as e:
                QMessageBox.critical(self, "Save brief", str(e))
                return
            self.main.view.toast.show_message("Brief saved")

    def _keep(self):
        B.store(self.main.pdf, self.brief)
        self.b_keep.setEnabled(False)
        if hasattr(self.main, "_update_ui"):
            self.main._update_ui()
        self.main.view.toast.show_message("Brief attached. Save the PDF (Ctrl+S) to keep it", 2600)

    def _again(self):
        self.close()
        make_brief(self.main, force_new=True)


def case_brief(main):
    """Study → Case brief: show the saved one, or make one."""
    if not _need_doc(main):
        return
    stored = B.saved(main.pdf.doc)
    if stored:
        BriefView(main, stored, stored=True).show()
    else:
        make_brief(main)


def make_brief(main, force_new: bool = False):
    from ..lesson.dialog import AISettingsDialog, model_setting
    if not _need_doc(main):
        return
    model = model_setting(main)
    opts = BriefOptions(main, model)
    if opts.exec() != QDialog.DialogCode.Accepted:
        return
    a, b = opts.range()
    text = B.document_text(main.pdf.doc, a, b)
    prog = QProgressDialog("Sending the judgment to Claude…", "Cancel", 0, 0, main)
    prog.setWindowTitle("Case brief")
    prog.setWindowModality(Qt.WindowModality.WindowModal)
    prog.setMinimumDuration(0)
    prog.setMinimumWidth(380)
    thread, worker = B.start(text, model, main)
    main._brief_job = (thread, worker)        # keep references alive
    prog.canceled.connect(worker.cancel)
    worker.status.connect(prog.setLabelText)

    def done(brief, cost):
        prog.reset()
        main._brief_job = None
        BriefView(main, brief, cost).show()

    def failed(msg, needs_key):
        prog.reset()
        main._brief_job = None
        if msg == "Cancelled.":
            return
        if needs_key:
            if QMessageBox.question(main, "Case brief", msg + "\n\nOpen AI settings now?") == \
                    QMessageBox.StandardButton.Yes:
                if AISettingsDialog(main).exec():
                    make_brief(main)
            return
        QMessageBox.warning(main, "Case brief", msg)

    worker.finished.connect(done)
    worker.failed.connect(failed)
    prog.show()


# ================================================================== glossary
class GlossaryDialog(QDialog):
    def __init__(self, main, query: str = ""):
        super().__init__(main)
        self.setWindowTitle("Legal glossary")
        self.resize(720, 480)
        self.search = QLineEdit(placeholderText="Search terms or meanings, e.g. ratio, consent, contract")
        self.search.textChanged.connect(self._fill)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(self._show)
        self.body = QTextBrowser()
        split = QSplitter()
        split.addWidget(self.list)
        split.addWidget(self.body)
        split.setSizes([240, 480])
        count = QLabel(f"{len(glossary.terms())} terms, works offline. Select a term in a PDF and press "
                       "Meaning (Ctrl+D) to look it up there.")
        count.setStyleSheet("color:#6b7280")
        lay = QVBoxLayout(self)
        lay.addWidget(self.search)
        lay.addWidget(split, 1)
        lay.addWidget(count)
        self.search.setText(query)
        self._fill()

    def _fill(self):
        self.list.clear()
        for term, entry in glossary.search(self.search.text()):
            it = QListWidgetItem(term)
            it.setData(Qt.ItemDataRole.UserRole, entry)
            self.list.addItem(it)
        if self.list.count():
            self.list.setCurrentRow(0)
        else:
            self.body.setHtml("<p style='color:#6b7280'>No matching term.</p>")

    def _show(self, item):
        if item is None:
            return
        self.body.setHtml(entry_html(item.text(), item.data(Qt.ItemDataRole.UserRole)))


def entry_html(term: str, entry: dict) -> str:
    lang = f" <span style='color:#6b7280; font-size:13px'>({entry['lang']})</span>" if entry.get("lang") else ""
    see = (f"<p style='color:#6b7280'>Short for <i>{html.escape(entry['see'])}</i>.</p>"
           if entry.get("see") else "")
    return (f"<h2 style='color:#1d3f8f; margin-bottom:4px'>{html.escape(term)}{lang}</h2>{see}"
            f"<p style='font-size:14px'>{html.escape(entry['def'])}</p>")


# ================================================================== notes
def export_notes_pdf(main):
    if not _need_doc(main):
        return
    if not notes.collect(main.pdf.doc):
        QMessageBox.information(main, "Export notes", "There are no highlights or notes in this PDF yet.\n\n"
                                "Tip: select text and use Label (or Alt+1 to Alt+7) to highlight it as Facts, "
                                "Issue, Rule, Holding and so on.")
        return
    path, _ = QFileDialog.getSaveFileName(main, "Export notes", os.path.join(
        _start_dir(main), f"{_stem(main)} - notes.pdf"), "PDF (*.pdf)")
    if not path:
        return
    try:
        n = notes.save_pdf(main.pdf.doc, main.pdf.path, path)
    except Exception as e:
        QMessageBox.critical(main, "Export notes", str(e))
        return
    main.view.toast.show_message(f"Exported {n} notes", 2000)
    if QMessageBox.question(main, "Export notes", f"Saved {n} notes to\n{path}\n\nOpen it now?") == \
            QMessageBox.StandardButton.Yes:
        from ..osutil import open_path
        open_path(path)


def copy_notes(main):
    if not _need_doc(main):
        return
    QGuiApplication.clipboard().setText(notes.to_markdown(main.pdf.doc, main.pdf.path))
    main.view.toast.show_message("Notes copied as text (Markdown)", 1800)


# ================================================================== OCR
def make_searchable(main):
    """Recognise the text of scanned pages (offline) and add it as an invisible layer."""
    from . import ocr
    if not _need_doc(main):
        return
    pdf = main.pdf
    pages = ocr.scanned_pages(pdf.doc)
    if not pages:
        QMessageBox.information(main, "Make scanned pages searchable",
                                "Every page of this PDF already has text you can select and search. "
                                "Nothing to do.")
        return
    if not ocr.tessdata_dir():
        QMessageBox.warning(main, "Make scanned pages searchable",
                            "The text-recognition data (eng.traineddata) is missing from this copy of the app. "
                            "Reinstall it, or on Linux install it with:  sudo apt install tesseract-ocr-eng")
        return
    secs = max(1, round(len(pages) * 2.5))
    est = f"about {secs} seconds" if secs < 90 else f"about {round(secs / 60)} minutes"
    prog = QProgressDialog(f"Reading {len(pages)} scanned page(s), {est}…", "Stop", 0, len(pages), main)
    prog.setWindowTitle("Make scanned pages searchable")
    prog.setWindowModality(Qt.WindowModality.WindowModal)
    prog.setMinimumDuration(0)
    prog.setValue(0)
    pdf.snapshot()                       # one undo step for the whole run
    state = {"done": 0, "words": 0}
    try:
        worker = ocr.start(pdf, pages, main)
    except Exception as e:
        prog.close()
        pdf.undo()
        QMessageBox.warning(main, "Make scanned pages searchable", str(e))
        return
    main._ocr_job = worker                # keep it alive

    def page_done(i, words):
        if pdf.doc is None or i >= pdf.doc.page_count:
            return
        state["words"] += ocr.add_text_layer(pdf.doc[i], words)
        state["done"] += 1
        pdf._touch([i])
        if abs(i - main.view.current_page) <= 1:          # a ripple on the pages in view
            main.view.effect(i, pdf.doc[i].rect, "pulse", ms=900)

    def progress(k, n):
        prog.setLabelText(f"Reading page {k} of {n}…")
        prog.setValue(k)

    def finished():
        prog.close()
        main._ocr_job = None
        if state["done"]:
            main.view.toast.show_message(
                f"{state['done']} page(s) are now searchable ({state['words']:,} words). "
                "Save to keep it.", 3600)
            main._update_ui()
        else:
            pdf.undo()

    def failed(msg):
        prog.close()
        main._ocr_job = None
        QMessageBox.warning(main, "Make scanned pages searchable", f"Text recognition stopped:\n\n{msg}")
        if not state["done"]:
            pdf.undo()

    worker.page_done.connect(page_done)
    worker.progress.connect(progress)
    worker.finished.connect(finished)
    worker.failed.connect(failed)
    prog.canceled.connect(worker.cancel)


# ================================================================== citation style + case details
class CaseDetails(QDialog):
    """The case name and citation used by Cite, notes and flashcards (kept inside the PDF)."""

    def __init__(self, main):
        super().__init__(main)
        from .cite import case_info
        self.main = main
        info = case_info(main.pdf.doc, main.pdf.path)
        self.setWindowTitle("Case name and citation")
        self.name = QLineEdit(info["name"])
        self.cit = QLineEdit(info["citation"], placeholderText="e.g. [2017] UKSC 5   or   (1973) 4 SCC 225")
        src = {"you": "you typed earlier", "brief": "the AI brief", "page": "the first page of the PDF"}[info["from"]]
        note = QLabel(f"Filled in from {src}. Fix anything that's wrong; it's saved inside this PDF.",
                      wordWrap=True)
        note.setStyleSheet("color:#6b7280")
        form = QFormLayout()
        form.addRow("Case name", self.name)
        form.addRow("Citation", self.cit)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(note)
        lay.addWidget(bb)
        self.setMinimumWidth(480)

    def _save(self):
        from .cite import store_case
        name = " ".join(self.name.text().split())
        if not name:
            self.name.setFocus()
            return
        store_case(self.main.pdf, name, " ".join(self.cit.text().split()))
        self.main._update_ui()
        self.accept()


def case_details(main):
    if _need_doc(main):
        CaseDetails(main).exec()


# ================================================================== flashcards
def make_flashcards(main, quiet: bool = False) -> bool:
    from . import flashcards as F
    if not _need_doc(main):
        return False
    deck = F.load()
    total, new, removed = F.sync(deck, main.pdf.doc, main.pdf.path)
    F.save(deck)
    if quiet:
        return total > 0
    if not total:
        QMessageBox.information(
            main, "Flashcards",
            "Flashcards are made from case-label highlights. Select a passage and press Alt+1 to Alt+7 "
            "(Facts, Issue, Rule, Holding, Reasoning, Dissent / obiter, Key quote), then try again.")
        return False
    extra = f", {removed} removed" if removed else ""
    main.view.toast.show_message(f"{total} flashcard(s) for this case ({new} new{extra})", 2400)
    return True


def review_flashcards(main):
    from . import flashcards as F
    from .flashcard_view import ReviewDialog
    if main.pdf.is_open:
        make_flashcards(main, quiet=True)
    deck = F.load()
    if not deck["cards"]:
        QMessageBox.information(
            main, "Flashcards",
            "You have no flashcards yet. Highlight passages with the case labels (Alt+1 to Alt+7) and they "
            "become flashcards: one per label for each case, plus a fill-in-the-gap card for every key quote.")
        return
    current = None
    if main.pdf.is_open:
        from .cite import case_info
        current = case_info(main.pdf.doc, main.pdf.path)["name"]
    ReviewDialog(main, deck, current).exec()


def export_anki(main):
    from . import flashcards as F
    if main.pdf.is_open:
        make_flashcards(main, quiet=True)
    deck = F.load()
    if not deck["cards"]:
        QMessageBox.information(main, "Flashcards", "There are no flashcards to export yet.")
        return
    out, _ = QFileDialog.getSaveFileName(main, "Export flashcards for Anki",
                                         os.path.join(_start_dir(main), "Chalkwise flashcards.txt"),
                                         "Anki import file (*.txt)")
    if not out:
        return
    with open(out, "w", encoding="utf-8") as f:
        f.write(F.to_anki(deck))
    main.view.toast.show_message(f"Exported {len(deck['cards'])} cards. In Anki: File → Import", 3000)
