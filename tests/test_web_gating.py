"""The server holds back what lies past the reader's position (SPEC §7.5): the art manifest and picture files, chapter
titles on every route that names chapters, and the held reading position they fall back on.

Millbrook (tests/test_web_art.py) has two chapters, "Chapter One" (blocks 0-6) and "Chapter Two" (blocks 7-13). A reader
at 20% is in Chapter One, so Chapter Two, its pictures and everything that names it lie ahead."""

import json
import math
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
    # At the chapter's very start, as the Reader sends it (floored to 6 decimals, a hair short of the block), the
    # chapter just entered is named; a few words before it, it is not.
    rows = env.c.get(f"/api/library/{KEY}/read/toc?finished=all").json()["chapters"]
    total = sum(c["words"] for c in rows)
    start = rows[0]["words"] / total
    floored = math.floor(start * 1e6) / 1e6
    assert floored < start
    assert env.c.get(f"/api/library/{KEY}/read/toc?p={floored}").json()["chapters"][1]["title"] == AHEAD
    before = (rows[0]["words"] - 3) / total
    assert env.c.get(f"/api/library/{KEY}/read/toc?p={before:.6f}").json()["chapters"][1]["title"] != AHEAD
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

def sse(c, url, last_n):
    """The events of a run's stream, up to the one numbered `last_n`: (raw text, list of events)."""
    raw, evs = [], []
    with c.stream("GET", url) as r:
        for line in r.iter_lines():
            raw.append(line)
            if line.startswith("data:"):
                evs.append(json.loads(line[5:]))
                if evs[-1]["n"] >= last_n:
                    break
    return "\n".join(raw), evs


@pytest.fixture
def run(drawn):
    """The pictures run, with events and fields a later chunk would carry: a recap, a fact, a plate's id in a log line."""
    job = next(j for j in drawn.c.get("/api/jobs").json() if j["kind"] == "art")
    jid = job["id"]
    ev = drawn.jobs.events[jid]
    plate = next(r for r in art(drawn, "&p=1").json()["pictures"] if r["target"] == AHEAD)
    extra = [{"type": "recap", "text": "ZEBRA recap of the later chapter", "chapter": AHEAD},
             {"type": "chunk_done", "index": 1, "chunks": 2, "seconds": 3.0, "added": ["QUOKKA fact"], "words": 10},
             {"type": "chunk", "index": 1, "chunks": 2, "chapter": AHEAD},
             {"type": "log", "line": f"drew plate {AHEAD} ({plate['id']}, $0.040)"},
             {"type": "log", "line": "[2/2] " + AHEAD},
             {"type": "log", "line": "LAST"}]
    for e in extra:
        ev.append({"n": len(ev), "t": "now", **e})
    j = drawn.jobs.jobs[jid]
    j.error = f"stopped in {AHEAD}"
    j.progress = {**j.progress, "chapter": AHEAD, "summary": "OKAPI summary"}
    j.report = {**(j.report or {}), "rejected": [{"text": "NARWHAL claim"}], "unsure": ["TAPIR"]}
    drawn.plate = plate
    return jid


SECRETS = ("ZEBRA", "QUOKKA", "OKAPI", "NARWHAL", "TAPIR", AHEAD)


def test_a_run_carries_no_index_content_unless_the_book_is_read(drawn, run):
    jid = run
    for q in ("", "?p=0.45", "?p=1"):
        body = drawn.c.get(f"/api/jobs/{jid}{q}").text
        assert not any(x in body for x in (SECRETS[:-1] if q == "?p=1" else SECRETS)), q   # at p=1 the chapter is reached
        assert drawn.plate["id"] not in body
    text, _ = sse(drawn.c, f"/api/jobs/{jid}/events?p=0.45", len(drawn.jobs.events[jid]) - 1)
    assert not any(x in text for x in SECRETS) and drawn.plate["id"] not in text


