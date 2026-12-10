# PDF Reader

A desktop PDF reader/editor built with **PySide6** (Qt) and **PyMuPDF** (MuPDF), and extensible with Python plugins.

Runs on **Windows** and **Linux** (macOS should work from source but is untested).

**Download:** [Releases page](https://github.com/AltamashZahid/Chalkwise/releases/latest): the
`.AppImage` (Linux, one file: `chmod +x` it and run), the `.tar.gz` (Linux, adds a menu entry via
`./install.sh`) or the `.exe` (Windows installer).

**Need help installing or learning it?** Give [FOR_LLM.md](FOR_LLM.md) to any AI assistant (ChatGPT, Claude, Gemini…)
and ask it to walk you through. It covers installation on Windows and Linux, every feature, and troubleshooting.

## Run

```
run.bat                 # Windows, or:  .venv\Scripts\python.exe main.py [file.pdf]
./run.sh                # Linux,   or:  .venv/bin/python main.py [file.pdf]
```

First-time setup on a new machine:

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt      # Windows
.venv/bin/pip install -r requirements.txt          # Linux
```

`samples/sample.pdf` is a test document (`python tools/make_sample.py` regenerates it).

### Windows installer

```
.venv\Scripts\python.exe tools\build_windows.py
```

This builds `dist\PDFReader-Setup-0.1.0.exe` (about 230 MB): a normal installer with Start-menu and desktop
shortcuts, no admin rights needed, and an uninstaller. Python and every library are included, so testers
need nothing else. Requires PyInstaller (`pip install pyinstaller`) and Inno Setup 6
(`winget install JRSoftware.InnoSetup --scope user`).

If an installed copy misbehaves, run `"PDF Reader.exe" --selftest report.txt`. It checks every part
(maths, lessons, PDF writing, voices, speech-to-text, AI client, video export) and writes a report.

### Linux

```
.venv/bin/python tools/build_linux.py
```

This builds two packages in `dist/` (about 380 MB each; run it on Linux with `desktop-file-utils` installed).
Python and every library are included:

- `Chalkwise-0.1.0-x86_64.AppImage`: one file. `chmod +x` it and double-click, on any distro.
- `chalkwise-0.1.0-linux-x86_64.tar.gz`: unpack and run `./install.sh`. It adds Chalkwise to the app
  menu and to "Open with" for PDFs, for your user only (no sudo). `./install.sh --uninstall` removes it.

Everything works on a plain install. A few optional system packages make it better:

| Package (Debian/Ubuntu name) | What it adds |
|---|---|
| `speech-dispatcher` | Read aloud with your desktop's own voice. Without it, read aloud uses the Piper narrator voice (it still highlights each word) |
| `espeak-ng` | An instant robotic fallback voice for lessons when the Piper voice can't be downloaded |
| `gnome-keyring` or KWallet | Stores your Anthropic API key in the keyring. Without one it goes in a private file (`~/.local/share/chalkwise/anthropic-key`, readable only by you) |
| `libxcb-cursor0` | Needed by Qt on X11 sessions (Wayland sessions don't need it) |
| `libfuse2` | Lets the AppImage mount itself; without it, run it with `--appimage-extract-and-run` |

```
sudo apt install speech-dispatcher espeak-ng libxcb-cursor0 libfuse2t64   # Ubuntu 24.04+ (older: libfuse2)
```

Voices, caches and the speech model live in `~/.local/share/chalkwise`; settings in `~/.config/PdfReader`.

On first launch a short animated **welcome tour** introduces the main features (Help → Welcome tour to
see it again). Help → *Watch the sample lesson* opens `samples/Elastic collision - lesson.pdf`.

**Phone app:** [mobile/](mobile/README.md) is the Flutter (Android) edition. Files are shared both
ways: drawings made on the phone open here as normal ink you can move and erase, and the phone keeps
this app's embedded voice replay when it saves.

## Features

| Area | What you can do |
|---|---|
| Viewing | Continuous scroll, zoom (Ctrl+wheel), fit width/page, night mode, thumbnails, outline, recent files, drag & drop |
| Text | Select (drag / double-click), **Box select** (B, or Alt+drag), copy, select all, find with match navigation |
| Selection toolbar | Floating bar over selected text: Copy · Highlight · Underline · Strike · **Meaning** (dictionary card, Ctrl+D) · Web search |
| Paint | Pen, marker, line, arrow, rectangle, ellipse (Shift = square/circle/45°), fill, size, colour palette, eraser. Ctrl+N gives a blank canvas |
| Move / resize / rotate | Click a drawing or image with Select: drag it to move, drag the **8 handles** to resize, drag the **top knob to rotate** (Shift snaps to 15°; image corners keep their shape unless you hold Shift). Arrow keys nudge (Shift = 10 pt). Right-click → Rotate 90° |
| Images | Image tool (I), Insert → Image, Ctrl+V to paste from clipboard, or drag an image file onto a page |
| **Replay my work** | Everything you draw and annotate is recorded automatically (● REC in the status bar). **F5** plays it back as an animation: pen strokes draw themselves with a moving pencil, shapes trace their outlines, highlights sweep across the text, text boxes type themselves, and moves, resizes, rotations and erases are animated too. Play/pause, scrub, 0.5×–8× speed, **export to MP4 or GIF**. Replay menu → pause or restart the recording |
| **Narration** | Press **F6** (or Narrate) and talk while you draw; a live mic meter shows in the status bar. The replay then follows your real timing so the drawing matches your voice (long silences are shortened), plays your voice back, and **exported MP4s include the audio**. Turns a PDF into a narrated lesson |
| **Hear what I said here** | Every drawing made while you were narrating gets a small speaker badge. Click it (or right-click → *Hear what I said here*) and your voice plays from that moment, with live captions. While it plays, whatever you drew at that moment **lights up** on the page. Works in presentation mode too |
| **Transcript + captions** | Narration is turned into text automatically, **offline** (faster-whisper; the speech model, ~145 MB, downloads once). The **Narration** sidebar tab lists everything you said: search it and click a line to hear it and jump to what you drew. Captions show in the replay (CC) and are burned into exported MP4s. *Copy text* copies the whole transcript |
| **Share as a web page** | In the replay player: one self-contained **.html** file with the replay video, your voice, toggleable captions, a clickable, searchable transcript and a step list. Anyone can open it in a browser; nothing to install |
| **Animated lessons** | **Lesson → New lesson with AI** (Ctrl+Shift+L): type a topic and press **Generate with AI**: the app sends it to Claude with its own built-in instructions (teaching style, animation format, physics), checks the answer and has Claude fix any problems automatically, then shows what it cost (your own Anthropic API key, kept in Windows Credential Manager or your Linux keyring; *Lesson → AI settings*). No key? *Copy prompt instead* works with any AI chat. The lesson plays as a narrated, Manim-style animation: shapes draw themselves, maths writes itself and morphs term by term, balls move with real physics and freeze at the exact moment of contact, the camera zooms. A checker reports problems (bad maths, things off screen, overlapping labels) and copies a fix-up request for the AI. Export to MP4 or a web page, or **save as a PDF handout** with the lesson inside it (open it and press **F7** to watch). Sample: `samples/lessons/elastic_collision.json` |
| **Study (law students)** | **Label** highlights as Facts, Issue, Rule, Holding, Reasoning, Dissent/obiter or Key quote (selection bar, or Alt+1 to Alt+7; stored in the PDF's standard subject field). **Cite** (Ctrl+Shift+C) copies a quote with its source, page and paragraph number, e.g. *"…" (Harlow v Ellis, p. 2, para [12])*, in Simple, **OSCOLA**, **Bluebook** or **Indian (SCC/ILI)** style (case name in italics when pasted into Word or Docs; Ctrl+Alt+C copies the citation alone, for a footnote). **Flashcards** (Ctrl+Shift+K) are made from the labelled highlights, one per label for each case plus fill-in-the-gap cards for key quotes, and reviewed with spaced repetition (Again / Hard / Good / Easy); exportable to Anki. **Make scanned pages searchable** (Ctrl+Shift+O): offline OCR (Tesseract, built into PyMuPDF; the English data ships with the app) adds an invisible text layer to scanned pages, so select, search, cite and the brief work on them. **Export my notes**: every highlight and note grouped by label, with pages and paragraphs, as a PDF or Markdown. **Legal glossary**: 115 Latin and legal terms in plain English, offline; *Meaning* (Ctrl+D) checks it first. **Case brief with AI** (Ctrl+Shift+B): Claude reads the judgment and writes facts, issues, rules, holding, reasoning, dissent, obiter and key quotes, each linked to its page and paragraph; shows the cost first, and can be kept inside the PDF. Help → *Try the Study tools* opens a fictional sample judgment |
| Replay saved in the PDF | On save, the recording and narration are stored inside the PDF as an attached file. Reopen it later and press F5 to watch, or keep drawing to extend it. Turn off under Replay → *Save the replay inside the PDF* |
| Read aloud | Ctrl+Shift+Space (or Listen on the selection bar) reads the selection, or the whole page, aloud with the system voice (or the Piper narrator voice on Linux without speech-dispatcher) and highlights each word as it is spoken |
| Presentation mode | **F11**: full screen, one page at a time, black background, red **laser pointer** with a fading trail. ←/→, Space or click to change page; press P etc. to draw on the slide, Esc for the laser again, Esc to leave |
| Animations | Smooth zoom and scrolling, pages fade in, ripple when you add something, shrink-fade when you erase, pulsing search hits, sliding popups and toasts, marching-ants selection boxes, animated welcome screen. Turn them off under View → Animations |
| Annotate | Highlight, underline, strike-out, squiggly, sticky notes, text boxes, freehand ink. Pick a colour. Right-click an annotation to edit its comment, recolour or delete it |
| Edit | **Edit text** tool: click existing text to replace it, or click empty space to insert text. Rotate, insert or delete pages |
| Safety | Unlimited-ish undo/redo (30 steps), unsaved-changes prompt, atomic saves |
| Python | Plugins menu (from `plugins/*.py`) and a Python console (F12) that has access to the open document |

Annotations are saved into the PDF itself, so other viewers (Acrobat, browsers) can see them.

## Writing a plugin

Create `plugins/my_plugin.py`:

```python
NAME = "My plugin"
DESCRIPTION = "Shown as tooltip"
SHORTCUT = "Ctrl+Alt+M"      # optional

def run(api):
    page = api.page                       # current pymupdf.Page
    for r in page.search_for("TODO"):
        page.add_highlight_annot(r)
    api.status("done")
```

Then **Plugins → Reload plugins** (Ctrl+Shift+P). Anything a plugin changes becomes one undo step.

`api` provides:
- `doc` (the raw `pymupdf.Document`), `page`, `page_index`, `path`, `selected_text`, `color`
- `pdf`: the app's document wrapper (`add_markup`, `add_note`, `replace_span`, `annotations()` …)
- `goto_page(i)`, `open(path)`
- `message()`, `ask_text()`, `confirm()`, `show_text()`, `copy()`, `status()`, `log()`

See the [PyMuPDF docs](https://pymupdf.readthedocs.io/) for everything you can do with `doc` and `page`.

## Project layout

```
main.py              entry point
app/document.py      PDF model: rendering, annotations, editing, undo/redo, save
app/viewer.py        page view + mouse tools (select, box, highlight, paint, eraser, image…) + effects
app/animations.py    tween / fade helpers (global on/off switch)
app/popups.py        selection toolbar, dictionary card, toast
app/recorder.py      records drawing events + snapshots for the replay
app/replay.py        replay renderer, player window, MP4/GIF export (ffmpeg via imageio-ffmpeg)
app/audio.py         microphone narration, replay audio track, "hear what I said" player
app/transcribe.py    offline speech-to-text (faster-whisper) -> caption lines
app/lesson/          animated lessons: prompt.md (the AI's built-in instructions), engine.py
                     (scene, actions, timeline, checker), physics.py (exact 2D collisions),
                     geometry.py (TeX outlines via matplotlib), tts.py (offline voice),
                     handout.py (PDF handout), dialog.py (New lesson window)
app/study/           law-student tools: labels.py (case labels), cite.py (page + paragraph citations),
                     notes.py (notes export), glossary.py + glossary.json (offline legal terms),
                     brief.py (AI case brief, structured output), ocr.py (offline OCR in a worker
                     process; tessdata/eng.traineddata), flashcards.py + flashcard_view.py
                     (spaced repetition), dialogs.py (windows)
app/sidebar.py       thumbnails / outline / annotation list
app/plugins.py       plugin loader + PluginAPI
app/welcome.py       first-run tour (its animations are drawn by the lesson engine)
app/selftest.py      --selftest health check for installed copies
app/osutil.py        the few things that differ per OS (data folder, opening files, fonts)
app/readaloud.py     read aloud with the narrator voice where there is no system speech (Linux)
tools/build_windows.py  icon + sample lesson + PyInstaller + Inno Setup -> dist/PDFReader-Setup-*.exe
tools/build_linux.py    PyInstaller -> AppImage + tar.gz with install.sh
app/console.py       Python console dock
app/main_window.py   menus, toolbars, file handling
plugins/             your Python scripts
```

## Known limitations

- **Edit text** removes the original text and redraws it in the closest standard font (Helvetica, Times or Courier), because the PDF's embedded font usually can't be reused for new characters.
- Text selection works within one page at a time.
- Saving removes password protection from encrypted PDFs.
- Changes that can't be redrawn stroke by stroke (text edits, undo, page operations, plugin changes) appear as a cross-fade in the replay.
- The replay saved inside a PDF contains snapshots of the document, so it can make the file noticeably bigger for large PDFs. Turn it off under the Replay menu if that matters.
- Rotating a rectangle or ellipse turns it into a polygon (PDF rectangles can't be tilted). Text boxes and sticky notes can't be rotated.
- GIF exports have no sound.
- Transcription runs on the CPU: roughly half the length of the clip on a typical laptop. The first run needs internet to download the speech model.
- Lesson narration uses Piper's natural voices (English; each downloads once, 60–115 MB, then works offline) or the system voice (Windows speech, espeak-ng on Linux). The first build of a lesson records its narration (about a third of the lesson's length); after that it's cached. Lesson maths uses matplotlib's TeX subset: most common commands work, but not every LaTeX package.
- Speaker badges link drawings to the *current* recording. After *Start a new recording*, older drawings lose their badges.

## Roadmap

- [x] Animations
- [x] Resize / rotate handles
- [x] Voice narration in replays
- [x] Click a drawing to hear the narration, offline transcript, captions, shareable HTML
- [x] Phone app (Flutter): read, draw, highlight, save, share — first version
- [ ] Phone app: replay + narration, shapes, text, Play Store release
- [x] Animated lessons from an AI prompt (Manim-style engine, physics, voice, PDF handout)
- [x] Lessons: Generate with Claude directly, natural offline narrator voices (Piper)
- [ ] Lessons: interactive sliders while playing, templates with forms, lessons on the phone
- [x] Linux: AppImage + tar.gz installer, voices and read aloud without system services
- [x] Study tools for law students: case labels, cite with paragraph numbers, notes export, legal glossary, AI case brief
- [x] Offline OCR for scanned judgments, flashcards with spaced repetition, OSCOLA / Bluebook / Indian citations
- [ ] Selecting across pages, side-by-side view
- [ ] Built-in translation of selected text
- [ ] Selecting text across pages
- [ ] Form filling, signatures
- [ ] Tabs for multiple documents
