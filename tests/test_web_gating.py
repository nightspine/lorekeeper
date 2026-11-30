"""The server holds back what lies past the reader's position (SPEC §7.5): the art manifest and picture files, chapter
titles on every route that names chapters, and the held reading position they fall back on.

Millbrook (tests/test_web_art.py) has two chapters, "Chapter One" (blocks 0-6) and "Chapter Two" (blocks 7-13). A reader
at 20% is in Chapter One, so Chapter Two, its pictures and everything that names it lie ahead."""

import json
import stat

import pytest

pytest.importorskip("fastapi")

from .test_web_art import KEY, env, run_set, short_world  # noqa: E402,F401

AHEAD = "Chapter Two"


def art(e, query="", style="ink"):
    r = e.c.get(f"/api/library/{KEY}/art?style={style}{query}")
    assert r.status_code == 200, r.text
    return r


@pytest.fixture
def drawn(env):
    env.key()
    run_set(env, portraits="all")
    return env


def test_the_manifest_holds_back_pictures_past_the_position(drawn):
    whole = art(drawn, "&p=1").json()
    assert len(whole["pictures"]) >= 3
    ahead = {r["id"] for r in whole["pictures"] if r["target"] == AHEAD}
    assert ahead
    early = art(drawn, "&p=0.45")
    got = early.json()
    ids = {r["id"] for r in got["pictures"]}
    assert ids and ids < {r["id"] for r in whole["pictures"]} and not ids & ahead
    # the raw body: no hidden picture's id, prompt or chapter title, and no count or total that includes it
    hidden = [r for r in whole["pictures"] if r["id"] not in ids]
    shown_prompts = {r["prompt"] for r in got["pictures"]}
    for r in hidden:
        assert r["id"] not in early.text
        if r["prompt"] not in shown_prompts:       # a frame every portrait shares may well be on screen
            assert r["prompt"] not in early.text
    assert AHEAD not in early.text
    assert got["styles"][0]["pictures"] == len(ids) and "size" not in got and got["cost"] != whole["cost"]
    assert got["screened"] == {} or AHEAD not in got["screened"]


def test_finished_all_and_the_end_of_the_book_show_everything(drawn):
    whole = art(drawn, "&p=1").json()
    for q in ("&finished=all", "&p=0.1&finished=all"):
        got = art(drawn, q).json()
        assert [r["id"] for r in got["pictures"]] == [r["id"] for r in whole["pictures"]] and got["size"] > 0


def test_a_moved_back_position_hides_pictures_again(drawn):
    far = {r["id"] for r in art(drawn, "&p=1").json()["pictures"]}
    near = {r["id"] for r in art(drawn, "&p=0.45").json()["pictures"]}
    assert near < far


def test_no_position_serves_the_pictures_and_hides_chapter_names(drawn):
    r = art(drawn)
    assert len(r.json()["pictures"]) == len(art(drawn, "&p=1").json()["pictures"])
    assert AHEAD not in r.text and "Chapter One" not in r.text


def test_the_held_position_is_used_when_the_request_has_none(drawn):
    assert drawn.c.put(f"/api/library/{KEY}/reading", json={"p": 0.45, "finished": []}).status_code == 200
    held = {r["id"] for r in art(drawn).json()["pictures"]}
    assert held == {r["id"] for r in art(drawn, "&p=0.45").json()["pictures"]}
    assert AHEAD not in art(drawn).text
    # the request's own position wins
    assert {r["id"] for r in art(drawn, "&p=1").json()["pictures"]} > held
    # moving back is reported too
    drawn.c.put(f"/api/library/{KEY}/reading", json={"p": 1, "finished": []})
    assert {r["id"] for r in art(drawn).json()["pictures"]} > held
    # a held position never moves the Reader: the Book Orbit route is untouched
    assert drawn.c.get(f"/api/library/{KEY}/position").json()["synced"] is False


def test_a_picture_file_past_the_position_is_404(drawn):
    whole = art(drawn, "&p=1").json()
    ahead = next(r for r in whole["pictures"] if r["target"] == AHEAD)
    seen = next(r for r in art(drawn, "&p=0.45").json()["pictures"])
    url = f"/api/art/{drawn.hash}/{whole['slug']}"
    assert drawn.c.get(f"{url}/{ahead['id']}?p=0.45").status_code == 404
    assert drawn.c.get(f"{url}/{ahead['id']}?p=0.45&w=320").status_code == 404
    assert drawn.c.get(f"{url}/{ahead['id']}?p=1").status_code == 200
    assert drawn.c.get(f"{url}/{ahead['id']}?finished=all").status_code == 200
    r = drawn.c.get(f"{url}/{seen['id']}?p=0.45")
    assert r.status_code == 200 and "immutable" in r.headers["cache-control"]
    # no position: served, the id is a content hash
    assert drawn.c.get(f"{url}/{ahead['id']}").status_code == 200
    drawn.c.put(f"/api/library/{KEY}/reading", json={"p": 0.45, "finished": []})
    assert drawn.c.get(f"{url}/{ahead['id']}").status_code == 404


