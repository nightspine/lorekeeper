"""Editing indexes by hand: add, change and delete entries, with the same undo journal as merges.

A person is the second author of every index built here. They can write one from scratch
(`blank`), fix what the model produced (`apply`), and have their edits survive a rebuild
(`reapply`). Every change is one journal entry (`Identity._commit`) that `undo` reverts, and is also
recorded in a sidecar keyed by the edition's text hash (`edits/<textHash>.json`) so that a new build of
the same book gets the same edits applied again, by id where the id survived and by text otherwise.

The rules a person's wording must keep are the generator's own (`check_wording`): no hindsight, no
"now"-style descriptions, no tie word the cited passage never uses, no 9+ words copied from the book,
and the spec's length limits. Anchors are never typed: an edit names a paragraph (`seq`) and the server
picks the first paragraph at or after it that can carry an anchor (6+ words, unique fingerprint).
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import threading
from bisect import bisect_left
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .. import anchors as anchors_mod
from .. import epub, generate, merge, text, validate
from ..generate import slug

TYPES = ("person", "creature", "place", "group", "object", "concept", "term")
NAME_KINDS = ("primary", "alias", "title", "nickname", "descriptive")
BASES = ("stated", "inferred")
SCOPES = ("story", "chapter")
EVENT_KINDS = ("turn", "minor")   # how much an event drives the story; absent = an ordinary development
RELATION_KINDS = generate.RELATION_KINDS   # what sort of tie a relation is; absent = not said
# Spec length limits (SPEC.md §6.3), with how the message names each kind of text.
LIMITS = {"detail": (280, "a detail"), "profile": (800, "a description"), "event": (280, "an event"),
          "label": (80, "a connection"), "name": (120, "a name"), "story": (1200, "a story recap"),
          "chapter": (2000, "a chapter recap"), "title": (120, "a chapter title"), "setting": (120, "a setting")}
MAX_PASSAGE = 60   # paragraphs either side in one passage request


ARC_READ_ONLY = "book arcs are written from the events and can't be edited by hand; edit the events and rebuild, or run lorekeeper arcs"


class EditError(ValueError):
    """A malformed or impossible edit (HTTP 400)."""


class NoChange(EditError):
    """The edit would change nothing (it already holds); a rebuild counts it as applied."""


class WordingError(ValueError):
    """Text that breaks a content rule (HTTP 422, code "wording")."""


def _norm(s) -> str:
    return " ".join(str(s or "").split()).casefold()


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _q(s: str) -> str:
    return f"“{s}”"


def check_wording(kind: str, s: str, cited: str | None = None, shingles: set | None = None) -> None:
    """Raise WordingError when `s` breaks a content rule for text of this `kind` (a LIMITS key).
    `cited` is the text of the paragraphs the item cites (tie words must appear in it) and
    `shingles` the book's word runs (`text.shingles`); both checks are skipped when not given."""
    limit, noun = LIMITS[kind]
    if len(s) > limit:
        raise WordingError(f"Too long: {noun} is at most {limit} characters")
    if kind in ("name", "title"):
        return
    if kind == "setting" and len(s.split()) > generate.MAX_SETTING_WORDS:
        raise WordingError(f"Too long: a setting is at most {generate.MAX_SETTING_WORDS} words, like “the deck of the Demeter”")
    m = generate.HINDSIGHT.search(s)
    if m:
        raise WordingError(f"Reads with hindsight ({_q(m.group(0))}): describe what a reader knows at this point.")
    if kind == "profile":
        m = generate.MOMENTARY.search(s)
        if m:
            raise WordingError(f"Describes a moment ({_q(m.group(0))}): a description says who they are, not where the story is.")
    if cited is not None and kind in ("detail", "profile", "label"):
        tie = generate.unsupported_tie(s, cited)
        if tie:
            raise WordingError(f"Says {_q(tie)}, but the passage never does. Cite a paragraph that states the tie, or leave it out.")
    if shingles is not None:
        runs = text.copied_runs(s, shingles, generate.MAX_COPY)
        if runs:
            raise WordingError(f"Quotes {generate.MAX_COPY} or more words in a row from the book: {_q(runs[0])}. Put it in your own words.")


class _Ctx:
    """One edit's working set: the group's documents, the edited index and its book."""

    def __init__(self, items: list[dict], docs: list[dict], i: int, book: epub.Book | None, eligible: list[int]) -> None:
        self.items, self.docs, self.i, self.book, self.eligible = items, docs, i, book, eligible
        self.doc = docs[i]
        self.changed: set[int] = set()
        self.extra: dict = {}
        self.modes: dict[int, str] = {}   # set-display-name: how each changed book redoes it alone

    # ---- lookups ----------------------------------------------------------------------------

    def entity(self, eid: str, doc: dict | None = None) -> dict:
        for e in (doc or self.doc).get("entities", []):
            if e["id"] == eid:
                return e
        raise EditError(f"no entry {eid!r} in this index")

    def entity_anywhere(self, eid: str) -> list[tuple[int, dict]]:
        return [(j, e) for j, d in enumerate(self.docs) for e in d.get("entities", []) if e["id"] == eid]

    def item(self, kind: str, iid: str) -> tuple[int, dict, dict | None]:
        """(doc index, item, owning entity for facets) for an item id anywhere in the group."""
        for j, d in enumerate(self.docs):
            if kind == "facet":
                for e in d.get("entities", []):
                    for f in e.get("facets", []):
                        if f["id"] == iid:
                            return j, f, e
            else:
                for x in d.get(kind + "s", []):
                    if x["id"] == iid:
                        return j, x, None
        raise EditError(f"no {kind} {iid!r} in this index")

    def names(self, eid: str) -> list[str]:
        for _, e in self.entity_anywhere(eid):
            vals = [n["value"] for n in e.get("names", []) if n.get("kind") == "primary"] or [n["value"] for n in e.get("names", [])]
            if vals:
                return vals
        return [eid]

    def all_ids(self) -> set[str]:
        out = set()
        for d in self.docs:
            for _, _, x in validate._items(d):
                if "id" in x:
                    out.add(x["id"])
        return out

    def new_id(self, prefix: str) -> str:
        taken = self.all_ids()
        n = 1
        while f"{prefix}.{n}" in taken:
            n += 1
        return f"{prefix}.{n}"

    @property
    def book_key(self) -> str:
        return (self.doc.get("series") or {}).get("book") or self.doc["id"]

    # ---- anchors ----------------------------------------------------------------------------

    def ords(self, doc: dict | None = None) -> dict[str, int]:
        return {a["id"]: i for i, a in enumerate((doc or self.doc)["anchors"])}

    def seq_of(self, anchor: str) -> int | None:
        return next((a.get("seq") for a in self.doc["anchors"] if a["id"] == anchor), None)

    def anchor(self, seq) -> str:
        """The anchor for a paragraph, created if needed: the first paragraph at or after `seq` that
        can carry one. The generator's id scheme (`toc03.para12`) is kept."""
        if self.book is None:
            raise EditError("the book file for this index isn't on this machine, so paragraphs can't be chosen")
        try:
            seq = int(seq)
        except (TypeError, ValueError) as e:
            raise EditError("seq must be a paragraph number") from e
        if not 0 <= seq < len(self.book.blocks):
            raise EditError("no such paragraph")
        k = bisect_left(self.eligible, seq)
        if k == len(self.eligible):
            raise EditError("no paragraph at or after that one can hold an anchor (too short, or repeated in the book)")
        seq = self.eligible[k]
        aid, created = anchors_mod.place(self.doc["anchors"], self.book.blocks, self.book.chapters, seq)
        if created:
            self.changed.add(self.i)
        return aid

    def reveal(self, seq) -> str:
        """Anchor for a new or moved item, keeping `coverage.through` at or past it."""
        aid = self.anchor(seq)
        ords = self.ords()
        if ords[aid] > ords.get(self.doc["coverage"]["through"], -1):
            self.doc["coverage"]["through"] = aid
        self.extra["anchor"] = aid
        return aid

    def cited(self, anchor: str) -> str | None:
        """Text of the cited paragraph and its neighbours, for the tie check."""
        seq = self.seq_of(anchor)
        if self.book is None or seq is None:
            return None
        return " ".join(b.raw for b in self.book.blocks[max(0, seq - 2):seq + 3])


