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
    # one-word lines are usually page numbers or headings, except a paragraph number standing alone
    # in the margin (common after OCR, which reads the number column as its own line)
    return [(w[0], w[1], w[4]) for w, n in lines.values() if n > 1 or _PARA.match(w[4])]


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


def with_citation(text: str, doc: pymupdf.Document, path: str | None, i: int, y: float,
                  style: str = "Simple") -> str:
    return cite(text, doc, path, i, y, style)[0]


# ------------------------------------------------------------------ case name, citation and styles
CASE_NAME = "chalkwise-case.json"      # the user's own case name/citation, kept inside the PDF
STYLES = ["Simple", "OSCOLA", "Bluebook", "Indian (SCC / ILI)"]
STYLE_HINTS = {
    "Simple": "“quote” (Case, p. 4, para [12])",
    "OSCOLA": "UK and many law schools: Case [2026] UKSC 1 [12]",
    "Bluebook": "US: Case v. Case, 123 F.3d 456, ¶ 12",
    "Indian (SCC / ILI)": "India: Case v. Case, (2026) 3 SCC 14, para 12",
}

# reported and neutral citations, most specific first
_CITES = [
    r"\(\d{4}\)\s+\d{1,3}\s+SCC\s+\d{1,4}",                                  # (1973) 4 SCC 225
    r"\d{4}\s+SCC\s+OnLine\s+[A-Z][A-Za-z]*\s+\d{1,6}",                      # 2021 SCC OnLine Del 123
    r"AIR\s+\d{4}\s+[A-Z][A-Za-z]*\s+\d{1,5}",                               # AIR 1950 SC 27
    r"\d{4}\s+INSC\s+\d{1,5}",                                               # 2023 INSC 512
    r"\[\d{4}\]\s+\d{1,2}\s+(?:AC|QB|KB|Ch|WLR|All\s?ER|Fam|SCR|Lloyd's\s+Rep)\s+\d{1,5}",   # [2004] 1 WLR 123
    r"\[\d{4}\]\s+(?:UKSC|UKHL|UKPC|EWCA\s+(?:Civ|Crim)|EWHC|AC|QB|KB|Ch|HCA|NZSC|SGCA|CSIH|CSOH)"
    r"\s+\d{1,5}(?:\s*\((?:Ch|QB|KB|Fam|Admin|Comm|TCC|Pat|IPEC)\))?",       # [2017] UKSC 5
    r"\d{1,4}\s+(?:U\.\s?S\.|S\.\s?Ct\.|L\.\s?Ed\.\s?2d|F\.\s?(?:2d|3d|4th)|F\.\s?Supp\.(?:\s?[23]d)?)\s+\d{1,5}",
    r"\[\d{4}\]\s+[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){0,2}\s+\d{1,5}",       # any other [2026] Name 14
]
_CITE_RE = re.compile("|".join(f"(?:{c})" for c in _CITES))
_VS = re.compile(r"\s+(?:v\.?|vs\.?|versus)\s+", re.I)
_OCR_VS = re.compile(r"(?<=[A-Z]{2})v\.?\s+(?=[A-Z]{2})")     # OCR'd 'HARLOWv ELLIS'


def detect_citation(doc: pymupdf.Document) -> str:
    """The first case citation on the first page (or two), e.g. "[2017] UKSC 5"."""
    for i in range(min(2, doc.page_count)):
        m = _CITE_RE.search(" ".join(doc[i].get_text("text", flags=_flags()).split())[:4000])
        if m:
            return " ".join(m.group(0).split())
    return ""


def _flags():
    from ..document import TEXT_FLAGS
    return TEXT_FLAGS


def _nice_case(name: str) -> str:
    """'HARLOW v ELLIS' -> 'Harlow v Ellis' (only when it was all capitals)."""
    if re.sub(r"\bv\b\.?", "", name).isupper():
        small = {"v", "of", "and", "the", "for", "in", "on", "&"}
        words = name.lower().split()
        name = " ".join(w if (k and w in small) else w.capitalize() for k, w in enumerate(words))
    return name


