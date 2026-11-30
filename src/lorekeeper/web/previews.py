"""Style previews from the book itself: one opening scene of a book drawn in every style, once per image provider.

The shared previews (`static/styles/<slug>.webp`, and a saved style's own in `web/styles.py`) all show the Mad Tea-Party.
These show a moment of the book being read instead, so a person choosing a style sees it on their own book. They are kept
apart from the art sets, in `lorekeeper-data/previews/<textHash>/`, so nothing ever takes them for pictures of the book:

    previews.json   {scene: {kind, target, chapter, storyChapter, anchor, opening, summary, body, writer, chosen, created},
                     items: {<provider>: {<style slug>: {file, model, quality, cost, created, text, reference}}}}
    <provider>-<slug>.<ext>

`text` is the style words a preview was drawn from and `reference` the sha of the style picture sent with it (null for
none), so a saved style whose words or picture changed reads as stale, as its shared preview does. A new scene clears
`items`; the old files go only after the new json is written.

The scene comes from the opening, the first `OPENING_CHAPTERS` story chapters (`jobs.is_story`), which is safe to show
before the book is begun and holds the default: `opening` asks the pipeline (`Illustrator.opening_moments`) and then keeps
only moments of those chapters, whatever it returned (an event by its anchor, a plate by the chapter its anchor's recap
belongs to, `chapters.recap_chapter`). For a reader at a position (`moments(..., upto)`) any later drawable moment reached
there may be chosen too (`Illustrator.scene_moments`, checked again here by anchor ordinal). The stored scene records
whether it came from the opening (`opening`, absent on older records, all of which did); one that did not is shown, and its
files served, only to a request whose position reaches its anchor (the app's `preview_shown`). The prompt body is written
once per scene by the scene writer at the moment's own anchor, with no earlier series book finished and no reference
pictures, then drawn with each style's sentence.

The book's picture style, the style its new pictures start from, is not kept here but beside its art sets
(`ArtStore.book_style`, `art/<textHash>/style.json`).
"""

from __future__ import annotations

import copy
import json
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

from .. import art
from ..chapters import ANCHOR_WORDS, recap_chapter

HASH = re.compile(r"[0-9a-f]{64}")
PROVIDER = re.compile(r"[a-z0-9]{1,32}")          # image provider ids (no dash: the file name is <provider>-<slug>)
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
FILE = re.compile(r"[a-z0-9]{1,32}-[a-z0-9][a-z0-9-]{0,39}\.(png|jpg|webp)")
EXT = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
MIME = {v: k for k, v in EXT.items()}
OPENING_CHAPTERS = art.OPENING_CHAPTERS   # the story chapters a preview scene may come from
CAP = 5.0                  # USD: the most one previews job may cost (the route refuses a bigger estimate)
QUALITY = "draft"          # the cheapest level, through `llm.nearest_quality`
BODY_STYLE = "digital-art"  # the style the scratch Illustrator is made with; the body never depends on it


def now_ms() -> int:
    return int(time.time() * 1000)


