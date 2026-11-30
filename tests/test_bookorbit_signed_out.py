"""An expired or refused Book Orbit session reads as signed out, never as connected, and makes no request."""

import io
import json
import urllib.error

import pytest

pytest.importorskip("fastapi")
from lorekeeper.web import bookorbit as bo  # noqa: E402

from .test_bookorbit import FakeBookOrbit, _indexed_orbit_book, bo_server, client  # noqa: E402,F401

FAKE = "http://bookorbit.invalid"
PAST, FUTURE = "2026-01-01T00:00:00Z", "2099-01-01T00:00:00Z"
MESSAGE = "Signed out of Book Orbit. Sign in again in Settings."


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("x", code, "refused", {}, io.BytesIO(b'{"message": "Invalid refresh token"}'))


@pytest.fixture
def sent(monkeypatch):
    """Every request the client would make; by default none may be made."""
    calls = []

    def no_network(method, url, *a, **k):
        calls.append((method, url))
        raise AssertionError(f"no request expected: {method} {url}")
    monkeypatch.setattr(bo, "_request", no_network)
    return calls


def store(client, expires=PAST, signed_out=None, books=True):
    """A stored session for a fake address, plus a saved catalog with one Book Orbit book."""
    sess = {"url": FAKE, "refresh_token": "r" * 64, "refresh_expires_at": expires, "username": "reader", "name": "Reader"}
    if signed_out is not None:
        sess["signed_out"] = signed_out
    f = client.data / "secrets.json"
    data = json.loads(f.read_text()) if f.exists() else {}
    data["bookorbit"] = json.dumps(sess)
    f.write_text(json.dumps(data))
    if books:
        (client.data / "bookorbit").mkdir(parents=True, exist_ok=True)
        (client.data / "bookorbit" / "books.json").write_text(json.dumps({
            "books": [{"id": "11", "libraryId": "1", "title": "The Lighthouse", "authors": ["A. Writer"], "series": [],
                       "epubFileId": "f1", "hasCover": True, "coverVersion": "v1"}],
            "libraries": [{"id": "1", "name": "Novels", "books": 1, "skipped": 0}], "synced": 1700000000.0, "url": FAKE}))


def assert_signed_out(r):
    assert r.status_code == 409, r.text
    assert r.json() == {"code": "bookorbit-signed-out", "detail": MESSAGE}


# ---- the client ------------------------------------------------------------------------------------

def test_expired_is_read_from_the_timestamp_alone():
    assert bo.expired("2026-01-01T00:00:00Z") and bo.expired("2026-01-01T00:00:00.123+00:00")
    assert bo.expired("2026-01-01T00:00:00")                    # no zone: UTC
    assert not bo.expired(FUTURE)
    assert not bo.expired(None) and not bo.expired("") and not bo.expired("soon") and not bo.expired(12)
    assert bo.session_signed_out({"refresh_expires_at": FUTURE, "signed_out": True})
    assert not bo.session_signed_out({"refresh_expires_at": None})


def test_expired_session_makes_no_request(sent):
    saved = []
    client = bo.BookOrbit(bo.Session(FAKE, "r", PAST, "u"), lambda s, e: saved.append(s))
    client._access, client._access_until = "t", 1e12            # even a live access token is not used
    with pytest.raises(bo.BookOrbitSignedOut, match="Signed out of Book Orbit"):
        client.read_status(11)
    assert sent == [] and saved == []


def test_refused_refresh_marks_the_session_and_is_remembered(monkeypatch):
    calls, saved = [], []

    def refused(method, url, *a, **k):
        calls.append(url)
        raise http_error(401)
    monkeypatch.setattr(bo, "_request", refused)
    client = bo.BookOrbit(bo.Session(FAKE, "r", FUTURE, "u"), lambda s, e: saved.append(s))
    with pytest.raises(bo.BookOrbitSignedOut):
        client.books()
    assert calls == [f"{FAKE}/api/v1/auth/refresh"]
    assert client.session.signed_out is True and saved and saved[-1].signed_out is True
    with pytest.raises(bo.BookOrbitSignedOut):                  # no second try with a token Book Orbit refused
        client.libraries()
    assert len(calls) == 1


def test_a_failure_that_is_not_a_sign_out_keeps_its_answer(monkeypatch):
    def boom(method, url, *a, **k):
        raise http_error(500)
    monkeypatch.setattr(bo, "_request", boom)
    client = bo.BookOrbit(bo.Session(FAKE, "r", FUTURE, "u"), lambda *a: None)
    with pytest.raises(bo.BookOrbitError) as got:
        client.books()
    assert not isinstance(got.value, bo.BookOrbitSignedOut) and "refresh failed" in str(got.value)
    assert client.session.signed_out is False


# ---- the routes ------------------------------------------------------------------------------------

