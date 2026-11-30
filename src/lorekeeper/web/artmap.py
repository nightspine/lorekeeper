"""Pictures drawn against another version of an index reach the entry they belong to (served, never stored).

An art set belongs to an edition, so every index built from that edition shares it, but a rebuild gives new entity
and anchor ids. `Mapper` maps a record's entity `target` (portrait, place, thing), its figures' entities and its
`from` anchor into the index being read, and answers a copy of the record with the stored values under `stored`.
Nothing is written. Every gate of the Reader still runs against the mapped values, so a picture can only appear
where this index's own entity and anchor are reached.

Entities: a target this index lacks is followed through the merges that were made (the kept id), else taken from the
sibling versions (other indexes of the same edition) that know the id and matched into this index with the name rules
of `merge.py`; it maps only when exactly one entity of the same type matches across all of them. Several matches,
or none, leave it as it is, so it stays hidden.

Anchors: a sibling's anchor is placed in the book (its fingerprint, then the block it resolves to) and the first
anchor of this index at or after that block is used (SPEC §3.6: unresolved means the next resolved one), so a
mapping can only under-reveal. An anchor that cannot be placed stays unknown.
"""

from __future__ import annotations

from collections.abc import Callable

from .. import merge

PERSON = "person"
ENTITY_KINDS = ("portrait", "place", "thing")


