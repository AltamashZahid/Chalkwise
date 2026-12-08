"""AI case brief: Claude reads the open judgment and writes a structured brief (facts, issues, rules,
holding, reasoning, dissent/obiter, key quotes), every point tied to the pages and paragraph
numbers it comes from. The text goes to the API with page markers; the answer is constrained to a
JSON schema (structured outputs), so it always parses. The brief can be saved inside the PDF.
"""
from __future__ import annotations

import json

import pymupdf
from PySide6.QtCore import QObject, QThread, Signal

from ..document import TEXT_FLAGS
from .cite import page_label

BRIEF_NAME = "chalkwise-brief.json"
MAX_INPUT_TOKENS = 850_000          # the models take 1M; leave room for the instructions and answer
OUTPUT_TOKENS_GUESS = 7_000         # a typical brief, for the cost estimate

SYSTEM = """You write case briefs for law students. You will receive the text of a legal document,
usually a court judgment, split into pages marked like === Page 12 ===.

Write a brief a student can rely on for revision and class:
- Use only what the document says. Never add facts, citations, judges or outcomes it does not
  contain. If something is not stated, leave that field empty or say "Not stated in the document".
- Every point cites where it comes from: the page labels exactly as they appear in the markers,
  and the paragraph numbers when the judgment numbers its paragraphs ("45." or "[45]").
- Plain, precise English. Short points (one to three sentences each). Explain Latin terms briefly
  the first time you use them.
- Distinguish the ratio decidendi (the holding and the reasoning essential to it) from obiter
  remarks, and keep dissenting or concurring opinions separate, naming the judge where stated.
- Key quotes are copied word for word from the document, short enough to use in an essay.
- If the document is not a judgment (a statute, article, contract, notes), set document_type
  accordingly and fill the fields that make sense for it (summary, rules, key quotes, significance),
  leaving the others empty.
"""

