"""Give an existing index's events a `setting` (where each happens), without rebuilding the book.

The same rules as extraction: the cheap model proposes a short noun phrase per event from the event and the
paragraphs it cites and the one before each, stopping at the event's anchor; `Generator._setting_candidate` normalises it; the same fact-check
(`generate.VERIFY`) judges it against those paragraphs; a word the book had not used by the event drops it. Then
`generate.relink` links settings to place entities. Nothing else in the index is touched: ids, anchors and every
`from` stay."""
from __future__ import annotations

import json
import os
import shutil
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from . import anchors as anchors_mod
from . import generate, text, validate
from .generate import Candidate, Generator

BATCH = 10                 # events per call
BATCH_WORDS = 3000         # a batch also stops growing past this many words of passage
OUT_TOKENS = 25            # per event, for the estimate
TOK_PER_WORD = 1.35

ASK = """Each event below comes with its own passage. For each one give "where": the place it happens, as a short
noun phrase in the book's own words, at most {max} words ("the deck of the Demeter"). Use only a place its own passage names
or clearly implies for that event. When the passage does not say where it happens, or the event covers days or a
journey, answer "none". Never use a place you know from elsewhere in the book or from memory.

Events:
{events}"""
ASK_SCHEMA = generate._obj({"events": generate._ARR(generate._obj({"n": generate._INT, "where": generate._STR}, ["n", "where"]))}, ["events"])


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class Refused(Exception):
    """The index must not be written (a running job, a community copy)."""


def check_writable(path: Path, data: Path) -> None:
    """Refuse an index a running job is writing, and a community (read-only) one."""
    p = path.resolve()
    if (data / "community").resolve() in p.parents or ("community" in p.parts and "indexes" in p.parts):
        raise Refused(f"{path.name} is a community index (read-only)")
    for f in (data / "jobs").glob("*.json"):
        try:
            j = json.loads(f.read_text())
        except ValueError:
            continue
        if j.get("status") in ("running", "queued", "stopping") and j.get("output") and Path(j["output"]).name == path.name:
            raise Refused(f"{path.name} is being written by a running job ({j.get('id')})")


def check_edition(doc: dict, book, name: str = "the index") -> None:
    """The EPUB must be the edition the index was built from: anchors are found by fingerprint in it."""
    th = text.text_hash(b.words for b in book.blocks)
    if not any(ed.get("builtFrom") and ed.get("textHash") == th for ed in doc.get("editions", [])):
        raise Refused(f"this EPUB is not the edition {name} was built from (its text hash is {th[:12]}...)")


def plan(doc: dict, book) -> list[dict]:
    """The events with no setting that can be asked. Each has its own window: the paragraphs it cites, the one
    before and nothing after its anchor (`at`), numbered 1..n for that event alone. A backfill must never move
    an event's reveal point, so nothing past the event is shown to the model or to the checker."""
    pos = anchors_mod.resolve(doc.get("anchors", []), book.blocks)
    out = []
    for ev in doc.get("events", []):
        if ev.get("setting"):
            continue
        at = pos.get(ev["from"])
        if at is None:
            continue
        cited = [s for a in ev.get("evidence") or [ev["from"]] if (s := pos.get(a)) is not None and s <= at] or [at]
        seqs = sorted({q for s in cited for q in (s - 1, s) if 0 <= q <= at})
        out.append({"event": ev, "at": at, "cited": max(cited), "seqs": seqs})
    return out


def batches(items: list[dict], book) -> list[list[dict]]:
    out, cur, words = [], [], 0
    for it in items:
        w = sum(len(book.blocks[s].words) for s in it["seqs"])
        if cur and (len(cur) >= BATCH or words + w > BATCH_WORDS):
            out.append(cur)
            cur, words = [], 0
        cur.append(it)
        words += w
    return out + ([cur] if cur else [])


def _window(it: dict, book) -> tuple[str, dict[int, int]]:
    """The event's own passage, numbered from 1, and where each block sits in it."""
    local = {s: i + 1 for i, s in enumerate(it["seqs"])}
    return generate.PASSAGE.format(passage="\n\n".join(f"[{local[s]}] {book.blocks[s].raw}" for s in it["seqs"])), local


def _prompt(batch: list[dict], book) -> str:
    """One block per event, each with its own passage and numbering: a place stated for another event is not in it."""
    parts = []
    for i, it in enumerate(batch):
        passage, local = _window(it, book)
        parts.append(f'Event {i + 1}: {it["event"]["summary"]}\n(it is about paragraph {local[it["cited"]]} of its passage)\n'
                     f'Passage for event {i + 1}:\n{passage}')
    return ASK.format(max=generate.MAX_SETTING_WORDS, events="\n\n".join(parts))


def estimate(doc: dict, book, price: tuple | None) -> dict:
    items = plan(doc, book)
    tin = tout = 0
    for b in batches(items, book):
        tin += round(len(_prompt(b, book).split()) * TOK_PER_WORD)
        tout += OUT_TOKENS * len(b)
        for it in b:                                    # and one check per event, on its own window
            tin += round((len(_window(it, book)[0].split()) + 150) * TOK_PER_WORD)
            tout += OUT_TOKENS
    cost = (tin * price[0] + tout * price[1]) / 1e6 if price else None
    return {"events": len(doc.get("events", [])), "asked": len(items), "batches": len(batches(items, book)),
            "calls": len(batches(items, book)) + len(items), "tokens_in": tin, "tokens_out": tout, "cost": cost}


