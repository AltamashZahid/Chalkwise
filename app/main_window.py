"""Main application window: menus, toolbars, docks and file handling."""
from __future__ import annotations

import os
import traceback

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QImage, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (
    QColorDialog, QComboBox, QDockWidget, QFileDialog, QInputDialog, QLabel, QLineEdit,
    QMainWindow, QMessageBox, QSpinBox, QStyle, QToolBar,
)

from .osutil import open_path
from .animations import Anim
from . import transcribe
from .audio import Narrator, VoicePlayer
from .popups import VoiceBar
from .console import ConsoleDock
from .document import PasswordRequired, PdfDocument
from .plugins import PluginAPI, PluginManager
from .replay import ReplayDialog, ReplayRenderer
from .sidebar import Sidebar
from .viewer import PdfView, Tool, to_qcolor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN_DIR = os.path.join(ROOT, "plugins")
SAMPLE_LESSON = os.path.join(ROOT, "samples", "Elastic collision - lesson.pdf")
ICON = os.path.join(ROOT, "app", "resources", "icon.png")

READ_TOOLS = [  # (tool, label, shortcut, status-bar hint)
    (Tool.SELECT, "↖ Select", "V", "Drag to select text · double-click a word · Alt+drag = box · drag shapes/images to move · Del deletes"),
    (Tool.BOX, "Box", "B", "Drag a box around text to select it — then Copy, Highlight or look up its Meaning"),
    (Tool.HAND, "Hand", "H", "Drag to scroll the page"),
    (Tool.HIGHLIGHT, "Highlight", "Y", "Drag over text to highlight it"),
    (Tool.UNDERLINE, "U̲ Underline", "U", "Drag over text to underline it"),
    (Tool.STRIKEOUT, "S̶ Strike", "K", "Drag over text to strike it out"),
    (Tool.NOTE, "Note", "N", "Click to place a sticky note"),
    (Tool.TEXTBOX, "𝐓 Text box", "T", "Drag a box (or click) to add a text box"),
    (Tool.EDIT, "Edit text", "E", "Click existing text to replace it, or click empty space to insert text"),
]
PAINT_TOOLS = [
    (Tool.PEN, "Pen", "P", "Draw freehand · Size sets thickness"),
    (Tool.MARKER, "Marker", "M", "Translucent highlighter marker"),
    (Tool.LINE, "╱ Line", "L", "Drag to draw a line · Shift snaps to 45°"),
    (Tool.ARROW, "Arrow", "A", "Drag to draw an arrow · Shift snaps to 45°"),
    (Tool.RECT, "Rectangle", "R", "Drag to draw a rectangle · Shift = square · toggle Fill"),
    (Tool.ELLIPSE, "Ellipse", "O", "Drag to draw an ellipse · Shift = circle · toggle Fill"),
    (Tool.ERASER, "Eraser", "X", "Click or drag over annotations, drawings and images to erase them"),
    (Tool.IMAGE, "Image", "I", "Drag a box (or click) to place an image from a file · Ctrl+V pastes an image"),
]
TOOLS = READ_TOOLS + PAINT_TOOLS
PALETTE = ["#ffd633", "#ff8a3d", "#ff4d4d", "#e64ce6", "#4d8cff", "#26c6da", "#43c45a", "#222222"]
ZOOM_PRESETS = ["Fit width", "Fit page", "50%", "75%", "100%", "125%", "150%", "200%", "300%", "400%"]