def test_the_chapter_map_names_unread_chapters_by_number(env):
    r = env.c.get(f"/api/library/{KEY}/read/toc?p=0.2")
    rows = r.json()["chapters"]
    assert AHEAD not in r.text and rows[0]["title"] == "Chapter One" and rows[1]["title"] in ("Chapter 2", "Section 2")
    assert [c["firstSeq"] for c in rows] == [0, 7] and all("words" in c for c in rows)
    assert env.c.get(f"/api/library/{KEY}/read/toc?p=1").json()["chapters"][1]["title"] == AHEAD
    assert env.c.get(f"/api/library/{KEY}/read/toc?finished=all").json()["chapters"][1]["title"] == AHEAD
    none = env.c.get(f"/api/library/{KEY}/read/toc")
    assert "Chapter One" not in none.text and AHEAD not in none.text


def test_the_edition_names_unread_chapters_and_the_build_tool_gets_titles(env):
    h = env.hash
    r = env.c.get(f"/api/editions/{h}?p=0.2&i={KEY}")
    assert AHEAD not in r.text and r.json()["chapters"][0]["title"] == "Chapter One"
    assert r.json()["blockWords"]
    assert env.c.get(f"/api/editions/{h}?build=1").json()["chapters"][1]["title"] == AHEAD
    assert AHEAD not in env.c.get(f"/api/editions/{h}").text
    env.c.put(f"/api/library/{KEY}/reading", json={"p": 1, "finished": []})
    assert env.c.get(f"/api/editions/{h}").json()["chapters"][1]["title"] == AHEAD


def test_the_estimate_rows_hide_unread_titles_unless_the_build_tool_asks(drawn):
    q = f"/api/art/estimate?key={KEY}&style=ink&level=all"
    r = drawn.c.get(q + "&p=0.45")
    assert AHEAD not in r.text
    rows = r.json()["chapters"]
    assert rows[0]["title"] == "Chapter One" and rows[-1]["title"] is None and rows[-1]["reached"] is False
    assert AHEAD in drawn.c.get(q + "&build=1").text
    assert AHEAD not in drawn.c.get(q).text


def test_the_catalog_book_names_unread_sections(env, tmp_path):
    from .test_generate import make_epub
    path = make_epub(tmp_path / "upload.epub", title="Uploaded Tale")
    r = env.c.post("/api/books", files={"file": ("upload.epub", path.read_bytes(), "application/epub+zip")})
    assert r.status_code == 200, r.text
    key = next(b["key"] for b in env.c.get("/api/catalog").json()["books"] if b.get("localId") == r.json()["id"])
    full = env.c.get(f"/api/catalog/books/{key}?build=1").json()
    assert [c["title"] for c in full["chapters"]] == ["Chapter One", "Chapter Two"]
    for q in ("", "?p=0.2"):
        got = env.c.get(f"/api/catalog/books/{key}{q}")
        assert "Chapter Two" not in got.text and got.json()["chapters"][1]["start"] == full["chapters"][1]["start"]
    assert env.c.get(f"/api/catalog/books/{key}?finished=all").json()["chapters"][1]["title"] == "Chapter Two"


# ---- the reading store

def test_reading_needs_the_csrf_header_a_real_index_and_a_good_body(env):
    from fastapi.testclient import TestClient
    bare = TestClient(env.c.app)
    assert bare.put(f"/api/library/{KEY}/reading", json={"p": 0.5}).status_code == 403
    assert env.c.put("/api/library/nope/reading", json={"p": 0.5}).status_code == 404
    for body in ({"p": 2}, {"p": -0.1}, {"p": True}, {"p": "0.5"}, {}, {"p": 0.5, "finished": "all"},
                 {"p": 0.5, "finished": [1]}):
        assert env.c.put(f"/api/library/{KEY}/reading", json=body).status_code == 422, body


