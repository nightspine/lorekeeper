"""Move names that an index reveals before the book first uses them, with no model (`lorekeeper repair-names`).

A name's first use is `validate.first_uses` (never a table of contents or a cast list). For each name revealed
before it (`validate.early_names`, names an earlier series book lists for the entity exempt), its `from` moves to
the anchor of the first block at or after that first use that can carry one (`anchors.eligible`; an anchor already
there is reused, else one is added in the generator's id scheme, `anchors.place`). Then, by the index rules
(`validate.check_index`), only ever later, never earlier:

- an entity's `from` becomes its earliest name's (not for an entity an earlier book has);
- a facet of the entity, a tie or event naming it (or an event set at it) moves to the entity's `from`;
- an item that `replaces` a moved one moves to it;
- `coverage.through` moves to the last anchor used, when a name went past it.

No id and no text changes: hand edits (`web/editor.py`) are replayed by id or original text. A name the story
text never uses is left and reported, and so is a person's name the story uses only for a relative of theirs
("son of Lord Godalming" beside "Arthur Holmwood", `validate.own_first_uses`); one it also uses for the entry
later moves there like any early name. The repaired index must have no error the original did not have and no
early name left; otherwise nothing is kept for it.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field

from . import anchors as anchor_mod
from . import validate
from .epub import Book


@dataclass
class Change:
    entity: str
    name: str
    old_seq: int | None          # where the name was revealed (the block its anchor gates at)
    new_seq: int
    anchor: str
    created: bool                 # a new anchor was added
    moved: dict[str, int] = field(default_factory=dict)    # items moved with it, by kind
    entity_from: str | None = None                          # the entity's new `from`, when it moved
    relative: int | None = None                             # the name's first use, when that one was a relative's

    def line(self) -> str:
        what = f"{self.entity} {self.name!r}: seq {self.old_seq} -> {self.new_seq} ({self.anchor}"
        what += ", new anchor)" if self.created else ")"
        if self.relative is not None:
            what += f"; seq {self.relative} uses it for a relative"
        if self.entity_from:
            what += f"; the entry now appears at {self.entity_from}"
        if self.moved:
            what += "; moved with it: " + ", ".join(f"{n} {k}{'s' if n > 1 else ''}"
                                                     for k, n in sorted(self.moved.items()))
        return what


@dataclass
class Result:
    doc: dict                                          # the repaired index (a copy; the input is not changed)
    changes: list[Change] = field(default_factory=list)
    unused: list[tuple[str, str]] = field(default_factory=list)       # (entity, name) never used in the story
    relative_only: list[tuple[str, str, int]] = field(default_factory=list)  # (entity, name, seq): only a relative's
    stuck: list[tuple[str, str, int]] = field(default_factory=list)   # (entity, name, first use): no anchor at or after it
    anchors_added: int = 0
    coverage: str | None = None                        # the new coverage.through, when it moved
    problems: list[str] = field(default_factory=list)  # why the repaired index is not kept

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def changed(self) -> bool:
        return bool(self.changes)

    def summary(self) -> str:
        moved = sum(n for c in self.changes for n in c.moved.values())
        out = (f"{len(self.changes)} name{'s' if len(self.changes) != 1 else ''} moved, {moved} item"
               f"{'s' if moved != 1 else ''} moved with them, {self.anchors_added} anchor"
               f"{'s' if self.anchors_added != 1 else ''} added")
        if self.unused:
            out += f", {len(self.unused)} never used (left)"
        if self.relative_only:
            out += f", {len(self.relative_only)} used only for a relative (left)"
        if self.stuck:
            out += f", {len(self.stuck)} with no anchor after the first use"
        return out


def _errors(doc: dict, book: Book, prior: list[dict] | None) -> set[str]:
    return {str(i) for i in validate.check_index(doc, prior) + validate.check_against_book(doc, book.blocks, book.chapters, prior)
            if i.level == "error"}


def repair(index: dict, book: Book, prior: list[dict] | None = None) -> Result:
    """Repair a copy of `index` against `book`. `prior` are the earlier series books' indexes (`[]` for none, as
    `validate.check_index`); a series book needs them (None refuses, since a returning name cannot be told from
    an early one)."""
    doc = copy.deepcopy(index)
    res = Result(doc)
    if "series" in doc and prior is None:
        res.problems.append("a series book: give the series and the earlier books' indexes")
        return res
    blocks, chapters = book.blocks, book.chapters
    before = _errors(index, book, prior)
    resolved = anchor_mod.resolve(doc["anchors"], blocks)
    eligible = anchor_mod.eligible(blocks)
    hints = [a["seq"] for a in doc["anchors"] if "seq" in a]
    # the index's last anchor: the highest seq hint (the Reader scales by it when the edition is not on hand), else,
    # for an index with no hints, the highest block an anchor resolves to
    last = max(hints) if hints else max([v for v in resolved.values() if v is not None], default=-1)
    from bisect import bisect_left

    early = validate.early_names(doc, blocks, chapters, prior)
    touched: dict[str, Change] = {}         # entity id → its last change, which items moved with it are counted on
    for x in early:
        ent = doc["entities"][x["e"]]
        if x["first"] is None and x["relative"] is not None:
            res.relative_only.append((x["entity"], x["name"], x["relative"]))
            continue
        if x["first"] is None:
            res.unused.append((x["entity"], x["name"]))
            continue
        k = bisect_left(eligible, x["first"])
        if k == len(eligible):
            res.stuck.append((x["entity"], x["name"], x["first"]))
            continue
        seq = eligible[k]
        if seq > last:
            # past everything the index covers: a new anchor there would raise the highest seq hint, which moves the
            # Reader's percentage scale when the edition is not on hand, and extend `coverage.through`
            res.problems.append(f"first use of {x['name']!r} (seq {x['first']}) is past the index's last anchor")
            continue
        aid, created = anchor_mod.place(doc["anchors"], blocks, chapters, seq, resolved)
        if created:
            resolved[aid] = seq
            res.anchors_added += 1
        ent["names"][x["n"]]["from"] = aid
        ch = Change(x["entity"], x["name"], x["at"], seq, aid, created, relative=x["relative"])
        res.changes.append(ch)
        touched[x["entity"]] = ch
    res.problems += [f"{eid} {name!r}: no block at or after its first use (seq {first}) can carry an anchor"
                     for eid, name, first in res.stuck]
    if res.changes:
        _propagate(doc, prior or [], touched, res)
    if res.changes:
        res.problems += revealed_earlier(index, doc, blocks)
        after = _errors(doc, book, prior)
        new = sorted(after - before)
        left = [e for e in after if "spoiler: name " in e]
        if new or left:
            res.problems += [*new, *[e for e in left if e not in new]]
    return res


def gated_locations(index: dict, blocks) -> dict[tuple[str, str], float]:
    """Where gating reveals every item of `index`: `{(kind, where): block seq}`, `inf` for one never reached
    (anchors.resolve + effective_locations, as gating does). Kind and path (`entities[1].names[0]`) key an item,
    since a repair changes no list's order."""
    resolved = anchor_mod.resolve(index["anchors"], blocks)
    eff = anchor_mod.effective_locations(index["anchors"], resolved)
    loc = {a["id"]: eff[i] for i, a in enumerate(index["anchors"])}
    out = {(kind, where): loc.get(item.get("from"), float("inf")) for kind, where, item in validate._items(index)}
    # Anchors are read outside the index too (picture records' `from` and `sources`, background notes, the edits
    # sidecar, the Reader's art gate), so each one's own location counts, keyed by id.
    out.update({("anchor", a["id"]): loc[a["id"]] for a in index["anchors"]})
    return out


