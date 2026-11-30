"""Faces in the web app (one face per character per series, art.py Part 1): the manifest's per-sentence gating of `faceFacts`,
an earlier book's face in a later book's reader, the file route's gate, the prompt, draw and soften routes for `kind: "face"`,
the estimate and the run config. Scripted text and image models (tests/test_art.py); no network."""

import json
import re

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from lorekeeper import art, llm, shown  # noqa: E402
from lorekeeper.web import app as web_app  # noqa: E402
from lorekeeper.web import art as store_mod  # noqa: E402
from lorekeeper.web import jobs as jobs_mod  # noqa: E402

from .test_art import CH1, CH2, Text, png  # noqa: E402
from .test_generate import make_epub  # noqa: E402
from .test_web_art import GeminiFake, env, mill_index, run_set, short_world  # noqa: E402,F401

KEY, ONE = "examples--mill", "examples--one"
FIRST = "Mira is aged sixteen with dark braided hair."
LATER = "Mira is aged thirty with grey in her braided hair."


def facet(eid, fid, at, txt):
    return {"id": fid, "kind": "profile", "from": at, "basis": "stated", "evidence": [at], "text": txt}


@pytest.fixture
def faces(tmp_path, monkeypatch):
    """Millbrook as book two of a series whose book one shares its entity ids (a series-scoped id): Mira is sixteen in book one
    and thirty in book two, so she has two faces. Vesna, in book two only, is never described."""
    epubs, idx = tmp_path / "epubs", tmp_path / "idx"
    epubs.mkdir()
    idx.mkdir()
    one = make_epub(epubs / "one.epub", title="Millbrook One", ch1=CH1, ch2=CH2 + ["The mill stood quiet under the winter moon that night."])
    two = make_epub(epubs / "two.epub", title="Millbrook", ch1=CH1, ch2=CH2)
    d1 = json.loads(re.sub(r'"(bk\.|a\d)', r'"b1\1', json.dumps(mill_index(one))))
    d1.update({"id": "one", "series": {"id": "mill", "book": "one"}})
    d2 = mill_index(two)
    d2["series"] = {"id": "mill", "book": "two"}
    for d, at, fid, txt in ((d1, "b1a5", "b1bk.mira.portrait-1", FIRST), (d2, "a5", "bk.mira.portrait-1", LATER)):
        mira = next(e for e in d["entities"] if e["id"] == "mira")
        mira["facets"] = [facet("mira", fid, at, txt)]
    d2["entities"].append({"id": "vesna", "type": "person", "from": "a2", "names": [{"value": "Vesna", "kind": "primary", "from": "a2"}],
                           "facets": [facet("vesna", "bk.vesna.f1", "a3", "Vesna keeps the ledgers.")]})
    d2["events"] += [{"id": f"e{9 + i}", "from": "a9", "summary": "Mira and Vesna count the sacks.", "entities": ["mira", "vesna"],
                      "evidence": ["a9"]} for i in range(3)]
    (idx / "one.json").write_text(json.dumps(d1))
    (idx / "mill.json").write_text(json.dumps(d2))
    (idx / "mill.series.json").write_text(json.dumps({
        "lorekeeper": "0.1", "kind": "series", "id": "mill", "title": "Mill",
        "books": [{"key": "one", "title": "Millbrook One"}, {"key": "two", "title": "Millbrook"}],
        "orders": {"pub": ["one", "two"]}, "defaultOrder": "pub"}))
    t = Text()
    monkeypatch.setattr(jobs_mod.JobManager, "cheap_model", lambda self, provider=None: t)
    monkeypatch.setattr(jobs_mod.JobManager, "strong_model", lambda self, provider=None: t)
    monkeypatch.setattr(llm, "make_image", lambda *a, **kw: GeminiFake())
    monkeypatch.setenv("GEMINI_API_KEY", "g-test")
    app = web_app.create_app(tmp_path / "data", [("examples", idx)], [epubs], ollama_url="http://127.0.0.1:9",
                             allowed_hosts=("testserver",), auth=False)
    with TestClient(app, headers={"X-Lorekeeper": "1"}) as c:
        c.text, c.data_dir, c.h1, c.h2 = t, tmp_path / "data", store_mod.text_hash(d1), store_mod.text_hash(d2)
        c.d1, c.d2 = d1, d2
        yield c


