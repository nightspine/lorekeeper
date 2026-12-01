"""A scene drawn on demand first draws the portraits its recurring figures lack (`Illustrator.missing_portraits`,
`Prompt.pending`, `draw`): the prompt is written as if they existed, nothing is drawn when it is written, `draw` draws them at
the version in force at the scene (also one that replaces an older portrait) and sends each as its figure's reference, a portrait that fails never stops the scene, the cap decides
how many fit, and a run or a person who declined draws none."""

import copy

import pytest

from lorekeeper import art, llm
from tests.test_art import CH1, CH2, Image, Mem, Text, base_doc, book, ent, event, pics, portrait, short_gap  # noqa: F401


class Priced(Image):
    """An image model with a price in the table, so the cap can tell what fits."""
    provider, name = "gemini", "gemini-nano-banana-2.1"


def doc_with_oren():
    """The base book with Oren in the scene of e6 and named by three events (so he is recurring, as Mira is)."""
    bk = book(("One", CH1), ("Two", CH2))
    d = copy.deepcopy(base_doc(bk))
    for e in d["events"]:
        if e["id"] == "e6":
            e["entities"] = ["mira", "oren", "stranger"]
    return bk, d


def make(d=None, bk=None, image=None, text_=None, **kw):
    """An Illustrator that has drawn nothing (portraits "main": the recurring cast)."""
    if d is None:
        bk, d = doc_with_oren()
    il = art.Illustrator([art.Book(d, bk, Mem(), "none")], text_ or Text(), image or Image(), "ink", log=lambda *_: None,
                         pause=0, workers=1, portraits=kw.pop("portraits", "main"), **kw)
    return il


def figures_of(pr):
    return {f["entity"]: f for f in pr.figures}


def test_the_recurring_figures_with_no_portrait_are_owed_and_the_prompt_says_they_have_one():
    il = make()
    job = il.job("event", "e6", at="a11", finished=set())
    owed = il.missing_portraits(job, set())
    assert {(j.kind, j.target, j.anchor) for j in owed} == {("portrait", "mira", "a4"), ("portrait", "oren", "a3")}
    assert all(j.finished == job.finished and j.reach == job.reach for j in owed)
    pr = il.make_prompt(job)
    assert {p["entity"] for p in pr.pending} == {"mira", "oren"}
    assert il.image.calls == [] and il.man[0]["pictures"] == []          # nothing is drawn when the prompt is written
    # the writer was told both have a portrait; the Stranger (two events) has none
    writer = il.text.scenes()[-1]
    assert writer.count('portrait="yes"') == 2 and writer.count('portrait="no"') == 1
    # the labels of the owed figures come before the one with no portrait coming
    labels = {f["entity"]: f["label"] for f in pr.figures}
    assert labels["stranger"] == "C" and "portrait" not in figures_of(pr)["mira"]
    assert il.portraits_price([]) == 0.0 and il.portraits_price(pr.pending) is None      # the fake image model has no price


def test_draw_draws_them_first_in_the_scenes_set_and_sends_each_for_its_label():
    il = make()
    job = il.job("event", "e6", at="a11", finished=set())
    pr = il.make_prompt(job)
    rec = il.draw(job, prompt=pr)
    calls = il.image.calls
    assert len(calls) == 3
    assert all(c["prompt"].startswith(art.PORTRAIT_FRAME) for c in calls[:2]) and not calls[2]["prompt"].startswith(art.PORTRAIT_FRAME)
    assert len(calls[2]["references"]) == 2
    got = {r["target"]: r for r in il.man[0]["pictures"] if r["kind"] == "portrait"}
    assert {k: v["from"] for k, v in got.items()} == {"mira": "a4", "oren": "a3"}
    assert [r["target"] for r in il.first_drawn] == [r["target"] for r in il.man[0]["pictures"][:2]]
    figs = {f["entity"]: f for f in rec["figures"]}
    assert figs["mira"]["ref"] == got["mira"]["id"] and figs["oren"]["ref"] == got["oren"]["id"]
    assert figs["stranger"]["ref"] is None
    assert rec["kind"] == "event" and len(il.man[0]["pictures"]) == 3


