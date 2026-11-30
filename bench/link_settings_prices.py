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


def main(argv):
    data = Path(argv[0]).expanduser()
    jobs = [(p, None) for p in sorted((data / "indexes").glob("*.lore.json"))]
    i = 1
    while i < len(argv):
        if argv[i] == "--extra":
            jobs.append((Path(argv[i + 1]), Path(argv[i + 2])))
            i += 3
        else:
            i += 1
    pin, pout = price()
    print(f"Cheap model {MODEL}: ${pin}/M in, ${pout}/M out. Tokens counted at {TOK_PER_WORD} a word. No call was made.\n")
    print("| index | book | events | with a setting | backfill in/out tokens | backfill $ | then relink $ | rebuild $ |")
    print("|---|---|---:|---:|---|---:|---:|---:|")
    for f, ep in jobs:
        doc = json.loads(f.read_text())
        path = ep or book_for(data, doc)
        book = epub.read(path) if path else None
        n, have, tin, tout = backfill(doc, book)
        cost = (tin * pin + tout * pout) / 1e6
        words = sum(len(b.words) for b in book.blocks) if book else 0
        rebuild = words * (1.2 * pin + 0.58 * pout) / 1e6 if words else float("nan")
        title = doc.get("work", {}).get("title", "?")
        print(f"| {f.name.removesuffix('.lore.json')} | {title} | {n} | {have} | {tin:,} / {tout:,} | ${cost:.3f} | $0 | "
              f"{'n/a (no EPUB here)' if not words else f'${rebuild:.2f}'} |")


if __name__ == "__main__":
    main(sys.argv[1:])
