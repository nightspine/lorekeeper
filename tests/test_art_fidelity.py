"""The fidelity check (fidelity-check): a scene or plate is checked against its moment by a strong model that sees pictures, twice;
a major fault both runs find goes to the same fix as the drawing faults. Scripted fake models only; no network."""

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402,F401

from lorekeeper import art, llm  # noqa: E402
from lorekeeper.web import jobs as jobs_mod  # noqa: E402

from .test_art import CH1, CH2, Image, Mem, Seeing, Text, base_doc, book, fresh, pics, run  # noqa: E402
from .test_web_art import KEY, env, run_set  # noqa: E402,F401


def fault(what="Twenty-nine boxes are given; six are drawn", kind="objects", severity="major", fix="Many closed boxes fill the chapel, in rows"):
    return {"what": what, "fix": fix, "where": "the floor", "severity": severity, "kind": kind}


class Fidel(Seeing):
    """A model with eyes that also answers the fidelity check: `runs` is a list of fault lists (call 0, call 1, ...; the last one
    repeats), or a function of the prompt and the call number."""

    def __init__(self, runs=(), fcost=0.01, **kw):
        super().__init__(**kw)
        self.runs, self.fcost, self.fid = runs, fcost, []

    def complete(self, system, prompt, schema, prefix=None, images=()):
        if system != art.FIDELITY:
            return super().complete(system, prompt, schema, prefix, images)
        if self.blind:
            raise llm.NoVision("fake-picker cannot see pictures")
        self.fid.append((prompt, [d for d, _ in images]))
        self.usage.cost_usd += self.fcost
        n = len(self.fid) - 1
        got = self.runs(prompt, n) if callable(self.runs) else (self.runs[min(n, len(self.runs) - 1)] if self.runs else [])
        return {"stock": "two figures", "faults": list(got)}


def content_fixes(im):
    return [c for c in im.calls if c["prompt"].startswith(art.FIX_HEAD_CONTENT)]


# ---- the gate

def test_a_fault_is_fixed_only_when_both_runs_find_a_major_of_its_kind():
    a, b = fault(kind="objects"), fault("Mira is missing", kind="people")
    assert art.confirmed_fidelity([a, b], [fault(kind="objects", what="other words")]) == [a]    # the first run's lines, one kind both found
    assert art.confirmed_fidelity([a], []) == [] and art.confirmed_fidelity([], [a]) == []        # one run only
    assert art.confirmed_fidelity([a], [fault(kind="people")]) == []                              # another kind
    assert art.confirmed_fidelity([fault(severity="minor")], [fault(severity="minor")]) == []     # a minor never fixes
    assert art.confirmed_fidelity([a], [fault(severity="minor")]) == []                           # a minor in the second run confirms nothing
    many = [fault(f"w{i}") for i in range(5)]
    assert len(art.confirmed_fidelity(many, many)) == art.FIDELITY_MAX_FIXED == 3


def test_the_check_keeps_only_fidelity_kinds_and_cuts_them():
    eye = Fidel(runs=[[fault(), {"what": "hand drawn wrong", "where": "x", "severity": "major", "kind": "drawing"}, fault(severity="odd")]])
    c = art.check_fidelity(eye, b"png", "image/png", "moment", "passage", "prompt", {"A": "Mira"})
    assert [f["kind"] for f in c.faults] == ["objects", "objects"] and c.checked and c.cost == pytest.approx(0.01)
    assert c.faults[1]["severity"] == "major"          # an unknown severity is a major only by code's rule (never a minor)
    assert "figure A is Mira" in eye.fid[0][0] and eye.fid[0][1] == [b"png"]       # one picture: no references


# ---- the material

def test_the_material_holds_nothing_past_the_anchor():
    il, _ = fresh()
    for kind, target in (("event", "e4"), ("plate", "One")):
        job = il.job(kind, target)
        pr = il.make_prompt(job)
        mat = il.fidelity_material(job, pr)
        b = il.books[0]
        text_ = mat["moment"] + " " + mat["passage"]
        later = [b.text[s] for s in b.text if s > b.seq_of[job.anchor]]
        assert later and not any(t in text_ for t in later)
        assert "Gabriel" not in text_ if kind == "plate" and target == "One" else True
    # a recap that comes after the anchor is not "the chapter so far"
    job = il.job("event", "e4")
    assert "two" not in il.fidelity_material(job, il.make_prompt(job))["moment"].lower()
    assert il.fidelity_material(il.job("portrait", "mira"), art.Prompt("t", "t", "a1", "portrait")) is None   # scenes and plates only