def test_the_events_hide_text_but_keep_numbers_and_names(drawn, run):
    jid = run
    _, evs = sse(drawn.c, f"/api/jobs/{jid}/events?p=0.45", len(drawn.jobs.events[jid]) - 1)
    assert len(evs) == len(drawn.jobs.events[jid])                      # one for one: the stream's `after` still counts
    by = {e["n"]: e for e in evs}
    n = len(evs)
    assert by[n - 6]["type"] == "recap" and "text" not in by[n - 6] and by[n - 6]["chapter"] == "Chapter 2"
    assert "added" not in by[n - 5] and by[n - 5]["index"] == 1 and by[n - 5]["seconds"] == 3.0
    assert by[n - 3]["line"] is None and by[n - 1]["line"] is None
    assert by[n - 2]["line"] == "[2] Chapter 2"


def test_a_run_is_whole_when_the_book_is_read(drawn, run):
    jid = run
    one = drawn.c.get(f"/api/jobs/{jid}?finished=all").json()
    assert one["error"] == f"stopped in {AHEAD}" and one["progress"]["summary"] == "OKAPI summary"
    assert one["report"]["rejected"] == [{"text": "NARWHAL claim"}]
    listed = next(j for j in drawn.c.get(f"/api/jobs?read={KEY}").json() if j["id"] == jid)
    assert listed["progress"]["summary"] == "OKAPI summary"
    assert drawn.c.get("/api/jobs").json()[0]["progress"].get("summary") is None
    # a bare position or finished on the list opens nothing
    for q in ("?finished=all", "?p=1", "?p=0.9&finished=all"):
        assert not any(x in drawn.c.get("/api/jobs" + q).text for x in ("OKAPI", "NARWHAL")), q


def test_without_a_book_file_a_run_names_no_chapter(drawn, run):
    jid = run
    drawn.jobs.jobs[jid].book_id = "gone"
    drawn.jobs.jobs[jid].config["index_key"] = "nope"
    body = drawn.c.get(f"/api/jobs/{jid}?p=0.1").json()
    assert "chapter" not in body["progress"] and AHEAD not in json.dumps(body) and "OKAPI" not in json.dumps(body)


def test_the_estimate_has_no_counts_past_the_position(drawn):
    q = f"/api/art/estimate?key={KEY}&style=ink&level=all"
    got = drawn.c.get(q + "&p=0.45").json()
    last = got["chapters"][-1]
    assert last == {"n": last["n"], "number": last["number"], "reached": False, "title": None}
    whole = drawn.c.get(q + "&build=1").json()
    assert got["planned"]["plates"] < whole["planned"]["plates"] and got["portraits"] == 0 and got["price"] <= whole["price"]
    assert got["plates"] == sum(c["pictures"] for c in got["chapters"] if c["reached"])


def test_structured_names_replace_short_titles_and_styles_leak_nothing(drawn):
    got = art(drawn, "&p=0.45").json()
    row = got["styles"][0]
    assert row["pictures"] == len(got["pictures"]) and "cost" not in row and "bytes" not in row
    assert "cost" in art(drawn, "&p=0.45").json()      # recomputed from what shows, always present
    whole = art(drawn, "&finished=all").json()["styles"][0]
    assert whole["cost"] and whole["bytes"]


def test_a_picture_served_by_a_held_position_is_not_kept(drawn):
    whole = art(drawn, "&p=1").json()
    seen = art(drawn, "&p=0.45").json()["pictures"][0]
    url = f"/api/art/{drawn.hash}/{whole['slug']}/{seen['id']}"
    drawn.c.put(f"/api/library/{KEY}/reading", json={"p": 0.45, "finished": []})
    assert drawn.c.get(url).headers["cache-control"] == "private, no-cache"
    assert "immutable" in drawn.c.get(url + "?p=0.45").headers["cache-control"]


def test_the_read_route_names_unread_chapters_by_number(env):
    r = env.c.get(f"/api/library/{KEY}/read?chapter=1&p=0.2")
    assert AHEAD not in r.text and r.json()["next"]["title"] in ("Chapter 2", "Section 2")
    r = env.c.get(f"/api/library/{KEY}/read?chapter=2&p=0.2")
    assert r.json()["chapter"]["title"] != AHEAD and r.json()["blocks"]
    assert env.c.get(f"/api/library/{KEY}/read?chapter=2&finished=all").json()["chapter"]["title"] == AHEAD


def test_a_removed_index_forgets_its_held_position(tmp_path):
    from lorekeeper.web.reading import Readings
    r = Readings(tmp_path / "reading.json")
    r.put("u", "k", 0.5, [])
    r.put("u", "other", 0.2, [])
    r.forget("k")
    assert r.get("u", "k") is None and r.get("u", "other")["p"] == 0.2


