"""Records what the user does to the document so it can be replayed as an animation.

Drawing actions (pen, shapes, highlights, notes, text boxes, images, moves, resizes, rotations,
erases) are stored as vector events and are re-drawn step by step during replay. Anything that
can't be re-drawn (text edits, undo, page operations, plugin changes...) is stored
as a *keyframe*: a full snapshot of the document, which the replay cross-fades to.

Voice narration is stored as audio clips (WAV bytes) with the time they started, so the
replay can play them in sync with the drawing.

The whole recording can be serialised (to_bytes / restore) and is embedded in the PDF on save.
The format is a zip of JSON + binary blobs - never pickle, because PDFs come from strangers.
"""
from __future__ import annotations

import io
import json
import time
import uuid
import zipfile
from dataclasses import dataclass, field

DRAW_KINDS = {"ink", "shape", "markup", "note", "textbox", "image"}
FORMAT_VERSION = 1


@dataclass
class Event:
    kind: str           # one of DRAW_KINDS, "move", "transform", "erase", "keyframe"
    page: int | None
    t: float            # seconds since recording started
    data: dict = field(default_factory=dict)


class Recorder:
    def __init__(self):
        self.start: bytes | None = None   # document bytes when recording began
        self.events: list[Event] = []
        # narration: {"id", "t": start time, "dur": seconds, "wav": bytes,
        #             "segments": [[start, end, text], ...] (transcript, times relative to the clip)}
        self.clips: list[dict] = []
        self.session = uuid.uuid4().hex     # tags annotations so they can be linked to this recording
        self.paused = False
        self._t0 = 0.0
        self._tracked: set[int] = set()   # xrefs of things drawn since the last keyframe

    @property
    def active(self) -> bool:
        return self.start is not None and not self.paused

    @property
    def steps(self) -> int:
        return len(self.events)

    @property
    def has_content(self) -> bool:
        return bool(self.events or self.clips)

    def now(self) -> float:
        return time.monotonic() - self._t0

    def reset(self, snapshot: bytes | None) -> None:
        self.start = snapshot
        self.events = []
        self.clips = []
        self.session = uuid.uuid4().hex
        self._tracked = set()
        self._t0 = time.monotonic()

    def _add(self, kind: str, page, /, **data) -> None:
        self.events.append(Event(kind, page, self.now(), data))

    # --- called by PdfDocument
    def drawn(self, kind: str, page: int, xref: int, /, **data) -> None:
        if self.active:
            self._add(kind, page, xref=xref, **data)
            self._tracked.add(xref)

    def can_animate(self, xrefs) -> bool:
        """True if every xref is something we recorded being drawn (so we can animate it)."""
        return self.active and all(x in self._tracked for x in xrefs)

    def moved(self, page: int, old: int, new: int, dx: float, dy: float) -> None:
        if self.active:
            self._add("move", page, old=old, new=new, dx=dx, dy=dy)
            self._retrack(old, new)

    def transformed(self, page: int, old: int, new: int, rect0, rect1=None, angle: float = 0.0) -> None:
        """Resize (rect0 -> rect1) and/or rotate (degrees, clockwise, about rect0's centre)."""
        if self.active:
            self._add("transform", page, old=old, new=new, rect0=tuple(rect0),
                      rect1=tuple(rect1) if rect1 is not None else None, angle=angle)
            self._retrack(old, new)

    def _retrack(self, old: int, new: int) -> None:
        self._tracked.discard(old)
        self._tracked.add(new)

    def erased(self, page: int, xrefs) -> None:
        if self.active:
            self._add("erase", page, xrefs=list(xrefs))
            self._tracked -= set(xrefs)

    def keyframe(self, snapshot: bytes, page: int | None = None, quiet: bool = False) -> None:
        if self.active:
            if quiet:
                self._add("keyframe", page, snapshot=snapshot, quiet=True)
            else:
                self._add("keyframe", page, snapshot=snapshot)
            self._tracked = set()

    def add_clip(self, t: float, dur: float, wav: bytes) -> dict | None:
        if self.start is not None and dur > 0.2:
            clip = {"id": uuid.uuid4().hex, "t": t, "dur": dur, "wav": wav}
            self.clips.append(clip)
            return clip
        return None

    def clip_by_id(self, cid: str) -> dict | None:
        return next((c for c in self.clips if c.get("id") == cid), None)

    def clip_at(self, t: float, lead: float = 2.0):
        """Narration around recording time t (e.g. when something was drawn).
        Returns (clip, offset seconds into the clip to start playing) or None."""
        best = None
        for c in self.clips:
            if c["t"] - 1.0 <= t <= c["t"] + c["dur"] + 1.5:
                off = min(max(0.0, t - c["t"] - lead), max(0.0, c["dur"] - 0.5))
                gap = 0 if c["t"] <= t <= c["t"] + c["dur"] else 1
                if best is None or gap < best[2]:
                    best = (c, off, gap)
        return (best[0], best[1]) if best else None

    def transcript(self) -> list[tuple[float, float, str, dict]]:
        """All transcript segments in recording time: (start, end, text, clip)."""
        out = []
        for c in sorted(self.clips, key=lambda c: c["t"]):
            for a, b, text in c.get("segments") or []:
                out.append((c["t"] + a, c["t"] + b, text, c))
        return out

    # ------------------------------------------------------------ persistence
    def to_bytes(self) -> bytes:
        blobs: dict[str, bytes] = {}

        def enc(v):
            if isinstance(v, (bytes, bytearray)):
                name = f"b{len(blobs)}"
                blobs[name] = bytes(v)
                return {"$blob": name}
            if isinstance(v, dict):
                return {k: enc(x) for k, x in v.items()}
            if isinstance(v, (list, tuple)):
                return [enc(x) for x in v]
            return v

        manifest = {
            "version": FORMAT_VERSION,
            "session": self.session,
            "start": enc(self.start),
            "events": [{"kind": e.kind, "page": e.page, "t": e.t, "data": enc(e.data)} for e in self.events],
            "clips": [enc(c) for c in self.clips],
        }
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("replay.json", json.dumps(manifest))
            for name, data in blobs.items():
                # PDFs and PNGs are already compressed; WAV audio isn't
                z.writestr(name, data, zipfile.ZIP_STORED if data[:4] in (b"%PDF", b"\x89PNG") else zipfile.ZIP_DEFLATED)
        return buf.getvalue()

    def restore(self, blob: bytes, current: bytes) -> bool:
        """Load a recording saved by to_bytes(). `current` is the document as it is now; a quiet
        keyframe of it is appended so new drawing continues cleanly from there."""
        try:
            with zipfile.ZipFile(io.BytesIO(blob)) as z:
                manifest = json.loads(z.read("replay.json"))
                if manifest.get("version") != FORMAT_VERSION:
                    return False

                def dec(v):
                    if isinstance(v, dict):
                        if set(v) == {"$blob"}:
                            return z.read(v["$blob"])
                        return {k: dec(x) for k, x in v.items()}
                    if isinstance(v, list):
                        return [dec(x) for x in v]
                    return v

                start = dec(manifest["start"])
                events = [Event(str(e["kind"]), e["page"], float(e["t"]), dec(e["data"])) for e in manifest["events"]]
                clips = [dec(c) for c in manifest.get("clips", [])]
        except (zipfile.BadZipFile, KeyError, ValueError, TypeError):
            return False
        if not isinstance(start, bytes):
            return False
        for c in clips:
            c.setdefault("id", uuid.uuid4().hex)
        self.start, self.events, self.clips = start, events, clips
        self.session = str(manifest.get("session") or uuid.uuid4().hex)
        last = max([e.t for e in events] + [c["t"] + c["dur"] for c in clips] + [0.0])
        self._t0 = time.monotonic() - (last + 1.0)   # new events continue after the old ones
        self._tracked = set()
        # xrefs change when a file is saved, so mark a fresh starting point for new drawings
        was_paused, self.paused = self.paused, False
        self.keyframe(current, quiet=True)
        self.paused = was_paused
        return True