def test_the_material_names_the_labelled_figures_for_the_check_only():
    il, _ = fresh()
    job = il.job("event", "e2")
    pr = il.make_prompt(job)
    mat = il.fidelity_material(job, pr)
    assert set(mat["names"].values()) <= {"Oren", "Mira"} and mat["names"]
    assert not any(n in pr.text for n in mat["names"].values())     # the image model never sees them


# ---- in the automatic path

def test_a_confirmed_major_is_fixed_once_with_the_content_head_and_recorded():
    eye = Fidel(runs=[[fault(), fault("a lamp is dim", kind="setting", severity="minor")]])
    il, rep, sink, t, im = run(cheap_text=eye, fidelity=True, portraits=False)
    assert rep.drawn == 2 and rep.fixed == 2 and len(content_fixes(im)) == 2 and len(eye.fid) == 4    # two runs per picture
    for p in pics(sink):
        assert [f["kind"] for f in p["check"]["faults"]] == ["objects", "setting"] and p["check"]["fixed"] is True
        assert p["check"]["fidelity"] == {"runs": 2, "cost": 0.02}
        fix = next(c for c in content_fixes(im) if c["prompt"].count("\n- ") == 1)         # the minor is never sent
        assert "- the floor: Many closed boxes fill the chapel, in rows." in fix["prompt"]   # the state wanted, not the problem
        assert "a lamp is dim" not in fix["prompt"] and fix["prompt"].endswith(art.NO_TEXT)
        assert p["fixes"][0]["faults"][0]["kind"] == "objects"
    assert rep.text_costs["choosing calls"] > 0


def test_a_fault_one_run_found_is_recorded_as_nothing_and_never_fixed():
    eye = Fidel(runs=lambda prompt, n: [fault()] if n % 2 == 0 else [])      # the first run of each picture only
    il, rep, sink, t, im = run(cheap_text=eye, fidelity=True, portraits=False)
    assert rep.fixed == 0 and not content_fixes(im) and len(im.calls) == 2
    assert rep.checks["not fixed: fidelity fault found by one run only"] == 2
    assert all("check" not in p for p in pics(sink)) and all(p["cost"] == pytest.approx(0.07) for p in pics(sink))    # both calls' cost is on the record
    eye = Fidel(runs=lambda prompt, n: [fault(kind="people" if n % 2 == 0 else "objects")])     # another kind in the second run
    il, rep, sink, t, im = run(cheap_text=eye, fidelity=True, portraits=False)
    assert rep.fixed == 0 and not content_fixes(im)


def test_drawing_and_fidelity_majors_go_to_one_fix_call():
    class Both(Fidel):
        pass
    eye = Both(faults=[{"what": "the head is far too small", "where": "the woman", "severity": "major", "kind": "drawing"}],
               runs=[[fault()]])
    il, rep, sink, t, im = run(cheap_text=eye, check=True, fidelity=True, portraits=False)
    fixes = [c for c in im.calls if c["references"]]
    assert rep.fixed == 2 and len(fixes) == 2 and len(im.calls) == 4         # one fix each, not two
    assert fixes[0]["prompt"].startswith(art.FIX_HEAD_CONTENT) and fixes[0]["prompt"].count("\n- ") == 2
    assert [f["kind"] for f in pics(sink)[0]["check"]["faults"]] == ["drawing", "objects"]


def test_off_by_default_no_fidelity_call():
    eye = Fidel(runs=[[fault()]])
    il, rep, sink, t, im = run(cheap_text=eye, portraits=False)
    assert not eye.fid and rep.fixed == 0 and all("check" not in p for p in pics(sink))


def test_a_portrait_is_never_checked_for_fidelity():
    eye = Fidel(runs=[[fault()]])
    il, rep, sink, t, im = run(cheap_text=eye, fidelity=True, level="none", portraits="all")
    assert pics(sink, "portrait") and not eye.fid


def test_a_blind_fidelity_model_stops_the_check_for_the_run():
    eye = Fidel(runs=[[fault()]], blind=True)
    il, rep, sink, t, im = run(cheap_text=eye, fidelity=True, portraits=False)
    assert rep.drawn == 2 and not content_fixes(im) and il.no_vision


# ---- the estimate and the cap