class PreviewStore:
    def __init__(self, data_dir: Path) -> None:
        self.root = data_dir / "previews"
        self._locks: dict[str, threading.RLock] = {}
        self._guard = threading.Lock()

    def folder(self, text_hash: str) -> Path:
        if not HASH.fullmatch(text_hash or ""):
            raise KeyError(text_hash)
        return self.root / text_hash

    def lock(self, text_hash: str) -> threading.RLock:
        with self._guard:
            return self._locks.setdefault(text_hash, threading.RLock())

    def get(self, text_hash: str) -> dict | None:
        try:
            p = self.folder(text_hash) / "previews.json"
        except KeyError:
            return None
        try:
            data = json.loads(p.read_text()) if p.is_file() else None
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        data.setdefault("scene", None)
        if not isinstance(data.get("items"), dict):
            data["items"] = {}
        return data

    def _write(self, text_hash: str, data: dict) -> None:
        d = self.folder(text_hash)
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / f"previews.{uuid.uuid4().hex}.tmp"
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        tmp.replace(d / "previews.json")

    def _drop(self, text_hash: str, files) -> None:
        d = self.folder(text_hash)
        for f in files:
            if isinstance(f, str) and FILE.fullmatch(f):
                (d / f).unlink(missing_ok=True)

    def set_scene(self, text_hash: str, scene: dict) -> dict:
        """A new scene: `items` cleared, the old files removed once the new json is written."""
        with self.lock(text_hash):
            data = {"scene": scene, "items": {}}
            self._write(text_hash, data)
            d = self.folder(text_hash)       # every preview file, listed or not: the old scene's pictures all go
            self._drop(text_hash, [f.name for f in d.iterdir() if f.is_file() and FILE.fullmatch(f.name)])
            return data

    def put(self, text_hash: str, provider: str, slug: str, data: bytes, mime: str, meta: dict) -> dict:
        """File one preview (a provider and a style), replacing that one only. Returns its item."""
        if not PROVIDER.fullmatch(provider or "") or not SLUG.fullmatch(slug or ""):
            raise KeyError((provider, slug))
        ext = EXT.get(mime, "png")
        name = f"{provider}-{slug}.{ext}"
        with self.lock(text_hash):
            cur = self.get(text_hash) or {"scene": None, "items": {}}
            d = self.folder(text_hash)
            d.mkdir(parents=True, exist_ok=True)
            tmp = d / f"{name}.{uuid.uuid4().hex}.tmp"
            tmp.write_bytes(data)
            tmp.replace(d / name)
            old = ((cur["items"].get(provider) or {}).get(slug) or {}).get("file")
            item = {"file": name, "created": now_ms(), **meta}
            cur["items"].setdefault(provider, {})[slug] = item
            self._write(text_hash, cur)
            if old and old != name:
                self._drop(text_hash, [old])
            return item

    def path(self, text_hash: str, provider: str, slug: str) -> Path | None:
        """A preview's file, only when the json lists it under its own `<provider>-<slug>.<ext>` name."""
        if not PROVIDER.fullmatch(provider or "") or not SLUG.fullmatch(slug or ""):
            return None
        data = self.get(text_hash)
        item = (((data or {}).get("items") or {}).get(provider) or {}).get(slug)
        f = item.get("file") if isinstance(item, dict) else None
        if not isinstance(f, str) or not re.fullmatch(rf"{re.escape(provider)}-{re.escape(slug)}\.(png|jpg|webp)", f):
            return None
        p = self.folder(text_hash) / f
        return p if p.is_file() else None

    def remove(self, text_hash: str) -> bool:
        with self.lock(text_hash):
            try:
                d = self.folder(text_hash)
            except KeyError:
                return False
            if not d.is_dir():
                return False
            for f in d.iterdir():
                if f.is_file():
                    f.unlink(missing_ok=True)
            try:
                d.rmdir()
            except OSError:
                pass
            return True


def stale(item: dict, words: str, ref_sha: str | None) -> bool:
    """A preview drawn from other style words, or with another style picture sent (or none), is stale."""
    return item.get("text") != words or item.get("reference") != ref_sha


# ---- the scratch Illustrator: a book's index read for its opening, writing nothing anywhere

class ScratchSink:
    """An art set kept in memory, seeded with a copy of a real set's manifest (for a fresh screening): the prompt path may
    cache what it works out, and none of it is ever written to the art store."""

    def __init__(self, seed: dict | None = None) -> None:
        self.m = copy.deepcopy(seed) if seed else None
        if self.m is not None:
            # the seed is read only for its screening; it is of whatever style the real set has, and the body never
            # depends on the style, so the copy takes the scratch Illustrator's (art.py refuses a sink of another style)
            self.m["style"] = BODY_STYLE

    def manifest(self) -> dict | None:
        return copy.deepcopy(self.m) if self.m else None

    def save(self, manifest: dict) -> None:
        self.m = copy.deepcopy(manifest)

    def put(self, file: str, data: bytes) -> None:
        pass

    def read(self, file: str) -> bytes | None:
        return None


