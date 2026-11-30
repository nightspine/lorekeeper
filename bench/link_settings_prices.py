"""What it would cost to give an index's events a `setting` (backfill) against rebuilding the book. Estimates only:
nothing is called, nothing is written, every file is read-only.

    uv run python bench/link_settings_prices.py DATA_DIR [--extra INDEX EPUB]...

Backfill = one cheap-model call per event with no setting: the call's real text (instruction, the event, the
paragraphs it cites and one either side) counted at 1.35 tokens a word, plus 25 output tokens. Relink is free (no
model). Rebuild = extraction + descriptions + arcs on the same cheap model, from what past builds really cost
(the jobs recorded in DATA_DIR, full-book builds only), scaled where a book has no record. Each book is priced on
the version the Library reads (library.json default), else its newest index. `--extra` books are listed but kept
out of the library total."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from lorekeeper import epub, llm

MODEL = "claude-haiku-5-5"
TOK_PER_WORD = 1.35
OUT_TOKENS = 25
PROMPT = ("Where does this event happen? Answer with \"where\": a short noun phrase in the book's own words, at most "
          "8 words, or empty when no place is stated. Event: {event}\nPassage:\n{passage}\n")


def price():
    p = llm.model_price("claude", MODEL)
    return p if p else (0.0, 0.0)


def book_for(data: Path, doc: dict):
    for ed in doc.get("editions", []):
        h = ed.get("fileHash", "")[:16]
        f = data / "books" / f"{h}.epub"
        if h and f.exists():
            return f
    return None


def backfill(doc: dict, book) -> tuple[int, int, int, int]:
    """(events, events with a setting, input tokens, output tokens) for the events still without one."""
    seqs = {a["id"]: a.get("seq") for a in doc["anchors"]}
    events = doc.get("events", [])
    todo = [e for e in events if not e.get("setting")]
    tin = 0
    for e in todo:
        words = len(PROMPT.format(event=e["summary"], passage="").split())
        if book:
            used = set()
            for a in e.get("evidence", [e["from"]]):
                s = seqs.get(a)
                for q in range(s - 1, s + 2) if s is not None else []:
                    if 0 <= q < len(book.blocks) and q not in used:
                        used.add(q)
                        words += len(book.blocks[q].words)
        else:
            words += 250
        tin += round(words * TOK_PER_WORD)
    return len(events), len(events) - len(todo), tin, OUT_TOKENS * len(todo)


# Costs written down elsewhere for a stage the job records do not hold: (book, descriptions $, where from).
DOCUMENTED = {"Empire of the Vampire": (0.89, "CLAUDE.md: 2,062 calls on Haiku")}


def records(data: Path) -> dict[str, list[dict]]:
    """Finished full-book Claude Haiku builds recorded in the data dir's jobs, by book title, newest first.
    A slice (a chapter choice that is not the whole story), a stopped run or a resumed one is skipped: its usage
    covers only that process. Extraction cost is report.usage.cost_usd, descriptions report.portraits.cost_usd."""
    out: dict[str, list[dict]] = {}
    for f in (data / "jobs").glob("*.json"):
        try:
            j = json.loads(f.read_text())
        except ValueError:
            continue
        r = j.get("report") or {}
        cost = (r.get("usage") or {}).get("cost_usd")
        full = j["config"].get("whole_story") is not False and not j.get("resume") and \
            r.get("chunks") == (j.get("progress") or {}).get("chunks")
        if j.get("status") != "done" or j["config"].get("model") != MODEL or not cost or r.get("stopped") or not full:
            continue
        port = r.get("portraits")
        out.setdefault(j["book_title"], []).append(
            {"t": j.get("finished") or 0, "ext": cost, "desc": port.get("cost_usd") if isinstance(port, dict) else None})
    for v in out.values():
        v.sort(key=lambda x: -x["t"])
    return out


def median(xs):
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else 0.0


def main(argv):
    data = Path(argv[0]).expanduser()
    lib = json.loads((data / "library.json").read_text()) if (data / "library.json").exists() else {}
    chosen = set(lib.get("defaults", {}).values())
    by_title: dict[str, list] = {}
    for p in (data / "indexes").glob("*.lore.json"):
        doc = json.loads(p.read_text())
        by_title.setdefault(doc.get("work", {}).get("title", "?"), []).append((p.stat().st_mtime, p, doc))
    picked = {}
    for title, items in by_title.items():
        default = [x for x in items if f"generated--{x[1].name.removesuffix('.json')}" in chosen]
        picked[title] = (default or sorted(items, key=lambda x: x[0]))[-1][1:], bool(default)
    extras = []
    i = 1
    while i < len(argv):
        if argv[i] == "--extra":
            extras.append((Path(argv[i + 1]), Path(argv[i + 2])))
            i += 3
        else:
            i += 1
    recs = records(data)
    pin, pout = price()
    rows = []
    for title, ((f, doc), is_default) in picked.items():
        rows.append(_row(data, title, f, None, doc, recs, pin, pout, "default version" if is_default else "newest"))
    ex = [_row(data, (d := json.loads(f.read_text())).get("work", {}).get("title", "?"), f, ep, d, recs, pin, pout, "extra, not in the total")
          for f, ep in extras]
    # Descriptions and extraction per entity or word from the real records, for books with none.
    ext_pw = median([r["rec"][0]["ext"] / r["words"] for r in rows if r["rec"] and r["words"]])
    desc_pe = median([r["rec"][0]["desc"] / r["entities"] for r in rows if r["rec"] and r["rec"][0]["desc"] and r["entities"]])
    ARC_PER_EVENT = 0.05 / 495      # add-book-arcs handoff: about $0.05 for 495 events on Haiku, an estimate
    print(f"Cheap model {MODEL}: ${pin}/M in, ${pout}/M out. No call was made; library files were only read.")
    print(f"Real records used: {sum(bool(r['rec']) for r in rows)} of {len(rows)} books have a recorded full-book build. "
          f"Medians: extraction ${ext_pw * 1e6:.2f} per M words, descriptions ${desc_pe * 1000:.2f} per 1,000 entries "
          f"(descriptions follow the cast, not the words); arcs ${ARC_PER_EVENT * 1000:.3f} per 1,000 events (estimate).\n")
    print("| book | index priced | events | with a setting | backfill $ | then relink $ | rebuild $ | basis |")
    print("|---|---|---:|---:|---:|---:|---:|---|")
    tot = {"back": 0.0, "reb": 0.0, "n": 0}
    for r in rows + ex:
        rec = r["rec"][0] if r["rec"] else None
        doc_d = DOCUMENTED.get(r["title"])
        ext = rec["ext"] if rec else r["words"] * ext_pw
        if rec and rec["desc"] is not None:
            desc, dsrc = rec["desc"], "descriptions recorded"
        elif doc_d:
            desc, dsrc = doc_d[0], f"descriptions {doc_d[1]}"
        else:
            desc, dsrc = r["entities"] * desc_pe, "descriptions scaled by entries"
        reb = ext + desc + r["n"] * ARC_PER_EVENT
        basis = f"{r['how']}; " + ("extraction recorded" if rec else "extraction scaled by words") + f"; {dsrc}; arcs estimated"
        if r["how"].startswith("extra"):
            pass
        else:
            tot["back"] += r["back"]; tot["reb"] += reb; tot["n"] += r["n"]
        print(f"| {r['title']} | {r['f'].name.removesuffix('.lore.json')[-12:]} | {r['n']} | {r['have']} | ${r['back']:.3f} | $0 | ${reb:.2f} | {basis} |")
    print(f"| **All {len(rows)} library books** | | {tot['n']} | | **${tot['back']:.2f}** | $0 | **${tot['reb']:.2f}** | each book once |")


def _row(data, title, f, ep, doc, recs, pin, pout, how):
    path = ep or book_for(data, doc)
    book = epub.read(path) if path else None
    n, have, tin, tout = backfill(doc, book)
    return {"title": title, "f": f, "n": n, "have": have, "words": sum(len(b.words) for b in book.blocks) if book else 0,
            "back": (tin * pin + tout * pout) / 1e6, "rec": recs.get(title, []), "how": how,
            "entities": len(doc.get("entities", []))}


if __name__ == "__main__":
    main(sys.argv[1:])