def put_face(c, h, rec, data=b"face"):
    """File a face record straight into an ink set (as an earlier draw would have)."""
    folder = c.data_dir / "art" / h / "ink"
    folder.mkdir(parents=True, exist_ok=True)
    m = json.loads((folder / "art.json").read_text()) if (folder / "art.json").exists() else art.blank(h, "ink")
    rec = {"kind": "face", "target": "mira", "chapter": "", "file": rec["id"] + ".png", "mime": "image/png", "width": 64, "height": 64,
           "references": [], "cost": 0.0, "provider": "gemini", "model": GeminiFake.name, "quality": "standard", "inherits": [], "notes": art.NOTE_VERSION, "prompt": "A face.", "shape": "portrait", **rec}
    (folder / rec["file"]).write_bytes(png(64, 64, data))
    m["pictures"] = [*m["pictures"], rec]
    (folder / "art.json").write_text(json.dumps(m))
    return rec


def first_face(c):
    return put_face(c, c.h1, {"id": "p0000f001", "from": "b1a5", "sources": ["b1a5"],
                              "faceFacts": [{"item": "b1bk.mira.portrait-1", "book": "one", "text": FIRST}]})


def second_face(c):
    return put_face(c, c.h2, {"id": "p0000f002", "from": "a5", "sources": ["a5"],
                              "faceFacts": [{"item": "b1bk.mira.portrait-1", "book": "one", "text": FIRST},
                                            {"item": "bk.mira.portrait-1", "book": "two", "text": LATER}]}, b"older")


def manifest(c, key=KEY, **q):
    r = c.get(f"/api/library/{key}/art", params={"style": "ink", **q})
    assert r.status_code == 200, r.text
    return r.json()


# ---- the gate (shown.py)


def test_face_shown_follows_the_one_exception_for_earlier_books():
    ords = {"a0": 0, "a1": 1, "a2": 2}
    rec = {"id": "p1", "kind": "face", "target": "mira", "from": "zz9"}      # an anchor of another book: never compared
    firsts = {"mira": 1}
    kw = dict(ords=ords, firsts=firsts, whole=False)
    assert not shown.face_shown(rec, here=False, position=0, **kw)           # not met in this book yet
    assert shown.face_shown(rec, here=False, position=1, **kw)               # met, whether or not the earlier book is finished
    assert shown.face_shown(rec, here=False, position=-1, book_finished=True, **kw)
    assert not shown.face_shown({**rec, "target": "oren"}, here=False, position=2, **kw)     # never in this book
    assert not shown.face_shown(rec, here=False, position=None, **kw)
    assert shown.face_shown({**rec, "from": "a1"}, here=True, position=1, **kw)
    assert not shown.face_shown({**rec, "from": "a2"}, here=True, position=1, **kw)
    assert not shown.face_shown({**rec, "kind": "portrait"}, here=False, position=2, **kw)


def test_face_facts_are_shown_by_their_own_item():
    items = {"i1": "a1", "i2": "a3"}
    ords = {"a1": 1, "a3": 3}
    facts = [{"item": "i1", "book": "two", "text": "x"}, {"item": "i2", "book": "two", "text": "y"},
             {"item": "o1", "book": "one", "text": "z"}, {"item": "zz", "book": "two", "text": "w"}, {"item": 3, "book": "two", "text": "v"}]
    got = lambda **kw: [f["text"] for f in shown.visible_face_facts(facts, book="two", items=items, ords=ords, **kw)]   # noqa: E731
    assert got(position=2) == ["x"]
    assert got(position=3, finished=["one"]) == ["x", "y", "z"]
    assert got(position=-1) == [] and got(position=0, whole=True, finished=["one"]) == ["x", "y", "z"]


# ---- serving


