"""Copy with citation: the quote plus where it came from.

Judgments usually number their paragraphs ("45." or "[45]" at the start of a line, at the left
margin). We look upwards from the start of the selection, on this page and then up to three pages
back, for the nearest such number. Page numbers use the PDF's own page labels when it has them
(so a law report's printed page "312" is used), else the page index.
"""
from __future__ import annotations

import os
import re

import pymupdf

_PARA = re.compile(r"^(?:\[(\d{1,4})\]|(\d{1,4})\.)$")


def page_label(doc: pymupdf.Document, i: int) -> str:
    try:
        label = doc[i].get_label()
    except Exception:
        label = ""
    return label or str(i + 1)


def _line_starts(page: pymupdf.Page):
    """First word of every line with more than one word: (x0, y0, text)."""
    lines: dict = {}
    from ..document import WORD_FLAGS
    for w in page.get_text("words", flags=WORD_FLAGS):
        key = (w[5], w[6])
        if key not in lines:
            lines[key] = [w, 1]
        else:
            lines[key][1] += 1
            if w[7] < lines[key][0][7]:
                lines[key][0] = w
    return [(w[0], w[1], w[4]) for w, n in lines.values() if n > 1]


def paragraph_number(doc: pymupdf.Document, i: int, y: float) -> str | None:
    """Number of the numbered paragraph that contains the point y on page i, if any."""
    for back in range(0, 4):
        p = i - back
        if p < 0:
            break
        starts = _line_starts(doc[p])
        if not starts:
            continue
        margin = min(x for x, _, _ in starts)
        cands = []
        for x, top, text in starts:
            m = _PARA.match(text)
            if m and x <= margin + 30 and (back > 0 or top <= y + 2):
                cands.append((top, m.group(1) or m.group(2)))
        if cands:
            return max(cands)[1]      # the lowest one above the selection
    return None


def source_name(doc: pymupdf.Document, path: str | None) -> str:
    title = (doc.metadata or {}).get("title", "").strip()
    if title and len(title) > 3 and not title.lower().endswith((".doc", ".docx", ".pdf")) \
            and not title.lower().startswith(("microsoft word", "untitled")):
        return title
    return os.path.splitext(os.path.basename(path))[0] if path else "Document"


def with_citation(text: str, doc: pymupdf.Document, path: str | None, i: int, y: float) -> str:
    quote = " ".join(text.split())
    where = f"p. {page_label(doc, i)}"
    para = paragraph_number(doc, i, y)
    if para:
        where += f", para [{para}]"
    return f"“{quote}” ({source_name(doc, path)}, {where})"
