# PDF Reader — mobile (Flutter)

The phone edition of the desktop PDF Reader. It works fully offline and saves drawings as normal PDF
ink annotations, so a PDF moves freely between phone and PC:

- PDFs drawn on the phone open in the desktop app, which can select, move, erase and replay them.
- PDFs from the desktop app open on the phone with their drawings, and the embedded voice replay
  is kept when the phone saves.

## What works now (v0.1)

| | |
|---|---|
| Library | Your PDFs, with thumbnails, kept inside the app (offline). Long-press a PDF to share, rename or remove it |
| Read | Smooth scrolling and zooming, with a page counter that appears while you scroll |
| Pen / highlighter | One finger draws and two fingers zoom/pan. Tap the active tool again for colours and thickness |
| Eraser | Removes unsaved strokes, which shrink and fade away |
| Undo / redo, save | The save button shows a dot when there are unsaved changes. Leaving with unsaved changes asks first |
| Share / save a copy | Uses Android's share sheet, or saves a copy anywhere on the phone |

Not yet: erasing strokes that were already saved, replay and narration, text boxes, shapes, Play Store release.

## Build

The tools are installed in `D:\dev` (Flutter, JDK 17, Android SDK), and the PATH is set for your user account.

```
cd mobile
flutter build apk --release        # -> build/app/outputs/flutter-apk/app-release.apk
flutter run                        # with a phone plugged in (USB debugging on) or the emulator running
```

Emulator: `D:\dev\android-sdk\emulator\emulator.exe -avd testphone`. Close it before building on a
16 GB PC; Gradle and the emulator together run out of memory.

Notes:
- `android/gradle.properties` limits Gradle to 2 GB of memory and turns off Kotlin incremental builds.
  Incremental builds break when the project (D:) and the pub cache (C:) are on different drives.
- The release APK is currently signed with the debug key. That's fine for installing by hand, but the
  Play Store needs a real upload key (to set up later).

## Code

```
lib/main.dart        app, theme, library (home) screen
lib/editor.dart      viewer + drawing input (1 finger draws, 2 fingers zoom), save/share
lib/toolbar.dart     animated tool dock, palette, save button, page chip
lib/ink.dart         strokes in PDF coordinates, undo/redo, eraser fade, painter
lib/pdf_writer.dart  writes strokes into the PDF as Ink annotations through PDFium (pdfrx)
lib/library.dart     the app's PDF storage
```
