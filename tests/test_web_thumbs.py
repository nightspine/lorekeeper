"""Every picture route the Reader and Settings show small answers `?w=` with a WebP copy smaller than the original: a set's
picture (this book, the bundled example index, an earlier series book), a likeness reference served through
`figure_ref_url`, the person's reference pictures, a fixed picture's `/before`, a book's style previews, a saved style's
preview and its reference picture. Without Pillow each serves the original as `no-cache` and the server says so once.
Scripted models only; no network."""

import hashlib
import io
import json
import sys
from urllib.parse import parse_qsl

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("PIL")
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from lorekeeper import art, cli, images  # noqa: E402
from lorekeeper.web import app as web_app  # noqa: E402
from lorekeeper.web import resize  # noqa: E402

from .test_web_art import KEY, env, series_env, short_world, undo  # noqa: E402,F401
from .test_web_previews import draw as draw_previews, got as got_previews, pipeline  # noqa: E402,F401

IMMUTABLE = "private, max-age=31536000, immutable"
NOIR = "Moody film noir, deep shadows, rain-slick streets, one hard light."


def jpeg(w=1376, h=768, seed=1) -> bytes:
    """A noisy photo-like JPEG about the size the image providers send (hundreds of KB)."""
    buf = io.BytesIO()
    Image.effect_noise((w, h), 40 + seed).convert("RGB").save(buf, "JPEG", quality=95)
    return buf.getvalue()


def check_copy(c, url, original: bytes, width=320, cache=IMMUTABLE, **params):
    """`url` with `?w=` answers a WebP no wider than `width`, smaller than the original, with `cache`."""
    path, _, query = url.partition("?")
    params = {**dict(parse_qsl(query)), **params}       # the URL's own query (`v`, `p`) kept beside `w`
    url = path
    r = c.get(url, params={"w": width, **params})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "image/webp", url
    assert r.headers["cache-control"] == cache, url
    assert len(r.content) < len(original), url
    im = Image.open(io.BytesIO(r.content))
    assert im.format == "WEBP" and im.width == width
    t = c.get(url, params={"thumb": 1, **params})
    assert t.headers["content-type"] == "image/webp" and Image.open(io.BytesIO(t.content)).width == 320
    return r


def put_picture(data_dir, text_hash, slug, rec, data):
    """File one picture in a set, as a run would (the manifest written beside it)."""
    folder = data_dir / "art" / text_hash / slug
    folder.mkdir(parents=True, exist_ok=True)
    (folder / rec["file"]).write_bytes(data)
    mf = folder / "art.json"
    m = json.loads(mf.read_text()) if mf.is_file() else art.blank(text_hash, slug)
    m["pictures"].append(rec)
    mf.write_text(json.dumps(m))


def record(pid, **kw):
    return {"id": pid, "file": f"{pid}.jpg", "mime": "image/jpeg", "kind": "plate", "target": "One", "chapter": "One",
            "from": "a1", "sources": [], "references": [], "inherits": [], "prompt": "A mill.", "notes": art.NOTE_VERSION, **kw}


def listed(c, key, style="ink"):
    return c.get(f"/api/library/{key}/art", params={"style": style}).json()["pictures"]


# ---- art sets


def test_the_bundled_example_index_set_serves_copies(env):
    """KEY is an index of the `examples` library, as the bundled Dracula is: its set is served like any other."""
    assert KEY.startswith("examples--")
    data = jpeg()
    pid = "p" + hashlib.sha256(data).hexdigest()[:8]
    put_picture(env.data, env.hash, "ink", record(pid, **{"from": env.doc["anchors"][0]["id"]}), data)
    url = next(p["url"] for p in listed(env.c, KEY) if p["id"] == pid)
    assert url == f"/api/art/{env.hash}/ink/{pid}"
    assert env.c.get(url).content == data
    for w in resize.WIDTHS:
        check_copy(env.c, url, data, width=w)


def test_an_earlier_series_books_set_serves_copies(series_env):
    c, _ = series_env
    data = jpeg(seed=2)
    pid = "p" + hashlib.sha256(data).hexdigest()[:8]
    put_picture(c.data_dir, c.hash_one, "ink", record(pid, kind="portrait", target="b1mira", **{"from": "b1a3"}), data)
    url = next(p["url"] for p in listed(c, "examples--one") if p["id"] == pid)
    assert url == f"/api/art/{c.hash_one}/ink/{pid}"
    check_copy(c, url, data)


