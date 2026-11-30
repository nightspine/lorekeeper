"""Stable ids across rebuilds of one edition (SPEC §4: ids are opaque, but state may be keyed on them).

A rebuild of a book gives the same people, events and notes new ids: entity slugs follow the first name
the model happens to use, and events, facets, relations and recaps are counters. Anything kept per
edition (picture sets, hand edits, hand merges, "not the same" pairs, later series books) then lands on
the wrong thing or on nothing.

`stabilize(new_doc, previous_doc)` is the answer. It is a pure, model-free pass over a finished index that
only renames ids: it never reads or changes a name, a text, an anchor or a `from`, so what a reader may
see at any position is exactly what the build produced. It runs once, after a build and before every
stage that reads the finished index.

Rules (precision over recall: a wrong match puts a picture or an edit on the wrong thing, a missed one
only loses a convenience):

* An entity keeps the previous version's id when the match is one-to-one: the same id and type with names
  that agree, or exactly one previous entity of the same type whose names match by the merge name rules and
  share a proper name (never a bare title, descriptor or family surname). A pair a person ruled "not the
  same" never matches. Entities of earlier series books are never renamed.
* An event keeps the previous id when one previous event in the same chapter, close by, is clearly the
  same: shared content words and entities, best by a margin both ways.
* A facet (within a matched entity, same kind), a relation (same ends and kind) and a chapter recap
  (same scope and title) follow the same one-to-one rule.
* No id the previous version used is ever given to a different thing: everything unmatched whose id the
  previous version used gets a fresh one, above the previous version's highest for that prefix.
"""
from __future__ import annotations

import copy
import re
from collections import Counter, defaultdict
from typing import Callable, Iterable

from . import merge, text

PERSONLIKE = {"person", "creature"}
WINDOW = 15            # blocks between two events' anchors that can still be one event
EVENT_FLOOR = 0.4     # content-word overlap below which two events are never the same
EVENT_SCORE = 0.45    # combined score needed
FACET_FLOOR = 0.4
LABEL_FLOOR = 0.5      # word overlap of two tie labels that are one tie
RECAP_FLOOR = 0.15     # word overlap of two chapter recap parts that are one part (0.0 to 0.14 were other parts on the QA data)
STORY_RECAP_FLOOR = 0.3  # a story-so-far recap grows with the book, so it must say much the same
MARGIN = 0.1           # the best match must beat the next one by this much, from both sides

# Every field of the index schema that holds an id this pass may rename, as "section.field" paths
# (`[]` is a list). tests/test_stable_ids.py walks the schema and fails when a field with an id is
# neither here nor in NOT_RENAMED, so a schema change cannot silently leave one behind.
ID_FIELDS = {
    "entities[].id", "entities[].facets[].id", "entities[].facets[].replaces[]",
    "relations[].id", "relations[].src", "relations[].dst", "relations[].replaces[]",
    "events[].id", "events[].entities[]", "events[].setting.place",
    "recaps[].id",
}
# Ids that belong to something else: the book (a series book key), the anchors, or an earlier book.
NOT_RENAMED = {
    "id", "series.id", "series.book", "anchors[].id", "coverage.through",
    "carried[].id", "carried[].origin", "carried[].facets[].id",
}

_STEM = re.compile(r"(?:ing|ed|es|s)$")
_NUM = re.compile(r"^(.*)\.(\d+)$")
_NUMP = re.compile(r"^(.*\.(?:portrait|arc))-(\d+)$")   # portraits.py and arcs.py: `book.entity.portrait-2`, `book.entity.arc-1`


def _split(i: str) -> tuple[str, int] | None:
    """(prefix, counter) of an id shaped `<prefix>.<n>` or `<prefix>.portrait-<n>` / `<prefix>.arc-<n>`."""
    m = _NUMP.match(i) or _NUM.match(i)
    return (m.group(1), int(m.group(2))) if m else None


def _join(prefix: str, n: int) -> str:
    return f"{prefix}-{n}" if prefix.endswith((".portrait", ".arc")) else f"{prefix}.{n}"


