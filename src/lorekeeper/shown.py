"""What a server that knows the reader's position may send outside the index (SPEC §7.4, §7.5, §7.6).

The Python twin of `web/static/js/chaptershown.js` and `artgate.js`; `conformance/server/` runs the same cases against
both. Dependency-free (standard library only).

`at`, where the reader is in a book: "all" (finished: nothing is held back), None (no known position: every chapter is
unread) or a dict with `p` (fraction of the book's words read) and/or `seq` (the block the reader is at, -1 before the
first block; it wins over `p`).
"""
from __future__ import annotations

import re

EPS = 1e-9


def _int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) != float("inf")


def reached(c: dict, at) -> bool:
    """Whether chapter `c` ({start?, from?}) is reached at `at`. Unknown means unread."""
    if at == "all":
        return True
    if not at or not c:
        return False
    if _int(at.get("seq")) and _int(c.get("start")):
        return c["start"] <= at["seq"]
    if _num(at.get("p")) and _num(c.get("from")):
        return c["from"] <= at["p"] + EPS
    return False


def unread_name(c: dict) -> str:
    """"Chapter 7" by the book's own number, else "Section k" by its place; never the title."""
    k = c.get("k") if _int(c.get("k")) else c.get("n") if _int(c.get("n")) else None
    if c.get("number") is not None:
        return f"Chapter {c['number']}"
    if k is not None:
        return f"Section {k}"
    return "A later chapter"


def chapter_shown(c: dict, at) -> str:
    """The name chapter `c` may be sent under: its title once reached, else its unread name."""
    if reached(c, at):
        return (c.get("title") or "").strip() or unread_name(c)
    return unread_name(c)


def placed(chapters: list[dict], total_words=None) -> list[dict]:
    """The chapters with `k` (their place among the story chapters, else among all) and, when the word counts are known,
    `from` (the fraction of the book's words before the chapter). Input order is book order."""
    chapters = chapters or []
    words = [c.get("words") if _num(c.get("words")) else None for c in chapters]
    known = _num(total_words) and total_words > 0 and all(w is not None for w in words)
    after = float(sum(words)) if known else 0.0
    out, story = [], 0
    for i, c in enumerate(chapters):
        if c.get("story") is False:
            k = i + 1
        else:
            story += 1
            k = story
        frm = max(0.0, (total_words - after) / total_words) if known else c.get("from")
        if known:
            after -= words[i]
        d = {**c, "k": k}
        if _num(frm):
            d["from"] = frm
        out.append(d)
    return out


def mask_titles(text, chapters: list[dict], at) -> str:
    """`text` with every unread chapter's title replaced by its unread name, for text the app did not write (a run's log
    line). Case-insensitive, whole words, longest title first; titles under 3 characters are left alone."""
    if not text or at == "all":
        return text
    by: dict[str, str] = {}
    for c in chapters or []:
        if reached(c, at):
            continue
        t = str(c.get("title") or "").strip()
        if len(t) >= 3:
            by[t.lower()] = unread_name(c)
    if not by:
        return text
    pat = "|".join(re.escape(t) for t in sorted(by, key=len, reverse=True))
    rx = re.compile(rf"(?<![^\W_])(?:{pat})(?![^\W_])", re.I)
    return rx.sub(lambda m: by.get(m.group(0).lower(), "a later chapter"), str(text))


def visible_art(manifest: dict, ords: dict, position: int, finished: bool) -> list[dict]:
    """The pictures of one book's art set that may be sent at the reader's position (an ordinal in `ords`, -1 before the
    first anchor); `finished` says the whole book is revealed. An unknown anchor is never sent."""
    pics = manifest.get("pictures") if isinstance(manifest, dict) else None
    out = []
    for r in pics if isinstance(pics, list) else []:
        if not isinstance(r, dict) or not all(isinstance(r.get(k), str) for k in ("id", "from", "kind")):
            continue
        o = ords.get(r["from"])
        if o is None:
            continue
        if finished or (_int(position) and position >= 0 and o <= position):
            out.append(r)
    return out


# ---- faces (SPEC-free, art sets only): one face per character per series, filed in the book its facts come from --------

def first_appearances(doc: dict, ords: dict) -> dict[str, int]:
    """entity id -> the ordinal, in `ords` (this book's anchors), of its first appearance in this book: the earliest of its own
    `from` and its names' `from`. An entity with no anchor of this book is left out."""
    out: dict[str, int] = {}
    for e in (doc or {}).get("entities", []) or []:
        if not isinstance(e, dict) or not isinstance(e.get("id"), str):
            continue
        at = [ords[a] for a in [e.get("from"), *(n.get("from") for n in e.get("names", []) or [] if isinstance(n, dict))]
              if isinstance(a, str) and a in ords]
        if at:
            out[e["id"]] = min(at)
    return out


