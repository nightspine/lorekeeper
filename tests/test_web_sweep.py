"""One sweep over every GET route of /api that carries book data (SPEC §7.5).

The fixture is Millbrook (tests/test_web_art.py): two chapters, "Chapter One" (blocks 0-6) and "Chapter Two", whose
stranger and Gabriel are first met in the second. It has two art sets (plates, portraits and a comic with panels, with
prompts, figures and references), a finished run, a running build with events and planted counts, an uploaded book and a
held reading position. At 45% of the book the reader is in chapter one, so the test fails when any reply, anywhere in its
JSON (keys, values, log lines) or SSE stream, holds a chapter title, a name, a picture id, a prompt or a planted count
that lies past it. With no position, or one the Reader reported, the same rules apply (with nothing known, every chapter
is unread).

Routes are taken from `app.routes`: a new GET route under /api fails the test until it is listed, either swept or exempt
with its reason. Exemptions are the spec's: the index document and series manifest (sent whole by design), the stored-files
inventory, `build=1` choosing screens, book text itself, and routes with no book data."""

import json
import re

import pytest

pytest.importorskip("fastapi")
from fastapi.routing import APIRoute  # noqa: E402

from lorekeeper.web import jobs as jobs_mod  # noqa: E402

from .test_generate import make_epub  # noqa: E402
from .test_web_art import GEMINI, KEY, env, run_set, series_env, short_world, wait_for  # noqa: E402,F401

EARLY = "0.45"                                   # inside chapter one, before its last anchor
SENTINELS = ("4711", "4712", "QUOKKA", "ZEBRA", "OKAPI")      # counts and sentences planted in the running build
PAST = ("Chapter Two", "Gabriel", "stranger", "storm", "gabriel", "panelwombat", "zephyr")      # a title and names first met past the position
UNREAD_ALL = ("Chapter One", "Chapter Two")


# Image routes whose hidden picture must answer 404 at an early position.
HIDDEN_IMAGES = {"/api/art/{text_hash}/{style}/{pid}", "/api/library/{key}/art/{pid}/before",
                 "/api/library/{key}/art/removed/{entry}/file", "/api/previews/{text_hash}/{provider}/{slug}"}

# Routes that are not swept, and why.
EXEMPT = {
    "/api/about": "version, no book data",
    "/api/auth/session": "sign-in state",
    "/api/claude": "provider status",
    "/api/providers": "provider status",
    "/api/ollama": "model server status",
    "/api/community": "community settings",
    "/api/community/books/{key}": "asks the registry for listings of a book the person owns (no index content from here)",
    "/api/community/preview/{digest_hex}": "a community index document, sent whole by design (§8.3)",
    "/api/community/share/{key}/bundle": "the index document and series manifest, sent whole by design",
    "/api/sources/bookorbit": "Book Orbit connection state",
    "/api/ask": "answers from the view at the asker's own position (tests/test_web_ask.py)",
    "/api/catalog/cover/{key}": "a cover image",
    "/api/art/{text_hash}/refs/{sha}": "the person's own uploaded picture",
    "/api/library/{key}/bookmarks": "the person's own bookmarks: a position and a note they typed, no book text",
    "/api/library": "the library summary: index documents' own summary fields (§7.5, the index is sent whole)",
    "/api/library/{key}": "the index document, sent whole by design (§8.3)",
    "/api/library/{key}/duplicates": "a view of the index document's entries for editing, which is the index itself",
    "/api/jobs/{job_id}/download": "the built index document",
    "/api/art": "the stored-files inventory: style, picture count and size per book (§7.5's second exception)",
    "/api/styles": "the shared style gallery: no book",
    "/api/styles/{slug}/reference": "a saved style's reference picture: no book",
    "/api/styles/{slug}/preview": "a saved style's preview picture, drawn from a sample scene: no book",
    "/api/library/{key}/book.epub": "the stored EPUB itself: book text, not gated, as the Read tab's text is not",
}


