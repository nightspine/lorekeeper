"""/api/library/{key}/bookmarks: the person's own bookmarks, a store like reading.json."""

import json
import stat

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from lorekeeper.web import app as web_app  # noqa: E402
from lorekeeper.web import bookmarks as bm  # noqa: E402

from .test_web import client  # noqa: E402, F401
from .test_web_book import calibre_epub, upload  # noqa: E402

CFI = "epubcfi(/6/4!/4/2/1:0)"


@pytest.fixture
def book(client, tmp_path):
    key = upload(client, calibre_epub(tmp_path / "b.epub"))
    n = client.get(f"/api/library/{key}/book/spine").json()["blocks"]
    return key, n


def url(key, tail=""):
    return f"/api/library/{key}/bookmarks{tail}"


def test_add_list_edit_delete(client, book, tmp_path):
    key, n = book
    assert client.get(url(key)).json() == {"bookmarks": []}
    r = client.post(url(key), json={"seq": 3, "cfi": CFI, "p": 0.25, "note": "  a   good\n place "})
    assert r.status_code == 201
    row = r.json()
    assert row["id"].startswith("b") and len(row["id"]) == 9
    assert (row["seq"], row["cfi"], row["p"], row["note"]) == (3, CFI, 0.25, "a good place")
    second = client.post(url(key), json={"seq": n - 1, "p": 1}).json()
    assert second["cfi"] == "" and second["note"] == ""
    assert [b["id"] for b in client.get(url(key)).json()["bookmarks"]] == [row["id"], second["id"]]
    r = client.put(url(key, "/" + row["id"]), json={"note": "changed"})
    assert r.status_code == 200 and r.json()["note"] == "changed" and r.json()["seq"] == 3
    assert client.delete(url(key, "/" + row["id"])).status_code == 204
    assert [b["id"] for b in client.get(url(key)).json()["bookmarks"]] == [second["id"]]
    path = tmp_path / "data" / "bookmarks.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not path.with_suffix(".tmp").exists()
    assert json.loads(path.read_text())["users"]["admin"][key][0]["id"] == second["id"]


@pytest.mark.parametrize("body", [
    {"seq": -1, "p": 0.1}, {"seq": "3", "p": 0.1}, {"seq": True, "p": 0.1}, {"seq": 1.5, "p": 0.1},
    {"p": 0.1}, {"seq": 1}, {"seq": 1, "p": 1.01}, {"seq": 1, "p": -0.1}, {"seq": 1, "p": True},
    {"seq": 1, "p": 0.1, "cfi": "/6/4"}, {"seq": 1, "p": 0.1, "cfi": 5},
    {"seq": 1, "p": 0.1, "cfi": "epubcfi(" + "1" * 512},
    {"seq": 1, "p": 0.1, "note": "x" * 201}, {"seq": 1, "p": 0.1, "note": 4},
])
def test_validation(client, book, body):
    key, _ = book
    r = client.post(url(key), json=body)
    assert r.status_code == 422 and r.json()["code"] == "bad-bookmark" and r.json()["detail"].endswith(".")
    assert client.get(url(key)).json() == {"bookmarks": []}


def test_seq_must_be_below_the_block_count(client, book):
    key, n = book
    assert client.post(url(key), json={"seq": n, "p": 1}).status_code == 422
    assert client.post(url(key), json={"seq": n - 1, "p": 1}).status_code == 201


def test_note_edge_cases(client, book):
    key, _ = book
    assert client.post(url(key), json={"seq": 0, "p": 0, "note": "x" * 200}).status_code == 201
    row = client.post(url(key), json={"seq": 0, "p": 0}).json()
    assert client.put(url(key, "/" + row["id"]), json={"note": "y" * 201}).status_code == 422
    assert client.put(url(key, "/" + row["id"]), json={"note": None}).json()["note"] == ""


def test_unknown_things(client, book):
    key, _ = book
    for r in (client.get(url("nope")), client.post(url("nope"), json={"seq": 0, "p": 0}),
              client.put(url("nope", "/b00000000"), json={"note": ""}), client.delete(url("nope", "/b00000000"))):
        assert r.status_code == 404
    for r in (client.put(url(key, "/b00000000"), json={"note": ""}), client.delete(url(key, "/b00000000"))):
        assert r.status_code == 404 and r.json()["code"] == "no-bookmark"


def test_csrf_header_needed(client, book):
    key, _ = book
    bare = TestClient(client.app, base_url="http://testserver")
    assert bare.get(url(key)).status_code == 200
    assert bare.post(url(key), json={"seq": 0, "p": 0}).status_code == 403


def test_limits(tmp_path, monkeypatch):
    store = bm.Bookmarks(tmp_path / "b.json")
    monkeypatch.setattr(bm, "MAX_PER_INDEX", 3)
    monkeypatch.setattr(bm, "MAX_PER_USER", 4)
    f = {"seq": 0, "cfi": "", "p": 0.0, "note": ""}
    for _ in range(3):
        store.add("u", "k1", f)
    with pytest.raises(bm.BadBookmark):
        store.add("u", "k1", f)
    store.add("u", "k2", f)
    with pytest.raises(bm.BadBookmark):
        store.add("u", "k2", f)
    store.add("other", "k2", f)         # the per-user cap is per user


def test_users_are_separate(tmp_path):
    store = bm.Bookmarks(tmp_path / "b.json")
    f = {"seq": 0, "cfi": "", "p": 0.0, "note": ""}
    mine = store.add("ann", "k", f)
    assert store.list("bob", "k") == []
    assert store.set_note("bob", "k", mine["id"], "x") is None and not store.delete("bob", "k", mine["id"])
    assert store.list("ann", "k")[0]["note"] == ""
    store.forget("k")
    assert store.list("ann", "k") == []


def test_sign_in_is_required_and_the_user_is_the_session(tmp_path, monkeypatch):
    from lorekeeper.web import auth
    monkeypatch.setattr(auth, "SCRYPT_N", 2 ** 10)
    out: list[str] = []
    app = web_app.create_app(tmp_path / "data", [], [], ollama_url="http://127.0.0.1:9",
                             allowed_hosts=("testserver",), log=out.append, initial_password="a long first password")
    with TestClient(app, headers={"X-Lorekeeper": "1"}) as c:
        assert c.get(url("k")).status_code == 401
        assert c.post(url("k"), json={}).status_code == 401
        c.post("/api/auth/login", json={"username": "admin", "password": "a long first password"})
        assert c.get(url("k")).status_code == 403          # must change the password first


def test_never_in_an_index_v0_or_a_bundle(client, book, tmp_path):
    key, _ = book
    row = client.post(url(key), json={"seq": 2, "cfi": CFI, "p": 0.3, "note": "SECRET-NOTE"}).json()
    for path in (f"/v0/indexes/{key}", "/.well-known/lorekeeper", "/v0/lookup?gutenberg=244"):
        r = client.get(path)
        assert row["id"] not in r.text and "SECRET-NOTE" not in r.text and CFI not in r.text, path
    assert "SECRET-NOTE" not in client.get(f"/api/library/{key}").text
    assert client.post(f"/api/library/{key}/edits", json={"op": "set-complete", "complete": True}).status_code == 200
    shared = client.get(f"/api/community/share/{key}/bundle")
    assert shared.status_code == 200, shared.text           # a real bundle, not a refusal
    assert json.loads(shared.content).get("index")
    assert "SECRET-NOTE" not in shared.text and row["id"] not in shared.text and CFI not in shared.text
    for f in (tmp_path / "data").rglob("*.json"):
        if f.name != "bookmarks.json":
            assert "SECRET-NOTE" not in f.read_text(), f