def test_a_likeness_reference_from_another_style_serves_copies(env):
    face, scene = jpeg(seed=3), jpeg(seed=4)
    fid = "p" + hashlib.sha256(face).hexdigest()[:8]
    sid = "p" + hashlib.sha256(scene).hexdigest()[:8]
    put_picture(env.data, env.hash, "watercolour", record(fid, kind="portrait", target="mira"), face)
    put_picture(env.data, env.hash, "ink", record(sid, figures=[{"label": "A", "entity": "mira",
                                                                 "ref": {"set": "watercolour", "id": fid}}]), scene)
    pic = next(p for p in listed(env.c, KEY) if p["id"] == sid)
    ref = pic["figures"][0]["ref"]
    assert ref == f"/api/art/{env.hash}/watercolour/{fid}"         # figure_ref_url: the likeness's own set
    check_copy(env.c, ref, face, width=160)


def test_the_persons_reference_pictures_serve_copies(env):
    data = jpeg(seed=5)
    r = env.c.post(f"/api/library/{KEY}/art/refs", files={"file": ("mine.jpg", data, "image/jpeg")})
    assert r.status_code == 200, r.text
    url = r.json()["url"]
    assert url.startswith(f"/api/art/{env.hash}/refs/")
    plain = env.c.get(url)
    assert plain.content == data and plain.headers["cache-control"] == "max-age=86400"
    check_copy(env.c, url, data, width=160)


def test_a_fixed_pictures_before_serves_copies_and_stays_no_cache(env):
    env.key()
    data = jpeg(seed=6)
    pid = "p" + hashlib.sha256(data).hexdigest()[:8]
    put_picture(env.data, env.hash, "ink", record(pid, provider="gemini", model="gemini-nano-banana-2.1",
                                                  quality="draft", shape="landscape",
                                                  **{"from": env.doc["anchors"][0]["id"]}), data)
    r = env.c.post(f"/api/library/{KEY}/art/{pid}/fix", json={"faults": [{"what": "an extra hand", "where": "left"}]})
    assert r.status_code == 200, r.text
    before = r.json()["beforeUrl"]
    assert env.c.get(before).content == data
    check_copy(env.c, before, data, cache="no-cache")              # undo takes it away: never kept for good
    undo(env, r.json()["undo"])
    assert env.c.get(before, params={"w": 320}).status_code == 404


# ---- the style cards


def big_drawer(e):
    """The fake image model draws real JPEGs, as a provider does."""
    def draw(prompt, *, shape="landscape", quality="standard", references=(), **kw):
        e.image.calls.append({"prompt": prompt, "shape": shape, "quality": quality, "references": [r[0] for r in references]})
        return images.Drawn(jpeg(1024, 1024, seed=len(e.image.calls)), "image/jpeg", "fake-image", 0.03)
    e.image.draw = draw


def test_a_books_style_previews_serve_copies_behind_their_gate(env):
    env.key()
    big_drawer(env)
    assert draw_previews(env)["status"] == "done"
    ink = got_previews(env)["providers"]["gemini"]["ink"]["url"]
    original = env.c.get(ink)
    assert original.headers["cache-control"] == "no-cache"          # the original as before
    check_copy(env.c, ink, original.content)
    # a v that is not the listed one is still answered, but never kept for good
    path = ink.split("?")[0]
    assert env.c.get(path, params={"v": "1", "w": 320}).headers["cache-control"] == "no-cache"
    # the route's own gate still decides: a preview the GET would not show is 404 at every width
    assert env.c.get(f"/api/previews/{env.hash}/gemini/nope", params={"w": 320}).status_code == 404
    assert env.c.get(path, params={"w": 200}).status_code == 422
    assert env.c.delete(f"/api/library/{KEY}/previews").status_code == 200
    assert not (env.data / "art-cache" / "previews" / env.hash).exists()


@pytest.fixture
def no_saved_styles():
    yield
    art.SAVED_STYLES.clear()
    art.SAVED_STYLE_REFS = {}


