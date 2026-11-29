"""The book's picture style (`ArtStore.book_style`, `/api/library/{key}/art/style`) and the style previews of any scene up
to the reader's position (`Illustrator.scene_moments`, `previews.moments`, the `p` of the previews routes). The Millbrook
book of tests/test_web_art.py: chapter one is a0..a6, chapter two a7..a13; with `OPENING_CHAPTERS` at 1 chapter two is
past the opening. Fake text and image models only."""

import json

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from lorekeeper import art, llm  # noqa: E402
from lorekeeper.web import app as web_app  # noqa: E402
from lorekeeper.web import art as store_mod  # noqa: E402
from lorekeeper.web import auth  # noqa: E402
from lorekeeper.web import previews as pv  # noqa: E402

from .test_web_art import KEY, env, png, short_world, wait_for  # noqa: E402,F401
from .test_web_previews import pipeline  # noqa: E402,F401

NOIR = "Moody film noir, deep shadows, rain-slick streets, one hard light."
NONE = {"style": None, "name": None, "text": None, "builtin": None}


def style_of(e):
    r = e.c.get(f"/api/library/{KEY}/art/style")
    assert r.status_code == 200, r.text
    return r.json()


def put_style(e, slug):
    return e.c.put(f"/api/library/{KEY}/art/style", json={"style": slug})


# ---- the store and the routes

def test_the_book_style_round_trips_and_is_a_file_beside_the_sets(env):
    assert style_of(env) == NONE
    r = put_style(env, "ink")
    assert r.status_code == 200 and r.json() == {"style": "ink", "name": "Ink", "text": art.STYLES["ink"], "builtin": True}
    f = env.data / "art" / env.hash / "style.json"
    stored = json.loads(f.read_text())
    assert stored["style"] == "ink" and isinstance(stored["updated"], int)
    assert style_of(env)["style"] == "ink"
    # not a set: the sets list, Settings' art table and the art route never see it
    assert env.c.get(f"/api/library/{KEY}/art").json()["styles"] == [] and env.c.get("/api/art").json() == []
    assert put_style(env, None).json() == NONE and not f.exists()
    assert not (env.data / "art" / env.hash).exists()           # the edition's folder held only it


def test_the_book_style_survives_removing_every_set(env):
    arts = store_mod.ArtStore(env.data)
    rec = {"id": "p0000aaaa", "file": "p0000aaaa.png", "kind": "plate", "target": "Chapter One", "from": "a6", "cost": 0.0}
    arts.put(env.hash, "ink", rec, png(4, 3, b"x"))
    put_style(env, "anime")
    r = env.c.delete(f"/api/art/{env.hash}")
    assert r.status_code == 200 and r.json()["removed"] == ["ink"]
    assert style_of(env)["style"] == "anime" and (env.data / "art" / env.hash / "style.json").is_file()


def test_a_style_whose_slug_is_style_is_a_set_folder_beside_the_file(env):
    assert env.c.post("/api/styles", json={"name": "Style", "text": NOIR}).json()["slug"] == "style"
    arts = store_mod.ArtStore(env.data)
    rec = {"id": "p0000aaaa", "file": "p0000aaaa.png", "kind": "plate", "target": "Chapter One", "from": "a6", "cost": 0.0}
    arts.put(env.hash, "style", rec, png(4, 3, b"x"))
    assert put_style(env, "style").json()["style"] == "style"
    d = env.data / "art" / env.hash
    assert (d / "style").is_dir() and (d / "style.json").is_file()
    assert [s["slug"] for s in arts.styles(env.hash)] == ["style"] and arts.manifest(env.hash, "style")["pictures"]
    assert style_of(env) == {"style": "style", "name": "Style", "text": NOIR, "builtin": False}
    art.SAVED_STYLES.clear()


def test_a_saved_style_counts_while_it_lives(env):
    env.c.post("/api/styles", json={"name": "Moody noir", "text": NOIR})
    assert put_style(env, "moody-noir").json() == {"style": "moody-noir", "name": "Moody noir", "text": NOIR,
                                                   "builtin": False}
    env.c.delete("/api/styles/moody-noir")
    assert style_of(env) == NONE                                         # a deleted style reads as none
    assert json.loads((env.data / "art" / env.hash / "style.json").read_text())["style"] == "moody-noir"   # file kept
    env.c.post("/api/styles", json={"name": "Moody noir", "text": NOIR})
    assert style_of(env)["style"] == "moody-noir"                         # made again: it is back
    art.SAVED_STYLES.clear()


