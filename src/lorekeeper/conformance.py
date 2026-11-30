"""Conformance cases (SPEC.md §10): inputs + the exact view a client must produce.

A case file looks like:

    {"description": "...",
     "series": "../examples/sherlock-holmes/series.json",   # optional, relative to the case
     "indexes": ["../examples/sherlock-holmes/study-in-scarlet.json"],
     "order": null, "finished": null,
     "position": {"book": "study-in-scarlet", "anchor": "ch2.para21"},
     "expect": { ...view... }}

Locator cases live in `<dir>/locators/` (SPEC §3.7). They need a real EPUB, so a case whose edition is
missing from this checkout is skipped, not failed:

    {"description": "...", "edition": "corpus/pg244/pg244.epub",
     "index": "examples/sherlock-holmes/study-in-scarlet.json",       # both relative to the repository root
     "locator": {"cfi": "epubcfi(/6/10!/4/2/14/1:12)"},
     "expect": {"seq": 36, "exact": true, "finished": "ch1.para05", "inclusive": "ch1.para06"}}

`finished` is the current anchor in the §3.7 "finished" mode (the block being read does not count);
`inclusive` counts it. Anchors come from fingerprint resolution against `edition`, never from seq hints.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from . import epub, gating, locators


def _compute(case: dict, base: Path) -> dict:
    load = lambda p: json.loads((base / p).read_text())  # noqa: E731
    series = load(case["series"]) if case.get("series") else None
    finished = set(case["finished"]) if case.get("finished") is not None else None
    pos = gating.Position(case["position"]["book"], case["position"]["anchor"])
    return gating.view([load(p) for p in case["indexes"]], pos, series, case.get("order"), finished)


def cases(directory: str | Path) -> list[Path]:
    return sorted(Path(directory).glob("*.json"))


def check(path: Path) -> tuple[bool, dict, dict]:
    case = json.loads(path.read_text())
    actual = _compute(case, path.parent)
    return actual == case["expect"], case["expect"], actual


def regenerate(path: Path) -> None:
    case = json.loads(path.read_text())
    case["expect"] = _compute(case, path.parent)
    path.write_text(json.dumps(case, indent=2, ensure_ascii=False) + "\n")


# ---- locator cases -----------------------------------------------------------------------------

def locator_cases(directory: str | Path) -> list[Path]:
    return sorted((Path(directory) / "locators").glob("*.json"))


@lru_cache(maxsize=8)
def _edition(path: str) -> epub.Book:
    return epub.read(path)


def _locator_compute(case: dict, root: Path) -> dict | None:
    """What a client must produce for the case, or None when its edition is not in this checkout."""
    edition = root / case["edition"]
    if not edition.is_file():
        return None
    book = _edition(str(edition))
    index = json.loads((root / case["index"]).read_text())
    resolved = locators.resolve_edition(index, book)
    found = locators.locate(book, case["locator"])
    return {"seq": found.seq, "exact": found.exact,
            "finished": locators.position(index["anchors"], resolved, found.seq),
            "inclusive": locators.position(index["anchors"], resolved, found.seq, inclusive=True)}


def check_locator(path: Path, root: Path | None = None) -> tuple[bool | None, dict, dict | None]:
    """(ok, expected, actual); ok is None when the case was skipped for a missing edition."""
    root = root or path.parent.parent.parent
    case = json.loads(path.read_text())
    actual = _locator_compute(case, root)
    return (None if actual is None else actual == case["expect"]), case["expect"], actual


def regenerate_locator(path: Path, root: Path | None = None) -> bool:
    root = root or path.parent.parent.parent
    case = json.loads(path.read_text())
    actual = _locator_compute(case, root)
    if actual is None:
        return False
    case["expect"] = actual
    path.write_text(json.dumps(case, indent=2, ensure_ascii=False) + "\n")
    return True


# ---- server-side gating cases (SPEC §7.5) ------------------------------------------------------
#
# `<dir>/server/*.json`, one rule per case (see conformance/server/README.md):
#
#   "chapter-names"   chapters (book order) + totalWords? + at  ->  the name each chapter may be sent under
#   "masked-text"     chapters + totalWords? + at + texts       ->  the texts with unread titles replaced
#   "art"             an art manifest, its book's anchor order, a position and finished books
#                                                            ->  {pictures, prompts, world}
#   "mentions-chart"  chapters + the blocks naming an entry + the position block  ->  {chapters, current}
#
# `at` is "all" (the book is finished), null (no known position) or {p?, seq?}. They run against `lorekeeper.shown`,
# the server's port of js/chaptershown.js and js/artgate.js; js/ runs the same files (tests/js/run_conformance.mjs).

def server_cases(directory: str | Path) -> list[Path]:
    return sorted((Path(directory) / "server").glob("*.json"))


def _server_compute(case: dict):
    """What the server must send for the case, or None when `lorekeeper.shown` is not there yet."""
    try:
        from . import shown
    except ImportError:
        return None
    rule = case["rule"]
    if rule in ("chapter-names", "masked-text"):
        chapters = shown.placed(case["chapters"], case.get("totalWords"))
        if rule == "chapter-names":
            return [shown.chapter_shown(c, case["at"]) for c in chapters]
        return [shown.mask_titles(t, chapters, case["at"]) for t in case["texts"]]
    if rule == "art":
        ords = {a: i for i, a in enumerate(case["anchors"])}
        whole = case["position"] == "all"
        pos = len(ords) - 1 if whole else (-1 if case["position"]["anchor"] is None
                                           else ords.get(case["position"]["anchor"], -1))
        book, finished, earlier = case.get("book"), case.get("finished") or [], case.get("earlier") or []
        manifest = case["manifest"]
        visible = shown.visible_art(manifest, ords, pos, whole)
        prompts = [r for r in visible if not shown.unfinished_sources(
            r.get("inherits"), book=book, finished=finished, earlier=earlier, fallback=bool(earlier))]
        world = shown.visible_world(manifest.get("world"), ords=ords, position=pos, book=book,
                                    finished=finished, earlier=earlier)
        return {"pictures": [r["id"] for r in visible], "prompts": [r["id"] for r in prompts],
                "world": world is not None}
    if rule == "mentions-chart":
        return shown.mentions_chart(case["chapters"], case["mentions"], case["seq"])
    raise ValueError(f"unknown rule {rule!r}")


def check_server(path: Path) -> tuple[bool | None, object, object]:
    """(ok, expected, actual); ok is None when the server module is missing."""
    case = json.loads(path.read_text())
    actual = _server_compute(case)
    if actual is None:
        return None, case["expect"], None
    if case["rule"] == "mentions-chart" and isinstance(actual, dict):
        actual = {"chapters": actual.get("chapters"), "current": actual.get("current"),
                  **({"total": actual["total"]} if "total" in actual else {})}
    return actual == case["expect"], case["expect"], actual


def regenerate_server(path: Path) -> bool:
    case = json.loads(path.read_text())
    actual = _server_compute(case)
    if actual is None:
        return False
    case["expect"] = actual
    path.write_text(json.dumps(case, indent=2, ensure_ascii=False) + "\n")
    return True
