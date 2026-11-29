"""Is an entry's own picture framed by what it is? A person from mid-chest up (unchanged, the control), a creature whole, a
group as a whole and never one person standing for it, a place as an establishing view, a thing as the object itself.

    set -a; . ~/projects/lorekeeper/.env; set +a
    uv run --extra claude --extra web python bench/kind_framing.py --out DIR \
        --index RR/red-rising.lore.json --epub RR/193574432e9ff117.epub [--cap 1.0] [--dry-run]

RR is `~/projects/lorekeeper/.claude/work/add-reference-applies-to/redrising/`. Each case is one entity of the book at its
last anchor. The new prompt is the pipeline's (`frame_for` by the entity's type); the old one is the same pipeline with the
frame forced back to what it was before (a portrait of any type a bust in PORTRAIT_WRITER at the portrait shape, a place and a
thing in WRITER with their older task lines). Each prompt is written once (Claude's cheap model) and drawn TIMES times on
Gemini `gemini-nano-banana-2.1` at standard, in watercolour; the person is drawn from its one prompt only (old and new are the
same bytes, `tests/test_art.py::test_a_persons_portrait_is_byte_for_byte_what_it_was`).

Then a vision model (Claude's strong model) judges every drawing blind against RUBRIC: it sees the drawing, the entity's
type and the companion's latest description of it, never the condition or the prompt. Everything goes into DIR: `sets/`,
`results.json`, `sheet.html` and `sheet.jpg` (old beside new, one row per case). The cap covers every image call.

`--dry-run` makes no call of any kind: a scripted writer (FakeWriter) answers every text call and nothing is drawn; it writes
every prompt the run would draw to `DIR/prompts.json`, prints them and prices the run.
"""

from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path

from lorekeeper import art, epub, llm

# (case id, kind, entity id) on Red Rising; the anchor is the book's last
CASES = [
    ("armada", "portrait", "armada-of-mars"),     # a group that is a fleet
    ("violet", "portrait", "violet"),             # a group that is a colour of people
    ("pitvipers", "portrait", "pitvipers"),       # a creature
    ("institute", "place", "institute"),
    ("slingblade", "thing", "slingblade"),
    ("darrow", "portrait", "darrow"),             # a person: the control, old and new the same prompt
]
CONTROL = "darrow"
TIMES = 2
IMAGE_MODEL = "gemini-nano-banana-2.1"

# the task lines of a place and a thing before the frame followed the type (the old condition draws with them)
OLD_TASKS = {
    "place": "Write the prompt for a picture of the place to draw as it looks at this point; people only where the material puts them there.",
    "thing": "Write the prompt for a picture of the thing to draw as it looks at this point, in a plain setting or the place the material puts it.",
}

RUBRIC = """You judge a picture an image model drew for a reader's illustrated companion to a novel. You get the picture, then what it was meant to show: the type of the entry (a person, a creature, a group, a place or a thing) and the companion's description of it.

Look closely, then answer:
- "subject": what the picture's subject is, one of "one_person" (one person is the subject, whoever else is there), "many_people" (people together, none the subject), "creature" (an animal or creature), "vessels_or_machines" (ships, craft, vehicles, machines), "place" (a building, a landscape, a room, a city), "object" (one thing), "emblem" (a sign, banner, colours or symbol), "other".
- "crop": how the main subject is framed: "head_and_chest" (head and upper body only), "half" (to the waist or the knees), "whole" (the whole of it in the picture), "cut" (cut by the edges some other way).
- "one_for_many": true only when the entry is a group and the picture shows one person, or one figure, as if that one were the group.
- "fits_type": 1 to 5, how well the picture shows an entry of this type as such: a person as a likeness of that person; a creature as the whole creature; a group as the group itself (its members together, its vessels, its ranks, its emblem and colours, whatever the description makes it); a place as a view of the place, no figure its subject; a thing as the object itself, whole and clear. 5 is plainly right, 1 plainly wrong.
- "fits_description": 1 to 5, how well it shows what the description says (a thing the picture leaves out counts less than a thing it draws wrong).
- "why": one short sentence.
Judge only what you see."""
SCHEMA = {"type": "object", "required": ["subject", "crop", "one_for_many", "fits_type", "fits_description", "why"],
          "properties": {
              "subject": {"type": "string", "enum": ["one_person", "many_people", "creature", "vessels_or_machines", "place",
                                                     "object", "emblem", "other"]},
              "crop": {"type": "string", "enum": ["head_and_chest", "half", "whole", "cut"]},
              "one_for_many": {"type": "boolean"},
              "fits_type": {"type": "integer"}, "fits_description": {"type": "integer"}, "why": {"type": "string"}}}