def test_bad_book_styles_are_refused(env):
    for body in ({"style": "nope"}, {"style": 5}, {"style": "../ink"}, {"style": "custom"}, {}):
        r = env.c.put(f"/api/library/{KEY}/art/style", json=body)
        assert r.status_code == 422 and r.json()["code"] == "bad-style", body
    assert env.c.put(f"/api/library/{KEY}/art/style", content=b"[1]").status_code == 400
    assert env.c.get("/api/library/nope/art/style").status_code == 404
    assert env.c.put("/api/library/nope/art/style", json={"style": "ink"}).status_code == 404
    assert style_of(env) == NONE


def test_the_book_style_needs_the_csrf_header_and_sign_in(env, tmp_path, monkeypatch):
    bare = TestClient(env.c.app)
    assert bare.put(f"/api/library/{KEY}/art/style", json={"style": "ink"}).status_code == 403
    assert style_of(env) == NONE
    monkeypatch.setattr(auth, "SCRYPT_N", 2 ** 10)
    app = web_app.create_app(tmp_path / "signed", [], [], ollama_url="http://127.0.0.1:9", allowed_hosts=("testserver",),
                             log=lambda *_: None)
    c = TestClient(app, headers={"X-Lorekeeper": "1"})
    assert c.get(f"/api/library/{KEY}/art/style").status_code == 401
    assert c.put(f"/api/library/{KEY}/art/style", json={"style": "ink"}).status_code == 401


def test_the_previews_answer_carries_the_book_style(env):
    g = env.c.get(f"/api/library/{KEY}/previews").json()
    assert g["bookStyle"] == NONE and g["hidden"] is False
    put_style(env, "watercolor" if "watercolor" in art.STYLES else "ink")
    assert env.c.get(f"/api/library/{KEY}/previews").json()["bookStyle"]["style"] in art.STYLES


# ---- one card at a time

def test_one_style_for_one_provider_draws_exactly_one_picture(env, pipeline):
    env.key()
    q = llm.nearest_quality("gemini", llm.IMAGE_PROVIDERS["gemini"]["default"], "draft")
    each = llm.image_price("gemini", llm.IMAGE_PROVIDERS["gemini"]["default"], q, "square")
    est = env.c.get(f"/api/library/{KEY}/previews/estimate?styles=ink&providers=gemini").json()
    assert est["pictures"] == 1 and est["price"] == each and est["styles"] == ["ink"]
    assert [p["pictures"] for p in est["providers"]] == [1]
    r = env.c.post(f"/api/library/{KEY}/previews", json={"styles": ["ink"], "providers": ["gemini"]})
    done = wait_for(env.c, r.json()["id"])
    assert done["status"] == "done" and done["report"]["drawn"] == 1 and len(env.image.calls) == 1
    assert art.STYLES["ink"] in env.image.calls[0]["prompt"]
    g = env.c.get(f"/api/library/{KEY}/previews").json()
    assert list(g["providers"]["gemini"]) == ["ink"]
    # the next card: one more picture, same scene, no new body
    assert env.c.get(f"/api/library/{KEY}/previews/estimate?styles=anime&providers=gemini").json()["pictures"] == 1
    wait_for(env.c, env.c.post(f"/api/library/{KEY}/previews", json={"styles": ["anime"], "providers": ["gemini"]}).json()["id"])
    assert len(env.image.calls) == 2 and len(pipeline["bodies"]) == 1
    for bad in ("styles=../x", "providers=claude", "styles=", "providers=nope"):
        r = env.c.get(f"/api/library/{KEY}/previews/estimate?{bad}")
        assert r.status_code == 422 and r.json()["code"] == "bad-config", bad


# ---- any scene up to the reader's position

def moments_at(e, p=None):
    q = "" if p is None else f"?p={p}"
    r = e.c.get(f"/api/library/{KEY}/previews{q}")
    assert r.status_code == 200, r.text
    return r.json()