def urls(c, jid, bid, key, pid, q):    # `pid` is a hidden picture, `c.before_id` one a redraw replaced
    """What to ask of each swept route, `q` the position as a query string (starting with & or empty)."""
    h = c.hash
    return {
        "/api/art/estimate": [f"/api/art/estimate?key={KEY}&style=ink&level=all{q}"],
        "/api/art/{text_hash}/{style}/{pid}": [f"/api/art/{h}/ink/{pid}?x=1{q}", f"/api/art/{h}/ink/{pid}?w=320{q}"],
        "/api/books": [f"/api/books?x=1{q}"],
        "/api/catalog": ["/api/catalog"],
        "/api/catalog/books/{key}": [f"/api/catalog/books/{key}?x=1{q}"],
        "/api/catalog/books/{key}/preflight": [f"/api/catalog/books/{key}/preflight"],
        "/api/editions/{text_hash}": [f"/api/editions/{h}?x=1{q}"],
        "/api/jobs": ["/api/jobs"],
        "/api/jobs/{job_id}": [f"/api/jobs/{jid}?x=1{q}"],
        "/api/jobs/{job_id}/events": [f"/api/jobs/{jid}/events?x=1{q}"],
        "/api/library/{key}/art": [f"/api/library/{KEY}/art?style=ink{q}", f"/api/library/{KEY}/art?style=watercolour{q}"],
        "/api/library/{key}/art/removed": [f"/api/library/{KEY}/art/removed?x=1{q}"],
        "/api/library/{key}/art/removed/{entry}/file": [f"/api/library/{KEY}/art/removed/{c.removed_entry}/file?x=1{q}"],
        "/api/library/{key}/art/{pid}/before": [f"/api/library/{KEY}/art/{c.before_id}/before?x=1{q}"],
        "/api/library/{key}/art/style": [f"/api/library/{KEY}/art/style"],
        "/api/library/{key}/mentions": [f"/api/library/{KEY}/mentions?entity=mira&seq=3",
                                        f"/api/library/{KEY}/mentions?entity=mira&seq=13",      # ahead of the position
                                        f"/api/library/{KEY}/mentions?entity=mira"],            # none: the held one decides
        "/api/editions/{text_hash}/blocks": [f"/api/editions/{h}/blocks?seq=8&before=2&after=2&i={KEY}{q}",
                                             f"/api/editions/{h}/blocks?seq=3&before=1&after=9&i={KEY}{q}"],
        "/api/library/{key}/position": [f"/api/library/{KEY}/position"],
        "/api/library/{key}/previews": [f"/api/library/{KEY}/previews?x=1{q}"],
        "/api/library/{key}/previews/estimate": [f"/api/library/{KEY}/previews/estimate?x=1{q}"],
        "/api/library/{key}/read": [f"/api/library/{KEY}/read?chapter=1&x=1{q}", f"/api/library/{KEY}/read?seq=3&x=1{q}"],
        "/api/library/{key}/read/toc": [f"/api/library/{KEY}/read/toc?x=1{q}"],
        "/api/library/{key}/book/spine": [f"/api/library/{KEY}/book/spine?x=1{q}"],
        "/api/previews/{text_hash}/{provider}/{slug}": [f"/api/previews/{h}/gemini/ink?x=1{q}", f"/api/previews/{h}/gemini/ink?w=320{q}"],
    }


def body_of(c, url):
    """(status, text): JSON as it is, an event stream read through its last event, an image as its status alone."""
    if url.split("?")[0].endswith("/events"):
        n, text = len(c.jobs.events[c.jid]) - 1, []
        with c.stream("GET", url) as r:
            for line in r.iter_lines():
                text.append(line)
                if line.startswith("data:") and json.loads(line[5:])["n"] >= n:
                    break
        return 200, "\n".join(text)
    r = c.get(url)
    if "image/" in r.headers.get("content-type", ""):
        return r.status_code, ""
    text = r.text
    if "/read" in url and "/toc" not in url and r.status_code == 200:
        d = r.json()
        d.pop("blocks", None)       # the book's own text: not gated, by decision (a chapter's text is how a person reads on)
        text = json.dumps(d)
    return r.status_code, text


