"""Draw the series faces of some characters and lay them out for a look: one row per character with its face (and any later
face) with the book it comes from and the facts it was written from beneath, and, at the right, the character's existing
portraits when a folder of them is given. Works from the indexes alone, with no EPUB.

    set -a; . ./.env; set +a          # GEMINI_API_KEY, and ANTHROPIC_API_KEY for the text models
    uv run python bench/series_faces.py INDEX... --series SERIES.json --entities jackal,darrow --out /tmp/lk-faces \
        [--provider gemini --quality draft --cap 1.00] [--existing DIR]

INDEX files are in series reading order. For each entity the face facts are made (one cheap call), then its first face and any
planned second face are drawn into OUT/sets/<n>-<book>/ (art sets, resumable), OUT/report.json lists what was drawn (entity,
book, facts used, prompt, cost) and OUT/contact.html is the sheet. --existing DIR holds portrait files named
<entity>-<anything>.<ext>; they are copied beside the row as "existing portrait". The spend (images and text) stops at --cap.
"""
from __future__ import annotations

import argparse
import html
import json
import shutil
import sys
from pathlib import Path

from lorekeeper import art, llm

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}


def _name(il: art.Illustrator, eid: str) -> str:
    for b in il.books:
        if eid in b.ents:
            return b.ents[eid]["names"][0]["value"]
    return eid


def _figure(x: dict) -> str:
    """One face of a row: its picture (or why it was not drawn), its book and the facts it was written from."""
    pic = '<img src="' + html.escape(x["file"]) + '">' if x["file"] else "<p>not drawn: " + html.escape(x.get("skipped") or "") + "</p>"
    facts = "".join("<li>" + html.escape(t) + "</li>" for t in x["facts"])
    return f"<figure>{pic}<figcaption><b>{html.escape(x['book'])}</b><ul>{facts}</ul></figcaption></figure>"


def run(a: argparse.Namespace, text, picker, writer, image) -> int:
    """Draw and lay out; `text`, `picker`, `writer` and `image` are the models (a test passes scripted ones)."""
    docs = [json.loads(Path(p).read_text()) for p in a.index]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    books = []
    for n, d in enumerate(docs):
        key = str((d.get("series") or {}).get("book") or d.get("id") or n)
        books.append(art.Book(d, None, art.FileSink(out / "sets" / f"{n}-{key}"), None))
    ids = [x.strip() for x in a.entities.split(",") if x.strip()]
    il = art.Illustrator(books, text, image, a.style, portraits=None, faces=frozenset(ids), quality=a.quality, cap=a.cap, workers=1,
                         log=lambda m: print(m, file=sys.stderr), cheap_text=picker, portrait_text=writer,
                         series=json.loads(Path(a.series).read_text()) if a.series else None)
    missing = [x for x in ids if il._first_book(x) is None]
    if missing:
        print(f"error: not an entity of these indexes: {', '.join(missing)}", file=sys.stderr)
        return 2
    rows, report = [], []
    for eid in ids:
        chain = il.face_plan(eid, make=True)
        faces = []
        for c in chain or []:
            if il.stop:
                break
            try:
                job = il.job("face", eid, bi=c["bi"])
                rec = il.draw(job)
            except ValueError as e:                       # not a person or creature, no facts, a dropped prompt
                rec, why = None, str(e)
            else:
                why = "; ".join(x["reason"] for x in il.report.reasons[-1:]) if rec is None else ""
            book = il.books[c["bi"]].doc["work"]["title"]
            item = {"entity": eid, "name": _name(il, eid), "book": book, "bookIndex": c["bi"], "anchor": rec["from"] if rec else c["anchor"],
                    "facts": [f["text"] for f in (rec["faceFacts"] if rec else c["facts"] or [])], "prompt": rec["prompt"] if rec else None,
                    "cost": rec["cost"] if rec else 0.0, "file": None if not rec else (books[c["bi"]].sink.dir.relative_to(out) / rec["file"]).as_posix(),
                    **({"skipped": why} if not rec else {})}
            report.append(item)
            faces.append(item)
        rows.append((eid, _name(il, eid), faces))
    existing = {}
    if a.existing:
        (out / "existing").mkdir(exist_ok=True)
        for f in sorted(Path(a.existing).iterdir()):
            if f.suffix.lower() in IMAGE_EXT and "-" in f.stem:
                shutil.copyfile(f, out / "existing" / f.name)
                existing.setdefault(f.stem.split("-", 1)[0], []).append(f"existing/{f.name}")
    (out / "report.json").write_text(json.dumps({"faces": report, "imageCost": round(il.report.cost, 6),
                                                 "textCost": round(il.text_spent(), 6)}, indent=2, ensure_ascii=False))
    cells = []
    for eid, name, faces in rows:
        mine = "".join(_figure(x) for x in faces)
        old = "".join(f'<figure><img src="{html.escape(p)}"><figcaption>existing portrait</figcaption></figure>' for p in existing.get(eid, []))
        cells.append(f"<tr><th>{html.escape(name)}<br><small>{html.escape(eid)}</small></th><td>{mine}</td><td>{old}</td></tr>")
    (out / "contact.html").write_text(
        "<!doctype html><meta charset=utf-8><title>Series faces</title><style>body{font:14px sans-serif;margin:1em}"
        "table{border-collapse:collapse}th,td{vertical-align:top;padding:8px;border-bottom:1px solid #999;text-align:left}"
        "figure{display:inline-block;margin:0 12px 0 0;max-width:300px}img{width:280px}ul{padding-left:1.2em;font-size:12px}"
        "</style><table>" + "".join(cells) + "</table>")
    print(f"drew {sum(1 for x in report if x['file'])} faces, images ${il.report.cost:.3f}, text ${il.text_spent():.3f}; {out / 'contact.html'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("index", nargs="+", help="index files, in series reading order")
    ap.add_argument("--series", help="the series manifest")
    ap.add_argument("--entities", required=True, help="entity ids, comma separated")
    ap.add_argument("--out", required=True)
    ap.add_argument("--provider", default="gemini", help="the image provider")
    ap.add_argument("--model", default=None, help="the image model (default: the provider's)")
    ap.add_argument("--quality", default="draft")
    ap.add_argument("--cap", type=float, default=1.0, help="stop before spending more than this, in USD (images and text)")
    ap.add_argument("--style", default="digital-art")
    ap.add_argument("--text-provider", default=None, help="the text provider (default: claude with a key, else --provider)")
    ap.add_argument("--existing", help="a folder of existing portraits named <entity>-<anything>.<ext>")
    a = ap.parse_args(argv)
    from lorekeeper import cli
    tp = a.text_provider or ("claude" if llm.env_key("claude") else a.provider)
    tier = lambda which: llm.PROVIDERS[tp].get(which)           # noqa: E731
    ns = argparse.Namespace(provider=tp, api_key_file=None)
    picker = cli._make_model(ns, tier("cheap"), tp)
    writer = cli._make_model(ns, tier("strong") or tier("cheap"), tp)
    image = llm.make_image(a.provider, a.model)
    return run(a, picker, picker, writer, image)


if __name__ == "__main__":
    sys.exit(main())