def test_a_figure_that_is_not_recurring_is_not_drawn_first():
    bk, d = doc_with_oren()
    il = make(d, bk)
    job = il.job("event", "e6", at="a11", finished=set())
    assert "stranger" not in {j.target for j in il.missing_portraits(job, set())}     # named by two events only
    for e in d["events"]:       # three events: now it is
        if "stranger" in e["entities"] or e["id"] == "e5":
            e["entities"] = sorted(set(e["entities"]) | {"stranger"})
    il = make(d, bk)
    assert "stranger" in {j.target for j in il.missing_portraits(il.job("event", "e6", at="a11", finished=set()), set())}


def test_a_figure_whose_first_appearance_is_past_the_scene_is_not_drawn():
    bk, d = doc_with_oren()
    # Oren's description comes after the scene: his first appearance is at a10, the scene (e6) is at a9
    for e in d["entities"]:
        if e["id"] == "oren":
            e["facets"] = [portrait("oren", "a10", "The old miller, broad, with white hair, flour on his sleeves and an apron.")]
    il = make(d, bk)
    job = il.job("event", "e6", at="a11", finished=set())
    assert [j.target for j in il.missing_portraits(job, set())] == ["mira"]
    pr = il.make_prompt(job)
    assert [p["entity"] for p in pr.pending] == ["mira"]
    il.draw(job, prompt=pr)
    assert [r["target"] for r in il.man[0]["pictures"] if r["kind"] == "portrait"] == ["mira"]


def test_a_portrait_that_already_exists_is_reused_and_nothing_is_drawn_for_it():
    il = make()
    il.draw(il.job("portrait", "mira", at="a11", finished=set()))
    n = len(il.image.calls)
    job = il.job("event", "e6", at="a11", finished=set())
    assert [j.target for j in il.missing_portraits(job, set())] == ["oren"]
    rec = il.draw(job, prompt=il.make_prompt(job))
    assert len(il.image.calls) == n + 2                    # Oren's portrait, then the scene
    assert len([r for r in il.man[0]["pictures"] if r["target"] == "mira"]) == 1 and len(rec["figures"]) == 3


def test_at_most_the_slots_the_references_leave_are_owed():
    bk = book(("One", CH1), ("Two", CH2))
    names = ["Mira", "Oren", "Gabriel", "Zephyr", "Anselm"]
    ents = [ent(n.lower(), n, frm="a0", facets=[portrait(n.lower(), "a1", f"{n} is a person with dark hair and a grey coat, who lives by the mill.")])
            for n in names]
    evs = [event(i, 2 + i, f"All of them gather at the mill, round {i}.", [n.lower() for n in names]) for i in range(1, 5)]
    d = base_doc(bk)
    d.update(entities=ents, events=evs, relations=[])
    il = make(d, bk)
    job = il.job("event", "e2", at="a11", finished=set())
    owed = il.missing_portraits(job, set())
    assert len(owed) == art.MAX_REFERENCES == 4
    # one figure already has a picture: three slots are left, and the fifth person has no reference either way
    il.draw(il.job("portrait", "mira", at="a11", finished=set()))
    assert len(il.missing_portraits(il.job("event", "e2", at="a11", finished=set()), set())) == 3


def test_a_refused_portrait_does_not_stop_the_scene_and_is_counted():
    # the scripted text for a portrait is the same for everyone: refuse the second portrait drawn (and its quieter rewrite)
    il = make(image=Image(refuse=[lambda prompt, n: prompt.startswith(art.PORTRAIT_FRAME) and n in (2, 3)]))
    job = il.job("event", "e6", at="a11", finished=set())
    pr = il.make_prompt(job)
    rec = il.draw(job, prompt=pr)
    assert rec is not None and rec["kind"] == "event"
    assert len(il.first_drawn) == 1
    figs = {f["entity"]: f["ref"] for f in rec["figures"]}
    assert sum(1 for k in ("mira", "oren") if figs[k]) == 1 and len(il.image.calls[-1]["references"]) == 1
    assert any(k.startswith("skipped: portrait before scene") for k in il.report.skipped)
    assert il.report.refused == 1