@pytest.fixture
def world(env, tmp_path, monkeypatch):
    """Two styles of art, a comic, a running build with planted events and counts, an uploaded book, a held position."""
    env.key()
    monkeypatch.setattr(jobs_mod.JobManager, "text_choice", lambda self, tier="cheap", jp=None: ("claude", "fake"))
    run_set(env, portraits="all")
    run_set(env, style="Watercolour", portraits="all")
    c = env.c
    c.hash, c.jobs, c.data = env.hash, env.jobs, env.data
    drawn = c.post(f"/api/library/{KEY}/art/draw", json={"kind": "comic", "target": "Chapter Two", "style": "ink", "p": 1.0,
                                                           "prompt": "A comic page of PANELWOMBAT in the mill."})
    assert drawn.status_code == 200, drawn.text      # a comic with panels, drawn at the end of the book
    # a scene of chapter two drawn as a style preview (the first two story chapters are the opening)
    done = wait_for(c, c.post(f"/api/library/{KEY}/previews", json={"scene": "e5", "styles": ["ink"]}).json()["id"])
    assert done["status"] == "done", done["error"]
    # a picture of chapter two redrawn: the journal keeps the replaced file for `before`
    whole0 = c.get(f"/api/library/{KEY}/art?style=ink&p=1").json()
    old = next(r for r in whole0["pictures"] if r["kind"] == "portrait" and r["target"] == "gabriel")
    redo = c.post(f"/api/library/{KEY}/art/{old['id']}/redraw", json={"p": 1.0})
    assert redo.status_code == 200, redo.text
    c.before_id = redo.json()["id"]
    assert c.get(f"/api/library/{KEY}/art/{c.before_id}/before?p=1").status_code == 200
    whole = c.get(f"/api/library/{KEY}/art?style=ink&p=1").json()
    early = {r["id"] for r in c.get(f"/api/library/{KEY}/art?style=ink&p={EARLY}").json()["pictures"]}
    hidden = [r for r in whole["pictures"] if r["id"] not in early]
    assert len(hidden) >= 4 and any(r["kind"] == "comic" and r.get("panels") for r in hidden)
    # a picture past the position that was taken out: the removed list and its file must hold it back like the picture itself
    gone = next(r for r in hidden if r["kind"] == "plate" and r["id"] != c.before_id)
    c.removed_entry = c.delete(f"/api/library/{KEY}/art/{gone['id']}").json()["undo"]
    assert [x["entry"] for x in c.get(f"/api/library/{KEY}/art/removed?p=1").json()["removed"]] == [c.removed_entry]
    path = make_epub(tmp_path / "up.epub", title="Uploaded Tale")
    bid = c.post("/api/books", files={"file": ("u.epub", path.read_bytes(), "application/epub+zip")}).json()["id"]
    key = next(b["key"] for b in c.get("/api/catalog").json()["books"] if b.get("localId") == bid)
    jid = next(j["id"] for j in c.get("/api/jobs").json() if j["kind"] == "art")
    job = env.jobs.jobs[jid]
    job.status = "running"
    job.config["catalog_key"] = key
    job.config["art"] = {**job.config["art"], "entities": ["gabriel"], "until": {"p": "a5"}}
    job.error = "KeyError: QUOKKA Gabriel"
    job.progress = {"index": 1, "chunks": 4712, "total": 4711, "chapter": "Chapter Two", "art": [2, 4711],
                    "summary": "OKAPI Gabriel arrives", "last": "art"}
    job.report = {"art": {"drawn": 4711, "reasons": [{"target": "Chapter Two", "reason": "name in the text: Gabriel"}]},
                  "rejected": [{"text": "ZEBRA"}]}
    ev = env.jobs.events[jid]
    for e in ({"type": "recap", "text": "ZEBRA Gabriel and the storm", "chapter": "Chapter Two"},
              {"type": "chunk", "index": 1, "chunks": 4712, "chapter": "Chapter Two"},
              {"type": "chunk_done", "index": 1, "added": [{"kind": "entity", "name": "Gabriel"}], "total": 4711},
              {"type": "log", "line": f"drew plate Chapter Two ({hidden[0]['id']}, $0.04) for Gabriel"},
              {"type": "log", "line": "[3/4712] Chapter Two"},
              {"type": "log", "line": "descriptions: 4711 written ($4711.00)"},
              {"type": "failed", "error": "QUOKKA Gabriel", "trace": "Traceback ZEBRA"}):
        ev.append({"n": len(ev), "t": "now", **e})
    build = jobs_mod.Job(id="idxbuild0001", book_id="gone", book_title="Uploaded Tale",
                         config={"catalog_key": key, "text_hash": env.hash}, output="x",
                         status="running", kind="index",
                         progress={"index": 1, "chunks": 4712, "chapter": "Chapter Two", "summary": "OKAPI"})
    env.jobs.jobs[build.id] = build
    c.put(f"/api/library/{KEY}/reading", json={"p": float(EARLY), "finished": []})
    c.whole, c.hidden, c.jid, c.bid, c.bkey = whole, hidden, jid, bid, key
    return c