# ---- round 3: every free-text path of a run is closed

def test_reason_is_kept_only_as_one_of_the_runs_own_codes(drawn, run):
    jid = run
    ev = drawn.jobs.events[jid]
    ev.append({"n": len(ev), "t": "now", "type": "stopped", "reason": "no-key", "provider": "gemini"})
    ev.append({"n": len(ev), "t": "now", "type": "note", "reason": "name in the text: RENFIELD"})
    j = drawn.jobs.jobs[jid]
    j.report = {**(j.report or {}), "art": {**j.report["art"], "reasons": [{"target": "x", "reason": "refused: provider declined (ZEBRA)"}],
                                             "skipped": {"dropped: name in prompt (RENFIELD)": 1}}}
    body = drawn.c.get(f"/api/jobs/{jid}?p=0.1").text
    assert "RENFIELD" not in body and "ZEBRA" not in body and "declined" not in body
    text, evs = sse(drawn.c, f"/api/jobs/{jid}/events?p=0.1", len(ev) - 1)
    assert "RENFIELD" not in text and evs[-2]["reason"] == "no-key" and "reason" not in evs[-1]
    whole = drawn.c.get(f"/api/jobs/{jid}?finished=all").text
    assert "RENFIELD" in whole and "ZEBRA" in whole


def test_with_no_book_file_a_known_position_still_holds_the_totals(drawn, run):
    jid = run
    j = drawn.jobs.jobs[jid]
    j.book_id, j.config["index_key"] = "gone", "nope"
    j.progress = {**j.progress, "art": [3, 9], "total": 9, "chunks": 4, "cost": 1.2}
    body = drawn.c.get(f"/api/jobs/{jid}?p=0.1").json()
    assert body["progress"]["art"] == [3] and "total" not in body["progress"] and "chunks" not in body["progress"]
    assert "cost" not in body["progress"] and "drawn" not in body["report"]["art"]
    assert drawn.c.get(f"/api/jobs/{jid}").json()["progress"]["art"] == [3, 9]      # no position: as before


def test_an_error_is_a_generic_sentence_unless_the_book_is_read(drawn, run):
    jid = run
    drawn.jobs.jobs[jid].error = "KeyError: 'RENFIELD in Chapter Two'"
    ev = drawn.jobs.events[jid]
    ev.append({"n": len(ev), "t": "now", "type": "failed", "error": "KeyError: 'RENFIELD'", "trace": "RENFIELD"})
    for q in ("", "?p=0.1"):
        got = drawn.c.get(f"/api/jobs/{jid}{q}").json()
        assert got["error"] == "The run stopped with an error. Mark the book read to see it." and "RENFIELD" not in json.dumps(got)
    text, _ = sse(drawn.c, f"/api/jobs/{jid}/events", len(ev) - 1)
    assert "RENFIELD" not in text and "The run stopped" in text
    assert "RENFIELD" in drawn.c.get(f"/api/jobs/{jid}?finished=all").json()["error"]
    # the no-key object names only a provider and is kept
    drawn.jobs.jobs[jid].report = {"noKey": {"provider": "gemini", "what": "an image key"}}
    assert drawn.c.get(f"/api/jobs/{jid}").json()["report"]["noKey"]["provider"] == "gemini"


def test_a_bracket_line_is_kept_only_when_the_rest_is_exactly_a_chapter_title(drawn, run):
    jid = run
    ev = drawn.jobs.events[jid]
    for line in ("[4] drew plate PICTUREID for the stranger", "[5] Chapter One", "[6] Chapter One, and RENFIELD"):
        ev.append({"n": len(ev), "t": "now", "type": "log", "line": line})
    _, evs = sse(drawn.c, f"/api/jobs/{jid}/events?p=0.45", len(ev) - 1)
    assert [e["line"] for e in evs[-3:]] == [None, "[5] Chapter One", None]