def test_status_says_signed_out_and_keeps_the_details(client, sent):
    assert client.get("/api/sources/bookorbit").json() == {"state": "disconnected", "connected": False, "synced": None}
    store(client)
    st = client.get("/api/sources/bookorbit").json()
    assert st["state"] == "signed-out" and st["connected"] is False and st["message"] == MESSAGE
    assert st["url"] == FAKE and st["username"] == "reader" and st["name"] == "Reader"
    assert st["synced"] == 1700000000.0 and st["books"] == 1 and st["libraries"][0]["name"] == "Novels"
    assert client.get("/api/catalog").json()["bookorbit"]["state"] == "signed-out"
    store(client, expires=FUTURE, signed_out=True)               # refused earlier, though not expired
    assert client.get("/api/sources/bookorbit").json()["state"] == "signed-out"
    store(client, expires=FUTURE)
    st = client.get("/api/sources/bookorbit").json()
    assert st["state"] == "connected" and st["connected"] is True and "message" not in st
    assert sent == []                                            # the polled status never calls Book Orbit


def test_every_route_that_needs_book_orbit_answers_409(client, sent):
    store(client)
    assert_signed_out(client.post("/api/sources/bookorbit/sync"))
    assert_signed_out(client.post("/api/catalog/books/bo:11/prepare"))
    assert_signed_out(client.post("/api/jobs", json={"config": {"catalog_key": "bo:11"}}))
    assert_signed_out(client.post("/api/catalog/build", json={"keys": ["bo:11"], "config": {}}))
    assert_signed_out(client.post("/api/catalog/books/bo:11/handmade", json={}))
    assert_signed_out(client.get("/api/catalog/cover/bo:11?v=v1"))
    assert not client.get("/api/jobs").json()                                            # nothing was queued
    r = client.put("/api/sources/bookorbit/libraries", json={"ids": ["1"]})              # the saved catalog only
    assert r.status_code == 200 and r.json()["state"] == "signed-out"
    st = client.delete("/api/sources/bookorbit").json()                                  # signing out still works
    assert st["state"] == "disconnected"
    assert sent == []


def test_position_reports_signed_out(client, bo_server, tmp_path, monkeypatch):  # noqa: F811
    key = _indexed_orbit_book(client, bo_server, tmp_path)
    store(client, books=False)
    calls = []
    monkeypatch.setattr(bo, "_request", lambda method, url, *a, **k: calls.append(url))
    r = client.get(f"/api/library/{key}/position").json()
    assert r == {"synced": False, "reason": "signed-out", "detail": MESSAGE}
    assert calls == []


def test_refused_refresh_then_signing_in_again(client, bo_server):  # noqa: F811
    """A real 401 from the (local, fake) Book Orbit on refresh: the session is marked until a new sign-in."""
    sess = {"url": bo_server, "refresh_token": "unknown" * 8, "refresh_expires_at": FUTURE, "username": "reader"}
    (client.data).mkdir(parents=True, exist_ok=True)
    (client.data / "secrets.json").write_text(json.dumps({"bookorbit": json.dumps(sess)}))
    assert client.get("/api/sources/bookorbit").json()["state"] == "connected"    # not known yet: nothing asked
    FakeBookOrbit.log.clear()
    assert_signed_out(client.post("/api/sources/bookorbit/sync"))
    assert [e[1] for e in FakeBookOrbit.log] == ["/api/v1/auth/refresh"]
    st = client.get("/api/sources/bookorbit").json()
    assert st["state"] == "signed-out" and st["username"] == "reader" and st["url"] == bo_server
    assert json.loads(json.loads((client.data / "secrets.json").read_text())["bookorbit"])["signed_out"] is True
    FakeBookOrbit.log.clear()
    assert_signed_out(client.post("/api/sources/bookorbit/sync"))                   # remembered: no second refresh
    assert FakeBookOrbit.log == []
    r = client.post("/api/sources/bookorbit", json={"url": bo_server, "username": "reader", "password": "hunter2"})
    assert r.status_code == 200 and r.json()["state"] == "connected"                # a new sign-in clears it
    assert r.json()["books"] > 0


# ---- overlapping calls: a save never writes over a newer state ---------------------------------------

