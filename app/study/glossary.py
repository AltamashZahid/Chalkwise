"""Offline legal glossary (Latin and common-law terms in plain English)."""
from __future__ import annotations

import json
import os
import re

_TERMS: dict | None = None


def terms() -> dict:
    """{term: {"def": str, "lang": str}} with "see" entries resolved."""
    global _TERMS
    if _TERMS is None:
        with open(os.path.join(os.path.dirname(__file__), "glossary.json"), encoding="utf-8") as f:
            raw = json.load(f)
        _TERMS = {}
        for k, v in raw.items():
            if "see" in v:
                target = raw[v["see"]]
                _TERMS[k] = {"def": target["def"], "lang": target.get("lang", ""), "see": v["see"]}
            else:
                _TERMS[k] = v
    return _TERMS


def _norm(s: str) -> str:
    s = s.lower().replace("’", "'")
    s = re.sub(r"[\"“”‘()\[\],;:!?]", " ", s)
    return " ".join(s.split()).strip(" .")


def lookup(text: str) -> tuple[str, dict] | None:
    """Find a glossary term in the selected text: the whole selection, else the longest run of
    consecutive words that is a term (so "the ratio decidendi of" finds "ratio decidendi")."""
    t = terms()
    words = _norm(text).split()
    if not words:
        return None
    for n in range(min(len(words), 6), 0, -1):
        for i in range(len(words) - n + 1):
            phrase = " ".join(words[i:i + n])
            for key in (phrase, phrase + "."):
                if key in t:
                    return key, t[key]
    return None


def search(query: str) -> list[tuple[str, dict]]:
    """Terms whose name or definition contains the query (names first)."""
    q = _norm(query)
    t = terms()
    if not q:
        return sorted(t.items())
    by_name = [(k, v) for k, v in t.items() if q in k]
    by_def = [(k, v) for k, v in t.items() if q not in k and q in v["def"].lower()]
    return sorted(by_name) + sorted(by_def)