def _scheme(f: dict, base: str) -> str:
    """The prefix a facet's counter runs under for an entity whose id is `base` (`book.entity`)."""
    if ".portrait-" in f["id"]:
        return base + ".portrait"
    if f.get("kind") == "arc" or ".arc-" in f["id"]:
        return base + ".arc"
    return base


def _in_scope(scope: str | None, f: dict) -> bool:
    if scope == "portraits":
        return ".portrait-" in f["id"]
    if scope == "arcs":
        return f.get("kind") == "arc"
    return True


def _stem(w: str) -> str:
    return _STEM.sub("", w) if len(w) > 4 else w


def _content(s: str) -> frozenset[str]:
    from .ask import STOP
    return frozenset(_stem(w) for w in text.words(s) if w not in STOP and len(w) > 1)


def _jaccard(a: frozenset, b: frozenset) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _names(e: dict) -> list[str]:
    return [n["value"] if isinstance(n, dict) else n for n in e.get("names", [])]


def _kind_ok(a: str, b: str) -> bool:
    return a == b or (a in PERSONLIKE and b in PERSONLIKE)


def _assign(rows: list, cols: list, score: Callable[[object, object], float], floor: float) -> dict[int, int]:
    """One-to-one matches: a pair counts when each is the other's best and both beat their runner-up by
    MARGIN. Everything else matches nothing."""
    by_row: dict[int, list[tuple[float, int]]] = defaultdict(list)
    by_col: dict[int, list[tuple[float, int]]] = defaultdict(list)
    for i, r in enumerate(rows):
        for j, c in enumerate(cols):
            s = score(r, c)
            if s >= floor:
                by_row[i].append((s, j))
                by_col[j].append((s, i))

    def best(lst):
        lst.sort(reverse=True)
        return lst[0][1] if len(lst) == 1 or lst[0][0] - lst[1][0] >= MARGIN else None

    out = {}
    for i, lst in by_row.items():
        j = best(lst)
        if j is not None and best(by_col[j]) == i:
            out[i] = j
    return out


# ---- entities -------------------------------------------------------------------------------

def _evidence(a: str, b: str, family: set[str], person: bool, others: Callable[[str], bool]) -> bool:
    """Two names that are one proper name of one person or thing: both proper (not a title or descriptor),
    the same by the merge name rules, and not just a family surname. A titled form ("Mrs. Van Helsing") is
    evidence only against a name with the same title, and a tail form ("Van Helsing" for "Abraham Van
    Helsing") only when nobody else in either document carries that surname (`others(surname)`)."""
    if not (merge.proper_name(a) and merge.proper_name(b)):
        return False
    ta, tb = merge._titles(a), merge._titles(b)
    if (ta or tb) and set(ta) != set(tb):
        return False
    for n in (a, b):
        c = merge.core(n)
        if len(c) == 1 and c[0] in family:
            return False
    if not merge.extends(a, b, person=person):
        return False
    x, y = merge.core(a), merge.core(b)
    short, long_ = (x, y) if len(x) <= len(y) else (y, x)
    if person and len(short) < len(long_) and long_[-len(short):] == short and others(short[-1]):
        return False
    return True


def _carriers(docs: list[dict]) -> Callable[[dict, dict], Callable[[str], bool]]:
    """For a surname: does any person other than the two being compared carry it, in either document?"""
    seen: dict[str, set[tuple[int, str]]] = defaultdict(set)
    for side, d in enumerate(docs):
        for e in d.get("entities", []):
            if e["type"] in PERSONLIKE:
                for n in _names(e):
                    c = merge.core(n)
                    if c and (len(c) > 1 or merge._titles(n)):
                        seen[c[-1]].add((side, e["id"]))

    def for_pair(e: dict, p: dict) -> Callable[[str], bool]:
        return lambda surname: bool(seen.get(surname, set()) - {(0, e["id"]), (1, p["id"])})
    return for_pair