def illustrator(doc: dict, book, prior: list[dict], text, seed: dict | None = None):
    """An Illustrator over the book (earlier series books only read, never finished for the body) that writes nothing:
    every sink is a `ScratchSink`. `seed` a manifest of one of the book's sets, for its screening."""
    books = [art.Book(d, None, ScratchSink(), None, draw=False) for d in prior]
    books.append(art.Book(doc, book, ScratchSink(seed), "main"))
    return art.Illustrator(books, text, None, BODY_STYLE, portraits=None, log=lambda m: None, pause=0,
                           cheap_text=text, portrait_text=text)


def _field(m, name: str, default=None):
    return m.get(name, default) if isinstance(m, dict) else getattr(m, name, default)


def opening(il, is_story: Callable[[str, int], bool]) -> list[dict]:
    """The opening's drawable moments as dicts {kind, target, chapter, storyChapter, anchor, summary, moment, opening}
    (`moment` the pipeline's own object, for `preview_body`), in the pipeline's order. Only moments of the first
    `OPENING_CHAPTERS` story chapters are kept, whatever the pipeline returned (`_story_chapter`)."""
    b = il.books[-1]
    story = [c for c in b.chapters if is_story(c["title"], c.get("words", 0))][:OPENING_CHAPTERS]
    if not story:
        return []
    got = il.opening_moments(-1, OPENING_CHAPTERS, story=is_story)
    out = []
    for m in got or []:
        anchor = _field(m, "anchor")
        if anchor not in b.seq_of:
            continue
        kind, target = _field(m, "kind"), _field(m, "target")
        if kind not in ("plate", "event") or not isinstance(target, str) or not target:
            continue
        at = _story_chapter(b, story, kind, target, b.seq_of[anchor])
        if at is None:
            continue
        out.append({"kind": kind, "target": target, "chapter": _field(m, "chapter") or story[at]["title"],
                    "storyChapter": at + 1, "anchor": anchor, "summary": str(_field(m, "summary") or ""), "moment": m,
                    "opening": True})
    return out


def keeps(want: str | None, scene: dict | None) -> frozenset[str]:
    """The event targets `moments` keeps even where a plate shows them: the one asked for and the stored scene's, when it
    is an event (chosen before its chapter was finished, it stays choosable once the chapter's plate shows it)."""
    out = {want} if isinstance(want, str) and want else set()
    if isinstance(scene, dict) and scene.get("kind") == "event" and isinstance(scene.get("target"), str):
        out.add(scene["target"])
    return frozenset(out)


def in_opening(il, scene: dict, is_story: Callable[[str, int], bool]) -> bool:
    """Whether a stored scene's moment lies in the opening as the book reads now: its anchor in the first
    `OPENING_CHAPTERS` story chapters, by the rule `opening` keeps moments by (`_story_chapter`, so a plate anchored just
    past its chapter counts exactly when `opening` would offer it)."""
    b = il.books[-1]
    story = [c for c in b.chapters if is_story(c["title"], c.get("words", 0))][:OPENING_CHAPTERS]
    kind, target, s = scene.get("kind"), scene.get("target"), b.seq_of.get(scene.get("anchor"))
    if not story or s is None or kind not in ("plate", "event") or not isinstance(target, str):
        return False
    return _story_chapter(b, story, kind, target, s) is not None


def chapter_start(il, kind: str | None, target, anchor) -> int | None:
    """The first block of the chapter a moment is of (book `il.books[-1]`'s plan): a plate's chapter by its plan title, an
    event's by its anchor's block; None when neither is known."""
    b = il.books[-1]
    if kind == "plate" and isinstance(target, str):
        c = next((c for c in b.chapters if c["title"] == target), None)
    else:
        c = b.chapter_of(anchor) if anchor in b.seq_of else None
    return c["lo"] if c else None


def chapter_reached(il, kind: str | None, target, anchor, reach: int | None) -> bool:
    """Whether the chapter a moment is of starts at or before block `reach` (the block the reader is in, finished mode):
    the chapter being read and every earlier one. A chapter past it is unread, and nothing of it (its title, a plate's
    target, a moment's summary) goes to that reader. `reach` None: no position, every chapter counts as reached here
    (the opening is offered as before)."""
    if reach is None:
        return True
    lo = chapter_start(il, kind, target, anchor)
    return lo is not None and lo <= reach


