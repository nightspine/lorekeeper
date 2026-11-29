"""Anchor resolution against a reader's own copy of a book (SPEC.md §3.6–3.7).

This is the client-side half of the format: given the blocks of the EPUB the
reader actually has, find where each anchor lives and which anchors the reader
has passed. Unresolvable anchors are always pushed *later*, never earlier, so
a mismatched edition can only under-reveal.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict

from .epub import Block

INFINITY = float("inf")


def resolve(anchors: list[dict], blocks: list[Block]) -> dict[str, int | None]:
    """Map anchor id → block seq in this edition, or None if it cannot be found.

    Anchors are matched in document order; each must land strictly after the
    previous resolved anchor, which disambiguates repeated fingerprints.
    """
    by_fp: dict[str, list[int]] = defaultdict(list)
    for b in blocks:
        by_fp[b.fingerprint].append(b.seq)

    out: dict[str, int | None] = {}
    prev = -1
    for a in anchors:
        seqs = by_fp.get(a["fp"], [])
        i = bisect_right(seqs, prev)
        if i < len(seqs):
            prev = seqs[i]
            out[a["id"]] = prev
        else:
            out[a["id"]] = None
    return out


def effective_locations(anchors: list[dict], resolved: dict[str, int | None]) -> list[float]:
    """Location used for gating: an unresolved anchor takes the next resolved anchor's location."""
    eff: list[float] = [INFINITY] * len(anchors)
    nxt = INFINITY
    for i in range(len(anchors) - 1, -1, -1):
        loc = resolved.get(anchors[i]["id"])
        if loc is not None:
            nxt = loc
        eff[i] = nxt
    return eff


def frontier(anchors: list[dict], resolved: dict[str, int | None], completed_seq: int) -> str | None:
    """Last anchor revealed once the reader has finished block `completed_seq`.

    Returns None when the reader has not yet passed the first anchor.
    """
    eff = effective_locations(anchors, resolved)
    i = bisect_right(eff, completed_seq)
    return anchors[i - 1]["id"] if i else None


# ---- placing a new anchor (the generator's and the editor's rule, shared with `repair`) -------------------------

def eligible(blocks: list[Block]) -> list[int]:
    """Seqs that can carry an anchor (SPEC §3.5): at least `text.MIN_ANCHOR_WORDS` words and a fingerprint unique
    in this edition, in book order."""
    from collections import Counter

    from . import text
    counts = Counter(b.fingerprint for b in blocks)
    return [b.seq for b in blocks if len(b.words) >= text.MIN_ANCHOR_WORDS and counts[b.fingerprint] == 1]


def anchor_id(chapters, seq: int) -> str:
    """The generator's id scheme for a block: `toc03.para12` (the 3rd toc entry, 12 blocks in), `front.para05`
    before the first entry. `chapters` are `epub.Chapter`s (or dicts with `start`) in reading order."""
    ch, start = -1, 0
    for i, c in enumerate(chapters or []):
        s = c["start"] if isinstance(c, dict) else c.start
        if s <= seq:
            ch, start = i, s
        else:
            break
    return f"front.para{seq:02d}" if ch < 0 else f"toc{ch + 1:02d}.para{seq - start:02d}"


def place(anchors: list[dict], blocks: list[Block], chapters, seq: int,
          resolved: dict[str, int | None] | None = None) -> tuple[str, bool]:
    """The anchor at block `seq` (which must be able to carry one, `eligible`), added to `anchors` in book order
    when there is none: `(id, created)`. An anchor is reused when it is at `seq`: given
    `resolved` (`resolve` over the same blocks) when it resolves there, whatever its `seq` hint says, else by its
    hint. A new one takes `anchor_id`, with `-2`, `-3`... when that id is taken, and is inserted before the first
    anchor placed after `seq` (by `resolved` when given, else by hint)."""
    def at(a: dict) -> int | None:
        if resolved is not None:       # where the anchor really is; a hint that disagrees is not trusted
            return resolved.get(a["id"])
        return a.get("seq")

    for a in anchors:
        if at(a) == seq:
            return a["id"], False
    base = anchor_id(chapters, seq)
    taken = {a["id"] for a in anchors}
    aid, n = base, 1
    while aid in taken:
        n += 1
        aid = f"{base}-{n}"
    pos = next((i for i, a in enumerate(anchors) if (at(a) if at(a) is not None else -1) > seq), len(anchors))
    anchors.insert(pos, {"id": aid, "fp": blocks[seq].fingerprint, "seq": seq})
    return aid, True