def test_stop_and_resume_replies_honour_read_and_finished(drawn, run):
    jid = run
    drawn.jobs.jobs[jid].error = "RENFIELD"
    for verb in ("stop", "resume"):
        plain = drawn.c.post(f"/api/jobs/{jid}/{verb}")
        if plain.status_code == 200:
            assert "RENFIELD" not in plain.text
            assert "RENFIELD" in drawn.c.post(f"/api/jobs/{jid}/{verb}?finished=all").text
            assert "RENFIELD" in drawn.c.post(f"/api/jobs/{jid}/{verb}", json={"read": KEY}).text


def test_the_estimate_counts_only_what_lies_at_or_before_the_position(drawn):
    q = f"/api/art/estimate?key={KEY}&style=ink&level=all"
    early = {r["n"]: r for r in drawn.c.get(q + "&p=0.45").json()["chapters"]}
    late = {r["n"]: r for r in drawn.c.get(q + "&p=0.55").json()["chapters"]}
    whole = {r["n"]: r for r in drawn.c.get(q + "&build=1").json()["chapters"]}
    assert early[2] == {"n": 2, "number": early[2]["number"], "reached": False, "title": None}
    assert late[2]["reached"] and late[2]["events"] == 0 and late[2]["pictures"] == 0 < whole[2]["pictures"]
    assert late[1]["events"] <= whole[1]["events"]
    # the price follows what shows
    assert drawn.c.get(q + "&p=0.55").json()["price"] <= drawn.c.get(q + "&build=1").json()["price"]


def test_the_config_of_a_run_has_no_target_ids_unless_the_book_is_read(drawn, run):
    jid = run
    j = drawn.jobs.jobs[jid]
    j.config["art"] = {**j.config["art"], "entities": ["mira"], "until": {"p": "a5"}, "finished": ["one"], "chapters": [1]}
    j.config["entities"] = ["mira"]
    got = drawn.c.get(f"/api/jobs/{jid}").json()["config"]
    assert "entities" not in got and not {"entities", "until", "finished"} & set(got["art"]) and got["art"]["chapters"] == [1]
    assert drawn.c.get(f"/api/jobs/{jid}?finished=all").json()["config"]["art"]["entities"] == ["mira"]


def test_the_uploaded_books_name_unread_sections_unless_the_build_form_asks(env, tmp_path):
    from .test_generate import make_epub
    path = make_epub(tmp_path / "upload2.epub", title="Another Tale")
    assert env.c.post("/api/books", files={"file": ("u.epub", path.read_bytes(), "application/epub+zip")}).status_code == 200
    plain = env.c.get("/api/books")
    assert "Chapter Two" not in plain.text and plain.json()[0]["chapters"][1]["start"] > 0
    assert [c["title"] for c in env.c.get("/api/books?build=1").json()[0]["chapters"]] == ["Chapter One", "Chapter Two"]
    assert env.c.get("/api/books?finished=all").json()[0]["chapters"][1]["title"] == "Chapter Two"


def test_the_catalog_runs_follow_the_request_position(env, drawn, run, tmp_path):
    from .test_generate import make_epub
    path = make_epub(tmp_path / "u3.epub", title="Third Tale")
    bid = env.c.post("/api/books", files={"file": ("u.epub", path.read_bytes(), "application/epub+zip")}).json()["id"]
    key = next(b["key"] for b in env.c.get("/api/catalog").json()["books"] if b.get("localId") == bid)
    j = env.jobs.jobs[run]
    j.book_id = bid
    j.config["catalog_key"] = key
    j.progress = {**j.progress, "total": 9}
    runs = env.c.get(f"/api/catalog/books/{key}?p=0.1").json()["runs"]
    assert runs and "total" not in runs[0]["progress"]
    assert env.c.get(f"/api/catalog/books/{key}").json()["runs"][0]["progress"]["total"] == 9


# ---- round 4

def test_a_started_chapter_row_carries_only_what_lies_at_or_before_the_frontier(drawn):
    q = f"/api/art/estimate?key={KEY}&style=ink&level=all"
    for p in ("0.45", "0.55"):
        got = drawn.c.get(q + f"&p={p}").json()
        for r in got["chapters"]:
            keys = {"n", "number", "reached", "title", "events", "pictures"} if r["reached"] else {"n", "number", "reached", "title"}
            assert set(r) == keys, (p, r)       # no drawn, drawable, screened, chosen
    whole = drawn.c.get(q + "&build=1").json()
    one = drawn.c.get(q + "&p=0.55").json()["chapters"][0]
    assert one["pictures"] <= whole["chapters"][0]["pictures"] and set(whole["chapters"][0]) >= {"drawn", "drawable", "chosen"}
    # the entity path counts up to its own `until`, not the whole chapter
    until = [a["id"] for a in drawn.doc["anchors"]][1]
    got = drawn.c.get(f"/api/art/estimate?key={KEY}&style=ink&level=none&portraits=none&entities=mira&until={until}").json()
    assert all(set(r) <= {"n", "number", "reached", "title", "events", "pictures"} for r in got["chapters"])
    assert got["chapters"][0]["events"] < whole["chapters"][0]["events"]


