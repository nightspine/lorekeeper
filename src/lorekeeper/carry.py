"""The place a scene's later events share: an event with no setting of its own takes the place an earlier event of the
same scene linked (`carry_places`). No model call, nothing written to the index: the pictures pipeline works it out at
use time (`Illustrator._setting_place`). Only events, blocks, separators and names at or before an event are read for it,
so a result never depends on anything later in the book (the prefix property, tested)."""
from __future__ import annotations

import zipfile
from bisect import bisect_left, bisect_right
from collections import Counter

from . import epub, text
from .generate import is_scene_break, match_place

STOPS = ("chapter", "break", "own setting", "named another place", "not revealed")


class _SepParser(epub._BlockParser):
    """The block parser, also noting where a separator the text model drops stands: an `<hr>` or a block with no words.
    Each is a position in the parser's block order: it lies before every block of that order or later."""

    def __init__(self, block_tags) -> None:
        super().__init__(block_tags)
        self.hr: list[int] = []
        self.span: dict[int, int] = {}      # block order -> the last block order started inside it

    def handle_starttag(self, tag, attrs):
        if tag == "hr" and not self._skip:
            self.hr.append(self._order)
        super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in self._block_tags and self._stack and tag not in epub.SKIP_TAGS:
            self.span[self._stack[-1][0]] = self._order - 1
        super().handle_endtag(tag)

    def handle_startendtag(self, tag, attrs):
        if tag == "hr" and not self._skip:
            self.hr.append(self._order)
        super().handle_startendtag(tag, attrs)


def separators(book: epub.Book, counts: Counter | None = None) -> set[int]:
    """Where the book has a separator its blocks do not show: `s` is in the set when one stands between block `s` and
    block `s + 1` (an `<hr>`, or a paragraph with no words: `* * *`, an ornament, a blank line). Read from the raw XHTML of
    the book's own file; the blocks, their seqs and every text hash are untouched. `counts` gets "hr" and "wordless". Empty
    when the file cannot be reopened."""
    out: set[int] = set()
    if not book.path or not book.docs:
        return out
    try:
        z = zipfile.ZipFile(book.path)
    except (OSError, zipfile.BadZipFile):
        return out
    with z:
        for doc in book.docs:
            try:
                source = z.read(doc.path).decode("utf-8", errors="replace")
            except KeyError:
                continue
            tags = epub._parse_blocks(source)._block_tags     # the block set the book's own reading chose for this document
            p = _SepParser(tags)
            p.feed(source)
            p.close()
            kept = [o for o, raw in p.blocks if text.words(raw)]
            # a wordless block that only wraps a later kept block (a list item, a wrapper div) separates nothing
            wraps = lambda o: any(o < k <= p.span.get(o, o) for k in kept)
            marks = [(o + 1, "wordless") for o, raw in p.blocks if not text.words(raw) and not wraps(o)] + [(o, "hr") for o in p.hr]
            for m, kind in marks:
                n = bisect_right([o for o in kept], m - 1)      # kept blocks of the document before the mark
                s = doc.first + n - 1                            # the block before it; doc.first - 1 at the start
                if s < 0 or s + 1 >= len(book.blocks):
                    continue                                     # before the first block or after the last: separates nothing
                out.add(s)
                if counts is not None:
                    counts[kind] += 1
    return out


def _ordinals(doc: dict) -> dict[str, int]:
    return {a["id"]: i for i, a in enumerate(doc.get("anchors", []))}


def carry_places(doc: dict, seq_of: dict[str, int], blocks, chapter_starts: list[int], breaks=frozenset(),
                 stats: Counter | None = None) -> dict[str, str]:
    """{event id: place id} for the events that take the place of an earlier event of the same scene. An event E takes
    the place P of the previous event D (events in reading order: anchor ordinal, then index order) when D has one (its
    own `setting.place`, or one carried to it, so a chain carries and stops where a link fails), D and E are in the same
    chapter (`chapter_starts`, the seqs where chapters begin), no scene break lies between D's block and E's (a heading
    block, `is_scene_break`, or a separator in `breaks`, see `separators`), E has no `setting` of its own, E's summary names
    no other place entity revealed by then (`match_place`'s name rule; P or none is fine), and P is revealed at E. Only
    what stands at or before E is read. `stats` counts what stopped a carry (`STOPS`) and "carried"."""
    ords = _ordinals(doc)
    top = len(ords) + 1
    ents = [(e["id"], e["type"] == "place", ords.get(e["from"], top), [(n["value"], ords.get(n["from"], top)) for n in e.get("names", [])])
            for e in doc.get("entities", [])]
    events = [(ords[e["from"]], k, e) for k, e in enumerate(doc.get("events", [])) if e.get("from") in ords and e["from"] in seq_of]
    events.sort(key=lambda t: (t[0], t[1]))
    here = {e[0] for e in ents}
    heads = [b.seq for b in blocks if is_scene_break(b.raw, len(b.words))]
    cut = sorted(breaks)
    starts = sorted(chapter_starts)
    out: dict[str, str] = {}
    prev: tuple[dict, str | None] | None = None        # the previous event and its place, own or carried
    for at, _, ev in events:
        own = (ev.get("setting") or {}).get("place")
        place: str | None = own or None          # a place of an earlier book counts too: the view at use time decides
        if prev and prev[1] and not ev.get("setting"):
            d, p = prev
            sd, se = seq_of[d["from"]], seq_of[ev["from"]]
            stop = None
            if bisect_right(starts, sd) != bisect_right(starts, se):
                stop = "chapter"
            elif bisect_right(heads, se) > bisect_right(heads, sd) or bisect_right(cut, se - 1) > bisect_left(cut, sd):
                stop = "break"
            else:
                seen = [(eid, pl, [v for v, f in names if f <= at]) for eid, pl, ef, names in ents if ef <= at]
                if p in here and not any(eid == p for eid, pl, n in seen):
                    stop = "not revealed"              # a link the place's own names do not yet back at E: never carried
                else:
                    others = [x for eid, pl, n in seen if not pl for x in n]
                    named = match_place(ev.get("summary", ""), [(eid, n) for eid, pl, n in seen if pl and n], others)
                    if named and named != p:         # one call over every revealed place, P included: the best match decides
                        stop = "named another place"
            if stop:
                if stats is not None:
                    stats[stop] += 1
            else:
                place = p
                out[ev["id"]] = p
                if stats is not None:
                    stats["carried"] += 1
        elif prev and prev[1] and ev.get("setting") and stats is not None:
            stats["own setting"] += 1
        prev = (ev, place)
    return out