def test_with_no_room_for_the_portraits_the_scene_is_drawn_alone():
    price = llm.image_price("gemini", "gemini-nano-banana-2.1", "standard", "landscape")
    assert price
    il = make(image=Priced(), cap=price * 1.5)
    job = il.job("event", "e6", at="a11", finished=set())
    pr = il.make_prompt(job)
    assert len(pr.pending) == 2
    rec = il.draw(job, prompt=pr)
    assert rec is not None and len(il.image.calls) == 1 and il.first_drawn == []
    assert il.report.skipped["skipped: portrait before scene, no room"] == 2
    assert all(f["ref"] is None for f in rec["figures"])
    # room for one portrait and the scene: one portrait is drawn
    il = make(image=Priced(), cap=price * 2.5)
    job = il.job("event", "e6", at="a11", finished=set())
    il.draw(job, prompt=il.make_prompt(job))
    assert len(il.first_drawn) == 1 and len(il.image.calls) == 2


def test_the_picture_limit_counts_the_portraits_too():
    il = make(max_pictures=2)
    job = il.job("event", "e6", at="a11", finished=set())
    il.draw(job, prompt=il.make_prompt(job))
    assert len(il.first_drawn) == 1 and len(il.image.calls) == 2


def test_the_person_may_decline_the_portraits():
    il = make()
    job = il.job("event", "e6", at="a11", finished=set())
    pr = il.make_prompt(job, portraits_first=False)
    assert pr.pending == [] and il.text.scenes()[-1].count('portrait="yes"') == 0
    il.draw(job, prompt=pr)
    assert len(il.image.calls) == 1
    # a prompt that owes portraits, drawn with them declined: the scene alone
    il = make()
    job = il.job("event", "e6", at="a11", finished=set())
    pr = il.make_prompt(job)
    il.draw(job, prompt=pr, portraits_first=False)
    assert len(il.image.calls) == 1 and il.first_drawn == []


def test_a_run_and_a_job_with_no_position_never_draw_portraits_first():
    il = make()
    job = il.job("event", "e6")                    # no reader's position: no reach
    assert job.reach is None and il.missing_portraits(job, set()) == []
    assert il.make_prompt(job).pending == []
    # a run: its scenes carry no reach and its own planner draws the portraits
    bk, d = doc_with_oren()
    il = art.Illustrator([art.Book(d, bk, Mem(), "all")], Text(), Image(), "ink", log=lambda *_: None, pause=0, workers=1,
                         portraits="main")
    il.run()
    assert all(r["from"] for r in il.man[0]["pictures"])
    assert il.first_drawn == []
    assert il.report.skipped.get("skipped: portrait before scene, no room") is None


def test_a_portrait_is_never_owed_for_a_portrait_or_a_place():
    il = make()
    assert il.missing_portraits(il.job("portrait", "mira", at="a11", finished=set()), set()) == []
    assert il.missing_portraits(il.job("place", "mill", at="a11", finished=set()), set()) == []


def test_a_figure_the_text_no_longer_labels_is_not_drawn_first():
    il = make()
    job = il.job("event", "e6", at="a11", finished=set())
    pr = il.make_prompt(job)
    labelled = {f["label"]: f["entity"] for f in pr.figures}
    gone = next(lab for lab, e in labelled.items() if e == "oren")
    text = " ".join(pr.text.replace(f"Figure {gone} waits by the wall.", "").split())
    il.draw(job, prompt=pr, text=text)
    assert [r["target"] for r in il.first_drawn] == ["mira"]


# ---- the version in force at the scene, and recurrence counted up to the reach