def forbidden_at_early(c):
    prompts = {r["prompt"] for r in c.whole["pictures"] if r["id"] not in {x["id"] for x in c.hidden}}
    return [*SENTINELS, *PAST, c.removed_entry, *[r["id"] for r in c.hidden], *[r["prompt"] for r in c.hidden if r["prompt"] not in prompts]]


def has(text, needle):
    return needle.lower() in text.lower()      # an entity id or a name in any case


def swept(c):
    """Every GET path under /api from the OpenAPI schema, which holds the routes of included routers too."""
    return {path: item["get"] for path, item in c.app.openapi()["paths"].items() if path.startswith("/api") and "get" in item}


def test_every_get_route_is_swept_or_exempt(world):
    todo = set(swept(world)) - set(EXEMPT) - set(urls(world, "j", "b", "k", "p", ""))
    assert not todo, f"classify these routes in tests/test_web_sweep.py (swept or exempt, with a reason): {sorted(todo)}"
    stale = (set(EXEMPT) | set(urls(world, "j", "b", "k", "p", ""))) - set(swept(world))
    assert not stale, f"no longer routes: {sorted(stale)}"


@pytest.mark.parametrize("how", ["request", "held"])
def test_nothing_past_an_early_position_is_sent(world, how):
    c = world
    pid = c.hidden[0]["id"]
    q = f"&p={EARLY}" if how == "request" else ""       # the held position was reported by the fixture
    bad = []
    for path, asks in urls(c, c.jid, c.bid, c.bkey, pid, q).items():
        for url in asks:
            status, text = body_of(c, url)
            if path in HIDDEN_IMAGES and status != 404:      # an image past the position is not found, whatever its bytes
                bad.append((url, f"status {status}, not 404"))
            for needle in forbidden_at_early(c):
                if needle and has(text, needle):
                    bad.append((url, needle[:60]))
    assert not bad, "\n".join(f"{u}: {n!r}" for u, n in bad)


def test_with_no_position_no_chapter_is_named_and_nothing_planted_is_sent(world):
    c = world
    c.put(f"/api/library/{KEY}/reading", json={"p": 0, "finished": []})
    c.data.joinpath("reading.json").unlink()                        # nothing reported
    bad = []
    for path, asks in urls(c, c.jid, c.bid, c.bkey, c.hidden[0]["id"], "").items():
        for url in asks:
            status, text = body_of(c, url)
            if path in ("/api/library/{key}/mentions", "/api/library/{key}/previews", "/api/library/{key}/previews/estimate",
                        "/api/library/{key}/position"):
                continue       # these take their own position or are the index's own (the opening for the previews)
            for needle in (*[x for x in SENTINELS if not x.isdigit()], *UNREAD_ALL):     # a run's totals stay while no position is known
                if has(text, needle):
                    bad.append((url, needle))
    assert not bad, "\n".join(f"{u}: {n!r}" for u, n in bad)


