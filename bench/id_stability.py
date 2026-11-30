"""How many ids a rebuild keeps (no model calls): for each consecutive pair of versions of one edition, stabilize
the later one against the earlier and print what was kept and whether an id went to a different thing.

    uv run python bench/id_stability.py INDEX INDEX ...     (oldest first, or any order: sorted by provenance.created)
    uv run python bench/id_stability.py INDEX... --samples 30    (also print matched events and near-misses)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from lorekeeper import stableids

KINDS = ("entities", "facets", "events", "relations", "recaps")


def ids(doc: dict, kind: str) -> set[str]:
    if kind == "entities":
        return {e["id"] for e in doc["entities"]}
    if kind == "facets":
        return {f["id"] for e in doc["entities"] for f in e["facets"]}
    return {x["id"] for x in doc[kind]}


def reused(doc: dict, prev: dict, matched: dict[str, list[str]]) -> dict[str, int]:
    """Ids both versions hold that the matcher does not call the same thing."""
    return {k: len((ids(doc, k) & ids(prev, k)) - set(matched[k])) for k in KINDS}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("indexes", nargs="+")
    ap.add_argument("--samples", type=int, default=0)
    ap.add_argument("--art", metavar="ART_JSON", help="an art set: count its entity and event pictures whose target still finds its thing")
    ap.add_argument("--default", metavar="INDEX", help="with --art: the version the pictures are kept for (every other version is stabilized against it)")
    args = ap.parse_args()
    if args.art:
        return art_check(args)
    docs = [(Path(p).name, json.loads(Path(p).read_text())) for p in args.indexes]
    docs.sort(key=lambda d: d[1]["provenance"].get("created", ""))
    print(f"{'pair':<30}" + "".join(f"{k:>22}" for k in KINDS) + f"{'entity weight':>16}")
    for (pn, prev), (nn, new) in zip(docs, docs[1:]):
        out, rep = stableids.stabilize(new, prev)
        before = {k: len(ids(new, k) & ids(prev, k)) for k in KINDS}
        row = ""
        for k in KINDS:
            kept, total = rep["kept"][k]
            row += f"{f'{before[k]}->{kept} of {total}':>22}"
        w = rep["eventWeight"]
        print(f"{pn[8:14]}->{nn[8:14]:<22}" + row + f"{f'{w[0]}/{w[1]}':>16}")
        naive = reused(new, prev, rep["matchedBefore"])
        after = reused(out, prev, rep["matched"])
        print(f"{'  ids shared with the earlier version (naive / after)':<30}"
              + "".join(f"{f'{naive[k]}/{after[k]}':>22}" for k in KINDS))
        if any(after.values()):
            print("  REUSED AFTER:", after, file=sys.stderr)
        if args.samples:
            sample(new, prev, rep, args.samples)
    return 0


def art_check(args) -> int:
    """Simulate a rebuild of the default version: stabilize each other version against it and count the art set's
    entity and event pictures whose target id names the same thing as in the default (before / after)."""
    art = json.loads(Path(args.art).read_text())
    default = json.loads(Path(args.default).read_text())
    targets = [(p["kind"], p["target"]) for p in art["pictures"] if p["kind"] in ("event", "portrait", "place", "thing")]
    kind_of = {"event": "events"}
    have = {"events": ids(default, "events"), "entities": ids(default, "entities")}
    inside = [(k, t) for k, t in targets if t in have[kind_of.get(k, "entities")]]
    print(f"{len(targets)} entity and event pictures; {len(inside)} of them name something the default version has")
    print(f"{'rebuild':<12}{'before':>8}{'after':>8}")
    for p in args.indexes:
        v = json.loads(Path(p).read_text())
        if v["provenance"].get("created") == default["provenance"].get("created"):
            continue
        out, rep = stableids.stabilize(v, default)
        b = sum(t in rep["matchedBefore"][kind_of.get(k, "entities")] for k, t in inside)
        a = sum(t in rep["matched"][kind_of.get(k, "entities")] for k, t in inside)
        print(f"{Path(p).name[8:14]:<12}{b:>8}{a:>8}")
    return 0


def sample(new, prev, rep, n):
    pe = {e["id"]: e["summary"] for e in prev["events"]}
    ne = {e["id"]: e["summary"] for e in new["events"]}
    ren = rep["renamed"]["events"]
    shown = 0
    print("  matched events (new summary | previous summary):")
    for old_id, p_id in list(ren.items()) + [(i, i) for i in rep["matched"]["events"] if i not in ren.values() and i in ne][:0]:
        if p_id in pe and old_id in ne and p_id in rep["matched"]["events"]:
            print(f"    {ne[old_id][:90]} | {pe[p_id][:90]}")
            shown += 1
            if shown >= n:
                break


if __name__ == "__main__":
    raise SystemExit(main())