def test_a_face_in_this_book_sends_each_sentence_only_when_its_item_is_visible(faces):
    c = faces
    first_face(c)
    second_face(c)
    m = manifest(c, p="a5", finished="one")
    f = next(r for r in m["pictures"] if r["kind"] == "face")
    assert f["book"] == "two" and f["textHash"] == c.h2 and [x["text"] for x in f["faceFacts"]] == [FIRST, LATER]
    assert "prompt" in f
    # book one not finished: its sentence is dropped, never counted, and the prompt written from it goes too
    f = next(r for r in manifest(c, p="a5", finished="")["pictures"] if r["kind"] == "face")
    assert [x["text"] for x in f["faceFacts"]] == [LATER] and "prompt" not in f and "sources" not in f
    # the face itself waits for its anchor in this book
    assert not [r for r in manifest(c, p="a3", finished="one")["pictures"] if r["kind"] == "face"]
    # no position known: no sentence, no drawing text
    f = next(r for r in manifest(c)["pictures"] if r["kind"] == "face")
    assert f["faceFacts"] == [] and "prompt" not in f


def test_an_earlier_books_face_shows_once_the_character_has_appeared_here_with_book_one_unfinished(faces):
    c = faces
    first_face(c)
    c.get(f"/api/library/{KEY}/art")       # a set of book two does not exist yet: the earlier book's style is found
    before = manifest(c, p="a0", finished="")
    assert before["earlierFaces"] == []                                   # Mira first appears in book two at a1
    after = manifest(c, p="a2", finished="")
    [f] = after["earlierFaces"]
    assert f["id"] == "p0000f001" and f["book"] == "one" and f["textHash"] == c.h1 and f["target"] == "mira"
    assert f["url"] == f"/api/art/{c.h1}/ink/p0000f001?i={KEY}"
    assert f["faceFacts"] == [] and "prompt" not in f                     # book one is not finished: its sentence is not shown
    assert all(r["kind"] != "face" for r in after["pictures"])             # never among this book's pictures
    done = manifest(c, p="a2", finished="one")["earlierFaces"][0]
    assert [x["text"] for x in done["faceFacts"]] == [FIRST] and "prompt" in done
    far = manifest(c, p="a0", finished="one")["earlierFaces"]             # a finished earlier book shows its faces whole
    assert [x["id"] for x in far] == ["p0000f001"]


def test_the_file_route_gates_an_earlier_books_face_like_the_manifest(faces):
    c = faces
    first_face(c)
    url = f"/api/art/{c.h1}/ink/p0000f001"
    assert c.get(url, params={"i": KEY, "p": "a0", "finished": ""}).status_code == 404
    r = c.get(url, params={"i": KEY, "p": "a2", "finished": ""})
    assert r.status_code == 200 and r.content.startswith(b"\x89PNG")
    assert c.get(url, params={"i": ONE, "p": "b1a0", "finished": ""}).status_code == 404     # its own book: by its anchor
    assert c.get(url, params={"i": ONE, "p": "b1a6", "finished": ""}).status_code == 200
    assert c.get(url, params={"i": KEY, "p": "a0", "finished": "one"}).status_code == 200    # finished: whole
    assert c.get(url).status_code == 200                                                    # no position: the id is a hash


# ---- the routes


def ask(c, **kw):
    return {"kind": "face", "target": "mira", "style": "ink", "p": "a9", "finished": [], **kw}


