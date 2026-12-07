"""A version's whole-book totals (its entries, details and events) are held back until the reader has finished the book.

How large the cast grows lies past the position as much as a chapter title does (SPEC §7.4, §7.5). The catalog routes
send coverage at any position, and the totals only when Book Orbit marks the book read, the request says `finished=all`
(or `p=1`), or the position the Reader last reported for one of its versions is the whole book."""

import pytest

pytest.importorskip("fastapi")

from .test_web_art import KEY, env  # noqa: E402,F401

TOTALS = ("entities", "facts", "events")


@pytest.fixture
def book(env):
    """Millbrook's EPUB in the book store, so the catalog lists it with the Millbrook index as its version."""
    path = next((env.data.parent / "epubs").glob("*.epub"))
    r = env.c.post("/api/books", files={"file": ("mill.epub", path.read_bytes(), "application/epub+zip")})
    assert r.status_code == 200, r.text
    key = next(b["key"] for b in env.c.get("/api/catalog").json()["books"] if b.get("localId") == r.json()["id"])
    env.book = key
    return env


def versions(e, url):
    r = e.c.get(url)
    assert r.status_code == 200, r.text
    body = r.json()
    books = body["books"] if "books" in body else [body]
    vs = next(b for b in books if b["key"] == e.book)["versions"]
    assert [v["key"] for v in vs] == [KEY]
    return vs[0]


def has_totals(v) -> bool:
    return all(k in v for k in TOTALS)


def test_not_started_shows_coverage_only(book):
    for url in ("/api/catalog", f"/api/catalog/books/{book.book}", f"/api/catalog/books/{book.book}?p=0.4"):
        v = versions(book, url)
        assert v["complete"] is True and not any(k in v for k in TOTALS), url


def test_finished_by_the_request_shows_the_totals(book):
    for q in ("?finished=all", "?p=1", "?p=0.2&finished=all"):
        v = versions(book, f"/api/catalog/books/{book.book}{q}")
        assert has_totals(v) and v["entities"] == len(book.doc["entities"]), q


def test_the_held_position_decides_when_the_request_has_none(book):
    book.c.put(f"/api/library/{KEY}/reading", json={"p": 0.45, "finished": []})
    for url in ("/api/catalog", f"/api/catalog/books/{book.book}"):
        assert not has_totals(versions(book, url)), url
    book.c.put(f"/api/library/{KEY}/reading", json={"p": 1, "finished": ["all"]})
    for url in ("/api/catalog", f"/api/catalog/books/{book.book}"):
        assert has_totals(versions(book, url)), url
    # the request's own position wins over the held one, and a move back hides them again
    assert not has_totals(versions(book, f"/api/catalog/books/{book.book}?p=0.3"))
    book.c.put(f"/api/library/{KEY}/reading", json={"p": 0.1, "finished": []})
    assert not has_totals(versions(book, "/api/catalog"))


def test_the_default_and_series_answers_hold_them_back_too(book):
    r = book.c.put(f"/api/catalog/books/{book.book}/default", json={"version": KEY})
    assert r.status_code == 200 and not any(k in r.json()["versions"][0] for k in TOTALS)
    r = book.c.put(f"/api/catalog/books/{book.book}/series", json={"name": "Mill Tales", "index": "1"})
    assert r.status_code == 200 and not any(k in r.json()["versions"][0] for k in TOTALS)


def test_book_orbit_read_status_counts_as_finished(book, monkeypatch):
    from lorekeeper.web import catalog as catalog_mod
    real = catalog_mod.Catalog.entries

    def entries(self, *a, **kw):
        return [{**e, "finished": True} if e["key"] == book.book else e for e in real(self, *a, **kw)]
    monkeypatch.setattr(catalog_mod.Catalog, "entries", entries)
    assert has_totals(versions(book, "/api/catalog"))
