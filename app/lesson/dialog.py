"""'New lesson with AI' window.

The user only describes the topic. The app adds its own hidden instructions (prompt.md: teaching
style, the exact JSON format, the physics helpers) to make the full prompt, then either
- Generate: calls Claude directly with the user's API key (checks and auto-fixes the result), or
- Copy prompt: for pasting into any AI chat; the answer is pasted back, checked and played.
"""
from __future__ import annotations

import json
import os
import threading

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QProgressDialog, QPushButton, QVBoxLayout,
)

from . import ai, tts
from .engine import Lesson, LessonError, parse_json

PROMPT_FILE = os.path.join(os.path.dirname(__file__), "prompt.md")

LEVELS = ["Middle school (age 11–14)", "High school / Class 11–12", "University (first year)", "Curious adult"]
LENGTHS = ["Short (about 1 minute, 6–8 steps)", "Medium (about 2 minutes, 9–12 steps)",
           "Long (about 4 minutes, 14–18 steps)"]


def hidden_prompt() -> str:
    with open(PROMPT_FILE, encoding="utf-8") as f:
        return f.read()


def task_text(topic: str, level: str, length: str, extra: str) -> str:
    task = [f"Topic: {topic.strip()}", f"Student: {level}", f"Length: {length}"]
    if extra.strip():
        task.append(f"Extra wishes from the teacher: {extra.strip()}")
    return "# Your task\n\n" + "\n".join(f"- {t}" for t in task) + "\n\nReply with the lesson JSON only.\n"


def build_prompt(topic: str, level: str, length: str, extra: str) -> str:
    """Everything in one message, for pasting into an AI chat."""
    return hidden_prompt().rstrip() + "\n\n---\n\n" + task_text(topic, level, length, extra)


def fix_prompt(problems: list[str]) -> str:
    lines = "\n".join(f"- {p}" for p in problems)
    return ("The PDF Reader app checked your lesson and found these problems:\n\n" + lines +
            "\n\nPlease fix them (move things apart, shorten or resize, correct the TeX) and reply with the "
            "complete corrected lesson JSON only.\n")


def _settings(main):
    return getattr(main, "settings", None)


def voice_setting(main) -> str:
    s = _settings(main)
    return tts.normalize((s.value("lessonVoice", tts.DEFAULT_VOICE) if s is not None else None) or tts.DEFAULT_VOICE)


def model_setting(main) -> str:
    s = _settings(main)
    return (s.value("lessonModel", ai.DEFAULT_MODEL) if s is not None else None) or ai.DEFAULT_MODEL


def _busy(parent, label: str, work, steps: int = 0):
    """Run work(progress) in a background thread while showing a progress window. Returns its result."""
    dlg = QProgressDialog(label, None, 0, steps, parent)
    dlg.setWindowTitle("Please wait")
    dlg.setWindowModality(Qt.WindowModality.WindowModal)
    dlg.setMinimumDuration(300)
    dlg.setValue(0)
    state = {"done": 0, "result": None, "error": None, "finished": False}

    def progress(done, total):
        state["done"] = done

    def run():
        try:
            state["result"] = work(progress)
        except Exception as e:  # reported below in the UI thread
            state["error"] = e
        state["finished"] = True

    t = threading.Thread(target=run, daemon=True)
    t.start()
    while not state["finished"]:
        QApplication.processEvents()
        if steps:
            dlg.setValue(state["done"])
        t.join(0.03)
    dlg.close()
    if state["error"] is not None:
        raise state["error"]
    return state["result"]


def compile_lesson(main, text) -> Lesson:
    """Build a lesson. New narration is recorded first (with a progress window); then it's cached."""
    script = parse_json(text) if isinstance(text, (str, bytes)) else text
    voice = voice_setting(main)
    says = [str(st.get("say", "")) for st in (script.get("steps") or []) if isinstance(st, dict)]
    n = tts.missing(says, voice)
    if n:
        first = voice.startswith("piper:") and not tts.piper_ready(voice)
        label = ("Downloading the narrator voice (first time only), then recording…" if first
                 else f"Recording the narration ({n} new sentence{'s' if n != 1 else ''})…")
        _busy(main, label, lambda progress: tts.synthesize(says, voice, progress=progress), steps=n)
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        return Lesson(script, tts_voice=voice)
    finally:
        QApplication.restoreOverrideCursor()


