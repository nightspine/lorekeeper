"""Does each figure of a scene wear what fits that moment, not the outfit of the portrait its face comes from?

    set -a; . ~/projects/lorekeeper/.env; set +a
    uv run --extra claude --extra web python bench/scene_clothing.py --out DIR [--old art_main.py] [--cap 2.00] [--dry-run]

Two arms on the same scenes, provider, model and quality: "old" is main's prompt path (`--old`, else `git show
main:src/lorekeeper/art.py` written into DIR), "new" is this branch's (the <before_moment> paragraphs, the clothes rules and
`clothes` in the writer's reply, FIGURE_NOTE / CHEST_UP / LIKENESS_SCENE taking the face from the reference and the clothes
from the description). CASES are 12 scenes and 2 comics of Dracula (corpus `pg345`, `examples/dracula`) and Red Rising
(`.claude/work/add-reference-applies-to/redrising/`): 6 where the book states what a figure wears at that moment, 4 where the
moment implies it (a wedding, a fight, a night raid, a duel), 2 where nothing is known, and a comic page of each book.

First a portrait of each case's most named person is drawn by this branch's pipeline (portraits are byte for
byte the same on both arms: `tests/test_art.py::test_a_persons_portrait_is_byte_for_byte_what_it_was`), at the first look the
book gives before that person's first scene here, so it shows them as they first looked, and the same records and files are
put in both arms' sets: every scene's labelled figure with a portrait gets it as its reference. Each prompt is written once
(Gemini `gemini-2.5-flash`) and drawn once on Gemini `gemini-nano-banana-2.1` at draft, in `--style`.

Then a vision model (Claude Sonnet 5.5) judges every scene blind against RUBRIC, one call per picture: it sees the picture
and the reference portrait of each judged figure, and, per figure, who they are (the figure's first sentence in the new
prompt, its label taken off) and the clothes line the new prompt's writer gave them; never the arm or the prompt drawn. Per
figure it answers: wears what the clothes line says (yes, partly, no), copies the reference's outfit (yes, no), same face
as the reference (yes, no). A figure the new arm gave no clothes line is judged on the last two only.

DIR gets `sets/`, `results.json` (prompts, verdicts, costs), `sheet.html` (one row per case: the references, old, new, the
clothes lines and verdicts). The estimate is printed first, and the run refuses to start when it is over `--cap` (images,
the writer and the judge together).

`--dry-run` makes no call of any kind: a scripted writer (FakeWriter) answers every text call, a scripted image model
(FakeImage) returns a blank picture at no cost, and no judge is called. It builds every prompt of both arms (portraits,
scenes and comics, with the reference note each image call would get), writes them to `DIR/prompts.json`, prints three scenes
and a comic of the new arm, and prices the run.
"""

from __future__ import annotations

import argparse
import html
import importlib.util
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

from lorekeeper import art, epub, llm