def test_the_cap_holds_two_fidelity_checks_and_the_budget_counts_them(monkeypatch):
    monkeypatch.setattr(art, "CHECK_FALLBACK", 0.002)
    monkeypatch.setattr(llm, "image_price", lambda *a, **k: 0.05)
    bk = book(("One", CH1), ("Two", CH2))

    def mk(**kw):
        return art.Illustrator([art.Book(base_doc(bk), bk, Mem())], Text(), Image(), "ink", portraits=False, cap=0.30,
                               log=lambda *_: None, pause=0, cheap_text=Seeing(), **kw)
    il = mk(fidelity=True)
    assert il._check_estimate() == pytest.approx(0.004)                       # two calls at the fallback price
    assert mk(check=True, fidelity=True)._check_estimate() == pytest.approx(0.006)
    assert mk()._check_estimate() == 0.0
    assert mk()._budget() == 6
    assert il._budget() == int(0.30 / (0.05 * (1 + art.FIDELITY_FIX_RATE) + 0.004 + art.FIDELITY_FIX_RATE * il._verify_estimate()))


# ---- the config

def test_the_job_config_carries_fidelity_off_by_default():
    assert jobs_mod.art_config({"style": "ink", "cap": 10})["fidelity"] is False
    got = jobs_mod.art_config({"style": "ink", "cap": 10, "fidelity": True})
    assert got["fidelity"] is True and jobs_mod.art_config(got) == got
    with pytest.raises(ValueError):
        jobs_mod.art_config({"style": "ink", "cap": 10, "fidelity": 1})


# ---- in the web app

@pytest.fixture
def fid(env, monkeypatch):
    """The strong model that sees pictures, for the fidelity check; `fid.chosen` has each (choice, tier) asked for."""
    e = Fidel(runs=[[fault()]])
    e.name, e.provider = "claude-sonnet-5-5", "claude"
    seen = []

    def vision_model(self, choice=None, tier="cheap"):
        seen.append((choice, tier))
        return e
    monkeypatch.setattr(jobs_mod.JobManager, "vision_model", vision_model)
    e.chosen = seen
    return e


def test_the_sheets_draw_checks_against_the_passage_only_when_asked(env, fid):
    env.key()
    body = {"kind": "event", "target": "e5", "style": "ink", "prompt": "A woman waits at a mill gate at dusk."}
    plain = env.c.post(f"/api/library/{KEY}/art/draw", json=body).json()
    assert "check" not in plain and not fid.fid                       # off unless asked
    r = env.c.post(f"/api/library/{KEY}/art/draw", json={**body, "target": "e6", "fidelity": True})
    assert r.status_code == 200, r.text
    rec = r.json()
    assert len(fid.fid) == 2 and fid.chosen[-1] == (None, "strong")   # two runs, on the strong tier
    assert rec["check"]["fixed"] is True and rec["check"]["faults"][0]["kind"] == "objects"
    assert rec["prompt"] == body["prompt"]
    r = env.c.post(f"/api/library/{KEY}/art/draw", json={**body, "fidelity": "yes"})
    assert r.status_code == 422 and r.json()["code"] == "bad-config"


def test_the_estimate_adds_the_fidelity_check_when_asked(env, fid):
    env.key()
    q = {"key": KEY, "style": "ink", "level": "main"}
    plain = env.c.get("/api/art/estimate", params=q).json()
    assert "fidelity" not in plain
    got = env.c.get("/api/art/estimate", params={**q, "fidelity": "true"}).json()
    one = art.check_price("claude", "claude-sonnet-5-5", art.FIDELITY_TOKENS)
    scene = llm.image_price("gemini", got["model"], "standard", "landscape")
    extra = plain["plates"] * (2 * one + art.FIDELITY_FIX_RATE * got["fidelity"]["verify"]) + art.FIDELITY_FIX_RATE * plain["plates"] * scene
    assert got["fidelity"]["each"] == pytest.approx(one) and got["fidelity"]["fixRate"] == art.FIDELITY_FIX_RATE
    assert got["price"] == pytest.approx(plain["price"] + extra, abs=1e-3) and got["pictures"] == plain["pictures"]


def test_a_run_with_fidelity_checks_every_scene(env, fid):
    env.key()
    done = run_set(env, portraits=False, fidelity=True)
    assert done["status"] == "done", done["error"]
    rep = done["report"]["art"]
    assert rep["fixed"] == rep["drawn"] > 0 and len(fid.fid) == 2 * rep["drawn"]
    off = run_set(env, portraits=False)
    assert off["status"] == "done"