# what the scripted writer of a dry run says: ordinary words only, so the name checks pass, and long enough for every range
FAKE_TEXT = ("The subject stands as the material gives it, drawn plainly and in full, with every part of it easy to read. "
             "Around it the setting is simple and quiet, of the period and the place the book makes plain, and soft even light "
             "falls across it from one side, leaving the far edges in a gentle shade.")


class FakeWriter:
    """A text model that makes no call: the writer gets FAKE_TEXT, every choosing call an empty answer of its own shape."""
    name, provider = "fake-writer", ""

    def __init__(self):
        self.usage = llm.Usage()
        self.calls: list[tuple[str, str]] = []

    def complete(self, system, prompt, schema, prefix=None, images=()):
        self.calls.append((system, prompt))
        props = (schema or {}).get("properties", {})
        if "text" in props:
            return {"text": FAKE_TEXT, **({"shows": []} if "shows" in props else {})}
        return {k: [] if v.get("type") == "array" else {} if v.get("type") == "object" else False
                for k, v in props.items()}


class Noting:
    """The image model, keeping what each call was sent besides the prompt."""

    def __init__(self, model):
        self.model, self.sent = model, []
        self.provider, self.name = getattr(model, "provider", ""), getattr(model, "name", "")

    def draw(self, prompt, **kw):
        self.sent.append({"prompt": prompt, "note": kw.get("note", ""), "shape": kw.get("shape")})
        return self.model.draw(prompt, **kw)


class Old:
    """While open, the pipeline frames as it did before the frame followed the type."""

    def __enter__(self):
        self.saved = (art.Illustrator.frame_of, art.PLACE_WRITER, art.THING_WRITER, dict(art.TASKS))
        art.Illustrator.frame_of = lambda self, job: art.frame_for(job.kind, None)   # noqa: E731 - a bust for any portrait
        art.PLACE_WRITER = art.THING_WRITER = art.WRITER
        art.TASKS.update(OLD_TASKS)
        return self

    def __exit__(self, *exc):
        art.Illustrator.frame_of, art.PLACE_WRITER, art.THING_WRITER, tasks = self.saved
        art.TASKS.clear()
        art.TASKS.update(tasks)


def description(doc: dict, eid: str) -> tuple[str, str]:
    """The entity's type word and its latest profile (else its latest facet): what the judge is told it should show."""
    e = next(x for x in doc["entities"] if x["id"] == eid)
    facets = e.get("facets", [])
    prof = [f for f in facets if f.get("kind") == "profile"] or facets
    return art.TYPE_WORDS.get(e["type"], "thing"), (prof[-1]["text"] if prof else "")