def test_a_series_book_never_sends_the_earlier_books_material_while_it_is_unfinished(series_env, monkeypatch):
    from .test_web_art import earlier_portrait
    c, _ = series_env
    monkeypatch.setenv("GEMINI_API_KEY", "g-test")
    pid = earlier_portrait(c)          # a picture of book one (its id and prompt are book one's content)
    ask = {"kind": "event", "target": "e6", "style": "ink", "finished": ["one"]}
    got = c.post(f"/api/library/{KEY}/art/prompt", json=ask).json()
    rec = c.post(f"/api/library/{KEY}/art/draw", json={**ask, "prompt": got["prompt"] + " PANELWOMBAT"}).json()
    one = f"/api/library/{KEY}/art?style=ink&p=1"
    for q in ("", "&finished=nobody"):                            # book one not finished
        text = c.get(one + q).text
        assert pid not in text and "PANELWOMBAT" not in text and rec["id"] in text, q      # the picture shows, its text does not
    assert "PANELWOMBAT" in c.get(one + "&finished=one").text and pid in c.get(one + "&finished=one").text


def test_the_choosing_screens_keep_titles_but_never_a_runs_progress(world):
    c = world
    for url in ("/api/catalog?build=1", f"/api/catalog/books/{c.bkey}?build=1"):
        text = c.get(url).text
        assert "4712" not in text and "OKAPI" not in text and "QUOKKA" not in text, url
    entry = next(e for e in c.get("/api/catalog?build=1").json()["books"] if e["key"] == c.bkey)
    assert entry["job"] and entry["job"]["id"] == "idxbuild0001" and "chunks" not in entry["job"]["progress"]


def test_an_estimate_with_entities_or_finished_and_no_until_counts_to_the_frontier(world):
    c = world
    base = f"/api/art/estimate?key={KEY}&style=ink&level=all&portraits=none"
    whole = c.get(base + "&build=1").json()["chapters"]
    for extra in ("&entities=mira", "&finished=nobody"):
        got = c.get(base + f"&p=0.12{extra}")
        assert got.status_code == 200, (extra, got.text)
        rows = got.json()["chapters"]
        assert rows[0]["reached"] and rows[0]["events"] < whole[0]["events"], extra
        assert rows[0]["pictures"] < whole[0]["pictures"] and not rows[1]["reached"], extra
        assert "Chapter Two" not in got.text


def test_mentions_follow_the_held_position_when_seq_is_absent_or_ahead(world):
    c = world
    low = c.get(f"/api/library/{KEY}/mentions?entity=mira&seq=3").json()
    for url in (f"/api/library/{KEY}/mentions?entity=mira", f"/api/library/{KEY}/mentions?entity=mira&seq=13"):
        got = c.get(url).json()
        assert [r["n"] for r in got["chapters"]] == [1] and "Chapter Two" not in json.dumps(got)
    assert c.get(f"/api/library/{KEY}/mentions?entity=mira&seq=3").json() == low        # a lower seq is the request's own
    c.data.joinpath("reading.json").unlink()
    assert c.get(f"/api/library/{KEY}/mentions?entity=mira").status_code == 422          # nothing to go by


def test_the_edit_passage_names_unread_chapters_by_number_and_stops_at_the_position(world):
    c = world
    got = c.get(f"/api/editions/{c.hash}/blocks?seq=8&before=2&after=2&i={KEY}").json()
    assert got["chapter"]["title"] != "Chapter Two" and True
    assert "Chapter Two" not in json.dumps(got) and [b["seq"] for b in got["blocks"]] == [6]      # nothing from chapter two
    full = c.get(f"/api/editions/{c.hash}/blocks?seq=8&before=2&after=2&i={KEY}&edit=1").json()
    assert full["blocks"] and full["chapter"]["title"] != "Chapter Two"       # the editing screen reaches any paragraph
    assert c.get(f"/api/editions/{c.hash}/blocks?seq=8&i={KEY}&finished=all").json()["chapter"]["title"] == "Chapter Two"