def moments(il, is_story: Callable[[str, int], bool], upto: str | None = None,
            keep: frozenset[str] = frozenset(), reach: int | None = None) -> list[dict]:
    """The moments a person may choose for the previews: the opening's (`opening`, always offered, the default among them)
    and, for a reader at anchor `upto` (an anchor id of the book, finished mode; None: the opening only), every later
    drawable moment reached there (`Illustrator.scene_moments`), each checked again here: its anchor's ordinal at or before
    `upto`'s, whatever the pipeline returned. A later event that a plate listed here shows (its main moment) is not listed
    twice, unless it is in `keep` (`keeps`: the scene asked for or stored). Same dicts as `opening`, `opening` False for a
    later one. With `reach` (the block the reader is in) an opening moment of a chapter that starts after it is left out:
    a reader in Chapter I is never offered Chapter II's title or moments (`chapter_reached`)."""
    out = [m for m in opening(il, is_story) if chapter_reached(il, m["kind"], m["target"], m["anchor"], reach)]
    b = il.books[-1]
    if upto is None or upto not in b.ord_of:
        return out
    limit = b.ord_of[upto]
    story = [c for c in b.chapters if is_story(c["title"], c.get("words", 0))]
    seen = {(m["kind"], m["target"]) for m in out}
    shown = {_field(m["moment"], "event") for m in out if m["kind"] == "plate"} - {None}
    later = []
    got = list(il.scene_moments(-1, limit, story=is_story) or [])
    shown |= {_field(m, "event") for m in got if _field(m, "kind") == "plate" and _field(m, "anchor") in b.ord_of
              and b.ord_of[_field(m, "anchor")] <= limit} - {None}
    for m in got:
        anchor, kind, target = _field(m, "anchor"), _field(m, "kind"), _field(m, "target")
        if anchor not in b.ord_of or anchor not in b.seq_of or b.ord_of[anchor] > limit:
            continue
        if kind not in ("plate", "event") or not isinstance(target, str) or not target or (kind, target) in seen:
            continue
        if kind == "event" and target in shown and target not in keep:
            continue
        s = b.seq_of[anchor]
        if kind == "plate":
            at = next((i for i, c in enumerate(story) if c["title"] == target), None)
        else:
            at = next((i for i, c in enumerate(story) if c["lo"] <= s <= c["hi"]), None)
        if at is None or not chapter_reached(il, kind, target, anchor, reach):
            continue
        seen.add((kind, target))
        later.append({"kind": kind, "target": target, "chapter": _field(m, "chapter") or story[at]["title"],
                      "storyChapter": at + 1, "anchor": anchor, "summary": str(_field(m, "summary") or ""), "moment": m,
                      "opening": False})
    plates = [m for m in later if m["kind"] == "plate"]
    events = [m for m in later if m["kind"] == "event"]
    return out + plates + events


def reached(b, anchor: str | None, upto: str | None) -> bool:
    """Whether anchor `anchor` of book `b` is at or before anchor `upto` (both of `b`; False when either is unknown)."""
    return bool(anchor in b.ord_of and upto in b.ord_of and b.ord_of[anchor] <= b.ord_of[upto])


_REPEAT = re.compile(r" \(\d+\)$")      # the plan's " (2)" on a repeated chapter title


