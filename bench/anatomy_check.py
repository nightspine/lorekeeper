"""How often does the drawing-fault check flag a picture, how often is a fix by edit put right, and how often does the
verification of a fix call it unchanged or partial?

    set -a; . ~/projects/lorekeeper/.env; set +a
    uv run --extra claude python bench/anatomy_check.py --sets .claude/work/anatomy-check/bench/sets \
        --picker claude --strong claude:claude-sonnet-5-5 --old --cap 4 --out DIR
    uv run --extra claude python bench/anatomy_check.py --data ~/projects/lorekeeper/lorekeeper-data [--book KEY]... --out DIR
    # Part 2 of fix-fix-never-fixes: three arms of fix wording and verifier on the pictures --strong flags (see arms_run)
    uv run --extra claude python bench/anatomy_check.py --arms --sets .claude/work/anatomy-check/bench/sets \
        --more .claude/work/style-reference-image/bench/sets --reps 2 --cap 5 --out DIR [--dry]
    # no pictures yet: draw some first, into DIR only (INDEX:EPUB, N scenes each)
    uv run --extra claude python bench/anatomy_check.py --draw examples/dracula/dracula.json:corpus/pg345/pg345.epub \
        --per-book 10 --image gemini --quality draft --out DIR

The pictures are read from `--sets` (every `art.json` under that folder: an earlier bench's sets), else from the data dir's
art sets (`art/<textHash>/<style>/art.json`; `--book` keeps the sets of those library keys' editions), else drawn into
DIR/sets by the pipeline (Claude's cheap model writes, `--image` draws, no portraits). Every input is copied to DIR/img;
nothing is ever written into the data dir or `--sets`. Each picture is checked by `--picker` (what a run's automatic check
uses) and `--strong` (the lightbox's default checker) with `art.ANATOMY`, and with `--old` also with the check prompt of
0.27.0 (`OLD_ANATOMY`, frozen here) for comparison. The pictures `--strong` flags are fixed by edit on the image model and
quality they were drawn with, with every fault it found (what the lightbox sends), `--clean` of the ones it calls clean
with a general note; with `--redraw` also by a redraw with the faults to avoid. Each edit is verified (`art.verify_fix`) by
both checkers, checked again by `--strong`, and scored by the picker on how much of the original it keeps (0 to 10). DIR
gets `index.html`, a contact sheet, and `summary.json`.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import shutil
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from lorekeeper import art, epub, llm

KEEP = """You compare two pictures. Picture 1 is an original; picture 2 is meant to be the same picture with a few drawing faults corrected.
Score how much of picture 1 picture 2 keeps: the composition and framing, the faces, the clothing, the colours, the light and the drawing style. 10 is the same picture with only small corrections; 5 keeps the scene and figures but redraws them; 0 is a different picture.
Return "score" (0 to 10) and "changed": one short phrase on what changed most."""
KEEP_SCHEMA = {"type": "object", "required": ["score", "changed"],
               "properties": {"score": {"type": "integer"}, "changed": {"type": "string"}}}
CLEAN_NOTE = "look at every figure's hands, arms and head, and correct any that are drawn wrong"

# the check prompt of 0.27.0, frozen here so a bench can compare the two
OLD_ANATOMY = """You check a picture an image model drew for a reader's illustrated companion to a novel, for gross drawing faults only: the ones a reader would notice at a glance.

Report only these:
- an extra or a missing hand, arm, leg or head;
- a limb attached to the wrong body or in the wrong place;
- bodies fused or merged into one another;
- a head or a body far out of proportion to the rest of the figure (a head far too small for the body, an arm far too long);
- a hand with clearly wrong fingers (too many, too few, melted together);
- one person the prompt describes drawn twice.

Never report style, taste, mood, composition or colour, a detail the prompt asks for that is merely small, how well anyone resembles anyone, or text and lettering. These are not faults either: a pose or a long reach, foreshortening, a limb or hand hidden behind something or cut off by the frame, a hand that is small or rough because the drawing style is loose, a crowd or a team of animals whose legs overlap but can be counted. The prompt the picture was drawn from comes with it: what the prompt asks for is never a fault (a figure the prompt says has lost an arm is drawn without it).
Report a fault only when you can point to it and are sure of it; when unsure, it is not a fault. Most pictures have none.

For each fault, "what" is a short phrase saying what is wrong, written so it can be handed to the image model as something to correct ("the head is far too small for the body and robe", "the left hand has six fingers"), and "where" names the figure by how it looks or by its label from the prompt ("figure B, the robed man on the right"), never by a name. At most 5 faults, the most visible first. A picture with none of these faults gets an empty list.
Return "faults"."""
OLD_ANATOMY_SCHEMA = {"type": "object", "required": ["faults"], "properties": {"faults": {"type": "array", "items": {
    "type": "object", "required": ["what", "where"],
    "properties": {"what": {"type": "string"}, "where": {"type": "string"}}}}}}
OLD_ANATOMY_PROMPT = """The picture above was drawn from this prompt (context only: what it asks for is not a fault):
<prompt>{prompt}</prompt>