def match_entities(new: list[dict], prev: list[dict], *, protected: set[str], distinct: frozenset | set,
                   family: set[str]) -> dict[str, str]:
    """new entity id → previous entity id, for the one-to-one matches."""
    out: dict[str, str] = {}
    prev_by_id = {e["id"]: e for e in prev}
    taken: set[str] = set()
    for e in new:
        p = prev_by_id.get(e["id"])
        if p is None or p["id"] in taken:
            continue
        # The same id and the same name is the same thing even when the model typed it differently this time
        # ("term" then "concept", "object" then "group"): the type is never renamed, only the id kept.
        both = e["type"] in PERSONLIKE and p["type"] in PERSONLIKE
        if e["id"] in protected or merge.same_names(_names(e), _names(p), person=both):
            out[e["id"]] = p["id"]
            taken.add(p["id"])
    free_prev = [p for p in prev if p["id"] not in taken]
    fits: dict[str, list[str]] = {}
    carry = _carriers([{"entities": new}, {"entities": prev}])
    for e in new:
        if e["id"] in out or e["id"] in protected:
            continue
        hits = []
        for p in prev:
            if not _kind_ok(e["type"], p["type"]) or frozenset((e["id"], p["id"])) in distinct:
                continue
            others = carry(e, p)
            if any(_evidence(a, b, family, e["type"] in PERSONLIKE, others) for a in _names(e) for b in _names(p)):
                hits.append(p["id"])
        fits[e["id"]] = hits
    claimed = Counter(h[0] for h in fits.values() if len(h) == 1)
    free = {p["id"] for p in free_prev}
    for eid, hits in fits.items():
        if len(hits) == 1 and hits[0] in free and claimed[hits[0]] == 1:
            out[eid] = hits[0]
    return out


# ---- events and the rest --------------------------------------------------------------------

def _seqs(doc: dict) -> dict[str, int]:
    return {a["id"]: a.get("seq", i) for i, a in enumerate(doc.get("anchors", []))}


def _toc(anchor: str) -> str:
    return anchor.split(".", 1)[0]


def match_events(new: list[dict], prev: list[dict], new_doc: dict, prev_doc: dict,
                 emap: dict[str, str]) -> dict[int, int]:
    ns, ps = _seqs(new_doc), _seqs(prev_doc)
    nwords = [_content(e["summary"]) for e in new]
    pwords = [_content(e["summary"]) for e in prev]
    nents = [frozenset(emap.get(x, x) for x in e["entities"]) for e in new]
    pents = [frozenset(e["entities"]) for e in prev]
    idx_n = {id(e): i for i, e in enumerate(new)}
    idx_p = {id(e): i for i, e in enumerate(prev)}

    def score(a, b):
        i, j = idx_n[id(a)], idx_p[id(b)]
        if _toc(a["from"]) != _toc(b["from"]) or (a.get("kind") == "minor") != (b.get("kind") == "minor"):
            return 0.0
        d = abs(ns.get(a["from"], 0) - ps.get(b["from"], 0))
        if d > WINDOW:
            return 0.0
        w = _jaccard(nwords[i], pwords[j])
        if w < EVENT_FLOOR:
            return 0.0
        ent = _jaccard(nents[i], pents[j]) if nents[i] and pents[j] else 0.0
        s = 0.6 * w + 0.25 * ent + 0.15 * (1 - d / (WINDOW + 1))
        return s if s >= EVENT_SCORE else 0.0

    return _assign(new, prev, score, EVENT_SCORE)


def match_facets(new: list[dict], prev: list[dict]) -> dict[int, int]:
    """Within one matched entity: facets of the same kind with much the same words."""
    nw = {id(f): _content(f["text"]) for f in new}
    pw = {id(f): _content(f["text"]) for f in prev}

    def score(a, b):
        if a.get("kind") != b.get("kind"):
            return 0.0
        return _jaccard(nw[id(a)], pw[id(b)])

    return _assign(new, prev, score, FACET_FLOOR)


