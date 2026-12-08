"""Export my notes: every highlight and margin note in the PDF, grouped by case label, in page order.

Outputs: Markdown text (for the clipboard or a .md file) and a clean A4 notes PDF.
"""
from __future__ import annotations

import html
from datetime import date

import pymupdf

from ..document import TEXT_FLAGS, WORD_FLAGS
from .cite import page_label, paragraph_number, source_name
from .labels import LABELS, NAMES, label_for

MARKUP = ("Highlight", "Underline", "StrikeOut", "Squiggly")
NOTES = ("Text", "FreeText")
OTHER = "Other highlights"
MY_NOTES = "My notes"


def collect(doc: pymupdf.Document) -> dict[str, list[dict]]:
    """{group: [{page, label, para, text, comment}]} in label order, then other highlights, then notes."""
    groups: dict[str, list[dict]] = {n: [] for n in NAMES}
    groups[OTHER] = []
    groups[MY_NOTES] = []
    for i in range(doc.page_count):
        page = doc[i]
        annots = sorted(page.annots(), key=lambda a: (round(a.rect.y0), a.rect.x0))
        for a in annots:
            kind = a.type[1]
            comment = (a.info.get("content") or "").strip()
            if kind in MARKUP:
                text = _markup_text(page, a)
                if not text and not comment:
                    continue
                color = (a.colors or {}).get("stroke")
                label = label_for(a.info.get("subject"), color)
                groups[label or OTHER].append({
                    "page": page_label(doc, i), "index": i, "label": label,
                    "para": paragraph_number(doc, i, a.rect.y0), "text": text, "comment": comment})
            elif kind in NOTES and comment:
                groups[MY_NOTES].append({"page": page_label(doc, i), "index": i, "label": None,
                                         "para": paragraph_number(doc, i, a.rect.y0), "text": "",
                                         "comment": comment})
    return {k: v for k, v in groups.items() if v}


def _markup_text(page: pymupdf.Page, a) -> str:
    """The words under the highlight's quads (more exact than its bounding box)."""
    v = a.vertices or []
    words = page.get_text("words", flags=WORD_FLAGS)
    picked = []
    for q in range(0, len(v) - 3, 4):
        r = pymupdf.Quad(v[q:q + 4]).rect
        for w in words:
            wr = pymupdf.Rect(w[:4])
            inter = wr & r
            if not inter.is_empty and inter.get_area() >= 0.5 * wr.get_area():
                picked.append(w)
    if not picked:
        return page.get_text("text", clip=a.rect, flags=TEXT_FLAGS).strip()
    seen, out = set(), []
    for w in sorted(picked, key=lambda w: (w[5], w[6], w[7])):
        k = (w[5], w[6], w[7])
        if k not in seen:
            seen.add(k)
            out.append(w[4])
    return " ".join(out)


def _where(item: dict) -> str:
    s = f"p. {item['page']}"
    if item.get("para"):
        s += f", para [{item['para']}]"
    return s


def to_markdown(doc: pymupdf.Document, path: str | None) -> str:
    groups = collect(doc)
    lines = [f"# Notes: {source_name(doc, path)}", ""]
    for name, items in groups.items():
        lines.append(f"## {name}")
        lines.append("")
        for it in items:
            if it["text"]:
                lines.append(f"- “{it['text']}” ({_where(it)})")
                if it["comment"]:
                    lines.append(f"  - Note: {it['comment']}")
            else:
                lines.append(f"- {it['comment']} ({_where(it)})")
        lines.append("")
    if not groups:
        lines.append("No highlights or notes yet.")
    return "\n".join(lines).rstrip() + "\n"


CSS = """
* { font-family: sans-serif; }
body { font-size: 10.5pt; color: #1f2430; }
h1 { font-size: 18pt; color: #1d3f8f; margin-bottom: 2pt; }
p.sub { color: #6b7280; font-size: 9pt; margin-top: 0; }
h2 { font-size: 12.5pt; margin-top: 14pt; margin-bottom: 4pt; padding: 3pt 6pt; }
p.q { margin: 0 0 2pt 0; }
p.w { color: #6b7280; font-size: 8.5pt; margin: 0 0 7pt 0; }
p.n { margin: 0 0 2pt 12pt; color: #374151; font-style: italic; }
"""


def save_pdf(doc: pymupdf.Document, path: str | None, out: str) -> int:
    """Write the notes as an A4 PDF. Returns how many items it contains."""
    groups = collect(doc)
    colours = {n: h for n, h, _ in LABELS}
    parts = [f"<h1>Notes: {html.escape(source_name(doc, path))}</h1>",
             f"<p class='sub'>{sum(len(v) for v in groups.values())} items &middot; made {date.today():%d %b %Y}</p>"]
    for name, items in groups.items():
        bg = colours.get(name, "#e5e7eb")
        parts.append(f"<h2 style='background-color:{bg}'>{html.escape(name)} ({len(items)})</h2>")
        for it in items:
            if it["text"]:
                parts.append(f"<p class='q'>“{html.escape(it['text'])}”</p>")
                if it["comment"]:
                    parts.append(f"<p class='n'>Note: {html.escape(it['comment'])}</p>")
            else:
                parts.append(f"<p class='q'>{html.escape(it['comment'])}</p>")
            parts.append(f"<p class='w'>{_where(it)}</p>")
    if not groups:
        parts.append("<p>No highlights or notes yet.</p>")
    story = pymupdf.Story(html="".join(parts), user_css=CSS)
    writer = pymupdf.DocumentWriter(out)
    box = pymupdf.paper_rect("a4")
    where = box + (54, 54, -54, -54)
    more = True
    while more:
        dev = writer.begin_page(box)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()
    return sum(len(v) for v in groups.values())