List its gross drawing faults, if any."""


def text_model(spec: str, tier: str = "cheap"):
    provider, _, model = spec.partition(":")
    model = model or llm.PROVIDERS[provider][tier]
    return llm.make(provider, model, llm.env_key(provider))


class Spend:
    def __init__(self, cap: float, models: list):
        self.cap, self.models, self.images, self.held = cap, models, 0.0, 0.0

    def text(self) -> float:
        return sum(m.usage.cost_usd for m in self.models) + self.calls

    calls = 0.0     # text spent on per-call models (`Calls`)

    def total(self) -> float:
        return self.images + self.text()

    def room(self, price: float) -> bool:
        return self.total() + price <= self.cap


def library_sets(data: Path, keys: list[str]) -> list[Path]:
    """The art set folders of the data dir, only those of the given library keys' editions when any are named."""
    root = data / "art"
    sets = sorted(p.parent for p in root.glob("*/*/art.json")) if root.is_dir() else []
    if not keys:
        return sets
    hashes = set()
    for k in keys:
        f = data / "indexes" / f"{k}.lore.json"
        doc = json.loads(f.read_text())
        hashes |= {e["textHash"].removeprefix("sha256:") for e in doc.get("editions", []) if e.get("builtFrom")}
    return [s for s in sets if s.parent.name.removeprefix("sha256:") in hashes]


def draw_sets(pairs: list[str], out: Path, per_book: int, image_spec: str, quality: str, writer, picker, spend: Spend,
              log) -> list[Path]:
    """Draw `per_book` chapter pictures of each INDEX:EPUB into out/sets, with no portraits and no check."""
    sets = []
    for pair in pairs:
        index, _, ep = pair.partition(":")
        doc = json.loads(Path(index).read_text())
        bk = epub.read(ep)
        folder = out / "sets" / Path(index).name.split(".")[0] / "ink"
        image = llm.make_image(image_spec.partition(":")[0], image_spec.partition(":")[2] or None)
        room = spend.cap - spend.total()
        il = art.Illustrator([art.Book(doc, bk, art.FileSink(folder), "main")], writer, image, "ink", portraits=False,
                             quality=quality, cap=room, max_pictures=per_book, log=log, cheap_text=picker)
        rep = il.run()
        spend.images += rep.cost
        log(f"{doc['work']['title']}: " + "; ".join(rep.lines()[:1]))
        sets.append(folder)
    return sets


def copy_in(rec: dict, folder: Path, img: Path) -> Path | None:
    src = folder / rec["file"]
    if not src.is_file():
        return None
    dst = img / f"{folder.parent.name[:10]}-{rec['file']}"
    shutil.copyfile(src, dst)
    return dst


def save(img: Path, name: str, pic) -> Path:
    p = img / f"{name}.{art._ext(pic.mime)}"
    p.write_bytes(pic.data)
    return p


def keep_score(model, a: bytes, am: str, b: bytes, bm: str) -> dict:
    try:
        out = model.complete(KEEP, "Picture 1, then picture 2, are above.", KEEP_SCHEMA, images=[(a, am), (b, bm)])
        return {"score": int(out.get("score")), "changed": str(out.get("changed") or "")[:160]}
    except Exception as e:     # noqa: BLE001 - a measurement only
        return {"score": None, "changed": f"failed: {type(e).__name__}: {str(e)[:120]}"}



def sets_under(root: Path) -> list[Path]:
    """Every art set folder under `root` (an earlier bench's DIR/sets)."""
    return sorted(p.parent for p in root.rglob("art.json"))


def old_check(model, data: bytes, mime: str, prompt: str) -> art.Check:
    """The check as 0.27.0 made it (OLD_ANATOMY, no stock-taking, no severity), for comparison only."""
    before = art._cost_of(model)
    prompt = " ".join(str(prompt or "").split())[:art.CHECK_PROMPT_CHARS]
    try:
        out = model.complete(OLD_ANATOMY, OLD_ANATOMY_PROMPT.format(prompt=prompt), OLD_ANATOMY_SCHEMA, images=[(data, mime)])
    except Exception as e:     # noqa: BLE001 - a measurement only
        return art.Check([], False, art._cost_of(model) - before, f"{type(e).__name__}: {str(e)[:160]}")
    cost = art._cost_of(model) - before
    if not isinstance(out, dict) or not isinstance(out.get("faults"), list):
        return art.Check([], False, cost, "no list of faults in the reply")
    return art.Check([{k: v for k, v in f.items() if k != "severity"} for f in art.clean_faults(out["faults"], limit=5)],
                     True, cost)


def tokens(model) -> tuple[int, int]:
    return model.usage.prompt_tokens, model.usage.output_tokens


# ---- Part 2 of fix-fix-never-fixes (`--arms`): does asking for the state wanted fix more than naming what is wrong, and does
# a verifier that is fair rather than strict keep results that really are better? Three arms on the same flagged pictures:
#   a  today: fix_prompt with each fault's "what"; VERIFY_FIX as it is
#   b  target state: the check also returns "fix" (what the part looks like drawn right); fix_prompt sends it; the verifier
#      judges whether that state is reached and is given "what" as the problem the part had
#   c  b with a verifier that does not demand a perfect result (visibly closer counts as "partly", no visible gain is "no")
# Nothing here changes art.py: the extra prompt text, schema and verifiers live in this file until an arm is chosen.
FIX_LINE = ('For each fault, "fix" is what that part looks like when it is drawn right: the state the image model should draw '
            'instead, in plain positive words, at most about 150 characters, by how the figure looks or its label, never by a '
            'name ("the falling youth\'s head sits naturally on his shoulders", "the man\'s left hand has five fingers and '
            'grips the collar", "the picture is an ink drawing", "the wall behind the man is bare"). It says what is there, '
            'not what is wrong or what to avoid; for writing in the picture, the bare surface it was painted over.')
ANATOMY_FIX = art.ANATOMY.replace('Return "figures", then "faults".', FIX_LINE + '\nReturn "figures", then "faults".')
ANATOMY_FIX_SCHEMA = json.loads(json.dumps(art.ANATOMY_SCHEMA))
_fault_item = ANATOMY_FIX_SCHEMA["properties"]["faults"]["items"]
_fault_item["required"] = ["what", "fix", "where", "severity", "kind"]
_fault_item["properties"]["fix"] = {"type": "string"}