def test_planned_and_the_price_sum_the_reached_moments_including_the_current_chapter(drawn):
    q = f"/api/art/estimate?key={KEY}&style=ink&level=all"
    got = drawn.c.get(q + "&p=0.55").json()
    assert got["planned"]["plates"] == sum(r["pictures"] for r in got["chapters"] if r["reached"]) == got["plates"]


def test_book_kind_why_is_sent_only_to_the_build_form(env, tmp_path):
    from .test_generate import make_epub
    path = make_epub(tmp_path / "why.epub", title="Why Tale")
    bid = env.c.post("/api/books", files={"file": ("u.epub", path.read_bytes(), "application/epub+zip")}).json()["id"]
    f = env.data / "books" / f"{bid}.json"
    meta = json.loads(f.read_text())
    meta["bookKind"] = {"detected": "self-help", "basis": "subjects", "why": "Lesson 9: Renfield's Grave"}
    f.write_text(json.dumps(meta))
    key = next(b["key"] for b in env.c.get("/api/catalog").json()["books"] if b.get("localId") == bid)
    for url in ("/api/books", "/api/catalog", f"/api/catalog/books/{key}", f"/api/editions/{env.hash}"):
        r = env.c.get(url + ("?p=0.1" if "?" not in url else ""))
        assert "Renfield" not in r.text, url
    assert "self-help" in env.c.get("/api/catalog").text
    for url in ("/api/books", f"/api/catalog/books/{key}"):
        assert "Renfield" in env.c.get(url + "?build=1").text, url
    assert "Renfield" in env.c.get("/api/catalog?build=1").text


def test_the_catalog_entrys_running_build_goes_through_the_run_gate(env, drawn, run, tmp_path):
    from .test_generate import make_epub
    path = make_epub(tmp_path / "run.epub", title="Run Tale")
    bid = env.c.post("/api/books", files={"file": ("u.epub", path.read_bytes(), "application/epub+zip")}).json()["id"]
    key = next(b["key"] for b in env.c.get("/api/catalog").json()["books"] if b.get("localId") == bid)
    j = env.jobs.jobs[run]
    j.book_id, j.status = bid, "running"
    j.progress = {"index": 1, "chunks": 4712, "chapter": "Chapter Two"}
    for url in ("/api/catalog", f"/api/catalog/books/{key}?p=0.1"):
        got = env.c.get(url)
        assert "4712" not in got.text and AHEAD not in got.text, url
    assert "4712" in env.c.get(f"/api/catalog/books/{key}?finished=all").text


def test_stage_counts_in_log_lines_go_when_a_position_is_known(drawn, run):
    jid = run
    ev = drawn.jobs.events[jid]
    for line in ("resuming: 7 chunks already done", "descriptions: 4711 written ($4711.00)", "book arcs: 12 written ($0.10)"):
        ev.append({"n": len(ev), "t": "now", "type": "log", "line": line})
    _, known = sse(drawn.c, f"/api/jobs/{jid}/events?p=0.45", len(ev) - 1)
    assert [e["line"] for e in known[-3:]] == ["resuming: chunks already done", "descriptions written", "book arcs written"]
    _, unknown = sse(drawn.c, f"/api/jobs/{jid}/events", len(ev) - 1)
    assert unknown[-2]["line"] == "descriptions: 4711 written ($4711.00)"