def test_a_later_moment_is_offered_once_the_position_passes_it(env, pipeline, monkeypatch):
    monkeypatch.setattr(pv, "OPENING_CHAPTERS", 1)
    ids = lambda g: [m["target"] for m in g["moments"]]           # noqa: E731
    assert ids(moments_at(env)) == ["Chapter One", "e1"]
    assert ids(moments_at(env, "a7")) == ["Chapter One", "e1"]    # nothing of chapter two reached yet
    assert ids(moments_at(env, "a8")) == ["Chapter One", "e1", "e4"]
    assert ids(moments_at(env, "a10")) == ["Chapter One", "e1", "e4", "e5"]
    # chapter two finished: its plate (its main moment, e4) then its other events
    assert ids(moments_at(env, "a13")) == ["Chapter One", "e1", "Chapter Two", "e5", "e6"]
    later = moments_at(env, "a10")["moments"][-1]
    assert later == {"kind": "event", "target": "e5", "chapter": "Chapter Two", "storyChapter": 2,
                     "summary": "Gabriel rides in with news of a coming storm."}
    # a word fraction works as the art routes' does, and a bad position is refused
    assert ids(moments_at(env, "1")) == ids(moments_at(env, "a13"))
    for bad in ("zz", "2", "-1"):
        r = env.c.get(f"/api/library/{KEY}/previews?p={bad}")
        assert r.status_code == 422 and r.json()["code"] == "bad-position", bad
    r = env.c.get(f"/api/library/{KEY}/previews?p=a8&finished=other")
    assert r.status_code == 422 and r.json()["code"] == "bad-position"


def test_a_scene_past_the_position_is_refused(env, pipeline, monkeypatch):
    env.key()
    monkeypatch.setattr(pv, "OPENING_CHAPTERS", 1)
    for scene, p in (("e5", "a9"), ("e5", None), ("Chapter Two", "a12"), ("e4", "a7")):
        body = {"scene": scene, **({"p": p} if p else {})}
        r = env.c.post(f"/api/library/{KEY}/previews", json=body)
        assert r.status_code == 422 and r.json()["code"] == "not-visible", body
        q = f"scene={scene}" + (f"&p={p}" if p else "")
        assert env.c.get(f"/api/library/{KEY}/previews/estimate?{q}").json()["code"] == "not-visible", body
    r = env.c.post(f"/api/library/{KEY}/previews", json={"scene": "e99", "p": "a13"})
    assert r.status_code == 422 and r.json()["code"] == "bad-scene"
    # the body's `upto` is never taken from the request
    r = env.c.post(f"/api/library/{KEY}/previews", json={"scene": "e5", "upto": "a13"})
    assert r.status_code == 422 and r.json()["code"] == "not-visible"
    assert env.image.calls == [] and pipeline["bodies"] == []


def test_a_later_scene_is_shown_only_to_a_reader_who_reached_it(env, pipeline, monkeypatch):
    env.key()
    monkeypatch.setattr(pv, "OPENING_CHAPTERS", 1)
    done = wait_for(env.c, env.c.post(f"/api/library/{KEY}/previews",
                                      json={"scene": "e5", "p": "a10", "styles": ["ink", "anime"]}).json()["id"])
    assert done["status"] == "done", done["error"]
    stored = json.loads((env.data / "previews" / env.hash / "previews.json").read_text())["scene"]
    assert stored["target"] == "e5" and stored["opening"] is False and stored["anchor"] == "a10"
    assert pipeline["body_upto"] == [10]                         # the body may be any moment up to a10, no further
    g = moments_at(env, "a10")
    assert g["scene"]["target"] == "e5" and not g["hidden"] and set(g["providers"]["gemini"]) == {"ink", "anime"}
    url = g["providers"]["gemini"]["ink"]["url"]
    assert url.endswith("&p=a10") and env.c.get(url).status_code == 200
    bare = url.split("&p=")[0]
    for p in (None, "a9", "0", "zz"):
        u = bare if p is None else f"{bare}&p={p}"
        assert env.c.get(u).status_code == 404, p                 # the file of a hidden scene
        assert env.c.get(u, params={"w": 320}).status_code == 404, p   # and every resized copy of it
    assert not list((env.data / "art-cache" / "previews").rglob("*.webp"))     # nothing was made for the hidden scene
    assert env.c.get(f"{bare}&p=a13").status_code == 200
    for p in (None, "a9"):
        r = env.c.get(f"/api/library/{KEY}/previews" + (f"?p={p}" if p else ""))
        g = r.json()
        assert g["scene"] is None and g["providers"] == {} and g["hidden"] is True, p
        assert "coming storm" not in r.text and "/api/previews/" not in r.text, p
        assert p or "Chapter Two" not in r.text
        # with no scene asked for, a hidden scene is never replaced by the default from here
        r = env.c.post(f"/api/library/{KEY}/previews", json={} if p is None else {"p": p})
        assert r.status_code == 422 and r.json()["code"] == "not-visible", p
        assert env.c.get(f"/api/library/{KEY}/previews/estimate" + (f"?p={p}" if p else "")).json()["code"] == "not-visible"
    # an opening scene asked for by name replaces it, from anywhere
    done = wait_for(env.c, env.c.post(f"/api/library/{KEY}/previews", json={"scene": "e1", "styles": ["ink"]}).json()["id"])
    assert done["status"] == "done"
    g = moments_at(env)
    assert g["scene"]["target"] == "e1" and not g["hidden"] and "&p=" not in g["providers"]["gemini"]["ink"]["url"]
    assert env.c.get(g["providers"]["gemini"]["ink"]["url"]).status_code == 200