HOME = Path.home() / "projects" / "lorekeeper"
BOOKS = {
    "dracula": (HOME / "examples/dracula/dracula.json", HOME / "corpus/pg345/pg345.epub"),
    "redrising": (HOME / ".claude/work/add-reference-applies-to/redrising/red-rising.lore.json",
                  HOME / ".claude/work/add-reference-applies-to/redrising/193574432e9ff117.epub"),
}
# (case id, book, kind, event id: the event drawn, or for a comic the event whose chapter is drawn, group). Bench data only:
# nothing in the pipeline names a book.
CASES = [
    ("d-clothes", "dracula", "event", "dracula.ev.41", "stated"),     # the Count leaves wearing Harker's own clothes
    ("d-nightdress", "dracula", "event", "dracula.ev.253", "stated"),  # Jonathan wakes, Mina in her nightdress, bloodied
    ("d-churchyard", "dracula", "event", "dracula.ev.188", "stated"),  # Lucy in the churchyard in her grave clothes
    ("d-wedding", "dracula", "event", "dracula.ev.95", "implied"),     # married in a hospital in Buda-Pesth
    ("d-sunset", "dracula", "event", "dracula.ev.346", "implied"),     # the fight at the cart, in the snow at sunset
    ("d-knife", "dracula", "event", "dracula.ev.125", "none"),         # Renfield attacks Seward in his study
    ("r-armor", "redrising", "event", "red-rising.ev.361", "stated"),  # Apollo's recoilArmor and boots taken
    ("r-wolfcloak", "redrising", "event", "red-rising.ev.283", "stated"),  # the ambush at the fire, wolfcloaks
    ("r-dancer", "redrising", "event", "red-rising.ev.57", "stated"),  # Dancer's reveal among the Sons
    ("r-raid", "redrising", "event", "red-rising.ev.313", "implied"),  # a night raid across a frozen river
    ("r-duel", "redrising", "event", "red-rising.ev.248", "implied"),  # the duel circle against Pax
    ("r-mission", "redrising", "event", "red-rising.ev.64", "none"),   # the narrator asks Dancer his mission
    ("d-comic", "dracula", "comic", "dracula.ev.41", "comic"),         # the chapter of the Count in Harker's clothes
    ("r-comic", "redrising", "comic", "red-rising.ev.361", "comic"),   # War on Heaven
]
FIGURES = 1                     # portraits drawn per case: its most named person with a profile (the cap holds 1)
WRITER = ("gemini", "gemini-2.5-flash")
IMAGE_MODEL = "gemini-nano-banana-2.1"
JUDGE = ("claude", "claude-sonnet-5-5")
WRITER_TOKENS = (6500, 450)     # one scene prompt, a margin over the material with <before_moment> (comics: 1.5 times)
JUDGE_TOKENS = (6000, 500)      # one picture and up to three references in, the verdicts out

RUBRIC = """You judge a picture an image model drew for a reader's illustrated companion to a novel. You get the picture first, then a reference portrait of each figure to judge, in the order the figures are listed.

For each figure listed (who they are, and what they should be wearing when a line is given):
- "figure": its letter, as listed.
- "found": true when you can tell which figure in the picture it is.
- "wears": when a clothes line is given, whether the figure wears what it says: "yes" (the main garments are there), "partly" (some of it), "no"; "n/a" when no line is given or the figure is not found.
- "copies_reference": "yes" when the figure wears the same outfit as their reference portrait (the same garments, cut and colours, as far as the portrait shows them), else "no"; "n/a" when not found.
- "same_face": "yes" when the figure's face, hair and colouring are the reference portrait's, else "no"; "n/a" when not found.
- "why": one short sentence.
Judge only what you see. A loose drawing style is no fault."""
SCHEMA = {"type": "object", "required": ["figures"], "properties": {"figures": {"type": "array", "items": {
    "type": "object", "required": ["figure", "found", "wears", "copies_reference", "same_face", "why"],
    "properties": {"figure": {"type": "string"}, "found": {"type": "boolean"},
                   "wears": {"type": "string", "enum": ["yes", "partly", "no", "n/a"]},
                   "copies_reference": {"type": "string", "enum": ["yes", "no", "n/a"]},
                   "same_face": {"type": "string", "enum": ["yes", "no", "n/a"]}, "why": {"type": "string"}}}}}}


# ---- the scripted models of a dry run (no call of any kind)

FAKE_SCENE = ("A plain scene of the story's period, drawn as the material gives it, the figures easy to tell apart and the "
              "setting simple and quiet around them, built of rough stone and lit by soft even light from one side, leaving "
              "the far corners in a gentle shade.")
FAKE_PANEL = "A plain panel of the story's period, the setting simple and quiet, lit by soft even light from one side."


