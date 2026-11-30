"""Give an existing index's events a `setting` (where each happens), without rebuilding the book.

The same rules as extraction: the cheap model proposes a short noun phrase per event from the event and the
paragraphs it cites (one either side); `Generator._setting_candidate` normalises it; the same fact-check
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
from . import generate, validate
from .generate import Candidate, Generator

BATCH = 10                 # events per call
BATCH_WORDS = 3000         # a batch also stops growing past this many words of passage
OUT_TOKENS = 25            # per event, for the estimate
TOK_PER_WORD = 1.35

ASK = """Each numbered event below happens in the passage. For each one give "where": the place it happens, as a short
noun phrase in the book's own words, at most {max} words ("the deck of the Demeter"). Use only a place the passage names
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


def plan(doc: dict, book) -> list[dict]:
    """The events with no setting that can be asked: {event, at (block of its anchor), seqs (the paragraphs shown)}."""
    pos = anchors_mod.resolve(doc.get("anchors", []), book.blocks)
    out = []
    for ev in doc.get("events", []):
        if ev.get("setting"):
            continue
        at = pos.get(ev["from"])
        if at is None:
            continue
        cited = [s for a in ev.get("evidence") or [ev["from"]] if (s := pos.get(a)) is not None] or [at]
        seqs = sorted({q for s in cited for q in (s - 1, s, s + 1) if 0 <= q < len(book.blocks)})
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


def _passage(batch: list[dict], book) -> tuple[str, dict[int, int]]:
    seqs = sorted({s for it in batch for s in it["seqs"]})
    local = {s: i + 1 for i, s in enumerate(seqs)}
    return generate.PASSAGE.format(passage="\n\n".join(f"[{local[s]}] {book.blocks[s].raw}" for s in seqs)), local


def _prompt(batch: list[dict], local: dict[int, int]) -> str:
    lines = [f'{i + 1}. (about paragraph {local[it["cited"]]}) {it["event"]["summary"]}' for i, it in enumerate(batch)]
    return ASK.format(max=generate.MAX_SETTING_WORDS, events="\n".join(lines))


def estimate(doc: dict, book, price: tuple | None) -> dict:
    items = plan(doc, book)
    tin = tout = 0
    for b in batches(items, book):
        passage, local = _passage(b, book)
        words = len((passage + _prompt(b, local)).split())
        tin += round(words * TOK_PER_WORD) * 2          # the ask and its fact-check read the same passage
        tout += OUT_TOKENS * len(b) * 2
    cost = (tin * price[0] + tout * price[1]) / 1e6 if price else None
    return {"events": len(doc.get("events", [])), "asked": len(items), "batches": len(batches(items, book)),
            "tokens_in": tin, "tokens_out": tout, "cost": cost}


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
    before = _links(doc)
    spent0 = model.usage.cost_usd if hasattr(model, "usage") else 0.0
    spent = lambda: (model.usage.cost_usd if hasattr(model, "usage") else 0.0) - spent0  # noqa: E731
    out = {"events": len(doc.get("events", [])), "asked": 0, "added": 0, "stopped": False, "dropped": Counter(),
           "calls": 0}
    for b in batches(items, book):
        passage, local = _passage(b, book)
        prompt = _prompt(b, local)
        if cap is not None:
            guess = (round(len((passage + prompt).split()) * TOK_PER_WORD) * 2 * price[0]
                     + OUT_TOKENS * len(b) * 2 * price[1]) / 1e6
            if spent() + guess > cap:
                out["stopped"] = True
                log(f"cap ${cap:.2f} reached: stopping before the next batch")
                break
        out["asked"] += len(b)
        reply = model.complete(generate.SYSTEM, prompt, ASK_SCHEMA, prefix=passage)
        out["calls"] += 1
        wheres = {}
        for r in (reply.get("events") if isinstance(reply, dict) else None) or []:
            if isinstance(r, dict) and isinstance(r.get("n"), int) and 1 <= r["n"] <= len(b):
                wheres[r["n"] - 1] = r.get("where")
        cands = []
        for i, it in enumerate(b):
            ev = it["event"]
            c = g._setting_candidate(Candidate("event", "e" + str(i), ev["summary"], it["at"], [it["cited"]]), wheres.get(i), passage)
            if c is None:
                continue
            c.cid, c.data = f"s{i}", {"event": ev["id"], "event_text": ev["summary"], "i": i}
            if (w := g._invented_word(c.text, it["at"])):
                g.stats["dropped: setting names a word the book hasn't used"] += 1
                continue
            cands.append(c)
        if not cands:
            continue
        claims = "\n".join(f'{c.cid}: (setting, cited at paragraph {local[b[c.data["i"]]["cited"]]}) '
                           f'The event "{c.data["event_text"]}" happens in: {c.text}' for c in cands)
        verdict = checker.complete(generate.SYSTEM, generate.VERIFY.format(recap="(none)", claims=claims, bridge_note="",
                                                                          chapters="(none)"), generate.VERIFY_SCHEMA, prefix=passage)
        out["calls"] += 1
        vs = verdict.get("verdicts") if isinstance(verdict, dict) else None
        if not isinstance(vs, list):
            g.stats["dropped: not checked"] += len(cands)
            continue
        bad = {str(v.get("id", "")).strip() for v in vs if isinstance(v, dict) and v.get("verdict") == "unsupported"}
        seen = {str(v.get("id", "")).strip() for v in vs if isinstance(v, dict)}
        for c in cands:
            if c.cid in bad or c.cid not in seen:      # a claim with no verdict is accepted by extraction; here an unseen one is not
                g.stats["dropped: setting not in the text"] += 1
                continue
            b[c.data["i"]]["event"]["setting"] = {"text": c.text}
            out["added"] += 1
    out["dropped"] = {k: v for k, v in g.stats.items() if k.startswith("dropped")}
    relinked = generate.relink(doc)
    out.update({"linked_before": before, "linked_after": _links(doc), "relink": relinked, "cost": spent()})
    return out


def write(path: Path, doc: dict, result: dict, before_errors: set[str]) -> None:
    """Validate, copy the original to `<path>.bak`, write atomically, record provenance and the report line."""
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