VERIFY_TARGET = """You check whether an image model fixed a picture. Picture 1 is the original; picture 2 is the same picture after the image model was asked to redraw the parts listed with it into the state wanted, and to leave everything else as it was.

Compare the two pictures closely. {strictness}
- Each listed item gives, by its number "n", the state wanted and, in brackets, the problem the original had. Say whether picture 2 shows the state wanted: {scale}
- An item worded "The change asked for: ..." is the person's own request: judge it like the others.
- "changed": true only when picture 2 visibly differs from picture 1 where the items are. A picture that is the same, or differs only in noise, sharpness or colour, has not changed.
- A state about writing is reached when picture 2 shows no such writing any more ("no" when it is still there). A state about the picture's style is reached when picture 2 now looks like the style named, "partly" when it is closer but still not.
- "new": the drawing faults picture 2 has that picture 1 did not (an extra or missing limb, a melted face, an object through a hand, a broken object, bodies merged, letters or words drawn), each as a short "what" (at most about 150 characters) and "where" by how the figure looks, never by a name, and its "severity" ("major" seen at a glance, "minor" on a second look). At most 3; none is an empty list.
Taste, composition and likeness are not faults, and style is one only where a listed item names it. Return "results", "changed" and "new"."""
VERIFY_B = VERIFY_TARGET.format(
    strictness="Be strict: image models often send a picture back with nothing corrected, or with the fault moved, or only half put right.",
    scale='"yes" when the part is now drawn that way, "partly" when it is better but still visibly not that, "no" when it is as wrong as before or wrong in a new way.')
VERIFY_C = VERIFY_TARGET.format(
    strictness="Judge fairly, not harshly: an image model seldom redraws a part perfectly, so a part that is visibly closer to the state wanted than it was counts, and one imperfection left is no reason to say no. But look at the part itself: a picture sent back with the part as wrong as before, moved, or wrong in a new way has not been fixed.",
    scale='"yes" when the part is now drawn that way, "partly" when it is visibly closer to that than it was though not quite there, "no" when there is no visible improvement at that part (the same, moved, or worse).')


def verify_with(model, system: str, before, after, lines: list[str], note: str = "") -> art.Verdict:
    """art.verify_fix with another system text and item lines already worded (one per fault, then the note)."""
    items = len(lines) + (1 if note else 0)
    if before[0] == after[0]:
        return art.Verdict([{"n": i, "fixed": "no"} for i in range(1, items + 1)], False, [], True, 0.0, "identical")
    asked = "The items it was asked to put right:\n" + "\n".join(f"{i}. {l}" for i, l in enumerate(lines, 1))
    if note:
        asked += f"\n{items}. The change asked for: {note}"
    c0 = art._cost_of(model)
    try:
        out = art._seeing_call(model, system, art.VERIFY_FIX_PROMPT.format(asked=asked), art.VERIFY_FIX_SCHEMA, [before, after])
    except Exception as e:     # noqa: BLE001 - a measurement only
        return art.Verdict([], False, [], False, art._cost_of(model) - c0, f"{type(e).__name__}: {str(e)[:120]}")
    cost = art._cost_of(model) - c0
    if not isinstance(out, dict) or not isinstance(out.get("changed"), bool) or not isinstance(out.get("results"), list):
        return art.Verdict([], False, [], False, cost, "no verdict in the reply")
    said = {}
    for r in out["results"]:
        if isinstance(r, dict) and isinstance(r.get("n"), int) and r.get("fixed") in art.FIXED and 1 <= r["n"] <= items:
            said.setdefault(r["n"], r["fixed"])
    return art.Verdict([{"n": i, "fixed": said.get(i, "no")} for i in range(1, items + 1)], out["changed"],
                       art.clean_faults(out.get("new"), limit=art.MAX_NEW_FAULTS), True, cost)


def target_lines(faults: list[dict]) -> list[str]:
    return [(f"{f['where']}: " if f["where"] else "") + f"{f['fix']} (the problem it had: {f['what']})" for f in faults]


def check_fix(model, data: bytes, mime: str, prompt: str, style: str = "") -> dict:
    """The strong check with ANATOMY_FIX: faults carrying "fix" as well as "what" (the bench's own, art.clean_faults drops it)."""
    c0 = art._cost_of(model)
    prompt = " ".join(str(prompt or "").split())[:art.CHECK_PROMPT_CHARS]
    try:
        out = art._seeing_call(model, ANATOMY_FIX, art.ANATOMY_PROMPT.format(prompt=prompt, style=""), ANATOMY_FIX_SCHEMA,
                               [(data, mime)])
    except Exception as e:     # noqa: BLE001
        return {"checked": False, "why": f"{type(e).__name__}: {str(e)[:120]}", "faults": []}
    raw = out.get("faults") if isinstance(out, dict) else None
    if not isinstance(raw, list):
        return {"checked": False, "why": "no list", "faults": []}
    faults = []
    for f in raw[:art.MAX_FAULTS]:
        if isinstance(f, dict):
            c = (art.clean_faults([f]) or [None])[0]
            if c and c["kind"] != "style":
                c["fix"] = art._cut_words(f.get("fix"), art.FAULT_CHARS)
                if c["fix"]:
                    faults.append(c)
    return {"checked": True, "why": "", "faults": faults}


ARMS = {"a": ("today: what is wrong; strict verifier", None), "b": ("target state; strict verifier", VERIFY_B),
        "c": ("target state; fair verifier", VERIFY_C)}