class Editor:
    def __init__(self, identity, library, data_dir: Path, reader=None) -> None:
        self.identity, self.library = identity, library
        self.dir = data_dir / "edits"
        self.reader = reader or epub.read    # path → epub.Book (the app passes its cache)
        self._lock = threading.Lock()
        self._elig: dict[tuple, list[int]] = {}
        self._shingles: dict[tuple, set] = {}
        if identity is not None:
            identity.recorder = self._record_merge   # every merge, the checker's included, outlives a rebuild
            identity.reader = self.reader            # the join check reads books through the same cache

    # ---- books ---------------------------------------------------------------------------------

    def book_for(self, doc: dict) -> epub.Book | None:
        for ed in doc.get("editions", []):
            if ed.get("builtFrom", True) and ed.get("textHash"):
                p = self.library.edition_path(ed["textHash"])
                if p:
                    try:
                        return self.reader(p)
                    except Exception:   # noqa: BLE001 - an unreadable file means "no book", not a crash
                        return None
        return None

    def eligible(self, book: epub.Book) -> list[int]:
        k = (book.path, len(book.blocks))
        if k not in self._elig:
            counts = Counter(b.fingerprint for b in book.blocks)
            self._elig[k] = [b.seq for b in book.blocks if len(b.words) >= text.MIN_ANCHOR_WORDS and counts[b.fingerprint] == 1]
        return self._elig[k]

    def shingles(self, book: epub.Book) -> set:
        k = (book.path, len(book.blocks))
        if k not in self._shingles:
            self._shingles.clear()
            self._shingles[k] = text.shingles([w for b in book.blocks for w in b.words], generate.MAX_COPY)
        return self._shingles[k]

    def passage(self, book: epub.Book, seq: int, before: int = 2, after: int = 2, doc: dict | None = None) -> dict:
        """Paragraphs around `seq` for the anchor picker."""
        n = len(book.blocks)
        if n == 0:
            return {"seq": 0, "total": 0, "chapter": None, "blocks": []}
        seq = max(0, min(n - 1, int(seq)))
        before, after = max(0, min(MAX_PASSAGE, int(before))), max(0, min(MAX_PASSAGE, int(after)))
        elig = set(self.eligible(book))
        anchored = {a.get("seq"): a["id"] for a in (doc or {}).get("anchors", [])}
        ch = None
        for i, c in enumerate(book.chapters):
            if c.start <= seq:
                ch = {"n": i + 1, "title": c.title or f"Section {i + 1}", "start": c.start}
            else:
                break
        blocks = [{"seq": b.seq, "text": b.raw, "words": len(b.words), "eligible": b.seq in elig, "anchor": anchored.get(b.seq)}
                  for b in book.blocks[max(0, seq - before):seq + after + 1]]
        return {"seq": seq, "total": n, "chapter": ch, "blocks": blocks}

    # ---- a new index ---------------------------------------------------------------------------

    def blank(self, book: epub.Book, epub_path: Path, license: str = "CC0-1.0", user: str = "admin",
              series_id: str | None = None, book_key: str | None = None) -> dict:
        """An empty index for a book: one anchor at its first anchorable paragraph, nothing revealed."""
        elig = self.eligible(book)
        if not elig:
            raise EditError("this book has no paragraph that can carry an anchor")
        key = book_key or slug(book.title or epub_path.stem)
        doc = {
            "lorekeeper": "0.1", "kind": "index",
            "id": f"{series_id}.{key}" if series_id else key,
            "work": {"title": book.title or key, "authors": book.authors or ["Unknown"], "language": book.language or "und"},
            "editions": [{"textHash": text.text_hash(b.words for b in book.blocks),
                          "fileHash": hashlib.sha256(epub_path.read_bytes()).hexdigest(),
                          "label": epub_path.name, "builtFrom": True}],
            "coverage": {"complete": False, "through": ""},
            "provenance": {"contributors": [{"name": user, "role": "author"}], "created": _now(), "updated": _now(),
                           "license": license if license in ("CC0-1.0", "CC-BY-4.0") else "CC0-1.0"},
            "anchors": [], "entities": [], "relations": [], "events": [], "recaps": [],
        }
        if series_id:
            doc["series"] = {"id": series_id, "book": key}
        ctx = _Ctx([], [doc], 0, book, elig)
        doc["coverage"]["through"] = ctx.anchor(elig[0])
        return doc

    # ---- one edit ------------------------------------------------------------------------------

    def apply(self, key: str, op: dict, user: str = "admin") -> dict:
        """Apply one edit to the index `key` (and, for entity-wide changes, the rest of its series)
        as one undoable journal entry; record it for later builds of the same book."""
        if not isinstance(op, dict) or not isinstance(op.get("op"), str):
            raise EditError("an edit needs an \"op\"")
        with self._lock, self.identity._lock:
            gid, items, docs = self.identity._writable(key)
            i = next(j for j, it in enumerate(items) if it["key"] == key)
            book = self.book_for(docs[i])
            ctx = _Ctx(items, docs, i, book, self.eligible(book) if book else [])
            what, target = self._apply(ctx, op)
            for j in ctx.changed:
                if op["op"] == "set-license":       # a licence is not a hand edit: no editor, nothing to replay
                    docs[j].setdefault("provenance", {})["updated"] = _now()
                else:
                    self._touch(docs[j], user)
            entry = self.identity._commit(gid, items, docs, ctx.changed,
                                          {"kind": "edit", "what": what, "keepNames": [], "dropNames": []})
            if op["op"] == "set-display-name":
                # A name choice reaches every book of the series that holds the entry: each book's own
                # sidecar says how to redo it alone, so a rebuild of any of them puts it back.
                seen: set = set()
                for j in sorted(ctx.modes, key=lambda x: (x != i, x)):
                    p = self._sidecar(docs[j])
                    if p is None or p in seen:
                        continue
                    seen.add(p)
                    self._record(docs[j], {"op": "set-display-name", "entity": target["entity"],
                                           "value": target["text"], "mode": ctx.modes[j]}, target, entry["id"])
            elif op["op"] != "set-license":
                self._record(docs[i], op, target, entry["id"])
            return {"undo": entry["id"], "what": what, **ctx.extra}

    def undo(self, key: str, entry_id: str) -> dict:
        """Undo the latest journal entry, a merge or an edit; an edit also leaves the sidecar."""
        with self._lock:
            _, group = self.identity.group(key)
            out = self.identity.undo(key, entry_id)
            seen: set = set()
            for it in group:      # a hand merge is recorded in every book it changed
                p = self._sidecar(it["doc"])
                if p not in seen:
                    seen.add(p)
                    self._forget(it["doc"], entry_id)
            return out

    def merge(self, key: str, pairs: list[tuple[str, str, str | None]], reveal: dict | None = None,
              manual: bool = True) -> dict:
        """A merge the person picked: the identity merge with its manual checks. Like every merge it is
        recorded in the edits of each book it changed (`_record_merge`), so a rebuild redoes it.

        `reveal` (`{"book": index key, "seq": paragraph}`) merges a hidden identity from the point the book reveals
        it: books before the reveal book are left alone, in the reveal book the two entries stay apart and each takes
        the other's name from the first anchorable paragraph at or after `seq`, and later books are folded."""
        with self._lock:
            place = self._placer(reveal, pairs) if reveal is not None else None
            return self.identity.merge(key, pairs, manual=manual, place=place)

    def _placer(self, reveal, pairs):
        """`Identity.merge`'s `place` for a reveal: resolves the paragraph to an anchor in every version of the
        reveal book built from the same edition (another edition's version is left as it is, which can only hide
        more), and says which books it folds: only those after the reveal book in every declared reading order of the
        series (a book earlier in any order, or in no order beside it, is left unchanged)."""
        from .identity import BadMerge
        if not isinstance(reveal, dict) or not isinstance(reveal.get("book"), str) or \
                not isinstance(reveal.get("seq"), int) or isinstance(reveal.get("seq"), bool):
            raise BadMerge("a reveal is {\"book\": an index key, \"seq\": a paragraph number}")

        def place(items: list[dict], docs: list[dict]):
            r = next((j for j, it in enumerate(items) if it["key"] == reveal["book"]), None)
            if r is None:
                raise BadMerge("the reveal book is not a book of this series")
            book = self.book_for(docs[r])
            if book is None:
                raise BadMerge("the book file for the reveal book isn't on this machine, so the paragraph can't be placed")
            bk = [(d.get("series") or {}).get("book") for d in docs]
            first: dict = {}
            for j, b in enumerate(bk):
                first.setdefault(b, j)
            th = self._edition(docs[r])
            elig = self.eligible(book)
            out: dict[int, str | None] = {}
            changed: set[int] = set()
            orders = self._orders((docs[r].get("series") or {}).get("id"))

            def after(b) -> bool:
                if not orders:
                    return first[b] > first[bk[r]]
                both = [o for o in orders if b in o and bk[r] in o]
                return bool(both) and all(o.index(b) > o.index(bk[r]) for o in both)

            def before(b) -> bool:
                if not orders:
                    return first[b] < first[bk[r]]
                both = [o for o in orders if b in o and bk[r] in o]
                return bool(both) and all(o.index(b) < o.index(bk[r]) for o in both)
            for j, d in enumerate(docs):
                if bk[j] == bk[r]:
                    if j == r or (th and self._edition(d) == th):
                        ctx = _Ctx(items, docs, j, book, elig)
                        try:
                            out[j] = ctx.reveal(reveal["seq"])
                        except EditError as e:
                            raise BadMerge(str(e)) from e
                        changed |= ctx.changed
                    else:
                        out[j] = None
                elif not after(bk[j]):
                    out[j] = None
            keep, drop = pairs[0][0], pairs[0][1]
            # The names the reveal book takes: its own at the reveal anchor, else one of a book earlier in every order.
            earlier = [j for j in range(len(docs)) if bk[j] != bk[r] and bk[j] is not None and before(bk[j])]
            shown = merge.reveal_names(docs, keep, drop, out, earlier)
            fp = next(a["fp"] for a in docs[r]["anchors"] if a["id"] == out[r])
            return out, changed, {"book": bk[r], "key": reveal["book"], "seq": reveal["seq"], "fp": fp,
                                  "anchor": out[r], "shown": shown}
        return place

    def _orders(self, sid: str | None) -> list[list[str]]:
        """The declared reading orders of a series (its manifest in the library), or [] when there is none."""
        if not sid or not hasattr(self.library, "scan"):
            return []
        for it in self.library.scan().values():
            d = it["doc"]
            if d.get("kind") == "series" and d.get("id") == sid:
                return [list(o) for o in (d.get("orders") or {}).values()] or [[b["key"] for b in d.get("books", [])]]
        return []

    @staticmethod
    def _edition(doc: dict) -> str | None:
        return next((ed.get("textHash") for ed in doc.get("editions", []) if ed.get("builtFrom", True) and ed.get("textHash")), None)

    def _record_merge(self, docs: list[dict], changed: set[int], entry: dict, done: list[tuple[str, str]],
                      names: dict, chosen: dict, reveal: dict | None = None) -> None:
        seen: set = set()
        for i in sorted(changed):
            p = self._sidecar(docs[i])
            if p is None or p in seen:
                continue
            seen.add(p)
            for keep, drop in done:
                op = {"op": "merge", "keep": keep, "drop": drop, "name": chosen.get(keep) or None}
                if reveal is not None:
                    # How this book takes it on a rebuild: the reveal book links the two from the paragraph, a later
                    # book folds them. A book before the reveal is never changed, so never records it.
                    op["reveal"] = {"book": reveal["book"], "seq": reveal["seq"], "fp": reveal["fp"], "shown": reveal["shown"]}
                self._record(docs[i], op, {"keepNames": names.get(keep, []), "dropNames": names.get(drop, [])}, entry["id"])

    @staticmethod
    def _touch(doc: dict, user: str) -> None:
        prov = doc.setdefault("provenance", {})
        prov["updated"] = _now()
        role = "editor" if prov.get("generator") else "author"
        contribs = prov.setdefault("contributors", [])
        if not any(c.get("name") == user and c.get("role") == role for c in contribs):
            contribs.append({"name": user, "role": role})

    # ---- the operations -------------------------------------------------------------------------

    def _apply(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        """Apply `op` to ctx (marking changed documents); returns (what, target) where target says
        how to find the same thing again in a later build."""
        name = op["op"]
        fn = getattr(self, "_op_" + name.replace("-", "_"), None)
        if fn is None:
            raise EditError(f"unknown op {name!r}")
        return fn(ctx, op)

    @staticmethod
    def _need(op: dict, *fields: str) -> list:
        out = []
        for f in fields:
            if f not in op or op[f] is None or (isinstance(op[f], str) and not op[f].strip()):
                raise EditError(f"{f} is required")
            out.append(op[f].strip() if isinstance(op[f], str) else op[f])
        return out

    @staticmethod
    def _choice(op: dict, field: str, allowed: tuple, default=None):
        v = op.get(field, default)
        if v is None:
            return default
        if v not in allowed:
            raise EditError(f"{field} must be one of {', '.join(allowed)}")
        return v

    def _text(self, ctx: _Ctx, kind: str, s: str, anchor: str | None) -> str:
        s = " ".join(str(s).split())
        if not s:
            raise EditError("text is required")
        check_wording(kind, s, ctx.cited(anchor) if anchor else None, self.shingles(ctx.book) if ctx.book else None)
        return s

    def _entity_ids(self, ctx: _Ctx, ids, anchor: str) -> list[str]:
        if not isinstance(ids, list):
            raise EditError("entities must be a list of entry ids")
        ords = ctx.ords()
        out = []
        for eid in ids:
            e = ctx.entity(str(eid))
            if ords.get(e["from"], 0) > ords[anchor]:
                raise EditError(f"{ctx.names(e['id'])[0]} is not revealed yet at that paragraph")
            if e["id"] not in out:
                out.append(e["id"])
        return out

    # entities

    def _op_add_entity(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        name, etype, seq = self._need(op, "name", "type", "seq")
        etype = self._choice(op, "type", TYPES)
        check_wording("name", name)
        anchor = ctx.reveal(seq)
        base = slug(name) or "entity"
        eid, n = base, 1
        taken = {e["id"] for d in ctx.docs for e in d.get("entities", [])}
        while eid in taken:
            n += 1
            eid = f"{base}-{n}"
        ent = {"id": eid, "type": etype, "from": anchor, "names": [{"value": name, "kind": "primary", "from": anchor}], "facets": []}
        desc = " ".join(str(op.get("desc") or "").split())
        if desc:
            basis = self._choice(op, "basis", BASES, "stated")
            desc = self._text(ctx, "profile", desc, anchor)
            ent["facets"].append({"id": ctx.new_id(f"{ctx.book_key}.{eid}"), "kind": "profile", "from": anchor,
                                  "basis": basis, "evidence": [anchor], "text": desc})
        ctx.doc["entities"].append(ent)
        ctx.changed.add(ctx.i)
        ctx.extra["id"] = eid
        return f"Added {name}", {"entity": eid}

    def _op_set_type(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        eid, = self._need(op, "entity")
        etype = self._choice(op, "type", TYPES)
        found = ctx.entity_anywhere(eid)
        if not found:
            raise EditError(f"no entry {eid!r}")
        for j, e in found:
            if e["type"] != etype:
                e["type"] = etype
                ctx.changed.add(j)
        if etype != "place":      # a setting links only to a place; the text stays
            for j, d in enumerate(ctx.docs):
                if self._unlink_place(d, eid):
                    ctx.changed.add(j)
        return f"Changed {ctx.names(eid)[0]} to a {etype}", {"entity": eid}

    def _op_delete_entity(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        eid, = self._need(op, "entity")
        found = ctx.entity_anywhere(eid)
        if not found:
            raise EditError(f"no entry {eid!r}")
        name = ctx.names(eid)[0]
        gone = {f["id"] for _, e in found for f in e.get("facets", [])}
        for j, d in enumerate(ctx.docs):
            before = json.dumps(d, sort_keys=True)
            d["entities"] = [e for e in d.get("entities", []) if e["id"] != eid]
            d["relations"] = [r for r in d.get("relations", []) if eid not in (r["src"], r["dst"])]
            for ev in d.get("events", []):
                ev["entities"] = [x for x in ev["entities"] if x != eid]
            self._unlink_place(d, eid)
            for e in d.get("entities", []):
                for f in e.get("facets", []):
                    self._unreplace(f, gone)
            if json.dumps(d, sort_keys=True) != before:
                ctx.changed.add(j)
        return f"Deleted {name}", {"entity": eid}

    def _op_split_entity(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        """Move some of an entry's names, details, event roles and connections in this book into a new entry: the
        undo of a merge that joined two people (or a hidden identity joined too early). The new entry takes the
        type, an id made from its first moved name, and the earliest moved name's anchor as its `from`; the source
        keeps the rest and at least one name. `name`, when given, is the new entry's display name; `id`, when given, its
        id (unused in this index, and elsewhere in the series only by an entry of the same type: the same person in
        another book or version). Arcs move as they are (their text is never changed by hand)."""
        eid, = self._need(op, "entity")
        ent = ctx.entity(eid)
        lists = {}
        for f in ("names", "facets", "events", "relations"):
            v = op.get(f, [])
            if not isinstance(v, list):
                raise EditError(f"{f} must be a list")
            lists[f] = v
        try:
            idx = sorted({int(x) for x in lists["names"]})
        except (TypeError, ValueError) as e:
            raise EditError("names must be indices of the entry's names") from e
        if not idx or any(not 0 <= k < len(ent["names"]) for k in idx):
            raise EditError("names must point at one or more of the entry's names")
        if len(idx) == len(ent["names"]):
            raise EditError("an entry keeps at least one name; leave one behind")
        moved = [ent["names"][k] for k in idx]
        ords = ctx.ords()
        start = min(moved, key=lambda n: ords.get(n["from"], 0))["from"]
        at = ords.get(start, 0)
        mine = {f["id"]: f for f in ent.get("facets", [])}
        facets = []
        for fid in dict.fromkeys(str(x) for x in lists["facets"]):
            f = mine.get(fid)
            if f is None:
                raise EditError(f"{fid!r} is not a detail of this entry")
            if ords.get(f["from"], 0) < at:
                raise EditError("a detail can't move to the new entry before its first name is revealed")
            facets.append(f)
        evs = {x["id"]: x for x in ctx.doc.get("events", [])}
        events = []
        for xid in dict.fromkeys(str(x) for x in lists["events"]):
            ev = evs.get(xid)
            if ev is None or (eid not in ev["entities"] and (ev.get("setting") or {}).get("place") != eid):
                raise EditError(f"{xid!r} is not an event of this entry")
            if ords.get(ev["from"], 0) < at:
                raise EditError("an event can't move to the new entry before its first name is revealed")
            events.append(ev)
        rels = {x["id"]: x for x in ctx.doc.get("relations", [])}
        relations = []
        for xid in dict.fromkeys(str(x) for x in lists["relations"]):
            r = rels.get(xid)
            if r is None or eid not in (r["src"], r["dst"]):
                raise EditError(f"{xid!r} is not a connection of this entry")
            if ords.get(r["from"], 0) < at:
                raise EditError("a connection can't move to the new entry before its first name is revealed")
            relations.append(r)
        left = [nm for k, nm in enumerate(ent["names"]) if k not in set(idx)]
        stay_at = min(ords.get(nm["from"], 0) for nm in left)
        moving = {id(x) for x in [*facets, *events, *relations]}
        early = [x for x in [*ent.get("facets", []),
                             *(ev for ev in ctx.doc.get("events", [])
                               if eid in ev["entities"] or (ev.get("setting") or {}).get("place") == eid),
                             *(r for r in ctx.doc.get("relations", []) if eid in (r["src"], r["dst"]))]
                 if id(x) not in moving and ords.get(x["from"], 0) < stay_at]
        if early:
            raise EditError(f"{ctx.names(eid)[0]} would keep something from before its first remaining name; move it too")
        display = " ".join(str(op.get("name") or "").split())
        if display and _norm(display) not in {_norm(n["value"]) for n in moved}:
            raise EditError("the name to show must be one of the names that move")
        here = {e["id"] for e in ctx.doc.get("entities", [])}
        elsewhere: dict[str, set] = {}       # every type each id has in the other indexes of the group
        for j, d in enumerate(ctx.docs):
            if j != ctx.i:
                for e in d.get("entities", []):
                    elsewhere.setdefault(e["id"], set()).add(e["type"])

        def free(x: str) -> bool:
            return x not in here and elsewhere.get(x, {ent["type"]}) == {ent["type"]}
        if op.get("id") is not None:
            nid = str(op["id"]).strip()
            if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,127}", nid):
                raise EditError("id must be a slug: lower-case letters, digits, dots, hyphens and underscores")
            if not free(nid):
                raise EditError(f"the id {nid!r} is taken by another entry")
        else:
            base = slug(moved[0]["value"]) or "entity"
            nid, n = base, 1
            while not free(nid):
                n += 1
                nid = f"{base}-{n}"
        target = {"entity": eid, "left": [nm["value"] for nm in left],
                  "names": [nm["value"] for nm in moved], "facets": [f["text"] for f in facets],
                  "events": [ev["summary"] for ev in events],
                  "relations": [[r["src"], r["dst"], r["label"]] for r in relations]}   # as they stood, to find again
        names = [dict(nm) for nm in moved]
        if display:
            for nm in names:
                nm["kind"] = "primary" if _norm(nm["value"]) == _norm(display) else ("alias" if nm.get("kind") == "primary" else nm.get("kind", "alias"))
        ent["names"] = left
        gone = {f["id"] for f in facets}
        ent["facets"] = [f for f in ent.get("facets", []) if f["id"] not in gone]
        new_facets = [dict(f) for f in facets]
        for f in new_facets:                 # a replacement never crosses from one entry to the other
            self._unreplace(f, set(mine) - gone)
        for f in ent["facets"]:
            self._unreplace(f, gone)
        new = {"id": nid, "type": ent["type"], "from": start, "names": names, "facets": new_facets}
        self._fix_from(ctx, new)
        self._fix_from(ctx, ent)
        ctx.doc["entities"].append(new)
        for ev in events:
            ev["entities"] = list(dict.fromkeys(nid if x == eid else x for x in ev["entities"]))
            if (ev.get("setting") or {}).get("place") == eid:
                ev["setting"]["place"] = nid
        for r in relations:
            r["src"], r["dst"] = (nid if r["src"] == eid else r["src"]), (nid if r["dst"] == eid else r["dst"])
        ctx.changed.add(ctx.i)
        ctx.extra["id"] = nid
        what = f"Split {', '.join(nm['value'] for nm in moved)} off {ctx.names(eid)[0]}"
        return what, target

    @staticmethod
    def _unlink_place(doc: dict, eid: str) -> bool:
        """Drop `setting.place` links to `eid` (the setting's text stays)."""
        hit = False
        for ev in doc.get("events", []):
            st = ev.get("setting")
            if st and st.get("place") == eid:
                del st["place"]
                hit = True
        return hit

    @staticmethod
    def _unreplace(item: dict, gone: set[str]) -> None:
        if "replaces" in item:
            item["replaces"] = [r for r in item["replaces"] if r not in gone]
            if not item["replaces"]:
                del item["replaces"]

    def _fix_from(self, ctx: _Ctx, ent: dict) -> None:
        """An entity is revealed with its earliest name (SPEC.md §4.2); names stay in reveal order."""
        ords = ctx.ords()
        ent["names"].sort(key=lambda n: ords.get(n["from"], 0))
        if ent["names"]:
            ent["from"] = ent["names"][0]["from"]

    # names

    def _op_add_name(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        eid, value, seq = self._need(op, "entity", "value", "seq")
        kind = self._choice(op, "kind", NAME_KINDS, "alias")
        ent = ctx.entity(eid)
        check_wording("name", value)
        anchor = ctx.reveal(seq)
        ent["names"].append({"value": value, "kind": kind, "from": anchor})
        self._fix_from(ctx, ent)
        ctx.changed.add(ctx.i)
        return f"Added the name {value} to {ctx.names(eid)[0]}", {"entity": eid, "text": value}

    def _name_at(self, ctx: _Ctx, op: dict) -> tuple[dict, dict]:
        eid, = self._need(op, "entity")
        ent = ctx.entity(eid)
        try:
            idx = int(op["index"])
            nm = ent["names"][idx]
        except (KeyError, TypeError, ValueError, IndexError) as e:
            raise EditError("index must point at one of the entry's names") from e
        return ent, nm

    def _op_edit_name(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        ent, nm = self._name_at(ctx, op)
        old = nm["value"]
        if op.get("value") is not None:
            value = " ".join(str(op["value"]).split())
            if not value:
                raise EditError("value is required")
            check_wording("name", value)
            nm["value"] = value
        if op.get("kind") is not None:
            nm["kind"] = self._choice(op, "kind", NAME_KINDS)
        if op.get("seq") is not None:
            nm["from"] = ctx.reveal(op["seq"])
        self._fix_from(ctx, ent)
        ctx.changed.add(ctx.i)
        what = f"Renamed {old} to {nm['value']}" if nm["value"] != old else f"Edited the name {old} of {ctx.names(ent['id'])[0]}"
        return what, {"entity": ent["id"], "text": old}

    def _op_set_display_name(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        """Make one of an entry's names its display name from the point the book first uses it, in every
        index of the series that holds the entry. SPEC §7 shows the latest visible `primary`, so the chosen
        name becomes `primary` and each other `primary` that comes after it (by anchor ordinal; in a later
        book, all of them) becomes an `alias`; primaries before it stay, so the reader still sees the name
        they knew at that point. Nothing is added to a book that lacks the name."""
        if op.get("mode") == "demote" and "index" not in op:
            # A later book without the chosen name (or a rebuild of one): every primary steps down.
            ent, value = ctx.entity(op.get("entity")), " ".join(str(op.get("value") or "").split())
            hit = [n for n in ent["names"] if n.get("kind") == "primary"]
            if not hit:
                raise NoChange(f"{value} is already the name of {ctx.names(ent['id'])[0]}")
            for n in hit:
                n["kind"] = "alias"
            ctx.changed.add(ctx.i)
            ctx.modes[ctx.i] = "demote"
            return f"Made {value} the name of {ctx.names(ent['id'])[0]}", {"entity": ent["id"], "text": value}
        ent, nm = self._name_at(ctx, op)
        value = nm["value"]
        want = _norm(value)
        ctx.modes[ctx.i] = "choose"
        mine = (ctx.doc.get("series") or {}).get("book")
        changed = False
        for j, d in enumerate(ctx.docs):
            e = next((x for x in d.get("entities", []) if x["id"] == ent["id"]), None)
            if e is None:
                continue
            hit = next((n for n in e["names"] if _norm(n["value"]) == want), None)
            if d is ctx.doc:
                hit = nm
            if hit is not None:
                ctx.modes[j] = "choose"      # recorded even when nothing changes: a rebuild may crown another
                ords = ctx.ords(d)
                at = ords.get(hit["from"], 0)
                if hit.get("kind") != "primary":
                    hit["kind"] = "primary"
                    changed = True
                    ctx.changed.add(j)
                for n in e["names"]:
                    # Later primaries step down; so does one at the very same point, or the two would tie.
                    if n is not hit and n.get("kind") == "primary" and ords.get(n["from"], 0) >= at:
                        n["kind"] = "alias"
                        changed = True
                        ctx.changed.add(j)
            elif j > ctx.i and (d.get("series") or {}).get("book") != mine:
                ctx.modes[j] = "demote"
                for n in e["names"]:
                    if n.get("kind") == "primary":
                        n["kind"] = "alias"
                        changed = True
                        ctx.changed.add(j)
        if not changed:
            raise NoChange(f"{value} is already the name of {ctx.names(ent['id'])[0]}")
        return f"Made {value} the name of {ctx.names(ent['id'])[0]}", {"entity": ent["id"], "text": value}

    def _op_delete_name(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        ent, nm = self._name_at(ctx, op)
        if len(ent["names"]) < 2:
            raise EditError("an entry keeps at least one name; delete the entry instead")
        ent["names"].remove(nm)
        self._fix_from(ctx, ent)
        ctx.changed.add(ctx.i)
        return f"Removed the name {nm['value']} from {ctx.names(ent['id'])[0]}", {"entity": ent["id"], "text": nm["value"]}

    # facets

    def _op_add_facet(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        eid, s, seq = self._need(op, "entity", "text", "seq")
        ent = ctx.entity(eid)
        basis = self._choice(op, "basis", BASES, "stated")
        if op.get("kind") == "arc":
            raise EditError(ARC_READ_ONLY)
        profile = op.get("kind") == "profile"
        anchor = ctx.reveal(seq)
        s = self._text(ctx, "profile" if profile else "detail", s, anchor)
        ords = ctx.ords()
        if ords[anchor] < ords.get(ent["from"], 0):
            raise EditError(f"{ctx.names(eid)[0]} is not revealed yet at that paragraph")
        item = {"id": ctx.new_id(f"{ctx.book_key}.{eid}"), "from": anchor, "basis": basis, "evidence": [anchor], "text": s}
        if profile:
            item = {"id": item["id"], "kind": "profile", **{k: v for k, v in item.items() if k != "id"}}
            current = [f for f in ent["facets"] if f.get("kind") == "profile" and ords.get(f["from"], 0) <= ords[anchor]]
            if current:
                item["replaces"] = [max(current, key=lambda f: ords.get(f["from"], 0))["id"]]
        ent["facets"].append(item)
        ent["facets"].sort(key=lambda f: ords.get(f["from"], 0))
        ctx.changed.add(ctx.i)
        ctx.extra["id"] = item["id"]
        noun = "a description of" if profile else "a detail to"
        return f"Added {noun} {ctx.names(eid)[0]}", {"entity": eid, "id": item["id"], "text": s}

    def _op_edit_facet(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        iid, = self._need(op, "id")
        j, f, ent = ctx.item("facet", iid)
        if f.get("kind") == "arc":
            raise EditError(ARC_READ_ONLY)
        if j != ctx.i:
            raise EditError("that detail belongs to another book of the series; open that book to edit it")
        old = f["text"]
        if op.get("seq") is not None:
            f["from"] = ctx.reveal(op["seq"])
            f["evidence"] = [f["from"]]
        if op.get("basis") is not None:
            f["basis"] = self._choice(op, "basis", BASES)
        if op.get("text") is not None:
            f["text"] = self._text(ctx, "profile" if f.get("kind") == "profile" else "detail", op["text"], f["from"])
        ords = ctx.ords()
        ent["facets"].sort(key=lambda x: ords.get(x["from"], 0))
        ctx.changed.add(j)
        noun = "description" if f.get("kind") == "profile" else "detail"
        return f"Edited a {noun} of {ctx.names(ent['id'])[0]}", {"entity": ent["id"], "id": iid, "text": old}

    def _op_delete_facet(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        iid, = self._need(op, "id")
        j, f, ent = ctx.item("facet", iid)
        if f.get("kind") == "arc":
            raise EditError(ARC_READ_ONLY)
        ent["facets"].remove(f)
        for d in ctx.docs:
            for e in d.get("entities", []):
                for x in e.get("facets", []):
                    self._unreplace(x, {iid})
        ctx.changed.add(j)
        noun = "description" if f.get("kind") == "profile" else "detail"
        return f"Deleted a {noun} of {ctx.names(ent['id'])[0]}", {"entity": ent["id"], "id": iid, "text": f["text"]}

    # relations

    def _op_add_relation(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        src, dst, label, seq = self._need(op, "src", "dst", "label", "seq")
        basis = self._choice(op, "basis", BASES, "stated")
        if src == dst:
            raise EditError("a connection joins two different entries")
        anchor = ctx.reveal(seq)
        self._entity_ids(ctx, [src, dst], anchor)
        label = self._text(ctx, "label", label, anchor)
        item = {"id": ctx.new_id(f"{ctx.book_key}.rel"), "src": src, "dst": dst, "label": label,
                "from": anchor, "basis": basis, "evidence": [anchor]}
        if op.get("kind"):
            item["kind"] = self._choice(op, "kind", RELATION_KINDS)
        ctx.doc["relations"].append(item)
        ctx.changed.add(ctx.i)
        ctx.extra["id"] = item["id"]
        return f"Added a connection: {ctx.names(src)[0]} {label} {ctx.names(dst)[0]}", {"id": item["id"], "src": src, "dst": dst, "text": label}

    def _op_edit_relation(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        iid, = self._need(op, "id")
        j, r, _ = ctx.item("relation", iid)
        if j != ctx.i:
            raise EditError("that connection belongs to another book of the series; open that book to edit it")
        old = dict(r)
        if op.get("seq") is not None:
            r["from"] = ctx.reveal(op["seq"])
            r["evidence"] = [r["from"]]
        if op.get("src") is not None:
            r["src"] = str(op["src"])
        if op.get("dst") is not None:
            r["dst"] = str(op["dst"])
        if r["src"] == r["dst"]:
            raise EditError("a connection joins two different entries")
        self._entity_ids(ctx, [r["src"], r["dst"]], r["from"])
        if op.get("basis") is not None:
            r["basis"] = self._choice(op, "basis", BASES)
        if op.get("label") is not None:
            r["label"] = self._text(ctx, "label", op["label"], r["from"])
        if "kind" in op:
            if op["kind"]:
                r["kind"] = self._choice(op, "kind", RELATION_KINDS)
            else:
                r.pop("kind", None)
        ctx.changed.add(j)
        return f"Edited a connection of {ctx.names(r['src'])[0]}", {"id": iid, "src": old["src"], "dst": old["dst"], "text": old["label"]}

    def _op_delete_relation(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        iid, = self._need(op, "id")
        j, r, _ = ctx.item("relation", iid)
        ctx.docs[j]["relations"].remove(r)
        for d in ctx.docs:
            for x in d.get("relations", []):
                self._unreplace(x, {iid})
        ctx.changed.add(j)
        return f"Deleted a connection of {ctx.names(r['src'])[0]}", {"id": iid, "src": r["src"], "dst": r["dst"], "text": r["label"]}

    # events

    def _op_add_event(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        summary, seq = self._need(op, "summary", "seq")
        anchor = ctx.reveal(seq)
        ents = self._entity_ids(ctx, op.get("entities", []), anchor)
        summary = self._text(ctx, "event", summary, anchor)
        item = {"id": ctx.new_id(f"{ctx.book_key}.ev"), "from": anchor, "summary": summary, "entities": ents, "evidence": [anchor]}
        kind = self._event_kind(op)
        if kind:
            item["kind"] = kind
        setting = self._setting(ctx, op.get("setting"), anchor)
        if setting:
            item["setting"] = setting
        ords = ctx.ords()
        evs = ctx.doc["events"]
        pos = next((k for k, x in enumerate(evs) if ords.get(x["from"], 0) > ords[anchor]), len(evs))
        evs.insert(pos, item)
        ctx.changed.add(ctx.i)
        ctx.extra["id"] = item["id"]
        return "Added an event", {"id": item["id"], "text": summary}

    def _op_edit_event(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        iid, = self._need(op, "id")
        j, ev, _ = ctx.item("event", iid)
        if j != ctx.i:
            raise EditError("that event belongs to another book of the series; open that book to edit it")
        old = ev["summary"]
        if op.get("seq") is not None:
            ev["from"] = ctx.reveal(op["seq"])
            ev["evidence"] = [ev["from"]]
        if op.get("entities") is not None:
            ev["entities"] = self._entity_ids(ctx, op["entities"], ev["from"])
        else:
            self._entity_ids(ctx, ev["entities"], ev["from"])
        if op.get("summary") is not None:
            ev["summary"] = self._text(ctx, "event", op["summary"], ev["from"])
        if "kind" in op:
            kind = self._event_kind(op)
            if kind:
                ev["kind"] = kind
            else:
                ev.pop("kind", None)
        if "setting" in op or ("seq" in op and ev.get("setting")):
            raw = op["setting"] if "setting" in op else ev["setting"]["text"]
            setting = self._setting(ctx, raw, ev["from"])
            cur = ev.get("setting")
            if setting and cur and cur.get("text") == setting["text"] and op.get("seq") is None:
                pass        # unchanged text on an event that did not move: keep the link as it is
            elif setting:
                ev["setting"] = setting
            else:
                ev.pop("setting", None)
        ords = ctx.ords()
        ctx.doc["events"].sort(key=lambda x: ords.get(x["from"], 0))
        ctx.changed.add(j)
        return "Edited an event", {"id": iid, "text": old}

    def _setting(self, ctx: _Ctx, raw, anchor: str) -> dict | None:
        """An event's setting from what was typed: None when empty, else `{text, place?}`. The text is
        cleaned the way the generator cleans it (no leading preposition) and held to the wording rules;
        `place` is the place entry of this index the text names, only if revealed by the event's anchor."""
        s = " ".join(str(raw or "").split()).strip(" .,;:\"'()[]")
        s = generate.SETTING_LEAD.sub("", s).strip()
        if not s or s.casefold() in generate.NO_SETTING:
            return None
        check_wording("setting", s, None, self.shingles(ctx.book) if ctx.book else None)
        core = merge.core(s)
        ords = ctx.ords()
        hits = [e["id"] for e in ctx.doc.get("entities", [])
                if e["type"] == "place" and ords.get(e["from"], 0) <= ords[anchor]
                and any(merge.core(n["value"]) == core for n in e.get("names", []))]
        return {"text": s, **({"place": hits[0]} if len(hits) == 1 else {})}

    @staticmethod
    def _event_kind(op: dict) -> str | None:
        """An event's weight: "turn" or "minor", or None for an ordinary development ("" and "plot" count as none)."""
        kind = op.get("kind")
        if kind in (None, "", "plot"):
            return None
        if kind not in EVENT_KINDS:
            raise EditError("kind must be turn, minor, or left out")
        return kind

    def _op_delete_event(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        iid, = self._need(op, "id")
        j, ev, _ = ctx.item("event", iid)
        ctx.docs[j]["events"].remove(ev)
        ctx.changed.add(j)
        return "Deleted an event", {"id": iid, "text": ev["summary"]}

    # recaps

    def _op_add_recap(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        s, seq = self._need(op, "text", "seq")
        scope = self._choice(op, "scope", SCOPES, "story")
        anchor = ctx.reveal(seq)
        s = self._text(ctx, scope, s, anchor)
        item = {"id": ctx.new_id(f"{ctx.book_key}.recap"), "from": anchor, "text": s, "evidence": [anchor]}
        if scope == "chapter":
            title = " ".join(str(op.get("title") or "").split())
            if not title:
                raise EditError("a chapter recap needs the chapter's title")
            check_wording("title", title)
            item["scope"], item["title"] = "chapter", title
        ords = ctx.ords()
        rcs = ctx.doc["recaps"]
        pos = next((k for k, x in enumerate(rcs) if ords.get(x["from"], 0) > ords[anchor]), len(rcs))
        rcs.insert(pos, item)
        ctx.changed.add(ctx.i)
        ctx.extra["id"] = item["id"]
        return f"Added a {scope} recap", {"id": item["id"], "text": s}

    def _op_edit_recap(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        iid, = self._need(op, "id")
        j, rc, _ = ctx.item("recap", iid)
        if j != ctx.i:
            raise EditError("that recap belongs to another book of the series; open that book to edit it")
        old = rc["text"]
        scope = rc.get("scope", "story")
        if op.get("seq") is not None:
            rc["from"] = ctx.reveal(op["seq"])
            rc["evidence"] = [rc["from"]]
        if op.get("title") is not None and scope == "chapter":
            title = " ".join(str(op["title"]).split())
            if not title:
                raise EditError("a chapter recap needs the chapter's title")
            check_wording("title", title)
            rc["title"] = title
        if op.get("text") is not None:
            rc["text"] = self._text(ctx, scope, op["text"], rc["from"])
        ords = ctx.ords()
        ctx.doc["recaps"].sort(key=lambda x: ords.get(x["from"], 0))
        ctx.changed.add(j)
        return f"Edited a {scope} recap", {"id": iid, "text": old}

    def _op_delete_recap(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        iid, = self._need(op, "id")
        j, rc, _ = ctx.item("recap", iid)
        ctx.docs[j]["recaps"].remove(rc)
        ctx.changed.add(j)
        return f"Deleted a {rc.get('scope', 'story')} recap", {"id": iid, "text": rc["text"]}

    # coverage

    def _op_set_license(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        lic = op.get("license")
        if lic not in ("CC0-1.0", "CC-BY-4.0"):
            raise EditError("the licence must be CC0-1.0 or CC-BY-4.0")
        ctx.doc.setdefault("provenance", {})["license"] = lic
        ctx.changed.add(ctx.i)
        return f"Set the licence to {lic}", {}

    def _op_set_complete(self, ctx: _Ctx, op: dict) -> tuple[str, dict]:
        complete = bool(op.get("complete"))
        cov = ctx.doc["coverage"]
        cov["complete"] = complete
        if complete and ctx.doc["anchors"]:
            cov["through"] = ctx.doc["anchors"][-1]["id"]
        ctx.changed.add(ctx.i)
        return "Marked the index complete" if complete else "Marked the index as still in progress", {}

    # ---- edits that outlive a rebuild ------------------------------------------------------------

    def _sidecar(self, doc: dict) -> Path | None:
        th = next((ed.get("textHash") for ed in doc.get("editions", []) if ed.get("builtFrom", True) and ed.get("textHash")), None)
        return self.dir / f"{th}.json" if th and re.fullmatch(r"[0-9a-f]{8,128}", th) else None

    def edits_for(self, doc: dict) -> list[dict]:
        p = self._sidecar(doc)
        if p is None or not p.exists():
            return []
        try:
            return json.loads(p.read_text()).get("edits", [])
        except (OSError, json.JSONDecodeError):
            return []

    def _write_sidecar(self, p: Path, edits: list[dict]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"textHash": p.stem, "edits": edits}, indent=2, ensure_ascii=False) + "\n")
        tmp.replace(p)

    def _record(self, doc: dict, op: dict, target: dict, journal: str) -> None:
        p = self._sidecar(doc)
        if p is None:
            return
        edits = self.edits_for(doc)
        edits.append({"at": _now(), "journal": journal, "op": op, "target": target})
        self._write_sidecar(p, edits[-500:])

    def _forget(self, doc: dict, journal: str) -> None:
        p = self._sidecar(doc)
        if p is None:
            return
        edits = [e for e in self.edits_for(doc) if e.get("journal") != journal]
        if p.exists():
            self._write_sidecar(p, edits)

    def reapply(self, path: Path, user: str = "admin") -> dict:
        """Apply the recorded edits for this book to a freshly built index at `path`, by id where it
        survived and by the original text otherwise. Nothing is journaled: the build is the baseline.
        Hand merges go first, so an edit aimed at the entry that was merged away lands on the one it
        went into."""
        doc = json.loads(path.read_text())
        edits = self.edits_for(doc)
        if not edits:
            return {"applied": 0, "skipped": 0}
        book = self.book_for(doc)
        ctx = _Ctx([], [doc], 0, book, self.eligible(book) if book else [])
        applied, skipped, held = 0, [], 0
        into: dict[str, str] = {}
        for e in edits:
            if (e.get("op") or {}).get("op") != "merge":
                continue
            rv = (e.get("op") or {}).get("reveal")
            if isinstance(rv, dict) and rv.get("book") == (doc.get("series") or {}).get("book"):
                # The reveal book: the two stay apart and take each other's name from the paragraph.
                try:
                    ok = self._replay_link(ctx, e["op"], e.get("target") or {})
                except (EditError, KeyError, TypeError, ValueError):
                    ok = False
                if ok:
                    applied += 1
                else:
                    skipped.append(e)
                continue
            op = e.get("op") or {}
            trial = copy.deepcopy(doc)
            try:
                got = self._replay_merge(trial, op, e.get("target") or {})
            except (KeyError, TypeError, ValueError):
                got = None
            if got is None:
                skipped.append(e)
                continue
            if not isinstance(rv, dict) and self.identity is not None and \
                    self.identity.replay_held(path, doc, got[2], got[3], op.get("name") or None, (op.get("keep"), op.get("drop"))):
                # A merge recorded before hidden identities were guarded, of a pair the book links only later (or the
                # judge marked hidden): not redone, the record kept so a person can redo it from the reveal.
                held += 1
                continue
            doc = ctx.doc = trial
            ctx.docs = [trial]
            applied += 1
            keep, drop, k, d = got
            into[drop] = into[d] = k
            into.setdefault(keep, k)
        for e in edits:
            if (e.get("op") or {}).get("op") == "merge":
                continue
            op, target = self._remap(e.get("op") or {}, e.get("target") or {}, into)
            op = self._retarget(ctx, op, target)
            if op is None:
                skipped.append(e)
                continue
            try:
                self._apply(ctx, op)
                applied += 1
            except NoChange:
                applied += 1
            except (EditError, WordingError, KeyError, TypeError, ValueError):
                skipped.append(e)
        extra = {"held": held} if held else {}
        if not applied:
            return {"applied": 0, "skipped": len(skipped), **extra}
        errors = [x for x in validate.check_index(doc) if x.level == "error"]
        if errors:
            return {"applied": 0, "skipped": len(edits), "failed": str(errors[0]), **extra}
        self._touch(doc, user)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
        tmp.replace(path)
        return {"applied": applied, "skipped": len(skipped), **extra}

    @staticmethod
    def _replay_link(ctx: _Ctx, op: dict, target: dict) -> bool:
        """Redo a recorded reveal in a fresh build of the reveal book: each side found by its id (while it still
        carries one of its recorded names) or by those names alone, at least one of them present, gets the other's
        recorded display name from the paragraph's anchor. False when it no longer applies."""
        doc = ctx.doc
        ents = {e["id"]: e for e in doc.get("entities", [])}
        rv = op["reveal"]
        kn = {_norm(n) for n in target.get("keepNames") or []}
        dn = {_norm(n) for n in target.get("dropNames") or []}

        def side(i, want: set, other: set) -> str | None:
            if i in ents and (not want or any(_norm(n["value"]) in want for n in ents[i].get("names", []))):
                return i
            want = want - other
            hits = [x for x, e in ents.items() if any(_norm(n["value"]) in want for n in e.get("names", []))]
            return hits[0] if len(hits) == 1 else None
        k, d = side(op.get("keep"), kn, dn), side(op.get("drop"), dn, kn)
        if (k is None and d is None) or k == d:
            return False
        shown = rv.get("shown") or {}
        names = {(k or "\0k"): shown.get(op.get("keep")), (d or "\0d"): shown.get(op.get("drop"))}
        seq = rv["seq"]
        if rv.get("fp"):
            # The paragraph by its words, not its number: a parse that splits or joins paragraphs keeps the text hash
            # but moves the numbers, and the alias must never land before the sentence that reveals it.
            if ctx.book is None:
                return False
            at = [b.seq for b in ctx.book.blocks if b.fingerprint == rv["fp"]]
            if len(at) != 1:
                return False
            seq = at[0]
        anchor = ctx.reveal(seq)
        merge.link(doc, k or "\0k", d or "\0d", anchor, names)
        return True

    @staticmethod
    def _replay_merge(doc: dict, op: dict, target: dict) -> tuple[str, str, str, str] | None:
        """Merge the two entries a recorded hand merge joined, in a fresh index: (recorded keep, recorded
        drop, the id that stands now, the id merged away) or None. Both ids still there means those two;
        otherwise each side is found again by its recorded names, and a side that is gone or fits
        several entries means the merge no longer applies."""
        ents = {e["id"]: e for e in doc.get("entities", [])}
        keep, drop = op.get("keep"), op.get("drop")
        kn = {_norm(n) for n in target.get("keepNames") or []}
        dn = {_norm(n) for n in target.get("dropNames") or []}

        def carries(i: str, want: set) -> bool:
            return not want or any(_norm(n["value"]) in want for n in ents[i].get("names", []))
        # Ids are first-come slugs, so a rebuild can hang the same id on another person: trust the ids
        # only while each side still carries one of the names it had.
        if keep in ents and drop in ents and keep != drop and carries(keep, kn) and carries(drop, dn):
            k, d = keep, drop
        else:
            kn, dn = kn - dn, dn - kn      # a name both sides carry says nothing about which is which

            def find(want: set) -> str | None:
                hits = [i for i, e in ents.items() if any(_norm(n["value"]) in want for n in e.get("names", []))]
                return hits[0] if len(hits) == 1 else None
            k, d = find(kn), find(dn)
            if not k or not d or k == d:
                return None
        name = op.get("name") or None
        have = {_norm(n["value"]) for i in (k, d) for n in ents[i].get("names", [])}
        if name and _norm(name) not in have:
            # The kept name is another book's: as the live merge did, no primary stays here (the reader
            # sees the earliest name), rather than whichever name `rank_names` would crown.
            merge.merge([doc], k, d, ents[k]["names"][0]["value"])
            for n in next(e for e in doc["entities"] if e["id"] == k)["names"]:
                if n.get("kind") == "primary":
                    n["kind"] = "alias"
        else:
            merge.merge([doc], k, d, name)
        return keep or k, drop or d, k, d

    @staticmethod
    def _remap(op: dict, target: dict, into: dict[str, str]) -> tuple[dict, dict]:
        """The op and target with every entry id that a hand merge folded away replaced by the one it
        went into."""
        if not into:
            return op, target
        def m(x):
            """Follow merges to the end: B into A, then A into C, lands on C."""
            seen = set()
            while isinstance(x, str) and x in into and x not in seen and into[x] != x:
                seen.add(x)
                x = into[x]
            return x
        op, target = dict(op), dict(target)
        for f in ("entity", "src", "dst"):
            if f in op:
                op[f] = m(op[f])
            if f in target:
                target[f] = m(target[f])
        if isinstance(op.get("entities"), list):
            op["entities"] = list(dict.fromkeys(m(x) for x in op["entities"]))
        return op, target

    @staticmethod
    def _retarget_split(ctx: _Ctx, op: dict, target: dict) -> dict | None:
        """A recorded split in a fresh build: names found by value, details, events and connections by id while it
        is there and still the entry's, else by text (connections by label and their other end). What is no longer
        there is left out; no moved name found, or none left behind, means it no longer applies."""
        norm = _norm
        eid = op.get("entity")
        want = {norm(v) for v in target.get("names") or []}
        left = {norm(v) for v in target.get("left") or []}
        ent = next((e for e in ctx.doc.get("entities", []) if e["id"] == eid), None)
        if ent is None or not any(norm(n["value"]) in want for n in ent["names"]):
            # A rebuild may name the entry anew: the one entry that holds a moved name and a name that stays.
            hits = [e for e in ctx.doc.get("entities", []) if any(norm(n["value"]) in want for n in e["names"])
                    and (not left or any(norm(n["value"]) in left for n in e["names"]))]
            if len(hits) != 1:
                return None
            ent = hits[0]
            op = {**op, "entity": ent["id"]}
            eid = ent["id"]
        idx = [k for k, n in enumerate(ent["names"]) if norm(n["value"]) in want]
        if not idx or len(idx) == len(ent["names"]):
            return None
        facets = []
        texts = [norm(t) for t in target.get("facets") or []]
        for k, fid in enumerate(op.get("facets") or []):
            f = next((f for f in ent.get("facets", []) if f["id"] == fid), None)
            if f is None and k < len(texts):
                f = next((f for f in ent.get("facets", []) if norm(f["text"]) == texts[k]), None)
            if f is not None and f["id"] not in facets:
                facets.append(f["id"])
        events = []
        sums = [norm(t) for t in target.get("events") or []]
        mine = [ev for ev in ctx.doc.get("events", []) if eid in ev["entities"] or (ev.get("setting") or {}).get("place") == eid]
        for k, xid in enumerate(op.get("events") or []):
            ev = next((x for x in mine if x["id"] == xid), None)
            if ev is None and k < len(sums):
                ev = next((x for x in mine if norm(x["summary"]) == sums[k]), None)
            if ev is not None and ev["id"] not in events:
                events.append(ev["id"])
        rels = []
        ends = target.get("relations") or []
        own = [r for r in ctx.doc.get("relations", []) if eid in (r["src"], r["dst"])]
        for k, xid in enumerate(op.get("relations") or []):
            r = next((x for x in own if x["id"] == xid), None)
            if r is None and k < len(ends) and isinstance(ends[k], list) and len(ends[k]) == 3:
                src, dst, label = ends[k]
                old = target.get("entity")
                mine_src = src == old           # which end the entry was at
                other = dst if mine_src else src
                cands = [x for x in own if norm(x["label"]) == norm(label) and (x["src"] == eid) == mine_src]
                # The other end by its id when it kept it; else the one tie with that label and direction.
                same = [x for x in cands if (x["dst"] if mine_src else x["src"]) == other]
                pick = same or cands
                r = pick[0] if len(pick) == 1 else None
            if r is not None and r["id"] not in rels:
                rels.append(r["id"])
        return {**op, "names": idx, "facets": facets, "events": events, "relations": rels}

    @staticmethod
    def _retarget(ctx: _Ctx, op: dict, target: dict) -> dict | None:
        """The op with ids that exist in the new document, or None when its target is gone."""
        op = dict(op)
        name = op.get("op", "")
        norm = lambda s: " ".join(str(s or "").split()).casefold()  # noqa: E731
        ents = {e["id"]: e for e in ctx.doc.get("entities", [])}
        if name in ("add-entity", "set-complete", "set-license"):
            return op
        if name in ("set-type", "delete-entity", "add-name", "add-facet"):
            return op if op.get("entity") in ents else None
        if name in ("edit-name", "delete-name", "set-display-name"):
            ent = ents.get(op.get("entity"))
            if not ent:
                return None
            idx = next((k for k, n in enumerate(ent["names"]) if norm(n["value"]) == norm(target.get("text"))), None)
            if idx is None:
                # A later book without the name: only a recorded "demote" can still be redone there.
                return {k: v for k, v in op.items() if k != "index"} if op.get("mode") == "demote" else None
            return {**op, "index": idx}
        if name in ("edit-facet", "delete-facet"):
            ent = ents.get(target.get("entity"))
            if not ent:
                return None
            have = {f["id"] for f in ent["facets"]}
            if op.get("id") in have:
                return op
            f = next((f for f in ent["facets"] if norm(f["text"]) == norm(target.get("text"))), None)
            return {**op, "id": f["id"]} if f else None
        if name == "split-entity":
            return Editor._retarget_split(ctx, op, target)
        if name in ("add-relation", "add-event", "add-recap"):
            ids = [op.get("src"), op.get("dst")] if name == "add-relation" else op.get("entities", [])
            return op if all(x in ents for x in ids) else None
        kind = {"edit-relation": "relation", "delete-relation": "relation", "edit-event": "event", "delete-event": "event",
                "edit-recap": "recap", "delete-recap": "recap"}.get(name)
        if kind is None:
            return None
        pool = ctx.doc.get(kind + "s", [])
        if any(x["id"] == op.get("id") for x in pool):
            return op
        field = {"relation": "label", "event": "summary", "recap": "text"}[kind]
        for x in pool:
            if norm(x[field]) != norm(target.get("text")):
                continue
            if kind == "relation" and (x["src"], x["dst"]) != (target.get("src"), target.get("dst")):
                continue
            return {**op, "id": x["id"]}
        return None
