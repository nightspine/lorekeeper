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

from .test_generate import make_epub  # noqa: E402
from .test_web_art import GEMINI, KEY, env, run_set, series_env, short_world  # noqa: E402,F401

EARLY = "0.45"                                   # inside chapter one, before its last anchor
SENTINELS = ("4711", "4712", "QUOKKA", "ZEBRA", "OKAPI")      # counts and sentences planted in the running build
PAST = ("Chapter Two", "Gabriel", "Stranger", "stranger", "storm")      # a title and names first met past the position
UNREAD_ALL = ("Chapter One", "Chapter Two")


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
    "/api/library": "the library summary: index documents' own summary fields (§7.5, the index is sent whole)",
    "/api/library/{key}": "the index document, sent whole by design (§8.3)",
    "/api/library/{key}/duplicates": "a view of the index document's entries for editing, which is the index itself",
    "/api/jobs/{job_id}/download": "the built index document",
    "/api/art": "the stored-files inventory: style, picture count and size per book (§7.5's second exception)",
    "/api/editions/{text_hash}/blocks": "book text around a paragraph, for the editing screen (the text is not gated)",
}


def urls(c, jid, bid, key, pid, q):
    """What to ask of each swept route, `q` the position as a query string (starting with & or empty)."""
    h = c.hash
    return {
        "/api/art/estimate": [f"/api/art/estimate?key={KEY}&style=ink&level=all{q}"],
        "/api/art/{text_hash}/{style}/{pid}": [f"/api/art/{h}/ink/{pid}?x=1{q}"],
        "/api/books": [f"/api/books?x=1{q}"],
        "/api/catalog": ["/api/catalog"],
        "/api/catalog/books/{key}": [f"/api/catalog/books/{key}?x=1{q}"],
        "/api/catalog/books/{key}/preflight": [f"/api/catalog/books/{key}/preflight"],
        "/api/editions/{text_hash}": [f"/api/editions/{h}?x=1{q}"],
        "/api/jobs": ["/api/jobs"],
        "/api/jobs/{job_id}": [f"/api/jobs/{jid}?x=1{q}"],
        "/api/jobs/{job_id}/events": [f"/api/jobs/{jid}/events?x=1{q}"],
        "/api/library/{key}/art": [f"/api/library/{KEY}/art?style=ink{q}", f"/api/library/{KEY}/art?style=watercolour{q}"],
        "/api/library/{key}/art/{pid}/before": [f"/api/library/{KEY}/art/{pid}/before?x=1{q}"],
        "/api/library/{key}/art/style": [f"/api/library/{KEY}/art/style"],
        "/api/library/{key}/mentions": [f"/api/library/{KEY}/mentions?entity=mira&seq=3"],
        "/api/library/{key}/position": [f"/api/library/{KEY}/position"],
        "/api/library/{key}/previews": [f"/api/library/{KEY}/previews?x=1{q}"],
        "/api/library/{key}/previews/estimate": [f"/api/library/{KEY}/previews/estimate?x=1{q}"],
        "/api/library/{key}/read": [f"/api/library/{KEY}/read?chapter=1&x=1{q}", f"/api/library/{KEY}/read?seq=3&x=1{q}"],
        "/api/library/{key}/read/toc": [f"/api/library/{KEY}/read/toc?x=1{q}"],
        "/api/previews/{text_hash}/{provider}/{slug}": [f"/api/previews/{h}/gemini/ink?x=1{q}"],
    }


def body_of(c, url):
    """The reply as text: JSON as it is, an event stream read through its last event."""
    if url.split("?")[0].endswith("/events"):
        n, text = len(c.jobs.events[c.jid]) - 1, []
        with c.stream("GET", url) as r:
            for line in r.iter_lines():
                text.append(line)
                if line.startswith("data:") and json.loads(line[5:])["n"] >= n:
                    break
        return "\n".join(text)
    r = c.get(url)
    if "image/" in r.headers.get("content-type", ""):
        return ""
    text = r.text
    if "/read" in url and "/toc" not in url and r.status_code == 200:
        d = r.json()
        d.pop("blocks", None)       # the book's own text: not gated, by decision (a chapter's text is how a person reads on)
        text = json.dumps(d)
    return text


@pytest.fixture
def world(env, tmp_path):
    """Two styles of art, a comic, a running build with planted events and counts, an uploaded book, a held position."""
    env.key()
    run_set(env, portraits="all")
    run_set(env, style="Watercolour", portraits="all")
    c = env.c
    c.hash, c.jobs, c.data = env.hash, env.jobs, env.data
    drawn = c.post(f"/api/library/{KEY}/art/draw", json={"kind": "comic", "target": "Chapter Two", "style": "ink", "p": 1.0,
                                                           "prompt": "A comic page of PANELWOMBAT in the mill."})
    assert drawn.status_code == 200, drawn.text      # a comic with panels, drawn at the end of the book
    whole = c.get(f"/api/library/{KEY}/art?style=ink&p=1").json()
    early = {r["id"] for r in c.get(f"/api/library/{KEY}/art?style=ink&p={EARLY}").json()["pictures"]}
    hidden = [r for r in whole["pictures"] if r["id"] not in early]
    assert len(hidden) >= 4 and any(r["kind"] == "comic" and r.get("panels") for r in hidden)
    path = make_epub(tmp_path / "up.epub", title="Uploaded Tale")
    bid = c.post("/api/books", files={"file": ("u.epub", path.read_bytes(), "application/epub+zip")}).json()["id"]
    key = next(b["key"] for b in c.get("/api/catalog").json()["books"] if b.get("localId") == bid)
    jid = next(j["id"] for j in c.get("/api/jobs").json() if j["kind"] == "art")
    job = env.jobs.jobs[jid]
    job.book_id, job.status = bid, "running"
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
    c.put(f"/api/library/{KEY}/reading", json={"p": float(EARLY), "finished": []})
    c.whole, c.hidden, c.jid, c.bid, c.bkey = whole, hidden, jid, bid, key
    return c


def forbidden_at_early(c):
    prompts = {r["prompt"] for r in c.whole["pictures"] if r["id"] not in {x["id"] for x in c.hidden}}
    return [*SENTINELS, *PAST, *[r["id"] for r in c.hidden], *[r["prompt"] for r in c.hidden if r["prompt"] not in prompts]]


def swept(c):
    got = {}
    for r in c.app.routes:
        if isinstance(r, APIRoute) and "GET" in r.methods and r.path.startswith("/api"):
            got[r.path] = r
    return got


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
            text = body_of(c, url)
            for needle in forbidden_at_early(c):
                if needle and needle in text:
                    bad.append((url, needle[:60]))
    assert not bad, "\n".join(f"{u}: {n!r}" for u, n in bad)


def test_with_no_position_no_chapter_is_named_and_nothing_planted_is_sent(world):
    c = world
    c.put(f"/api/library/{KEY}/reading", json={"p": 0, "finished": []})
    c.data.joinpath("reading.json").unlink()                        # nothing reported
    bad = []
    for path, asks in urls(c, c.jid, c.bid, c.bkey, c.hidden[0]["id"], "").items():
        for url in asks:
            text = body_of(c, url)
            if path in ("/api/library/{key}/mentions", "/api/library/{key}/previews", "/api/library/{key}/previews/estimate",
                        "/api/library/{key}/position"):
                continue       # these take their own position or are the index's own (the opening for the previews)
            for needle in (*[x for x in SENTINELS if not x.isdigit()], *UNREAD_ALL):     # a run's totals stay while no position is known
                if needle in text:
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