def test_reading_is_stored_per_user_in_a_0600_file_written_atomically(env):
    assert env.c.put(f"/api/library/{KEY}/reading", json={"p": 0.25, "finished": ["one", "all"]}).status_code == 200
    f = env.data / "reading.json"
    assert stat.S_IMODE(f.stat().st_mode) == 0o600 and not list(env.data.glob("reading.tmp"))
    data = json.loads(f.read_text())
    (user, mine), = data["users"].items()
    assert mine[KEY]["p"] == 0.25 and mine[KEY]["finished"] == ["one", "all"] and mine[KEY]["at"] > 0
    from lorekeeper.web.reading import Readings
    r = Readings(f)
    assert r.get("someone else", KEY) is None and r.get(user, KEY)["p"] == 0.25
    r.put("someone else", KEY, 0.9, [])
    assert r.get(user, KEY)["p"] == 0.25 and r.get("someone else", KEY)["p"] == 0.9


def test_a_garbled_store_reads_as_nothing_held(tmp_path):
    from lorekeeper.web.reading import Readings
    f = tmp_path / "reading.json"
    f.write_text("{not json")
    r = Readings(f)
    assert r.get("u", "k") is None
    r.put("u", "k", 0.5, [])
    assert r.get("u", "k")["p"] == 0.5
    f.write_text(json.dumps({"users": {"u": {"k": {"p": 7}}}}))
    assert r.get("u", "k") is None


# ---- runs

def test_a_runs_log_names_unread_chapters_by_number(drawn):
    done = drawn.c.get("/api/jobs").json()
    job = next(j for j in done if j["kind"] == "art")
    jid = job["id"]
    ev = drawn.jobs.events[jid]
    drawn.jobs.events[jid].append({"type": "log", "line": f"drawing the plate for {AHEAD}", "n": len(ev)})
    drawn.jobs.jobs[jid].error = f"stopped in {AHEAD}"
    masked = drawn.c.get(f"/api/jobs/{jid}")
    assert AHEAD not in masked.text
    assert drawn.c.get(f"/api/jobs/{jid}?finished=all").json()["error"] == f"stopped in {AHEAD}"
    assert drawn.c.get(f"/api/jobs/{jid}?p=1").json()["error"] == f"stopped in {AHEAD}"
    assert AHEAD not in drawn.c.get("/api/jobs").text
    assert any(AHEAD in (j["error"] or "") for j in drawn.c.get(f"/api/jobs?read={KEY}").json())
    # the event stream hides the names too (SSE: read the lines already there)
    with drawn.c.stream("GET", f"/api/jobs/{jid}/events") as r:
        lines = []
        for line in r.iter_lines():
            lines.append(line)
            if any(f"drawing the plate for" in x for x in lines):
                break
    assert AHEAD not in "".join(lines) and "drawing the plate for Chapter 2" in "".join(lines)
    with drawn.c.stream("GET", f"/api/jobs/{jid}/events?finished=all") as r:
        got = []
        for line in r.iter_lines():
            got.append(line)
            if "drawing the plate for" in line:
                break
    assert f"drawing the plate for {AHEAD}" in "".join(got)


def test_a_known_position_hides_the_totals_of_a_run(drawn):
    jid = next(j["id"] for j in drawn.c.get("/api/jobs").json() if j["kind"] == "art")
    drawn.jobs.events[jid].append({"type": "art", "done": 2, "total": 6, "cost": 0.3, "n": len(drawn.jobs.events[jid])})
    drawn.jobs.events[jid].append({"type": "log", "line": "[3/12] drawing", "n": len(drawn.jobs.events[jid])})
    plain = drawn.c.get(f"/api/jobs/{jid}").json()
    assert plain["progress"]["art"] == [6, 6] and plain["report"]["art"]["drawn"] == 6      # no position: as before
    known = drawn.c.get(f"/api/jobs/{jid}?p=0.45").json()
    assert known["progress"]["art"] == [6] and "drawn" not in known["report"]["art"]
    whole = drawn.c.get(f"/api/jobs/{jid}?p=1").json()
    assert whole["progress"]["art"] == [6]       # a position short of the book's end is not the book read; p=1 is only the frontier
    done = drawn.c.get(f"/api/jobs/{jid}?finished=all").json()
    assert done["progress"]["art"] == [6, 6] and done["report"]["art"]["drawn"] == 6
    with drawn.c.stream("GET", f"/api/jobs/{jid}/events?p=0.45") as r:
        text = ""
        for line in r.iter_lines():
            text += line
            if "[3]" in line or "[3/12]" in line:
                break
    assert "[3] drawing" in text and '"total"' not in text