def test_the_default_scene_stays_the_openings(env, pipeline, monkeypatch):
    env.key()
    monkeypatch.setattr(pv, "OPENING_CHAPTERS", 1)
    done = wait_for(env.c, env.c.post(f"/api/library/{KEY}/previews", json={"p": "a13", "styles": ["ink"]}).json()["id"])
    assert done["status"] == "done"
    g = moments_at(env)
    assert g["scene"]["target"] == "Chapter One" and g["scene"]["chosen"] == "auto"


def test_the_body_of_a_later_scene_stops_at_its_anchor(env, monkeypatch):
    """The scene writer is given the gated material at the moment's anchor: nothing after a10 (e6's coin, a11) reaches it,
    even for a reader at the end of the chapter."""
    env.key()
    monkeypatch.setattr(pv, "OPENING_CHAPTERS", 1)
    done = wait_for(env.c, env.c.post(f"/api/library/{KEY}/previews",
                                      json={"scene": "e5", "p": "a13", "styles": ["ink"]}).json()["id"])
    assert done["status"] == "done", done["error"]
    sent = "\n".join(env.text.prompts)
    assert "storm" in sent and "silver coin" not in sent


def test_scene_moments_in_the_pipeline(tmp_path):
    """`Illustrator.scene_moments` with no call: the same moments as `opening_moments` over the whole book, plus each plate's
    main moment as an event, cut at `upto`; `preview_body` refuses a later moment without `upto`, or past it."""
    from .test_art import CH1, CH2, Mem, Text, base_doc, book
    bk = book(("One", CH1), ("Two", CH2))
    il = art.Illustrator([art.Book(base_doc(bk), bk, Mem(), "main")], Text(), None, "ink", portraits=None,
                         log=lambda m: None, pause=0)
    whole = il.scene_moments(-1, None)
    opening = il.opening_moments(-1, 2)
    mains = {m.event for m in opening if m.kind == "plate" and m.event}
    assert mains
    assert {(m.kind, m.target) for m in whole} == {(m.kind, m.target) for m in opening} | {("event", e) for e in mains}
    assert all(m.kind == "plate" for m in whole[:2])
    b = il.books[0]
    for upto in range(len(b.anchors)):
        got = il.scene_moments(-1, upto)
        assert all(b.ord_of[m.anchor] <= upto for m in got), upto
    e5 = next(m for m in whole if m.target == "e5")
    with pytest.raises(ValueError):
        il.preview_body(e5, chapters=1)
    with pytest.raises(ValueError):
        il.preview_body(e5, chapters=1, upto=b.ord_of[e5.anchor] - 1)
    assert il.preview_body(e5, chapters=1, upto=b.ord_of[e5.anchor]).body


# ---- round 2: the file route follows the listing; a stored event stays choosable once its chapter's plate shows it