def swatch(color: QColor, size: int = 16) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QColor(0, 0, 0, 90))
    p.setBrush(color)
    p.drawRoundedRect(1, 1, size - 2, size - 2, 4, 4)
    p.end()
    return QIcon(pm)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.resize(1320, 880)
        self.setAcceptDrops(True)
        self.settings = QSettings("PdfReader", "PdfReader")
        Anim.enabled = self.settings.value("animations", True, type=bool)

        self.pdf = PdfDocument(self)
        self.pdf.embed_replay = self.settings.value("embedReplay", True, type=bool)
        self.view = PdfView(self.pdf)
        self.narrator = Narrator(self)
        self.voice = VoicePlayer(self)            # "hear what I said here"
        self.voice_bar = VoiceBar(self.view)
        self.transcriber = transcribe.Transcriber(self)
        self._narr_t0 = 0.0
        self._level = 0.0
        self._pre_present = None
        self.setCentralWidget(self.view)

        self.api = PluginAPI(self)
        self.plugins = PluginManager(PLUGIN_DIR)

        self.sidebar = Sidebar(self.pdf)
        self.sidebar_dock = QDockWidget("Navigator", self)
        self.sidebar_dock.setObjectName("SidebarDock")
        self.sidebar_dock.setWidget(self.sidebar)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.sidebar_dock)

        self.console = ConsoleDock(self.api, self)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.console)
        self.console.hide()

        self._build_actions()
        self._build_menus()
        self._build_toolbars()
        self._build_statusbar()
        self._connect()
        self.reload_plugins(show_errors=False)
        # keep every shortcut working even when menus/toolbars are hidden (presentation mode)
        self.addActions([a for a in self.findChildren(QAction) if not a.shortcut().isEmpty()])

        state = self.settings.value("windowState2")
        if state is not None:
            self.restoreState(state)
        self.console.hide()
        self.find_bar.hide()
        self._update_ui()

    # ================================================================ setup
    def _act(self, text, slot=None, shortcut=None, checkable=False, icon=None, tip=None) -> QAction:
        a = QAction(text, self)
        if icon is not None:
            a.setIcon(self.style().standardIcon(icon))
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        if checkable:
            a.setCheckable(True)
        if tip:
            a.setToolTip(tip)
            a.setStatusTip(tip)
        if slot:
            a.triggered.connect(slot)
        return a

    def _build_actions(self):
        SP = QStyle.StandardPixmap
        v = self.view
        self.a_new = self._act("&New blank canvas", self.new_canvas, QKeySequence.StandardKey.New)
        self.a_open = self._act("&Open…", self.open_dialog, QKeySequence.StandardKey.Open, icon=SP.SP_DialogOpenButton)
        self.a_save = self._act("&Save", self.save, QKeySequence.StandardKey.Save, icon=SP.SP_DialogSaveButton)
        self.a_save_as = self._act("Save &As…", self.save_as, "Ctrl+Shift+S")
        self.a_close = self._act("&Close", self.close_document, "Ctrl+W")
        self.a_export = self._act("Export page as image…", self.export_page_image)
        self.a_quit = self._act("E&xit", self.close, "Ctrl+Q")

        self.a_undo = self._act("&Undo", self.undo, QKeySequence.StandardKey.Undo, icon=SP.SP_ArrowBack)
        self.a_redo = self._act("&Redo", self.redo, "Ctrl+Y", icon=SP.SP_ArrowForward)
        self.a_copy = self._act("&Copy", v.copy_selection, QKeySequence.StandardKey.Copy)
        self.a_paste = self._act("&Paste image", self.paste, QKeySequence.StandardKey.Paste)
        self.a_select_all = self._act("Select all text on page", v.select_all_on_page, QKeySequence.StandardKey.SelectAll)
        self.a_delete = self._act("Delete selected object", v.delete_selected_annot, QKeySequence.StandardKey.Delete)
        self.a_meaning = self._act("Look up &meaning", v.lookup_meaning, "Ctrl+D")
        self.a_find = self._act("&Find…", self.show_find, QKeySequence.StandardKey.Find)

        # study (law students first)
        from .study import dialogs as SD
        from .study.labels import LABELS
        self.a_brief = self._act("Case brief with AI…", lambda: SD.case_brief(self), "Ctrl+Shift+B",
                                 tip="Claude reads the judgment and writes a brief linked to pages and paragraphs")
        self.a_cite = self._act("Copy with citation", lambda: v.copy_with_citation(), "Ctrl+Shift+C",
                                tip="Copy the selected quote with its page and paragraph number")
        self.a_cite_only = self._act("Copy citation only (for a footnote)", lambda: v.copy_citation_only(),
                                     "Ctrl+Alt+C", tip="Just the reference, in your citation style")
        self.a_case = self._act("Case name and citation…", lambda: SD.case_details(self),
                                tip="Check or correct the case name and citation that Cite uses")
        from .study.cite import STYLES, STYLE_HINTS
        self.cite_group = QActionGroup(self)
        cur_style = self.settings.value("citeStyle", "Simple")
        self.style_actions = []
        for name in STYLES:
            a = QAction(name, self, checkable=True, checked=(name == cur_style))
            a.setToolTip(STYLE_HINTS[name])
            a.triggered.connect(lambda _=False, n=name: self._set_cite_style(n))
            self.cite_group.addAction(a)
            self.style_actions.append(a)
        self.a_ocr = self._act("Make scanned pages searchable (OCR)…", lambda: SD.make_searchable(self),
                               "Ctrl+Shift+O", tip="Recognise the text of scanned pages, offline, so you "
                                                   "can select, search, highlight and cite it")
        self.a_cards_make = self._act("Make flashcards from this PDF", lambda: SD.make_flashcards(self),
                                      tip="One card per case label, plus fill-in-the-gap cards for key quotes")
        self.a_cards_review = self._act("Review flashcards…", lambda: SD.review_flashcards(self), "Ctrl+Shift+K",
                                        tip="Spaced repetition: cards you know well come back less often")
        self.a_cards_anki = self._act("Export flashcards for Anki…", lambda: SD.export_anki(self))
        self.a_notes_pdf = self._act("Export my notes as PDF…", lambda: SD.export_notes_pdf(self),
                                     tip="All highlights and notes, grouped by label, with page numbers")
        self.a_notes_copy = self._act("Copy my notes as text", lambda: SD.copy_notes(self))
        self.a_glossary = self._act("Legal glossary…", lambda: SD.GlossaryDialog(self).show(), "Ctrl+Shift+G",
                                    tip="Latin and legal terms in plain English (offline)")
        self.label_actions = []
        for k, (name, hexcol, hint) in enumerate(LABELS, 1):
            a = self._act(name, lambda _=False, n=name: v.label_selection(n), f"Alt+{k}", tip=hint)
            sw = QPixmap(12, 12)
            sw.fill(QColor(hexcol))
            a.setIcon(QIcon(sw))
            self.label_actions.append(a)

        self.a_replay = self._act("Replay my work", self.open_replay, "F5",
                                  tip="Watch everything you drew and annotated play back as an animation")
        self.a_rec_pause = self._act("Pause recording", self.toggle_recording, checkable=True)
        self.a_rec_reset = self._act("Start a new recording from here", self.reset_recording)
        self.a_lesson_new = self._act("New lesson with AI…", self.new_lesson, "Ctrl+Shift+L",
                                      tip="Describe a topic; the app builds the AI prompt, then plays the animated lesson")
        self.a_lesson_open = self._act("Open lesson file…", self.open_lesson_file)
        self.a_lesson_play = self._act("Play the lesson in this PDF", self.play_pdf_lesson, "F7")
        self.a_narrate = self._act("Narrate", self.toggle_narration, "F6", checkable=True,
                                   tip="Record your voice while you draw — the replay and exported video will include it (F6)")
        self.a_embed = self._act("Save the replay inside the PDF", self.toggle_embed, checkable=True,
                                 tip="When you save, the recording (and narration) is stored in the PDF so you can replay it later")
        self.a_embed.setChecked(self.pdf.embed_replay)
        self.a_transcribe = self._act("Transcribe narration", self.transcribe_all,
                                      tip="Turn your narration into searchable text and captions (offline)")
        self.a_auto_tr = self._act("Transcribe automatically", self.toggle_auto_transcribe, checkable=True,
                                   tip="Transcribe each narration clip as soon as you stop talking")
        self.a_auto_tr.setChecked(self.settings.value("autoTranscribe", True, type=bool))
        self.a_voice_marks = self._act("Show speaker badges on drawings with narration", self.toggle_voice_marks, checkable=True,
                                       tip="Click the badge to hear what you said when you drew it")
        self.a_voice_marks.setChecked(True)
        self.a_read = self._act("Read aloud", lambda: self.view.read_aloud(), "Ctrl+Shift+Space",
                                tip="Read the selected text (or the whole page) aloud, highlighting each word")
        self.a_present = self._act("Presentation mode", self.toggle_presentation, "F11", checkable=True,
                                   tip="Full screen, one page at a time, with a laser pointer (F11)")

        self.a_insert_image = self._act("&Image from file…", lambda: v.insert_image_dialog(v.current_page), "Ctrl+Shift+I")

        self.a_zoom_in = self._act("Zoom &in", lambda: v.zoom_by(1.25), QKeySequence.StandardKey.ZoomIn)
        self.a_zoom_out = self._act("Zoom &out", lambda: v.zoom_by(1 / 1.25), QKeySequence.StandardKey.ZoomOut)
        self.a_zoom_100 = self._act("Actual size", lambda: v.zoom_to(1.0), "Ctrl+0")
        self.a_fit_width = self._act("Fit &width", lambda: v.fit_width(), "Ctrl+1")
        self.a_fit_page = self._act("Fit &page", v.fit_page, "Ctrl+2")
        self.a_night = self._act("&Night mode", v.set_night_mode, "Ctrl+M", checkable=True)
        self.a_anim = self._act("&Animations", self.toggle_animations, checkable=True)
        self.a_anim.setChecked(Anim.enabled)
        self.a_sidebar = self.sidebar_dock.toggleViewAction()
        self.a_sidebar.setShortcut("F4")
        self.a_console = self.console.toggleViewAction()
        self.a_console.setShortcut("F12")

        self.a_first = self._act("First page", lambda: v.goto_page(0, True), "Home")
        self.a_prev = self._act("Previous page", lambda: v.goto_page(v.current_page - 1, True), "Ctrl+PgUp", icon=SP.SP_ArrowUp)
        self.a_next = self._act("Next page", lambda: v.goto_page(v.current_page + 1, True), "Ctrl+PgDown", icon=SP.SP_ArrowDown)
        self.a_last = self._act("Last page", lambda: v.goto_page(self.pdf.page_count - 1, True), "End")
        self.a_rot_r = self._act("Rotate page clockwise", lambda: self.pdf.rotate_page(v.current_page, 90), "Ctrl+R")
        self.a_rot_l = self._act("Rotate page counter-clockwise", lambda: self.pdf.rotate_page(v.current_page, -90), "Ctrl+Shift+R")
        self.a_insert_page = self._act("Insert blank page after", lambda: self.pdf.insert_blank_page(v.current_page))
        self.a_delete_page = self._act("Delete page", self.delete_page)

        self.tool_group = QActionGroup(self)
        self.tool_actions: dict[str, QAction] = {}
        for tool, label, key, hint in TOOLS:
            a = self._act(label, checkable=True, shortcut=key, tip=f"{label} ({key}) — {hint}")
            a.triggered.connect(lambda _=False, t=tool: self.set_tool(t))
            self.tool_group.addAction(a)
            self.tool_actions[tool] = a
        self.tool_actions[Tool.SELECT].setChecked(True)

        self.a_color = self._act("Colour…", self.pick_color, tip="Pick any colour")
        self.a_fill = self._act("Fill", lambda on: setattr(v, "fill_shapes", on), checkable=True,
                                tip="Fill rectangles and ellipses")
        self._refresh_color_icon()

        self.doc_actions = [
            self.a_save, self.a_save_as, self.a_close, self.a_export, self.a_find, self.a_select_all,
            self.a_zoom_in, self.a_zoom_out, self.a_zoom_100, self.a_fit_width, self.a_fit_page,
            self.a_first, self.a_prev, self.a_next, self.a_last, self.a_rot_r, self.a_rot_l,
            self.a_insert_page, self.a_delete_page, self.a_insert_image, self.a_paste, self.a_meaning,
            self.a_replay, self.a_rec_pause, self.a_rec_reset, self.a_narrate, self.a_read, self.a_present,
        ]

    def _build_menus(self):
        mb = self.menuBar()
        m = mb.addMenu("&File")
        m.addActions([self.a_new, self.a_open, self.a_save, self.a_save_as])
        self.recent_menu = m.addMenu("Open &recent")
        m.addSeparator()
        m.addActions([self.a_export, self.a_close])
        m.addSeparator()
        m.addAction(self.a_quit)

        m = mb.addMenu("&Edit")
        m.addActions([self.a_undo, self.a_redo])
        m.addSeparator()
        m.addActions([self.a_copy, self.a_paste, self.a_select_all, self.a_delete])
        m.addSeparator()
        m.addActions([self.a_meaning, self.a_read, self.a_find])

        m = mb.addMenu("&Insert")
        m.addAction(self.a_insert_image)
        m.addAction(self.a_paste)
        m.addAction(self.a_insert_page)

        m = mb.addMenu("&View")
        m.addActions([self.a_zoom_in, self.a_zoom_out, self.a_zoom_100, self.a_fit_width, self.a_fit_page])
        m.addSeparator()
        m.addActions([self.a_night, self.a_anim, self.a_sidebar, self.a_console])
        m.addSeparator()
        m.addAction(self.a_present)

        m = mb.addMenu("&Page")
        m.addActions([self.a_first, self.a_prev, self.a_next, self.a_last])
        m.addSeparator()
        m.addActions([self.a_rot_r, self.a_rot_l, self.a_insert_page, self.a_delete_page])

        m = mb.addMenu("&Tools")
        for tool, *_ in READ_TOOLS:
            m.addAction(self.tool_actions[tool])
        m.addSeparator()
        for tool, *_ in PAINT_TOOLS:
            m.addAction(self.tool_actions[tool])
        m.addSeparator()
        m.addActions([self.a_color, self.a_fill])

        m = mb.addMenu("&Replay")
        m.addActions([self.a_replay, self.a_narrate])
        m.addSeparator()
        m.addActions([self.a_rec_pause, self.a_rec_reset])
        m.addSeparator()
        m.addActions([self.a_transcribe, self.a_auto_tr, self.a_voice_marks])
        m.addSeparator()
        m.addAction(self.a_embed)

        m = mb.addMenu("&Lesson")
        m.addActions([self.a_lesson_new, self.a_lesson_open])
        m.addSeparator()
        m.addAction(self.a_lesson_play)
        m.addSeparator()
        m.addAction("AI settings (key, model, voice)…", self.lesson_settings)

        m = mb.addMenu("&Study")
        m.addAction(self.a_brief)
        m.addSeparator()
        lm = m.addMenu("Highlight as")
        lm.addActions(self.label_actions)
        lm.setToolTipsVisible(True)
        m.addAction(self.a_cite)
        m.addAction(self.a_cite_only)
        sm = m.addMenu("Citation style")
        sm.addActions(self.style_actions)
        sm.setToolTipsVisible(True)
        sm.addSeparator()
        sm.addAction(self.a_case)
        m.addSeparator()
        fm = m.addMenu("Flashcards")
        fm.addActions([self.a_cards_review, self.a_cards_make, self.a_cards_anki])
        fm.setToolTipsVisible(True)
        m.addActions([self.a_notes_pdf, self.a_notes_copy])
        m.addSeparator()
        m.addAction(self.a_ocr)
        m.addAction(self.a_glossary)
        m.setToolTipsVisible(True)

        self.plugin_menu = mb.addMenu("Pl&ugins")

        m = mb.addMenu("&Help")
        m.addAction("Welcome tour", lambda: self.show_welcome(force=True))
        m.addAction("Watch the sample lesson", self.open_sample_lesson)
        m.addAction("Try the Study tools on a sample judgment", self.open_sample_judgment)
        m.addSeparator()
        m.addAction("Keyboard shortcuts", self.show_shortcuts)
        m.addAction("About", lambda: QMessageBox.about(
            self, "About PDF Reader",
            "<b>PDF Reader</b><br>Read, annotate and paint on PDFs.<br>Built with PySide6 + PyMuPDF.<br>"
            f"Plugins folder:<br><code>{PLUGIN_DIR}</code>"))

    def _toolbar(self, name: str) -> QToolBar:
        tb = QToolBar(name)
        tb.setObjectName(name.replace(" ", "") + "Toolbar")
        tb.setMovable(False)
        self.addToolBar(tb)
        return tb

    def _build_toolbars(self):
        tb = self._toolbar("Main")
        tb.addActions([self.a_open, self.a_save])
        tb.addSeparator()
        tb.addActions([self.a_undo, self.a_redo])
        tb.addSeparator()
        tb.addAction(self.a_prev)
        self.page_spin = QSpinBox()
        self.page_spin.setMinimum(1)
        self.page_spin.setKeyboardTracking(False)
        self.page_spin.valueChanged.connect(lambda val: self.view.goto_page(val - 1, True))
        tb.addWidget(self.page_spin)
        self.page_total = QLabel(" / 0 ")
        tb.addWidget(self.page_total)
        tb.addAction(self.a_next)
        tb.addSeparator()
        tb.addAction(self.a_zoom_out)
        self.zoom_box = QComboBox()
        self.zoom_box.setEditable(True)
        self.zoom_box.addItems(ZOOM_PRESETS)
        self.zoom_box.setMinimumContentsLength(7)
        self.zoom_box.textActivated.connect(self._zoom_box_changed)
        tb.addWidget(self.zoom_box)
        tb.addAction(self.a_zoom_in)
        tb.addSeparator()
        tb.addAction(self.a_replay)
        tb.addAction(self.a_narrate)
        for a in (self.a_replay, self.a_narrate):
            btn = tb.widgetForAction(a)
            if btn:
                btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)

        tools = self._toolbar("Read tools")
        tools.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        for tool, *_ in READ_TOOLS:
            tools.addAction(self.tool_actions[tool])

        self.addToolBarBreak()
        paint = self._toolbar("Paint tools")
        paint.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        for tool, *_ in PAINT_TOOLS:
            paint.addAction(self.tool_actions[tool])
        paint.addSeparator()
        paint.addWidget(QLabel(" Size "))
        self.size_spin = QSpinBox()
        self.size_spin.setRange(1, 40)
        self.size_spin.setValue(int(self.view.stroke_width))
        self.size_spin.setToolTip("Pen / shape thickness")
        self.size_spin.valueChanged.connect(lambda val: setattr(self.view, "stroke_width", float(val)))
        paint.addWidget(self.size_spin)
        paint.addAction(self.a_fill)
        paint.addSeparator()
        for hexcol in PALETTE:
            c = QColor(hexcol)
            a = paint.addAction(swatch(c), "")
            a.setToolTip(hexcol)
            a.triggered.connect(lambda _=False, c=c: self.set_color(c))
        paint.addAction(self.a_color)
        btn = paint.widgetForAction(self.a_color)
        if btn:
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)

        self.addToolBarBreak()
        self.find_bar = self._toolbar("Find")
        self.find_edit = QLineEdit()
        self.find_edit.setPlaceholderText("Find in document…  (Enter = next, Shift+Enter = previous)")
        self.find_edit.setClearButtonEnabled(True)
        self.find_edit.setMaximumWidth(420)
        self.find_edit.returnPressed.connect(self._find_next)
        self.find_bar.addWidget(self.find_edit)
        self.find_bar.addAction("Prev", lambda: self.view.search_step(-1)).setToolTip("Previous match")
        self.find_bar.addAction("Next", self._find_next).setToolTip("Next match")
        self.find_count = QLabel("  ")
        self.find_bar.addWidget(self.find_count)
        self.find_bar.addAction("Close", self.hide_find).setToolTip("Close (Esc)")
        self._last_search = None
        prev = QAction(self)
        prev.setShortcut("Shift+Return")
        prev.triggered.connect(lambda: self.view.search_step(-1))
        esc = QAction(self)
        esc.setShortcut("Escape")
        esc.triggered.connect(self.hide_find)
        for a in (prev, esc):
            a.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
            self.find_edit.addAction(a)

    def _build_statusbar(self):
        self.status_tool = QLabel()
        self.status_page = QLabel()
        self.status_zoom = QLabel()
        self.status_rec = QLabel()
        self.status_rec.setToolTip("Your work is being recorded — press F5 to replay it")
        self._rec_blink = False
        self._rec_timer = QTimer(self, interval=650)
        self._rec_timer.timeout.connect(self._update_rec_status)
        self._rec_timer.start()
        self._narr_timer = QTimer(self, interval=80)
        self._narr_timer.timeout.connect(self._update_rec_status)
        self.narrator.level.connect(self._on_level)
        sb = self.statusBar()
        sb.addWidget(self.status_tool, 1)
        sb.addPermanentWidget(self.status_rec)
        sb.addPermanentWidget(self.status_page)
        sb.addPermanentWidget(self.status_zoom)
        self.set_tool(Tool.SELECT, quiet=True)

    def _connect(self):
        self.view.hear_requested.connect(lambda t: self.hear_at(t))
        self.sidebar.play_requested.connect(lambda t: self.hear_at(t, lead=0.2, show_drawings=True))
        self.sidebar.transcribe_requested.connect(self.transcribe_all)
        self.sidebar.pending = self.transcriber.pending
        self.voice.position.connect(self._on_voice_pos)
        self.voice.stopped.connect(self._on_voice_stopped)
        self.voice_bar.stop.connect(self.voice.stop)
        self.transcriber.done.connect(self._on_transcribed)
        self.transcriber.failed.connect(self._on_transcribe_failed)
        self.transcriber.status.connect(lambda m: self.view.toast.show_message(m, 3500))
        self.pdf.reloaded.connect(self.voice.stop)
        self.pdf.reloaded.connect(self._update_ui)
        self.pdf.changed.connect(lambda _: self._update_ui())
        self.view.page_changed.connect(self._on_page_changed)
        self.view.zoom_changed.connect(self._on_zoom_changed)
        self.view.search_changed.connect(self._on_search_changed)
        self.sidebar.page_requested.connect(lambda i: self.view.goto_page(i, True))
        self.view.exit_presentation.connect(lambda: self.toggle_presentation(False))
        self.view.speaking_changed.connect(
            lambda on: self.a_read.setText("Stop reading" if on else "Read aloud"))
        self._rebuild_recent_menu()

    # ================================================================ UI state
    def _set_cite_style(self, name: str):
        self.settings.setValue("citeStyle", name)
        from .study.cite import STYLE_HINTS
        self.view.toast.show_message(f"Citation style: {name}  ·  {STYLE_HINTS[name]}", 2600)

    def _update_ui(self):
        has = self.pdf.is_open
        for a in self.doc_actions:
            a.setEnabled(has)
        self.a_undo.setEnabled(self.pdf.can_undo)
        self.a_redo.setEnabled(self.pdf.can_redo)
        self.page_spin.setEnabled(has)
        self.page_spin.blockSignals(True)
        self.page_spin.setMaximum(max(1, self.pdf.page_count))
        self.page_spin.blockSignals(False)
        self.page_total.setText(f" / {self.pdf.page_count} ")
        title = "PDF Reader"
        if has:
            title = f"{'● ' if self.pdf.modified else ''}{self.pdf.title} — PDF Reader"
        self.setWindowTitle(title)
        self._on_page_changed(self.view.current_page)
        self._on_zoom_changed(self.view.zoom)

    def _on_page_changed(self, i: int):
        self.page_spin.blockSignals(True)
        self.page_spin.setValue(i + 1)
        self.page_spin.blockSignals(False)
        self.status_page.setText(f"  Page {i + 1} of {self.pdf.page_count}  " if self.pdf.is_open else "")
        self.sidebar.set_current_page(i)

    def _on_zoom_changed(self, z: float):
        self.zoom_box.setEditText(f"{round(z * 100)}%")
        self.status_zoom.setText(f"  {round(z * 100)}%  ")

    def _zoom_box_changed(self, text: str):
        if text == "Fit width":
            self.view.fit_width()
        elif text == "Fit page":
            self.view.fit_page()
        else:
            try:
                self.view.zoom_to(float(text.strip().rstrip("%")) / 100)
            except ValueError:
                self._on_zoom_changed(self.view.zoom)
        self.view.setFocus()

    def set_tool(self, tool: str, quiet: bool = False):
        self.view.set_tool(tool)
        self.tool_actions[tool].setChecked(True)
        label, hint = next((lbl, h) for t, lbl, _, h in TOOLS if t == tool)
        self.status_tool.setText(hint)
        if not quiet and self.pdf.is_open:
            self.view.toast.show_message(label, 900)

    def set_color(self, c: QColor):
        self.view.color = (c.redF(), c.greenF(), c.blueF())
        self._refresh_color_icon()

    def _refresh_color_icon(self):
        self.a_color.setIcon(swatch(to_qcolor(self.view.color)))

    def pick_color(self):
        c = QColorDialog.getColor(to_qcolor(self.view.color), self, "Colour")
        if c.isValid():
            self.set_color(c)

    def toggle_animations(self, on: bool):
        Anim.enabled = on
        self.settings.setValue("animations", on)
        self.view.toast.show_message("Animations on" if on else "Animations off")

    # ================================================================ replay
    def _update_rec_status(self):
        rec = self.pdf.recorder
        if not self.pdf.is_open:
            self.status_rec.setText("")
            return
        if self.narrator.recording:
            # live microphone level meter
            self._level *= 0.82
            bars = round(self._level * 10)
            sec = int(self.narrator.elapsed())
            meter = "".join(f"<span style='color:{'#43c45a' if k < 6 else '#ffb020' if k < 8 else '#e5484d'}'>▮</span>"
                            if k < bars else "<span style='color:#c8ccd4'>▮</span>" for k in range(10))
            self.status_rec.setText(f"  <span style='color:#e5484d'>●</span> {sec // 60}:{sec % 60:02d} {meter} "
                                    f"· {rec.steps} steps  ")
            self.status_rec.setStyleSheet("")
            return
        if rec.paused:
            self.status_rec.setText(f"  Recording paused · {rec.steps} steps  ")
            self.status_rec.setStyleSheet("color: #888;")
            return
        self._rec_blink = not self._rec_blink if Anim.enabled else True
        dot = "#e5484d" if self._rec_blink else "#f3b0b2"
        self.status_rec.setText(f"  <span style='color:{dot}'>●</span> REC · {rec.steps} steps  ")
        self.status_rec.setStyleSheet("")

    def _on_level(self, v: float):
        self._level = max(self._level, v)

    def toggle_narration(self, on: bool):
        if not on:
            self._finish_narration(keep=True)
            self.view.toast.show_message("Narration saved — press F5 to hear it with the replay")
            return
        if not self.pdf.is_open:
            self.a_narrate.setChecked(False)
            return
        rec = self.pdf.recorder
        if rec.paused:
            self.a_rec_pause.setChecked(False)
            self.toggle_recording(False)
        if not self.narrator.start():
            self.a_narrate.setChecked(False)
            from .osutil import LINUX, multimedia_error
            if multimedia_error():
                why = multimedia_error() + "."
            elif LINUX:
                why = ("No microphone was found.\n\nPlug one in and check it is selected and not muted in "
                       "your desktop's Sound settings.")
            else:
                why = ("No microphone was found.\n\nPlug one in, or check Windows Settings → Privacy → "
                       "Microphone and allow desktop apps to use it.")
            QMessageBox.warning(self, "Narrate", why)
            return
        self._narr_t0 = rec.now()
        self._narr_timer.start()
        self.a_narrate.setText("Stop narrating")
        self.view.toast.show_message("Narrating — talk while you draw · F6 to stop", 1800)

    def _finish_narration(self, keep: bool = True):
        if self.narrator.recording:
            wav, dur = self.narrator.stop()
            if keep:
                self._new_clip(self.pdf.recorder.add_clip(self._narr_t0, dur, wav))
        self._narr_timer.stop()
        self.a_narrate.blockSignals(True)
        self.a_narrate.setChecked(False)
        self.a_narrate.blockSignals(False)
        self.a_narrate.setText("Narrate")
        self._update_rec_status()

    def _checkpoint_narration(self):
        """Close the current clip so it is included (e.g. in a save or replay) and keep recording."""
        if self.narrator.recording:
            wav, dur = self.narrator.stop()
            self._new_clip(self.pdf.recorder.add_clip(self._narr_t0, dur, wav))
            self._narr_t0 = self.pdf.recorder.now()
            self.narrator.start()

    def _new_clip(self, clip):
        if clip is None:
            return
        if self.pdf.embed_replay:
            self.pdf.modified = True  # so closing asks to save the narration
            self._update_ui()
        if self.a_auto_tr.isChecked() and transcribe.available():
            self.transcriber.submit(clip["id"], clip["wav"])
        self.sidebar.refresh_narration()
        self.view.viewport().update()   # badges appear on what was drawn while talking

    # ---- transcripts
    def transcribe_all(self):
        if not transcribe.available():
            QMessageBox.information(self, "Transcribe", "Speech-to-text isn't installed.\n\nRun:\n"
                                    "pip install faster-whisper")
            return
        todo = [c for c in self.pdf.recorder.clips if not c.get("segments")]
        if not todo:
            self.view.toast.show_message("Everything is already transcribed")
            return
        for c in todo:
            self.transcriber.submit(c["id"], c["wav"])
        self.sidebar.refresh_narration()
        self.view.toast.show_message(f"Transcribing {len(todo)} clip(s) in the background…", 2200)

    def _on_transcribed(self, clip_id: str, lines: list):
        clip = self.pdf.recorder.clip_by_id(clip_id)
        if clip is None:   # recording was reset meanwhile
            return
        clip["segments"] = lines
        if self.pdf.embed_replay:
            self.pdf.modified = True
            self._update_ui()
        self.sidebar.refresh_narration()
        words = sum(len(t.split()) for *_x, t in lines)
        self.view.toast.show_message(f"Transcript ready ({words} words) — search it in the Narration tab", 2600)

    def _on_transcribe_failed(self, clip_id: str, msg: str):
        self.sidebar.refresh_narration()
        QMessageBox.warning(self, "Transcribe", f"Couldn't transcribe the narration.\n\n{msg}\n\n"
                            "The first time, the speech model has to be downloaded, so an internet connection is needed.")

    def toggle_auto_transcribe(self, on: bool):
        self.settings.setValue("autoTranscribe", on)

    def toggle_voice_marks(self, on: bool):
        self.view.show_voice = on
        self.view.viewport().update()

    # ---- hear what I said
    def hear_at(self, t: float, lead: float = 2.0, show_drawings: bool = False):
        found = self.pdf.recorder.clip_at(t, lead)
        if not found:
            self.view.toast.show_message("You weren't narrating when you drew this")
            return
        clip, offset = found
        self.voice.play(clip, offset)
        self.voice_bar.start(self._caption_at(clip["t"] + offset))
        if show_drawings:   # jump to what you drew while saying this
            near = self.pdf.marks_near(t, 6.0)
            if near:
                page = near[0][0]
                if page != self.view.current_page:
                    self.view.goto_page(page, True)
                for pg, r in near[:4]:
                    self.view.effect(pg, r, "pulse", QColor(255, 160, 0), 900)

    def _caption_at(self, t: float) -> str:
        for a, b, text, _c in self.pdf.recorder.transcript():
            if a - 0.1 <= t <= b + 0.4:
                return text
        return ""

    def _on_voice_pos(self, t: float):
        self.view.set_voice_now(t)
        sec = max(0, int(t))
        self.voice_bar.update_caption(self._caption_at(t), f"{sec // 60}:{sec % 60:02d}")

    def _on_voice_stopped(self):
        self.view.set_voice_now(None)
        self.voice_bar.finish()

    def toggle_embed(self, on: bool):
        self.pdf.embed_replay = on
        self.settings.setValue("embedReplay", on)

    def open_replay(self):
        rec = self.pdf.recorder
        if self.narrator.recording:
            self._finish_narration(keep=True)
        self.voice.stop()
        if not self.pdf.is_open or not rec.has_content:
            self.view.toast.show_message("Nothing to replay yet — draw, highlight or add something first")
            return
        try:
            renderer = ReplayRenderer(rec.start, list(rec.events), clips=list(rec.clips))
        except Exception:
            QMessageBox.critical(self, "Replay", traceback.format_exc())
            return
        self._replay = ReplayDialog(renderer, self)
        self._replay.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._replay.show()

    # ---------------------------------------------------------------- first run
    def show_welcome(self, force: bool = False):
        """The welcome tour: on first launch, or from Help -> Welcome tour."""
        if not force and self.settings.value("tourShown", False, type=bool):
            return
        from .welcome import WelcomeTour
        self.settings.setValue("tourShown", True)
        tour = WelcomeTour(self)
        tour.open_sample.connect(self.open_sample_lesson)
        tour.new_lesson.connect(self.new_lesson)
        tour.exec()

    def open_sample_judgment(self):
        path = os.path.join(ROOT, "samples", "Sample judgment (fictional).pdf")
        if not os.path.exists(path):
            QMessageBox.information(self, "Sample judgment", "The sample judgment isn't installed.")
            return
        if self.open_file(path):
            QMessageBox.information(
                self, "Study tools",
                "<b>A fictional judgment to practise on.</b><br><br>"
                "&bull; Select a sentence and choose <b>Label</b> (or Alt+1 to Alt+7) to highlight it as Facts, "
                "Issue, Rule, Holding, Reasoning, Dissent or Key quote.<br>"
                "&bull; <b>Cite</b> (Ctrl+Shift+C) copies a quote with its page and paragraph number.<br>"
                "&bull; Select a legal term like <i>duty of care</i> and press <b>Meaning</b> (Ctrl+D).<br>"
                "&bull; <b>Study &rarr; Export my notes</b> gives you all your highlights, grouped.<br>"
                "&bull; <b>Study &rarr; Case brief with AI</b> (Ctrl+Shift+B) writes a full brief.")

    def open_sample_lesson(self):
        if not os.path.exists(SAMPLE_LESSON):
            self.view.toast.show_message("The sample lesson isn't installed")
            return
        if self.open_file(SAMPLE_LESSON):
            QTimer.singleShot(300, self.play_pdf_lesson)

    # ---------------------------------------------------------------- animated lessons
    def new_lesson(self):
        from .lesson.dialog import LessonDialog
        if getattr(self, "_lesson_dialog", None) is None:
            self._lesson_dialog = LessonDialog(self)
        self._lesson_dialog.show()
        self._lesson_dialog.raise_()

    def lesson_settings(self):
        from .lesson.dialog import AISettingsDialog
        AISettingsDialog(self, self).exec()

    def open_lesson_file(self):
        from .lesson.dialog import compile_lesson, play_lesson
        from .lesson.engine import LessonError
        path, _ = QFileDialog.getOpenFileName(self, "Open lesson", self.settings.value("lastDir", ""),
                                              "Lesson (*.json)")
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as f:
                lesson = compile_lesson(self, f.read())
        except (OSError, LessonError) as e:
            QMessageBox.critical(self, "Lesson", str(e))
            return
        play_lesson(self, lesson)

    def play_pdf_lesson(self):
        from .lesson.dialog import compile_lesson, play_lesson
        from .lesson.engine import LessonError
        from .lesson.handout import lesson_in
        script = lesson_in(self.pdf.doc) if self.pdf.is_open else None
        if script is None:
            self.view.toast.show_message("This PDF has no animated lesson. Lesson → New lesson with AI… makes one")
            return
        try:
            lesson = compile_lesson(self, script)
        except LessonError as e:
            QMessageBox.critical(self, "Lesson", str(e))
            return
        play_lesson(self, lesson)

    def toggle_recording(self, paused: bool):
        self.pdf.recorder.paused = paused
        self.view.toast.show_message("Recording paused" if paused else "Recording resumed ●")
        self._update_rec_status()

    def reset_recording(self):
        self._finish_narration(keep=False)
        self.voice.stop()
        self.pdf.recorder.reset(self.pdf.doc.tobytes(no_new_id=True))
        self.view.toast.show_message("New recording started ●")
        self._update_rec_status()

    # ================================================================ files
    def new_canvas(self):
        if self.maybe_save():
            self._finish_narration(keep=False)
            self.pdf.new_blank()
            self.view.fit_page()
            self.set_tool(Tool.PEN)
            self._update_ui()

    def open_dialog(self):
        start = os.path.dirname(self.pdf.path) if self.pdf.path else self.settings.value("lastDir", "")
        path, _ = QFileDialog.getOpenFileName(self, "Open PDF", start, "PDF files (*.pdf);;All files (*)")
        if path:
            self.open_file(path)

    def open_file(self, path: str) -> bool:
        if not self.maybe_save():
            return False
        password = None
        self._finish_narration(keep=False)
        if self.view.presenting:
            self.toggle_presentation(False)
        while True:
            try:
                self.pdf.load(path, password)
                break
            except PasswordRequired:
                password, ok = QInputDialog.getText(
                    self, "Password required", f"{os.path.basename(path)} is encrypted.\nPassword:",
                    QLineEdit.EchoMode.Password)
                if not ok:
                    return False
            except Exception as e:
                QMessageBox.critical(self, "Could not open file", f"{path}\n\n{e}")
                return False
        self.settings.setValue("lastDir", os.path.dirname(path))
        self._add_recent(path)
        self.view.fit_width(animate=False)
        self.view.goto_page(0)
        self._update_ui()
        from .lesson.handout import LESSON_NAME
        if LESSON_NAME in self.pdf.doc.embfile_names():
            self.view.toast.show_message("This PDF contains an animated lesson — press F7 to play it", 3600)
        elif self._looks_scanned():
            self.view.toast.show_message("This PDF is a scan, so its text can't be selected yet. "
                                         "Study → Make scanned pages searchable (Ctrl+Shift+O)", 5000)
        elif self.pdf.replay_restored:
            rec = self.pdf.recorder
            voice = f" + {len(rec.clips)} voice clip(s)" if rec.clips else ""
            self.view.toast.show_message(f"This PDF has a saved replay ({rec.steps} steps{voice}) — press F5", 3200)
        return True

    def _looks_scanned(self) -> bool:
        from .study.ocr import needs_ocr
        doc = self.pdf.doc
        return any(needs_ocr(doc[i]) for i in range(min(2, doc.page_count)))

    def save(self) -> bool:
        if not self.pdf.is_open:
            return False
        if not self.pdf.path:
            return self.save_as()
        self._checkpoint_narration()
        try:
            self.pdf.save()
        except Exception as e:
            QMessageBox.critical(self, "Save failed", str(e))
            return False
        self.view.toast.show_message("Saved")
        self._update_ui()
        return True

    def save_as(self) -> bool:
        if not self.pdf.is_open:
            return False
        path, _ = QFileDialog.getSaveFileName(self, "Save PDF as", self.pdf.path or "drawing.pdf", "PDF files (*.pdf)")
        if not path:
            return False
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        self._checkpoint_narration()
        try:
            self.pdf.save(path)
        except Exception as e:
            QMessageBox.critical(self, "Save failed", str(e))
            return False
        self._add_recent(path)
        self.view.toast.show_message("Saved")
        self._update_ui()
        return True

    def maybe_save(self) -> bool:
        """Ask to save unsaved changes. Returns False if the user cancelled."""
        if not (self.pdf.is_open and self.pdf.modified):
            return True
        btn = QMessageBox.question(
            self, "Unsaved changes", f"Save changes to {self.pdf.title}?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel)
        if btn == QMessageBox.StandardButton.Save:
            return self.save()
        return btn == QMessageBox.StandardButton.Discard

    def close_document(self):
        if self.maybe_save():
            self._finish_narration(keep=False)
            if self.view.presenting:
                self.toggle_presentation(False)
            self.pdf.close()

    def export_page_image(self):
        i = self.view.current_page
        base = os.path.splitext(self.pdf.path or "page")[0]
        path, _ = QFileDialog.getSaveFileName(self, "Export page", f"{base}_p{i + 1}.png", "PNG image (*.png)")
        if path:
            self.pdf.render(i, 2.0).save(path)
            self.view.toast.show_message("Exported")

    def _recent(self) -> list[str]:
        recent = self.settings.value("recent") or []
        return [recent] if isinstance(recent, str) else list(recent)

    def _add_recent(self, path: str):
        path = os.path.abspath(path)
        recent = [p for p in self._recent() if p != path]
        recent.insert(0, path)
        self.settings.setValue("recent", recent[:10])
        self._rebuild_recent_menu()

    def _rebuild_recent_menu(self):
        self.recent_menu.clear()
        recent = self._recent()
        for p in recent:
            self.recent_menu.addAction(p, lambda _=False, p=p: self.open_file(p))
        self.recent_menu.setEnabled(bool(recent))

    # ================================================================ edit
    def undo(self):
        if self.pdf.undo():
            self.view.toast.show_message("↶ Undo", 700)

    def redo(self):
        if self.pdf.redo():
            self.view.toast.show_message("↷ Redo", 700)

    def paste(self):
        if not self.view.paste_image():
            if self.view.selection is None:
                self.view.toast.show_message("Clipboard has no image to paste")

    def delete_page(self):
        if self.pdf.page_count <= 1:
            QMessageBox.information(self, "Delete page", "Can't delete the only page.")
            return
        self.pdf.delete_page(self.view.current_page)

    # ================================================================ find
    def show_find(self):
        self.find_bar.show()
        self.find_edit.setFocus()
        sel = self.view.selected_text()
        if sel and "\n" not in sel:
            self.find_edit.setText(sel)
        self.find_edit.selectAll()

    def hide_find(self):
        self.find_bar.hide()
        self.view.clear_search()
        self._last_search = None
        self.view.setFocus()

    def _find_next(self):
        text = self.find_edit.text()
        if text != self._last_search:
            self._last_search = text
            self.view.search(text)
        else:
            self.view.search_step(1)

    def _on_search_changed(self, index: int, total: int):
        if not self.find_edit.text():
            self.find_count.setText("  ")
        elif total:
            self.find_count.setText(f"  {index + 1} of {total}  ")
        else:
            self.find_count.setText("  No matches  ")

    # ================================================================ plugins
    def reload_plugins(self, show_errors: bool = True):
        self.plugins.load_all()
        m = self.plugin_menu
        m.clear()
        for p in self.plugins.plugins:
            a = m.addAction(p.name, lambda _=False, p=p: self.run_plugin(p))
            if p.shortcut:
                a.setShortcut(p.shortcut)
            a.setStatusTip(p.description)
            a.setToolTip(p.description)
        m.setToolTipsVisible(True)
        if not self.plugins.plugins:
            m.addAction("(no plugins found)").setEnabled(False)
        m.addSeparator()
        reload = m.addAction("Reload plugins", lambda: self.reload_plugins(True))
        reload.setShortcut("Ctrl+Shift+P")
        m.addAction("Open plugins folder", lambda: open_path(PLUGIN_DIR))
        m.addAction(self.a_console)
        if self.plugins.errors and show_errors:
            QMessageBox.warning(self, "Plugin errors", "\n\n".join(self.plugins.errors))
        elif show_errors:
            self.view.toast.show_message(f"Loaded {len(self.plugins.plugins)} plugin(s)")

    def run_plugin(self, plugin):
        if not self.pdf.is_open:
            QMessageBox.information(self, plugin.name, "Open a PDF first.")
            return
        try:
            with self.pdf.transaction():
                plugin.run(self.api)
        except Exception:
            QMessageBox.critical(self, f"Plugin error: {plugin.name}", traceback.format_exc())

    # ================================================================ presentation
    def toggle_presentation(self, on: bool):
        if on == self.view.presenting:
            self.a_present.setChecked(on)
            return
        if on:
            if not self.pdf.is_open:
                self.a_present.setChecked(False)
                return
            self._pre_present = (self.saveState(), self.isMaximized(), self.view.zoom, self.view.current_page)
            self.menuBar().hide()
            self.statusBar().hide()
            for w in self.findChildren(QToolBar) + self.findChildren(QDockWidget):
                w.hide()
            self.showFullScreen()
            self.view.set_presenting(True)
            page = self.view.current_page

            def fit():
                self.view.fit_page()
                QTimer.singleShot(260, lambda: self.view.goto_page(page, True))

            QTimer.singleShot(60, fit)
            self.view.toast.show_message("Presentation · ←/→ or click to change page · laser pointer on · "
                                         "P to draw · Esc to leave", 2600)
        else:
            self.view.set_presenting(False)
            state, maxed, zoom, _ = self._pre_present or (None, True, 1.0, 0)
            page = self.view.current_page
            if maxed:
                self.showMaximized()
            else:
                self.showNormal()
            self.menuBar().show()
            self.statusBar().show()
            if state is not None:
                self.restoreState(state)
            self.console.hide()
            self.set_tool(Tool.SELECT, quiet=True)
            self.view.set_zoom(zoom)
            QTimer.singleShot(0, lambda: self.view.goto_page(page))
        self.a_present.setChecked(on)

    # ================================================================ misc
    def show_shortcuts(self):
        rows = "".join(f"<tr><td><b>{k}</b></td><td>{l}</td></tr>" for _, l, k, _ in TOOLS)
        extra = [
            ("Ctrl+N / Ctrl+O / Ctrl+S", "New canvas / Open / Save"), ("Ctrl+Z / Ctrl+Y", "Undo / Redo"),
            ("Ctrl+F", "Find"), ("Ctrl+C", "Copy selected text"), ("Ctrl+D", "Meaning of selected word"),
            ("Ctrl+V", "Paste image"), ("Ctrl+Shift+I", "Insert image from file"),
            ("Del", "Delete selected object"), ("Alt+drag", "Box-select text (Select tool)"),
            ("Shift (while drawing)", "Square / circle / 45° lines"),
            ("Ctrl+Wheel, Ctrl +/-", "Zoom"), ("Ctrl+1 / Ctrl+2", "Fit width / Fit page"),
            ("Ctrl+M", "Night mode"), ("Ctrl+R", "Rotate page"), ("F4", "Toggle sidebar"),
            ("F12", "Python console"), ("Ctrl+Shift+P", "Reload plugins"),
            ("F5", "Replay my work (Space = play/pause in the player)"),
            ("F6", "Start / stop voice narration"), ("Ctrl+Shift+Space", "Read aloud"),
            ("Click the speaker badge on a drawing", "Hear what you said when you drew it"),
            ("F11", "Presentation mode (←/→ pages, Esc leaves)"),
            ("Arrow keys (object selected)", "Nudge it 1 pt (Shift = 10 pt)"),
            ("Drag handles", "Resize · top knob rotates (Shift snaps to 15° / keeps aspect)"),
        ]
        rows +="".join(f"<tr><td><b>{k}</b></td><td>{l}</td></tr>" for k, l in extra)
        QMessageBox.information(self, "Keyboard shortcuts", f"<table cellpadding=3>{rows}</table>")

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for url in e.mimeData().urls():
            path = url.toLocalFile()
            low = path.lower()
            if low.endswith(".pdf"):
                self.open_file(path)
                break
            if self.pdf.is_open and low.endswith((".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp")):
                img = QImage(path)
                if not img.isNull():
                    pos = self.view.viewport().mapFrom(self, e.position().toPoint())
                    hit = self.view._hit(pos)
                    i, at = (hit[0], hit[1]) if hit else (self.view.current_page, None)
                    self.view.insert_image(img, self.view._png_bytes(img), i, None, at)
                break

    def closeEvent(self, e):
        if self.view.presenting:
            self.toggle_presentation(False)
        if self.maybe_save():
            self._finish_narration(keep=False)
            self.view.stop_reading()
            self.voice.cleanup()
            self.settings.setValue("windowState2", self.saveState())
            e.accept()
        else:
            e.ignore()
