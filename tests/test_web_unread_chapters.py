"""A chapter after the reader's position is never named by its title by a route that is told the position.

Millbrook (tests/test_web_art.py) has two chapters: "Chapter One" (blocks 0-6) and "Chapter Two" (blocks 7-13, its
heading at 7). A reader at anchor a3 or at 20% is in Chapter One, so Chapter Two is unread: no positioned route may
return its title, a plate whose target is that title, or a moment of it. At a7 (Chapter Two's first block) it is
reached. Routes with no position (the previews' opening, the estimate without `until`, the chapter map) are the
client-gating design and are left as they are; they are listed in the feature's handoff."""

import pytest

pytest.importorskip("fastapi")

from lorekeeper import epub  # noqa: E402
from lorekeeper.web import app as web_app  # noqa: E402
from lorekeeper.web import previews as pv  # noqa: E402

from .test_web_art import KEY, env, short_world, wait_for  # noqa: E402,F401
from .test_web_previews import pipeline  # noqa: E402,F401

UNREAD = "Chapter Two"
CH2_EVENTS = ("e4", "e5", "e6")


def previews(e, p=None):
    r = e.c.get(f"/api/library/{KEY}/previews" + ("" if p is None else f"?p={p}"))
    assert r.status_code == 200, r.text
    return r


def targets(r):
    return [m["target"] for m in r.json()["moments"]]


@pytest.mark.parametrize("p", ["a3", "0.2"])
def test_the_previews_never_offer_a_moment_of_an_unread_chapter(env, pipeline, p):
    r = previews(env, p)
    assert targets(r) == ["Chapter One", "e1"]
    assert UNREAD not in r.text and not any(t in targets(r) for t in CH2_EVENTS)
    # without a position the opening (both chapters) is offered as before: an unpositioned route
    assert UNREAD in targets(previews(env))
    # at Chapter Two's first block it is reached, and its title shows again
    assert UNREAD in targets(previews(env, "a7"))


def test_a_stored_scene_of_an_unread_chapter_is_hidden_and_not_served(env, pipeline):
    env.key()
    done = wait_for(env.c, env.c.post(f"/api/library/{KEY}/previews", json={"scene": "e5", "styles": ["ink"]}).json()["id"])
    assert done["status"] == "done", done["error"]
    open_ = previews(env).json()                    # no position: the opening's scene, as before
    assert open_["scene"]["chapter"] == UNREAD and not open_["hidden"]
    url = open_["providers"]["gemini"]["ink"]["url"]
    for p in ("a3", "0.2"):
        r = previews(env, p)
        g = r.json()
        assert g["hidden"] and g["scene"] is None and g["providers"] == {} and UNREAD not in r.text, p
        assert env.c.get(f"{url}&p={p}").status_code == 404, p
        # choosing it, or drawing on without a choice, is refused as for any scene not reached
        est = env.c.get(f"/api/library/{KEY}/previews/estimate?scene=e5&p={p}")
        assert est.status_code == 422 and est.json()["code"] == "not-visible", p
        assert UNREAD not in est.text
        post = env.c.post(f"/api/library/{KEY}/previews", json={"p": float(p) if "." in p else p, "styles": ["ink"]})
        assert post.status_code == 422 and post.json()["code"] == "not-visible" and UNREAD not in post.text
    shown = previews(env, "a7").json()
    assert not shown["hidden"] and shown["scene"]["chapter"] == UNREAD
    assert env.c.get(f"{url}&p=a7").status_code == 200


def test_chapter_reached_goes_by_the_chapters_first_block(env, pipeline):
    """`previews.chapter_reached`: a plate by its chapter's title, an event by its anchor's chapter, against the block the
    reader is in; -1 (a position that can't be placed) reaches nothing, None (no position) everything."""
    il = pv.illustrator(env.doc, epub.read(next((env.data.parent / "epubs").glob("*.epub"))), [], None)
    for reach, one, two in ((-1, False, False), (0, True, False), (6, True, False), (7, True, True), (None, True, True)):
        assert pv.chapter_reached(il, "plate", "Chapter One", None, reach) is one, reach
        assert pv.chapter_reached(il, "plate", UNREAD, None, reach) is two, reach
        assert pv.chapter_reached(il, "event", "e5", "a10", reach) is two, reach
    assert pv.chapter_reached(il, "plate", "No such chapter", None, 13) is False


def test_the_estimate_with_a_position_names_unread_chapters_by_number_only(env):
    q = {"key": KEY, "style": "ink", "level": "none", "portraits": "none", "entities": "mira"}
    for until in ("a3", "0.2"):
        r = env.c.get("/api/art/estimate", params={**q, "until": until})
        assert r.status_code == 200, r.text
        rows = {row["n"]: row for row in r.json()["chapters"]}
        assert UNREAD not in r.text, until
        one, two = sorted(rows.values(), key=lambda x: x["n"])
        assert one["title"] == "Chapter One" and one["reached"] is True
        assert two["title"] is None and two["reached"] is False and "number" in two
    r = env.c.get("/api/art/estimate", params={**q, "until": "a7"})
    assert [(x["title"], x["reached"]) for x in r.json()["chapters"]] == [("Chapter One", True), (UNREAD, True)]
    # without `until` but with `build=1` (the Add pictures dialog, a tool choosing chapters) the rows are as before
    plain = env.c.get("/api/art/estimate", params={"key": KEY, "style": "ink", "build": 1}).json()
    assert [x["title"] for x in plain["chapters"]] == ["Chapter One", UNREAD]
    assert all("reached" not in x for x in plain["chapters"])