class Mapper:
    def __init__(self, doc: dict, siblings: list[dict], merged: list[tuple[str, str]] = (),
                 locate: Callable[[dict], dict[str, int | None]] | None = None,
                 chapter_of: Callable[[int], object] | None = None) -> None:
        """`doc` is the index being read; `siblings` the other indexes of its edition; `merged` (keep, drop) id pairs
        from the merge journal and the edits; `locate(doc)` gives each anchor id's block in the book (None when it
        cannot be placed), or is None when the book file is not here."""
        self.doc = doc
        self._sib, self._merged = siblings, merged     # lists, or functions that make them when first needed
        self.locate = locate
        self.chapter_of = chapter_of        # block seq -> the table-of-contents chapter that holds it (None: none)
        self.ents = {e["id"]: e for e in doc.get("entities", [])}
        self.anchors = doc.get("anchors", [])
        self.ord = {a["id"]: i for i, a in enumerate(self.anchors)}
        self.events = {e["id"]: e.get("from") for e in doc.get("events", []) if isinstance(e, dict) and "id" in e}
        self.ids = {a["id"] for a in self.anchors}
        self._ent: dict[str, str | None] = {}
        self._anc: dict[str, str | None] = {}
        self._locs: dict[int, dict] = {}
        self._mine: list[float] | None = None

    @property
    def siblings(self) -> list[dict]:
        if callable(self._sib):
            self._sib = self._sib()
        return [s for s in self._sib if s is not self.doc]

    @property
    def into(self) -> dict[str, str]:
        if callable(self._merged):
            self._merged = self._merged()
        return {drop: keep for keep, drop in self._merged}

    # ---- entities

    @staticmethod
    def _names(e: dict) -> list[str]:
        return [n["value"] for n in e.get("names", []) if isinstance(n, dict) and isinstance(n.get("value"), str)]

    def entity(self, eid) -> str | None:
        """The id in this index that `eid` (an id of another version) stands for, `eid` itself when this index has it,
        None when there is no single answer."""
        if not isinstance(eid, str):
            return None
        if eid in self.ents:
            return eid
        if eid not in self._ent:
            self._ent[eid] = self._find(eid)
        return self._ent[eid]

    def _find(self, eid: str) -> str | None:
        seen, cur = {eid}, eid
        while cur in self.into and self.into[cur] not in seen:    # an id merged away goes where it went
            cur = self.into[cur]
            seen.add(cur)
            if cur in self.ents:
                return cur
        found: set[str] = set()
        for s in self.siblings:
            theirs = next((e for e in s.get("entities", []) if e.get("id") in seen), None)
            if theirs is None:
                continue
            names, kind = self._names(theirs), theirs.get("type")
            for cand in self.ents.values():
                if cand.get("type") == kind and merge.same_names(names, self._names(cand), kind == PERSON):
                    found.add(cand["id"])
        return next(iter(found)) if len(found) == 1 else None

    # ---- anchors

    def _locations(self, doc: dict) -> dict:
        key = id(doc)
        if key not in self._locs:
            try:
                self._locs[key] = (self.locate(doc) if self.locate else None) or {}
            except Exception:
                self._locs[key] = {}
        return self._locs[key]

    def _mine_effective(self) -> list[float]:
        if self._mine is None:
            loc = self._locations(self.doc)
            eff, nxt = [float("inf")] * len(self.anchors), float("inf")
            for i in range(len(self.anchors) - 1, -1, -1):
                if loc.get(self.anchors[i]["id"]) is not None:
                    nxt = loc[self.anchors[i]["id"]]
                eff[i] = nxt
            self._mine = eff
        return self._mine

    def anchor(self, aid) -> str | None:
        if not isinstance(aid, str):
            return None
        if aid in self.ids:
            return aid
        if aid not in self._anc:
            self._anc[aid] = self._place(aid)
        return self._anc[aid]

    def _place(self, aid: str) -> str | None:
        theirs = [(s, a) for s in self.siblings for a in s.get("anchors", []) if a.get("id") == aid]
        if not theirs:
            return None
        # the same block, found by fingerprint, when one anchor of this index has it (no book file needed)
        fps = {a.get("fp") for _, a in theirs}
        if len(fps) == 1:
            same = [a["id"] for a in self.anchors if a.get("fp") == next(iter(fps))]
            if len(same) == 1:
                return same[0]
        # else the block the sibling's anchor resolves to, and the first anchor of this index at or after it
        blocks = [self._locations(s).get(a["id"]) for s, a in theirs]
        if not blocks or any(b is None for b in blocks):
            return None
        at = max(blocks)        # siblings that disagree: the latest, which can only under-reveal
        for a, loc in zip(self.anchors, self._mine_effective()):
            if loc != float("inf") and loc >= at:
                return a["id"]
        return None

    # ---- records

    def record(self, rec: dict) -> dict:
        """`rec` as this index reads it: `target` (entity kinds), `figures[].entity` and `from` mapped, the stored
        values kept under `stored` ({target?, from?, figures?}). A record this index already fits is returned as it is."""
        out, stored = rec, {}
        if rec.get("kind") in ENTITY_KINDS and isinstance(rec.get("target"), str) and rec["target"] not in self.ents:
            to = self.entity(rec["target"])
            if to is not None and to != rec["target"]:
                out = {**out, "target": to}
                stored["target"] = rec["target"]
        if isinstance(rec.get("from"), str) and rec["from"] not in self.ids:
            to = self.anchor(rec["from"])
            if to is not None:
                out = {**out, "from": to}
                stored["from"] = rec["from"]
        # An entity picture is never served from before its entry: the later of its moment and the entry's own `from`
        # (an entry of this index is revealed there), so a position between the two shows neither.
        if rec.get("kind") in ENTITY_KINDS and out.get("target") in self.ents:
            at, floor = self.ord.get(out.get("from")), self.ord.get(self.ents[out["target"]].get("from"))
            if at is not None and floor is not None and at < floor:
                stored.setdefault("from", rec["from"])
                out = {**out, "from": self.ents[out["target"]]["from"]}
        # Event ids are counters: another version's event of the same id is usually a different event. An event picture
        # is of this index's event only when its STORED `from` is an anchor here and is that event's `from`; else its
        # target is withheld (hidden), whatever a missing anchor snaps to.
        if rec.get("kind") == "event" and isinstance(rec.get("target"), str):
            if not (rec["target"] in self.events and rec.get("from") in self.ord
                    and self.events[rec["target"]] == rec["from"]):
                stored["target"] = rec["target"]
                out = {**out, "target": None}
        # A comic's panels are event ids and its captions come from them: all or nothing. They are served as stored only
        # when the comic's STORED `from` is an anchor here and every panel is an event of this index at or before it, in
        # the same table-of-contents chapter; else none is served (no `panels`, no `panelTexts`), so no caption can name
        # another event and no panel number can shift. The page itself is gated by its `from` as any picture.
        if rec.get("kind") == "comic" and isinstance(rec.get("panels"), list) and rec["panels"]:
            if not self._panels_fit(rec):
                gone = {k: rec[k] for k in ("panels", "panelTexts") if k in rec}
                stored.update(gone)
                out = {k: v for k, v in out.items() if k not in gone}
        if isinstance(rec.get("figures"), list):
            figs, changed = [], False
            for f in rec["figures"]:
                to = self.entity(f.get("entity")) if isinstance(f, dict) and f.get("entity") not in self.ents else None
                if to is not None and to != f.get("entity"):
                    figs.append({**f, "entity": to})
                    changed = True
                else:
                    figs.append(f)
            if changed:
                out = {**out, "figures": figs}
                stored["figures"] = rec["figures"]
        if stored:
            out = {**out, "stored": stored}
        return out

    def _panels_fit(self, rec: dict) -> bool:
        at = rec.get("from")
        if at not in self.ord or self.chapter_of is None:
            return False
        locs = self._locations(self.doc)
        chapter = self._chapter(locs.get(at))
        if chapter is None:
            return False
        for eid in rec["panels"]:
            ef = self.events.get(eid) if isinstance(eid, str) else None
            if ef not in self.ord or self.ord[ef] > self.ord[at] or self._chapter(locs.get(ef)) != chapter:
                return False
        return True

    def _chapter(self, seq):
        if not isinstance(seq, int):
            return None
        try:
            return self.chapter_of(seq)
        except Exception:
            return None

    def mapped(self, rec: dict) -> bool:
        return isinstance(rec.get("stored"), dict) and bool(rec["stored"])


def stored_of(rec: dict) -> dict:
    """The record as it is stored: what `Mapper.record` changed put back, `stored` gone."""
    st = rec.get("stored")
    if not isinstance(st, dict):
        return rec
    out = {k: v for k, v in rec.items() if k != "stored"}
    out.update(st)
    return out
