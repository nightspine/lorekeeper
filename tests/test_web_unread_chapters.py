"""A chapter after the reader's position is never named by its title by a route that is told the position.

Millbrook (tests/test_web_art.py) has two chapters: "Chapter One" (blocks 0-6) and "Chapter Two" (blocks 7-13, its
heading at 7). A reader at anchor a3 or at 20% is in Chapter One, so Chapter Two is unread: no positioned route may
return its title, a plate whose target is that title, or a moment of it. At a7 (Chapter Two's first block) it is
reached. Routes with no position (the previews' opening, the estimate without `until`, the chapter map) are the
client-gating design and are left as they are; they are listed in the feature's handoff."""

import pytest

pytest.importorskip("fastapi")

from lorekeeper import epub  # noqa: E402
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
    # without `until` (the Add pictures dialog, an author tool with no position) the rows are as before
    plain = env.c.get("/api/art/estimate", params={"key": KEY, "style": "ink"}).json()
    assert [x["title"] for x in plain["chapters"]] == ["Chapter One", UNREAD]
    assert all("reached" not in x for x in plain["chapters"])