def _links(doc: dict) -> int:
    return sum(1 for e in doc.get("events", []) if (e.get("setting") or {}).get("place"))


def _generator(book) -> Generator:
    g = Generator.__new__(Generator)
    g.stats, g.book = Counter(), book
    return g


def backfill(doc: dict, book, model, *, checker=None, price: tuple | None = None, cap: float | None = None,
             log=lambda m: None) -> dict:
    """Add settings to `doc` in place; returns counts. Raises ValueError when a cap is set and the price is unknown."""
    if cap is not None and price is None:
        raise ValueError("a cap needs a known price for the model")
    checker = checker or model
    g = _generator(book)
    items = plan(doc, book)
    before, snapshot = _links(doc), json.dumps(doc, sort_keys=True)
    spent0 = model.usage.cost_usd if hasattr(model, "usage") else 0.0
    spent = lambda: (model.usage.cost_usd if hasattr(model, "usage") else 0.0) - spent0  # noqa: E731
    out = {"events": len(doc.get("events", [])), "asked": 0, "added": 0, "stopped": False, "dropped": Counter(),
           "calls": 0}
    for b in batches(items, book):
        prompt = _prompt(b, book)
        if cap is not None:
            guess = (round(len(prompt.split()) * TOK_PER_WORD) * price[0] + OUT_TOKENS * len(b) * price[1]) / 1e6
            guess += sum((round((len(_window(it, book)[0].split()) + 150) * TOK_PER_WORD) * price[0] + OUT_TOKENS * price[1]) / 1e6 for it in b)
            if spent() + guess > cap:
                out["stopped"] = True
                log(f"cap ${cap:.2f} reached: stopping before the next batch")
                break
        out["asked"] += len(b)
        reply = model.complete(generate.SYSTEM, prompt, ASK_SCHEMA)
        out["calls"] += 1
        wheres = {}
        for r in (reply.get("events") if isinstance(reply, dict) else None) or []:
            if isinstance(r, dict) and isinstance(r.get("n"), int) and 1 <= r["n"] <= len(b):
                wheres[r["n"] - 1] = r.get("where")
        for i, it in enumerate(b):
            ev = it["event"]
            passage, local = _window(it, book)
            c = g._setting_candidate(Candidate("event", "e0", ev["summary"], it["at"], [it["cited"]]), wheres.get(i), passage)
            if c is None:
                continue
            if g._invented_word(c.text, it["at"]):
                g.stats["dropped: setting names a word the book hasn't used"] += 1
                continue
            claim = (f'(setting, cited at paragraph {local[it["cited"]]}) The event "{ev["summary"]}" '
                     f"happens in: {c.text}")
            verdict = checker.complete(generate.SYSTEM, generate.VERIFY.format(recap="(none)", claims=f"s0: {claim}", bridge_note="",
                                                                              chapters="(none)"), generate.VERIFY_SCHEMA, prefix=passage)
            out["calls"] += 1
            vs = verdict.get("verdicts") if isinstance(verdict, dict) else None
            if not isinstance(vs, list):
                g.stats["dropped: not checked"] += 1
                continue
            mine = [v for v in vs if isinstance(v, dict) and str(v.get("id", "")).strip() == "s0"]
            if not mine or mine[0].get("verdict") not in ("supported", "unsure"):
                g.stats["dropped: setting not in the text"] += 1
                continue
            later = [r for r in verdict.get("later") or [] if isinstance(r, dict) and str(r.get("id", "")).strip() == "s0"]
            if later:       # the place is only fully shown after the paragraph it cites: the event cannot show it yet
                g.stats["dropped: setting shown only after its event"] += 1
                continue
            ev["setting"] = {"text": c.text}
            out["added"] += 1
    out["dropped"] = {k: v for k, v in g.stats.items() if k.startswith("dropped")}
    relinked = generate.relink(doc)
    out.update({"changed": json.dumps(doc, sort_keys=True) != snapshot, "linked_before": before, "linked_after": _links(doc), "relink": relinked, "cost": spent()})
    return out


def write(path: Path, doc: dict, result: dict, before_errors: set[str]) -> bool:
    """Nothing changed: nothing written, no .bak, no provenance (returns False). Otherwise validate, copy the original to `<path>.bak`, write atomically, record provenance and the report line."""
    if not result.get("changed"):
        return False
    errs = [e for e in validate.check_index(doc) if e.level == "error" and str(e) not in before_errors]
    if errs:
        raise ValueError(f"{path.name} would become invalid: {errs[0]}")
    doc.setdefault("provenance", {})["updated"] = _now()
    shutil.copy2(path, path.with_name(path.name + ".bak"))
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    os.replace(tmp, path)
    rp = path.with_name(path.name + ".report")
    try:
        report = json.loads(rp.read_text()) if rp.exists() else {}
    except ValueError:
        report = {}
    report.setdefault("backfill", []).append(
        {"at": doc["provenance"]["updated"], "events asked": result["asked"], "settings added": result["added"],
         "linked before": result["linked_before"], "linked after": result["linked_after"], "cost": result["cost"]})
    rp.write_text(json.dumps(report, indent=2) + "\n")
    return True