def test_prompt_and_draw_a_face_in_the_book_it_is_filed_in_then_the_second_face_then_has_face(faces):
    c = faces
    r = c.post(f"/api/library/{KEY}/art/prompt", json=ask(c))
    assert r.status_code == 200, r.text
    a = r.json()
    # the earliest face not drawn: the first, filed in book one, though this reader reads book two
    assert a["kind"] == "face" and a["target"] == "mira" and a["textHash"] == c.h1 and a["book"] == "one" and a["anchor"] == "b1a5"
    assert a["slug"] == "ink" and a["shape"] == "portrait" and a["references"] == [] and a["inherits"] == [] and not a["partial"]
    assert a["faceFacts"] == []                                            # book one is not finished: its sentence is not sent
    assert FIRST not in json.dumps({k: v for k, v in a.items() if k in ("faceFacts",)})
    assert c.text.systems.count(art.FACE_WRITER) == 1
    assert "passage" not in c.text.prompts[-1] and "<moment" not in c.text.prompts[-1]
    assert "prompt" not in a and "body" not in a and "scene" not in a      # book one's sentence is held back: so are its words
    r = c.post(f"/api/library/{KEY}/art/draw", json=ask(c))              # the server's own words, none sent
    assert r.status_code == 200, r.text
    rec = r.json()
    assert rec["kind"] == "face" and rec["textHash"] == c.h1 and rec["book"] == "one" and rec["from"] == "b1a5"
    assert rec["url"] == f"/api/art/{c.h1}/ink/{rec['id']}" and rec["faceFacts"] == [] and "prompt" not in rec
    stored = json.loads((c.data_dir / "art" / c.h1 / "ink" / "art.json").read_text())["pictures"]
    assert [x["faceFacts"] for x in stored] == [[{"item": "b1bk.mira.portrait-1", "book": "one", "text": FIRST}]]   # kept whole
    assert not (c.data_dir / "art" / c.h2).exists()                         # nothing in this book's set
    # the second face: filed in book two, with the first face as its only reference
    a2 = c.post(f"/api/library/{KEY}/art/prompt", json=ask(c)).json()
    assert a2["textHash"] == c.h2 and a2["book"] == "two" and a2["anchor"] == "a5"
    assert [x["id"] for x in a2["references"]] == [rec["id"]] and a2["inherits"] == []
    assert [x["text"] for x in a2["faceFacts"]] == [LATER]                  # book one's sentence is hidden at finished []
    a2f = c.post(f"/api/library/{KEY}/art/prompt", json=ask(c, finished=["one"])).json()
    assert [x["text"] for x in a2f["faceFacts"]] == [FIRST, LATER]
    assert "prompt" in a2f
    d2 = c.post(f"/api/library/{KEY}/art/draw", json={**ask(c, finished=["one"]), "prompt": a2f["prompt"]})
    assert d2.status_code == 200, d2.text
    assert d2.json()["textHash"] == c.h2 and d2.json()["references"] == [rec["id"]]
    assert "inherits" not in d2.json() or d2.json()["inherits"] == []
    again = c.post(f"/api/library/{KEY}/art/prompt", json=ask(c))
    assert again.status_code == 409 and again.json()["code"] == "has-face"
    # undo takes out exactly the face drawn
    assert c.post(f"/api/library/{KEY}/undo/{d2.json()['undo']}").status_code == 200
    assert json.loads((c.data_dir / "art" / c.h2 / "ink" / "art.json").read_text())["pictures"] == []


def test_a_redraw_keeps_the_facts_takes_no_note_and_answers_as_the_manifest_does(faces):
    c = faces
    a = c.post(f"/api/library/{KEY}/art/prompt", json=ask(c, finished=["one"])).json()
    bad = c.post(f"/api/library/{KEY}/art/draw", json={**ask(c, finished=["one"]), "prompt": a["prompt"] + " She has a golden scar."})
    assert bad.status_code == 422 and bad.json()["code"] == "bad-prompt"
    refs = c.post(f"/api/library/{KEY}/art/draw", json={**ask(c, finished=["one"]), "refs": [{"sha": "0" * 64}]})
    assert refs.status_code == 422 and refs.json()["code"] == "bad-refs"
    rec = c.post(f"/api/library/{KEY}/art/draw", json={**ask(c, finished=["one"]), "prompt": a["prompt"]}).json()
    url = f"/api/library/{ONE}/art/{rec['id']}/redraw"
    for body, code in (({"note": "A jagged scar.", "p": "b1a9"}, "bad-note"), ({}, "bad-position")):
        r = c.post(url, json=body)
        assert r.status_code == 422 and r.json()["code"] == code
    assert c.post(url, json={"p": "b1a2"}).status_code == 404                   # its anchor is b1a5: not reached
    r = c.post(url, json={"p": "b1a9", "finished": []})
    assert r.status_code == 200, r.text
    assert r.json()["kind"] == "face" and r.json()["replaces"] == rec["id"] and len(r.json()["faceFacts"]) == 1
    stored = json.loads((c.data_dir / "art" / c.h1 / "ink" / "art.json").read_text())["pictures"]
    assert stored and all(x["faceFacts"] == [{"item": "b1bk.mira.portrait-1", "book": "one", "text": FIRST}] for x in stored)