class FakeWriter:
    """A text model that makes no call: a scene gets FAKE_SCENE with each label it was given ("Figure A, a figure in plain
    clothes of the period, ...") and those clothes in `clothes`; a comic one such panel per moment; every choosing call an
    empty answer of its own shape."""
    name, provider = "fake-writer", ""

    def __init__(self):
        self.usage = llm.Usage()
        self.calls: list[tuple[str, str]] = []

    def complete(self, system, prompt, schema, prefix=None, images=()):
        self.calls.append((system, prompt))
        props = (schema or {}).get("properties", {})
        labels = re.findall(r'<entry name="[^"]*"[^>]*? figure="([A-F])"', prompt)
        who = "".join(f" Figure {x}, a figure in plain clothes of the period, stands to one side." for x in labels)
        clothes = [{"figure": x, "text": "plain clothes of the period"} for x in labels]
        if "panels" in props:
            n = len(re.findall(r'<moment n="(\d+)"', prompt))
            short = "".join(f" Figure {x} stands by in plain clothes." for x in labels)
            return {"panels": [{"n": k, "text": FAKE_PANEL + short} for k in range(1, n + 1)], "shows": [], "clothes": clothes}
        if "text" in props:
            return {"text": FAKE_SCENE + who, **({"shows": []} if "shows" in props else {}),
                    **({"clothes": clothes} if "clothes" in props else {})}
        return {k: [] if v.get("type") == "array" else {} if v.get("type") == "object" else False for k, v in props.items()}


class FakeImage:
    """An image model that makes no call: a tiny PNG per call, at no cost, keeping what each call was sent."""
    provider, name = "gemini", IMAGE_MODEL

    def __init__(self):
        self.sent: list[dict] = []

    def draw(self, prompt, *, shape="landscape", quality="draft", references=(), **kw):
        import struct
        import zlib
        self.sent.append({"prompt": prompt, "note": kw.get("note", ""), "shape": shape, "references": len(references)})
        raw = b"\x00\xff\xff\xff"
        png = (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
               + _chunk(b"IDAT", zlib.compress(raw)) + _chunk(b"IEND", b"") + str(len(self.sent)).encode())
        return art.images.Drawn(png, "image/png", self.name, 0.0)


def _chunk(kind: bytes, data: bytes) -> bytes:
    import struct
    import zlib
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


class Noting:
    """The live image model, keeping what each call was sent besides the prompt."""

    def __init__(self, model):
        self.model, self.sent = model, []
        self.provider, self.name = getattr(model, "provider", ""), getattr(model, "name", "")

    def draw(self, prompt, **kw):
        self.sent.append({"prompt": prompt, "note": kw.get("note", ""), "shape": kw.get("shape"),
                          "references": len(kw.get("references") or ())})
        return self.model.draw(prompt, **kw)


class Mem:
    """A Sink in memory (a dry run writes nothing)."""

    def __init__(self, m=None, files=None):
        self.m, self.files = m, dict(files or {})

    def manifest(self):
        return self.m

    def save(self, manifest):
        self.m = json.loads(json.dumps(manifest))

    def put(self, file, data):
        self.files[file] = data

    def read(self, file):
        return self.files.get(file)


