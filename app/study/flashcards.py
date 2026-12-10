"""Flashcards made from case-label highlights, reviewed with spaced repetition.

One card per case and label ("Harlow v Ellis: what did the court hold?" -> every Holding highlight
of that case), plus a fill-in-the-gap card for each Key quote. Making cards again after more
highlighting updates the answers but keeps each card's review history.

Scheduling is a small SM-2 variant (the method behind Anki): Again / Hard / Good / Easy. A card
answered Good comes back after 1 day, then 3, then about 2.5x longer each time; Again starts it over.
The deck lives in the app's data folder (flashcards.json), so cards from all PDFs are reviewed
together.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import date, timedelta

from .labels import NAMES

QUESTIONS = {
    "Facts": "What are the key facts?",
    "Issue": "What was the issue before the court?",
    "Rule": "What rule or test did the court apply?",
    "Holding": "What did the court hold?",
    "Reasoning": "Why did the court decide that way?",
    "Dissent / obiter": "What was said in dissent or obiter?",
}
QUOTE = "Key quote"
_STOP = set("""a an the and or but if of to in on at by for with from as is are was were be been being this that
these those it its he she they them his her their we our you your not no nor so than then there here which who
whom whose what when where why how all any each every some such only own same very can could should would may
might must shall will upon into onto over under about above below between because while also however therefore
thus""".split())


def _path() -> str:
    from ..osutil import data_dir
    return os.path.join(data_dir(), "flashcards.json")


def load() -> dict:
    try:
        with open(_path(), encoding="utf-8") as f:
            deck = json.load(f)
        if isinstance(deck.get("cards"), dict):
            return deck
    except Exception:
        pass
    return {"version": 1, "cards": {}}


def save(deck: dict) -> None:
    p = _path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(deck, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def _id(*parts: str) -> str:
    return hashlib.sha1("\x1f".join(parts).encode("utf-8")).hexdigest()[:16]


def cloze(quote: str) -> tuple[str, list[str]]:
    """Blank out the one or two most telling words (longest non-common words) of a quote."""
    words = re.findall(r"[A-Za-z][A-Za-z'-]+", quote)
    cands = sorted({w for w in words if w.lower() not in _STOP and len(w) >= 4}, key=lambda w: (-len(w), w))
    hide = cands[:2 if len(words) > 14 else 1]
    text = quote
    for w in hide:
        text = re.sub(rf"\b{re.escape(w)}\b", "_" * max(5, len(w) - 2), text, count=1)
    return text, hide


def _where(item: dict) -> str:
    s = f"p. {item['page']}"
    if item.get("para"):
        s += f", para [{item['para']}]"
    return s


def cards_from(doc, path: str | None) -> list[dict]:
    """The cards this PDF's labelled highlights make (without review history)."""
    from .cite import case_info
    from .notes import collect
    case = case_info(doc, path)["name"]
    groups = collect(doc)
    out = []
    for label in NAMES:
        items = [it for it in groups.get(label, []) if it.get("text")]
        if not items:
            continue
        if label == QUOTE:
            for it in items:
                q = " ".join(it["text"].split())
                front, hidden = cloze(q)
                if not hidden:
                    continue
                out.append({"id": _id(case, label, q), "case": case, "label": label,
                            "front": f"Complete the quote:\n\n“{front}”", "back": f"“{q}”",
                            "hidden": hidden, "where": _where(it), "page": it["index"]})
        else:
            back = "\n\n".join(f"• {' '.join(it['text'].split())}  ({_where(it)})" for it in items)
            out.append({"id": _id(case, label), "case": case, "label": label,
                        "front": QUESTIONS[label], "back": back, "where": _where(items[0]),
                        "page": items[0]["index"]})
    return out


def sync(deck: dict, doc, path: str | None) -> tuple[int, int, int]:
    """Bring this PDF's cards up to date. Returns (total for this PDF, new, removed)."""
    fresh = cards_from(doc, path)
    src = os.path.abspath(path) if path else ""
    case = fresh[0]["case"] if fresh else None
    cards = deck["cards"]
    keep = {c["id"] for c in fresh}
    removed = [k for k, c in cards.items()
               if k not in keep and ((src and c.get("path") == src) or (case and c.get("case") == case))]
    for k in removed:
        del cards[k]
    new = 0
    for c in fresh:
        old = cards.get(c["id"])
        if old is None:
            new += 1
            c.update(path=src, due=date.today().isoformat(), interval=0, ease=2.5, reps=0, lapses=0)
            cards[c["id"]] = c
        else:
            old.update({k: c[k] for k in ("case", "label", "front", "back", "where", "page", "hidden") if k in c},
                       path=src or old.get("path", ""))
    return len(fresh), new, len(removed)


def cases(deck: dict) -> list[str]:
    return sorted({c["case"] for c in deck["cards"].values()}, key=str.lower)


def due(deck: dict, case: str | None = None, today: date | None = None) -> list[dict]:
    t = (today or date.today()).isoformat()
    out = [c for c in deck["cards"].values() if c["due"] <= t and (case is None or c["case"] == case)]
    order = {n: k for k, n in enumerate(NAMES)}
    return sorted(out, key=lambda c: (c["due"], c["case"].lower(), order.get(c["label"], 99)))


GRADES = ["Again", "Hard", "Good", "Easy"]


def next_interval(card: dict, grade: str) -> tuple[int, float]:
    """(days until it's due again, new ease) for an answer."""
    iv, ease = card.get("interval", 0), card.get("ease", 2.5)
    if grade == "Again":
        return 0, max(1.3, ease - 0.2)
    if grade == "Hard":
        return max(1, round(iv * 1.2)), max(1.3, ease - 0.15)
    if grade == "Good":
        return (1 if iv == 0 else 3 if iv == 1 else round(iv * ease)), ease
    return (4 if iv == 0 else round(max(iv, 1) * ease * 1.3)), ease + 0.15     # Easy


def answer(card: dict, grade: str, today: date | None = None) -> None:
    iv, ease = next_interval(card, grade)
    card.update(interval=iv, ease=round(ease, 2), reps=card.get("reps", 0) + 1,
                due=((today or date.today()) + timedelta(days=iv)).isoformat())
    if grade == "Again":
        card["lapses"] = card.get("lapses", 0) + 1


def when(days: int) -> str:
    if days <= 0:
        return "now"
    if days < 30:
        return f"{days}d"
    if days < 365:
        return f"{round(days / 30)}mo"
    return f"{days / 365:.1f}y"


def next_due(deck: dict, case: str | None = None) -> str | None:
    ds = [c["due"] for c in deck["cards"].values() if case is None or c["case"] == case]
    return min(ds) if ds else None


def to_anki(deck: dict, case: str | None = None) -> str:
    """Tab-separated: front, back, tags. Anki: File > Import, 'Allow HTML' on."""
    import html
    rows = ["#separator:tab", "#html:true", "#tags column:3"]
    for c in deck["cards"].values():
        if case and c["case"] != case:
            continue
        front = html.escape(f"{c['case']}: {c['front']}").replace("\n", "<br>")
        back = html.escape(f"{c['back']}\n\n{c['case']}, {c['where']}").replace("\n", "<br>")
        tag = lambda s: re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")
        rows.append(f"{front}\t{back}\tChalkwise {tag(c['case'])} {tag(c['label'])}")
    return "\n".join(rows) + "\n"