def match_relations(new: list[dict], prev: list[dict], emap: dict[str, str]) -> dict[int, int]:
    key = lambda r, m: (m.get(r["src"], r["src"]), m.get(r["dst"], r["dst"]), r.get("kind"))  # noqa: E731
    groups_n, groups_p = defaultdict(list), defaultdict(list)
    for i, r in enumerate(new):
        groups_n[key(r, emap)].append(i)
    for j, r in enumerate(prev):
        groups_p[key(r, {})].append(j)
    out = {}
    for k, ns in groups_n.items():
        ps = groups_p.get(k, [])
        if ns and ps:   # a tie is the same one only when worded alike: "fiancée of" never takes "wife of"'s id
            lw = {id(x): _content(x["label"]) | {x["label"].lower()} for x in [*(new[i] for i in ns), *(prev[j] for j in ps)]}
            got = _assign([new[i] for i in ns], [prev[j] for j in ps],
                          lambda a, b: 1.0 if a["label"].lower() == b["label"].lower() else _jaccard(lw[id(a)], lw[id(b)]), LABEL_FLOOR)
            out.update({ns[i]: ps[j] for i, j in got.items()})
    return out


def match_recaps(new: list[dict], prev: list[dict]) -> dict[int, int]:
    def key(r):
        return (r.get("scope"), r.get("title")) if r.get("scope") == "chapter" else (r.get("scope"), r["from"])

    gn, gp = defaultdict(list), defaultdict(list)
    for i, r in enumerate(new):
        gn[key(r)].append(i)
    for j, r in enumerate(prev):
        gp[key(r)].append(j)
    out = {}
    for k, ns in gn.items():
        ps = gp.get(k, [])
        if ns and len(ns) == len(ps):   # parts of one chapter keep their order, when they still say much the same
            out.update({i: j for i, j in zip(ns, ps)
                        if _jaccard(_content(new[i]["text"]), _content(prev[j]["text"]))
                        >= (RECAP_FLOOR if new[i].get("scope") == "chapter" else STORY_RECAP_FLOOR)})
    return out


# ---- the pass ---------------------------------------------------------------------------------

def _numbered(ids: Iterable[str]) -> dict[str, int]:
    """prefix → highest counter among ids shaped `<prefix>.<n>`."""
    top: dict[str, int] = {}
    for i in ids:
        m = _split(i)
        if m:
            top[m[0]] = max(top.get(m[0], 0), m[1])
    return top


def _prefix(i: str) -> str | None:
    m = _split(i)
    return m[0] if m else None


def _ids(doc: dict) -> set[str]:
    out = {e["id"] for e in doc.get("entities", [])}
    out |= {f["id"] for e in doc.get("entities", []) for f in e.get("facets", [])}
    for k in ("relations", "events", "recaps"):
        out |= {x["id"] for x in doc.get(k, [])}
    return out