def detect_case_name(doc: pymupdf.Document) -> str:
    """A short 'X v Y' line near the top of the first page, if there is one."""
    if not doc.page_count:
        return ""
    lines = [" ".join(s.split()) for s in doc[0].get_text("text", flags=_flags()).splitlines()[:25]]
    lines = [s for s in lines if s]
    # each line alone, then each line joined to the next (titles often break around the "v")
    tries = lines + [f"{a} {b}" for a, b in zip(lines, lines[1:])]
    for line in tries:
        line = _OCR_VS.sub(" v ", line)
        if 5 <= len(line) <= 120 and _VS.search(line) and not line.endswith((".", ",", ";")):
            line = _CITE_RE.sub("", line).strip(" -–—,")
            if _VS.search(line):
                return _nice_case(line)
    return ""


def saved_case(doc: pymupdf.Document) -> dict:
    if CASE_NAME in doc.embfile_names():
        try:
            import json
            return json.loads(doc.embfile_get(CASE_NAME).decode("utf-8"))
        except Exception:
            pass
    return {}


def store_case(pdf, name: str, citation: str) -> None:
    """Remember the user's case name/citation inside the PDF (written on the next save)."""
    import json
    from ..document import remove_embfile
    pdf.snapshot()
    remove_embfile(pdf.doc, CASE_NAME)
    pdf.doc.embfile_add(CASE_NAME, json.dumps({"name": name, "citation": citation}).encode("utf-8"),
                        filename=CASE_NAME, desc="Case name and citation (Chalkwise)")
    pdf.modified = True


def case_info(doc: pymupdf.Document, path: str | None) -> dict:
    """{'name', 'citation', 'from'}: what the user typed, else the AI brief, else what's on the page."""
    mine = saved_case(doc)
    if mine.get("name"):
        return {"name": mine["name"], "citation": mine.get("citation", ""), "from": "you"}
    try:
        from .brief import saved as saved_brief
        b = saved_brief(doc) or {}
    except Exception:
        b = {}
    cit = b.get("citation", "")
    if not cit or cit.lower().startswith("not stated"):
        cit = detect_citation(doc)
    if b.get("case_name") and not b["case_name"].lower().startswith("not stated"):
        return {"name": b["case_name"], "citation": cit, "from": "brief"}
    name = source_name(doc, path)
    title_ok = name != (os.path.splitext(os.path.basename(path))[0] if path else "Document")
    if not (title_ok and _VS.search(name)):
        name = detect_case_name(doc) or name
    return {"name": name, "citation": cit, "from": "page"}


def _v(name: str, dot: bool) -> str:
    return _VS.sub(" v. " if dot else " v ", f" {name} ").strip()


def reference(info: dict, page: str, para: str | None, style: str) -> tuple[str, str]:
    """(plain, html) citation without the quote. The case name is italic in the html."""
    name, cit = info.get("name") or "Document", info.get("citation") or ""
    esc = __import__("html").escape
    if style == "OSCOLA":
        n = _v(name, False)
        pin = f" [{para}]" if para else (f", {page}" if cit else f", p {page}")
        tail = (f" {cit}" if cit else "") + pin + "."
    elif style == "Bluebook":
        n = _v(name, True)
        pin = f", ¶ {para}" if para else (f", {page}" if cit else f", at {page}")
        tail = (f", {cit}" if cit else "") + pin + "."
    elif style.startswith("Indian"):
        n = _v(name, True)
        pin = f", para {para}" if para else f", p. {page}"
        tail = (f", {cit}" if cit else "") + pin + "."
    else:
        n = name
        tail = f", p. {page}" + (f", para [{para}]" if para else "")
        return f"{n}{tail}", f"{esc(n)}{esc(tail)}"
    return f"{n}{tail}", f"<i>{esc(n)}</i>{esc(tail)}"


def cite(text: str, doc: pymupdf.Document, path: str | None, i: int, y: float,
         style: str = "Simple", quote: bool = True) -> tuple[str, str]:
    """(plain, html) of the quote with its citation, or the citation alone if quote is False.

    Simple keeps everything on one line. The formal styles put the citation on its own line,
    ready for a footnote."""
    esc = __import__("html").escape
    page, para = page_label(doc, i), paragraph_number(doc, i, y)
    info = case_info(doc, path)
    ref, ref_html = reference(info, page, para, style)
    if not quote:
        return ref, ref_html
    q = " ".join(text.split())
    if style == "Simple":
        return f"“{q}” ({ref})", f"“{esc(q)}” ({ref_html})"
    o, c = ("‘", "’") if style == "OSCOLA" else ("“", "”")
    return f"{o}{q}{c}\n{ref}", f"{o}{esc(q)}{c}<br>{ref_html}"