_POINT = {
    "type": "object",
    "properties": {
        "text": {"type": "string"},
        "pages": {"type": "array", "items": {"type": "string"}},
        "paras": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["text", "pages", "paras"],
    "additionalProperties": False,
}
_POINTS = {"type": "array", "items": _POINT}
SECTIONS = [
    ("facts", "Facts"),
    ("procedural_history", "Procedural history"),
    ("issues", "Issues"),
    ("rules", "Rules and law applied"),
    ("holding", "Holding (ratio)"),
    ("reasoning", "Reasoning"),
    ("separate_opinions", "Dissenting and concurring opinions"),
    ("obiter", "Obiter remarks"),
    ("key_quotes", "Key quotes"),
]
SCHEMA = {
    "type": "object",
    "properties": {
        "document_type": {"type": "string"},
        "case_name": {"type": "string"},
        "citation": {"type": "string"},
        "court": {"type": "string"},
        "date": {"type": "string"},
        "judges": {"type": "string"},
        "summary": {"type": "string"},
        **{key: _POINTS for key, _ in SECTIONS},
        "significance": {"type": "string"},
    },
    "required": ["document_type", "case_name", "citation", "court", "date", "judges", "summary",
                 *[key for key, _ in SECTIONS], "significance"],
    "additionalProperties": False,
}


# ------------------------------------------------------------------ input
def document_text(doc: pymupdf.Document, first: int, last: int) -> str:
    parts = []
    for i in range(first, last + 1):
        parts.append(f"=== Page {page_label(doc, i)} ===\n{doc[i].get_text('text', flags=TEXT_FLAGS).strip()}")
    return "\n\n".join(parts)


def text_amount(doc: pymupdf.Document, first: int, last: int) -> int:
    return sum(len(doc[i].get_text("text", flags=TEXT_FLAGS).strip()) for i in range(first, last + 1))


def estimate(chars: int, model: str) -> tuple[int, float]:
    """(input tokens, $ cost) roughly: ~4 characters per token for English."""
    from ..lesson.ai import PRICES, DEFAULT_MODEL
    tokens = chars // 4 + 1200
    pin, _, _, pout = PRICES.get(model, PRICES[DEFAULT_MODEL])
    return tokens, (tokens * pin + OUTPUT_TOKENS_GUESS * pout) / 1e6


def page_index(doc: pymupdf.Document) -> dict[str, int]:
    """Page label -> page index (first occurrence), to make the brief's page references clickable."""
    out: dict[str, int] = {}
    for i in range(doc.page_count):
        out.setdefault(page_label(doc, i), i)
    return out


# ------------------------------------------------------------------ stored brief
def saved(doc: pymupdf.Document) -> dict | None:
    if BRIEF_NAME in doc.embfile_names():
        try:
            return json.loads(doc.embfile_get(BRIEF_NAME).decode("utf-8"))
        except Exception:
            return None
    return None


def store(pdf, brief: dict) -> None:
    """Attach the brief to the open PDF (one undo step; written on the next save)."""
    pdf.snapshot()
    doc = pdf.doc
    from ..document import remove_embfile
    remove_embfile(doc, BRIEF_NAME)
    doc.embfile_add(BRIEF_NAME, json.dumps(brief, ensure_ascii=False, indent=1).encode("utf-8"),
                    filename=BRIEF_NAME, desc="Case brief made with Chalkwise")
    pdf.modified = True


# ------------------------------------------------------------------ worker
class _Cancelled(Exception):
    pass


class BriefWorker(QObject):
    status = Signal(str)
    finished = Signal(dict, float)      # brief, cost in $
    failed = Signal(str, bool)          # message, needs_key

    def __init__(self, text: str, model: str):
        super().__init__()
        self.text = text
        self.model = model
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        import anthropic
        try:
            self._run()
        except _Cancelled:
            self.failed.emit("Cancelled.", False)
        except anthropic.AuthenticationError:
            self.failed.emit("The API key was rejected. Check it in AI settings.", True)
        except anthropic.PermissionDeniedError:
            self.failed.emit("This API key isn't allowed to use that model.", True)
        except anthropic.RateLimitError:
            self.failed.emit("The AI is rate-limited right now. Wait a minute and try again.", False)
        except anthropic.APIConnectionError:
            self.failed.emit("Can't reach the AI. Check your internet connection.", False)
        except anthropic.APIStatusError as e:
            self.failed.emit(f"The AI service returned an error ({e.status_code}): {e.message}", False)
        except Exception as e:      # show it rather than crash the app
            self.failed.emit(f"{type(e).__name__}: {e}", False)

    def _run(self):
        from ..lesson import ai
        # credentials: the key saved in AI settings, else ANTHROPIC_API_KEY or an `ant auth login` profile
        try:
            client = ai._client()
        except Exception:
            self.failed.emit("Add your Anthropic API key to make case briefs.", True)
            return
        self.status.emit("Reading the judgment…")
        chars = 0
        try:
            stream_cm = client.beta.messages.stream(
                model=self.model,
                max_tokens=32000,
                thinking={"type": "adaptive"},
                output_config={"effort": "high", "format": {"type": "json_schema", "schema": SCHEMA}},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=SYSTEM,
                messages=[{"role": "user", "content": [
                    {"type": "text", "text": self.text},
                    {"type": "text", "text": "Write the case brief for this document."},
                ]}],
            )
        except TypeError as e:      # no credentials found
            if "api_key" in str(e) or "auth" in str(e).lower():
                self.failed.emit("Add your Anthropic API key to make case briefs.", True)
                return
            raise
        with stream_cm as stream:
            for piece in stream.text_stream:
                if self._cancel:
                    raise _Cancelled()
                chars += len(piece)
                if chars % 300 < len(piece):
                    self.status.emit(f"Writing the brief…  {chars:,} characters")
            final = stream.get_final_message()
        cost = ai.cost_of(self.model, final.usage)
        if final.stop_reason == "refusal":
            raise RuntimeError("The AI declined to brief this document.")
        if final.stop_reason == "max_tokens":
            raise RuntimeError("The brief was cut off because it was too long. Try a smaller page range.")
        text = "".join(b.text for b in final.content if b.type == "text")
        self.finished.emit(json.loads(text), cost)


def start(text: str, model: str, parent) -> tuple[QThread, BriefWorker]:
    thread = QThread(parent)
    worker = BriefWorker(text, model)
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    worker.finished.connect(thread.quit)
    worker.failed.connect(thread.quit)
    thread.start()
    return thread, worker


# ------------------------------------------------------------------ rendering
def to_html(brief: dict, pages: dict[str, int] | None = None, links: bool = True) -> str:
    import html as H
    pages = pages or {}

    def where(p: dict) -> str:
        bits = []
        for lab in p.get("pages", []):
            if links and lab in pages:
                bits.append(f"<a href='page:{pages[lab]}'>p. {H.escape(lab)}</a>")
            else:
                bits.append(f"p. {H.escape(lab)}")
        if p.get("paras"):
            bits.append("para " + ", ".join(f"[{H.escape(x)}]" for x in p["paras"]))
        return f" <span style='color:#6b7280; font-size:90%'>({' · '.join(bits)})</span>" if bits else ""

    out = [f"<h1 style='color:#1d3f8f; margin-bottom:2px'>{H.escape(brief.get('case_name') or 'Case brief')}</h1>"]
    meta = [brief.get(k, "") for k in ("citation", "court", "date")]
    meta = " · ".join(H.escape(m) for m in meta if m and not m.lower().startswith("not stated"))
    if meta:
        out.append(f"<p style='color:#6b7280; margin-top:0'>{meta}</p>")
    if brief.get("judges") and not brief["judges"].lower().startswith("not stated"):
        out.append(f"<p><b>Judges:</b> {H.escape(brief['judges'])}</p>")
    if brief.get("summary"):
        out.append(f"<p style='background:#eef4ff; padding:8px'>{H.escape(brief['summary'])}</p>")
    for key, title in SECTIONS:
        items = brief.get(key) or []
        if not items:
            continue
        out.append(f"<h2 style='margin-bottom:4px'>{title}</h2><ul style='margin-top:0'>")
        for p in items:
            text = H.escape(p.get("text", ""))
            if key == "key_quotes":
                text = f"<i>“{text}”</i>"
            out.append(f"<li style='margin-bottom:5px'>{text}{where(p)}</li>")
        out.append("</ul>")
    if brief.get("significance"):
        out.append(f"<h2 style='margin-bottom:4px'>Why it matters</h2><p>{H.escape(brief['significance'])}</p>")
    out.append("<p style='color:#9ca3af; font-size:85%'>Made with AI from the document's text. "
               "Check important points against the judgment before relying on them.</p>")
    return "".join(out)


def to_markdown(brief: dict) -> str:
    def where(p):
        bits = [f"p. {x}" for x in p.get("pages", [])]
        if p.get("paras"):
            bits.append("para " + ", ".join(f"[{x}]" for x in p["paras"]))
        return f" ({', '.join(bits)})" if bits else ""

    lines = [f"# {brief.get('case_name') or 'Case brief'}"]
    meta = [brief.get(k, "") for k in ("citation", "court", "date")]
    meta = " · ".join(m for m in meta if m and not m.lower().startswith("not stated"))
    if meta:
        lines.append(meta)
    if brief.get("judges"):
        lines.append(f"Judges: {brief['judges']}")
    lines += ["", brief.get("summary", ""), ""]
    for key, title in SECTIONS:
        items = brief.get(key) or []
        if items:
            lines.append(f"## {title}")
            for p in items:
                t = f"“{p['text']}”" if key == "key_quotes" else p["text"]
                lines.append(f"- {t}{where(p)}")
            lines.append("")
    if brief.get("significance"):
        lines += ["## Why it matters", brief["significance"], ""]
    return "\n".join(lines).rstrip() + "\n"


def save_pdf(brief: dict, out: str) -> None:
    story = pymupdf.Story(html=to_html(brief, links=False),
                          user_css="* { font-family: sans-serif; } body { font-size: 10.5pt; color: #1f2430; }"
                                   " h1 { font-size: 18pt; } h2 { font-size: 13pt; margin-top: 12pt; }")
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