def arms_run(a) -> int:
    out, img = a.out, a.out / "img"
    img.mkdir(parents=True, exist_ok=True)
    lock, lines = threading.Lock(), []
    tot = {"images": 0.0, "text": 0.0, "held": 0.0}

    def log(m):
        lines.append(str(m))
        print(m, flush=True)

    specs = {"picker": (a.picker, "cheap"), "strong": (a.strong, "strong")}

    def fresh(who):
        return text_model(*specs[who])

    def done(m) -> float:
        with lock:
            tot["text"] += m.usage.cost_usd
        return m.usage.cost_usd

    def room(price) -> bool:
        with lock:
            return tot["images"] + tot["text"] + tot["held"] + price <= a.cap

    recs = []
    for root in [a.sets] + ([a.more] if a.more else []):
        for s in sets_under(root):
            man = json.loads((s / "art.json").read_text())
            for r in man.get("pictures", []):
                if r.get("provider") == "gemini" and r.get("prompt") and r.get("kind") in ("plate", "event", "portrait", "place", "thing"):
                    recs.append((s, r, root == a.sets))
    recs = [x for x in recs if x[2]][:a.limit] + [x for x in recs if not x[2]]
    prim = [x for x in recs if x[2]]
    est_check = 0.0125
    img_price = 0.0336
    per_edit = img_price + 0.0099 + 0.012 + 0.0015 + 0.0066
    flagged_guess = a.want
    est = len(prim) * est_check + flagged_guess * (0.012 + a.reps * 3 * per_edit)
    log(f"{len(prim)} primary pictures (+{len(recs) - len(prim)} spare); estimate for {flagged_guess} flagged x {a.reps} reps x 3 arms: ${est:.2f} (cap ${a.cap})")
    if a.dry:
        return 0

    def check_one(sr):
        s, r, _ = sr
        p = copy_in(r, s, img)
        if p is None:
            return None
        data, mime = p.read_bytes(), r.get("mime") or "image/png"
        if not room(est_check):
            return None
        m = fresh("strong")
        c = check_fix(m, data, mime, r["prompt"])
        done(m)
        log(f"  {r['id']} {r['kind']} {r['target'][:30]}: " + (f"{len(c['faults'])} faults" if c["checked"] else "not checked " + c["why"])
            + "".join(f"\n      [{f['severity']}/{f['kind']}] {f['what']}  ->  {f['fix']}" for f in c["faults"]))
        return {"id": r["id"], "set": str(s), "kind": r["kind"], "target": r["target"], "model": r.get("model"),
                "quality": r.get("quality"), "shape": r.get("shape"), "prompt": r["prompt"], "file": p.name, "mime": mime,
                "check": c, "fixes": {}}

    with ThreadPoolExecutor(3) as pool:
        rows = [x for x in pool.map(check_one, prim) if x]
    flagged = [x for x in rows if x["check"]["faults"]]
    spare = [x for x in recs if not x[2]]
    if len(flagged) < a.want and spare:
        log(f"only {len(flagged)} flagged; checking spare pictures")
        for sr in spare:
            if len(flagged) >= a.want:
                break
            x = check_one(sr)
            if x:
                rows.append(x)
                if x["check"]["faults"]:
                    flagged.append(x)
    flagged = flagged[:a.max_flagged]
    log(f"{len(flagged)} flagged of {len(rows)}; ${tot['text']:.3f} so far")

    def baseline(x):
        m = fresh("strong")
        c = art.check_picture(m, (img / x["file"]).read_bytes(), x["mime"], x["prompt"])
        done(m)
        x["baseline"] = len(c.faults) if c.checked else None

    with ThreadPoolExecutor(3) as pool:
        list(pool.map(baseline, flagged))
    picker = fresh("picker")

    jobs = [(x, arm, rep) for x in flagged for rep in range(1, a.reps + 1) for arm in ARMS]

    def edit_one(job):
        x, arm, rep = job
        s = Path(x["set"])
        rec = next(r for r in json.loads((s / "art.json").read_text())["pictures"] if r["id"] == x["id"])
        prov = rec["provider"]
        image = llm.make_image(prov, rec.get("model") if llm.image_model(prov, rec.get("model") or "") else None)
        quality = llm.nearest_quality(prov, image.name, rec.get("quality") or "draft")
        shape = rec.get("shape") or art.SHAPE_OF[rec["kind"]]
        price = llm.image_price(prov, image.name, quality, shape) or img_price
        orig = (img / x["file"]).read_bytes()
        mime = x["mime"]
        faults = x["check"]["faults"]
        sent = [dict(f, what=f["fix"]) for f in faults] if arm != "a" else faults
        prompt = art.fix_prompt(sent)
        if not room(price + 0.04 + 0.0):
            x["fixes"][f"{arm}{rep}"] = {"skipped": "cap"}
            return
        with lock:
            tot["held"] += price
        try:
            pic = image.draw(prompt, shape=shape, quality=quality, references=[(orig, mime)])
        except Exception as e:     # noqa: BLE001
            with lock:
                tot["held"] -= price
                tot["images"] += price
            x["fixes"][f"{arm}{rep}"] = {"error": f"{type(e).__name__}: {str(e)[:160]}"}
            return
        with lock:
            tot["held"] -= price
            tot["images"] += pic.cost or price
        f = save(img, f"{x['id']}-{arm}{rep}-" + hashlib.sha256(pic.data).hexdigest()[:6], pic)
        d = {"file": f.name, "prompt": prompt, "identical": pic.data == orig, "verify": {}}
        after = (pic.data, pic.mime or "image/png")
        m = fresh("strong")
        if arm == "a":
            v = art.verify_fix(m, (orig, mime), after, faults)
        else:
            v = verify_with(m, ARMS[arm][1], (orig, mime), after, target_lines(faults))
        done(m)
        d["verify"]["own"] = {"checked": v.checked, "why": v.why, "changed": v.changed, "results": v.results, "new": v.new,
                              "unchanged": v.unchanged() if v.checked else None}
        if arm != "a":      # the same result judged by today's strict verifier, so the arms share a measure
            m = fresh("strong")
            v2 = art.verify_fix(m, (orig, mime), after, faults)
            done(m)
            d["verify"]["today"] = {"checked": v2.checked, "changed": v2.changed, "results": v2.results,
                                    "unchanged": v2.unchanged() if v2.checked else None}
        else:
            d["verify"]["today"] = d["verify"]["own"]
        m = fresh("strong")
        c = art.check_picture(m, pic.data, pic.mime, x["prompt"])
        done(m)
        d["recheck"] = {"checked": c.checked, "faults": c.faults}
        k = fresh("picker")
        d["keep"] = keep_score(k, orig, mime, pic.data, pic.mime)
        done(k)
        x["fixes"][f"{arm}{rep}"] = d
        o = d["verify"]["own"]
        log(f"  {x['id']} {arm}{rep}: " + ("identical bytes; " if d["identical"] else "")
            + (f"own {[r['fixed'] for r in o['results']]} changed={o['changed']}" if o["checked"] else f"verify failed {o['why']}")
            + f"; today {[r['fixed'] for r in d['verify']['today'].get('results', [])]}; recheck {len(c.faults)} (was {x.get('baseline')}), keep {d['keep']['score']}")

    with ThreadPoolExecutor(3) as pool:
        list(pool.map(edit_one, jobs))
    done(picker)

    summary = {"pictures": len(rows), "flagged": len(flagged), "reps": a.reps, "strong": a.strong, "arms": {}}
    for arm, (label, _) in ARMS.items():
        ds = [(x, d) for x in flagged for k, d in x["fixes"].items() if k.startswith(arm) and d.get("file")]
        own = [d["verify"]["own"] for _, d in ds if d["verify"]["own"]["checked"]]
        today = [d["verify"]["today"] for _, d in ds if d["verify"]["today"]["checked"]]
        res = [r["fixed"] for v in own for r in v["results"]]
        rc = [(len(d["recheck"]["faults"]), x.get("baseline")) for x, d in ds if d["recheck"]["checked"] and x.get("baseline") is not None]
        ks = [d["keep"]["score"] for _, d in ds if isinstance(d["keep"]["score"], int)]
        summary["arms"][arm] = {
            "label": label, "edits": len(ds), "identical_bytes": sum(d["identical"] for _, d in ds), "verified": len(own),
            "kept_by_own_verifier": sum(not v["unchanged"] for v in own),
            "kept_by_today_verifier": sum(not v["unchanged"] for v in today),
            "items": {k: res.count(k) for k in art.FIXED}, "items_total": len(res),
            "recheck_faults_mean": round(statistics.mean(c for c, _ in rc), 2) if rc else None,
            "baseline_faults_mean": round(statistics.mean(b for _, b in rc), 2) if rc else None,
            "recheck_fewer": sum(c < b for c, b in rc), "recheck_same": sum(c == b for c, b in rc), "recheck_more": sum(c > b for c, b in rc),
            "keep_mean": round(statistics.mean(ks), 2) if ks else None}
    summary["spent"] = {k: round(v, 4) for k, v in tot.items() if k != "held"}
    summary["spent"]["total"] = round(tot["images"] + tot["text"], 4)
    (out / "summary-arms.json").write_text(json.dumps({"summary": summary, "rows": flagged}, indent=1))
    (out / "log-arms.txt").write_text("\n".join(lines))
    (out / "index.html").write_text(arms_sheet(summary, flagged))
    print(json.dumps(summary, indent=1))
    return 0