class Orbit:
    """A stand-in for Book Orbit at `_request`: refresh tokens rotate, and an old one is refused with 401.
    `hold` makes the next refresh wait after the server side has rotated, until `go` is set."""

    def __init__(self, token="t1"):
        import threading
        self.token, self.n, self.refreshes = token, 0, []
        self.hold, self.inside, self.go = False, threading.Event(), threading.Event()

    def __call__(self, method, url, body=None, token=None, timeout=20, raw=False):
        path = url.split("/api/v1", 1)[1]
        if path == "/auth/refresh":
            self.refreshes.append(body["refreshToken"])
            ok = body["refreshToken"] == self.token
            if ok:
                self.n += 1
                self.token = f"t{self.n + 1}"
            if self.hold:
                self.hold = False
                self.inside.set()
                assert self.go.wait(5)
            if not ok:
                raise http_error(401)
            return {"accessToken": f"a{self.n}", "refreshToken": self.token, "refreshTokenExpiresAt": FUTURE}
        if path == "/server-identity":
            return {"product": "bookorbit"}
        if path == "/auth/login":
            return {"accessToken": "new-access", "refreshToken": "n1", "refreshTokenExpiresAt": FUTURE,
                    "user": {"username": "reader"}}
        if path == "/auth/logout":
            return {}
        if path == "/books/query":
            return {"items": [], "total": 0}
        if path == "/libraries":
            return []
        raise AssertionError(f"unexpected {method} {path}")


def stored(client):
    f = client.data / "secrets.json"
    raw = json.loads(f.read_text()).get("bookorbit") if f.exists() else None
    return json.loads(raw) if raw else None


def in_thread(fn):
    import threading
    out = {}

    def run():
        try:
            out["value"] = fn()
        except BaseException as e:   # noqa: BLE001 - handed back to the test
            out["error"] = e
    t = threading.Thread(target=run)
    t.start()
    return t, out


def connected_session(client, monkeypatch):
    orbit = Orbit()
    monkeypatch.setattr(bo, "_request", orbit)
    store(client, expires=FUTURE, books=False)
    s = stored(client)
    s["refresh_token"] = "t1"
    (client.data / "secrets.json").write_text(json.dumps({"bookorbit": json.dumps(s)}))
    return orbit


def test_one_client_is_built_for_overlapping_calls(client, monkeypatch):  # noqa: F811
    import threading
    connected_session(client, monkeypatch)
    get = client.app.state.bookorbit_client
    barrier, got = threading.Barrier(8), []

    def grab():
        barrier.wait()
        got.append(get())
    threads = [threading.Thread(target=grab) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len({id(c) for c in got}) == 1


@pytest.mark.parametrize("late", [False, True])
def test_overlapping_refreshes_leave_the_rotated_session_connected(client, monkeypatch, late):  # noqa: F811
    """Two clients of one stored session refresh the same token; Book Orbit rotates it for the first and refuses
    the second. With `late`, the refusal is handled before the first refresh has saved its new token."""
    orbit = connected_session(client, monkeypatch)
    first = client.app.state.bookorbit_client()
    second = bo.BookOrbit(bo.Session(**stored(client)), first._save)   # what two unlocked builds used to make
    if late:
        orbit.hold = True
        t, out = in_thread(first._token)
        assert orbit.inside.wait(5)
        with pytest.raises(bo.BookOrbitError):
            second._token()
        orbit.go.set()
        t.join(5)
        assert "error" not in out
    else:
        first._token()
        with pytest.raises(bo.BookOrbitError) as got:
            second._token()
        assert not isinstance(got.value, bo.BookOrbitSignedOut)          # a stale token's refusal is no sign-out
    s = stored(client)
    assert s["refresh_token"] == "t2" and not s.get("signed_out")
    assert client.get("/api/sources/bookorbit").json()["state"] == "connected"


@pytest.mark.parametrize("refused", [False, True])
def test_a_refresh_finishing_after_disconnect_writes_nothing(client, monkeypatch, refused):  # noqa: F811
    orbit = connected_session(client, monkeypatch)
    old = client.app.state.bookorbit_client()
    if refused:
        orbit.token = "rotated-elsewhere"
    orbit.hold = True
    t, out = in_thread(old._token)
    assert orbit.inside.wait(5)
    assert client.delete("/api/sources/bookorbit").json()["state"] == "disconnected"
    orbit.go.set()
    t.join(5)
    assert stored(client) is None
    assert client.get("/api/sources/bookorbit").json()["state"] == "disconnected"
    if refused:
        assert not isinstance(out.get("error"), bo.BookOrbitSignedOut)


@pytest.mark.parametrize("refused", [False, True])
def test_a_refresh_finishing_after_a_new_sign_in_leaves_it_alone(client, monkeypatch, refused):  # noqa: F811
    orbit = connected_session(client, monkeypatch)
    old = client.app.state.bookorbit_client()
    if refused:
        orbit.token = "rotated-elsewhere"
    orbit.hold = True
    t, out = in_thread(old._token)
    assert orbit.inside.wait(5)
    r = client.post("/api/sources/bookorbit", json={"url": FAKE, "username": "reader", "password": "pw"})
    assert r.status_code == 200 and r.json()["state"] == "connected"
    orbit.go.set()
    t.join(5)
    s = stored(client)
    assert s["refresh_token"] == "n1" and not s.get("signed_out")
    assert client.get("/api/sources/bookorbit").json()["state"] == "connected"
    assert client.app.state.bookorbit_client() is not old
