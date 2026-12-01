"""A first portrait drawn from how the book first describes the character (forward look), against main.

    set -a; . ~/projects/lorekeeper/.env; set +a
    uv run --extra claude --extra web python bench/first_description.py INDEX --epub EPUB \
        --entities darrow,mustang --out DIR --branch-label after [--cap 1.0] [--dry-run]

For each entity: the first portrait on demand at its first appearance (`job("portrait", id, at=<its `from`>)`, so the picture
is filed there), written by Claude's strong tier and drawn once on Gemini. Run it in the main worktree (`--branch-label
before`: no forward look exists there, the script copes) and in the branch (`after`) on the same copies of the index and
EPUB, then compare the two `contact.html` files.

DIR gets `sets/` (the pictures), `report.json` (per entity: the anchor it was filed at, the forward look sentences used and
their item ids, the writer's prompt text, the prompt sent, the record's id and cost; plus the totals) and `contact.html`.
`--dry-run` makes no call: a scripted writer answers, nothing is drawn, the prompts and the price are written to report.json.
"""
from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path

from lorekeeper import art, epub, llm

IMAGE_MODEL = "gemini-nano-banana-2.1"
FAKE_TEXT = ("A figure drawn plainly, as the material gives it, with a quiet plain background and soft even light falling from "
             "one side across the face and shoulders, in the dress of the period and the place the book makes plain.")


class FakeWriter:
    """A text model that makes no call: the writer gets FAKE_TEXT, every choosing call an empty answer of its own shape."""
    name, provider = "fake-writer", ""

    def __init__(self):
        self.usage = llm.Usage()

    def complete(self, system, prompt, schema, prefix=None, images=()):
        props = (schema or {}).get("properties", {})
        if "text" in props:
            return {"text": FAKE_TEXT}
        return {k: [] if v.get("type") == "array" else {} if v.get("type") == "object" else False for k, v in props.items()}


class Mem:
    """A Sink in memory for a dry run."""

    def __init__(self):
        self.m, self.files = None, {}

    def manifest(self):
        return self.m

    def save(self, manifest):
        self.m = json.loads(json.dumps(manifest))

    def put(self, file, data):
        self.files[file] = data

    def read(self, file):
        return self.files.get(file)


def contact(out: Path, label: str, rows: list[dict]) -> None:
    cells = []
    for r in rows:
        img = f'<img src="{html.escape(r["file"])}" height="320">' if r.get("file") else "(not drawn)"
        fwd = "<br>".join(html.escape(s) for _, s in r["forwardLook"]) or "(no forward look)"
        cells.append(f"<tr><th>{html.escape(r['entity'])}<br><small>from {html.escape(str(r['anchor']))}</small></th>"
                     f"<td>{img}</td><td><b>later look</b><br>{fwd}<hr><small>{html.escape(r['prompt'])}</small></td></tr>")
    (out / "contact.html").write_text(f"<!doctype html><meta charset=utf-8><title>first description: {html.escape(label)}</title>"
                                      f"<h1>{html.escape(label)}</h1><table border=1 cellpadding=6>{''.join(cells)}</table>\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("index")
    ap.add_argument("--epub", required=True)
    ap.add_argument("--entities", required=True, help="entity ids, comma separated")
    ap.add_argument("--out", required=True)
    ap.add_argument("--branch-label", default="after")
    ap.add_argument("--style", default="watercolour")
    ap.add_argument("--quality", default="standard")
    ap.add_argument("--image-model", default=IMAGE_MODEL)
    ap.add_argument("--cap", type=float, default=1.0)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    log = lambda m: print(m, file=sys.stderr)  # noqa: E731
    doc = json.loads(Path(a.index).read_text())
    book = epub.read(a.epub)
    if a.dry_run:
        writer = cheap = FakeWriter()
        image, sink = None, Mem()
    else:
        writer = llm.make("claude", llm.PROVIDERS["claude"]["strong"], api_key=llm.env_key("claude"))
        cheap = llm.make("claude", llm.PROVIDERS["claude"]["cheap"], api_key=llm.env_key("claude"))
        image = llm.make_image("gemini", a.image_model, api_key=llm.env_key("gemini"))
        sink = art.FileSink(out / "sets" / art.style_slug(a.style))
    il = art.Illustrator([art.Book(doc, book, sink, None)], cheap, image, a.style, portraits=None, quality=a.quality, workers=1,
                         log=log, pause=0, cap=a.cap, portrait_text=writer)
    ents = {e["id"]: e for e in doc["entities"]}
    rows = []
    for eid in a.entities.split(","):
        e = ents[eid.strip()]
        job = il.job("portrait", e["id"], at=e["from"])
        pr = il.make_prompt(job)
        # main has no forward look: the script reads it only when the branch's API is there
        forward = il._forward_of(0, il.books[0].ents[e["id"]], job.anchor) if hasattr(il, "_forward_of") else []
        row = {"entity": e["id"], "anchor": job.anchor, "forwardLook": [list(x) for x in forward],
               "forwardItems": list(getattr(pr, "forward", []) or []), "writerText": pr.body, "prompt": pr.text, "shape": pr.shape,
               "id": None, "file": None, "cost": 0.0}
        if not a.dry_run:
            rec = il.draw(job, prompt=pr, text=pr.text)
            if rec:
                row.update(id=rec["id"], cost=rec.get("cost", 0.0), file=str(Path("sets") / art.style_slug(a.style) / rec["file"]),
                           recordForwardLook=rec.get("forwardLook"))
        rows.append(row)
        log(f"{e['id']}: filed at {job.anchor}, forward look {len(forward)} sentence(s)")
    report = {"branch": a.branch_label, "index": a.index, "style": a.style, "image_model": a.image_model, "quality": a.quality,
              "entities": rows, "cost": {"pictures": round(il.report.cost, 4), "text": round(il.text_spent(), 4)}}
    (out / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))
    contact(out, a.branch_label, rows)
    print(json.dumps(report["cost"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