def vesna_book():
    """Vesna: first told at a2, her look at a9, named by events at a2, a9, a10 and a11; Oren and Mira named as in the base book."""
    from tests.test_art import VESNA_CH1, VESNA_CH2
    bk = book(("One", VESNA_CH1), ("Two", VESNA_CH2))
    d = copy.deepcopy(base_doc(bk))
    d["entities"].append(ent("vesna", "Vesna", frm="a2", facets=[
        portrait("vesna", "a2", "A woman who writes letters to the miller from the town across the river."),
        {"id": "bk.vesna.f1", "from": "a9", "basis": "stated", "evidence": ["a9"], "text": "Is a tall old woman with white hair and a face scarred by the fire."}]))     # a lasting change: a version of its own
    d["events"] += [event(7, 2, "Mira tells Oren that a letter from the town is coming.", ["vesna", "oren"]),
                    event(8, 9, "Vesna arrives at the mill door at last.", ["vesna", "mira"]),
                    event(9, 10, "Vesna sits with Mira by the fire.", ["vesna", "mira"]),
                    event(10, 11, "Vesna and Mira speak late into the night.", ["vesna", "mira"])]
    return bk, d


def test_the_portrait_owed_is_the_version_in_force_at_the_scene():
    bk, d = vesna_book()
    il = make(d, bk)
    late = il.missing_portraits(il.job("event", "e8", at="a11", finished=set()), set())
    assert [(j.target, j.anchor) for j in late if j.target == "vesna"] == [("vesna", "a9")]       # the look told at a9
    il = make(d, bk)
    early = il.missing_portraits(il.job("event", "e7", at="a11", finished=set()), set())
    assert [(j.target, j.anchor) for j in early if j.target == "vesna"] == [("vesna", "a2")]


def test_a_portrait_older_than_the_version_in_force_is_owed_again_and_replaces_the_reference():
    bk, d = vesna_book()
    il = make(d, bk)
    old = il.draw(il.job("portrait", "vesna", at="a2", finished=set()))
    assert old["from"] == "a2"
    job = il.job("event", "e8", at="a11", finished=set())
    assert [(j.target, j.anchor) for j in il.missing_portraits(job, set()) if j.target == "vesna"] == [("vesna", "a9")]
    pr = il.make_prompt(job)
    assert any(p["entity"] == "vesna" and p["anchor"] == "a9" for p in pr.pending)
    rec = il.draw(job, prompt=pr)
    new = next(r for r in il.first_drawn if r["target"] == "vesna")
    assert new["from"] == "a9" and new["id"] != old["id"]
    assert next(f for f in rec["figures"] if f["entity"] == "vesna")["ref"] == new["id"]
    # now current: not owed again
    assert not [j for j in il.missing_portraits(il.job("event", "e8", at="a11", finished=set()), set()) if j.target == "vesna"]


def test_recurrence_is_counted_up_to_the_reach_only():
    bk, d = vesna_book()
    il = make(d, bk)
    # at a3 Vesna has one event (a2) and three more come later: not recurring yet, so not offered
    assert not [j for j in il.missing_portraits(il.job("event", "e7", at="a3", finished=set()), set()) if j.target == "vesna"]
    assert "vesna" not in il.main_cast(0, 3) and "vesna" in il.main_cast(0)
    pr = il.make_prompt(il.job("event", "e7", at="a3", finished=set()))
    assert all(p["entity"] != "vesna" for p in pr.pending)
    # read further, the same scene offers her
    il = make(d, bk)
    assert [j.target for j in il.missing_portraits(il.job("event", "e7", at="a11", finished=set()), set()) if j.target == "vesna"]