def load_old(path: Path):
    spec = importlib.util.spec_from_file_location("lorekeeper.art_main", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["lorekeeper.art_main"] = mod
    spec.loader.exec_module(mod)
    return mod


def text_hash(doc: dict) -> str:
    return next(e["textHash"] for e in doc["editions"] if e.get("builtFrom") is True)


def figures_of(il, job) -> list[str]:
    """The case's people to draw portraits of: the (at most FIGURES) most named people or creatures it shows that have a
    profile visible at the job's anchor."""
    vis = {x["id"]: x for x in il.view(job.bi, job.anchor, job.finished)["entities"]}
    out = []
    for eid in il._figures(job):
        v = vis.get(eid)
        if v and v["type"] in art.PORTRAIT_TYPES and v.get("profile"):
            out.append(eid)
    return out[:FIGURES]


def who_of(body: str, label: str) -> str:
    """The first sentence of a prompt that calls a figure by its label, the label taken off: who the judge is to look for."""
    for s in re.split(r"(?<=[.!?])\s+", body):
        if re.search(rf"\b[Ff]igure {label}\b", s):
            return re.sub(rf"\b[Ff]igure {label},?\s*", "", s).strip()
    return ""


def sheet(out: Path, rows: list[dict]) -> None:
    trs = []
    for r in rows:
        cells = [f"<th>{html.escape(r['case'])}<br><small>{html.escape(r['group'])}</small></th>"]
        refs = "".join(f'<img src="{html.escape(p)}" height="120" title="figure {html.escape(lab)}"><br>'
                       for lab, p in r.get("refs", {}).items())
        cells.append(f"<td>{refs or '(no reference)'}</td>")
        for arm in ("old", "new"):
            a = r.get(arm) or {}
            img = f'<img src="{html.escape(a["file"])}" height="260">' if a.get("file") else f"({html.escape(a.get('skipped', 'not drawn'))})"
            lines = []
            for f in (a.get("judge") or {}).get("figures", []):
                lines.append(f"figure {f.get('figure')}: wears {f.get('wears')}, copies ref {f.get('copies_reference')}, "
                             f"face {f.get('same_face')}")
            cells.append(f"<td>{img}<br><small>{'<br>'.join(html.escape(x) for x in lines)}</small></td>")
        clothes = "<br>".join(f"figure {html.escape(lab)}: {html.escape(c)}" for lab, c in r.get("clothes", {}).items())
        cells.append(f"<td><small>{clothes or '(no clothes line)'}</small></td>")
        trs.append(f"<tr>{''.join(cells)}</tr>")
    (out / "sheet.html").write_text(
        "<!doctype html><meta charset=utf-8><title>scene clothing</title><style>td,th{vertical-align:top;padding:4px}"
        "small{display:block;max-width:420px}</style><table><tr><th>case</th><th>references</th><th>old (main)</th>"
        f"<th>new (branch)</th><th>clothes lines (new)</th></tr>{''.join(trs)}</table>\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--old", help="main's art.py (default: git show main:src/lorekeeper/art.py)")
    ap.add_argument("--style", default="digital-art")
    ap.add_argument("--quality", default="draft")
    ap.add_argument("--image-model", default=IMAGE_MODEL)
    ap.add_argument("--cap", type=float, default=2.00)
    ap.add_argument("--dry-run", action="store_true", help="no call of any kind: build and price every prompt")
    ap.add_argument("--sheet", action="store_true", help="only lay out the contact sheet from DIR/results.json")
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if a.sheet:
        sheet(out, json.loads((out / "results.json").read_text())["rows"])
        return 0
    log = lambda m: print(m, file=sys.stderr)  # noqa: E731
    old_path = Path(a.old) if a.old else out / "art_main.py"
    if not a.old:
        old_path.write_text(subprocess.run(["git", "show", "main:src/lorekeeper/art.py"], check=True, capture_output=True,
                                           text=True).stdout)
    arms = {"old": load_old(old_path), "new": art}

    if a.dry_run:
        writer = picker = FakeWriter()
        image = FakeImage()
        judge = None
    else:
        writer = llm.make(WRITER[0], WRITER[1], api_key=llm.env_key(WRITER[0]))
        picker = writer
        image = Noting(llm.make_image("gemini", a.image_model, api_key=llm.env_key("gemini")))
        judge = llm.make(JUDGE[0], JUDGE[1], api_key=llm.env_key(JUDGE[0]))
    slug = art.style_slug(a.style)
    books = {k: (json.loads(Path(i).read_text()), epub.read(str(e))) for k, (i, e) in BOOKS.items()
             if any(c[1] == k for c in CASES)}

    def illustrator(mod, key: str, sink, cap: float):
        doc, bk = books[key]
        return mod.Illustrator([mod.Book(doc, bk, sink, None)], writer, image, a.style, portraits=None, quality=a.quality,
                               workers=1, log=log, pause=0, cap=cap, cheap_text=picker, portrait_text=writer)

    def sink_for(arm: str, key: str, manifest=None, files=None):
        if a.dry_run:
            return Mem(manifest, files)
        s = art.FileSink(out / "sets" / arm / key / slug)
        for f, data in (files or {}).items():
            s.put(f, data)
        if manifest is not None:
            s.save(manifest)
        return s

    # the price, before any call: portraits, both arms' scenes and comics, the writer and the judge
    price = llm.image_price("gemini", a.image_model, a.quality, "portrait") or 0.0
    scene_price = llm.image_price("gemini", a.image_model, a.quality, "landscape") or 0.0
    probe = {k: illustrator(art, k, Mem(), a.cap) for k in books}
    jobs = {}
    portraits: dict[str, dict[str, str]] = {k: {} for k in books}    # book -> entity -> the anchor of its first scene here
    for cid, key, kind, ev, group in CASES:
        il = probe[key]
        b = il.books[0]
        e = b.events[ev]
        job = il.job("event", ev, at=e["from"]) if kind == "event" else il.job("comic", b.chapter_of(e["from"])["title"])
        jobs[cid] = job
        for eid in figures_of(il, job):
            first = portraits[key].get(eid)
            if first is None or b.ord_of[job.anchor] < b.ord_of[first]:
                portraits[key][eid] = job.anchor
    n_portraits = sum(len(v) for v in portraits.values())
    n_scenes = 2 * len(CASES)
    comics = sum(c[2] == "comic" for c in CASES)
    w_in, w_out = (llm.model_price(*WRITER) or (0.30, 2.50))[:2]
    j_in, j_out = (llm.model_price(*JUDGE) or (2.00, 10.00))[:2]
    each_writer = (WRITER_TOKENS[0] * w_in + WRITER_TOKENS[1] * w_out) / 1e6
    each_judge = (JUDGE_TOKENS[0] * j_in + JUDGE_TOKENS[1] * j_out) / 1e6
    est = {"portraits": n_portraits, "scenes": n_scenes, "images": round(n_portraits * price + n_scenes * scene_price, 4),
           "writer": round((n_portraits + 2 * (len(CASES) - comics) + 3 * comics) * each_writer, 4),
           "judge": round(n_scenes * each_judge, 4), "cap": a.cap, "image_model": a.image_model, "quality": a.quality,
           "style": a.style, "writer_model": "/".join(WRITER), "judge_model": "/".join(JUDGE)}
    est["total"] = round(est["images"] + est["writer"] + est["judge"], 4)
    print(json.dumps({"estimate": est}))
    if est["total"] > a.cap:
        raise SystemExit(f"the run would cost about ${est['total']:.2f}, over the ${a.cap:.2f} cap")

    # 1. the portraits, by this branch's pipeline, then put in both arms' sets
    seeded: dict[str, tuple[dict, dict]] = {}
    for key, ents in portraits.items():
        doc, _ = books[key]
        sink = sink_for("refs", key)
        il = illustrator(art, key, sink, a.cap)
        for eid, at in ents.items():
            try:
                job = il.job("portrait", eid, at=at, looks="cached" if a.dry_run else "make")
                il.draw(job)
            except ValueError as e:
                log(f"portrait {eid}: {e}")
        man = sink.manifest() or art.blank(text_hash(doc), a.style)
        files = {r["file"]: sink.read(r["file"]) for r in man.get("pictures", [])}
        seeded[key] = (man, files)
        log(f"{key}: {len(man.get('pictures', []))} portraits")

    # 2. each case on both arms, from the same portraits
    spent = 0.0
    rows, dump = [], []
    ils = {}
    for arm, mod in arms.items():
        for key in books:
            man, files = seeded[key]
            ils[(arm, key)] = illustrator(mod, key, sink_for(arm, key, json.loads(json.dumps(man)), files), a.cap)
    for cid, key, kind, ev, group in CASES:
        row = {"case": cid, "book": key, "kind": kind, "group": group}
        for arm in arms:
            il = ils[(arm, key)]
            b = il.books[0]
            e = b.events[ev]
            try:
                job = il.job("event", ev, at=e["from"]) if kind == "event" else il.job("comic", b.chapter_of(e["from"])["title"])
                pr = il.make_prompt(job)
                sent_before = len(image.sent)
                rec = il.draw(job, pr)
            except Exception as ex:      # noqa: BLE001 - a bench: record and go on
                row[arm] = {"skipped": f"{type(ex).__name__}: {ex}"[:200]}
                log(f"{cid} {arm}: skipped, {row[arm]['skipped']}")
                continue
            note = image.sent[sent_before]["note"] if len(image.sent) > sent_before else ""
            figs = (rec or {}).get("figures") or []
            row[arm] = {"prompt": pr.text, "body": pr.body, "note": note, "figures": figs, "record": (rec or {}).get("id"),
                        "file": str(Path("sets") / arm / key / slug / rec["file"]) if rec and not a.dry_run else None}
            if arm == "new":
                row["clothes"] = {f["label"]: f["clothes"] for f in figs if f.get("clothes")}
                row["who"] = {f["label"]: who_of(pr.body, f["label"]) for f in figs}
                row["refs"] = {f["label"]: str(Path("sets") / "refs" / key / slug / _file(seeded[key][0], f["ref"]))
                               for f in figs if f.get("ref") and _file(seeded[key][0], f["ref"])}
                row["before_moment"] = _block(pr.writer, "before_moment")
            dump.append({"case": cid, "arm": arm, "kind": kind, "group": group, "writer_material": pr.writer,
                         "prompt": pr.text, "note": note, "figures": figs})
        rows.append(row)

    if a.dry_run:
        (out / "prompts.json").write_text(json.dumps({"estimate": est, "prompts": dump}, indent=1, ensure_ascii=False))
        shown = [d for d in dump if d["arm"] == "new" and d["case"] in ("d-nightdress", "d-sunset", "r-raid", "d-comic")]
        for d in shown:
            print(f"\n== {d['case']} ({d['group']}) ==\n<before_moment>: {_block(d['writer_material'], 'before_moment')[:1200]}"
                  f"\nprompt: {d['prompt']}\nnote: {d['note']}\nfigures: {json.dumps(d['figures'])}")
        sheet(out, rows)
        return 0

    # 3. the judge: blind, one call per picture (the picture, then each judged figure's reference portrait)
    for row in rows:
        for arm in arms:
            a_ = row.get(arm) or {}
            if not a_.get("file"):
                continue
            labels = [lab for lab in row.get("who", {}) if lab in row.get("refs", {})]
            if not labels:
                continue
            pics = [((out / a_["file"]).read_bytes(),)]
            pics += [((out / row["refs"][lab]).read_bytes(),) for lab in labels]
            listed = "\n".join(f'- figure {lab}: {row["who"][lab] or "a figure of the scene"}'
                               + (f'\n  clothes line: {row["clothes"][lab]}' if lab in row.get("clothes", {}) else
                                  "\n  clothes line: (none)") for lab in labels)
            ask = f"The picture is first, then one reference portrait per figure below, in this order.\n\nFigures:\n{listed}"
            try:
                a_["judge"] = judge.complete(RUBRIC, ask, SCHEMA, images=[(d, art.mime_of(d) or "image/png") for (d,) in pics])
            except Exception as ex:   # noqa: BLE001 - a failed judgement is reported, not fatal
                a_["judge"] = {"error": f"{type(ex).__name__}: {ex}"[:200]}
    spent = sum(il.report.cost for il in ils.values())
    tally: dict[str, Counter] = {arm: Counter() for arm in arms}
    for row in rows:
        for arm in arms:
            for f in ((row.get(arm) or {}).get("judge") or {}).get("figures", []):
                for k in ("wears", "copies_reference", "same_face"):
                    tally[arm][f"{k}={f.get(k)}"] += 1
    result = {"estimate": est, "rows": rows, "tally": {k: dict(v) for k, v in tally.items()},
              "cost": {"pictures": round(spent, 4), "text": round(sum(il.text_spent() for il in ils.values()), 4),
                       "judge": round(judge.usage.cost_usd, 4)},
              "reports": {f"{k[0]} {k[1]}": il.report.lines() for k, il in ils.items()}}
    (out / "results.json").write_text(json.dumps(result, indent=1, ensure_ascii=False))
    sheet(out, rows)
    print(json.dumps({"cost": result["cost"], "tally": result["tally"]}))
    return 0


def _file(man: dict, ref) -> str | None:
    pid = ref.get("id") if isinstance(ref, dict) else ref
    return next((r["file"] for r in man.get("pictures", []) if r.get("id") == pid), None)


def _block(writer: str, tag: str) -> str:
    m = re.search(rf"<{tag}>(.*?)</{tag}>", writer or "", re.S)
    return m.group(1) if m else ""


if __name__ == "__main__":
    raise SystemExit(main())