def test_a_restart_reason_is_kept_as_restarted(drawn, run):
    jid = run
    ev = drawn.jobs.events[jid]
    ev.append({"n": len(ev), "t": "now", "type": "queued", "resume": True, "reason": "server restarted"})
    _, evs = sse(drawn.c, f"/api/jobs/{jid}/events?p=0.45", len(ev) - 1)
    assert evs[-1]["reason"] == "restarted"
    assert sse(drawn.c, f"/api/jobs/{jid}/events?finished=all", len(ev) - 1)[1][-1]["reason"] == "server restarted"


# A JS float is up to 17 significant digits; the server takes any plain decimal position.
LONG = ("0.9534053744127404", "0.30000000000000004")


def _routes(e, pid, pic_url):
    return [
        f"/api/library/{KEY}/art?style=ink&p={{p}}",
        f"{pic_url}?p={{p}}",
        f"/api/library/{KEY}/art/{pid}/before?p={{p}}",
        f"/api/library/{KEY}/read/toc?p={{p}}",
        f"/api/library/{KEY}/read?chapter=1&p={{p}}",
        f"/api/editions/{e.hash}?p={{p}}&i={KEY}",
        f"/api/art/estimate?key={KEY}&style=ink&level=all&p={{p}}",
        f"/api/library/{KEY}/previews?p={{p}}",
        f"/api/catalog?p={{p}}",
        f"/api/catalog/books/{KEY}?p={{p}}",
    ]


@pytest.mark.parametrize("p", LONG)
def test_a_position_with_many_decimals_is_understood_on_every_route(drawn, p):
    whole = art(drawn, "&p=1").json()
    pic = whole["pictures"][0]
    pic_url = f"/api/art/{drawn.hash}/{whole['slug']}/{pic['id']}"
    rounded = f"{int(float(p) * 1e6) / 1e6:.6f}"
    for tmpl in _routes(drawn, pic["id"], pic_url):
        r = drawn.c.get(tmpl.format(p=p))
        assert r.status_code != 422, (tmpl, r.text)
        same = drawn.c.get(tmpl.format(p=rounded))
        assert r.status_code == same.status_code, tmpl      # gated exactly as the rounding would be
        if "/ink/p" not in tmpl and "/before" not in tmpl and "/previews" not in tmpl and "/catalog" not in tmpl:
            assert r.status_code == 200, (tmpl, r.status_code)
        if "art?" in tmpl or "toc" in tmpl or "/read?" in tmpl:
            assert r.json() == same.json(), tmpl


def test_a_long_position_gates_as_its_rounding_would(drawn):
    ids = lambda q: [r["id"] for r in art(drawn, q).json()["pictures"]]
    assert ids("&p=0.45000000000000001") == ids("&p=0.45")
    assert ids("&p=0.9534053744127404") == ids("&p=0.953405")


@pytest.mark.parametrize("bad", ("1e-3", "nan", "inf", "-0.1", "1.5", "0.5%20", "%200.5", "0.5e0", "%D9%A0.5", ".", "", "x" * 40,
                                 "0." + "5" * 40, "2", "01"))
def test_bad_positions_are_still_refused(drawn, bad):
    r = drawn.c.get(f"/api/library/{KEY}/read/toc?p={bad}")
    if bad == "":
        assert r.status_code == 200      # absent, as before
        return
    assert r.status_code == 422, bad
    assert r.json()["detail"] == "The position is not understood."


def test_plain_decimal_forms_are_accepted(drawn):
    for ok in ("0", "1", "1.0", "0.5", ".5", "0.", "0.000000000000000000001"):
        assert drawn.c.get(f"/api/library/{KEY}/read/toc?p={ok}").status_code == 200, ok


def test_decimal_position_never_rounds_up():
    from decimal import Decimal

    from lorekeeper.web.app import decimal_position
    for raw in ("0.9999999999999999", "0.49999999999999998", "0.30000000000000004", "0.9534053744127404"):
        v = decimal_position(raw)
        assert v is not None and Decimal(v) <= Decimal(raw), raw
    assert decimal_position("0.9999999999999999") < 1
    assert decimal_position("0.49999999999999998") < 0.5
    assert decimal_position("1") == 1 and decimal_position("1.0000000") == 1 and decimal_position("1.0000000000000001") is None


def test_a_position_just_below_the_end_does_not_send_the_last_block(drawn):
    ids = lambda q: [r["id"] for r in art(drawn, q).json()["pictures"]]
    assert ids("&p=0.9999999999999999") == ids("&p=0.999999")