def face_shown(rec: dict, *, here: bool, ords: dict, firsts: dict, position: int, whole: bool, book_finished: bool = False) -> bool:
    """Whether a face (a picture record of kind `face`) filed in some book of the series may be sent to a reader of the book
    whose anchors are `ords` and whose first appearances are `firsts` (`first_appearances`).

    `here`: the face is filed in this very book: its `from` (an anchor of this book) is at or before `position`, or the book is
    `whole` read. Otherwise the face is filed in an EARLIER series book (its anchors are not this book's and are never compared with
    them): it is shown when that book is finished (`book_finished`), and also when the entity has appeared in this book by
    `position` (`firsts`), whether or not the earlier book is finished. That is the one exception to "an unfinished earlier book
    shows nothing": a face is written from first-description facts only, never from a later turn, and the reader has already met
    the character here. The face's `faceFacts` sentences are not covered by the exception: they follow `visible_face_facts`."""
    if not isinstance(rec, dict) or rec.get("kind") != "face" or not isinstance(rec.get("id"), str) \
            or not isinstance(rec.get("target"), str):
        return False
    if here:
        return visible_at(rec.get("from"), ords, position, whole)
    if book_finished is True:
        return True
    seen = firsts.get(rec["target"])
    return seen is not None and (whole is True or (_int(position) and position >= 0 and seen <= position))


def visible_earlier_faces(manifest: dict, *, ords: dict, firsts: dict, position: int, whole: bool, book_finished: bool) -> list[dict]:
    """The faces of an earlier book's art set that a reader of this book may be sent (`face_shown` with `here=False`)."""
    pics = manifest.get("pictures") if isinstance(manifest, dict) else None
    return [r for r in pics if face_shown(r, here=False, ords=ords, firsts=firsts, position=position, whole=whole,
                                         book_finished=book_finished)] if isinstance(pics, list) else []


def visible_face_facts(facts, *, book: str, items: dict, ords: dict, position: int, finished=(), whole: bool = False) -> list[dict]:
    """The sentences of a face's `faceFacts` ([{item, book, text}]) a reader may be sent, each by its own item: one of this
    `book` when the item's `from` (`items`: item id -> anchor id of this book) is at or before `position` (or the book is
    `whole` read); one of an earlier book only when that book is in `finished`. The rest are dropped, never counted."""
    done = set(finished or ())
    out = []
    for f in facts if isinstance(facts, list) else []:
        if not isinstance(f, dict) or not all(isinstance(f.get(k), str) for k in ("item", "book", "text")):
            continue
        if f["book"] == book:
            if visible_at(items.get(f["item"]), ords, position, whole):
                out.append(f)
        elif f["book"] in done:
            out.append(f)
    return out


def visible_at(frm, ords: dict, position: int, finished: bool = False) -> bool:
    o = ords.get(frm) if isinstance(frm, str) else None
    return o is not None and (finished is True or (_int(position) and position >= 0 and o <= position))


def unfinished_sources(inherits, *, book=None, finished=(), earlier=(), fallback=False) -> list[str]:
    """The earlier books whose content a text uses and the reader has not finished; [] means it may be sent."""
    done = set(finished or ())
    need = [b for b in inherits if isinstance(b, str)] if isinstance(inherits, list) else (list(earlier) if fallback else [])
    return [b for b in need if b != book and b not in done]


def visible_world(world, *, ords, position, book=None, finished=(), earlier=()) -> dict | None:
    """The background note a reader may be sent in the book being read, or None."""
    if not isinstance(world, dict) or not isinstance(world.get("text"), str) or not world["text"].strip():
        return None
    carries = world.get("inherited") is True or isinstance(world.get("base"), str)
    if unfinished_sources(world.get("inherits"), book=book, finished=finished, earlier=earlier, fallback=carries):
        return None
    if world.get("inherited") is True:
        return {"text": world["text"], "own": False}
    if visible_at(world.get("from"), ords or {}, position, False):
        return {"text": world["text"], "own": True, "from": world.get("from")}
    return None


def mentions_chart(chapters: list[dict], mentions: list[int], seq: int) -> dict:
    """The rows of the mentions chart: one per story chapter up to the one `seq` is in (`n` its column, 1..), a section
    that is not story counted in the column of the story chapter before it. No total, no row past the position."""
    story = [i for i, c in enumerate(chapters) if c.get("story")]
    starts = [c["start"] for c in chapters]
    cur = -1
    for i, s in enumerate(starts):
        if s <= seq:
            cur = i
    if cur < 0 or not story or cur < story[0]:
        return {"chapters": [], "current": None}
    counts = [0] * (cur + 1)
    for m in mentions:
        if m > seq:
            continue
        ch = -1
        for i, s in enumerate(starts):
            if s <= m:
                ch = i
        if ch >= 0:
            counts[ch] += 1
    rows = []
    for n, i in enumerate(story):
        if i > cur:
            break
        end = story[n + 1] if n + 1 < len(story) else i + 1
        rows.append({"n": n + 1, "title": chapters[i]["title"], "number": chapters[i].get("number"),
                     "count": sum(counts[i:min(end, cur + 1)])})
    current = None
    if chapters[cur].get("story"):
        current = {"n": story.index(cur) + 1, "number": chapters[cur].get("number"), "count": counts[cur]}
    return {"chapters": rows, "current": current}