def test_redraw_and_fix_replies_hold_back_sentences_and_words_like_the_manifest(faces):
    c = faces
    second_face(c)
    first_face(c)
    got = c.post(f"/api/library/{KEY}/art/p0000f002/redraw", json={"p": "a9", "finished": []}).json()
    assert [x["text"] for x in got["faceFacts"]] == [LATER] and "prompt" not in got and "sources" not in got
    new = got["id"]
    r = c.post(f"/api/library/{KEY}/art/{new}/fix", json={"faults": [{"what": "a hand"}], "note": "a scar", "p": "a9"})
    assert r.status_code == 422 and r.json()["code"] == "bad-note"
    r = c.post(f"/api/library/{KEY}/art/{new}/fix", json={"faults": [{"what": "an extra hand"}], "p": "a9", "finished": []})
    assert r.status_code == 200, r.text
    assert [x["text"] for x in r.json()["faceFacts"]] == [LATER] and "prompt" not in r.json()


def test_the_manifest_never_sends_the_face_planning_caches(faces):
    c = faces
    r = c.post(f"/api/library/{ONE}/art/prompt", json=ask(c, p="b1a9"))
    assert r.status_code == 200, r.text
    folder = c.data_dir / "art" / c.h1 / "ink" / "art.json"
    assert json.loads(folder.read_text())["faceFacts"]                        # the cache is kept on the server
    m = manifest(c, key=ONE, p="b1a0")
    assert m.get("faceFacts", {}) == {} and m.get("faceNone", {}) == {}
    assert "b1bk.mira" not in json.dumps(m)


def test_every_face_route_needs_a_position(faces):
    c = faces
    for route in ("prompt", "draw", "soften"):
        body = {"kind": "face", "target": "mira", "style": "ink", "text": "x", "prompt": "x", "reason": "r"}
        r = c.post(f"/api/library/{KEY}/art/{route}", json=body)
        assert r.status_code == 422 and r.json()["code"] == "bad-position", route
    assert not c.text.systems.count(art.FACE_FACTS) and c.text.face_calls == 0


def test_the_face_routes_refuse_what_is_not_a_face_to_draw(faces):
    c = faces
    route = lambda **kw: c.post(f"/api/library/{KEY}/art/prompt", json=ask(c, **kw))   # noqa: E731
    r = route(target="mill")
    assert r.status_code == 422 and r.json()["code"] == "bad-kind"
    assert route(target="nobody").status_code == 404 and route(target="nobody").json()["code"] == "no-target"
    assert route(target="").json()["code"] == "bad-target"
    r = route(target="vesna")                                                # no sentence says how she looks
    assert r.status_code == 422 and r.json()["code"] == "no-face" and "generic" not in r.text
    assert not [p for p in c.text.systems if p == art.FACE_WRITER]            # no writer call, no generic face
    r = route(p="a0")                                                        # Mira has not appeared in this book at a0
    assert r.status_code == 422 and r.json()["code"] == "not-visible"
    assert route(p="a0", finished=["one"]).status_code == 200                # book one finished: her first face is safe
    assert route(p="nowhere").json()["code"] == "bad-position"
    r = c.post(f"/api/library/{KEY}/art/prompt", json={**ask(c), "kind": "faces"})
    assert r.status_code == 422 and r.json()["code"] == "bad-kind"


def test_a_refused_face_prompt_is_softened_only_from_the_servers_own_text_and_drawn_as_it(faces):
    c = faces
    a = c.post(f"/api/library/{KEY}/art/prompt", json=ask(c, finished=["one"])).json()
    forged = c.post(f"/api/library/{KEY}/art/soften", json={**ask(c, finished=["one"]), "text": a["prompt"] + " A deep scar.", "reason": "blocked"})
    assert forged.status_code == 422 and forged.json()["code"] == "bad-prompt"
    r = c.post(f"/api/library/{KEY}/art/soften", json={**ask(c, finished=["one"]), "text": a["prompt"], "reason": "blocked"})
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["kind"] == "face" and s["textHash"] == c.h1 and s["anchor"] == "b1a5"
    other = c.post(f"/api/library/{KEY}/art/draw", json={**ask(c, finished=["one"]), "softened": True, "prompt": "Something else."})
    assert other.status_code == 422 and other.json()["code"] == "bad-prompt"
    ok = c.post(f"/api/library/{KEY}/art/draw", json={**ask(c, finished=["one"]), "softened": True})
    assert ok.status_code == 200, ok.text
    none = c.post(f"/api/library/{KEY}/art/draw", json={**ask(c, p="a9", target="mira", finished=["one"]), "softened": True})
    assert none.status_code in (409, 422)