def test_a_second_draw_of_the_same_prompt_still_sends_the_portrait_it_no_longer_draws():
    il = make()
    job = il.job("event", "e6", at="a11", finished=set())
    pr = il.make_prompt(job)                       # written while nobody had a portrait: pending lists both
    il.draw(il.job("portrait", "mira", at="a11", finished=set()))         # filed since (by the entry, or an earlier draw)
    n = len(il.image.calls)
    rec = il.draw(job, prompt=pr)
    assert len(il.image.calls) == n + 2            # only Oren's portrait and the scene
    figs = {f["entity"]: f for f in rec["figures"]}
    mira = next(r for r in il.man[0]["pictures"] if r["target"] == "mira")
    assert figs["mira"]["ref"] == mira["id"] and figs["oren"]["ref"]
    assert len(il.image.calls[-1]["references"]) == 2
    # the same cached prompt drawn a second time: nothing is drawn first again, and the portraits are still sent
    n = len(il.image.calls)
    rec2 = il.draw(job, prompt=pr)
    assert len(il.image.calls) in (n, n + 1) and rec2 is not None
    assert len([r for r in il.man[0]["pictures"] if r["kind"] == "portrait"]) == 2
    job2 = il.job("event", "e6", at="a11", finished=set())
    pr2 = il.make_prompt(job2)
    pr2.pending = pr.pending
    n = len(il.image.calls)
    il._portraits_first(job2, pr2)
    assert len(il.image.calls) == n and len(pr2.references) == 2


def stale_book(n=5):
    """n people, each first told at a2 and with a new look at a9, all named by events at a9, a10 and a11 (and a2)."""
    from tests.test_art import VESNA_CH1, VESNA_CH2
    bk = book(("One", VESNA_CH1), ("Two", VESNA_CH2))
    d = copy.deepcopy(base_doc(bk))
    names = ["Vesna", "Oren2", "Gabriel", "Zephyr", "Anselm", "Ilse"][:n]
    ids = [x.lower() for x in names]
    d["entities"] = [ent(i, nm, frm="a2", facets=[
        portrait(i, "a2", f"{nm} is a person who writes letters to the miller from the town across the river."),
        {"id": f"bk.{i}.f1", "from": "a9", "basis": "stated", "evidence": ["a9"], "text": f"{nm} is tall and old, with white hair."}])
        for i, nm in zip(ids, names)]
    d["relations"] = []
    d["events"] = [event(i + 1, a, f"All of them meet at the mill, round {i}.", ids) for i, a in enumerate([2, 9, 10, 11])]
    return bk, d, ids


def test_stale_and_new_portraits_together_never_exceed_the_four_slots():
    bk, d, ids = stale_book(6)
    il = make(d, bk)
    for i in ids:
        il.draw(il.job("portrait", i, at="a2", finished=set()))
    job = il.job("event", "e4", at="a11", finished=set())
    owed = il.missing_portraits(job, set())
    assert len(owed) == art.MAX_REFERENCES and all(j.anchor == "a9" for j in owed)
    pr = il.make_prompt(job)
    assert len(pr.pending) <= art.MAX_REFERENCES
    n = len(il.image.calls)
    il.draw(job, prompt=pr)
    assert len(il.image.calls) - n <= art.MAX_REFERENCES + 1


def test_a_portrait_whose_own_reserve_fails_is_skipped_and_the_scene_is_still_filed():
    class Pro(Priced):
        name = "gemini-3-pro-image"
    scene = llm.image_price("gemini", "gemini-nano-banana-2.1", "standard", "landscape")
    portrait_price = llm.image_price("gemini", "gemini-3-pro-image", "standard", art.shape_for("portrait", "person"))
    assert scene and portrait_price and portrait_price > scene * 1.2
    il = make(image=Priced(), portrait_image=Pro(), cap=scene * 1.2)
    il.portraits_price = lambda jobs: 0.0          # the estimate said it would fit; the real price does not
    job = il.job("event", "e6", at="a11", finished=set())
    rec = il.draw(job, prompt=il.make_prompt(job))
    assert rec is not None and rec["kind"] == "event" and not il.stop
    assert il.first_drawn == [] and il.report.skipped["skipped: portrait before scene, cap"] >= 1
