"""Generate samples/sample.pdf so there is something to try the reader on."""
import os

import pymupdf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOREM = (
    "Portable Document Format files store text, fonts and graphics in a fixed layout. "
    "This reader renders pages with MuPDF, lets you select and copy text, highlight, "
    "underline and strike out passages, add sticky notes, text boxes and freehand ink, "
    "and even replace words directly on the page. Everything you change can be undone "
    "with Ctrl+Z and saved back into the PDF so other viewers can see your annotations. "
)

CHAPTERS = [
    ("Getting started", "Open a file with Ctrl+O or drag it onto the window. "),
    ("Annotating", "Pick the Highlight tool (Y) and drag across a sentence. "),
    ("Editing text", "Choose Edit text (E) and click on any word in this paragraph. "),
    ("Python plugins", "Drop a .py file in the plugins folder and reload with Ctrl+Shift+P. "),
]


def main():
    doc = pymupdf.open()
    toc = []
    for n, (title, intro) in enumerate(CHAPTERS, 1):
        page = doc.new_page(width=595, height=842)
        page.insert_text((60, 90), f"{n}. {title}", fontsize=24, fontname="hebo", color=(0.1, 0.2, 0.5))
        page.insert_textbox(pymupdf.Rect(60, 120, 535, 780), intro + LOREM * 4, fontsize=12, fontname="tiro",
                            lineheight=1.4)
        toc.append([1, title, n])
    doc.set_toc(toc)
    out = os.path.join(ROOT, "samples", "sample.pdf")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    doc.save(out)
    print("wrote", out)


if __name__ == "__main__":
    main()