def _story_chapter(b, story: list[dict], kind: str, target: str, s: int) -> int | None:
    """The place among the opening's story chapters of a moment whose anchor is block `s`, else None. An event goes by its
    anchor's blocks. A plate goes by the chapter it is of, as #181 places a chapter's recap (`chapters.recap_chapter`): its
    anchor is the chapter's last, often its recap's, which lands in the next chapter's first long paragraph, so the chapter
    the anchor's blocks fall in would drop the opening's last plate. It counts only when the plate names that same story
    chapter (`target` is the plan's title), so a later chapter's plate never passes as an opening one, and only up to the
    first block after that chapter that can carry an anchor, and only when nothing revealed there comes from after the
    chapter (`_past`): never anything of the next chapter."""
    if kind == "plate" and b.epub is not None and b.epub.chapters:
        toc, words = b.epub.chapters, [len(x.words) for x in b.epub.blocks]
        k = recap_chapter(toc, s, _REPEAT.sub("", target), words)
        at = next((i for i, c in enumerate(story) if k is not None and c["n"] == k + 1 and c["title"] == target), None)
        end = toc[k + 1].start if at is not None and k + 1 < len(toc) else None
        if end is not None and s >= end and (any(w >= ANCHOR_WORDS for w in words[end:s]) or _past(b, end, s)):
            return None
        return at
    return next((i for i, c in enumerate(story) if c["lo"] <= s <= c["hi"]), None)


def _past(b, end: int, s: int) -> bool:
    """Whether anything the index reveals in blocks end..s (a plate's anchor past its chapter) comes from the text after
    the chapter: an item with evidence at or after block `end`, or a new name there for an entity met earlier (names carry
    no evidence). An entity first met there does not count by itself: whatever would tie it to the plate's material (an
    event, a tie, a detail) carries evidence and is checked, and one that earlier material already refers to (only a
    hand edit makes that) counts. Such a plate is not offered, since its body is written from
    everything revealed at its anchor."""
    seq = b.seq_of
    here = lambda a: a in seq and end <= seq[a] <= s                      # noqa: E731
    late = lambda x: any(a not in seq or seq[a] >= end for a in x.get("evidence") or ())  # noqa: E731
    d = b.doc
    before = lambda a: a in seq and seq[a] < end                          # noqa: E731
    linked = set()                     # entities that material before `end` refers to (an event, its setting, a tie)
    for x in d.get("events") or ():
        if before(x.get("from")):
            linked.update(x.get("entities") or ())
            linked.add(((x.get("setting") or {}).get("place")))
    for x in d.get("relations") or ():
        if before(x.get("from")):
            linked.update((x.get("src"), x.get("dst")))
    for e in d.get("entities") or ():
        if here(e.get("from")) and e.get("id") in linked:
            return True                    # first met here but already linked earlier (a hand edit): its names would leak
        if any(here(n.get("from")) and n.get("from") != e.get("from") for n in e.get("names") or ()):
            return True                    # a new name for someone already met: the entry's "also" would carry it
        if any(here(f.get("from")) and late(f) for f in e.get("facets") or ()):
            return True
    return any(here(x.get("from")) and late(x) for k in ("events", "relations", "recaps") for x in d.get(k) or ())


def public_moment(m: dict) -> dict:
    return {k: m[k] for k in ("kind", "target", "chapter", "storyChapter", "summary")}


def choose(moments: list[dict], want: str | None, scene: dict | None) -> dict | None:
    """The moment to draw: the one asked for (None when it is not among them), else the stored scene's when it is still
    among them, else the pipeline's default over the opening's moments (`Illustrator.default_moment`: the first moment that
    shows an event), never a later one."""
    if want is not None:
        return next((m for m in moments if m["target"] == want), None)
    if scene:
        hit = next((m for m in moments if m["target"] == scene.get("target") and m["kind"] == scene.get("kind")), None)
        if hit:
            return hit
    first = art.Illustrator.default_moment([m["moment"] for m in moments if m.get("opening", True)])
    return next((m for m in moments if m["moment"] is first), None)


def same_scene(scene: dict | None, m: dict) -> bool:
    """The stored scene is this moment as it stands now (a rebuilt index may move or reword it), with a body."""
    return bool(scene and scene.get("body") and all(scene.get(k) == m[k] for k in ("kind", "target", "anchor", "summary")))


def scene_record(m: dict, pr, writer: dict | None, chosen: str) -> dict:
    body = (getattr(pr, "body", "") or getattr(pr, "scene", "") or "").strip()
    return {**public_moment(m), "anchor": m["anchor"], "opening": bool(m.get("opening", True)), "body": body,
            "writer": getattr(pr, "written_by", None) or writer, "chosen": chosen, "created": now_ms()}
