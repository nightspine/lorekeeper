"""What it would cost to give an index's events a `setting` (backfill) against rebuilding the book. Estimates only:
nothing is called, nothing is written, every file is read-only.

    uv run python bench/link_settings_prices.py DATA_DIR [--extra INDEX EPUB]... > prices.md

Backfill = one cheap-model call per event with no setting: the call's real text (instruction, the event, the
paragraphs it cites, one either side) counted at 1.35 tokens a word, plus 25 output tokens. Relink is free (no
model). Rebuild = the app's build estimate (studio.js: words x (1.2 in + 0.58 out) tokens at the model's price,
standard depth, verify on), priced on the same cheap model."""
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


def records(data: Path) -> dict[str, list[dict]]:
    """Finished Claude Haiku builds recorded in the data dir's jobs, by book title, newest first:
    extraction cost (report.usage.cost_usd), descriptions cost (report.portraits.cost_usd, when that stage ran)."""
    out: dict[str, list[dict]] = {}
    for f in (data / "jobs").glob("*.json"):
        try:
            j = json.loads(f.read_text())
        except ValueError:
            continue
        r = j.get("report") or {}
        cost = (r.get("usage") or {}).get("cost_usd")
        if j.get("status") != "done" or j["config"].get("model") != MODEL or not cost or r.get("stopped"):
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
    found = []
    for p in (data / "indexes").glob("*.lore.json"):
        doc = json.loads(p.read_text())
        found.append((p.stat().st_mtime, p, None, doc))
    i = 1
    while i < len(argv):
        if argv[i] == "--extra":
            doc = json.loads(Path(argv[i + 1]).read_text())
            found.append((9e18, Path(argv[i + 1]), Path(argv[i + 2]), doc))
            i += 3
        else:
            i += 1
    newest = {}
    for t, p, ep, doc in sorted(found, key=lambda x: x[0]):
        newest[doc.get("work", {}).get("title", "?")] = (p, ep, doc)     # newest index per book only
    recs = records(data)
    pin, pout = price()
    rows = []
    for title, (f, ep, doc) in newest.items():
        path = ep or book_for(data, doc)
        book = epub.read(path) if path else None
        n, have, tin, tout = backfill(doc, book)
        words = sum(len(b.words) for b in book.blocks) if book else 0
        rows.append({"title": title, "f": f, "n": n, "have": have, "tin": tin, "tout": tout, "words": words,
                     "back": (tin * pin + tout * pout) / 1e6, "rec": recs.get(title, [])})
    # $ per word from the real records (extraction and descriptions); arcs have no record anywhere (the stage's
    # cost is not stored in a job) so they use the measured-by-prompt-size estimate of the arcs work, per event.
    ext_pw = median([r["rec"][0]["ext"] / r["words"] for r in rows if r["rec"] and r["words"]])
    desc_pw = median([x["desc"] / r["words"] for r in rows for x in r["rec"][:1] if x["desc"] and r["words"]])
    ARC_PER_EVENT = 0.05 / 495      # add-book-arcs handoff: about $0.05 for 495 events on Haiku, an estimate
    print(f"Cheap model {MODEL}: ${pin}/M in, ${pout}/M out. No call was made; library files were only read.")
    print(f"Real records used: extraction ${ext_pw * 1e6:.2f} per M words, descriptions ${desc_pw * 1e6:.2f} per M words "
          f"(medians over recorded Haiku builds); arcs ${ARC_PER_EVENT * 1000:.3f} per 1,000 events (estimate).\n")
    print("| book | newest index | events | with a setting | backfill $ | then relink $ | rebuild $ (extraction + descriptions + arcs) | basis |")
    print("|---|---|---:|---:|---:|---:|---:|---|")
    tot = {"back": 0.0, "reb": 0.0, "n": 0}
    real = 0
    for r in rows:
        w = r["words"]
        rec = r["rec"][0] if r["rec"] else None
        ext = rec["ext"] if rec else w * ext_pw
        desc = rec["desc"] if rec and rec["desc"] is not None else w * desc_pw
        arcs = r["n"] * ARC_PER_EVENT
        reb = ext + desc + arcs
        basis = ("extraction recorded" if rec else "extraction scaled") + (", descriptions recorded" if rec and rec["desc"] is not None else ", descriptions scaled") + ", arcs estimated"
        real += bool(rec)
        tot["back"] += r["back"]; tot["reb"] += reb; tot["n"] += r["n"]
        print(f"| {r['title']} | {r['f'].name.removesuffix('.lore.json')[-12:]} | {r['n']} | {r['have']} | ${r['back']:.3f} | $0 | ${reb:.2f} | {basis} |")
    print(f"| **All {len(rows)} books** | | {tot['n']} | | **${tot['back']:.2f}** | $0 | **${tot['reb']:.2f}** | {real} of {len(rows)} books have a recorded extraction cost |")


if __name__ == "__main__":
    main(sys.argv[1:])
