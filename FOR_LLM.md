# Chalkwise: guide for AI assistants

This file is written for an AI assistant (ChatGPT, Claude, Gemini, etc.). A person has given it to you so you
can help them **install** Chalkwise and **learn its features**. Everything below is accurate for version 0.2.0.
If something isn't described here, assume the app doesn't do it.

## How to help the person

- **Ask first:** which operating system they use (Windows or Linux) and, on Linux, which distribution and
  version (e.g. Ubuntu 24.04, Linux Mint 22, Fedora 41). On Linux, also ask whether they want to use the
  terminal or prefer clicking.
- Give **one step at a time** and wait for them to confirm before the next one. Many users are not technical.
- When you give a terminal command, say what it does in plain words, and tell them how to open a terminal
  (Ubuntu/Mint: press Ctrl+Alt+T).
- When they report an error, ask them to copy the exact message. Match it against
  [Troubleshooting](#troubleshooting).
- Don't promise features listed under [What it can't do yet](#what-it-cant-do-yet).
- The app's window title still says **"PDF Reader"** in places. It is the same app as **Chalkwise**.

## What Chalkwise is

A desktop PDF reader for **Windows and Linux** that combines reading, highlighting and note-taking with study
tools, especially for **law students**:
- Colour-coded case labels.
- Copy-with-citation that finds paragraph numbers, in Simple, OSCOLA, Bluebook or Indian (SCC/ILI) style.
- Flashcards made from those highlights, with spaced repetition.
- Offline OCR that makes scanned judgments searchable.
- Notes export.
- An offline legal glossary.
- An AI case brief.

It also has drawing tools, recorded replays with voice narration, and AI-made animated lessons, which are
mainly for teachers. Annotations are saved inside the PDF itself, so other PDF readers can see them too.
Source code: https://github.com/AltamashZahid/Chalkwise

---

## Installation

Ready-made downloads are on the Releases page:
**https://github.com/AltamashZahid/Chalkwise/releases/latest**

Scroll down to **Assets** and click one file to download it:

| Their computer | File to download | Then follow |
|---|---|---|
| Linux, wants the simplest way | `Chalkwise-0.2.0-x86_64.AppImage` | Linux option 1 |
| Linux, wants it in the app menu | `chalkwise-0.2.0-linux-x86_64.tar.gz` | Linux option 2 |
| Windows | `PDFReader-Setup-0.2.0.exe` | Windows |

Ignore the "Source code (zip / tar.gz)" links there: those are for developers (option 3). If someone sent
them one of these files directly, that's the same file. Ask which computer they use, and if they're
unsure whether it's 64-bit Intel/AMD or ARM, have them run `uname -m` (`x86_64` is the right one).

### Linux, option 1: the AppImage (one file, easiest)

File name: `Chalkwise-0.2.0-x86_64.AppImage` (about 380 MB). It works on most 64-bit Intel/AMD distributions.
It will not work on ARM computers such as a Raspberry Pi.

Clicking way:
1. Save the file somewhere permanent, e.g. a folder called `Apps` in their home folder.
2. Right-click the file → **Properties** → **Permissions** → tick **Allow executing file as program** (the
   wording varies slightly between desktops).
3. Double-click the file.

Terminal way:
```
chmod +x ~/Downloads/Chalkwise-0.2.0-x86_64.AppImage
~/Downloads/Chalkwise-0.2.0-x86_64.AppImage
```

If nothing happens, or there is an error mentioning **FUSE** or `libfuse.so.2`, they have two options:
- Run it with `--appimage-extract-and-run` added at the end of the command, or
- Install FUSE support: `sudo apt install libfuse2t64` (Ubuntu 24.04 and newer), or `sudo apt install libfuse2`
  (older Ubuntu, Mint, Debian). On Fedora: `sudo dnf install fuse fuse-libs`.

An AppImage does not add itself to the app menu. For a menu entry, use option 2.

### Linux, option 2: the .tar.gz with the installer script (adds a menu entry)

File name: `chalkwise-0.2.0-linux-x86_64.tar.gz`. It installs for the current user only and needs no
administrator password.
```
cd ~/Downloads
tar -xzf chalkwise-0.2.0-linux-x86_64.tar.gz
cd chalkwise-0.2.0
./install.sh
```

After this, **Chalkwise** appears in the app menu, and in right-click → *Open with* for PDF files. The
script installs:
- the app into `~/.local/opt/chalkwise`;
- a `chalkwise` command into `~/.local/bin`;
- a menu entry and an icon.

The downloaded folder can be deleted afterwards. To remove the app, run `./install.sh --uninstall` from the
same folder (unpack the archive again first if it was deleted).

### Linux, option 3: from source (needs a terminal)

Needs Python 3.10 or newer and about 1.5 GB of free space. The libraries are a large download, about 1 GB.
```
sudo apt install git python3-venv          # Ubuntu/Mint/Debian (Fedora: sudo dnf install git python3)
git clone https://github.com/AltamashZahid/Chalkwise.git
cd Chalkwise
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
./run.sh
```
To start it again later: `cd Chalkwise && ./run.sh`. To update: `git pull`, then run the `pip install` line
again.

### Optional Linux packages (recommended)

The app works without these. Each one adds something:

| Package (Ubuntu/Mint/Debian name) | What it adds | If it's missing |
|---|---|---|
| `libxcb-cursor0` | Needed by the app's graphics toolkit (Qt) on **X11** desktops (Linux Mint Cinnamon, Xfce, older setups) | On X11 the app **won't start**; error mentions `xcb` platform plugin. Wayland desktops (default Ubuntu) don't need it |
| `libpulse0` | Sound: read aloud, narration, voices | App runs silently; it says "Sound is off" |
| `speech-dispatcher` | Read aloud with the desktop's own voice | Read aloud uses the built-in natural voice instead (downloads once, ~60 MB) |
| `espeak-ng` | A quick fallback voice for lessons when offline | Only matters if the natural voice can't be downloaded |
| `gnome-keyring` or KWallet | Stores the AI key in the system keyring | Key is stored in a private file only the user can read |

One command for all of them on Ubuntu 24.04+:
`sudo apt install libxcb-cursor0 libpulse0 speech-dispatcher espeak-ng`

### Windows

- **Installer** (`PDFReader-Setup-0.2.0.exe`, about 230 MB): double-click it and follow the steps. No
  administrator rights are needed. If Windows SmartScreen warns "Windows protected your PC", click
  **More info** → **Run anyway**; the installer is not code-signed yet. It adds Start menu and desktop
  shortcuts, and can add "Open with" for PDFs. Uninstall from Settings → Apps.
- **From source:** install Python 3.10+ from python.org, then in a terminal in the project folder:
  ```
  python -m venv .venv
  .venv\Scripts\pip install -r requirements.txt
  run.bat
  ```

### Checking that everything works

A built-in health check covers maths rendering, lessons, PDF writing, voices, study tools, speech-to-text,
the AI client and video export, and writes a report:
- AppImage: `./Chalkwise-0.2.0-x86_64.AppImage --selftest ~/chalkwise-report.txt`
- Installed with `install.sh`: `~/.local/bin/chalkwise --selftest ~/chalkwise-report.txt`
- From source: `.venv/bin/python main.py --selftest report.txt`
- Windows installed: `"PDF Reader.exe" --selftest report.txt`

Each line says OK, SKIP (an optional part is missing, with the fix) or FAIL (with details).

---

## First steps

1. **Open a PDF:** File → Open (Ctrl+O), drag a PDF onto the window, or right-click a PDF → Open with →
   Chalkwise.
2. On first launch, a short animated welcome tour appears (Help → Welcome tour shows it again).
3. **Law students:** Help → **Try the Study tools on a sample judgment** opens a short fictional judgment with
   a tips card. It's the fastest way to learn the study features.
4. **Save** with Ctrl+S. Highlights and notes are written into the PDF file itself.

---

## Features

### Reading

| What | How |
|---|---|
| Scroll and zoom | Mouse wheel scrolls; Ctrl+wheel or Ctrl +/− zooms; Ctrl+1 fits width, Ctrl+2 fits page, Ctrl+0 actual size |
| Move between pages | Ctrl+PageUp / Ctrl+PageDown, the arrows in the toolbar, or type a page number in the toolbar box |
| Sidebar (F4) | Tabs: **Pages** (thumbnails), **Outline** (the PDF's table of contents, clickable), **Annotations** (every highlight and note, click to jump), **Narration** (transcripts of voice recordings) |
| Night mode | Ctrl+M (dark pages, easier on the eyes) |
| Recent files | File → Open recent |
| Presentation mode | F11: full screen, one page at a time, ←/→ to change page, red laser pointer, Esc to leave |

### Search

| What | How |
|---|---|
| Find words in the whole PDF | **Ctrl+F** opens the find bar. Type and press **Enter** for the next match, **Shift+Enter** for the previous one; the bar also has Prev / Next / Close buttons. All matches are highlighted and the bar shows "X of Y" (or "No matches"). Not case-sensitive. If text is selected when pressing Ctrl+F, it is searched |
| Search highlights and notes | Sidebar → **Annotations** tab lists them all with their text and page; click one to jump |
| Search the glossary | Study → Legal glossary (Ctrl+Shift+G): search terms *and* meanings (e.g. "consent" finds *volenti non fit injuria*) |
| Search spoken narration | Sidebar → **Narration** tab has a search box over the transcript |
| Search the web | Select text → **Web** on the selection bar |

Search only finds real text. A scanned PDF (pictures of pages) has none until it's run through
**Study → Make scanned pages searchable** (see Study tools below); after that, search works.

### Selecting text and the selection bar

- **Drag** over text to select it, or **double-click** a word. **Box** tool (B) or **Alt+drag** selects a
  rectangle of text, e.g. one column.
- A small **selection bar** appears above the selection: **Copy · Highlight · Label · Underline · Strike ·
  Meaning · Cite · Listen · Web**.
- Selection works within one page at a time.

### Study tools (Study menu), made for law students

| Feature | How to use it | What you get |
|---|---|---|
| **Case labels** | Select text → **Label** on the selection bar, or Study → Highlight as, or **Alt+1 … Alt+7** | Colour highlights with a meaning: **Alt+1 Facts** (blue), **Alt+2 Issue** (orange), **Alt+3 Rule** (purple), **Alt+4 Holding** (green), **Alt+5 Reasoning** (yellow), **Alt+6 Dissent / obiter** (pink), **Alt+7 Key quote** (teal). The label is saved inside the PDF |
| **Copy with citation** | Select a passage → **Cite** on the selection bar, or **Ctrl+Shift+C** | The quote with its source, page and paragraph, ready to paste into an essay: *"Damages should be reduced by 20 per cent." (Harlow v Ellis, p. 2, para [12])*. It finds the judgment's paragraph numbers ("12." or "[12]") itself, and uses the printed page numbers if the PDF has them |
| **Export my notes** | Study → **Export my notes as PDF…**, or **Copy my notes as text** | Every highlight and sticky note, grouped by label (Facts, Issue, Holding…), in page order, each with page and paragraph. The text version is Markdown and pastes cleanly into Word, Google Docs or Notion |
| **Legal glossary** | Select a term → **Meaning** (Ctrl+D); or Study → **Legal glossary…** (Ctrl+Shift+G) to browse | Plain-English meanings of 115 Latin and legal terms (*ratio decidendi*, *obiter dictum*, *res judicata*, *volenti*, *duty of care*, *estoppel*…). Works **offline**. For other words, Meaning falls back to an online English dictionary (needs internet) |
| **Citation style** | Study → **Citation style** → Simple / OSCOLA / Bluebook / Indian (SCC / ILI) | Changes what Cite copies. Simple: *"…" (Harlow v Ellis, p. 2, para [12])*. The formal styles put the quote on one line and a footnote-ready citation on the next, e.g. OSCOLA *Harlow v Ellis [2026] UKSC 5 [12].*, Bluebook *Harlow v. Ellis, 123 F.3d 456, ¶ 12.*, Indian *Harlow v. Ellis, (2026) 3 SCC 14, para 12.* In Word or Google Docs the case name pastes in italics. The app reads the case name and citation from the first page (or the AI brief); fix them in Study → Citation style → **Case name and citation…** (saved in the PDF) |
| **Copy citation only** | Select a passage → **Ctrl+Alt+C** | Just the reference, for a footnote |
| **Flashcards** | Study → Flashcards → **Review flashcards…** (Ctrl+Shift+K) | Made automatically from case-label highlights: one card per label for each case ("Harlow v Ellis: What did the court hold?" → all Holding highlights, with paragraphs) and a fill-in-the-gap card for each Key quote. Space shows the answer; grade it 1 Again, 2 Hard, 3 Good, 4 Easy. Cards you know come back after longer gaps (1 day, 3 days, about a week…), ones you miss come back the same session. Cards from every PDF are reviewed together; pick one case or all. "Open in the PDF" jumps to the passage. **Export flashcards for Anki…** writes a file Anki can import |
| **Make scanned pages searchable (OCR)** | Study → **Make scanned pages searchable (OCR)…** (Ctrl+Shift+O). The app also suggests it when a scanned PDF is opened | Recognises the text of scanned pages **offline and free** (Tesseract, English; about 2–3 seconds a page) and lays it invisibly over the page image. The page looks the same, but now select, search, highlight, Cite, notes, flashcards and the AI brief all work. Save (Ctrl+S) to keep it; Ctrl+Z undoes it. Accuracy is very good on clean printed scans; blurry, tilted or stamped pages can have wrong words, so check quotes before using them |
| **Case brief with AI** | Study → **Case brief with AI…** (Ctrl+Shift+B) | See [AI features](#ai-features-optional-need-an-anthropic-account) |

Suggested workflow for a judgment: if it's a scan, run Make scanned pages searchable first. Read it and label
the key passages (Alt+1–7). Pick the citation style their course uses once, then use Cite when quoting. Look up
unfamiliar terms with Meaning. Study → Export my notes gives a revision sheet grouped by Facts, Issue, Holding
and the rest, and Study → Flashcards → Review (Ctrl+Shift+K) turns the same highlights into exam practice; a
few minutes a day is the intended use.

### Marking up and editing

| Tool (toolbar, shortcut) | Use |
|---|---|
| Highlight (Y), Underline (U), Strike (K) | Drag over text |
| Note (N) | Click to place a sticky note; type a comment |
| Text box (T) | Drag a box to type text on the page |
| Edit text (E) | Click existing text to replace it (redrawn in the closest standard font) |
| Select (V) | Click a drawing, note or image to move it, resize with the handles, rotate with the top knob; Del deletes |
| Right-click an annotation | Edit its comment, change colour, delete |
| Colour | The colour button / palette in the toolbar sets the colour for new markup |
| Undo / Redo | Ctrl+Z / Ctrl+Y (30 steps) |
| Pages | Page menu: rotate (Ctrl+R / Ctrl+Shift+R), insert a blank page, delete a page |

Drawing tools: Pen (P), Marker (M), Line (L), Arrow (A), Rectangle (R), Ellipse (O), Eraser (X), Image (I),
plus Ctrl+V to paste an image. Ctrl+N opens a blank page to draw on.

### Read aloud

Select text (or nothing, to read the whole page) and press **Ctrl+Shift+Space**, or **Listen** on the
selection bar. Each word is highlighted as it is spoken. Press Esc or Listen again to stop.
- **Windows:** uses the Windows voice.
- **Linux:** uses the desktop voice if `speech-dispatcher` is installed. Otherwise it uses the built-in natural
  voice, which downloads once (about 60 MB) and then works offline.
- English only.

### AI features (optional, need an Anthropic account)

Everything above works without AI and offline. Two features use Claude, Anthropic's AI, through the user's
own account. They are paid per use, typically a few cents to about a dollar per document.

**Setting up access (once).** Give these two options in this order:
1. If the user has Anthropic's `ant` command-line tool: `ant auth login` signs in through the browser, and
   the app picks it up automatically.
2. Otherwise, an API key:
   - Create an account at https://console.anthropic.com and add credit under Billing.
   - Create a key under Settings → API keys.
   - In the app, open **Lesson → AI settings (key, model, voice)…**, paste the key and Save.

The key is stored in the system keyring (Windows Credential Manager, GNOME Keyring or KWallet), or in a
private file on Linux without a keyring. It is only ever sent to Anthropic. The AI settings window also
chooses the model: Claude Opus 5.5 (best, default), Sonnet 5.5 (cheaper) or Haiku 5.5 (cheapest).

**Case brief with AI** (Study menu, Ctrl+Shift+B):
1. Choose the page range. The window shows the estimated **cost before anything is sent**.
2. Press **Make the brief**. It takes one to three minutes.
3. The brief has: case name, citation, court, judges, a short summary, Facts, Procedural history, Issues,
   Rules and law applied, Holding (ratio), Reasoning, Dissenting and concurring opinions, Obiter remarks, Key
   quotes and Why it matters.
4. Every point shows its pages and paragraph numbers; **click a page reference to jump there**.
5. Buttons: Copy as text, Save as Markdown, Save as PDF, **Keep it in this PDF** (it then reopens with
   Study → Case brief; save the PDF with Ctrl+S to keep it), Make a new one.

The AI is told to use only what the document says, but it can still make mistakes. Check important points
against the judgment. A scanned PDF has to go through Make scanned pages searchable before it can be briefed.

**Animated lessons** (Lesson menu): type a topic and the app makes a narrated, animated explainer in the
style of 3Blue1Brown. This is mainly for maths and science teaching. Without a key, *Copy prompt instead*
lets the user paste the request into any AI chat and paste the answer back.

### Replay, narration and sharing (mainly for teachers)

- Everything drawn or highlighted is recorded; the status bar shows "● REC". **F5** replays it as an
  animation. Export it as MP4 or GIF, or as a single web page with captions.
- **F6** records the user's voice while they mark up the page. Speech is turned into a searchable transcript
  offline; the speech model downloads once, about 145 MB.
- The recording is stored inside the PDF on save. To stop that: Replay → untick *Save the replay inside the
  PDF*. To pause recording: Replay → Pause recording.

### For tinkerers

Python plugins in the `plugins/` folder (Plugins menu), and a Python console (F12) with access to the open
PDF. See README.md.

---

## Where things are stored

| What | Linux | Windows |
|---|---|---|
| Settings | `~/.config/PdfReader/PdfReader.conf` | Registry (`HKCU\Software\PdfReader\PdfReader`) |
| Voices, caches, speech model | `~/.local/share/chalkwise/` (speech model in the Hugging Face cache) | `%LOCALAPPDATA%\PDFReader\` |
| AI key | System keyring, or `~/.local/share/chalkwise/anthropic-key` | Windows Credential Manager |
| The user's highlights, notes, labels, brief | Inside their own PDF file (after Ctrl+S) | Same |

---

## Troubleshooting

| Symptom / error | Cause and fix |
|---|---|
| `Could not load the Qt platform plugin "xcb"` or `libxcb-cursor.so.0` | X11 desktop missing a library: `sudo apt install libxcb-cursor0` |
| AppImage does nothing when double-clicked | Not marked executable (see option 1, step 2), or FUSE missing: run with `--appimage-extract-and-run` or install `libfuse2t64` / `libfuse2` |
| `Permission denied` when running the AppImage or `install.sh` | `chmod +x <file>` |
| `chalkwise: command not found` after install.sh | `~/.local/bin` isn't on PATH. Use the app menu entry, or log out and back in, or run `~/.local/bin/chalkwise` |
| "Sound is off: install the PulseAudio client library" | `sudo apt install libpulse0` |
| Read aloud says it's downloading a voice | Normal the first time on Linux without speech-dispatcher; wait about a minute (needs internet once) |
| Can't select or highlight text; search finds nothing | The PDF is a scan (images only). Run Study → **Make scanned pages searchable** (Ctrl+Shift+O), then save |
| Recognised (OCR) text has wrong words | The scan is blurry, tilted or low-resolution. A cleaner copy (e.g. from the court website or a law database) gives better results. Always check OCR'd quotes against the page image |
| Cite shows the file name instead of the case name, or no citation | Study → Citation style → **Case name and citation…** and type them once; they're saved in the PDF |
| Flashcards window says there are no cards | Cards are made from case-label highlights only (Alt+1–7), not plain yellow highlights |
| Selection stops at the end of a page | Selection works one page at a time; select the rest on the next page |
| Case brief: "Add your Anthropic API key" | Set up AI access (see AI features) |
| Case brief: "The API key was rejected" / "isn't allowed to use that model" | Key mistyped, revoked, or the account has no credit; check console.anthropic.com, or pick another model in AI settings |
| Case brief: "too many tokens" / pages greyed out | Document too long for one brief; choose a smaller page range |
| Meaning: "Couldn't reach the dictionary" | No internet; legal glossary terms still work offline |
| `python3 -m venv` fails on Ubuntu | `sudo apt install python3-venv` |
| `pip install` is very slow | Normal: about 1 GB of libraries (speech-to-text, voices, maths). Let it finish |
| Something else | Run the self-test (see above) and read its FAIL lines |

---

## What it can't do yet

Don't tell the user these exist:
- **OCR in other languages or of handwriting**: OCR is English only and for printed text.
- **Selecting text across two pages** at once.
- **Tabs** or **side-by-side** viewing of two documents.
- **Translation**, form filling, digital signatures.
- **Voices or narration in languages other than English.** The interface is English only.
- **Phone:** the Android app (in `mobile/`) only reads, draws and highlights; it has no study tools or AI.
- **No macOS build:** running from source may work but is untested.
- **No automatic updates:** download the new version, or `git pull` when running from source.
- **AI features need internet and a paid Anthropic account;** everything else works offline.
