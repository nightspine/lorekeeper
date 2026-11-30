"""Early joins: an entry that shows two names as one before the book has linked them (no model).

A person or creature entry may hold names that are not forms of one another ("Ares" and "Fitchner", "Loki" and
"Mercury Proctor"). That is right once the book has said they are one; before that, showing both under one entry
gives a hidden identity away. For every such entry this module splits its names into forms of one name
(`merge.extends(..., loose=True)`, or the same name up to case) and, for each pair of those groups, finds

- P, where the entry first shows both: the later of the two groups' earliest name anchors, as a block of the book;
- C, where the book first links them: the first paragraph holding a name of each group, or the first of two
  neighbouring paragraphs holding one each ("..., Lazarus." / "I am Darrow."), so a name anchored on either of the
  two is not an early join. Text of earlier series books counts as read: a link
  found there is a link before this book begins.

A pair with C after P, or with no C at all, is an early join. Used by `lorekeeper validate --epub` (warnings),
`lorekeeper audit-joins` and the web app's merge, which refuses a merge that would create a new one
(`web/identity.py`).
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, field

from . import anchors as anchor_mod
from . import merge, text
from .epub import Block

KINDS = ("person", "creature")


@dataclass
class Join:
    entity: str                 # entry id
    shown_as: str               # the entry's display name in this index
    names_a: list[str]          # one group of names (forms of one name)
    names_b: list[str]          # the other group
    anchor: str                 # P: the anchor from which the entry shows both groups
    shown: int                  # P's block
    linked: int | None          # C: the first block where the book links the two groups, None when it never does
    shown_pct: float            # P as the share of the book's words before it (0..100)
    linked_pct: float | None
    unused: list[str] = field(default_factory=list)   # names of a group the text (this book or earlier) never uses

    def line(self) -> str:
        a, b = " / ".join(self.names_a), " / ".join(self.names_b)
        where = (f"the text links them at {self.linked_pct:.1f}%" if self.linked_pct is not None
                 else "the text never links them" + (" (it never uses " + ", ".join(self.unused) + ")" if self.unused else ""))
        return f"{self.shown_as} ({self.entity}) joins {a} and {b} at {self.shown_pct:.1f}%, before {where}"


def name_groups(names: list[str]) -> list[list[str]]:
    """The names split into forms of one name: two names are in one group when one extends the other
    (`merge.extends(..., loose=True)`: titles, shorter and fuller forms, middle initials) or they are equal up to
    case; groups are closed under that link. Names with no words are left out. Order is kept."""
    vals = list(dict.fromkeys(n for n in names if text.words(n)))
    parent = list(range(len(vals)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, a in enumerate(vals):
        for j in range(i + 1, len(vals)):
            b = vals[j]
            if a.casefold() == b.casefold() or merge.extends(a, b, loose=True):
                parent[find(j)] = find(i)
    out: dict[int, list[str]] = {}
    for i, v in enumerate(vals):
        out.setdefault(find(i), []).append(v)
    return list(out.values())


class Text:
    """Where names occur in one book: an inverted index of its words, built once."""

    def __init__(self, blocks: list[Block]) -> None:
        self.blocks = blocks
        self.where: dict[str, list[int]] = {}
        for b in blocks:
            for w in set(b.words):
                self.where.setdefault(w, []).append(b.seq)
        self._hits: dict[tuple, list[int]] = {}
        total = sum(len(b.words) for b in blocks) or 1
        self.before, run = [], 0
        for b in blocks:
            self.before.append(run)
            run += len(b.words)
        self.total = total

    def hits(self, name: str) -> list[int]:
        """Sorted seqs of the blocks whose words hold the name's words as a contiguous run."""
        nw = tuple(text.words(name))
        if not nw:
            return []
        if nw in self._hits:
            return self._hits[nw]
        cands = None
        for w in set(nw):
            s = self.where.get(w)
            if not s:
                cands = set()
                break
            cands = set(s) if cands is None else cands & set(s)
        out = []
        k = len(nw)
        for seq in sorted(cands or ()):
            ws = self.blocks[seq].words
            if any(tuple(ws[i:i + k]) == nw for i in range(len(ws) - k + 1)):
                out.append(seq)
        self._hits[nw] = out
        return out

    def group_hits(self, names: list[str]) -> list[int]:
        return sorted({s for n in names for s in self.hits(n)})

    def pct(self, seq: int) -> float:
        if not self.blocks:
            return 0.0
        seq = max(0, min(seq, len(self.blocks)))
        before = self.before[seq] if seq < len(self.blocks) else self.total
        return 100.0 * before / self.total


def first_link(a: list[int], b: list[int]) -> int | None:
    """The first block where a paragraph of `a` and one of `b` are the same or neighbours (the earlier of the two).
    Both lists sorted."""
    best = None
    for x in a:
        k = bisect_left(b, x - 1)
        while k < len(b) and b[k] <= x + 1:
            c = min(x, b[k])
            if best is None or c < best:
                best = c
            k += 1
        if best is not None and x - 1 > best:
            break
    return best


def _display(ent: dict) -> str:
    names = ent.get("names", [])
    return next((n["value"] for n in names if n.get("kind") == "primary"), names[0]["value"] if names else ent["id"])


def early_joins(doc: dict, blocks: list[Block], earlier: list[list[Block]] = (), entities: set[str] | None = None,
                book: Text | None = None, before: list[Text] | None = None) -> list[Join]:
    """Every early join of the person and creature entries of `doc` (only those in `entities`, when given), against
    the book's `blocks` and the earlier series books' (`earlier`, read before this book begins). `book` and `before`
    are prebuilt `Text`s of the same, to share across calls."""
    book = book or Text(blocks)
    before = before if before is not None else [Text(bl) for bl in earlier]
    anchors = doc.get("anchors", [])
    ords = {a["id"]: i for i, a in enumerate(anchors)}
    eff = anchor_mod.effective_locations(anchors, anchor_mod.resolve(anchors, blocks))
    out: list[Join] = []
    for ent in doc.get("entities", []):
        if ent.get("type") not in KINDS or (entities is not None and ent["id"] not in entities):
            continue
        names = ent.get("names", [])
        groups = name_groups([n["value"] for n in names])
        if len(groups) < 2:
            continue

        def first(g: list[str]) -> int:
            fold = {v.casefold() for v in g}
            return min((ords.get(n["from"], 0) for n in names if n["value"].casefold() in fold), default=0)
        starts = [first(g) for g in groups]
        hits = [book.group_hits(g) for g in groups]
        early = [[t.group_hits(g) for t in before] for g in groups]
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                if any(first_link(early[i][k], early[j][k]) is not None for k in range(len(before))):
                    continue                     # an earlier book already linked them
                p = max(starts[i], starts[j])
                loc = eff[p] if p < len(eff) else anchor_mod.INFINITY
                shown = len(blocks) if loc == anchor_mod.INFINITY else int(loc)
                c = first_link(hits[i], hits[j])
                if c is not None and c <= shown:
                    continue
                unused = [n for g, h, e in ((groups[i], hits[i], early[i]), (groups[j], hits[j], early[j]))
                          if not h and not any(e) for n in g]
                out.append(Join(ent["id"], _display(ent), groups[i], groups[j], anchors[p]["id"] if p < len(anchors) else "",
                                shown, c, round(book.pct(shown), 1), round(book.pct(c), 1) if c is not None else None,
                                unused))
    return out