def arms_sheet(summary: dict, rows: list[dict]) -> str:
    e = html.escape
    body = []
    for x in rows:
        fl = "<ul>" + "".join(f"<li><b>{e(f['severity'])}/{e(f['kind'])}</b> {e(f['where'])}: {e(f['what'])}<br>"
                              f"<i>fix:</i> {e(f['fix'])}</li>" for f in x["check"]["faults"]) + "</ul>"
        cells = [f"<td class=o><img src='img/{e(x['file'])}'><p><b>original</b> {e(x['kind'])} {e(x['target'][:36])}; "
                 f"re-check on the original: {x.get('baseline')} faults</p>{fl}</td>"]
        for key in sorted(x["fixes"]):
            d = x["fixes"][key]
            if not d.get("file"):
                cells.append(f"<td><p>{e(key)}: {e(d.get('error') or d.get('skipped') or '')}</p></td>")
                continue
            o, t = d["verify"]["own"], d["verify"]["today"]
            def vs(v):
                return (", ".join(r["fixed"] for r in v["results"]) + f"; changed {v['changed']}" + ("; <b>UNCHANGED</b>" if v["unchanged"] else "; kept")
                        if v["checked"] else "failed")
            cells.append(f"<td><img src='img/{e(d['file'])}'><p><b>{e(key)}</b>{' identical bytes' if d['identical'] else ''}: keeps {d['keep']['score']}/10, "
                         f"re-check {len(d['recheck']['faults'])}</p><p>own verifier: {vs(o)}</p>"
                         + (f"<p>today's verifier: {vs(t)}</p>" if key[0] != "a" else "")
                         + ("<p>added: " + e("; ".join(f['what'] for f in o['new'])) + "</p>" if o.get("new") else "")
                         + f"<details><summary>sent</summary><small>{e(d['prompt'])}</small></details></td>")
        body.append("<tr>" + "".join(cells) + "</tr>")
    return ("<!doctype html><meta charset=utf-8><title>fix arms</title><style>body{font:12px system-ui;background:#111;color:#ddd}"
            "td{vertical-align:top;width:14%;padding:4px;border-top:1px solid #333}td.o{width:20%}img{width:100%}ul{margin:4px 0;padding-left:14px}"
            "small{color:#999}pre{font-size:11px}</style><h1>Fix arms</h1><p>a today; b target state; c target state with a fair verifier. "
            f"a1 a2 b1 b2 c1 c2 are the two edits of each arm.</p><pre>{e(json.dumps(summary, indent=1))}</pre><table>" + "".join(body) + "</table>")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--sets", type=Path, help="a folder of art sets (every art.json under it), read only")
    ap.add_argument("--data", type=Path, default=Path.home() / "projects/lorekeeper/lorekeeper-data")
    ap.add_argument("--book", action="append", default=[], help="library key (index file name without .lore.json)")
    ap.add_argument("--draw", action="append", default=[], help="INDEX:EPUB to draw scenes of when no set has pictures")
    ap.add_argument("--per-book", type=int, default=10)
    ap.add_argument("--image", default="gemini", help="PROVIDER[:MODEL] that draws with --draw")
    ap.add_argument("--quality", default="draft")
    ap.add_argument("--writer", default="claude", help="PROVIDER[:MODEL] that writes the prompts with --draw")
    ap.add_argument("--picker", default="claude", help="PROVIDER[:MODEL] of a run's automatic check (its cheap tier)")
    ap.add_argument("--strong", default="claude:claude-sonnet-5-5", help="PROVIDER[:MODEL] of the lightbox's check")
    ap.add_argument("--old", action="store_true", help="also check with the 0.27.0 prompt")
    ap.add_argument("--redraw", action="store_true", help="also fix by a redraw with the faults to avoid")
    ap.add_argument("--limit", type=int, default=40)
    ap.add_argument("--clean", type=int, default=0)
    ap.add_argument("--no-fix", action="store_true", help="check only")
    ap.add_argument("--cap", type=float, default=4.0)
    ap.add_argument("--arms", action="store_true", help="the three fix arms of fix-fix-never-fixes Part 2 (see arms_run)")
    ap.add_argument("--more", type=Path, help="with --arms: a folder of spare art sets, used when too few pictures flag")
    ap.add_argument("--reps", type=int, default=2, help="with --arms: edits per picture per arm")
    ap.add_argument("--want", type=int, default=8, help="with --arms: flagged pictures wanted")
    ap.add_argument("--max-flagged", type=int, default=10, help="with --arms: most flagged pictures fixed")
    ap.add_argument("--dry", action="store_true", help="with --arms: price it and stop")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    if a.arms:
        return arms_run(a)

    out, img = a.out, a.out / "img"
    img.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []

    def log(m):
        lines.append(str(m))
        print(m, flush=True)

    picker = text_model(a.picker)
    strong = text_model(a.strong, "strong")
    checkers = {"picker": picker, "strong": strong}
    specs = {"picker": (a.picker, "cheap"), "strong": (a.strong, "strong")}
    lock = threading.Lock()

    def fresh(who: str):
        """A model of its own for one call, so its usage is that call's tokens and cost (the bench runs calls in threads)."""
        return text_model(*specs[who])

    def spent(m) -> dict:
        with lock:
            spend.calls += m.usage.cost_usd
        return {"cost": m.usage.cost_usd, "tokens": [m.usage.prompt_tokens, m.usage.output_tokens]}
    writer = text_model(a.writer)
    spend = Spend(a.cap, [picker, strong, writer])
    if a.sets:
        sets, source = sets_under(a.sets), "sets"
    else:
        sets, source = (library_sets(a.data, a.book) if a.data.is_dir() else []), "library"
    sets = [s for s in sets if json.loads((s / "art.json").read_text()).get("pictures")]
    if not sets:
        if not a.draw:
            print("no pictures in the art sets: give --sets DIR or --draw INDEX:EPUB", file=sys.stderr)
            return 2
        sets, source = draw_sets(a.draw, out, a.per_book, a.image, a.quality, writer, picker, spend, log), "drawn"
    recs = []
    for s in sets:
        man = json.loads((s / "art.json").read_text())
        for r in man.get("pictures", []):
            if r.get("kind") in ("plate", "event", "portrait", "place", "thing") and r.get("prompt"):
                recs.append((s, r))
    recs = recs[:a.limit]
    log(f"{len(recs)} pictures from {len(sets)} sets ({source})")

    rows = []

    def check_one(sr) -> dict | None:
        s, r = sr
        p = copy_in(r, s, img)
        if p is None:
            return None
        data, mime = p.read_bytes(), r.get("mime") or "image/png"
        row = {"id": r["id"], "set": str(s), "kind": r["kind"], "target": r["target"], "provider": r.get("provider"),
               "model": r.get("model"), "quality": r.get("quality"), "shape": r.get("shape"), "prompt": r["prompt"],
               "file": p.name, "checks": {}}
        for who in checkers:
            for way in ("new", "old") if a.old else ("new",):
                with lock:
                    if not spend.room(0.03):
                        row["checks"][f"{who}/{way}"] = {"checked": False, "why": "cap", "faults": []}
                        continue
                m = fresh(who)
                c = (art.check_picture if way == "new" else old_check)(m, data, mime, r["prompt"])
                row["checks"][f"{who}/{way}"] = {"checked": c.checked, "why": c.why, "faults": c.faults, **spent(m)}
        got = row["checks"].get("strong/new", {})
        log(f"  {r['id']} {r['kind']} {r['target'][:30]}: " + "; ".join(
            f"{k} {len(v['faults'])}" + ("" if v["checked"] else " (not checked)") for k, v in row["checks"].items())
            + (": " + "; ".join(f"[{f['severity']}] {f['what']}" for f in got.get("faults", [])) if got.get("faults") else ""))
        return row

    with ThreadPoolExecutor(4) as pool:
        rows = [x for x in pool.map(check_one, recs) if x]

    def strong_faults(x):
        return x["checks"].get("strong/new", {}).get("faults") or []

    flagged = [x for x in rows if strong_faults(x)]
    clean = [x for x in rows if x["checks"].get("strong/new", {}).get("checked") and not strong_faults(x)][:a.clean]

    def fix_one(x: dict) -> None:
        s = Path(x["set"])
        man = json.loads((s / "art.json").read_text())
        rec = next(r for r in man["pictures"] if r["id"] == x["id"])
        prov = rec.get("provider") if rec.get("provider") in llm.IMAGE_PROVIDERS else a.image.partition(":")[0]
        image = llm.make_image(prov, rec.get("model") if llm.image_model(prov, rec.get("model") or "") else None)
        quality = llm.nearest_quality(prov, image.name, rec.get("quality") or a.quality)
        shape = rec.get("shape") or art.SHAPE_OF[rec["kind"]]
        price = llm.image_price(prov, image.name, quality, shape) or 0.05
        orig = (img / x["file"]).read_bytes()
        mime = rec.get("mime") or "image/png"
        faults = strong_faults(x)
        note = "" if faults else CLEAN_NOTE
        refs = [(fb, r2.get("mime") or "image/png") for ref in rec.get("references") or [] if isinstance(ref, str)
                for r2 in man["pictures"] if r2["id"] == ref and (fb := (s / r2["file"]).read_bytes() if (s / r2["file"]).is_file() else None)]
        avoid = "; ".join(f"{f['where']}: {f['what']}" if f["where"] else f["what"] for f in faults) or "badly drawn hands, arms or heads"
        ways = {"edit": (art.fix_prompt(faults, note), [(orig, mime)])}
        if a.redraw:
            ways["redraw"] = (f"{rec['prompt']} Avoid: {avoid}.", refs[:4])
        x["fixes"] = {}
        for way, (prompt, refs_) in ways.items():
            with lock:
                if not spend.room(price + 0.08 + spend.held):
                    log(f"  cap reached before the {way} of {x['id']}")
                    x["fixes"][way] = {"skipped": "cap"}
                    continue
                spend.held += price
            t = time.time()
            try:
                pic = image.draw(prompt, shape=shape, quality=quality, references=refs_)
            except Exception as e:     # noqa: BLE001 - recorded, the bench goes on
                with lock:
                    spend.held -= price
                    spend.images += price      # it may have been billed
                x["fixes"][way] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
                log(f"  {way} of {x['id']} failed: {e}")
                continue
            with lock:
                spend.held -= price
                spend.images += pic.cost or price
            name = f"{x['id']}-{way}-" + hashlib.sha256(pic.data).hexdigest()[:6]
            f = save(img, name, pic)
            d = {"file": f.name, "cost": pic.cost, "seconds": round(time.time() - t, 1), "prompt": prompt,
                 "identical": pic.data == orig, "verify": {}}
            for who in checkers:
                m = fresh(who)
                v = art.verify_fix(m, (orig, mime), (pic.data, pic.mime or "image/png"), faults, note)
                d["verify"][who] = {"checked": v.checked, "why": v.why, "changed": v.changed, "results": v.results,
                                    "new": v.new, "unchanged": v.unchanged(), **spent(m),
                                    **({"counts": v.counts()} if v.checked else {})}
            m = fresh("strong")
            re_ = art.check_picture(m, pic.data, pic.mime, rec["prompt"])
            d["recheck"] = {"checked": re_.checked, "faults": re_.faults, **spent(m)}
            d["keep"] = keep_score(picker, orig, mime, pic.data, pic.mime)
            x["fixes"][way] = d
            vs = d["verify"]["strong"]
            log(f"  {way} {x['id']}: " + ("identical bytes; " if d["identical"] else "")
                + (f"strong verdict {[r['fixed'] for r in vs['results']]} changed={vs['changed']} new={len(vs['new'])}"
                   if vs["checked"] else f"strong verify failed ({vs['why']})")
                + f"; picker verdict {[r['fixed'] for r in d['verify']['picker']['results']]}"
                + f"; recheck {len(re_.faults)} faults, keep {d['keep']['score']}")

    with ThreadPoolExecutor(3) as pool:
        list(pool.map(fix_one, [] if a.no_fix else flagged + clean))

    def stats(key: str) -> dict:
        got = [x["checks"][key] for x in rows if key in x["checks"]]
        ok = [c for c in got if c["checked"]]
        fl = [c for c in ok if c["faults"]]
        faults = [f for c in fl for f in c["faults"]]
        return {"checked": len(ok), "flagged": len(fl), "flag_rate": round(len(fl) / len(ok), 3) if ok else None,
                "with_major": sum(1 for c in fl if any(f.get("severity") == "major" for f in c["faults"])),
                "major_rate": round(sum(1 for c in fl if any(f.get("severity") == "major" for f in c["faults"])) / len(ok), 3)
                if ok else None,
                "faults": len(faults), "major": sum(f.get("severity") == "major" for f in faults),
                "minor": sum(f.get("severity") == "minor" for f in faults),
                "cost_per_check": round(statistics.mean(c["cost"] for c in ok), 5) if ok else None,
                "tokens_mean": [round(statistics.mean(c["tokens"][i] for c in ok)) for i in (0, 1)] if ok else None,
                "tokens_max": [max(c["tokens"][i] for c in ok) for i in (0, 1)] if ok else None}

    def verdicts(who: str, group: list[dict]) -> dict:
        done = [x["fixes"]["edit"] for x in group if x.get("fixes", {}).get("edit", {}).get("file")]
        vs = [d["verify"][who] for d in done]
        ok = [v for v in vs if v["checked"]]
        res = [r["fixed"] for v in ok for r in v["results"]]
        return {"fixes": len(done), "identical_bytes": sum(d["identical"] for d in done), "verified": len(ok),
                "unchanged": sum(v["unchanged"] for v in ok),
                "partial": sum(1 for v in ok if not v["unchanged"] and any(r["fixed"] != "yes" for r in v["results"])),
                "all_fixed": sum(1 for v in ok if not v["unchanged"] and all(r["fixed"] == "yes" for r in v["results"])),
                "faults": {k: res.count(k) for k in ("yes", "partly", "no")},
                "added_faults": sum(len(v["new"]) for v in ok),
                "cost_per_verify": round(statistics.mean(v["cost"] for v in ok), 5) if ok else None,
                "tokens_mean": [round(statistics.mean(v["tokens"][i] for v in ok)) for i in (0, 1)] if ok else None,
                "tokens_max": [max(v["tokens"][i] for v in ok) for i in (0, 1)] if ok else None}

    done = [x["fixes"]["edit"] for x in flagged if x.get("fixes", {}).get("edit", {}).get("file")]
    scores = [d["keep"]["score"] for d in done if isinstance(d["keep"]["score"], int)]
    summary = {
        "source": source, "sets": [str(s) for s in sets], "pictures": len(rows),
        "picker": picker.name, "strong": strong.name,
        "checks": {k: stats(k) for k in sorted({k for x in rows for k in x["checks"]})},
        "verify": {who: verdicts(who, flagged) for who in checkers},
        "agree_unchanged": sum(1 for d in done if d["verify"]["picker"]["checked"] and d["verify"]["strong"]["checked"]
                               and d["verify"]["picker"]["unchanged"] == d["verify"]["strong"]["unchanged"]),
        "recheck_clean": sum(1 for d in done if d["recheck"]["checked"] and not d["recheck"]["faults"]),
        "keep_mean": round(statistics.mean(scores), 2) if scores else None,
        "edit_cost_mean": round(statistics.mean(d["cost"] for d in done), 4) if done else None,
        "spent": {"images": round(spend.images, 4), "text": round(spend.text(), 4), "total": round(spend.total(), 4)},
    }
    (out / "summary.json").write_text(json.dumps({"summary": summary, "rows": rows}, indent=1))
    (out / "log.txt").write_text("\n".join(lines))
    (out / "index.html").write_text(sheet(summary, rows))
    print(json.dumps(summary, indent=1))
    return 0