def stabilize(new_doc: dict, previous_doc: dict | None, *, prior: Iterable[dict] = (),
              distinct: Iterable = frozenset(), scope: str | None = None) -> tuple[dict, dict]:
    """Rename `new_doc`'s ids to the ones `previous_doc` (an earlier build of the same edition) used for
    the same things. Returns (a new document, a report). Nothing but id strings changes. Without a
    previous version, ids are only checked for clashes (none can clash, so nothing changes).

    `scope` `"portraits"` or `"arcs"` is for the stages that write those facets after the build: only they
    are matched (to the previous version's by entity and wording) or numbered above its highest; every other
    id stays as it is."""
    doc = copy.deepcopy(new_doc)
    prev = previous_doc or {"entities": [], "relations": [], "events": [], "recaps": [], "anchors": []}
    distinct = {frozenset(p) for p in distinct}
    prior = list(prior)
    protected = {e["id"] for d in prior for e in d.get("entities", [])} | \
                {e["id"] for d in prior for e in d.get("carried", [])} | {e["id"] for e in doc.get("carried", [])}
    family = merge.family_names([doc, prev]) if previous_doc else set()
    book = doc.get("id", "")

    # entities
    emap = {} if scope else match_entities(doc["entities"], prev["entities"], protected=protected, distinct=distinct, family=family)
    prev_ids = _ids(prev)
    used = set(emap.values()) | protected
    final_e: dict[str, str] = {}
    for e in doc["entities"]:
        if e["id"] in emap:
            final_e[e["id"]] = emap[e["id"]]
    retired_e = {p["id"] for p in prev["entities"]}
    all_new = {e["id"] for e in doc["entities"]}
    for e in doc["entities"]:
        old = e["id"]
        if old in final_e:
            continue
        if scope or old in protected or (old not in retired_e and old not in used):
            final_e[old] = old
            used.add(old)
            continue
        n, base = 2, old
        while f"{base}-{n}" in used or f"{base}-{n}" in retired_e or f"{base}-{n}" in all_new:
            n += 1
        final_e[old] = f"{base}-{n}"
        used.add(final_e[old])
    # an unmatched entity that kept its own id must not sit on an id another one now holds
    entity_kept = sum(1 for e in doc["entities"] if e["id"] in emap)

    # facets: matched entities pair their facets, the rest are numbered above the previous highest
    prev_by_id = {e["id"]: e for e in prev["entities"]}
    fmap: dict[str, str] = {}
    facet_kept = facet_total = 0
    matched_f: set[str] = set()
    used_f: set[str] = set()
    pending: list[tuple[str, dict]] = []   # (final entity id, facet) that need a fresh id
    for e in doc["entities"]:
        fin = final_e[e["id"]]
        p = prev_by_id.get(fin) if (scope or e["id"] in emap or e["id"] in protected) else None
        facets = [f for f in e["facets"] if _in_scope(scope, f)]
        got = match_facets(facets, [f for f in p["facets"] if _in_scope(scope, f)]) if p else {}
        pfacets = [f for f in p["facets"] if _in_scope(scope, f)] if p else []
        for i, f in enumerate(facets):
            facet_total += 1
            if i in got:
                fmap[f["id"]] = pfacets[got[i]]["id"]
                used_f.add(fmap[f["id"]])
                matched_f.add(f["id"])
                facet_kept += 1
    for e in doc["entities"]:
        fin = final_e[e["id"]]
        for f in e["facets"]:
            if f["id"] in fmap:
                continue
            if not _in_scope(scope, f):
                fmap[f["id"]] = f["id"]
                used_f.add(f["id"])
                continue
            pending.append((fin, f))
    prev_top = _numbered(prev_ids)
    top_f = _numbered(prev_ids | {f["id"] for e in doc["entities"] for f in e["facets"]})
    retired_f = prev_ids
    for fin, f in pending:
        old = f["id"]
        pre = _scheme(f, f"{book}.{fin}")
        m = _split(old)
        if old not in retired_f and old not in used_f and (
                (m and m[0] == pre and m[1] > prev_top.get(pre, 0)) or (not m and old.startswith(f"{book}.{fin}."))):
            fmap[old] = old
            used_f.add(old)
            continue
        top_f[pre] = top_f.get(pre, 0) + 1
        while _join(pre, top_f[pre]) in used_f or _join(pre, top_f[pre]) in retired_f:
            top_f[pre] += 1
        fmap[old] = _join(pre, top_f[pre])
        used_f.add(fmap[old])

    simple: dict[str, dict[str, str]] = {}
    matched_ids: dict[str, set[str]] = {
        "entities": set(emap.values()) | {e["id"] for e in doc["entities"] if e["id"] in protected},
        "facets": {fmap[old] for old in fmap if fmap[old] in prev_ids and old in matched_f}}
    matched_before: dict[str, set[str]] = {
        "entities": {k for k, v in emap.items() if k == v} | {e["id"] for e in doc["entities"] if e["id"] in protected},
        "facets": {old for old in matched_f if fmap[old] == old}}
    counts = {"entities": (entity_kept, len(doc["entities"])), "facets": (facet_kept, facet_total)}

    def renumber(kind: str, items: list[dict], matched: dict[int, int], prev_items: list[dict]) -> None:
        mp: dict[str, str] = {}
        used_i: set[str] = set()
        for i, j in matched.items():
            mp[items[i]["id"]] = prev_items[j]["id"]
            used_i.add(prev_items[j]["id"])
        retired = {x["id"] for x in prev_items}
        prev_top = _numbered(retired)
        top = _numbered(retired | {x["id"] for x in items})
        for x in items:
            old = x["id"]
            if old in mp:
                continue
            pre = _prefix(old)
            # an id the previous version could have used (a counter at or below its highest) is never handed on
            if old not in retired and old not in used_i and (pre is None or _split(old)[1] > prev_top.get(pre, 0)):
                mp[old] = old
                used_i.add(old)
                continue
            pre = pre or f"{book}.{kind}"
            top[pre] = top.get(pre, 0) + 1
            while f"{pre}.{top[pre]}" in used_i or f"{pre}.{top[pre]}" in retired:
                top[pre] += 1
            mp[old] = f"{pre}.{top[pre]}"
            used_i.add(mp[old])
        simple[kind] = mp
        matched_before[kind] = {items[i]["id"] for i, j in matched.items() if items[i]["id"] == prev_items[j]["id"]}
        matched_ids[kind] = {prev_items[j]["id"] for j in matched.values()}
        counts[kind] = (len(matched), len(items))

    if scope:
        for kind in ("events", "relations", "recaps"):
            simple[kind] = {x["id"]: x["id"] for x in doc[kind]}
            matched_before[kind], matched_ids[kind], counts[kind] = set(), set(), (0, len(doc[kind]))
    else:
        renumber("events", doc["events"], match_events(doc["events"], prev["events"], doc, prev, final_e), prev["events"])
        renumber("relations", doc["relations"], match_relations(doc["relations"], prev["relations"], final_e), prev["relations"])
        renumber("recaps", doc["recaps"], match_recaps(doc["recaps"], prev["recaps"]), prev["recaps"])

    # apply every rename at once
    for e in doc["entities"]:
        e["id"] = final_e[e["id"]]
        for f in e["facets"]:
            f["id"] = fmap[f["id"]]
            if f.get("replaces"):
                f["replaces"] = [fmap.get(x, x) for x in f["replaces"]]
    for r in doc["relations"]:
        r["id"] = simple["relations"][r["id"]]
        r["src"], r["dst"] = final_e.get(r["src"], r["src"]), final_e.get(r["dst"], r["dst"])
        if r.get("replaces"):
            r["replaces"] = [simple["relations"].get(x, x) for x in r["replaces"]]
    for ev in doc["events"]:
        ev["id"] = simple["events"][ev["id"]]
        ev["entities"] = [final_e.get(x, x) for x in ev["entities"]]
        place = (ev.get("setting") or {}).get("place")
        if place:
            ev["setting"]["place"] = final_e.get(place, place)
    for r in doc["recaps"]:
        r["id"] = simple["recaps"][r["id"]]

    weight = Counter(x for ev in new_doc["events"] for x in ev["entities"])
    total_w = sum(weight[e["id"]] for e in new_doc["entities"])
    kept_w = sum(weight[e["id"]] for e in new_doc["entities"] if e["id"] in emap)
    report = {"matchedBefore": {k: sorted(v) for k, v in matched_before.items()},
              "matched": {k: sorted(v) for k, v in matched_ids.items()},
              "kept": {k: list(v) for k, v in counts.items()},
              "eventWeight": [kept_w, total_w],
              "renamed": {"entities": {a: b for a, b in final_e.items() if a != b},
                          "events": {a: b for a, b in simple["events"].items() if a != b}}}
    return doc, report


def reused(doc: dict, previous_doc: dict) -> list[str]:
    """Ids both versions use for different things: same id, but a different entity (names disagree) or a
    different event, relation or recap. Facets are judged by their entity and kind. Empty after `stabilize`."""
    out = []
    pe = {e["id"]: e for e in previous_doc.get("entities", [])}
    for e in doc.get("entities", []):
        p = pe.get(e["id"])
        if p and not (_kind_ok(e["type"], p["type"]) and
                      merge.same_names(_names(e), _names(p), person=e["type"] in PERSONLIKE)):
            out.append(e["id"])
    return out


def line(report: dict) -> str:
    """The run-log line: "kept ids: 96 of 113 entities, 61 of 119 events, ..."."""
    parts = [f"{k} of {n} {name}" for name, (k, n) in report["kept"].items()]
    return "kept ids: " + ", ".join(parts)


def same_edition(a: dict, b: dict) -> bool:
    """Both documents were built from the same text (an `editions` entry with the same textHash)."""
    ha = {e["textHash"] for e in a.get("editions", []) if e.get("builtFrom")}
    hb = {e["textHash"] for e in b.get("editions", []) if e.get("builtFrom")}
    return bool(ha & hb)