# ---- the estimate and the run


def test_the_estimate_counts_and_prices_the_cast_faces(env):
    env.key()
    q = {"key": KEY, "style": "ink", "level": "none", "portraits": "none", "build": 1}
    zero = env.c.get("/api/art/estimate", params=q).json()
    assert zero["faces"] == 0 and zero["newFaces"] == 0 and zero["pictures"] == 0 and "faces" not in zero["planned"]
    got = env.c.get("/api/art/estimate", params={**q, "faces": "cast"}).json()
    assert got["faces"] == got["newFaces"] >= 1 and got["pictures"] == got["newFaces"] and got["planned"]["faces"] == got["faces"]
    each = llm.image_price("gemini", GeminiFake.name, "standard", "portrait")
    assert got["price"] == round(got["newFaces"] * each, 4) and got["picturesMax"] >= got["pictures"]
    assert env.c.get("/api/art/estimate", params={**q, "faces": "none"}).json()["faces"] == 0
    assert env.c.get("/api/art/estimate", params={**q, "faces": "everyone"}).status_code == 422
    held = env.c.get("/api/art/estimate", params={"key": KEY, "style": "ink", "level": "none", "portraits": "none", "faces": "cast",
                                                  "p": "a1"}).json()
    assert held["faces"] == 0 and held["newFaces"] == 0                      # cast not met yet: no count


def test_the_art_config_takes_faces():
    cfg = jobs_mod.art_config
    base = {"style": "ink", "cap": 10, "level": "none", "portraits": False}
    assert cfg({"style": "ink", "cap": 10})["faces"] is False
    assert cfg({**base, "faces": "cast"})["faces"] == "cast" and cfg({**base, "faces": "all"})["faces"] == "all"
    assert cfg({**base, "faces": True})["faces"] == "cast"
    assert cfg({**base, "level": "main", "faces": False})["faces"] is False
    assert cfg(cfg({**base, "faces": "cast"}))["faces"] == "cast"            # a resume reads it back
    for bad in ("none", "everyone", 3, ["mira"]):
        with pytest.raises(ValueError, match="faces"):
            cfg({**base, "faces": bad})
    with pytest.raises(ValueError, match="Choose chapters or portraits"):
        cfg(base)
    with pytest.raises(ValueError, match="faces"):
        cfg({**base, "faces": "cast", "entities": ["mira"]})


def test_a_run_draws_the_cast_faces_first_and_files_them_with_their_facts(env):
    env.key()
    job = run_set(env, level="none", portraits=False, faces="cast")
    assert job["status"] == "done", job
    pics = json.loads((env.data / "art" / env.hash / "ink" / "art.json").read_text())["pictures"]
    faces_ = [p for p in pics if p["kind"] == "face"]
    assert {p["target"] for p in faces_} == {"mira"} and all(p["faceFacts"] and p["inherits"] == [] and not p.get("partial") for p in faces_)
    assert not [p for p in pics if p["kind"] != "face"]
    m = env.c.get(f"/api/library/{KEY}/art", params={"style": "ink", "finished": "all", "p": 1}).json()
    assert {p["id"] for p in m["pictures"] if p["kind"] == "face"} == {p["id"] for p in faces_}


def test_the_face_gate_vectors_shared_with_the_browser():
    """tests/fixtures/face_gate.json is read by tests/js/run_artgate.mjs too: both sides agree on every case."""
    import json
    from pathlib import Path
    from lorekeeper import shown
    data = json.loads((Path(__file__).parent / "fixtures" / "face_gate.json").read_text("utf-8"))
    firsts = shown.first_appearances(data["doc"], data["ords"])
    for c in data["cases"]:
        got = shown.face_shown(c["rec"], here=c["here"], ords=data["ords"], firsts=firsts, position=c["position"],
                               whole=c["whole"], book_finished=c["bookFinished"])
        assert got is c["expect"], c["name"]