def seed_scene(e, scene: dict) -> str:
    """A stored scene with one ink picture, written as a job would; answers the file's URL with no `p`."""
    s = pv.PreviewStore(e.data)
    s.set_scene(e.hash, {"body": "A scene.", "summary": "", "chapter": "", "storyChapter": 1, **scene})
    s.put(e.hash, "gemini", "ink", png(8, 8, b"s"), "image/png", {"text": art.STYLES["ink"], "reference": None})
    return f"/api/previews/{e.hash}/gemini/ink?v=1"


def test_an_opening_scene_outside_the_opening_now_is_not_served(env, pipeline, monkeypatch):
    """Drawn as an opening scene while the opening was two chapters, e5 (a10, chapter two) is hidden once the opening is
    one chapter, and so is its file: with no `p`, or one before it. A `p` that reaches it shows and serves it."""
    env.key()
    monkeypatch.setattr(pv, "OPENING_CHAPTERS", 2)
    done = wait_for(env.c, env.c.post(f"/api/library/{KEY}/previews", json={"scene": "e5", "styles": ["ink"]}).json()["id"])
    assert done["status"] == "done", done["error"]
    url = moments_at(env)["providers"]["gemini"]["ink"]["url"]
    assert "&p=" not in url and env.c.get(url).status_code == 200
    monkeypatch.setattr(pv, "OPENING_CHAPTERS", 1)
    g = moments_at(env)
    assert g["hidden"] and g["scene"] is None
    for p in (None, "a9"):
        assert env.c.get(url if p is None else f"{url}&p={p}").status_code == 404, p
    g = moments_at(env, "a10")
    assert not g["hidden"] and g["providers"]["gemini"]["ink"]["url"].endswith("&p=a10")
    assert env.c.get(f"{url}&p=a10").status_code == 200


def test_the_file_route_and_the_listing_agree_on_every_stored_plate(env, pipeline, monkeypatch):
    """A plate of the opening's last chapter stored at each anchor of the book (a plate anchored in the next chapter
    included): its file is served with no `p` exactly when the previews GET shows it, never by an `opening` flag alone."""
    monkeypatch.setattr(pv, "OPENING_CHAPTERS", 1)
    shown = []
    for n in range(14):
        url = seed_scene(env, {"kind": "plate", "target": "Chapter One", "anchor": f"a{n}", "opening": True})
        g = moments_at(env)
        assert env.c.get(url).status_code == (404 if g["hidden"] else 200), n
        if not g["hidden"]:
            shown.append(n)
    assert shown == list(range(8))           # a7: the next chapter's first long paragraph, as `opening` offers it
    url = seed_scene(env, {"kind": "plate", "target": "Chapter One", "anchor": "a13", "opening": True})
    assert env.c.get(f"{url}&p=a13").status_code == 200             # reached: shown and served alike
    assert moments_at(env, "a13")["hidden"] is False


def test_a_stored_event_stays_chosen_once_its_chapter_is_finished(env, pipeline, monkeypatch):
    """e4, chosen while chapter two was unfinished, is chapter two's main moment: at a13 the plate shows it, but the stored
    event is still listed, a no-scene draw keeps it (drawing only what is missing) and asking for it by name still works."""
    env.key()
    monkeypatch.setattr(pv, "OPENING_CHAPTERS", 1)
    done = wait_for(env.c, env.c.post(f"/api/library/{KEY}/previews",
                                      json={"scene": "e4", "p": "a10", "styles": ["ink"]}).json()["id"])
    assert done["status"] == "done", done["error"]
    g = moments_at(env, "a13")
    assert [m["target"] for m in g["moments"]] == ["Chapter One", "e1", "Chapter Two", "e4", "e5", "e6"]
    assert g["scene"]["target"] == "e4" and not g["hidden"]
    ink = (env.data / "previews" / env.hash / "gemini-ink.png").read_bytes()
    bodies = len(pipeline["bodies"])
    est = env.c.get(f"/api/library/{KEY}/previews/estimate?p=a13&styles=ink,anime").json()
    assert est["pictures"] == 1                                    # the same scene: only anime is missing
    done = wait_for(env.c, env.c.post(f"/api/library/{KEY}/previews",
                                      json={"p": "a13", "styles": ["ink", "anime"]}).json()["id"])
    assert done["status"] == "done", done["error"]
    g = moments_at(env, "a13")
    assert g["scene"]["target"] == "e4" and set(g["providers"]["gemini"]) == {"ink", "anime"}
    assert (env.data / "previews" / env.hash / "gemini-ink.png").read_bytes() == ink
    assert len(pipeline["bodies"]) == bodies                       # the body was not written again
    r = env.c.post(f"/api/library/{KEY}/previews", json={"scene": "e4", "p": "a13", "styles": ["ink"], "redraw": True})
    assert r.status_code == 200, r.text
    assert wait_for(env.c, r.json()["id"])["status"] == "done"
    assert moments_at(env, "a13")["scene"]["target"] == "e4"
    # with nothing stored, a passed main moment asked for by name is still a scene to choose, not one past the position
    assert env.c.delete(f"/api/library/{KEY}/previews").json() == {"removed": True}
    assert env.c.get(f"/api/library/{KEY}/previews/estimate?scene=e4&p=a13").status_code == 200
    assert [m["target"] for m in moments_at(env, "a13")["moments"]] == ["Chapter One", "e1", "Chapter Two", "e5", "e6"]