# ---- round 2

def test_read_by_seq_never_titles_the_chapter_after_the_readers_block(env):
    """`/read?seq=` is told where the reader is: the chapter after it starts after it, so `next` keeps its `n` (the Reader
    loads it by number) and loses its title. `?chapter=` has no position and is as before."""
    r = env.c.get(f"/api/library/{KEY}/read", params={"seq": 3, "p": 0.2}).json()
    assert r["chapter"]["title"] == "Chapter One" and r["next"] == {"n": 2, "title": None}
    assert UNREAD not in str(r)
    last = env.c.get(f"/api/library/{KEY}/read", params={"seq": 9, "p": 1}).json()     # the last chapter: no next
    assert last["next"] is None and last["prev"] == {"n": 1, "title": "Chapter One"}
    plain = env.c.get(f"/api/library/{KEY}/read", params={"chapter": 1, "finished": "all"}).json()
    assert plain["next"] == {"n": 2, "title": UNREAD}


def test_a_position_the_book_cant_place_reaches_nothing_when_the_epub_is_gone(env, pipeline):
    env.key()
    done = wait_for(env.c, env.c.post(f"/api/library/{KEY}/previews", json={"scene": "e5", "styles": ["ink"]}).json()["id"])
    assert done["status"] == "done", done["error"]
    url = previews(env).json()["providers"]["gemini"]["ink"]["url"]
    for f in (env.data.parent / "epubs").glob("*.epub"):
        f.unlink()
    for p in ("a3", "0.2", "not-an-anchor"):
        r = env.c.get(f"/api/library/{KEY}/previews", params={"p": p})
        if r.status_code != 200:
            assert p == "not-an-anchor", p          # a position that is no position at all is refused outright
            continue
        g = r.json()
        assert g["hidden"] and g["scene"] is None and g["providers"] == {} and UNREAD not in r.text, p
        assert env.c.get(f"{url}&p={p}").status_code == 404, p
    assert env.c.get(f"{url}&p=not-an-anchor").status_code == 404
    # no position, no book file: the opening scene as drawn, as before
    assert previews(env).json()["scene"]["chapter"] == UNREAD and env.c.get(url).status_code == 200


def test_a_previews_job_keeps_the_readers_block_and_chooses_among_reached_moments(env, pipeline):
    env.key()
    job = env.c.post(f"/api/library/{KEY}/previews", json={"p": "a3", "styles": ["ink"], "reach": 99}).json()
    assert job["config"]["reach"] == 3 and job["config"]["upto"] == "a3"       # the route's, never the body's
    done = wait_for(env.c, job["id"])
    assert done["status"] == "done", done["error"]
    log = " ".join(e.get("line", "") for e in env.c.get(f"/api/jobs/{job['id']}?finished=all").json().get("log", []))
    assert UNREAD not in log
    assert previews(env, "a3").json()["scene"]["chapter"] == "Chapter One"


def test_an_unresolved_anchor_is_placed_at_the_latest_resolved_one_before_it(env, monkeypatch):
    """Never at the next resolved one, which would move the reader forward."""
    from types import SimpleNamespace
    from lorekeeper import anchors
    real = anchors.resolve
    q = {"key": KEY, "style": "ink", "level": "none", "portraits": "none", "entities": "mira"}

    def rows(until, unresolved):
        monkeypatch.setattr(web_app, "anchormod", SimpleNamespace(
            resolve=lambda a, b: {k: (None if k in unresolved else v) for k, v in real(a, b).items()}))
        r = env.c.get("/api/art/estimate", params={**q, "until": until})
        assert r.status_code == 200, r.text
        return {x["n"]: x for x in r.json()["chapters"]}

    # a7 opens Chapter Two but does not resolve: a6 (Chapter One) is the latest that does, so Chapter Two is unread
    # (the next resolved one, a8, would have put the reader inside it)
    got = sorted(rows("a7", {"a7"}).values(), key=lambda x: x["n"])
    assert [(x["title"], x["reached"]) for x in got] == [("Chapter One", True), (None, False)]
    # nothing resolved at or before it: nothing reached, not even Chapter One
    monkeypatch.setattr(web_app, "anchormod", SimpleNamespace(
        resolve=lambda a, b: {k: (None if k == "a0" else v) for k, v in real(a, b).items()}))
    assert targets(previews(env, "a0")) == []
    # an anchor that resolves is the block it lands on
    got = sorted(rows("a7", set()).values(), key=lambda x: x["n"])
    assert [x["reached"] for x in got] == [True, True]