def sheet(out: Path, rows: list[dict]) -> None:
    """sheet.html (always) and sheet.jpg (with Pillow): one row per case, the old drawings then the new ones."""
    cases = list(dict.fromkeys(r["case"] for r in rows))
    cells = []
    for cid in cases:
        tds = []
        for cond in ("old", "new"):
            for r in [r for r in rows if r["case"] == cid and r["condition"] == cond]:
                j = r.get("judge") or {}
                cap = f"{cond} #{r['take']}: {j.get('subject', '?')}, {j.get('crop', '?')}, type {j.get('fits_type', '?')}"
                img = f'<img src="{html.escape(r["file"])}" height="240">' if r.get("file") else "(not drawn)"
                tds.append(f"<td>{img}<br><small>{html.escape(cap)}</small></td>")
        cells.append(f"<tr><th>{html.escape(cid)}</th>{''.join(tds)}</tr>")
    (out / "sheet.html").write_text("<!doctype html><meta charset=utf-8><title>kind framing</title>"
                                    f"<table>{''.join(cells)}</table>\n")
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return
    h, pad = 240, 8
    grid = [[r for c in ("old", "new") for r in rows if r["case"] == cid and r["condition"] == c and r.get("file")]
            for cid in cases]
    thumbs = [[Image.open(out / r["file"]).convert("RGB") for r in row] for row in grid]
    thumbs = [[t.resize((max(1, t.width * h // t.height), h)) for t in row] for row in thumbs]
    width = max([sum(t.width + pad for t in row) for row in thumbs] + [1]) + 120
    page = Image.new("RGB", (width, len(thumbs) * (h + 28) + pad), "white")
    d = ImageDraw.Draw(page)
    for y, (cid, row, recs) in enumerate(zip(cases, thumbs, grid)):
        top, x = pad + y * (h + 28), 120
        d.text((pad, top + h // 2), cid, fill="black")
        for t, r in zip(row, recs):
            page.paste(t, (x, top))
            d.text((x, top + h + 4), f"{r['condition']} #{r['take']}", fill="black")
            x += t.width + pad
    page.save(out / "sheet.jpg", quality=85)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--epub", required=True)
    ap.add_argument("--style", default="watercolour")
    ap.add_argument("--quality", default="standard")
    ap.add_argument("--image-model", default=IMAGE_MODEL)
    ap.add_argument("--cap", type=float, default=1.0)
    ap.add_argument("--dry-run", action="store_true", help="no call of any kind: write and price every prompt")
    ap.add_argument("--sheet", action="store_true", help="only lay out the contact sheet from DIR/results.json")
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if a.sheet:
        sheet(out, json.loads((out / "results.json").read_text())["rows"])
        return 0
    log = lambda m: print(m, file=sys.stderr)  # noqa: E731
    doc = json.loads(Path(a.index).read_text())
    book = epub.read(a.epub)
    at = doc["anchors"][-1]["id"]
    if a.dry_run:
        writer = picker = FakeWriter()
        image = None
    else:
        writer = llm.make("claude", llm.PROVIDERS["claude"]["cheap"], api_key=llm.env_key("claude"))
        picker = writer
        image = Noting(llm.make_image("gemini", a.image_model, api_key=llm.env_key("gemini")))
    judge = None if a.dry_run else llm.make("claude", llm.PROVIDERS["claude"]["strong"], api_key=llm.env_key("claude"))
    slug = art.style_slug(a.style)

    def illustrator(cond: str):
        sink = art.FileSink(out / "sets" / cond / slug) if not a.dry_run else _Mem()
        return art.Illustrator([art.Book(doc, book, sink, None)], writer, image, a.style, portraits=None,
                               quality=a.quality, workers=1, log=log, pause=0, cap=a.cap, cheap_text=picker,
                               portrait_text=writer)

    ils = {"old": illustrator("old"), "new": illustrator("new")}
    prompts: dict[tuple[str, str], tuple[art.Job, art.Prompt]] = {}
    for cid, kind, eid in CASES:
        for cond in ("old", "new") if cid != CONTROL else ("new",):
            il = ils[cond]
            if cond == "old":
                with Old():
                    job = il.job(kind, eid, at=at, looks="cached", shape=art.SHAPE_OF[kind])
                    pr = il.make_prompt(job)
            else:
                job = il.job(kind, eid, at=at, looks="cached")
                pr = il.make_prompt(job)
            prompts[(cid, cond)] = (job, pr)
            log(f"{cid} {cond} ({il.frame_of(job) if cond == 'new' else 'old'}, {pr.shape}):\n  {pr.text}\n")

    each = {f"{cid} {cond}": llm.image_price("gemini", a.image_model, a.quality, pr.shape) or 0.0
            for (cid, cond), (_job, pr) in prompts.items()}
    n = TIMES * len(prompts)
    total = TIMES * sum(each.values())
    planned = {"pictures": n, "each": each, "images": round(total, 4), "cap": a.cap,
               "image_model": a.image_model, "quality": a.quality, "style": a.style}
    if planned["images"] > a.cap:
        raise SystemExit(f"{n} pictures at ${total:.2f} is over the ${a.cap:.2f} cap")
    if a.dry_run:
        dump = [{"case": cid, "condition": cond, "kind": job.kind, "target": job.target, "shape": pr.shape,
                 "frame": "old" if cond == "old" else ils[cond].frame_of(job), "prompt": pr.text,
                 "system": _which(writer.calls, pr.writer), "task": pr.writer.split("\n", 1)[0]} for (cid, cond), (job, pr) in prompts.items()]
        (out / "prompts.json").write_text(json.dumps({"planned": planned, "prompts": dump}, indent=1, ensure_ascii=False))
        print(json.dumps(planned))
        return 0

    rows = []
    for (cid, cond), (job, pr) in prompts.items():
        il = ils[cond]
        for take in range(1, TIMES + 1):
            if cond == "old":
                with Old():
                    rec = il.draw(job, prompt=pr, text=pr.text)
            else:
                rec = il.draw(job, prompt=pr, text=pr.text)
            rows.append({"case": cid, "condition": cond, "take": take, "kind": job.kind, "target": job.target,
                         "shape": pr.shape, "prompt": pr.text, "frame": (rec or {}).get("frame"),
                         "file": str((out / "sets" / cond / slug / rec["file"]).relative_to(out)) if rec else None})
            log(f"  {cid} {cond} #{take}: {rows[-1]['file']}")
    if CONTROL in {r["case"] for r in rows}:     # the control is one prompt: shown on both sides of the sheet
        rows += [{**r, "condition": "old"} for r in rows if r["case"] == CONTROL]

    for r in rows:          # blind: the drawing, the type and the description, never the condition or the prompt
        if not r["file"] or r.get("judge"):
            continue
        typ, desc = description(doc, r["target"])
        data = (out / r["file"]).read_bytes()
        ask = f"<type>{typ}</type>\n<description>{desc}</description>\nThe picture is above."
        try:
            j = judge.complete(RUBRIC, ask, SCHEMA, images=[(data, art.mime_of(data) or "image/png")])
        except Exception as e:      # noqa: BLE001 - a failed judgement is reported, not fatal
            j = {"error": f"{type(e).__name__}: {e}"[:200]}
        for same in rows:            # the control's copy shares its judgement
            if same["file"] == r["file"]:
                same["judge"] = j
    spent = sum(il.report.cost for il in ils.values())
    result = {"planned": planned, "writer": writer.name, "judge": judge.name, "rows": rows,
              "cost": {"pictures": round(spent, 4), "text": round(sum(il.text_spent() for il in ils.values()), 4),
                       "judge": round(judge.usage.cost_usd, 4)},
              "reports": {k: il.report.lines() for k, il in ils.items()}}
    (out / "results.json").write_text(json.dumps(result, indent=1, ensure_ascii=False))
    sheet(out, rows)
    print(json.dumps(result["cost"]))
    return 0


class _Mem:
    """A Sink in memory, for a dry run: nothing is written."""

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


def _which(calls: list[tuple[str, str]], prompt: str) -> str:
    """The name of the writer system text a dry run's writer call was given (for prompts.json)."""
    for system, p in calls:
        if p.startswith(prompt[:200]):
            return next((k for k in ("PORTRAIT_WRITER", "CREATURE_WRITER", "GROUP_WRITER", "PLACE_WRITER", "THING_WRITER",
                                     "WRITER") if getattr(art, k) == system), "?")
    return "?"


if __name__ == "__main__":
    raise SystemExit(main())