# ---- a book that already has picture sets of other styles (QA-034: the previews answered 500)

def seed_sets(e, *styles, screened=None):
    """Plain art sets of `styles` in the store, as `ArtStore` would have left them."""
    files = {}
    for style in styles:
        d = e.data / "art" / e.hash / art.style_slug(style)
        d.mkdir(parents=True)
        m = art.blank(e.hash, style)
        m["screened"] = screened or {}
        (d / "art.json").write_text(json.dumps(m))
        files[d / "art.json"] = (d / "art.json").read_bytes()
    return files


@pytest.mark.parametrize("styles", [("ink",), ("my-noir",), ("ink", "my-noir")])
def test_the_previews_work_on_a_book_with_sets_of_other_styles(env, pipeline, styles):
    env.key()
    files = seed_sets(env, *styles)
    before = {p: p.stat().st_mtime_ns for p in (env.data / "art").rglob("*")}
    g = env.c.get(f"/api/library/{KEY}/previews")
    assert g.status_code == 200, g.text
    assert env.c.get(f"/api/library/{KEY}/previews/estimate").status_code == 200
    assert env.c.get(f"/api/library/{KEY}/previews/estimate?p=a13").status_code == 200
    r = env.c.post(f"/api/library/{KEY}/previews", json={})
    assert r.status_code == 200, r.text
    assert wait_for(env.c, r.json()["id"])["status"] == "done"
    assert set(env.c.get(f"/api/library/{KEY}/previews").json()["providers"]["gemini"]) == set(art.STYLES)
    assert all(p.read_bytes() == b for p, b in files.items())                  # the real manifests are untouched
    assert {p: p.stat().st_mtime_ns for p in (env.data / "art").rglob("*")} == before   # and nothing is written under art/
    assert {p.name for p in (env.data / "art" / env.hash).iterdir()} == {art.style_slug(s) for s in styles}


def test_a_seeded_scratch_set_takes_the_body_style_and_keeps_its_screening():
    seed = art.blank("h", "ink")
    seed["screened"] = {"One": {"key": "k", "events": [1]}}
    sink = pv.ScratchSink(seed)
    assert seed["style"] == "ink"                                    # the caller's manifest is not changed
    assert sink.manifest()["style"] == pv.BODY_STYLE and sink.manifest()["screened"] == seed["screened"]
    assert pv.ScratchSink().manifest() is None


def test_the_seeds_screening_still_reaches_the_scratch_illustrator(env):
    """A fresh `screened` in a set of another style is what the scratch Illustrator's `screened` reads: no choosing call."""
    from lorekeeper import epub
    book = epub.read(next((env.data.parent / "epubs").glob("*.epub")))
    chapter = {"title": "Chapter One", "events": [{"id": "e1", "from": "a1", "summary": "x"}]}
    seed = art.blank(env.hash, "ink")
    seed["screened"] = {"Chapter One": {"key": art.Illustrator._screen_key(chapter["events"]), "events": ["e1"]}}
    il = pv.illustrator(env.doc, book, [], env.text, seed)
    il.books[-1].events["e1"] = {}
    assert il.screened(len(il.books) - 1, chapter) == ["e1"]
    assert il.man[-1]["style"] == pv.BODY_STYLE and seed["style"] == "ink"