def revealed_earlier(before: dict, after: dict, blocks) -> list[str]:
    """What `after` reveals at an earlier block than `before` did, one line each: an item, or an anchor of `before`
    (by id, which pictures and notes outside the index key on), whose gated block moved earlier (never reached
    before and reached now counts), and an anchor that is gone. A repair only moves things later, so any line here
    means it would show something the original did not: the repaired index is not kept."""
    was, now = gated_locations(before, blocks), gated_locations(after, blocks)
    items = {(k, w): i for k, w, i in validate._items(after)}
    out = []
    for key, old in was.items():
        if key not in now:
            out.append(f"anchor {key[1]} would be gone")
            continue
        at = now[key]
        if at < old:
            what = f"anchor {key[1]}" if key[0] == "anchor" else \
                f"{key[0]} {items[key].get('id') or items[key].get('value') or key[1]} ({key[1]})"
            out.append(f"{what} would be revealed at seq {int(at)}, earlier than before "
                       f"({'never' if old == float('inf') else int(old)})")
    return out


def _propagate(doc: dict, prior: list[dict], touched: dict[str, Change], res: Result) -> None:
    """Move entities and the items that must not come before them forward, until nothing moves."""
    prior_entities = {e["id"] for p in prior for e in p.get("entities", [])}
    old_through = doc["coverage"]["through"]

    def ords() -> dict[str, int]:
        return {a["id"]: i for i, a in enumerate(doc["anchors"])}

    def bump(item: dict, to: str, kind: str, cause: str | None) -> None:
        item["from"] = to
        if cause in touched:
            touched[cause].moved[kind] = touched[cause].moved.get(kind, 0) + 1

    ents = {e["id"]: e for e in doc["entities"]}
    while True:
        o = ords()
        moved = False
        for e in doc["entities"]:
            if e["id"] in prior_entities or not e.get("names"):
                continue
            first = min((n for n in e["names"] if n.get("from") in o), key=lambda n: o[n["from"]], default=None)
            if first is not None and e.get("from") in o and o[e["from"]] < o[first["from"]]:
                e["from"] = first["from"]
                if e["id"] in touched:
                    touched[e["id"]].entity_from = first["from"]
                moved = True
            for f in e.get("facets", []):
                if e.get("from") in o and f.get("from") in o and o[f["from"]] < o[e["from"]]:
                    bump(f, e["from"], "facet", e["id"])
                    moved = True

        def latest(eids, item) -> tuple[str | None, str | None]:
            """The latest `from` among this index's own entities `eids` that is after the item's, and whose."""
            best = None
            for t in eids:
                te = ents.get(t)
                if te is None or t in prior_entities or te.get("from") not in o:
                    continue
                if o[te["from"]] > o.get(item.get("from"), -1) and (best is None or o[te["from"]] > o[best[0]]):
                    best = (te["from"], t)
            return best if best else (None, None)

        for r in doc.get("relations", []):
            to, cause = latest([r["src"], r["dst"]], r)
            if to:
                bump(r, to, "tie", cause)
                moved = True
        for ev in doc.get("events", []):
            eids = list(ev.get("entities", []))
            if "place" in ev.get("setting", {}):
                eids.append(ev["setting"]["place"])
            to, cause = latest(eids, ev)
            if to:
                bump(ev, to, "event", cause)
                moved = True
        # an item replacing one revealed later moves to it
        by_id = {}
        for kind, _, item in validate._items(doc):
            if kind not in ("entity", "name"):
                by_id[item["id"]] = item
        owner = {f["id"]: e["id"] for e in doc["entities"] for f in e.get("facets", [])}
        for iid, item in by_id.items():
            for rid in item.get("replaces", []):
                old = by_id.get(rid)
                if old is not None and old.get("from") in o and item.get("from") in o and o[old["from"]] > o[item["from"]]:
                    kind = "facet" if iid in owner else "tie" if "src" in item else "event" if "summary" in item else "recap"
                    cause = owner.get(iid) if iid in owner else next(
                        (t for t in [item.get("src"), item.get("dst"), *item.get("entities", [])] if t in touched), None)
                    bump(item, old["from"], kind, cause)
                    moved = True
        if not moved:
            break
    o = ords()
    used = [x["from"] for _, _, x in validate._items(doc) if x.get("from") in o]
    last = max(used, key=lambda a: o[a], default=old_through)
    if old_through in o and o[last] > o[old_through]:
        doc["coverage"]["through"] = last
        res.coverage = last
    elif doc["coverage"].get("complete") and old_through in o and o[old_through] != len(o) - 1:
        doc["coverage"]["through"] = doc["anchors"][-1]["id"]   # a complete index covers through its last anchor
        res.coverage = doc["coverage"]["through"]