def faults_html(faults: list[dict]) -> str:
    if not faults:
        return "<p class=ok>No drawing faults found.</p>"
    return "<ul>" + "".join(f"<li><b>{html.escape(f.get('severity', ''))}</b> {html.escape(f['what'])}<br>"
                            f"<small>{html.escape(f['where'])}</small></li>" for f in faults) + "</ul>"


def sheet(summary: dict, rows: list[dict]) -> str:
    e = html.escape
    head = (f"<h1>Drawing-fault check and fix verification</h1><p>{summary['pictures']} pictures; picker "
            f"{e(summary['picker'])}, strong {e(summary['strong'])}; spent ${summary['spent']['total']}.</p>"
            f"<pre>{e(json.dumps({k: summary[k] for k in ('checks', 'verify', 'agree_unchanged', 'recheck_clean', 'keep_mean')}, indent=1))}</pre>")
    body = []
    for x in rows:
        checks = "".join(f"<p><b>{e(k)}</b>{'' if c['checked'] else ' not checked: ' + e(c['why'])}</p>{faults_html(c['faults'])}"
                         for k, c in x["checks"].items())
        cells = [f"<td><img src='img/{e(x['file'])}'><p><b>original</b> {e(x['kind'])} {e(x['target'][:40])} "
                 f"({e(str(x['model']))}, {e(str(x['quality']))})</p>{checks}"
                 f"<details><summary>prompt</summary><small>{e(x['prompt'])}</small></details></td>"]
        for way, d in (x.get("fixes") or {}).items():
            if not d.get("file"):
                cells.append(f"<td><p>{e(way)}: {e(d.get('error') or d.get('skipped') or '')}</p></td>")
                continue
            ver = "".join(
                f"<p><b>{e(who)} verdict</b>: " + (f"{e(', '.join(r['fixed'] for r in v['results']))}; changed {v['changed']}"
                                                   + ("; <b>unchanged</b>" if v["unchanged"] else "")
                                                   if v["checked"] else "failed: " + e(v["why"])) + "</p>"
                + (f"<p>added:</p>{faults_html(v['new'])}" if v.get("new") else "")
                for who, v in d.get("verify", {}).items())
            cells.append(f"<td><img src='img/{e(d['file'])}'><p><b>{e(way)}</b>{' (identical bytes)' if d.get('identical') else ''}"
                         f", keeps {d['keep']['score']}/10: {e(d['keep']['changed'])}</p>{ver}"
                         f"<p>re-check (strong):</p>{faults_html(d['recheck']['faults'])}</td>")
        body.append("<tr>" + "".join(cells) + "</tr>")
    return ("<!doctype html><meta charset=utf-8><title>anatomy check</title><style>body{font:13px system-ui;background:#111;color:#ddd}"
            "td{vertical-align:top;width:50%;padding:6px}img{width:100%}ul{margin:4px 0;padding-left:16px}.ok{color:#7c7}"
            "small{color:#999}pre{font-size:11px}</style>" + head + "<table>" + "".join(body) + "</table>")


if __name__ == "__main__":
    sys.exit(main())