def test_a_saved_styles_preview_and_reference_serve_copies(env, no_saved_styles):
    env.key()
    big_drawer(env)
    assert env.c.post("/api/styles", json={"name": "Moody noir", "text": NOIR}).status_code == 200
    got = env.c.post("/api/styles/moody-noir/preview", json={}).json()
    first = env.c.get(got["preview"])
    assert first.headers["cache-control"] == "no-cache"
    a = check_copy(env.c, got["preview"], first.content)
    # a new preview is a new copy, never the old one's
    again = env.c.post("/api/styles/moody-noir/preview", json={}).json()
    b = check_copy(env.c, again["preview"], env.c.get(again["preview"]).content)
    assert a.content != b.content
    assert env.c.get(got["preview"].split("?")[0], params={"v": "0", "w": 320}).headers["cache-control"] == "no-cache"
    ref = jpeg(seed=9)
    r = env.c.put("/api/styles/moody-noir/reference", files={"file": ("r.jpg", ref, "image/jpeg")})
    assert r.status_code == 200, r.text
    url = r.json()["reference"]
    assert env.c.get(url).headers["cache-control"] == "no-cache"
    check_copy(env.c, url, ref, width=160)
    cache = env.data / "art-cache" / "styles"
    assert list(cache.glob("moody-noir.ref.*.webp"))
    assert env.c.delete("/api/styles/moody-noir/reference").status_code == 200
    assert not list(cache.glob("moody-noir.ref.*.webp"))           # removing the picture takes its copies
    assert list(cache.glob("moody-noir.*.webp"))                    # and keeps the preview's
    assert env.c.delete("/api/styles/moody-noir").status_code == 200
    assert not list((env.data / "art-cache" / "styles").glob("moody-noir.*"))


# ---- without Pillow

NO_PILLOW_JPEG = jpeg(seed=7)       # made while Pillow is still there


@pytest.fixture
def no_pillow(monkeypatch):
    """Pillow made unimportable, as on a server whose venv was synced before the `web` extra had it."""
    for name in [m for m in sys.modules if m == "PIL" or m.startswith("PIL.")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "PIL", None)
    monkeypatch.setattr(resize, "_problem", [])
    monkeypatch.setattr(resize, "_warned", False)
    yield
    resize._problem.clear()


def test_without_pillow_every_route_serves_the_original_no_cache_and_says_so(env, no_pillow, no_saved_styles, caplog):
    assert resize.problem() and "PIL" in resize.problem()
    assert env.c.get("/api/about").json()["resizes"] is False
    data = NO_PILLOW_JPEG
    pid = "p" + hashlib.sha256(data).hexdigest()[:8]
    put_picture(env.data, env.hash, "ink", record(pid), data)
    with caplog.at_level("WARNING"):
        for w in (160, 320):
            r = env.c.get(f"/api/art/{env.hash}/ink/{pid}", params={"w": w})
            assert r.status_code == 200 and r.content == data and r.headers["cache-control"] == "no-cache"
            assert r.headers["content-type"] == "image/jpeg"
    assert sum("cannot make resized pictures" in m for m in caplog.messages) == 1        # logged once
    assert env.c.get(f"/api/art/{env.hash}/ink/{pid}").headers["cache-control"] == IMMUTABLE   # the original as ever
    up = env.c.post(f"/api/library/{KEY}/art/refs", files={"file": ("mine.jpg", data, "image/jpeg")}).json()
    r = env.c.get(up["url"], params={"w": 160})
    assert r.content == data and r.headers["cache-control"] == "no-cache"
    env.c.post("/api/styles", json={"name": "Moody noir", "text": NOIR})
    url = env.c.put("/api/styles/moody-noir/reference", files={"file": ("r.jpg", data, "image/jpeg")}).json()["reference"]
    r = env.c.get(url, params={"w": 160})
    assert r.content == data and r.headers["cache-control"] == "no-cache"
    assert not (env.data / "art-cache").exists() or not any(p.is_file() for p in (env.data / "art-cache").rglob("*"))


def test_without_pillow_the_server_warns_on_start(no_pillow, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr("uvicorn.run", lambda *a, **kw: None)
    assert cli.main(["web", "--no-auth", "--data", str(tmp_path / "data"), "--port", "8799"]) in (0, None)
    err = capsys.readouterr().err
    assert f"warning: {resize.WARNING}" in err
    assert "Pillow is missing" in err and "uv sync --extra web" in err and "pip install 'lorekeeper[web]'" in err


def test_with_pillow_there_is_no_warning_and_about_says_so(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(resize, "_problem", [])
    monkeypatch.setattr("uvicorn.run", lambda *a, **kw: None)
    assert cli.main(["web", "--no-auth", "--data", str(tmp_path / "data"), "--port", "8799"]) in (0, None)
    assert "Pillow" not in capsys.readouterr().err
    app = web_app.create_app(tmp_path / "d2", [], [], ollama_url="http://127.0.0.1:9", allowed_hosts=("testserver",), auth=False)
    with TestClient(app) as c:
        assert c.get("/api/about").json()["resizes"] is True