# ====================================================================== AI settings
class AISettingsDialog(QDialog):
    def __init__(self, main, parent=None):
        super().__init__(parent)
        self.main = main
        self.setWindowTitle("AI settings")
        self.resize(560, 260)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText("sk-ant-…   (leave empty to use ANTHROPIC_API_KEY or `ant auth login`)")
        self.key.setText(ai.get_key() or "")
        show = QPushButton("Show")
        show.setCheckable(True)
        show.toggled.connect(lambda on: self.key.setEchoMode(
            QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        keyrow = QHBoxLayout()
        keyrow.addWidget(self.key, 1)
        keyrow.addWidget(show)
        note = QLabel("Your own Anthropic API key, from <a href='https://console.anthropic.com/settings/keys'>"
                      f"console.anthropic.com</a>. It's kept in {ai.key_location()} on this computer and only sent "
                      "to Anthropic. Each lesson costs a few cents to a few tens of cents; the app shows the cost.")
        note.setWordWrap(True)
        note.setOpenExternalLinks(True)
        self.model = QComboBox()
        for mid, label in ai.MODELS:
            self.model.addItem(label, mid)
        self.model.setCurrentIndex(max(0, self.model.findData(model_setting(main))))
        self.voice = QComboBox()
        for vid, label in tts.VOICES:
            self.voice.addItem(label, vid)
        self.voice.setCurrentIndex(max(0, self.voice.findData(voice_setting(main))))
        form = QFormLayout()
        form.addRow("API key", keyrow)
        form.addRow("", note)
        form.addRow("Model", self.model)
        form.addRow("Narrator", self.voice)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(buttons)

    def save(self):
        try:
            ai.set_key(self.key.text().strip() or None)
        except Exception as e:
            QMessageBox.warning(self, "AI settings", f"Couldn't store the key securely: {e}")
            return
        s = _settings(self.main)
        if s is not None:
            s.setValue("lessonModel", self.model.currentData())
            s.setValue("lessonVoice", self.voice.currentData())
        self.accept()


# ====================================================================== main window
class LessonDialog(QDialog):
    def __init__(self, main, parent=None):
        super().__init__(parent or main)
        self.main = main
        self.lesson: Lesson | None = None
        self.problems: list[str] = []
        self._job = None
        self.setWindowTitle("New lesson with AI")
        self.resize(780, 740)

        intro = QLabel("Describe the lesson. The app adds its own built-in instructions (teaching style, "
                       "animation format, physics), asks the AI, checks the result and plays it.")
        intro.setWordWrap(True)

        self.topic = QLineEdit()
        self.topic.setPlaceholderText("e.g. Elastic collision of two balls in 2D")
        self.topic.returnPressed.connect(self.generate)
        self.level = QComboBox()
        self.level.setEditable(True)
        self.level.addItems(LEVELS)
        self.level.setCurrentIndex(1)
        self.length = QComboBox()
        self.length.addItems(LENGTHS)
        self.length.setCurrentIndex(1)
        self.extra = QPlainTextEdit()
        self.extra.setPlaceholderText("Optional: numbers to use, what to emphasise, a quiz at the end, …")
        self.extra.setFixedHeight(56)
        form = QFormLayout()
        form.addRow("Topic", self.topic)
        form.addRow("Student", self.level)
        form.addRow("Length", self.length)
        form.addRow("Wishes", self.extra)

        self.gen_btn = QPushButton("Generate with AI")
        self.gen_btn.setDefault(True)
        self.gen_btn.setStyleSheet("QPushButton { font-weight: 600; padding: 6px 14px; }")
        self.gen_btn.clicked.connect(self.generate)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.cancel_generate)
        self.cancel_btn.hide()
        copy = QPushButton("Copy prompt instead")
        copy.setToolTip("For pasting into ChatGPT, Claude, Gemini… yourself (no API key needed)")
        copy.clicked.connect(self.copy_prompt)
        peek = QPushButton("Built-in instructions")
        peek.setFlat(True)
        peek.clicked.connect(self.show_hidden)
        settings = QPushButton("AI settings…")
        settings.clicked.connect(self.open_settings)
        row1 = QHBoxLayout()
        row1.addWidget(self.gen_btn)
        row1.addWidget(self.cancel_btn)
        row1.addWidget(copy)
        row1.addStretch(1)
        row1.addWidget(peek)
        row1.addWidget(settings)

        self.answer = QPlainTextEdit()
        self.answer.setPlaceholderText("The lesson (JSON) appears here. You can also paste an AI's answer here…")
        from ..osutil import mono_font
        mono = mono_font(9)
        self.answer.setFont(mono)
        open_btn = QPushButton("Open lesson file…")
        open_btn.clicked.connect(self.open_file)
        check = QPushButton("Check && play")
        check.clicked.connect(self.check_and_play)
        row2 = QHBoxLayout()
        row2.addWidget(open_btn)
        row2.addStretch(1)
        row2.addWidget(check)

        self.report = QLabel()
        self.report.setWordWrap(True)
        self.report.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.fix_btn = QPushButton("Copy fix-up request for the AI")
        self.fix_btn.clicked.connect(self.copy_fix)
        self.fix_btn.hide()
        self.save_pdf = QPushButton("Save as PDF handout…")
        self.save_pdf.clicked.connect(self.save_handout)
        self.save_json = QPushButton("Save lesson file…")
        self.save_json.clicked.connect(self.save_lesson)
        self.play_btn = QPushButton("Play")
        self.play_btn.clicked.connect(self.play)
        for b in (self.save_pdf, self.save_json, self.play_btn):
            b.setEnabled(False)
        row3 = QHBoxLayout()
        row3.addWidget(self.fix_btn)
        row3.addStretch(1)
        row3.addWidget(self.save_json)
        row3.addWidget(self.save_pdf)
        row3.addWidget(self.play_btn)

        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        lay.addLayout(form)
        lay.addLayout(row1)
        lay.addWidget(self.answer, 1)
        lay.addLayout(row2)
        lay.addWidget(self.report)
        lay.addLayout(row3)

    # ------------------------------------------------------------ generate with the API
    def generate(self):
        if self._job is not None:
            return
        if not self.topic.text().strip():
            self.topic.setFocus()
            self.report.setText("Type a topic first.")
            return
        task = task_text(self.topic.text(), self.level.currentText(), self.length.currentText(),
                         self.extra.toPlainText())
        model = model_setting(self.main)
        thread, gen = ai.start(hidden_prompt(), task, model, self)
        self._job = (thread, gen)
        gen.status.connect(self.report.setText)
        gen.finished.connect(self._generated)
        gen.failed.connect(self._gen_failed)
        thread.finished.connect(self._job_done)
        self.gen_btn.setEnabled(False)
        self.cancel_btn.show()
        self.fix_btn.hide()
        self.report.setText(f"Asking {dict(ai.MODELS).get(model, model).split(' —')[0]}… (usually 1–3 minutes)")

    def cancel_generate(self):
        if self._job:
            self._job[1].cancel()
            self.report.setText("Cancelling…")

    def _job_done(self):
        self._job = None
        self.gen_btn.setEnabled(True)
        self.cancel_btn.hide()

    def _generated(self, text: str, problems: list, cost: float):
        self.answer.setPlainText(text)
        self._cost_note = f"Cost of this lesson: about ${cost:.2f}."
        self.check_and_play()

    def _gen_failed(self, message: str, needs_key: bool):
        self.report.setText(f"<b style='color:#d9534f'>{message}</b>")
        if needs_key:
            self.open_settings()

    def open_settings(self):
        AISettingsDialog(self.main, self).exec()

    # ------------------------------------------------------------ copy/paste flow
    def copy_prompt(self):
        if not self.topic.text().strip():
            self.topic.setFocus()
            self.report.setText("Type a topic first.")
            return
        text = build_prompt(self.topic.text(), self.level.currentText(), self.length.currentText(),
                            self.extra.toPlainText())
        QGuiApplication.clipboard().setText(text)
        self.report.setText(f"Copied ({len(text):,} characters). Paste it into an AI chat, then paste its "
                            "answer below and click Check & play.")

    def show_hidden(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Built-in instructions the AI receives")
        dlg.resize(760, 640)
        box = QPlainTextEdit(hidden_prompt())
        box.setReadOnly(True)
        QVBoxLayout(dlg).addWidget(box)
        dlg.exec()

    def copy_fix(self):
        QGuiApplication.clipboard().setText(fix_prompt(self.problems))
        self.report.setText(self.report.text() + "<br>Fix-up request copied. Send it in the same AI chat and "
                            "paste the new answer above.")

    # ------------------------------------------------------------ lesson
    def open_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open lesson", "", "Lesson (*.json);;All files (*)")
        if path:
            with open(path, encoding="utf-8") as f:
                self.answer.setPlainText(f.read())
            self.check_and_play()

    def check_and_play(self):
        text = self.answer.toPlainText().strip()
        cost = getattr(self, "_cost_note", "")
        self._cost_note = ""
        if not text:
            self.report.setText("Paste the AI's answer first.")
            return
        self.lesson = None
        for b in (self.save_pdf, self.save_json, self.play_btn):
            b.setEnabled(False)
        try:
            lesson = compile_lesson(self.main, text)
        except LessonError as e:
            self.problems = [str(e)]
            self.report.setText(f"<b style='color:#d9534f'>Can't build the lesson:</b> {e}")
            self.fix_btn.show()
            return
        self.lesson = lesson
        for b in (self.save_pdf, self.save_json, self.play_btn):
            b.setEnabled(True)
        self.problems = list(lesson.warnings)
        if self.problems:
            shown = "<br>".join(f"• {p}" for p in self.problems[:6])
            more = f"<br>… and {len(self.problems) - 6} more" if len(self.problems) > 6 else ""
            self.report.setText(f"<b>Built, with {len(self.problems)} small layout issue(s)</b> — it plays fine; you "
                                f"can ask the AI to polish them:<br>{shown}{more}<br>{cost}")
            self.fix_btn.show()
        else:
            self.report.setText(f"“{lesson.title}”: {len(lesson.lesson_steps)} steps, {lesson.total:.0f} s, "
                                f"no problems found. {cost}")
            self.fix_btn.hide()
        self.play()

    def play(self):
        if self.lesson:
            play_lesson(self.main, self.lesson)

    def save_lesson(self):
        if not self.lesson:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save lesson", f"{self.lesson.title}.json", "Lesson (*.json)")
        if path:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.lesson.script, f, ensure_ascii=False, indent=1)

    def save_handout(self):
        if self.lesson:
            save_handout_dialog(self, self.lesson, self.main)

    def closeEvent(self, e):
        if self._job:
            self._job[1].cancel()
        super().closeEvent(e)


def play_lesson(main, lesson: Lesson):
    from ..replay import ReplayDialog
    dlg = ReplayDialog(lesson, main)
    dlg.setWindowTitle(f"Lesson · {lesson.title}" + ("  ·  narrated" if lesson.narrated else ""))
    dlg.resize(1180, 760)
    dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    main._lesson_player = dlg
    dlg.show()


def save_handout_dialog(parent, lesson: Lesson, main=None):
    from .handout import save_handout
    path, _ = QFileDialog.getSaveFileName(parent, "Save lesson as PDF", f"{lesson.title}.pdf", "PDF (*.pdf)")
    if not path:
        return
    if not path.lower().endswith(".pdf"):
        path += ".pdf"
    dlg = QProgressDialog("Drawing the pages…", None, 0, 100, parent)
    dlg.setWindowModality(Qt.WindowModality.WindowModal)
    dlg.setMinimumDuration(0)

    def progress(done, total):
        dlg.setValue(int(done * 100 / total))
        QApplication.processEvents()

    try:
        save_handout(lesson, path, progress)
    except Exception as e:
        dlg.close()
        QMessageBox.critical(parent, "Save failed", str(e))
        return
    dlg.close()
    if main is not None and QMessageBox.question(
            parent, "Saved", f"Saved {os.path.basename(path)}.\n\nOpen it here now?") == QMessageBox.StandardButton.Yes:
        main.open_file(path)
