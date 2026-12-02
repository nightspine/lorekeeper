"""Recaps revealed at the end of their own chapter, not in the next one (`lorekeeper repair-recaps`; no model).

A recap is revealed at an anchor, and an anchor needs a block of at least six words with a unique fingerprint
(SPEC §3.5). A chapter that ends on a short line ("“Oh God,” whispered Alex.") has no such block at its very end,
so the generator used to put the chapter's recap (and the story-so-far written with it) on the first block that can
carry one after the chapter: the next chapter's first long paragraph. A reader who has finished the chapter (or told
the Reader so, or whose reading app sits at its last page) did not see that chapter's summary until they read on.

The rule, shared by the generator and the repair: a recap of text that ends inside a chapter goes on the chapter's
last block that can carry an anchor when the blocks after it in that chapter, none of which can, hold at most
`TAIL_WORDS` words in all. Those few words are on the same screen as that block, so they are read with it; nothing
of the next chapter's text is involved. With a longer tail the recap stays where it was.

`repair` applies it to an existing index: a chapter recap (`scope: "chapter"`) anchored at the first block of a
chapter that can carry an anchor, with only that chapter's opening short blocks (a heading) before it, moves to the
previous chapter's end block by the rule, with the story recap on the same anchor, but only when every chapter
recap on that anchor is the previous chapter's by its title (one of this chapter's own keeps the anchor for all of
them); its `evidence` follows. No id or
text changes. The repaired index must have no validation error the original did not have, else nothing is kept.
"""
from __future__ import annotations

import bisect
import copy
from dataclasses import dataclass, field

from . import anchors as anchor_mod
from .epub import Book

TAIL_WORDS = 30


def end_block(book: Book, eligible: list[int], seq: int) -> int | None:
    """The block a recap of text ending at `seq` is revealed at: the first block at or after `seq` that can carry an
    anchor, unless that one lies in a later chapter and the chapter of `seq` has a block that can, at or before `seq`,
    followed only by short blocks of at most `TAIL_WORDS` words up to its end; then that block. `eligible` is
    `anchors.eligible(book.blocks)` (sorted)."""
    i = bisect.bisect_left(eligible, seq)
    after = eligible[i] if i < len(eligible) else None
    starts = [c.start for c in book.chapters]
    ch = bisect.bisect_right(starts, seq) - 1
    if ch < 0:
        return after
    end = starts[ch + 1] - 1 if ch + 1 < len(starts) else len(book.blocks) - 1
    if after is not None and after <= end:
        return after
    j = bisect.bisect_right(eligible, seq) - 1
    back = eligible[j] if j >= 0 else None
    if back is None or back < starts[ch]:
        return after
    tail = sum(len(book.blocks[s].words) for s in range(back + 1, end + 1))
    return back if tail <= TAIL_WORDS else after


@dataclass
class Change:
    recap: str
    title: str | None
    old_seq: int
    new_seq: int
    anchor: str
    created: bool

    def line(self) -> str:
        what = f"{self.recap}" + (f" ({self.title})" if self.title else " (story so far)")
        return f"{what}: seq {self.old_seq} -> {self.new_seq} ({self.anchor}{', new anchor' if self.created else ''})"


@dataclass
class Result:
    doc: dict
    changes: list[Change] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def changed(self) -> bool:
        return bool(self.changes)


def repair(index: dict, book: Book, prior: list[dict] | None = None) -> Result:
    from .repair import _errors
    doc = copy.deepcopy(index)
    res = Result(doc)
    blocks = book.blocks
    if not book.chapters or not blocks:
        return res
    eligible = anchor_mod.eligible(blocks)
    resolved = anchor_mod.resolve(doc["anchors"], blocks)
    starts = [c.start for c in book.chapters]
    title = lambda t: (t or "").strip()[:120].strip()   # the generator stores at most 120 characters
    moves: dict[str, tuple[int, int]] = {}            # old anchor id → (old seq, new seq)
    by_anchor: dict[str, list[dict]] = {}
    for r in doc.get("recaps", []):
        by_anchor.setdefault(r.get("from"), []).append(r)
    for aid, recs in by_anchor.items():
        s = resolved.get(aid)
        chapter_recs = [r for r in recs if r.get("scope") == "chapter"]
        if s is None or not chapter_recs:
            continue
        ch = bisect.bisect_right(starts, s) - 1
        if ch < 1:
            continue
        i = bisect.bisect_left(eligible, starts[ch])
        if i >= len(eligible) or eligible[i] != s:    # not the chapter's first block that can carry an anchor
            continue
        # Every chapter recap on this anchor must be the previous chapter's, by its title: one of this chapter's
        # own (a short chapter whose only anchorable block this is) keeps the anchor, and so does the story so far
        # beside it, which may tell this chapter too.
        if any(title(r.get("title")) != title(book.chapters[ch - 1].title) for r in chapter_recs):
            continue
        new = end_block(book, eligible, starts[ch] - 1)
        if new is not None and new < s:
            moves[aid] = (s, new)
    if not moves:
        return res
    before = _errors(index, book, prior)
    ids: dict[str, tuple[str, bool]] = {}
    for old, (_, new) in moves.items():
        ids[old] = anchor_mod.place(doc["anchors"], blocks, book.chapters, new, resolved)
    for r in doc.get("recaps", []):
        if r.get("from") not in moves:
            continue
        old = r["from"]
        new_id, created = ids[old]
        r["from"] = new_id
        order = {x["id"]: i for i, x in enumerate(doc["anchors"])}
        r["evidence"] = sorted({new_id if e == old else e for e in r.get("evidence", [])},
                               key=lambda a: order.get(a, len(order)))
        res.changes.append(Change(r["id"], r.get("title") if r.get("scope") == "chapter" else None,
                                  moves[old][0], moves[old][1], new_id, created))
    after = _errors(doc, book, prior)
    new_errors = sorted(after - before)
    if new_errors:
        res.problems += new_errors
    return res
