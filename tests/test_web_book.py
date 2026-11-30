"""GET /api/library/{key}/book.epub and /book/spine: the stored EPUB for the Book view, and its spine with the seqs
the Read tab's parse gives each document."""

import hashlib
import zipfile

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from lorekeeper import epub  # noqa: E402
from lorekeeper.web import app as web_app  # noqa: E402

from .conftest import ROOT, corpus_epub  # noqa: E402
from .test_web import client  # noqa: E402, F401
from .test_web_mentions import book_with  # noqa: E402

PARA = "The keeper climbed the long stair and lit the lamp before the storm reached the rocks below."


def calibre_epub(path):
    """A Calibre-style book: paragraphs as <div class="p"> (the fallback parse), a non-linear cover first, a linear
    document with no text, and a non-linear note between the chapters."""
    def doc(body):
        return f'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>x</title></head><body>{body}</body></html>'
    items = [("cover", "Text/cover.xhtml", doc('<div class="p">Cover</div>'), False),
             ("blank", "Text/blank.xhtml", doc("<div></div>"), True),
             ("c1", "Text/one.xhtml", doc('<div class="h">One</div>' + ''.join(f'<div class="p">It was night {i} and {PARA}</div>' for i in range(30))), True),
             ("note", "Text/note.xhtml", doc(f"<p>{PARA}</p>"), False),
             ("c2", "Text/two.xhtml", doc("<h2>Two</h2>" + "".join(f"<p>Morning came {i} and {PARA}</p>" for i in range(3))), True)]
    nav = ('<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><body>'
           '<nav epub:type="toc"><ol><li><a href="Text/one.xhtml">One</a></li><li><a href="Text/two.xhtml">Two</a></li>'
           '</ol></nav></body></html>')
    opf = ('<package xmlns="http://www.idpf.org/2007/opf" version="3.0"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
           '<dc:title>Calibre Book</dc:title><dc:language>en</dc:language></metadata><manifest>'
           '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
           + "".join(f'<item id="{i}" href="{h}" media-type="application/xhtml+xml"/>' for i, h, _, _ in items)
           + '</manifest><spine>'
           + "".join(f'<itemref idref="{i}"' + ('' if lin else ' linear="no"') + '/>' for i, _, _, lin in items)
           + '</spine></package>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml",
                   '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                   '<rootfile full-path="OEBPS/content.opf"/></rootfiles></container>')
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/nav.xhtml", nav)
        for _, h, body, _ in items:
            z.writestr(f"OEBPS/{h}", body)
    return path


def upload(client, path) -> str:
    r = client.post("/api/books", files={"file": (path.name, path.read_bytes(), "application/epub+zip")})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/catalog/books/up:{r.json()['id']}/handmade", json={"license": "CC-BY-4.0"})
    assert r.status_code == 200, r.text
    return r.json()["key"]


def stored(tmp_path):
    return next((tmp_path / "data").rglob("*.epub"))


def assert_lines_up(spine: dict, book: epub.Book) -> None:
    """The spine's counts sum to the book's blocks, and each item's range holds exactly that document's blocks."""
    items = spine["items"]
    assert spine["blocks"] == len(book.blocks) == sum(i["count"] for i in items)
    assert [i["spineChild"] for i in items] == list(range(len(items)))
    assert [i["href"] for i in items] == [h for h, _ in book.spine_refs]
    by_child = {d.spine_child_index: d for d in book.docs}
    seen = []
    for it in items:
        if not it["linear"]:
            assert it["count"] == 0 and it["first"] is None
            continue
        d = by_child[it["spineChild"]]
        assert it["href"] == d.path
        want = [b.seq for b in book.blocks if b.spine == d.spine]
        assert it["count"] == len(want)
        assert it["first"] == (want[0] if want else None)
        assert want == list(range(it["first"], it["first"] + it["count"])) if want else it["first"] is None
        seen += want
    assert seen == list(range(len(book.blocks)))     # every block once, in spine order
    assert set().union(*(set(i) for i in items)) == {"spineChild", "href", "linear", "first", "count"}   # no titles


def test_book_file_is_the_stored_epub(client, tmp_path):
    key = book_with(client, tmp_path, front=True)
    data = stored(tmp_path).read_bytes()
    r = client.get(f"/api/library/{key}/book.epub")
    assert r.status_code == 200
    assert r.content == data
    assert r.headers["content-type"] == "application/epub+zip"
    assert r.headers["cache-control"] == "private, max-age=3600"
    tag = r.headers["etag"]
    assert tag == f'"{hashlib.sha256(data).hexdigest()}"'
    again = client.get(f"/api/library/{key}/book.epub", headers={"If-None-Match": tag})
    assert again.status_code == 304 and again.headers["etag"] == tag and not again.content
    assert client.get(f"/api/library/{key}/book.epub", headers={"If-None-Match": '"nope"'}).status_code == 200


def test_spine_lines_up_with_the_read_parse(client, tmp_path):
    key = book_with(client, tmp_path, front=True, mid=("Part Two", ["A short part title page with a line of words in it."]))
    spine = client.get(f"/api/library/{key}/book/spine").json()
    book = epub.read(stored(tmp_path))
    assert_lines_up(spine, book)
    assert [i["href"] for i in spine["items"]] == ["OEBPS/c0.xhtml", "OEBPS/c1.xhtml", "OEBPS/cm.xhtml", "OEBPS/c2.xhtml"]
    # The same seqs the Read tab serves for each chapter.
    toc = client.get(f"/api/library/{key}/read/toc?finished=all").json()
    assert spine["blocks"] == toc["blocks"]


def test_calibre_style_book_with_non_linear_items(client, tmp_path):
    key = upload(client, calibre_epub(tmp_path / "calibre.epub"))
    spine = client.get(f"/api/library/{key}/book/spine").json()
    book = epub.read(stored(tmp_path))
    assert_lines_up(spine, book)
    assert [(i["href"], i["linear"], i["first"], i["count"]) for i in spine["items"]] == [
        ("OEBPS/Text/cover.xhtml", False, None, 0),
        ("OEBPS/Text/blank.xhtml", True, None, 0),
        ("OEBPS/Text/one.xhtml", True, 0, 31),       # the div.p fallback: heading div plus 30 paragraphs
        ("OEBPS/Text/note.xhtml", False, None, 0),
        ("OEBPS/Text/two.xhtml", True, 31, 4)]
    r = client.get(f"/api/library/{key}/book.epub")
    assert r.status_code == 200 and r.content == stored(tmp_path).read_bytes()


def test_refusals(client, tmp_path):
    key = book_with(client, tmp_path, front=False)
    for path in ("/api/library/nope/book.epub", "/api/library/nope/book/spine"):
        r = client.get(path)
        assert r.status_code == 404 and r.json()["code"] == "not-found"
    # Without the EPUB on disk there is no book file.
    for p in (tmp_path / "data").rglob("*.epub"):
        p.unlink()
    for path in (f"/api/library/{key}/book.epub", f"/api/library/{key}/book/spine"):
        r = client.get(path)
        assert r.status_code == 404 and r.json()["code"] == "no-book-file"


def test_a_series_manifest_is_not_an_index(tmp_path):
    app = web_app.create_app(tmp_path / "data", [("examples", ROOT / "examples" / "sherlock-holmes")], [],
                             ollama_url="http://127.0.0.1:9", allowed_hosts=("testserver",), auth=False)
    with TestClient(app) as c:
        series = c.get("/api/library").json()["series"]
        assert series
        for s in series:
            for path in ("book.epub", "book/spine"):
                r = c.get(f"/api/library/{s['key']}/{path}")
                assert r.status_code == 404 and r.json()["code"] == "not-found"


def test_sign_in_is_required(tmp_path):
    app = web_app.create_app(tmp_path / "data", [], [], ollama_url="http://127.0.0.1:9",
                             allowed_hosts=("testserver",), log=lambda *_: None)
    with TestClient(app) as c:
        for path in ("/api/library/x/book.epub", "/api/library/x/book/spine"):
            r = c.get(path)
            assert r.status_code == 401 and r.json() == {"detail": "Sign in required"}


def test_dracula(tmp_path):
    path = corpus_epub("pg345/pg345.epub")
    app = web_app.create_app(tmp_path / "data", [("examples", ROOT / "examples" / "dracula")], [path.parent],
                             ollama_url="http://127.0.0.1:9", allowed_hosts=("testserver",), auth=False)
    with TestClient(app) as c:
        key = next(i["key"] for i in c.get("/api/library").json()["indexes"] if i["source"] == "examples")
        spine = c.get(f"/api/library/{key}/book/spine").json()
        book = epub.read(path)
        assert_lines_up(spine, book)
        assert spine["blocks"] == c.get(f"/api/library/{key}/read/toc?finished=all").json()["blocks"]
        # Chapter I starts at seq 41 (test_web_read): its document's range holds it.
        assert any(i["first"] is not None and i["first"] <= 41 < i["first"] + i["count"] for i in spine["items"])
        r = c.get(f"/api/library/{key}/book.epub")
        assert r.status_code == 200 and r.content == path.read_bytes()
        assert r.headers["etag"] == f'"{hashlib.sha256(path.read_bytes()).hexdigest()}"'
