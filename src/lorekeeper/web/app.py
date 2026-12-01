"""Local web UI: Studio (upload, configure, run and watch generation) and Reader (explore an index).

    uv run --extra web lorekeeper web            # http://127.0.0.1:8765

The server binds to localhost by default. Paths are never taken from requests: books are
addressed by content hash, indexes by keys from a server-side scan of known directories.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import gzip
import hashlib
import html
import json
import logging
import math
import os
import re
import shutil
import threading
import time
import urllib.request
from urllib.parse import quote
import uuid
from collections import OrderedDict
from decimal import Decimal
from dataclasses import asdict
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from .. import anchors as anchormod
from .. import art as artmod
from .. import ask as askmod
from .. import chapters as chaptersmod
from .. import epub, gating, images, llm, shown, text
from ..generate import slug
from . import art as artstore
from . import artmap
from . import auth as authmod
from . import bookorbit, position, protocol
from . import previews as previewsmod
from . import resize
from . import read as readmod
from . import styles as stylesmod
from .catalog import Catalog, series_num, story_chapters
from .community import KEEP, Community, CommunityError
from .editor import EditError, Editor, WordingError
from .identity import BadMerge, HiddenIdentity, Identity
from .jobs import (MAX_UPLOAD_BYTES, SIDE_KINDS, BookStore, JobManager, MissingKey, art_config, chapter_choice, describe, entity_run, is_story,
                   previews_config, run_limits, text_choice_config)
from .reading import Readings
from .secrets import Keys, SecretStore, mask

STATIC = Path(__file__).parent / "static"

NOT_FOUND_PAGE = """<!doctype html>
<html lang="en" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, minimum-scale=1">
<title>Page not found - Lorekeeper</title>
<script>try{var t=localStorage.getItem("lk-theme");if(t==="light"||t==="dark")document.documentElement.dataset.theme=t;}catch(e){}</script>
<link rel="stylesheet" href="/css/base.css">
<style>
main.nf{max-width:560px;margin:0 auto;padding:96px 24px}
main.nf h1{font-size:18px;margin:0 0 12px}
main.nf p{color:var(--text-2);margin:0 0 20px;overflow-wrap:anywhere}
main.nf nav{display:flex;gap:16px}
</style>
</head>
<body>
<main class="nf">
<h1>Page not found</h1>
<p>There is nothing at <code>{path}</code>.</p>
<nav><a href="/">Library</a><a href="/docs/">Docs</a></nav>
</main>
</body>
</html>
"""
# Words per second with the support check on, measured on a 16 GB M4; replaced by observed rates.
DEFAULT_THROUGHPUT = {"gemma4:12b-it-qat": 9.9, "qwen3.5:9b-q4_K_M": 13, "granite4.2:8b": 11,
                      "claude-haiku-5-5": 300}


class Library:
    """Index and series files found in a set of directories, plus EPUBs to map positions onto."""

    def __init__(self, index_dirs: list[tuple[str, Path]], epub_dirs: list[Path]) -> None:
        self.index_dirs, self.epub_dirs = index_dirs, epub_dirs
        self._described: dict[Path, tuple[tuple, dict]] = {}   # epub path → ((mtime_ns, size), edition meta)
        self._editions: dict[Path, tuple[float, str]] = {}   # epub path → (mtime, textHash)

    def _paths(self):
        """(key, label, path) of every candidate JSON file, in scan order; nothing is read."""
        for label, d in self.index_dirs:
            if not d.is_dir():
                continue
            for p in sorted(d.rglob("*.json")):
                if p.name.endswith((".state", ".report")) or ".events" in p.name:
                    continue
                yield f"{label}--{p.relative_to(d).with_suffix('').as_posix().replace('/', '--')}", label, p

    @staticmethod
    def _load(key: str, label: str, p: Path) -> dict | None:
        try:
            data = p.read_bytes()   # one read: the document and its digest describe the same bytes
            stamp = hashlib.blake2b(data, digest_size=16).hexdigest()
            doc = json.loads(data.decode())
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            return None
        if not isinstance(doc, dict) or doc.get("kind") not in ("index", "series"):
            return None
        return {"key": key, "path": p, "source": label, "doc": doc, "stamp": stamp}

    def scan(self) -> dict[str, dict]:
        found: dict[str, dict] = {}
        for key, label, p in self._paths():
            if (item := self._load(key, label, p)) is not None:
                found[key] = item
        return found

    def get(self, key: str) -> dict | None:
        """One scanned item by key, reading only the files that carry that key (what `scan().get(key)`
        returns, without reading and hashing the rest)."""
        item = None
        for k, label, p in self._paths():
            if k == key and (found := self._load(k, label, p)) is not None:
                item = found
        return item

    def summary(self) -> dict:
        indexes, series = [], []
        found = self.scan()
        # Same membership rule as `Identity.group`: an index with a series is writable only when every
        # index of that series is generated here; one without a series, when it is generated itself.
        foreign = {(it["doc"].get("series") or {}).get("id") for it in found.values()
                   if it["doc"].get("kind") == "index" and it["source"] != "generated"}
        for item in found.values():
            doc = item["doc"]
            if doc["kind"] == "series":
                series.append({"key": item["key"], "id": doc["id"], "title": doc["title"],
                               "books": doc["books"], "orders": doc["orders"], "defaultOrder": doc["defaultOrder"]})
                continue
            prov = doc.get("provenance", {})
            indexes.append({
                "key": item["key"], "source": item["source"], "id": doc.get("id"),
                "title": doc.get("work", {}).get("title"), "authors": doc.get("work", {}).get("authors", []),
                "series": doc.get("series"), "complete": doc.get("coverage", {}).get("complete"),
                "bookKind": doc.get("bookKind"),
                "writable": item["source"] == "generated" and ((doc.get("series") or {}).get("id") not in foreign
                                                               or not (doc.get("series") or {}).get("id")),
                "entities": len(doc.get("entities", [])), "anchors": len(doc.get("anchors", [])),
                "model": (prov.get("generator") or {}).get("model"), "updated": prov.get("updated") or prov.get("created"),
                "textHashes": [e.get("textHash") for e in doc.get("editions", [])],
                "hasEdition": any(self.edition_path(e.get("textHash", "")) for e in doc.get("editions", [])),
            })
        return {"indexes": indexes, "series": series}

    def describe_edition(self, p: Path) -> dict:
        """`describe(p)` plus `blockWords`, remembered per file (mtime, size): parsing a large EPUB takes
        half a second and the Reader asks every time it opens."""
        st = p.stat()
        stamp = (st.st_mtime_ns, st.st_size)
        hit = self._described.get(p)
        if hit is None or hit[0] != stamp:
            book = epub.read(p)   # parsed once for both
            meta = describe(p, book)
            meta["blockWords"] = [len(b.words) for b in book.blocks]
            for gone in [q for q in self._described if q != p and not q.exists()]:
                del self._described[gone]
            hit = self._described[p] = (stamp, meta)
        return copy.deepcopy(hit[1])

    def edition_path(self, text_hash: str) -> Path | None:
        if not text_hash:
            return None
        for d in self.epub_dirs:
            if not d.is_dir():
                continue
            for p in d.rglob("*.epub"):
                mtime = p.stat().st_mtime
                cached = self._editions.get(p)
                if cached is None or cached[0] != mtime:
                    try:
                        h = text.text_hash(b.words for b in epub.blocks(p))
                    except Exception:
                        h = ""
                    self._editions[p] = cached = (mtime, h)
                if cached[1] == text_hash:
                    return p
        return None


LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")


def lorekeeper_version() -> str:
    """The installed package's version, else pyproject.toml's (a checkout run without installing), else "unknown"."""
    try:
        from importlib.metadata import version
        return version("lorekeeper")
    except Exception:
        pass
    try:
        import tomllib
        with open(Path(__file__).resolve().parents[3] / "pyproject.toml", "rb") as f:
            return str(tomllib.load(f)["project"]["version"])
    except Exception:
        return "unknown"


class Revalidated(StaticFiles):
    """Static files the browser must check before reuse (a 304 when unchanged). Without it a browser guesses a
    lifetime from Last-Modified and, after an upgrade, runs new scripts against old styles or the reverse."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


class JsonGzip:
    """gzip for JSON answers over 1 KB, when the client accepts it. Nothing else is touched: pictures and EPUBs are already
    compressed and the run log (`text/event-stream`) must reach the browser event by event."""

    MIN = 1024

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        h = {k.lower(): v for k, v in scope["headers"]}
        if b"gzip" not in h.get(b"accept-encoding", b"") or b"text/event-stream" in h.get(b"accept", b""):
            return await self.app(scope, receive, send)
        start: dict | None = None
        chunks: list[bytes] = []
        passthrough = False

        async def wrap(msg):
            nonlocal start, passthrough
            if passthrough:
                return await send(msg)
            if msg["type"] == "http.response.start":
                hd = {k.lower(): v for k, v in msg["headers"]}
                ctype = hd.get(b"content-type", b"")
                if (msg["status"] in (200, 201, 400, 404, 409, 422) and (ctype.startswith(b"application/json")
                        or ctype.startswith(b"application/problem+json")) and b"content-encoding" not in hd):
                    start = msg
                    return
                passthrough = True
                return await send(msg)
            if msg["type"] != "http.response.body":
                return await send(msg)
            chunks.append(msg.get("body", b""))
            if msg.get("more_body"):
                return
            body = b"".join(chunks)
            headers = [(k, v) for k, v in start["headers"] if k.lower() != b"content-length"]
            if len(body) >= self.MIN:
                body = gzip.compress(body, 5)
                headers += [(b"content-encoding", b"gzip")]
            vary = [i for i, (k, _) in enumerate(headers) if k.lower() == b"vary"]
            if vary:
                if b"accept-encoding" not in headers[vary[0]][1].lower():
                    headers[vary[0]] = (b"vary", headers[vary[0]][1] + b", Accept-Encoding")
            else:
                headers.append((b"vary", b"Accept-Encoding"))
            headers.append((b"content-length", str(len(body)).encode()))
            await send({**start, "headers": headers})
            await send({"type": "http.response.body", "body": body})

        await self.app(scope, receive, wrap)


def decimal_position(raw: str) -> float | None:
    """A fraction 0..1 written in plain ASCII decimal notation with any number of decimals (a JS float is up to 17
    digits), at most 32 characters; None for anything else (exponent, nan, sign, space, non-ASCII digits). The float
    is never later than the exact decimal sent: one that rounds up (0.9999999999999999 is 1.0) steps down a float."""
    if len(raw) > 32 or not re.fullmatch(r"[01]?(\.[0-9]+)?|[01]\.?", raw) or not re.search(r"[0-9]", raw):
        return None
    d = Decimal(raw)
    if d > 1:
        return None
    f = float(d)
    if Decimal(f) > d:
        f = math.nextafter(f, 0.0)
    return f if 0 <= f <= 1 else None


def create_app(data_dir: Path, index_dirs: list[tuple[str, Path]], epub_dirs: list[Path],
               ollama_url: str = "http://localhost:11434",
               allowed_hosts: tuple[str, ...] | None = LOCAL_HOSTS,
               api_token: str | None = None, auth: bool = True, initial_password: str | None = None,
               log=authmod.say, auth_clock=time.monotonic) -> FastAPI:
    """allowed_hosts=None disables the Host check (only for deliberate remote access).

    auth=True puts an admin sign-in in front of /api (see web/auth.py); the first start creates the
    account and logs its initial password through `log`."""
    accounts = authmod.Auth(data_dir / "auth.json", auth_clock) if auth else None
    if accounts:
        accounts.ensure_admin(initial_password, log)
    secrets = SecretStore(data_dir / "secrets.json")
    readings = Readings(data_dir / "reading.json")
    keys = Keys(secrets)
    books = BookStore(data_dir / "books")
    jobs = JobManager(data_dir / "jobs", books, data_dir / "indexes", ollama_url,
                      keys=keys.get, provider_config=keys.config,
                      prior_for=lambda job: catalog.prior_indexes(job.config.get("catalog_key", "")),
                      distinct_for=lambda job: distinct_for(job),
                      previous_for=lambda job: catalog.previous_index(job.config.get("catalog_key", ""), job.book_id, job.output))
    arts = artstore.ArtStore(data_dir)
    jobs.art_store = arts
    style_store = stylesmod.StyleStore(data_dir)     # saved picture styles; also gives art.style_sentence their words
    preview_store = previewsmod.PreviewStore(data_dir)   # a book's own style previews (web/previews.py), never an art set
    jobs.previews = preview_store
    jobs.preview_styles = lambda: {st["slug"]: st["text"] for st in style_store.all()}
    library = Library([("generated", data_dir / "indexes"), ("community", data_dir / "community" / "indexes"),
                       *index_dirs], [data_dir / "books", *epub_dirs])
    catalog = Catalog(data_dir, books, jobs, library)

    def distinct_for(job) -> set:
        """Pairs of entity ids a person marked "not the same", for the group this run writes into:
        the series (`series:<id>`), else the index file itself, so a build never re-merges them."""
        sid = job.config.get("series_id")
        if sid:
            gid = f"series:{sid}"
        else:
            rel = Path(job.output).relative_to(data_dir / "indexes").with_suffix("").as_posix()
            gid = f"generated--{rel.replace('/', '--')}"
        pairs = set(identity.distinct(gid))
        if not sid:   # a standalone book's pairs live under the key of the version they were marked on
            got = catalog.previous_version(job.config.get("catalog_key", ""), job.book_id, job.output)
            if got:
                pairs |= set(identity.distinct(got[0]))
        return pairs

    def pick_model(tier: str = "cheap") -> dict:
        """The model for small jobs over the whole cast (pairs, questions): the first configured cloud
        provider's `tier` model (Claude first), else local Ollama with the default model unless a build
        is using it. {"model": backend or None, "provider", "name", "local", "reason"}."""
        for p in jobs.configured():
            spec = llm.PROVIDERS[p]
            name = keys.config(p).get("model") if p == "custom" else spec[tier]
            if name:
                return {"model": jobs.cloud_model(p, name), "provider": p, "name": name, "local": False, "reason": None}
        none = {"model": None, "provider": None, "name": None, "local": False, "reason": "no-model"}
        try:
            with urllib.request.urlopen(f"{ollama_url}/api/tags", timeout=2) as r:
                models = [m["name"] for m in json.loads(r.read()).get("models", [])]
        except (OSError, ValueError):
            return none
        if llm.DEFAULT_MODEL not in models:
            return none
        # A pictures run writes its prompts with a cloud model: it counts only when its text provider is Ollama.
        busy = any(j.status in ("running", "stopping")
                   and (j.config.get("provider") or ("" if j.kind in SIDE_KINDS else "ollama")) == "ollama"
                   for j in jobs.jobs.values())
        # one Ollama model at a time: don't compete with a running build
        return {"model": None if busy else llm.make("ollama", llm.DEFAULT_MODEL, url=ollama_url),
                "provider": "ollama", "name": llm.DEFAULT_MODEL, "local": True,
                "reason": "ollama-busy" if busy else None}

    def judge_model(tier: str = "cheap"):
        """For proposing pairs from the whole cast: see `pick_model`."""
        return pick_model(tier)["model"]

    def strong_judge_model():
        """The strong model of the same provider judges the pairs (a few hundred short pairs cost cents
        and the verdicts decide merges); otherwise the same model as `judge_model`."""
        return judge_model("strong")

    identity = Identity(data_dir, library, catalog, jobs, checker=judge_model, judge_checker=strong_judge_model)
    covers = data_dir / "bookorbit" / "covers"

    # ---- Book Orbit connection (session = rotating refresh token, kept with the other secrets)
    # One client at a time, so overlapping calls share one refresh lock. `gen` names the stored session: a sign-in
    # and a disconnect bump it, and a client's saves are dropped once its generation is gone.
    bo: dict = {"client": None, "gen": 0}
    bo_lock = threading.RLock()
    bo_live: dict[str, dict] = {}    # book id → last status Book Orbit itself told us; cleared on (dis)connect

    def session_saver(gen: int):
        def save(sess: bookorbit.Session, expect: str | None) -> bool:
            """Compare-and-set (see `BookOrbit`): never writes over a newer state."""
            with bo_lock:
                if bo["gen"] != gen:
                    return False
                if expect is not None:
                    raw = secrets.get("bookorbit")
                    if not raw or json.loads(raw).get("refresh_token") != expect:
                        return False
                secrets.set("bookorbit", json.dumps(sess.__dict__))
                return True
        return save

    def bo_client() -> bookorbit.BookOrbit:
        with bo_lock:
            if bo["client"] is None:
                raw = secrets.get("bookorbit")
                if not raw:
                    raise HTTPException(409, "Book Orbit isn't connected. Connect it in Settings.")
                bo["client"] = bookorbit.BookOrbit(bookorbit.Session(**json.loads(raw)), session_saver(bo["gen"]))
            client = bo["client"]
        if client.signed_out():           # expired or refused: no request is made
            raise bookorbit.BookOrbitSignedOut()
        return client

    def bo_status() -> dict:
        """The connection as stored. Polled, so it never calls Book Orbit: an expired refresh token or one
        Book Orbit refused (remembered in the session) reads as signed out."""
        raw = secrets.get("bookorbit")
        cache = catalog.bookorbit_cache()
        synced = catalog.bookorbit_synced()
        if not raw:
            return {"state": "disconnected", "connected": False, "synced": synced}
        sess = json.loads(raw)
        out = bookorbit.session_signed_out(sess)
        on = catalog.state().get("bookorbitLibraries")
        libs = [{**lib, "enabled": on is None or lib["id"] in on} for lib in cache.get("libraries", [])]
        return {"state": "signed-out" if out else "connected", "connected": not out,
                **({"message": bookorbit.SIGNED_OUT} if out else {}),
                "url": sess["url"], "username": sess["username"], "name": sess.get("name"),
                "sessionExpires": sess.get("refresh_expires_at"), "synced": synced,
                "libraries": libs, "librariesChosen": on is not None,
                "books": len(catalog.bookorbit_books()),
                "skipped": sum(lib.get("skipped", 0) for lib in libs if lib["enabled"])}

    def prepare(key: str) -> str:
        """Make sure the book's EPUB is on this machine; returns its local book id."""
        e = catalog.entry(key)
        if e is None:
            raise HTTPException(404, "no such book")
        if e["localId"]:
            return e["localId"]
        if e["source"] != "bookorbit":
            raise HTTPException(409, "this book has no file")
        b = next((x for x in catalog.bookorbit_books() if f"bo:{x['id']}" == key), None)
        if not b or not b.get("epubFileId"):
            raise HTTPException(409, "Book Orbit has no EPUB for this book, so there's no text to index.")
        try:
            data = bo_client().download_text_epub(b["epubFileId"])
            meta = books.add(data, f"{b['title']}.epub")
        except bookorbit.BookOrbitSignedOut:
            raise                                   # 409 bookorbit-signed-out, by its handler
        except bookorbit.BookOrbitError as ex:
            raise HTTPException(502, str(ex)) from ex
        except ValueError as ex:
            raise HTTPException(422, f"Book Orbit's file couldn't be read as an EPUB: {ex}") from ex
        catalog.update_state(lambda st: st["links"].__setitem__(key, meta["id"]))
        return meta["id"]

    def write_manifest(series_id: str) -> None:
        manifest = catalog.series_manifest(series_id)
        if manifest:
            (data_dir / "indexes").mkdir(parents=True, exist_ok=True)
            (data_dir / "indexes" / f"{series_id}.series.json").write_text(json.dumps(manifest, indent=2))

    def submit_for(key: str, config: dict):
        """Queue a build for a catalog book, with series ids filled in from the catalog."""
        local = prepare(key)
        e = catalog.entry(key)
        config = {**config, "catalog_key": key}
        if e["series"] and not config.get("series_id"):
            config["series_id"] = e["series"]["id"]
            config["book_key"] = slug(e["title"])
            write_manifest(e["series"]["id"])
        story = story_chapters(books.get(local))
        if not config.get("chapters"):
            config["chapters"] = story or None
        config["whole_story"] = bool(story) and set(story) <= set(config.get("chapters") or [])
        return jobs.submit(local, config)
    app = FastAPI(title="Lorekeeper", docs_url="/api/docs", redoc_url=None)
    app.state.auth = accounts
    app.state.jobs = jobs
    app.mount("/static", Revalidated(directory=STATIC), name="static")
    app.include_router(stylesmod.router(style_store, jobs.image_model, lambda: jobs.describe_model()))   # /api/styles: the picker's styles and previews
    # The docs site (static/docs) links ../css, ../fonts and ../vendor so that it works unchanged when
    # `lorekeeper docs export` copies it to a static host. Serve those folders at the root to match.
    app.mount("/docs", Revalidated(directory=STATIC / "docs", html=True), name="docs")
    for folder in ("css", "fonts", "vendor"):
        app.mount(f"/{folder}", Revalidated(directory=STATIC / folder), name=f"docs-{folder}")

    app.add_middleware(JsonGzip)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # DNS rebinding: a hostile site resolving its own name to 127.0.0.1 still sends its Host.
        host = request.headers.get("host", "").rsplit(":", 1)[0].strip("[]")
        if allowed_hosts is not None and host not in allowed_hosts:
            return JSONResponse({"detail": "forbidden host"}, status_code=403)
        # CSRF: other origins can't send a custom header without a CORS preflight, which we never allow.
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("x-lorekeeper") != "1":
            return JSONResponse({"detail": "missing X-Lorekeeper header"}, status_code=403)
        if accounts:
            path = request.url.path
            protected = (path.startswith("/api/") and not path.startswith("/api/auth/")) or path == "/openapi.json"
            user = accounts.session_for(request.cookies.get(authmod.COOKIE))
            request.state.user = user
            if protected:
                if not user:
                    return JSONResponse({"detail": "Sign in required"}, status_code=401)
                if accounts.user(user).get("mustChangePassword"):
                    return JSONResponse({"detail": "Choose a new password first",
                                         "code": "password-change-required"}, status_code=403)
        return await call_next(request)

    def secure_request(request: Request) -> bool:
        return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"

    def set_cookie(request: Request, response, token: str) -> None:
        response.set_cookie(authmod.COOKIE, token, max_age=30 * 24 * 3600, path="/", httponly=True,
                            samesite="lax", secure=secure_request(request))

    def need_auth() -> None:
        if not accounts:
            raise HTTPException(404, "Sign-in is off")

    async def json_body(request: Request) -> dict:
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "expected a JSON object")
        return body

    def throttled(key: tuple) -> JSONResponse | None:
        wait = accounts.throttle.wait(key)
        if wait:
            return JSONResponse({"detail": f"Too many attempts. Try again in {wait} {'second' if wait == 1 else 'seconds'}."},
                                status_code=429, headers={"Retry-After": str(wait)})
        return None

    @app.get("/api/auth/session")
    def auth_session(request: Request):
        if not accounts:
            return {"auth": False}
        user = getattr(request.state, "user", None)
        if not user:
            return {"auth": True, "user": None, "setup": accounts.setup()}
        return {"auth": True, "user": accounts.public_user(user)}

    @app.post("/api/auth/login")
    async def auth_login(request: Request):
        need_auth()
        body = await json_body(request)
        username, password = str(body.get("username") or ""), str(body.get("password") or "")
        key = (username.strip().lower(), request.client.host if request.client else "")
        if (blocked := throttled(key)):
            return blocked
        name = accounts.authenticate(username, password)
        if not name:
            accounts.throttle.fail(key)
            return JSONResponse({"detail": "Wrong username or password"}, status_code=401)
        accounts.throttle.clear(key)
        old = request.cookies.get(authmod.COOKIE)
        if old:
            accounts.delete_session(old)
        response = JSONResponse({"user": accounts.public_user(name)})
        set_cookie(request, response, accounts.create_session(name))
        return response

    @app.post("/api/auth/logout")
    def auth_logout(request: Request):
        need_auth()
        accounts.delete_session(request.cookies.get(authmod.COOKIE))
        response = JSONResponse({"ok": True})
        response.delete_cookie(authmod.COOKIE, path="/", httponly=True, samesite="lax",
                               secure=secure_request(request))
        return response

    @app.post("/api/auth/password")
    async def auth_password(request: Request):
        need_auth()
        user = getattr(request.state, "user", None)
        if not user:
            return JSONResponse({"detail": "Sign in required"}, status_code=401)
        body = await json_body(request)
        current, new = str(body.get("current") or ""), str(body.get("new") or "")
        key = (user, request.client.host if request.client else "")
        if (blocked := throttled(key)):
            return blocked
        if not accounts.authenticate(user, current):
            accounts.throttle.fail(key)
            return JSONResponse({"detail": "Wrong current password"}, status_code=401)
        accounts.throttle.clear(key)
        if (problem := authmod.check_password(new, current)):
            raise HTTPException(400, problem)
        accounts.set_password(user, new)
        old = request.cookies.get(authmod.COOKIE)
        accounts.delete_session(old)
        accounts.delete_other_sessions(user, None)
        response = JSONResponse({"user": accounts.public_user(user)})
        set_cookie(request, response, accounts.create_session(user))
        return response

    def job_json(job, request: Request | None = None, p: str | None = None, finished: str | None = None,
                 read: str | None = None) -> dict:
        """A run as the API answers it. With a `request` the chapter names in `progress` and `error` that lie past the
        reader's position are replaced by their unread names (SPEC §7.5); `finished=all`, or the job's book id in `read`
        (comma separated), says the book has been read ("I've read this book"). Without a request it is the plain record."""
        d = {**asdict(job), "output_name": Path(job.output).name,
             **({"index": job.config.get("index_key")} if job.kind in SIDE_KINDS else {})}
        gate = job_gate(job, request, p, finished, read) if request is not None else None
        if gate:
            for k in ("progress", "report"):
                if d.get(k) is not None:
                    d[k] = gate.clean(d[k])
            d["error"] = ERROR_TEXT if d.get("error") else d.get("error")
            d["config"] = gate.config(d["config"])
        return d

    mask_books: dict[tuple, tuple] = {}    # (epub path, mtime) -> (book, rows)

    SAFE_LOG = re.compile(r"^(stop requested|resuming: \d+ chunks already done|"
                          r"(descriptions|book arcs): \d+ written \([^)]*\))$")
    CHUNK_LOG = re.compile(r"^\[(\d+)(?:/\d+)?\] (.+)$")
    PART_SUFFIX = re.compile(r"\s*\((?:part )?\d+\)$")
    KEEP_STR = {"type", "phase", "last", "status", "resumeFrom", "provider", "t"}
    # `reason` is kept only as one of the run's own codes; anything else under it is a sentence about the book
    REASON_CODES = {"no-key", "stopped", "refused", "dropped", "cap", "restarted"}
    REASON_MAP = {"server restarted": "restarted"}
    # lists of what was dropped or skipped name later material (a name in a prompt, the provider's own words)
    NEVER_KEYS = {"reasons", "skipped", "trace", "added"}
    TOTAL_KEYS = {"total", "chunks", "words", "cost", "drawn", "refused", "cost_usd", "text_cost_usd", "text_costs",
                  "checked", "fixed", "fix_refused", "checks"}
    PAIRS = {"art", "previews", "portraits", "arcs"}
    ERROR_TEXT = "The run stopped with an error. Mark the book read to see it."
    CONFIG_TARGETS = {"entities", "until", "finished"}     # what a pictures run was asked to draw: entry ids and a position
    DROP = object()

    class JobGate:
        """What a run may say to a reader who has not said the book is read (SPEC §7.5): numbers, fixed words and chapter
        names (by `chapter_shown`), never a sentence the book or the index produced. Strings are dropped unless they are
        a phase or a state, a run's own reason code, a chapter title (replaced by its name), or a log line of a known shape.
        `known`: the reader's position is known (from the request or held), so no total of the book goes out."""
        def __init__(self, rows, book, at, known=None):
            self.at, self.book = at, book
            self.placed = gated_rows(rows, book, at) if book is not None else []
            self.known = (at is not None) if known is None else known

        def title(self, text):
            """A structured chapter field: the chapter's name at this position; None unless it is exactly one chapter's title."""
            if not isinstance(text, str) or not self.placed:
                return None
            want = PART_SUFFIX.sub("", text.strip()).lower()
            c = next((c for c in self.placed if str(c.get("title") or "").strip().lower() == want), None)
            return shown.chapter_shown(c, self.at) if c else None

        def line(self, text):
            if not isinstance(text, str):
                return None
            if SAFE_LOG.match(text):
                if self.known:      # the number is the whole stage's: the same words without it
                    text = re.sub(r"^resuming: \d+ chunks", "resuming: chunks", text)
                    text = re.sub(r"^((?:descriptions|book arcs)): \d+ written \(.*\)$", r"\1 written", text)
                return text
            m = CHUNK_LOG.match(text)
            name = self.title(m.group(2)) if m else None
            return f"[{m.group(1)}] {name}" if name else None

        def clean(self, v, key=None):
            if v is None or isinstance(v, (bool, int, float)):
                return v
            if isinstance(v, str):
                if key == "chapter":
                    name = self.title(v)
                    return DROP if name is None else name
                if key == "line":
                    name = self.line(v)
                    return DROP if name is None else name
                if key == "error":
                    return ERROR_TEXT
                if key == "reason":
                    v = REASON_MAP.get(v, v)
                    return v if v in REASON_CODES else DROP
                return v if key in KEEP_STR else DROP
            if isinstance(v, list):
                if self.known and key in PAIRS and v:
                    return [v[0]]
                return [x for x in (self.clean(i) for i in v) if x is not DROP and x != {}]
            if isinstance(v, dict):
                if key == "noKey":      # names a provider only
                    return v
                out = {}
                for k, x in v.items():
                    if k in NEVER_KEYS or (self.known and k in TOTAL_KEYS):
                        continue
                    c = self.clean(x, k)
                    if c is DROP or (isinstance(x, list) and x and not c):     # a list of text left nothing
                        continue
                    out[k] = c
                if "line" in v and v.get("type") == "log":
                    out.setdefault("line", None)
                return out
            return DROP

        def event(self, e: dict) -> dict:
            out = self.clean({k: v for k, v in e.items() if k != "n"})
            return {**out, "n": e["n"]}

        def config(self, cfg: dict) -> dict:
            """The submitted config without what the pictures run was asked to draw (entry ids, a position); chapter numbers stay."""
            out = {k: v for k, v in cfg.items() if k not in CONFIG_TARGETS}
            if isinstance(out.get("art"), dict):
                out["art"] = {k: v for k, v in out["art"].items() if k not in CONFIG_TARGETS}
            return out

    def job_gate(job, request: Request, p, finished, read) -> JobGate | None:
        """None when the request says this run's book is read (`finished=all`, or its upload id or index key in `read`):
        the run is then whole. Else the gate for this reader, from the book's own file (the upload, or the index of a
        pictures run) and the position the request or the Reader's last report gives; with no book file nothing can be
        told apart, so no chapter is named, and a known position still holds the totals back."""
        whole, _ = split_finished(finished)
        said = {x.strip() for x in (read or "").split(",")}      # a run's book: its upload id, or the index a pictures run draws
        if whole or ({job.book_id, job.config.get("index_key")} - {None, ""}) & said:
            return None
        path_, meta = None, {}
        try:
            path_, meta = books.path(job.book_id), books.get(job.book_id)
        except (KeyError, OSError, ValueError):
            item = library.get(art_key_for(job) or "")
            if item and (path_ := index_book_file(item["doc"])) is not None:
                meta = {"textHash": artstore.text_hash(item["doc"])}
        text_hash = meta.get("textHash") or job.config.get("text_hash") or ""
        reach = reach_of(request, lambda: keys_of_hash(text_hash, request) or ([job.config["index_key"]] if job.config.get("index_key") else []), p, finished)
        if path_ is None:
            return JobGate([], None, None, known=reach.known)
        sig = (str(path_), path_.stat().st_mtime)
        if sig not in mask_books:
            if len(mask_books) > 32:
                mask_books.clear()
            b = parsed(path_)
            mask_books[sig] = (b, book_rows(path_, b))
        book, rows = mask_books[sig]
        return JobGate(rows, book, at_of(reach, book), known=reach.known)

    @app.get("/")
    def root():
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    def repo_markdown(name: str):
        """Read-only copy of a repository file for the docs site; absent in an installed wheel."""
        path = Path(__file__).resolve().parents[3] / name
        if not path.is_file():
            raise HTTPException(404, f"{name} is not part of this installation")
        return FileResponse(path, media_type="text/markdown; charset=utf-8")

    @app.get("/spec.md", include_in_schema=False)
    def spec_md():
        return repo_markdown("SPEC.md")

    @app.get("/readme.md", include_in_schema=False)
    def readme_md():
        return repo_markdown("README.md")

    @app.get("/api/about")
    def about():
        """The version of Lorekeeper this server runs (Settings shows it), and `resizes`: whether pictures are served at
        smaller sizes (False when Pillow is missing, so every thumbnail is the full picture; Settings, Pictures says so).
        Never fails: "unknown" when neither the installed package nor pyproject.toml says."""
        return {"version": lorekeeper_version(), "resizes": resize.problem() is None}

    @app.get("/api/ollama")
    def ollama_status():
        def get(path: str):
            with urllib.request.urlopen(f"{ollama_url}{path}", timeout=3) as r:
                return json.load(r)
        try:
            tags, ps = get("/api/tags"), get("/api/ps")
        except Exception as e:
            return {"ok": False, "error": str(e), "url": ollama_url, "models": [], "loaded": [],
                    "default": llm.DEFAULT_MODEL, "throughput": {**DEFAULT_THROUGHPUT, **jobs.throughput()}}
        models = [{"name": m["name"], "size": m.get("size"), "family": m.get("details", {}).get("family"),
                   "parameters": m.get("details", {}).get("parameter_size")} for m in tags.get("models", [])]
        return {"ok": True, "url": ollama_url, "models": models, "loaded": [m["name"] for m in ps.get("models", [])],
                "default": llm.DEFAULT_MODEL, "throughput": {**DEFAULT_THROUGHPUT, **jobs.throughput()}}

    check_cache: dict = {}

    def check_anthropic(key: str | None) -> tuple[bool, str | None]:
        """Try a free, read-only call with this key (None = the SDK's own credential lookup)."""
        try:
            import anthropic
        except ImportError:
            return False, "Install the Claude extra: uv sync --extra claude"
        try:
            anthropic.Anthropic(api_key=key, timeout=8, max_retries=0).models.list(limit=1)
            return True, None
        except anthropic.AuthenticationError:
            return False, "Anthropic rejected this API key."
        except anthropic.PermissionDeniedError:
            return False, "This API key doesn't have access to the Messages API."
        except anthropic.APIConnectionError:
            return False, "Couldn't reach the Anthropic API. Check your internet connection."
        except Exception as e:  # missing credentials and anything unexpected
            if "api_key" in str(e).lower() or "credential" in str(e).lower() or "auth" in str(e).lower():
                return False, "No Anthropic API key yet."
            return False, f"Claude check failed: {type(e).__name__}"

    def check_provider(pid: str, key: str | None, base_url: str | None = None) -> tuple[bool, str | None, list[dict]]:
        """(ok, error, live models as {id, text}). A free call: models.list for Anthropic, GET /models otherwise (Gemini's
        native list). `text` says whether the provider's list shows the model can write text (`llm.live_models`)."""
        spec = llm.PROVIDERS[pid]
        if spec["kind"] == "anthropic":
            ok, error = check_anthropic(key)
            return ok, error, []
        if pid != "custom" and not key:
            return False, f"No {spec['label']} API key yet.", []
        try:
            rows = llm.live_models(pid, key, base_url)
            return True, None, [r if isinstance(r, dict) else {"id": r, "text": True} for r in rows]
        except llm.ProviderError as e:
            if pid == "custom" and e.status in (404, 405):
                return True, None, []   # a server without /models: nothing to verify against
            return False, str(e), []

    def provider_status(pid: str, fresh: bool = False) -> dict:
        """Everything the UI needs about one provider. The key is only ever returned masked."""
        spec = llm.PROVIDERS[pid]
        cfg = keys.config(pid)
        key = keys.get(pid)
        configured = bool(key) or (pid == "custom" and bool(cfg.get("base_url")))
        sig = (key, cfg.get("base_url"))
        cached = check_cache.get(pid)
        if configured and (fresh or not cached or cached["sig"] != sig or cached["t"] < time.time() - 120):
            ok, error, live = check_provider(pid, key, cfg.get("base_url"))
            cached = check_cache[pid] = {"sig": sig, "t": time.time(), "ok": ok, "error": error, "live": live}
        elif not configured:
            cached = None
        presets = [{"id": m["id"], "label": m["label"], "price": m["price"], "tier": m["tier"]} for m in spec["models"]]
        known = {m["id"] for m in presets}
        rows = [r for r in (cached or {}).get("live", []) if r["id"] not in known]
        # liveModels: what can write text (every text model select, and the writer checks); otherModels: the rest the
        # provider lists (music, speech, images, embeddings), for a table that shows everything
        live = [{"id": r["id"], "label": r["id"], "price": None, "tier": None, "text": True} for r in rows if r["text"]]
        other = [{"id": r["id"], "label": r["id"], "price": None, "tier": None, "text": False} for r in rows if not r["text"]]
        img = llm.IMAGE_PROVIDERS.get(pid)
        # The image models the person may choose: names, prices per quality (a number, per shape, or absent = unknown)
        # and the quality levels each offers. None for a provider that cannot draw.
        images = {"default": img["default"], "cheap": img["cheap"], "strong": img["strong"],
                  "models": [{"id": m["id"], "label": m["label"], "tier": m["tier"], "price": m["price"],
                              "levels": list(m.get("levels") or img["quality"]),
                              # whether the person's own reference pictures go to it as pictures (else described in words)
                              "references": image_takes(pid, m["id"])} for m in img["models"]]} if img else None
        return {"id": pid, "label": spec["label"], "kind": spec["kind"], "key_url": spec["key_url"], "key_env": spec["key_env"],
                "configured": configured, "source": keys.source(pid), "masked": keys.masked(pid),
                "ok": bool(cached and cached["ok"]), "error": cached["error"] if cached else None,
                "base_url": cfg.get("base_url") or spec["base_url"], "model": cfg.get("model"),
                "models": presets, "liveModels": live, "otherModels": other,
                "default": spec["default"] or cfg.get("model"), "cheap": spec["cheap"] or cfg.get("model"),
                "strong": spec["strong"] or cfg.get("model"), "images": images}

    def provider_id(pid: str) -> str:
        pid = "claude" if pid == "anthropic" else pid
        if pid not in llm.PROVIDERS:
            raise HTTPException(404, f"unknown provider {pid!r}")
        return pid

    def text_models(pid: str) -> set[str]:
        """The text model ids a provider lists right now (presets and live, as Settings shows them)."""
        st = provider_status(pid)
        return {m["id"] for m in st["models"] + st["liveModels"]} | ({st["model"]} if st.get("model") else set())
    jobs.text_models = text_models

    def image_takes(provider: str, model: str) -> bool:
        """Whether an image model takes pictures as input (`llm.image_takes_references`; every listed one does today)."""
        fn = getattr(llm, "image_takes_references", None)
        return True if fn is None else bool(fn(provider, model))

    def describer_ref() -> dict | None:
        """{provider, model} of the model that would describe the person's reference pictures for an image model that takes
        none (`JobManager.describe_model`), or None when no model set up here can see pictures."""
        try:
            return artmod.model_ref(jobs.describe_model())
        except Exception:
            return None

    @app.get("/api/providers")
    def list_providers(fresh: bool = False):
        return {"providers": [provider_status(p, fresh) for p in llm.PROVIDERS],
                "throughput": {**DEFAULT_THROUGHPUT, **jobs.throughput()}, "describe": describer_ref()}

    @app.get("/api/claude")
    def claude_status(fresh: bool = False):
        """Legacy shape of the Claude status, kept for older clients."""
        st = provider_status("claude", fresh)
        models = [{"name": m["id"], "label": m["label"], "price_in": m["price"][0], "price_out": m["price"][1]}
                  for m in st["models"]]
        return {**st, "models": models, "default": llm.DEFAULT_CLAUDE_MODEL,
                "throughput": {**DEFAULT_THROUGHPUT, **jobs.throughput()}}

    @app.put("/api/providers/{pid}")
    async def set_provider(pid: str, request: Request):
        legacy = pid == "anthropic"
        pid = provider_id(pid)
        spec = llm.PROVIDERS[pid]
        body = await request.json()
        key = (body.get("key") or body.get("api_key") or "").strip()
        base_url = (body.get("base_url") or "").strip().rstrip("/") or None
        model = (body.get("model") or "").strip() or None
        if any(c.isspace() for c in key):
            raise HTTPException(400, "That doesn't look like an API key.")
        if pid == "claude" and (not key.startswith("sk-ant-") or len(key) < 20):
            raise HTTPException(400, "That doesn't look like an Anthropic API key (they start with sk-ant-).")
        if pid != "claude" and pid != "custom" and len(key) < 8:
            raise HTTPException(400, f"That doesn't look like a {spec['label']} API key.")
        if pid == "custom":
            if not base_url or not base_url.startswith(("http://", "https://")):
                raise HTTPException(400, "Enter the server's base URL, for example http://localhost:1234/v1.")
            if not model:
                raise HTTPException(400, "Enter the model name the server should use.")
            key = key or (keys.stored(pid) or "")
        elif not key:
            raise HTTPException(400, "Enter an API key.")
        ok, error, live = check_provider(pid, key or None, base_url)
        if not ok:
            raise HTTPException(400, error)
        if key:
            keys.set(pid, key)
        keys.set_config(pid, base_url, model)
        check_cache.pop(pid, None)
        return claude_status(fresh=True) if legacy else provider_status(pid, fresh=True)

    @app.delete("/api/providers/{pid}")
    def delete_provider(pid: str):
        legacy = pid == "anthropic"
        pid = provider_id(pid)
        keys.delete(pid)
        keys.delete_config(pid)
        check_cache.pop(pid, None)
        return claude_status(fresh=True) if legacy else provider_status(pid, fresh=True)

    @app.get("/api/books")
    def list_books(request: Request, p: str | None = None, finished: str | None = None, build: bool = False):
        """The uploaded books. A section past the reader's position is named by its number (SPEC §7.5) unless `build=1`, the
        screen where a person chooses what to index."""
        out = books.list()
        if build:
            return out
        out = [kind_only(m) for m in out]
        for m in out:
            if m.get("chapters"):
                m["chapters"] = shown_chapters(request, m, lambda m=m: keys_of_hash(m.get("textHash") or "", request),
                                               p, finished, m["chapters"])
        return out

    @app.post("/api/books")
    async def upload_book(file: UploadFile = File(...)):
        data = await file.read()
        try:
            # Same bytes, same id: an upload of a book already here answers with that book and says so.
            known = (books.root / f"{hashlib.sha256(data).hexdigest()[:16]}.epub").exists() \
                if len(data) <= MAX_UPLOAD_BYTES else False
            return {**books.add(data, file.filename or "book.epub"), "existing": known}
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.delete("/api/books/{book_id}")
    def delete_book(book_id: str):
        try:
            books.delete(book_id)
        except KeyError as e:
            raise HTTPException(404, "no such book") from e
        return {"ok": True}

    @app.get("/api/jobs")
    def list_jobs(request: Request, read: str | None = None):
        """Every run. Only `read` (the books the person says they have read: upload ids or index keys, comma separated)
        opens a run whole; each other run is gated by its own book's held position, so a bare `p` or `finished` is ignored."""
        return sorted((job_json(j, request, read=read) for j in jobs.jobs.values()), key=lambda j: -j["created"])

    def check_config(config) -> None:
        """Job config is accepted on two routes; both check it here before anything is queued."""
        if not isinstance(config, dict):
            raise HTTPException(400, "config must be an object")
        if config.get("provider", "ollama") not in ("ollama", *llm.PROVIDERS):
            raise HTTPException(400, f"unknown provider {config.get('provider')!r}")
        cm = config.get("chunk_mode")
        if cm is not None and cm not in ("words", "chapter"):
            raise HTTPException(422, "chunk_mode must be \"words\" or \"chapter\".")
        bk = config.get("book_kind")
        if bk is not None and (not isinstance(bk, str) or not bk.strip()):
            raise HTTPException(422, "book_kind must be \"auto\" or the name of a kind, like \"fiction\".")
        if bk is not None:
            config["book_kind"] = bk.strip()
        if config.get("art"):
            try:
                config["art"] = art_config(config["art"])
                jobs.check_art_models(config["art"])
            except ValueError as e:
                raise HTTPException(422, str(e)) from e

    @app.post("/api/jobs")
    async def create_job(request: Request):
        body = await request.json()
        config = body.get("config", {})
        try:
            check_config(config)
        except MissingKey as e:     # a chosen picture model's provider has no key
            return JSONResponse(e.json("start"), status_code=409)
        miss = jobs.missing_key(config, "index")    # before submit_for, which may download the book first
        if miss:
            return JSONResponse(miss.json("start"), status_code=409)
        try:
            job = (submit_for(config["catalog_key"], config) if config.get("catalog_key")
                   else jobs.submit(body["book_id"], config))
        except KeyError as e:
            raise HTTPException(400, f"unknown book or missing field: {e}") from e
        except MissingKey as e:
            return JSONResponse(e.json("start"), status_code=409)
        return job_json(job)

    # ---- catalog -------------------------------------------------------------------------------

    @app.get("/api/catalog")
    def catalog_all(request: Request, build: bool = False):
        entries = catalog.entries()
        # the running build is the run's progress, which the choosing-chapters exception does not reach (SPEC §7.5);
        # `why` quotes titles and goes only to the build form
        entries = [gated_job_entry(e if build else kind_only(e), request, None, None, None) for e in entries]
        return {"books": entries, "series": catalog.series(entries), "bookorbit": bo_status()}

    @app.get("/api/catalog/books/{key}")
    def catalog_book(key: str, request: Request, p: str | None = None, finished: str | None = None,
                     build: bool = False, read: str | None = None):
        """One book with its versions, runs and sections. Sections (and the chapter names in its runs) a reader has not
        reached are named by number only (SPEC §7.5); the build form asks with `build=1` and gets the titles whole."""
        entries = catalog.entries()
        e = next((x for x in entries if x["key"] == key), None)
        if e is None:
            raise HTTPException(404, "no such book")
        series = None
        if e["series"]:
            g = next(s for s in catalog.series(entries) if s["id"] == e["series"]["id"])
            by_key = {x["key"]: x for x in entries}
            series = {**g, "books": [{k: by_key[b][k] for k in ("key", "title", "series", "status", "coverage")}
                                     for b in g["books"]]}
        meta = books.get(e["localId"]) if e["localId"] else None
        full = want_full(build)
        runs = [job_json(j, request, p, finished, read) for j in jobs.jobs.values()
                if j.config.get("catalog_key") == key or (e["localId"] and j.book_id == e["localId"])]
        chapters = meta.get("chapters") if meta else None
        if chapters and not full:
            # The build form (`build=1`) chooses sections and needs titles; anyone else gets what the position allows.
            chapters = shown_chapters(request, meta, [v["key"] for v in e["versions"]], p, finished, chapters)
        e = gated_job_entry(e if full else kind_only(e), request, p, finished, read)
        return {**e, "seriesInfo": series, "runs": sorted(runs, key=lambda j: -j["created"]),
                "chapters": chapters,
                "preflight": catalog.preflight(key)}

    @app.put("/api/catalog/books/{key}/default")
    async def set_default(key: str, request: Request):
        version = (await request.json()).get("version")
        e = catalog.entry(key)
        if e is None or not any(v["key"] == version for v in e["versions"]):
            raise HTTPException(404, "no such version for this book")
        catalog.update_state(lambda st: st["defaults"].__setitem__(key, version))
        return catalog.entry(key)

    @app.put("/api/catalog/books/{key}/series")
    async def set_series(key: str, request: Request):
        body = await request.json()
        if not key.startswith("up:"):
            raise HTTPException(409, "Series for Book Orbit books come from Book Orbit.")
        name = " ".join(str(body.get("name") or "").split())[:200]
        index = str(body.get("index") or "").strip()
        if index and series_num(index) is None:
            raise HTTPException(400, "Use a number for the position in the series, like 2 or 2.5.")
        catalog.update_state(lambda st: st["series"].__setitem__(key, {"name": name, "index": index})
                             if name else st["series"].pop(key, None))
        return catalog.entry(key)

    @app.get("/api/catalog/books/{key}/preflight")
    def preflight(key: str):
        return catalog.preflight(key)

    @app.post("/api/catalog/books/{key}/prepare")
    def prepare_book(key: str):
        return {"localId": prepare(key)}

    @app.post("/api/catalog/build")
    async def build_many(request: Request):
        """Queue several books in the given order (e.g. a series' missing books, earliest first)."""
        body = await request.json()
        config = body.get("config", {})
        try:
            check_config(config)
            miss = jobs.missing_key(config, "index")    # before any book is fetched or queued
            if miss:
                raise miss
            out = []
            for key in body.get("keys", []):
                out.append(job_json(submit_for(key, dict(config))))
        except MissingKey as e:
            return JSONResponse(e.json("start"), status_code=409)
        return {"jobs": out}

    @app.get("/api/catalog/cover/{key}")
    def cover(key: str, v: str = "0"):
        if key.startswith("up:"):
            try:
                path = books.cover_path(key[3:])   # validates the id; never a path from the request
            except KeyError:
                path = None
            if path is None:
                raise HTTPException(404, "no cover")
            return FileResponse(path, headers={"Cache-Control": "max-age=86400"})
        if not key.startswith("bo:") or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key[3:]) or len(v) > 300:
            raise HTTPException(404, "no cover")
        # Book Orbit's cover version is an opaque string (e.g. a timestamp pair); hash it for the cache name.
        path = covers / f"{key[3:]}-{hashlib.sha256(v.encode()).hexdigest()[:16]}.jpg"
        if not path.exists():
            try:
                data, _ = bo_client().thumbnail(key[3:])
            except bookorbit.BookOrbitSignedOut:
                raise
            except bookorbit.BookOrbitError as ex:
                raise HTTPException(404, "no cover") from ex
            covers.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})

    # ---- Book Orbit source ----------------------------------------------------------------------

    def sync() -> dict:
        try:
            client = bo_client()
            catalog.save_bookorbit(client.books(), client.session.url, client.libraries())
        except bookorbit.BookOrbitSignedOut:
            raise
        except bookorbit.BookOrbitError as ex:
            raise HTTPException(502, str(ex)) from ex
        return bo_status()

    @app.get("/api/sources/bookorbit")
    def bookorbit_status():
        return bo_status()

    @app.post("/api/sources/bookorbit")
    async def bookorbit_connect(request: Request):
        body = await request.json()
        made: dict = {}

        def install(sess: bookorbit.Session, expect: str | None) -> bool:
            """The new session replaces the old one: a new generation, so a refresh of the old one still in
            flight never writes over it."""
            with bo_lock:
                bo["gen"] += 1
                made["gen"] = bo["gen"]
                bo["client"] = None
                secrets.set("bookorbit", json.dumps(sess.__dict__))
                return True
        try:
            bo_live.clear()
            new = await asyncio.to_thread(
                bookorbit.BookOrbit.sign_in, body.get("url", ""), str(body.get("username", "")).strip(),
                str(body.get("password", "")), install)
        except bookorbit.BookOrbitError as ex:
            raise HTTPException(400, str(ex)) from ex
        with bo_lock:
            new._save = session_saver(made["gen"])
            # A request in the gap may already have built a client from the new session: keep that one, so there is
            # never a second client (and a second refresh) for the same token.
            if bo["gen"] == made["gen"] and bo["client"] is None:
                bo["client"] = new
        catalog.set_bookorbit_libraries(None)   # a new connection: the user picks libraries again
        return sync()

    @app.put("/api/sources/bookorbit/libraries")
    async def bookorbit_libraries(request: Request):
        ids = (await request.json()).get("ids")
        known = {lib["id"] for lib in catalog.bookorbit_cache().get("libraries", [])}
        if not isinstance(ids, list) or not all(isinstance(i, str) and i in known for i in ids):
            raise HTTPException(400, "unknown library")
        catalog.set_bookorbit_libraries(ids)
        return bo_status()

    @app.post("/api/sources/bookorbit/sync")
    def bookorbit_sync():
        return sync()

    @app.delete("/api/sources/bookorbit")
    def bookorbit_disconnect():
        with bo_lock:                            # a refresh still in flight can't write the secret back after this
            bo["gen"] += 1
            old, raw = bo["client"], secrets.get("bookorbit")
            bo["client"] = None
            secrets.delete("bookorbit")
        if old is None and raw:
            old = bookorbit.BookOrbit(bookorbit.Session(**json.loads(raw)), lambda *a: False)
        if old is not None and not old.signed_out():
            old.sign_out()                       # best effort; nothing to revoke for a dead session
        bo_live.clear()
        catalog.clear_bookorbit()
        catalog.set_bookorbit_libraries(None)
        return bo_status()

    def _job(job_id: str):
        if job_id not in jobs.jobs:
            raise HTTPException(404, "no such job")
        return jobs.jobs[job_id]

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str, request: Request, p: str | None = None, finished: str | None = None):
        return job_json(_job(job_id), request, p, finished)

    async def read_flags(request: Request) -> dict:
        """`p`, `finished` and `read` from the query, or from a JSON body (the body wins), for the replies that carry a run."""
        q = {k: request.query_params.get(k) for k in ("p", "finished", "read")}
        try:
            body = await request.json()
        except Exception:      # no body, or not JSON
            body = None
        if isinstance(body, dict):
            q.update({k: body[k] for k in q if isinstance(body.get(k), str)})
        return q

    @app.post("/api/jobs/{job_id}/stop")
    async def stop_job(job_id: str, request: Request):
        flags = await read_flags(request)
        return job_json(jobs.stop(_job(job_id).id), request, **flags)

    @app.post("/api/jobs/{job_id}/resume")
    async def resume_job(job_id: str, request: Request):
        flags = await read_flags(request)
        try:
            return job_json(jobs.resume(_job(job_id).id), request, **flags)
        except MissingKey as e:     # the run is left as it was: a stopped run stays stopped
            return JSONResponse(e.json("resume"), status_code=409)
        except ValueError as e:
            raise HTTPException(409, str(e)) from e

    @app.delete("/api/jobs/{job_id}")
    def delete_job(job_id: str):
        try:
            jobs.delete(_job(job_id).id)
        except ValueError as e:
            raise HTTPException(409, str(e)) from e
        return {"ok": True}

    @app.get("/api/jobs/{job_id}/events")
    async def job_events(job_id: str, request: Request, after: int = 0, p: str | None = None,
                         finished: str | None = None, read: str | None = None):
        job = _job(job_id)
        parse_p(p, None)    # a bad position is refused before the stream starts

        async def stream():
            n = after
            idle = 0
            while not await request.is_disconnected():
                evs = jobs.events_after(job_id, n)
                if evs:      # no index content in a run's events unless the book is read (SPEC §7.5)
                    gate = job_gate(job, request, p, finished, read)
                    if gate:
                        evs = [gate.event(e) for e in evs]
                for e in evs:
                    yield f"id: {e['n']}\ndata: {json.dumps(e)}\n\n"
                n += len(evs)
                idle = 0 if evs else idle + 1
                if idle and idle % 30 == 0:
                    yield ": keep-alive\n\n"
                await asyncio.sleep(0.5)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/api/jobs/{job_id}/download")
    def download(job_id: str):
        out = Path(_job(job_id).output)
        if not out.exists():
            raise HTTPException(404, "no output yet")
        return FileResponse(out, media_type="application/json", filename=out.name)

    @app.get("/api/library")
    def library_summary():
        return library.summary()

    @app.get("/api/library/{key}")
    def library_doc(key: str):
        item = library.get(key)
        if item is None:
            raise HTTPException(404, "no such index")
        return item["doc"]

    # ---- Ask: questions answered from the gated view's notes (ask.py) -----------------------------

    ask_slots = {"n": 0}
    ask_lock = threading.Lock()
    MAX_ASKS = 2
    ASK_TIMEOUT = 120   # seconds a backend may wait on one call (Ollama and OpenAI-compatible have `timeout`)

    ASK_SOURCES = ("index", "both", "book")

    def ask_text(item: dict, scan: dict, series: dict | None, order: str | None, finished, frac: float):
        """The book text Ask may search, as `ask.BookText`, or None when the index's own book file is not here.
        The book being read gives only its blocks strictly before the frontier block at `frac` (`frontier_seq`,
        finished mode, the same rule as a picture's position); in a series an earlier book gives its whole text only
        when the request lists it as finished and it comes before this book in the reading order used. A later or
        unfinished book, or one whose file is not here, gives nothing. `ask.BookText` cuts at `before` again."""
        p = index_book_file(item["doc"])
        if p is None:
            return None
        sref = item["doc"].get("series")
        names = {b["key"]: b.get("title") for b in series["books"]} if series else {}

        def text_book(doc: dict, path: Path, key: str | None, before: int | None):
            bk = parsed(path)
            cut = len(bk.blocks) if before is None else before
            # chapters that start at or after the cut are not even titled (their numbers go with them)
            shown = [i for i, c in enumerate(bk.chapters) if c.start < cut]
            nums = toc_numbers(path, bk) if bk.chapters else None
            return askmod.TextBook(book=key, title=(names.get(key) or key) if key else None,
                                   blocks=[b for b in bk.blocks if b.seq < cut],
                                   chapters=[bk.chapters[i] for i in shown],
                                   numbers=[nums[i] for i in shown] if nums is not None else None, before=cut)

        own = parsed(p)
        books_ = []
        if series and sref:
            seq_order = series["orders"].get(order or series.get("defaultOrder"), [])
            earlier = seq_order[:seq_order.index(sref["book"])] if sref["book"] in seq_order else []
            done = set(finished or [])
            _, siblings = proto.series_parts(item, scan)
            by_book = {s["doc"]["series"]["book"]: s for s in siblings}
            for k in earlier:
                sib = by_book.get(k)
                q = index_book_file(sib["doc"]) if sib and k in done else None
                if q is not None:
                    books_.append(text_book(sib["doc"], q, k, None))
        books_.append(text_book(item["doc"], p, sref["book"] if series and sref else None, frontier_seq(own, frac)))
        return askmod.BookText(books_)

    def ask_error(status: int, code: str, detail: str) -> JSONResponse:
        return JSONResponse({"detail": detail, "code": code}, status_code=status)

    def ask_info(c: dict) -> dict:
        spec = llm.PROVIDERS.get(c["provider"]) if c["provider"] != "ollama" else None
        known = next((m for m in spec["models"] if m["id"] == c["name"]), None) if spec else None
        return {"provider": c["provider"], "label": spec["label"] if spec else ("Ollama" if c["provider"] else None),
                "model": c["name"], "modelLabel": known["label"] if known else c["name"], "local": c["local"]}

    @app.get("/api/ask")
    def ask_status():
        c = pick_model("cheap")
        return {"available": c["model"] is not None, **ask_info(c), "reason": c["reason"]}

    @app.post("/api/library/{key}/ask")
    async def ask_book(key: str, request: Request):
        body = await json_body(request)
        question = body.get("question")
        question = " ".join(question.split()) if isinstance(question, str) else ""
        if not question or len(question) > 500:
            return ask_error(422, "bad-question", "Ask a question of 1 to 500 characters.")
        turns = []
        for t in (body.get("history") if isinstance(body.get("history"), list) else [])[-6:]:
            if not isinstance(t, dict):
                continue
            cites = t.get("cites") if isinstance(t.get("cites"), list) else []
            # A passage cite ("p:<book>:<seq>") is dropped here: an earlier answer's passage is never fetched again
            # nor described, so a cite to text past where the reader is now can't bring it back.
            turns.append(askmod.Turn(str(t.get("question") or "")[:500], str(t.get("answer") or "")[:1500],
                                     [c for c in cites if isinstance(c, str) and not c.startswith("p:")][:40]))
        anchor, order, finished, book = body.get("anchor"), body.get("order"), body.get("finished"), body.get("book")
        if (anchor is not None and not isinstance(anchor, str)) or (order is not None and not isinstance(order, str)) \
                or (book is not None and not isinstance(book, str)) \
                or (finished is not None and not (isinstance(finished, list) and all(isinstance(k, str) for k in finished))):
            return ask_error(422, "bad-position", "The position is not understood.")
        source = body.get("source", "index")
        if source not in ASK_SOURCES:
            return ask_error(422, "bad-source", "source must be index, both or book.")
        frac = body.get("p")
        if frac is not None and (isinstance(frac, bool) or not isinstance(frac, (int, float)) or not 0 <= frac <= 1):
            return ask_error(422, "bad-position", "The position is not understood.")
        if source != "index" and frac is None:
            return ask_error(422, "bad-position", "Reading the book needs the position in it.")

        def work():
            """Everything that reads files, computes the view or waits on a model, off the event loop.
            The slot is taken and freed here, so only a job that is running holds one: a client that
            leaves while this is still queued cancels it before it takes a slot, and one that leaves
            while it runs does not free the slot until the model call really ends."""
            with ask_lock:
                if ask_slots["n"] >= MAX_ASKS:
                    return ask_error(429, "busy", "Two questions are already being answered. Try again in a moment.")
                ask_slots["n"] += 1
            try:
                item = (scan := library.scan()).get(key)
                if item is None or item["doc"].get("kind") != "index":
                    return ask_error(404, "not-found", "no such index")
                sref = item["doc"].get("series")
                manifest, siblings = proto.series_parts(item, scan)
                series = manifest["doc"] if manifest else None
                indexes = [item["doc"]] + [c["doc"] for c in siblings]
                if book is not None and sref and sref["book"] != book:
                    return ask_error(422, "bad-position", "That index is not the book being read.")
                if series and order is not None and order not in series["orders"]:
                    return ask_error(422, "bad-position", "That reading order does not exist.")
                try:
                    view = gating.view(indexes, gating.Position(sref["book"] if series else None, anchor),
                                       series, order, set(finished or ()))     # absent: no earlier book (SPEC §7.1)
                except ValueError as e:
                    return ask_error(422, "bad-position", str(e))
                titles = None
                if series:
                    names = {b["key"]: b.get("title") for b in series["books"]}
                    titles = {k: {"title": names.get(k) or k, "number": n}
                              for n, k in enumerate(series["orders"][order or series["defaultOrder"]], 1)}
                text = None
                if source != "index":
                    text = ask_text(item, scan, series, order, finished, frac)
                    if text is None:
                        return ask_error(409, "no-book-file", "The book file for this index is not here.")
                c = pick_model("cheap")
                if c["model"] is None:
                    return ask_error(409, c["reason"] or "no-model", "The local model is busy building an index."
                                     if c["reason"] == "ollama-busy" else "No model is set up to answer. Add a key in Settings.")
                if hasattr(c["model"], "timeout"):
                    c["model"].timeout = ASK_TIMEOUT   # a question must not hold a slot for half an hour
                budget = askmod.OLLAMA_BUDGET if c["local"] else askmod.DEFAULT_BUDGET
                roster = askmod.ROSTER_CHARS if not c["local"] else 0
                try:
                    if source == "index":     # exactly today's call, so "Index only" is unchanged
                        got = askmod.answer(view, question, c["model"], turns, budget, titles, roster)
                    else:
                        got = askmod.answer(view, question, c["model"], turns, budget, titles, roster,
                                            text=text, source=source)
                except llm.ProviderError as e:
                    return ask_error(502, "model-failed", str(e)[:200])
                except Exception as e:  # noqa: BLE001 - a provider's failure must not leak its body or key
                    return ask_error(502, "model-failed", f"The model could not answer ({type(e).__name__}).")
                info = ask_info(c)
                return {"answer": got.answer, "found": got.found, "cites": got.cites, "note": got.note,
                        "provider": info["provider"], "model": info["model"], "local": info["local"],
                        "usage": got.usage, **({} if source == "index" else {"source": getattr(got, "source", source)})}
            finally:
                with ask_lock:
                    ask_slots["n"] -= 1

        return await asyncio.get_running_loop().run_in_executor(None, work)

    # ---- reading position from Book Orbit ---------------------------------------------------------

    parsed_books: dict[tuple[str, float], epub.Book] = {}     # (epub path, mtime) → parsed book; polled often

    def parsed(p: Path) -> epub.Book:
        k = (str(p), p.stat().st_mtime)
        if k not in parsed_books:
            if len(parsed_books) >= 4:
                parsed_books.pop(next(iter(parsed_books)))
            parsed_books[k] = epub.read(p)
        return parsed_books[k]

    def index_book_file(doc: dict) -> Path | None:
        """The EPUB an index was built from, when it is here (the first `builtFrom` edition the library holds)."""
        return next((q for ed in doc.get("editions", []) if ed.get("builtFrom", True)
                     for q in [library.edition_path(ed.get("textHash", ""))] if q), None)

    def frontier_seq(book: epub.Book, frac: float) -> int:
        """The seq of the block holding word `floor(frac × words)` of `book`: the first block not yet read in
        "finished" mode, so everything before it counts as read and it does not. `frac >= 1` (or a book with no
        words) is the whole book read: `len(book.blocks)`."""
        total = sum(len(b.words) for b in book.blocks)
        if frac >= 1 or not total:
            return len(book.blocks)
        done = 0
        for b in book.blocks:
            if done + len(b.words) > frac * total:
                return b.seq
            done += len(b.words)
        return len(book.blocks)

    editor = Editor(identity, library, data_dir, reader=parsed)
    def after_run(job):
        got = editor.reapply(Path(job.output))   # a rebuild keeps the person's edits
        if job.config.get("series_id"):
            try:
                write_manifest(job.config["series_id"])   # the new index may settle the series' bookKind
            except Exception as ex:  # noqa: BLE001 - never turns into "your edits could not be applied"
                line = f"series manifest: not refreshed ({type(ex).__name__}: {ex})"
                try:
                    jobs._emit(job, {"type": "log", "line": line})
                except Exception:  # noqa: BLE001
                    logging.getLogger(__name__).warning(line)
        return got
    jobs.after_run = after_run

    def who(request: Request) -> str:
        return getattr(request.state, "user", None) or "admin"

    @app.put("/api/library/{key}/reading")
    async def put_reading(key: str, request: Request):
        """The Reader reports where the signed-in person is in this index: `{p, finished}`, `p` the fraction of the book's
        words read (0..1), `finished` the earlier books finished (library book keys) and "all" when this book is. It is
        only a hint for gating (SPEC §7.5, `GET`s with no position of their own use it), never moves the Reader, and
        moving back is reported too, so material is held back again."""
        item = library.get(key)
        if item is None or item["doc"].get("kind") != "index":
            raise HTTPException(404, "no such index")
        body = await json_body(request)
        p, fin = body.get("p"), body.get("finished", [])
        if isinstance(p, bool) or not isinstance(p, (int, float)) or not 0 <= p <= 1:
            raise HTTPException(422, "p must be a number from 0 to 1.")
        if not isinstance(fin, list) or len(fin) > 100 or not all(isinstance(x, str) and 0 < len(x) <= 200 for x in fin):
            raise HTTPException(422, "finished must be a list of book keys.")
        readings.put(who(request), key, p, fin)
        return {"ok": True}

    @app.get("/api/library/{key}/position")
    def library_position(key: str):
        """Where the person is in a Book Orbit book. With `finished: true` the whole book counts as read:
        `p` is 1 and `seq` (the last block) is informational."""
        item = library.get(key)
        if item is None or item["doc"].get("kind") != "index":
            raise HTTPException(404, "no such index")
        owner = next((e for e in catalog.entries() if any(v["key"] == key for v in e["versions"])), None)
        if owner is None or owner["source"] != "bookorbit":
            return {"synced": False, "reason": "not-bookorbit"}
        raw = secrets.get("bookorbit")
        if not raw:
            return {"synced": False, "reason": "not-connected"}
        if bookorbit.session_signed_out(json.loads(raw)):
            return {"synced": False, "reason": "signed-out", "detail": bookorbit.SIGNED_OUT}
        p = next((q for ed in item["doc"].get("editions", []) if ed.get("builtFrom", True)
                  for q in [library.edition_path(ed.get("textHash", ""))] if q), None)
        if p is None:
            return {"synced": False, "reason": "no-edition"}
        cached = next((b for b in catalog.bookorbit_books() if b["id"] == owner["bookorbitId"]), None) or {}
        bid = owner["bookorbitId"]
        # the last live answer beats the sync cache, so a failing call can't bounce the Reader
        last = bo_live.get(bid) or {"status": cached.get("readStatus"), "finishedAt": cached.get("finishedAt")}
        status, finished_at = last["status"], last["finishedAt"]
        items, error, down = [], None, False
        try:
            live = bo_client().read_status(owner["bookorbitId"])
            if live["known"]:                    # null means no status; only a missing field keeps the fallback
                status, finished_at = live["status"], live["finishedAt"]
                bo_live[bid] = {"status": status, "finishedAt": finished_at}
        except bookorbit.BookOrbitSignedOut:     # the refresh was refused just now
            return {"synced": False, "reason": "signed-out", "detail": bookorbit.SIGNED_OUT}
        except bookorbit.BookOrbitUnreachable as e:
            down, error = True, e                # no second wait for the progress call
        except bookorbit.BookOrbitError:
            pass                                 # fall back to the cached status
        done = bookorbit.is_finished(status) and bool(finished_at)   # progress could add nothing
        if not down and not done:
            try:
                items = bo_client().progress(owner["bookorbitId"])
            except bookorbit.BookOrbitSignedOut:
                return {"synced": False, "reason": "signed-out", "detail": bookorbit.SIGNED_OUT}
            except bookorbit.BookOrbitError as e:
                error = e
        newest = max((i["updatedAt"] for i in items if i.get("updatedAt")), default=None)
        if bookorbit.is_finished(status):
            try:
                blocks = parsed(p).blocks
            except Exception as e:
                return {"synced": False, "reason": "no-edition", "detail": str(e)}
            if not blocks:
                return {"synced": False, "reason": "no-edition"}
            return {"synced": True, "source": "bookorbit", "finished": True, "percentage": 100, "p": 1.0,
                    "seq": blocks[-1].seq, "basis": "finished", "updatedAt": finished_at or newest}
        if error is not None:
            return {"synced": False, "reason": "unreachable", "detail": str(error)}
        file_id = cached.get("epubFileId")
        entry = next((i for i in items if file_id and str(i.get("fileId")) == str(file_id)), None) \
            or max((i for i in items if i.get("updatedAt")), key=lambda i: i["updatedAt"], default=None)
        if entry is None:
            return {"synced": False, "reason": "no-progress"}
        try:
            got = position.resolve(parsed(p), entry)
        except Exception as e:   # an unreadable EPUB must not break the Reader's poll
            return {"synced": False, "reason": "no-edition", "detail": str(e)}
        if got["seq"] is None:
            return {"synced": False, "reason": "no-progress"}
        return {"synced": True, "source": "bookorbit", "finished": False, "updatedAt": entry.get("updatedAt"),
                "percentage": entry.get("percentage"), **got}

    # ---- mentions of an entry, per chapter, gated at the position ----------------------------------

    mention_views: dict[tuple, tuple[float, dict]] = {}   # (key, anchor, order, fin, mtime) → (time, the gated view); a minute
    story_flags: dict[tuple, list[bool]] = {}              # (epub path, mtime) → story flag per section, for books with no stored meta

    def sections_story(p: Path, book) -> list[bool]:
        """Which of the book's sections are story: the stored book meta's flags (`jobs.describe`, what the build form
        shows), else worked out once for an EPUB the store does not hold (Book Orbit's)."""
        if p.parent == books.root:
            try:
                meta = books.get(p.stem)
            except (OSError, ValueError, KeyError):
                meta = None
            if meta and len(meta.get("chapters", [])) == len(book.chapters):
                return [bool(c.get("story")) for c in meta["chapters"]]
        k = (str(p), p.stat().st_mtime)
        if k not in story_flags:
            from .jobs import mark_story
            ends = [c.start for c in book.chapters[1:]] + [len(book.blocks)]
            secs = [{"title": c.title or f"Section {i + 1}",
                     "words": sum(len(b.words) for b in book.blocks[c.start:end])}
                    for i, (c, end) in enumerate(zip(book.chapters, ends))]
            mark_story(secs)
            story_flags[k] = [c["story"] for c in secs]
        return story_flags[k]

    def toc_numbers(p: Path, book) -> list[dict]:
        """`{kind, number}` per table-of-contents entry (`chapters.numbering` over the whole toc with its story flags):
        the "Chapter N" the book itself states, never a position among the rows a view lists."""
        return chaptersmod.numbering([{"title": c.title or f"Section {i + 1}", "story": f}
                                      for i, (c, f) in enumerate(zip(book.chapters, sections_story(p, book)))])

    def mentions_body(book, flags: list[bool], m, eid: str) -> dict:
        """Chapters are the story chapters, numbered 1..N in reading order (`n`, the column); `number` is the chapter
        number the book states (`chapters.numbering`, null for a prologue or a plain title), the one to show. A section
        between two story chapters that is not story (a part title, an interlude) is counted in the column of the story
        chapter before it."""
        from .. import mentions
        story = [i for i, f in enumerate(flags) if f]                 # section index of story chapter n = story[n - 1]
        nums = chaptersmod.numbering([{"title": c.title or f"Section {i + 1}", "story": f}
                                      for i, (c, f) in enumerate(zip(book.chapters, flags))])
        # No book-wide total: the number of story chapters would tell the reader how much is left (QA-053).
        body = {"chapters": [], "current": None,
                "first": None, "busiest": None, "latest": None}
        cur = m.current
        if cur is None or not story or cur < story[0]:                # front matter: nothing to chart yet
            return body
        counts = m.counts.get(eid) or [0] * (cur + 1)
        chapters = []
        for n, i in enumerate(story):
            if i > cur:
                break
            # up to the next story chapter; after the last one, only its own section (back matter is not folded in)
            end = story[n + 1] if n + 1 < len(story) else i + 1
            chapters.append({"n": n + 1, "title": book.chapters[i].title or f"Section {i + 1}",
                             "number": nums[i]["number"], "count": sum(counts[i:min(end, cur + 1)])})
        body["chapters"] = chapters
        seen = [c for c in chapters if c["count"]]
        if not seen:
            return body
        busiest = max(seen, key=lambda c: (c["count"], -c["n"]))
        body["first"] = {"n": seen[0]["n"], "title": seen[0]["title"], "number": seen[0]["number"]}
        body["busiest"] = {"n": busiest["n"], "title": busiest["title"], "number": busiest["number"],
                           "count": busiest["count"]}
        body["latest"] = {"n": seen[-1]["n"], "title": seen[-1]["title"], "number": seen[-1]["number"]}
        if flags[cur]:                                                # an interlude or back matter has no current chapter
            first = book.chapters[cur].start
            u16 = lambda t, i: len(t[:i].encode("utf-16-le")) // 2   # noqa: E731
            sn = mentions.snippets(book.blocks, m.spans.get(eid, []))
            body["current"] = {"n": story.index(cur) + 1, "number": nums[cur]["number"], "count": counts[cur],
                               "snippets": [{**x, "para": x["seq"] - first + 1,
                                             "start": u16(x["text"], x["start"]), "end": u16(x["text"], x["end"])}
                                            for x in sn]}
        return body

    @app.get("/api/library/{key}/mentions")
    def library_mentions(key: str, entity: str, request: Request, seq: int | None = None, order: str | None = None,
                         fin: str | None = None):
        """Where an entry comes up, chapter by chapter, counted from the book's text and only up to block `seq`
        (the last finished block, counted: names are gated inclusively there).
        Names are the ones the Reader's view shows at that position, gated by the same helpers as `/v0` and the
        Reader (`protocol.locate_anchor`, `gated_view`) under its reading order `order` and the comma-separated
        finished books `fin` (absent: none, SPEC §7.1), and chapters after it are not even titled.
        Snippets carry `para` (1-based paragraph within the chapter) and `start`/`end` as UTF-16 code-unit
        offsets into `text`, since the consumer is JavaScript."""
        from .. import mentions
        scan = library.scan()
        item = scan.get(key)
        if item is None or item["doc"].get("kind") != "index":
            raise HTTPException(404, "no such index")
        ed = next((ed for ed in item["doc"].get("editions", []) if ed.get("builtFrom", True)
                   and library.edition_path(ed.get("textHash", ""))), None)
        if ed is None:
            raise HTTPException(404, "book file for this index not found")
        p = library.edition_path(ed["textHash"])
        book = parsed(p)
        # The position the Reader last reported also holds the chart back (SPEC §7.5): a `seq` that is absent or ahead of it
        # gives way to the last finished block there (the block being read does not count).
        rc = reach_of(request, [key], None, None, item["doc"])
        if rc.p is not None and not rc.whole:
            last = max(0, block_at(book, item["doc"], rc.p) - 1)
            seq = last if seq is None else min(seq, last)
        if seq is None:
            raise HTTPException(422, "seq is needed when no position has been reported")
        if not 0 <= seq < len(book.blocks):
            raise HTTPException(422, "seq is outside the book")
        pos = protocol.make_position(block=str(seq), textHash=ed["textHash"], inclusive="true",
                                     order=order, finished=fin)
        try:
            anchor, _ = proto.locate_anchor(item, pos, True)
            manifest, siblings = proto.series_parts(item, scan)   # every document the view reads is in the key
            deps = tuple((str(i["path"]), i["path"].stat().st_mtime) for i in [item, *([manifest] if manifest else []), *siblings])
            vk = (key, anchor, order, fin, deps)
            hit = mention_views.get(vk)
            if hit is None or time.time() - hit[0] > 60:
                if len(mention_views) > 64:
                    mention_views.clear()
                mention_views[vk] = hit = (time.time(), proto.gated_view(item, anchor, pos, scan, lenient=True))
        except protocol.Problem as e:
            raise HTTPException(e.status, e.detail or e.title) from e
        names = mentions.visible_names(hit[1])
        if entity not in names:
            raise HTTPException(404, "no such entry at this position")
        return mentions_body(book, sections_story(p, book), mentions.count(book.blocks, book.chapters, names, seq), entity)

    # ---- reading view: the book's own text by chapter (web/read.py) ---------------------------------------------

    def read_book(key: str):
        """The EPUB an index was built from, parsed, with its path; a JSONResponse refusal otherwise."""
        item = library.get(key)
        if item is None or item["doc"].get("kind") != "index":
            return None, None, JSONResponse({"detail": "no such index", "code": "not-found"}, status_code=404)
        p = index_book_file(item["doc"])
        if p is None:
            return None, None, JSONResponse({"detail": "The book file for this index is not here.",
                                             "code": "no-book-file"}, status_code=404)
        return p, parsed(p), None

    @app.get("/api/library/{key}/read/toc")
    def read_toc(key: str, request: Request, p: str | None = None, finished: str | None = None):
        """Every chapter of the index's own edition, numbered as the Reader's chapter map (`n`), with the blocks it
        spans and its words. `story` is the build form's front and back matter rule (absent for a book read with no
        table of contents). `kind` and `number` are `chapters.numbering` over the whole table of contents: the
        "Chapter N" to show (null: the title alone); a book with no table of contents is one `other` entry with none."""
        path_, book, refusal = read_book(key)
        if refusal:
            return refusal
        spans = readmod.chapter_spans(book)
        if book.chapters:
            for c, flag, num in zip(spans, sections_story(path_, book), toc_numbers(path_, book)):
                c.update(story=flag, kind=num["kind"], number=num["number"])
        else:
            for c in spans:
                c.update(kind="other", number=None)
        # Past the position a chapter is named by its number only (SPEC §7.5); the map's starts and words stay.
        item = library.get(key)
        at = at_of(reach_of(request, [key], p, finished, item["doc"]), book, item["doc"])
        if at != "all":
            rows = [{"title": c["title"], "start": c["firstSeq"], "words": c["words"], "story": c.get("story", True),
                     "number": c["number"]} for c in spans]
            for c, name in zip(spans, name_chapters(rows, book, at)):
                c["title"] = name["title"]
        return {"chapters": spans, "blocks": len(book.blocks), "words": sum(c["words"] for c in spans)}

    @app.get("/api/library/{key}/read")
    def read_chapter(key: str, request: Request, chapter: int | None = None, seq: int | None = None,
                     p: str | None = None, finished: str | None = None):
        """One chapter's blocks in order, short ones included: by `chapter` (n of the toc) or by the `seq` of a block
        in it. Book text only, nothing from the index."""
        path_, book, refusal = read_book(key)
        if refusal:
            return refusal
        spans = readmod.chapter_spans(book)
        by_seq = False
        if chapter is not None:
            c = spans[chapter - 1] if 1 <= chapter <= len(spans) else None
        elif seq is not None:
            by_seq = True       # the reader's block: the chapter after its chapter starts after it, so it is unread
            if not 0 <= seq < len(book.blocks):
                return JSONResponse({"detail": "seq is outside the book", "code": "bad-seq"}, status_code=422)
            c = readmod.chapter_of(spans, seq)
        else:
            return JSONResponse({"detail": "chapter or seq is needed", "code": "bad-request"}, status_code=422)
        if c is None:
            return JSONResponse({"detail": "no such chapter", "code": "no-chapter"}, status_code=404)
        out = readmod.chapter_body(book, spans, c, unread_next=by_seq)
        # The text is not gated (reading on is how a person moves), but a chapter past the position is named by its number:
        # the chapter's own title, the one before and the one after (SPEC §7.5).
        item = library.get(key)
        at = at_of(reach_of(request, [key], p, finished, item["doc"]), book, item["doc"])
        if at != "all":
            names = name_chapters(book_rows(path_, book), book, at)
            for part in ("chapter", "prev", "next"):
                if out.get(part) and out[part].get("title") is not None:
                    out[part] = {**out[part], "title": names[out[part]["n"] - 1]["title"]}
        return out

    # ---- pictures: art sets in the art store, never in the index (art.py, web/art.py, CLAUDE.md §8f) ----------------

    def art_error(status: int, code: str, detail: str, why: str = "", extra: dict | None = None) -> JSONResponse:
        return JSONResponse({**(extra or {}), "detail": detail, "code": code, **({"why": why} if why else {})},
                            status_code=status)

    class ArtRefusal(Exception):
        def __init__(self, status: int, code: str, detail: str, why: str = "", extra: dict | None = None) -> None:
            super().__init__(detail)
            self.status, self.code, self.detail, self.why, self.extra = status, code, detail, why, extra

    QUALITIES = ("draft", "standard", "best")
    PORTRAIT_KINDS = ("portrait", "place", "thing")     # drawn with the portrait image model when one is chosen

    def art_index(key: str) -> dict:
        """The one index a pictures route works on (no library scan: only the series prior needs one)."""
        item = library.get(key)
        if item is None or item["doc"].get("kind") != "index":
            raise ArtRefusal(404, "not-found", "no such index")
        h = artstore.text_hash(item["doc"])
        if not artstore.HASH.fullmatch(h):
            raise ArtRefusal(409, "no-edition", "This index names no edition, so it can't have pictures.")
        return {"item": item, "doc": item["doc"], "hash": h}

    def art_epub(ctx: dict) -> epub.Book:
        p = library.edition_path(ctx["hash"])
        if p is None:
            raise ArtRefusal(404, "no-edition", "The book file for this index is not here, so pictures can't be made for it.")
        return parsed(p)

    def art_mapper(ctx: dict) -> artmap.Mapper:
        """What maps a picture drawn against another version of this index (same edition) into this one (`artmap`), made
        once per request: the sibling versions, the merges made (journal and edits) and the anchors' blocks."""
        if "mapper" not in ctx:
            key = ctx["item"]["key"]

            def sib():
                return [it["doc"] for k, it in library.scan().items()
                        if k != key and it["doc"].get("kind") == "index" and artstore.text_hash(it["doc"]) == ctx["hash"]]

            def merged():
                out: list[tuple[str, str]] = []
                try:
                    gid, _ = identity.group(key)
                    for e in identity._journal(gid):
                        out += [(p[0], p[1]) for p in e.get("pairs") or [] if isinstance(p, list) and len(p) == 2
                                and all(isinstance(x, str) for x in p)]
                except Exception:
                    pass
                for d in [ctx["doc"], *sib()]:
                    for e in editor.edits_for(d):
                        o = e.get("op") or {}
                        if o.get("op") == "merge" and isinstance(o.get("keep"), str) and isinstance(o.get("drop"), str):
                            out.append((o["keep"], o["drop"]))
                return out
            book_path = library.edition_path(ctx["hash"])

            def locate(doc: dict):
                return anchormod.resolve(doc.get("anchors", []), parsed(book_path).blocks) if book_path else None
            def chapter_of(seq: int):
                spans = readmod.chapter_spans(parsed(book_path)) if book_path else []
                hit = readmod.chapter_of(spans, seq)
                return hit["n"] if hit else None
            ctx["mapper"] = artmap.Mapper(ctx["doc"], sib, merged, locate, chapter_of)
        return ctx["mapper"]

    def art_read(ctx: dict, rec: dict) -> dict:
        """A stored record as this index reads it: entity target, figures and `from` of another version mapped in, the
        stored values under `stored` (`artmap`). A record that fits is returned as it is, with no library scan."""
        if "ids" not in ctx:
            ords = {a["id"]: i for i, a in enumerate(ctx["doc"].get("anchors", []))}
            ctx["ids"] = ({e["id"]: ords.get(e.get("from")) for e in ctx["doc"].get("entities", [])}, ords)
        ents, ords = ctx["ids"]
        if rec.get("kind") in ("event", "comic"):    # ids that are counters: checked against this index's own events
            return art_mapper(ctx).record(rec)
        at = ords.get(rec.get("from"))
        fits = (at is not None
                and (rec.get("kind") not in artmap.ENTITY_KINDS
                     or (rec.get("target") in ents and (ents[rec["target"]] is None or at >= ents[rec["target"]])))
                and not any(isinstance(f, dict) and f.get("entity") not in ents for f in rec.get("figures") or []))
        return rec if fits else art_mapper(ctx).record(rec)

    def stale_panels(ctx: dict, rec: dict) -> None:
        """A comic whose panels this index withholds (`artmap`: they name events it does not have in that chapter) cannot
        be fixed or drawn again: nothing it would act on is the page the reader sees."""
        if rec.get("kind") == "comic" and rec.get("panels") and not art_read(ctx, rec).get("panels"):
            raise ArtRefusal(422, "stale-panels", "This comic's panels were made for another version of the index, so they "
                                                  "can't be fixed or drawn again here.")

    def art_prior(ctx: dict) -> list[dict]:
        """The earlier books of the series, in its default reading order, whose indexes are in the library."""
        sref = ctx["doc"].get("series")
        if not sref:
            return []
        manifest, siblings = proto.series_parts(ctx["item"], library.scan())
        if not manifest:
            return []
        order = manifest["doc"]["orders"].get(manifest["doc"].get("defaultOrder"), [])
        earlier = order[:order.index(sref["book"])] if sref["book"] in order else []
        by = {c["doc"]["series"]["book"]: c["doc"] for c in siblings}
        return [by[k] for k in earlier if k in by]

    def art_inputs(job):
        ctx = art_index(job.config["index_key"])
        return ctx["doc"], art_epub(ctx), art_prior(ctx)

    def art_key_for(job) -> str | None:
        """The library key of the index a job draws for: the pictures run's own, else the build's output."""
        if job.kind == "art":
            return job.config.get("index_key")
        try:
            rel = Path(job.output).relative_to(data_dir / "indexes").with_suffix("").as_posix()
        except ValueError:
            return None
        return f"generated--{rel.replace('/', '--')}"

    def art_journal(job, h: str, slug_: str, added: list[str], also: list[dict] | None = None) -> str | None:
        """A run's pictures as one journal entry: its undo takes out exactly those (`also`: those it drew into earlier
        books' sets, each {textHash, style, added})."""
        key = art_key_for(job)
        if not key or library.get(key) is None:
            return None
        n = len(added) + sum(len(a["added"]) for a in also or [])
        return journal_art(key, [], {"op": "add", "textHash": h, "style": slug_, "added": added,
                                     **({"also": also} if also else {})},
                           f"drew {n} picture{'s' if n != 1 else ''}")["id"]

    def prior_epub(h: str) -> epub.Book | None:
        """An earlier series book's EPUB by its edition hash, when it is here (an entry's portraits are drawn into it)."""
        p = library.edition_path(h) if artstore.HASH.fullmatch(h or "") else None
        return parsed(p) if p is not None else None
    jobs.art_inputs, jobs.art_journal, jobs.art_epub_for = art_inputs, art_journal, prior_epub

    def journal_art(key: str, keep: list[Path], art: dict, what: str) -> dict:
        return identity.snapshot(key, keep, {"kind": "art", "what": what, "art": art})

    def art_revert(entry: dict, snap: Path) -> None:
        """Undo one pictures entry, touching only the records it names: what it added is taken out, what it removed is put
        back with its file from the snapshot, a world note goes back to what it was. Pictures drawn since stay. Every upload
        the entry names is renewed first, so none is pruned while its record comes back and the entry goes."""
        try:
            h_ = entry["art"]["textHash"]
            for sha in artstore.user_ref_shas(entry):
                arts.touch_ref(h_, sha)
        except Exception:
            pass
        _art_revert(entry, snap)

    def _art_revert(entry: dict, snap: Path) -> None:
        a = entry["art"]
        h = a["textHash"]
        if a.get("op") == "remove-sets":
            for slug_ in a["sets"]:
                src = snap / slug_
                with arts.lock(h, slug_):
                    if arts.manifest(h, slug_) is None:
                        dst = arts.folder(h, slug_)
                        dst.mkdir(parents=True, exist_ok=True)
                        for f in src.iterdir():
                            if not (dst / f.name).exists():
                                shutil.copy2(f, dst / f.name)
                    else:
                        arts.put_back(h, slug_, json.loads((src / "art.json").read_text()).get("pictures", []), src)
            if a.get("refs") and (snap / artstore.REFS).is_dir():      # the uploads went with every set
                with arts.refs_lock:
                    dst = arts.refs_dir(h)
                    dst.mkdir(parents=True, exist_ok=True)
                    for f in (snap / artstore.REFS).iterdir():
                        if artstore.REF_FILE.fullmatch(f.name) and not (dst / f.name).exists():
                            shutil.copy2(f, dst / f.name)
                            os.utime(dst / f.name)      # back in use: a day before it may be pruned
            return
        if a.get("op") == "world" and "sets" in a:
            for sl, was in a["sets"].items():
                with arts.lock(h, sl):
                    m = arts.manifest(h, sl)
                    if m is not None:
                        m["world"] = was
                        arts.save(h, sl, m)
            if "background" in a:
                with arts.lock(h, "background"):
                    arts.set_background(h, a["background"])
            return
        if a.get("op") == "refs":               # a picture's reference pictures changed without drawing
            with arts.lock(h, a["style"]):
                m = arts.manifest(h, a["style"])
                for r in (m or {}).get("pictures", []):
                    if r.get("id") == a["id"]:
                        was = (a.get("was") or {}).get("userRefs")
                        if was:
                            r["userRefs"] = was
                        else:
                            r.pop("userRefs", None)
                if m is not None:
                    arts.save(h, a["style"], m)
            return
        for more in a.get("also", []):          # a run's pictures in earlier books' sets
            with arts.lock(more["textHash"], more["style"]):
                arts.take_out(more["textHash"], more["style"], more["added"])
        slug_ = a["style"]
        with arts.lock(h, slug_):
            if a.get("added"):
                arts.take_out(h, slug_, a["added"])
            if a.get("removed"):
                arts.put_back(h, slug_, a["removed"], snap)
            if a.get("op") == "world" and "sets" not in a:     # an entry from before notes were per edition
                m = arts.manifest(h, slug_)
                if m is not None:
                    m["world"] = a.get("before")
                    arts.save(h, slug_, m)

    def art_finished(ctx: dict, body: dict) -> list[str]:
        """The reader's finished books (`finished`: series book keys, each an earlier book of this one). Absent or null means
        none (SPEC §7.1): a reader of book 2 may not have read book 1, so a request that does not say so reveals nothing of
        an earlier book. Only a run started from the book page (no `entities`, no `until`) keeps every earlier book, and it
        never comes through here."""
        fin = body.get("finished")
        if fin is None:
            return []
        if not isinstance(fin, list) or not all(isinstance(k, str) for k in fin):
            raise ArtRefusal(422, "bad-position", "finished must be a list of book keys.")
        earlier = [(d.get("series") or {}).get("book") for d in art_prior(ctx)]
        if any(k not in earlier for k in fin):
            raise ArtRefusal(422, "bad-position", "Only earlier books of this series can be finished.")
        return sorted(set(fin))

    def art_writer(body: dict) -> dict | None:
        """The request's `writer` ({provider, model}, the sheet's "Prompt written by"), checked against what is set up and
        listed here; None means the default, the strong tier."""
        try:
            choice = text_choice_config(body.get("writer"), "prompt")
            jobs.check_text_choice(choice, "prompt")
        except ValueError as e:
            raise ArtRefusal(422, "bad-writer", str(e)) from e
        return choice

    def art_picker(body: dict):
        """The text backend that looks at a picture for drawing faults: the request's `picker` ({provider, model}, checked
        as a writer is), else the first configured cloud model that can see pictures (`JobManager.vision_model`). None
        when none can."""
        try:
            choice = text_choice_config(body.get("picker"), "choosing calls")
            jobs.check_text_choice(choice, "choosing calls")
        except ValueError as e:
            raise ArtRefusal(422, "bad-picker", str(e)) from e
        return jobs.vision_model(choice)

    def art_checker(body: dict):
        """The text backend that judges a picture's drawing faults and whether a fix put them right (the lightbox's check
        and fix): the request's `picker` when it sends one (`art_picker`, kept for API callers), else the strong tier of
        the first configured provider whose strong model can see pictures, falling back to the cheap tier
        (`JobManager.vision_model(tier="strong")`). None when no configured model can see pictures."""
        if body.get("picker") is not None:
            return art_picker(body)
        return jobs.vision_model(None, tier="strong")

    def art_image_choice(body: dict, kind) -> tuple[str | None, str | None]:
        """(provider, model) of the image model a sheet request draws with: for a portrait, place or thing the request's
        `portraitProvider` / `portraitModel` when it sends either (a model alone is one of `provider`'s), else `provider` /
        `model` as for every picture."""
        prov, mod = body.get("provider"), body.get("model")
        if (kind in PORTRAIT_KINDS or kind == "face") and (body.get("portraitProvider") is not None or body.get("portraitModel") is not None):
            pp = body.get("portraitProvider")
            return pp if pp is not None else prov, body.get("portraitModel")
        return prov, mod

    def illustrator(ctx: dict, style: str, quality: str = "standard", provider=None, model=None, text_needed=True,
                    portraits: str | bool | None = "main", tier: str = "cheap", writer: dict | None = None,
                    cfg: dict | None = None, picker=None, check: bool = False, checker=None,
                    fidelity: bool = False, fidelity_checker=None, faces=None, face_books: bool = False,
                    portrait_choice=None):
        """(Illustrator, image model or None, slug) for one book and style. The set is found by its slug and the
        pipeline gets the set's stored style text, so a style written another way ("Ink") never starts the set over.
        `writer` (checked, `art_writer`) writes every kind's prompt; else the `tier` model does. `cfg`, an entity run's
        checked config (`entity_choice`): the earlier books it draws are given with their EPUB, and the pipeline gets its
        entries, position and finished books (`jobs.run_limits`). `picker`, a text backend, makes the choosing calls (the
        drawing-fault check among them) instead of the cheap tier; `check` has every picture drawn checked and fixed once, by
        `checker` when given (a model that sees pictures; every other choosing call stays with the picker). `fidelity` has each
        scene and plate checked against its moment by `fidelity_checker` (a strong model that sees pictures). `faces` (the
        pipeline's, "cast", "all" or None) plans the cast's faces; `face_books` makes every earlier book's set writable, with its
        EPUB when it is here and without one otherwise, since a face is written from the index alone and filed in the book where
        its facts come from (an earlier book's set); nothing else is drawn there.
        `portrait_choice` (provider, model): the image model the portraits drawn before an on-demand scene use, else the
        picture's own."""
        if provider is not None and provider not in llm.IMAGE_PROVIDERS:
            raise ArtRefusal(422, "bad-provider", f"No image provider {provider!r}.")
        if model is not None and (not isinstance(model, str) or (provider and not llm.image_model(provider, model))):
            raise ArtRefusal(422, "bad-model", f"Unknown image model {model!r}.")
        if quality not in QUALITIES:
            raise ArtRefusal(422, "bad-config", "quality must be draft, standard or best.")
        # One picture asked for in the sheet is written by the chosen writer, else the strong tier (`tier`); runs keep
        # their own choices (`JobManager._art`).
        text_model = jobs.writer_model(writer, tier) if text_needed else None
        if text_model is None and text_needed:
            raise ArtRefusal(409, "no-text-model", "Pictures need a cloud model to write their prompts. Add a key in Settings.")
        portrait_image = None
        if portrait_choice is not None and tuple(portrait_choice) != (provider, model):
            pp, pm = portrait_choice
            if pp is not None and pp not in llm.IMAGE_PROVIDERS:
                raise ArtRefusal(422, "bad-provider", f"No image provider {pp!r}.")
            if pm is not None and (not isinstance(pm, str) or (pp and not llm.image_model(pp, pm))):
                raise ArtRefusal(422, "bad-model", f"Unknown image model {pm!r}.")
            try:
                portrait_image = jobs.image_model(pp, pm)
            except ValueError:
                portrait_image = None          # no key for it: the scene's model draws them
        try:
            image = jobs.image_model(provider, model)
        except ValueError as e:
            raise ArtRefusal(422, "bad-model", str(e)) from e
        slug_, style = arts.resolve(ctx["hash"], style)
        books_ = []
        for d in art_prior(ctx):   # every earlier book; what a reader has not finished is kept out by `finished` on the job
            ph = artstore.text_hash(d)
            if artstore.HASH.fullmatch(ph):
                pb = prior_epub(ph) if (cfg is not None and entity_run(cfg, d)) or face_books else None
                books_.append(arts.book(d, pb, ph, arts.resolve(ph, style)[1], None, draw=pb is not None or face_books))
        books_.append(arts.book(ctx["doc"], art_epub(ctx), ctx["hash"], style, None))
        extra = run_limits(cfg, ctx["doc"], len(books_) - 1) if cfg is not None else {}
        if "portraits" in extra:
            portraits = extra.pop("portraits")
        # The sheet's writer writes every kind, and the sheet already chose the image model for the kind it draws.
        return artmod.Illustrator(books_, text_model, image, style, portraits=portraits, quality=quality,
                                  log=lambda m: None, pause=0,
                                  cheap_text=picker or (jobs.cheap_model(None) if text_needed else None),
                                  portrait_text=text_model, portrait_image=portrait_image or image, check=check, checker=checker,
                                  fidelity=fidelity and fidelity_checker is not None, fidelity_checker=fidelity_checker,
                                  **({"faces": faces} if faces else {}), **extra), image, slug_

    def entity_choice(ctx: dict, cfg: dict) -> tuple[dict, list[str]]:
        """Check a checked art config's entries, position and finished books against the index, as the reader stands:
        `until` is resolved to an anchor of this book (`art_position`, finished mode), every entry must be visible there
        to a reader who finished `finished` and be a person or creature. Returns the config with `until` as
        {"p": anchor id, "book": series book key} and `finished` checked, and the editions of the earlier books the run
        draws into (finished ones with their EPUB here). An unknown entry and one past the position get the same answer."""
        if not (cfg.get("entities") or cfg.get("until")):
            return cfg, []
        fin = art_finished(ctx, {"finished": cfg.get("finished")})
        sbook = (ctx["doc"].get("series") or {}).get("book")
        until = cfg.get("until")
        if until:
            if until.get("book") is not None and until["book"] != sbook:
                raise ArtRefusal(422, "bad-position", "The position is in another book.")
            _, at = art_position(ctx, {"p": until["p"]})
            if at is None:
                raise ArtRefusal(422, "not-visible", "You haven't reached that yet.")
        else:
            at = ctx["doc"]["anchors"][-1]["id"]
        cfg = {**cfg, "finished": fin, "until": {"p": at, "book": sbook} if until else None}
        il = illustrator(ctx, cfg["style"], cfg["quality"], cfg["provider"], cfg["model"], text_needed=False)[0]
        v = il.view(len(il.books) - 1, at, frozenset(fin))     # never None here: None would be a run's "every book"
        types = {e["id"]: e["type"] for e in v["entities"]}
        for eid in cfg.get("entities") or []:
            if eid not in types:
                raise ArtRefusal(422, "not-visible", "You haven't reached that yet.")
            if types[eid] not in artmod.PORTRAIT_TYPES:
                raise ArtRefusal(422, "bad-entity", "Only a person or a creature has portraits through the book.")
        also = [artstore.text_hash(d) for d in art_prior(ctx) if entity_run(cfg, d)]
        return cfg, [ph for ph in also if artstore.HASH.fullmatch(ph) and library.edition_path(ph) is not None]

    def art_style(raw) -> str:
        style = " ".join(str(raw or "").split())
        if not style or len(style) > 200:
            raise ArtRefusal(422, "bad-style", "Choose a style, or write one of at most 200 characters.")
        return style

    def query_position(ctx: dict, raw: str) -> str | float:
        """A position from a query string: an anchor id of the index when it is one (an id may look like a number, "1"),
        else the fraction of the book read when it reads as one, else the string as given (`art_position` refuses it)."""
        if any(a.get("id") == raw for a in ctx["doc"].get("anchors", [])):
            return raw
        v = decimal_position(raw)
        return raw if v is None else v

    def art_position(ctx: dict, body: dict) -> tuple[bool, str | None]:
        """(given, anchor) of the reader's position `p`: an anchor id, or the fraction of the book's words read (as the
        Reader's address), gated in "finished" mode like `/v0` with a `block` locator."""
        p = body.get("p", body.get("anchor"))
        if p is None:
            return False, None
        if isinstance(p, str):
            if p not in {a["id"] for a in ctx["doc"]["anchors"]}:
                raise ArtRefusal(422, "bad-position", "The position is not understood.")
            return True, p
        if isinstance(p, bool) or not isinstance(p, (int, float)) or not 0 <= p <= 1:
            raise ArtRefusal(422, "bad-position", "The position is not understood.")
        book = art_epub(ctx)
        seq = min(frontier_seq(book, p), len(book.blocks) - 1)
        # The block being read does not count, unless the whole book is read.
        pos = protocol.make_position(block=str(seq), textHash=ctx["hash"], inclusive="true" if p >= 1 else "false")
        try:
            anchor, _ = proto.locate_anchor(ctx["item"], pos, False)
        except protocol.Problem as e:
            raise ArtRefusal(422, "bad-position", e.detail or e.title) from e
        return True, anchor

    def reach_seq(ctx: dict, p) -> int | None:
        """The block the reader is in at position `p` (an anchor id of the index, or the Reader's word fraction, finished
        mode), for naming chapters: a chapter whose first block is at or before it is reached (the one being read and every
        earlier one), one that starts after it is unread and is never named by its title. A fraction gives the block
        holding word `floor(p × words)` (`frontier_seq`; the whole book at 1), an anchor id the block it resolves to (an
        unresolved one the latest resolved one's at or before it, so it only under-reveals; -1, nothing reached, when
        there is none). None only without `p`."""
        if p is None:
            return None
        book = art_epub(ctx)
        if isinstance(p, str):
            anchors_ = ctx["doc"].get("anchors") or []
            found = anchormod.resolve(anchors_, book.blocks)
            # an unresolved anchor is placed at the latest resolved one at or before it (never the next one's block, which
            # would move the reader forward); none before it, or an id not in the index: nothing reached
            at = -1
            for a in anchors_:
                if found.get(a["id"]) is not None:
                    at = int(found[a["id"]])
                if a["id"] == p:
                    return at
            return -1
        return frontier_seq(book, p)


    # ---- what lies past the position stays on the server (SPEC §7.5, `shown.py`) -------------------------------------

    class Reach:
        """What the server knows of where a reader is: `whole` (the book is finished), a position `p` (the fraction of the
        book's words read, or an anchor id) or nothing; `finished` the earlier books finished (None: not said)."""
        def __init__(self, whole=False, p=None, finished=None, source=None):
            self.whole, self.p, self.finished, self.source = whole, p, finished, source

        @property
        def known(self) -> bool:
            return self.whole or self.p is not None

    def split_finished(raw: str | None) -> tuple[bool, list[str] | None]:
        """`finished=all,key,key`: ("all" says this book is finished, the keys are earlier books) as (whole, keys); absent
        is (False, None), empty is (False, [])."""
        if raw is None:
            return False, None
        toks = [t.strip() for t in raw.split(",") if t.strip()]
        return "all" in toks, [t for t in toks if t != "all"][:100]

    def parse_p(raw, doc: dict | None):
        """A request's `p`: the fraction of the book's words read (0..1) or an anchor id of `doc`; 422 otherwise."""
        if raw is None or raw == "":
            return None
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and 0 <= raw <= 1:
            return float(raw)
        if isinstance(raw, str):
            if doc is not None and any(a.get("id") == raw for a in doc.get("anchors", [])):
                return raw
            v = decimal_position(raw)
            if v is not None:
                return v
        raise HTTPException(422, "The position is not understood.")

    hash_map: list = [None, {}]      # (signature of the index files, {textHash: [keys]})

    def keys_of_hash(text_hash: str, request: Request | None = None) -> list[str]:
        """The index keys that hold this edition. One scan of the library answers every edition: with a `request` it is made
        once per request (a list of 40 runs asks 40 times)."""
        def build() -> dict[str, list[str]]:
            try:       # kept while no index file changes (the same stat signature the scan itself goes by)
                sig = tuple((str(p), p.stat().st_mtime_ns) for _, _, p in library._paths())
            except OSError:
                sig = None
            if sig is not None and hash_map[0] == sig:
                return hash_map[1]
            out: dict[str, list[str]] = {}
            for k, it in library.scan().items():
                if it["doc"].get("kind") == "index":
                    for h in {ed.get("textHash") for ed in it["doc"].get("editions", [])}:
                        out.setdefault(h, []).append(k)
            hash_map[:] = [sig, out]
            return out
        if request is None:
            return build().get(text_hash, [])
        if not hasattr(request.state, "hash_keys"):
            request.state.hash_keys = build()
        return request.state.hash_keys.get(text_hash, [])

    def reach_of(request: Request, keys, p: str | None = None, finished: str | None = None,
                 doc: dict | None = None) -> Reach:
        """The reader's position, in order: the request's own (`p`, and `finished=all` for this book), else the one the
        Reader last reported for one of `keys` (newest wins), else unknown. `finished` names the earlier books finished
        (the request's when given, even without `p`, else the held one)."""
        whole, fin = split_finished(finished)
        pv = parse_p(p, doc)
        if pv is not None or whole:
            return Reach(whole, pv, fin if fin is not None else [], "request")      # absent: none finished (SPEC §7.1)
        if not readings.any(who(request)):      # nothing reported: no need to look the keys up
            return Reach(False, None, fin, None)
        held = readings.newest(who(request), keys() if callable(keys) else keys)
        if held is None:
            return Reach(False, None, fin, None)
        return Reach("all" in held["finished"], held["p"],
                     fin if fin is not None else [x for x in held["finished"] if x != "all"], "held")

    def block_at(book: epub.Book, doc: dict | None, p) -> int:
        """The block the reader is in at `p` (see `reach_seq`), for a book and its index document if any."""
        if isinstance(p, str):
            anchors_ = (doc or {}).get("anchors") or []
            found = anchormod.resolve(anchors_, book.blocks)
            at = -1
            for a in anchors_:
                if found.get(a["id"]) is not None:
                    at = int(found[a["id"]])
                if a["id"] == p:
                    return at
            return -1
        return frontier_seq(book, p)

    def at_of(reach: Reach, book: epub.Book | None, doc: dict | None = None):
        """`reach` as the chapter rules' position: "all", None, or {p, seq}. Without the book file a fraction cannot be
        placed, so it is unknown (every chapter unread)."""
        if reach.whole:
            return "all"
        if reach.p is None or book is None:
            return None
        return {"p": reach.p if isinstance(reach.p, float) else None, "seq": block_at(book, doc, reach.p)}

    def book_rows(p: Path, book: epub.Book) -> list[dict]:
        """The EPUB's sections as the chapter rules take them: {title, start, words, story, number}."""
        spans = readmod.chapter_spans(book)
        if book.chapters:
            flags, nums = sections_story(p, book), toc_numbers(p, book)
        else:
            flags, nums = [True] * len(spans), [{"number": None}] * len(spans)
        return [{"title": c["title"], "start": c["firstSeq"], "words": c["words"], "story": f, "number": n["number"]}
                for c, f, n in zip(spans, flags, nums)]

    def gated_rows(rows: list[dict], book: epub.Book | None, at) -> list[dict]:
        """`rows` placed with `k` and `from` for the chapter rules (the fraction needs every row's words)."""
        total = sum(len(b.words) for b in book.blocks) if book is not None else None
        return shown.placed(rows, total)

    def name_chapters(rows: list[dict], book: epub.Book | None, at, key: str = "title") -> list[dict]:
        """`rows` (each with `title`, `start`, `words`, `story`) with every unread chapter's title replaced by its unread
        name, everything else about the row as it was."""
        placed = gated_rows(rows, book, at)
        return [{**r, key: shown.chapter_shown(c, at)} for r, c in zip(rows, placed)]

    def mask_in(value, rows: list[dict] | None, book: epub.Book | None, at):
        """Any string inside `value` (a job's progress, an event) with unread chapter titles replaced."""
        if at == "all":
            return value
        placed = gated_rows(rows or [], book, at)

        def walk(v):
            if isinstance(v, str):
                return shown.mask_titles(v, placed, at)
            if isinstance(v, list):
                return [walk(x) for x in v]
            if isinstance(v, dict):
                return {k: (x if k in ("type", "kind", "id", "n") else walk(x)) for k, x in v.items()}
            return v
        return walk(value)

    def want_full(build: bool) -> bool:
        """The one exception (SPEC §7.5): a tool that chooses chapters before an index exists sends `build=1` and gets the
        titles whole."""
        return bool(build)

    def kind_only(d):
        """A book's kind without the sentence that says why: `why` quotes the titles that decided it (SPEC §7.5)."""
        if isinstance(d, dict) and isinstance(d.get("bookKind"), dict) and "why" in d["bookKind"]:
            return {**d, "bookKind": {k: v for k, v in d["bookKind"].items() if k != "why"}}
        return d

    def gated_job_entry(e: dict, request: Request, p, finished, read) -> dict:
        """The running build a catalog entry carries (`job`), through the same gate as the runs: no total, no text."""
        if not e.get("job"):
            return e
        j = jobs.jobs.get(e["job"]["id"])
        gate = job_gate(j, request, p, finished, read) if j is not None else None
        return {**e, "job": {**e["job"], "progress": gate.clean(e["job"]["progress"]) if gate else e["job"]["progress"]}} \
            if gate else e

    def shown_chapters(request: Request, meta: dict, keys: list[str], p, finished, chapters: list[dict]) -> list[dict]:
        """A stored book's sections with the unread ones named by number only; unknown position: every one unread."""
        try:
            book = parsed(books.path(meta["id"]))
        except (KeyError, OSError, ValueError):
            book = None
        at = at_of(reach_of(request, keys, p, finished), book)
        if at == "all":
            return chapters
        if book is None:     # nothing places the sections: they are all unread
            at = None
        return [{**c, "title": t["title"]} for c, t in zip(chapters, name_chapters(chapters, book, at))]

    def art_job(il, kind: str, target, given: bool, at: str | None, shape=None, finished: list[str] | None = None,
                looks: str = "make"):
        if kind not in artmod.SHAPE_OF:
            raise ArtRefusal(422, "bad-kind", "kind must be plate, event, comic, portrait, place or thing.")
        if not isinstance(target, str) or not target:
            raise ArtRefusal(422, "bad-target", "Say what the picture is of.")
        if shape is not None and shape not in ("square", "portrait", "landscape"):
            raise ArtRefusal(422, "bad-shape", "shape must be square, portrait or landscape.")
        if given and at is None:
            raise ArtRefusal(422, "not-visible", "You haven't reached that yet.")
        if kind == "comic" and not given:
            # with no position the pipeline would take the whole chapter: a comic is only ever of what the reader reached
            raise ArtRefusal(422, "bad-position", "A comic needs the reader's position.")
        try:
            fin_ = set(finished or ())       # a reader's job: absent is none finished, never a run's None ("every book")
            if looks == "make":
                return il.job(kind, target, at=at, shape=shape, finished=fin_)
            return il.job(kind, target, at=at, shape=shape, finished=fin_, looks=looks)
        except artmod.NotVisible as e:
            raise ArtRefusal(422, "not-visible", "You haven't reached that yet.") from e
        except artmod.TextFailed as e:      # the on-demand plate's screening call failed twice
            raise ArtRefusal(502, "model-failed", str(e)[:200] or "The text model failed.") from e
        except artmod.TooFewMoments as e:   # a comic of a chapter with fewer than two moments reached
            raise ArtRefusal(422, "too-few-moments", "A comic needs at least two moments of this chapter that you have "
                                                     "reached.") from e
        except (KeyError, StopIteration, ValueError) as e:
            raise ArtRefusal(404, "no-target", "There is no such chapter, event or entry in this index.") from e

    def draw_given(il, job, pr, text_: str, user_refs=(), first: bool = True) -> dict:
        """Draw the prompt as given (the person's own or edited text, or an old prompt): with `text` the pipeline never
        softens it, and a refusal is raised with the provider's reason and recorded as no skip, so the person may try again.
        `user_refs` (`art.UserRef`) are the person's own reference pictures; only a hand-started draw passes them."""
        try:
            rec = il.draw(job, prompt=pr, text=text_, **({"user_refs": list(user_refs)} if user_refs else {}),
                          **({} if first else {"portraits_first": False}))
        except images.ImageRefused as e:
            raise ArtRefusal(422, "refused", f"refused: {e.reason[:160]}") from e
        if rec is None:
            why = il.report.reasons[-1]["reason"] if il.report.reasons else next(iter(il.report.skipped), "skipped")
            raise ArtRefusal(422, "refused" if why.startswith("refused") else "skipped", why)
        return rec

    def prompt_for(il, args: tuple, first: bool = True):
        """(job, Prompt) for one picture, as the prompt and draw routes both need it: one writer call (two with its rewrite).
        Nothing else is written on the way: no world note, no appearance note (the person's own background note is read by
        the pipeline from the set, as saved by `PUT .../art/world`)."""
        job = art_job(*args)                     # not visible: no call at all
        try:
            return job, il.make_prompt(job, **({} if first else {"portraits_first": False}))
        except artmod.NotVisible as e:
            raise ArtRefusal(422, "not-visible", "You haven't reached that yet.") from e
        except artmod.TextFailed as e:
            raise ArtRefusal(502, "model-failed", str(e)[:200] or "The text model failed.") from e
        except artmod.Dropped as e:   # the check and the word it caught, for the person to act on
            raise ArtRefusal(422, "dropped", str(e), e.say) from e
        except ValueError as e:
            raise ArtRefusal(422, "dropped", str(e)) from e

    def prompt_parts(il, pr, style: str) -> tuple[str, str, str]:
        """(body, style sentence, no-text sentence) of a Prompt: the writer's text carries no style words, so a style is
        changed by swapping the sentence, with no new call."""
        return pr.body, il.style_sentence(style), pr.no_text

    def style_sentences(il, h: str) -> dict[str, str]:
        """slug -> style sentence for every listed style and every set this edition has (a custom one by its stored text)."""
        out = {k: il.style_sentence(k) for k in [*artmod.STYLES, *(st["slug"] for st in style_store.all())]}
        for st in arts.styles(h):
            if st.get("style") and st["slug"] not in out:
                out[st["slug"]] = il.style_sentence(st["style"])
        return out

    def portraits_first(body: dict) -> bool:
        """The request's `portraitsFirst` (default true): whether a scene drawn on demand first draws the recurring figures'
        missing portraits. The person declines with false."""
        v = body.get("portraitsFirst", True)
        if not isinstance(v, bool):
            raise ArtRefusal(422, "bad-config", "portraitsFirst must be true or false.")
        return v

    def prompt_key(key: str, job, fin, first: bool = True) -> tuple:
        """What a cached Prompt is for: never the style or the shape, which change no word the writer wrote. `finished` is
        the reader's list (`art_finished`: absent is [], none read); a None (every earlier book, a run's) would be ("*",). The reader's frontier (`job.reach`) is
        part of it too, kept as a safe margin: a comic's panels are chosen among the moments reached, so a page written
        further on is never reused for a reader who is further back. So is whether the portraits come first (`first`): a prompt
        written for figures that will have a portrait is not one for a reader who declined them."""
        return (key, job.kind, job.target, job.anchor, ("*",) if fin is None else tuple(fin), getattr(job, "reach", None), first)

    def picked_references(il, job, pr, fin) -> list:
        """The references the pipeline would attach in this set to a picture showing `pr.shows`: a scene's figures most tied
        first (at most `art.MAX_REFERENCES`), a look-change portrait its previous portrait, nothing for anything else."""
        pick = getattr(il, "references", None)
        if pick is not None:
            return pick(job, list(pr.shows), fin, figures=pr.figures) if pr.figures is not None else pick(job, list(pr.shows), fin)
        # until `Illustrator.references` lands: the same rule from the pipeline's own parts
        pos = (job.bi, il.books[job.bi].ord_of[pr.anchor])
        if job.kind in artmod.SCENE_KINDS:
            return il._references(list(pr.shows), pos, il.view(job.bi, pr.anchor, fin), fin)
        if job.kind == "portrait" and job.change:
            prev = il.latest_picture(job.target, pos, ("portrait",), strict=True, finished=fin, current=True)
            return [prev] if prev else []
        return []

    def earlier_keys(ctx: dict) -> list[str]:
        """Every earlier book of the series in its default reading order (in the library or not)."""
        sref = ctx["doc"].get("series")
        if not sref:
            return []
        manifest, _ = proto.series_parts(ctx["item"], library.scan())
        if not manifest:
            return []
        order = manifest["doc"]["orders"].get(manifest["doc"].get("defaultOrder"), [])
        return order[:order.index(sref["book"])] if sref["book"] in order else []

    def restyled(il, job, pr, slug_: str, made_in: str):
        """A cached Prompt made for one set, ready to draw into this one: the chosen shape, and when the set differs its
        references taken again from this set's pictures, of the same entities (a set's pictures are the only references
        it sends). `inherits` keeps what the text carries and adds what the new references carry."""
        pr.shape = job.shape or artmod.SHAPE_OF[job.kind]
        if made_in == slug_:
            return pr
        fin = None if job.finished is None else frozenset(job.finished)
        refs = picked_references(il, job, pr, fin)
        def book_key(j: int) -> str:   # as the pipeline stores book keys: the series book key, else the index id
            d = il.books[j].doc
            return str((d.get("series") or {}).get("book") or d.get("id") or j)
        inherits = set(pr.inherits)
        for j, r in refs:
            inherits |= set(r.get("inherits", [])) | ({book_key(j)} if j != job.bi else set())
        pr.references, pr.inherits = refs, sorted(inherits - {book_key(job.bi)})
        return pr

    def edition_hashes(ctx: dict) -> list[str]:
        """The editions a reference of this index's pictures may live in: this one, then the earlier books of its series
        (a reference picture is stored as an id with no book, and `latest_picture` walks the earlier books)."""
        out = [ctx["hash"]]
        try:
            for d in art_prior(ctx):
                ph = artstore.text_hash(d)
                if artstore.HASH.fullmatch(ph) and ph not in out:
                    out.append(ph)
        except Exception:
            pass
        return out

    def figure_ref_url(hashes: list[str], slug_: str, ref) -> str | None:
        """The URL of a stored reference (a plain id of this style's set, or {set, id} of another style's set), served from the
        edition that holds that picture (this one, else an earlier book's: the search `redraw_references` makes); None for
        none, anything malformed, or a picture no edition holds. Built from checked ids only."""
        if isinstance(ref, str):
            pid_, sl = ref, slug_
        elif isinstance(ref, dict) and isinstance(ref.get("set"), str) and isinstance(ref.get("id"), str):
            pid_, sl = ref["id"], ref["set"]
        else:
            return None
        if not (artstore.PID.fullmatch(pid_) and artstore.SLUG.fullmatch(sl)):
            return None
        for h in hashes:
            m = arts.manifest(h, sl)
            if m and any(r.get("id") == pid_ for r in m.get("pictures", [])):
                return f"/api/art/{h}/{sl}/{pid_}"
        return None

    def worn_json(f: dict) -> dict:
        """A labelled figure's clothes as the record or Prompt carries them (`art.Illustrator._worn`): "clothes", a string,
        and a comic's "panels", panel numbers, each only when present and well formed; {} for an older figure."""
        c = f.get("clothes")
        if not isinstance(c, str) or not c.strip():
            return {}
        ps = f.get("panels")
        ok = isinstance(ps, list) and ps and all(isinstance(x, int) and not isinstance(x, bool) for x in ps)
        return {"clothes": c, **({"panels": list(ps)} if ok else {})}

    def picture_json(ctx: dict, slug_: str, rec: dict, hashes: list[str] | None = None) -> dict:
        rec = art_read(ctx, rec)
        out = {**rec, "url": f"/api/art/{ctx['hash']}/{slug_}/{rec['id']}"}
        if isinstance(rec.get("userRefs"), list):   # the person's own pictures, each served from the edition's `refs/`
            out["userRefs"] = [{**r, "url": f"/api/art/{ctx['hash']}/refs/{r['sha']}"} for r in rec["userRefs"]
                               if isinstance(r, dict) and artstore.SHA.fullmatch(str(r.get("sha") or ""))]
        if isinstance(rec.get("figures"), list):    # each reference as a URL (or null), as the prompt route answers
            hashes = hashes if hashes is not None else edition_hashes(ctx)
            out["figures"] = [{"label": f.get("label"), "entity": f.get("entity"), "ref": figure_ref_url(hashes, slug_, f.get("ref")),
                               **worn_json(f)}
                              for f in rec["figures"] if isinstance(f, dict)]
        return out

    def ref_json(il, refs, slug_: str) -> list[dict]:
        """The references as the sheet lists them, each served from its own set: a likeness from another style's set
        carries that set's slug (`set`)."""
        return [{"id": r["id"], "kind": r["kind"], "target": r["target"], **({"set": r["set"]} if r.get("set") else {}),
                 "url": f"/api/art/{artstore.text_hash(il.books[j].doc)}/{r.get('set') or slug_}/{r['id']}"}
                for j, r in refs]

    def figures_json(il, pr, slug_: str) -> list[dict] | None:
        """A scene prompt's labelled figures for the sheet: label, entity id and the reference's URL (null when none)."""
        if pr.figures is None:
            return None
        return [{"label": f["label"], "entity": f["entity"],
                 "ref": (ref_json(il, [hit], slug_)[0]["url"] if hit else None), **worn_json(f)}
                for f, hit in artmod.Illustrator.pair_figures(pr.figures, pr.references)]

    def art_busy(h: str) -> None:
        if jobs.drawing(h):
            raise ArtRefusal(409, "busy", "Pictures are being drawn for this book. Try again once that run has finished.")

    def art_route(fn):
        """Run a pictures route off the event loop (they read books and wait on models), answering refusals as
        {detail, code}."""
        import functools

        @functools.wraps(fn)
        async def wrapped(*args, **kwargs):
            def work():
                try:
                    return fn(*args, **kwargs)
                except ArtRefusal as e:
                    return art_error(e.status, e.code, e.detail, e.why, e.extra)
                except llm.ProviderError as e:
                    return art_error(502, "model-failed", str(e)[:200])
            return await asyncio.get_running_loop().run_in_executor(None, work)
        return wrapped

    # The prompt route's Prompt, reused by draw when the job matches (an hour, the 32 latest), behind one lock.
    prompts: OrderedDict[tuple, tuple[float, object]] = OrderedDict()
    prompts_lock = threading.Lock()

    def remember_prompt(k: tuple, pr, slug_: str = "") -> None:
        with prompts_lock:
            prompts[k] = (time.time(), pr, slug_)
            prompts.move_to_end(k)
            while len(prompts) > 32:
                prompts.popitem(last=False)

    def recall_prompt(k: tuple, with_slug: bool = False):
        """The cached Prompt (a copy), or None; `with_slug`: (Prompt, the slug of the set it was made for)."""
        with prompts_lock:
            hit = prompts.get(k)
        pr = copy.copy(hit[1]) if hit and time.time() - hit[0] < 3600 else None
        return ((pr, hit[2]) if pr else (None, "")) if with_slug else pr

    app.state.art_prompts = (remember_prompt, recall_prompt, prompts)   # for tests

    # The soften replies written for a job (by `prompt_key`) from a refused text the server itself wrote at that job's
    # anchor, with the prompt cache's lifetime: a draw of one of them is server text written at that anchor too.
    softs: OrderedDict[tuple, tuple[float, list]] = OrderedDict()

    def remember_soft(k: tuple, pr) -> None:
        with prompts_lock:
            old = softs.get(k)
            kept = [x for x in (old[1] if old and time.time() - old[0] < 3600 else [])][-7:]
            softs[k] = (time.time(), [*kept, copy.copy(pr)])
            softs.move_to_end(k)
            while len(softs) > 32:
                softs.popitem(last=False)

    def recall_softs(k: tuple) -> list:
        with prompts_lock:
            hit = softs.get(k)
        return list(hit[1]) if hit and time.time() - hit[0] < 3600 else []

    def written_as(il, h: str, style: str, pr, text_: str) -> bool:
        """Whether `text_` is the server's own text of Prompt `pr`: its body, a style sentence (the request's, the prompt's
        own, any listed style or set of the edition) and its no-text line, joined as the sheet joins them, so a style change
        alone keeps it the server's."""
        if pr is None or not getattr(pr, "body", None):
            return pr is not None and " ".join(text_.split()) == " ".join(pr.text.split())
        sentences = {il.style_sentence(style), pr.style, *style_sentences(il, h).values()}
        squash = lambda x: " ".join(str(x or "").split())    # noqa: E731
        want = squash(text_)
        return any(want == " ".join(p for p in (squash(pr.body), squash(st), squash(pr.no_text)) if p) for st in sentences)

    def server_written(il, h: str, style: str, k: tuple, text_: str, fresh=None) -> bool:
        """Whether `text_` was written by the server from the material at the job's anchor (`k` its `prompt_key`): the
        prompt cached for it (or `fresh`, the one just written), or one of its remembered soften replies."""
        return server_match(il, h, style, k, text_, fresh=fresh) is not None

    def server_match(il, h: str, style: str, k: tuple, text_: str, fresh=None):
        """The server-written Prompt `text_` is (see `server_written`), the latest soften reply first among equals: None
        when the text is not the server's."""
        cands = [fresh or recall_prompt(k), *recall_softs(k)]
        return next((pr for pr in reversed(cands) if pr and written_as(il, h, style, pr, text_)), None)

    def dress_as(pr, written) -> None:
        """Set the figures' clothes of the Prompt being drawn (`pr`) from the server-written Prompt the text is (`written`),
        or take every clothes line off when the text is not the server's (None): the person's own words may dress the
        figures otherwise, so nothing the writer said about clothes is recorded for them."""
        if pr.figures is None:
            return
        worn = {f.get("label"): worn_json(f) for f in (written.figures or [])} if written is not None else {}
        pr.figures = [{**{x: v for x, v in f.items() if x not in ("clothes", "panels")}, **worn.get(f.get("label"), {})}
                      for f in pr.figures]

    def comic_matches(il, h: str, style: str, k: tuple, text_: str) -> list[tuple[tuple, object]]:
        """Every server-written comic text of the same chapter of this index under another key (`prompt_key`: another
        anchor, frontier or set of finished books) that `text_` is (exactly, or its body with any style sentence): the cached
        prompts and the remembered soften replies, each with its key."""
        now = time.time()
        with prompts_lock:
            found = [(kk, v[1]) for kk, v in prompts.items() if now - v[0] < 3600]
            found += [(kk, x) for kk, (t, xs) in softs.items() if now - t < 3600 for x in xs]
        return [(kk, copy.copy(x)) for kk, x in found
                if kk[:3] == k[:3] and kk != k and written_as(il, h, style, x, text_)]

    def comic_place(il, h: str, style: str, k: tuple, job, text_: str, at: str, fresh=None):
        """Where a comic text drawn or softened at the reader's position `at` is filed, since a page's anchor moves with the
        position: its own job's anchor and panels when the server wrote it for this job (None); the anchor and panels of the
        server-written page of the same chapter it is, written for a frontier the reader has reached (that Prompt and its
        key, the job then taking that anchor and those panels); "position" for any other text, the person's own, which the
        caller files at the reader's position anchor. Server text of a page whose anchor the reader has not reached is
        refused, 422 `not-visible`, under any set of finished books: it tells moments past the position. A page written for
        another set of finished books is the person's text here (its references and `inherits` are this reader's)."""
        if server_written(il, h, style, k, text_, fresh=fresh):
            return None
        ords = il.books[job.bi].ord_of
        hits = comic_matches(il, h, style, k, text_)
        if any(kk[3] not in ords or ords[kk[3]] > ords[at] for kk, _ in hits):
            raise ArtRefusal(422, "not-visible", "You haven't reached that yet.")
        same = [(kk, x) for kk, x in hits if kk[4] == k[4]]
        if same:
            kk, x = max(same, key=lambda hit: ords[hit[0][3]])
            job.anchor, job.panels = x.anchor, list(x.panels or job.panels)
            return x, kk
        return "position"

    def later_than(il, job, at: str | None) -> bool:
        """Whether the reader's position anchor `at` comes after the job's anchor."""
        ords = il.books[job.bi].ord_of
        return at is not None and ords[at] > ords[job.anchor]

    def at_position(il, job, at: str | None) -> bool:
        """File an entity picture of the book being read at the reader's position `at` (text the server did not write at
        the job's anchor is bounded only by what the reader has read). True when the anchor moved."""
        if job.kind not in artmod.ENTITY_KINDS or at is None or job.bi != len(il.books) - 1:
            return False
        ords = il.books[job.bi].ord_of
        if ords[at] <= ords[job.anchor]:
            return False
        job.anchor = at
        return True

    @app.get("/api/art")
    def art_sets():
        """Every art set on this server, per book, for Settings: the index it belongs to, its styles and their size."""
        found: dict[str, dict] = {}
        for it in library.scan().values():
            if it["doc"].get("kind") == "index":
                h = artstore.text_hash(it["doc"])
                if h not in found or (it["source"] == "generated" and found[h]["source"] != "generated"):
                    found[h] = it
        out = []
        for h in arts.editions():
            it = found.get(h)
            styles = [{k: s[k] for k in ("style", "slug", "pictures", "bytes")} for s in arts.styles(h)]
            rd = arts.refs_dir(h)       # the person's uploaded reference pictures, shared by the sets
            refs_bytes = sum(f.stat().st_size for f in rd.iterdir() if f.is_file()) if rd.is_dir() else 0
            out.append({"key": it["key"] if it else None, "title": (it["doc"].get("work") or {}).get("title") if it else None,
                        "textHash": h, "styles": styles, "refsBytes": refs_bytes,
                        "bytes": sum(s["bytes"] for s in styles) + refs_bytes})
        return out

    @app.delete("/api/art/{text_hash}")
    def art_remove_sets(text_hash: str, style: str | None = None):
        """Remove a book's pictures (one style with `?style=`), kept for undo in the journal of an index of that edition."""
        try:
            if not artstore.HASH.fullmatch(text_hash):
                raise ArtRefusal(404, "no-set", "no pictures for that book")
            slugs = [s["slug"] for s in arts.styles(text_hash) if style is None or s["slug"] == artmod.style_slug(style)]
            if not slugs:
                raise ArtRefusal(404, "no-set", "no pictures for that book")
            art_busy(text_hash)
            key = next((it["key"] for it in library.scan().values() if it["doc"].get("kind") == "index"
                        and artstore.text_hash(it["doc"]) == text_hash), None)
            entry = None
            # every set going: the person's uploads (shared by the sets) go too
            refs_dir = arts.refs_dir(text_hash)
            every = len(slugs) == len(arts.styles(text_hash)) and refs_dir.is_dir()
            if key:
                entry = journal_art(key, [], {"op": "remove-sets", "textHash": text_hash, "sets": slugs,
                                              **({"refs": True} if every else {})},
                                    f"removed the pictures ({', '.join(slugs)})")
            for slug_ in slugs:
                with arts.lock(text_hash, slug_):
                    folder = arts.folder(text_hash, slug_)
                    if entry:
                        shutil.copytree(folder, identity.dir / entry["id"] / slug_)
                    shutil.rmtree(folder)
                    arts.clear_variants(text_hash, slug_)
            if every:
                with arts.refs_lock:       # no upload lands between the copy for undo and the removal
                    if entry:
                        shutil.copytree(refs_dir, identity.dir / entry["id"] / artstore.REFS)
                    shutil.rmtree(refs_dir, ignore_errors=True)
            parent = arts.root / text_hash
            if parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
            if not parent.is_dir():
                arts.clear_variants(text_hash)
        except ArtRefusal as e:
            return art_error(e.status, e.code, e.detail)
        return {"removed": slugs, "undo": entry["id"] if entry else None}

    GRIDS: dict[tuple[str, str], list | None] = {}     # (textHash, picture id) -> panel boxes, for comics drawn before `grid`

    def comic_grid_of(h: str, slug_: str, pid: str):
        """The panel boxes of a comic whose record has no `grid` (drawn before it), found from its file once and kept in
        memory by picture id; never written. None without Pillow or when the boxes are not found."""
        if (h, pid) not in GRIDS:
            f = arts.path(h, slug_, pid)
            rec = arts.find(h, pid)
            n = len([x for x in (rec[1].get("panels") or []) if isinstance(x, str)]) if rec else 0
            try:
                GRIDS[(h, pid)] = artmod.comic_grid(f.read_bytes(), n) if f and n else None
            except Exception:
                GRIDS[(h, pid)] = None
        return GRIDS[(h, pid)]

    @app.get("/api/library/{key}/art")
    def library_art(key: str, request: Request, style: str | None = None, p: str | None = None,
                    finished: str | None = None):
        """The art set of one style with the styles present. When the reader's position is known (`p`, the fraction of the
        book's words read, and `finished`, the earlier books finished with "all" for this one; else the position the
        Reader last reported) only the pictures a client would show are sent, with the text that goes with them, and
        nothing that counts or names what is held back (SPEC §7.5). With none, every picture is sent (their ids are
        content hashes) and chapter names are hidden."""
        try:
            ctx = art_index(key)
        except ArtRefusal as e:
            return art_error(e.status, e.code, e.detail)
        h = ctx["hash"]
        styles = arts.styles(h)
        slug_ = artmod.style_slug(style) if style else (styles[0]["slug"] if styles else None)
        m = arts.manifest(h, slug_) if slug_ else None
        body = copy.deepcopy(m) if m else artmod.blank(h, style or "")
        bg = arts.background(h)                 # the person's note is the edition's, in every style
        if bg:
            body["world"] = artstore.world_of(bg)
        hashes = edition_hashes(ctx) if m and any(isinstance(r.get("figures"), list) for r in body.get("pictures", [])) else None
        body["pictures"] = [picture_json(ctx, slug_, r, hashes) for r in body.get("pictures", [])] if m else []
        for r in body["pictures"]:
            if r.get("kind") != "comic":
                continue
            if "grid" not in r:
                r["grid"] = comic_grid_of(h, slug_, r["id"])
            if "panelTexts" not in r:       # drawn before they were stored: cut from the prompt, never written
                texts = None
                cut = getattr(artmod, "panel_texts", None)
                if cut and isinstance(r.get("prompt"), str):
                    try:
                        texts = cut(r["prompt"], artmod.style_sentence((m or {}).get("style") or ""))
                    except Exception:
                        texts = None
                if texts and len(texts) == len([x for x in r.get("panels") or [] if isinstance(x, str)]):
                    r["panelTexts"] = texts
        out = {**body, "slug": slug_ if m else None, "styles": styles, "size": arts.size(h)}
        out = gate_art(ctx, key, out, request, p, finished, faces_slug=slug_ or earlier_faces_slug(ctx, style))
        # Weak: the same content is sent gzipped or not by JsonGzip, so the bytes are not the one thing the tag names.
        tag = '"' + hashlib.sha256(json.dumps(out, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:32] + '"'
        headers = {"ETag": "W/" + tag, "Cache-Control": "no-cache", "Vary": "Accept-Encoding"}   # a 304 says what the 200 says
        if any(t.strip() in (tag, "W/" + tag) for t in request.headers.get("if-none-match", "").split(",")):
            return Response(status_code=304, headers=headers)
        return JSONResponse(out, headers=headers)

    # What a picture says about how it was drawn: withheld while a book it draws on is unfinished (`inherits`).
    DRAWING_TEXT = ("prompt", "figures", "fixes", "panelTexts", "userRefs", "check", "notes", "appearance",
                    "references", "sources", "replaces")

    def art_reach(ctx: dict, key: str | None, request: Request, p, finished) -> tuple[Reach, int, bool]:
        """(reach, the reader's anchor ordinal in this book (-1 before the first), whole) for pictures."""
        reach = reach_of(request, [key] if key else (lambda: keys_of_hash(ctx["hash"])), p, finished, ctx["doc"])
        ords = {a["id"]: i for i, a in enumerate(ctx["doc"].get("anchors", []))}
        if reach.whole:
            return reach, len(ords) - 1, True
        if reach.p is None:
            return reach, -1, False
        try:
            _, anchor = art_position(ctx, {"p": reach.p})
        except ArtRefusal:      # no book file to place a fraction in: nothing is reached, so only under-reveals
            anchor = None
        return reach, ords.get(anchor, -1), False

    def field_name(title: str, placed: list[dict], at) -> str:
        """A structured chapter field (a picture's `chapter`, a plate's `target`): the chapter's name at this position, a short
        title replaced like any other; one that matches no chapter goes through the free-text rule."""
        want = title.strip().lower()
        c = next((c for c in placed if str(c.get("title") or "").strip().lower() == want), None)
        if c is not None:
            return shown.chapter_shown(c, at)
        if not placed:               # no book file to tell the chapters from other words: nothing is named
            return "A later chapter" if at != "all" else title
        return shown.mask_titles(title, placed, at)

    def book_tag(doc: dict) -> str:
        """A book as a face's facts name it (`art.Illustrator._bkey`): its series book key, else its id."""
        return str((doc.get("series") or {}).get("book") or doc.get("id") or "")

    def earlier_faces_slug(ctx: dict, style: str | None) -> str | None:
        """The style set an earlier book's faces are read from when this book has no set: the style asked for, else the first
        set any earlier book of the series has."""
        if style:
            return artmod.style_slug(style)
        for d in art_prior(ctx):
            ph = artstore.text_hash(d)
            if artstore.HASH.fullmatch(ph) and (sets := arts.styles(ph)):
                return sets[0]["slug"]
        return None

    def gate_face(ctx: dict, r: dict, *, known: bool, whole: bool, pos: int, fin: list[str], ords: dict, items: dict) -> dict:
        """A face record as the reader may be sent it: `faceFacts` only the sentences each item of which the reader may see
        (`shown.visible_face_facts`, none when the position is unknown), and when any sentence is held back the drawing text
        too (the prompt was written from every sentence, so it would give the held-back ones away)."""
        r = dict(r)
        facts = r.get("faceFacts")
        if not isinstance(facts, list):
            return r
        mine = book_tag(ctx["doc"])
        vis = shown.visible_face_facts(facts, book=mine, items=items, ords=ords, position=pos, finished=fin,
                                       whole=whole) if known else []
        r["faceFacts"] = vis
        if len(vis) != len(facts):
            for k in DRAWING_TEXT:
                r.pop(k, None)
        return r

    def earlier_faces(ctx: dict, key: str | None, slug_: str | None, *, whole: bool, pos: int, fin: list[str],
                      ords: dict, items: dict) -> list[dict]:
        """The faces of the earlier books of the series this reader may be sent (`shown.visible_earlier_faces`: a face filed in
        an earlier book shows once the character has appeared in this book, finished or not), each tagged with its book key and
        edition (`book`, `textHash`) and served from its own set. Their `from` is an anchor of that book: never compared with this
        book's anchors. Only for a known position."""
        if not slug_:
            return []
        out = []
        firsts = shown.first_appearances(ctx["doc"], ords)
        for d in art_prior(ctx):
            ph = artstore.text_hash(d)
            m = arts.manifest(ph, slug_) if artstore.HASH.fullmatch(ph) else None
            if not m:
                continue
            fkey = book_tag(d)
            for r in shown.visible_earlier_faces(m, ords=ords, firsts=firsts, position=pos, whole=whole,
                                                 book_finished=fkey in fin):
                r = gate_face(ctx, {k: v for k, v in r.items() if k not in ("url",)}, known=True, whole=whole, pos=pos, fin=fin,
                              ords=ords, items=items)
                out.append({**r, "book": fkey, "textHash": ph,
                            "url": f"/api/art/{ph}/{slug_}/{r['id']}" + (f"?i={quote(key, safe='')}" if key else "")})
        return out

    def gate_art(ctx: dict, key: str | None, out: dict, request: Request, p, finished, faces_slug: str | None = None) -> dict:
        """The art set `out` as the reader may be sent it (`shown.py`): visible pictures only, drawing text only for the
        ones whose earlier books are finished, the world note by its rule, chapter names unread past the position, and no
        count, cost or size that includes a picture held back."""
        reach, pos, whole = art_reach(ctx, key, request, p, finished)
        known = reach.known
        doc = ctx["doc"]
        ords = {a["id"]: i for i, a in enumerate(doc.get("anchors", []))}
        book_key = (doc.get("series") or {}).get("book")
        earlier = earlier_keys(ctx)
        fin = reach.finished or []
        pe = library.edition_path(ctx["hash"])
        book = parsed(pe) if pe else None
        at = at_of(reach, book, doc) if reach.known else None
        placed = gated_rows(book_rows(pe, book), book, at) if book is not None else []

        def face_items() -> dict[str, str]:
            """item id -> its anchor, for the facets and profiles of this book (what a face's sentences come from)."""
            return {f["id"]: f.get("from") for e in doc.get("entities", []) for f in e.get("facets", []) if isinstance(f.get("id"), str)}

        def gate_set(m: dict) -> list[dict]:
            keep = []
            for r in (shown.visible_art(m, ords, pos, whole) if known else m.get("pictures", [])):
                r = dict(r)
                if r.get("kind") == "face":      # a face: its sentences each by their own item, tagged with its book
                    r = {**gate_face(ctx, r, known=known, whole=whole, pos=pos, fin=fin, ords=ords, items=face_items()),
                         "book": book_tag(doc), "textHash": ctx["hash"]}
                if known and shown.unfinished_sources(r.get("inherits"), book=book_key, finished=fin, earlier=earlier,
                                            fallback=bool(earlier)):
                    for k in DRAWING_TEXT:
                        r.pop(k, None)
                for k in ("chapter", "target"):      # a plate's or comic's target is its chapter's title
                    if isinstance(r.get(k), str) and (k == "chapter" or r.get("kind") in ("plate", "comic")):
                        r[k] = field_name(r[k], placed, at)
                keep.append(r)
            return keep
        before = len(out.get("pictures", []))
        pics = gate_set(out)
        # the faces of earlier books come beside the pictures, never among them (their anchors are another book's)
        out["earlierFaces"] = earlier_faces(ctx, key, out.get("slug") or faces_slug, whole=whole, pos=pos, fin=fin, ords=ords,
                                            items=face_items()) if known else []
        w = out.get("world")
        seen = (shown.visible_world(w, ords=ords, position=pos, book=book_key, finished=fin, earlier=earlier) if known
                else w) if w else None
        out["pictures"] = pics
        # a note held back leaves a stub, so the sheet still knows there is one it must not overwrite
        out["world"] = (w if seen else {"text": "", "edited": True, "hidden": True} if w.get("edited") else None) if w else None
        # chapter screenings only for chapters reached (they are keyed by the chapter's title)
        reached_titles = {c["title"] for c in placed if shown.reached(c, at)}
        out["screened"] = {t: v for t, v in (out.get("screened") or {}).items()
                           if re.sub(r" \(\d+\)$", "", t) in reached_titles}
        for k, empty in (("looks", {}), ("lookSentences", {}), ("skipped", []), ("faceFacts", {}), ("faceNone", {})):   # planning caches: nothing the Reader reads
            if k in out:
                out[k] = empty
        styles, held = [], False
        for st in out.get("styles", []):
            sm = arts.manifest(ctx["hash"], st["slug"])
            total = len((sm or {}).get("pictures", []))
            n = (len(shown.visible_art(sm, ords, pos, whole)) if sm else 0) if known else total
            row = {k: v for k, v in st.items() if k not in ("cost", "bytes")}
            if known and not whole:      # only what shows: 0 when none does yet (the style stays offered), never a cost or size
                row["pictures"] = n
            else:
                row["pictures"] = n
                row.update({k: st[k] for k in ("cost", "bytes") if k in st})
            held = held or n != total
            styles.append(row)
        out["styles"] = styles
        if known and not whole:     # always, so the absence of a total tells nothing
            out["cost"] = round(sum(r.get("cost") or 0 for r in pics), 4)
            out.pop("size", None)
        return out

    def story_rows(il, rows: list[dict]) -> list[dict]:
        """The estimate's chapter rows a person can choose from: every chapter that can get a picture, and every story
        chapter (`is_story`) even with nothing to draw; front and back matter with no events ("Contents") is left out."""
        words = {c["n"]: c["words"] for c in il.books[-1].chapters}
        return [r for r in rows if r["events"] or r["pictures"] or is_story(r["title"], words.get(r["n"], 0))]

    @app.get("/api/art/estimate")
    @art_route
    def art_estimate(key: str, request: Request, style: str = "ink", level: str = "main", portraits: str = "main",
                     provider: str | None = None, model: str | None = None, quality: str = "standard",
                     chapters: str | None = None, portraitProvider: str | None = None, portraitModel: str | None = None,
                     entities: str | None = None, until: str | None = None, finished: str | None = None,
                     check: bool = False, pickerProvider: str | None = None, pickerModel: str | None = None,
                     p: str | None = None, build: bool = False, fidelity: bool = False, faces: str | None = None):
        """How many pictures a run would draw and what they would cost, without a model call: the screened moments
        when the set has them, else the chapters' turning points (main) or non-minor events (all). `level` main, all or
        none; `chapters` the plan numbers chosen ("1,3,4"; absent: every chapter, empty: none). Each chapter row carries
        what it would get at the level whether chosen or not (`pictures`) and how many of those are drawn (`drawn`). The
        totals (`pictures`, `plates`, `portraits`, `price`) count what a run would still draw: the chosen chapters'
        pictures not drawn yet, plus the new portraits, which the chapter choice never limits; `planned` has the same
        three counts with what is already drawn included. `entities` ("id,id"), `until` (an anchor id or the fraction of
        the book read) and `finished` ("key,key"; absent: none) estimate an entry's portraits through the book
        as the run route would check them: the portraits of those entries only, at or before the position, in this book and
        the earlier books the reader finished, without what is drawn. `portraitsMax`, `picturesMax` and `priceMax` are the
        top of the range: an entity whose looks no run has checked yet counts one portrait in `portraits` but up to
        `art.MAX_VERSIONS` here (the pipeline's `portraits_max`); all three equal the plain numbers when every counted entity
        is checked. With `check`, every price adds the drawing-fault check: one call per picture on the model that would
        make it and, for the share of pictures the bench found a major fault in (`art.FIX_RATE`), a fix and its verification
        (`art.verify_price`, else `art.VERIFY_FALLBACK`), answered as `check` {each, verify, fixRate, price, priceMax, provider, model}. The model is the one the run checks with, its choosing-calls model
        (`pickerProvider` / `pickerModel`, else the cheap tier), priced by `art.check_price`, else `art.CHECK_FALLBACK`; a
        model that cannot see pictures leaves the run unchecked, so nothing is added and there is no `check` key.
        With `fidelity`, every scene and plate also costs two fidelity checks on the strong model that sees pictures
        (`art.FIDELITY_TOKENS`) and, for the share expected to have a confirmed major fault (`art.FIDELITY_FIX_RATE`), a fix and
        its verification; answered as `fidelity` {each, verify, fixRate, price, priceMax, provider, model}.
        `faces` ("cast", "all", "none"; absent: none) adds the cast's faces (one per character, in the book it first appears in,
        drawn with the portrait image model): `faces` and `newFaces` (the ones a run would still draw, from the face facts
        already made: an entry whose facts are not made yet counts its first face) are in the answer, `newFaces` is in `pictures`
        and `price`, and `planned` holds `faces`; a chapter past the reader's position counts none (as portraits)."""
        ctx = art_index(key)
        fcast = {None: None, "none": None, "false": None, "cast": "cast", "all": "all", "true": "cast"}.get((faces or "").lower() or None, "?")
        if fcast == "?":
            raise ArtRefusal(422, "bad-config", "faces must be cast, all or none.")
        if level not in artmod.LEVELS:
            raise ArtRefusal(422, "bad-config", "level must be main, all or none.")
        # main, all or none; true and false from an older page mean all and none
        cast = {"true": "all", "false": None, "none": None, "main": "main", "all": "all"}.get(portraits.lower(), "?")
        if cast == "?":
            raise ArtRefusal(422, "bad-config", "portraits must be main, all or none.")
        chosen = None
        if chapters is not None:
            parts = [x.strip() for x in chapters.split(",") if x.strip()]
            if len(parts) > 10000 or not all(re.fullmatch(r"[0-9]{1,9}", x) for x in parts):   # ASCII only
                raise ArtRefusal(422, "bad-config", "chapters must be chapter numbers separated by commas.")
            chosen = {int(x) for x in parts}
        ecfg = None
        if entities is not None or until is not None or finished is not None:
            def listed(raw: str | None) -> list[str] | None:
                return None if raw is None else [x.strip() for x in raw.split(",") if x.strip()]
            u = None
            if until is not None:
                u = {"p": query_position(ctx, until)}
            try:
                ecfg = art_config({"style": style, "level": level, "chapters": None, "portraits": cast or False,
                                   "quality": quality, "provider": provider, "model": model, "cap": 1,
                                   "entities": listed(entities), "until": u, "finished": listed(finished)})
            except ValueError as e:
                raise ArtRefusal(422, "bad-config", str(e)) from e
            ecfg = entity_choice(ctx, ecfg)[0]
        held_p = None
        # With `until` the reader's position is known: a chapter that starts after it is unread and keeps its number
        # only (`title` null, `reached` false), never its title (the rule every place a chapter is named follows).
        # Without `until` the position is the request's (`p`, `finished`) or the held one, and unknown means every chapter is
        # unread; `build=1`, the tool choosing chapters (SPEC §7.5's one exception), gets the titles whole.
        front_p = None        # the reader's frontier, for the recount below
        if build:
            reach = None
        elif until is not None:
            front_p = query_position(ctx, until)
            reach = reach_seq(ctx, front_p)
        else:
            rc = reach_of(request, [key], p, None, ctx["doc"])      # `finished` here is the entity run's own
            held_p = front_p = rc.p
            if rc.whole:
                reach = None
            elif rc.p is None:
                reach = -1
            else:
                try:
                    reach = block_at(art_epub(ctx), ctx["doc"], rc.p)
                except ArtRefusal:
                    reach = -1
        il, image, _ = illustrator(ctx, art_style(style), quality, provider, model, text_needed=False, portraits=cast,
                                   cfg=ecfg, faces=fcast if not ecfg else None)
        if reach is not None and front_p is not None and il.until is None:
            # the reached chapter that holds the position counts only what lies at or before it (SPEC §7.5); an entity run
            # that sent no `until` is limited by the reader's frontier too
            try:
                _, at_anchor = art_position(ctx, {"p": front_p})
            except ArtRefusal:
                at_anchor = None
            ords_ = il.books[-1].ord_of
            il.until = (len(il.books) - 1, ords_[at_anchor] if at_anchor in ords_ else -1)
        if chosen and any(n not in {c["n"] for c in il.books[-1].chapters} for n in chosen):
            raise ArtRefusal(422, "bad-config", "Some of the chosen chapters are not chapters of this book.")
        il.scene_chapters = chosen     # the chapter choice limits scenes only (art.Illustrator's `scene_chapters`)
        got = il.counts(level=level)
        # an upper bound while a look index is unchecked (the pipeline's `portraits_max`, when it gives one)
        # (`portraits_max` is what `new_portraits` could grow to, so the range's extra is measured from that)
        extra_max = max(0, got.get("portraits_max", got["new_portraits"]) - got["new_portraits"])
        for bi in range(len(il.books) - 1):     # an entity run's earlier books the reader finished: their portraits too
            b = il.books[bi]
            if b.b.draw and b.epub is not None:
                g = il.counts(bi, level=None)
                for k in ("portraits", "new_portraits"):
                    got[k] += g[k]
                extra_max += max(0, g.get("portraits_max", g["new_portraits"]) - g["new_portraits"])
        if il.until is not None and reach is not None:
            # A started chapter counts only the moments at or before the position, so its counts say nothing of what follows
            # in it (SPEC §7.5): events and pictures (the plate once its chapter's last anchor is reached). The row carries
            # nothing else (no drawn, drawable, screened or chosen: they count moments past the frontier).
            bk, upto = il.books[-1], il.until[1]
            by_n = {c["n"]: c for c in bk.chapters}
            for row in got["chapters"]:
                ch = by_n.get(row["n"])
                if ch is None:
                    continue
                major = [e for e in ch["events"] if e.get("kind") != "minor"]
                seen = sum(1 for e in major if bk.ord_of.get(e["from"], 10**9) <= upto)
                moments = il._moments_of(len(il.books) - 1, [ch], upto)
                pics = sum(1 for m in moments if m.kind == "plate") if level == "main" else len(moments)
                row.update(events=seen, pictures=pics if level != "none" else 0)
        rows = story_rows(il, got["chapters"])
        # each row's "Chapter N" as the book states it (`chapters.numbering` over the whole toc, keyed by plan number n,
        # a toc position); with no toc the plan's rows are the recaps' titles in order
        pe = library.edition_path(ctx["hash"])
        bk = parsed(pe) if pe else None
        if bk is not None and bk.chapters:
            numbers = {i + 1: x for i, x in enumerate(toc_numbers(pe, bk))}
        else:
            numbers = dict(zip([c["n"] for c in got["chapters"]],
                               chaptersmod.numbering([c["title"] for c in got["chapters"]])))
        starts = {c["n"]: c["lo"] for c in il.books[-1].chapters}
        # Without `build=1` a chapter past the position is only `{n, number, reached: false, title: null}`: no count of its
        # pictures, drawn pictures or events, and the totals and the price count the reached chapters only (SPEC §7.5).
        gated = reach is not None

        def ok(c: dict) -> bool:
            return not gated or (c["n"] in starts and starts[c["n"]] <= reach)
        if gated and not ecfg:      # portraits are cast the reader has not met yet: no count either
            got["new_portraits"] = got["portraits"] = 0
            got["new_faces"] = got["faces"] = 0
            extra_max = 0
        # the totals and the price are what a run would still draw (it skips what the set holds); `planned` the full plan
        plates = sum(c["pictures"] for c in got["chapters"] if ok(c)) if gated else \
            sum(c["pictures"] - c["drawn"] for c in got["chapters"] if c["chosen"])

        number_of = lambda c: numbers.get(c["n"], {}).get("number")      # noqa: E731
        chapters_ = [({"n": c["n"], "number": number_of(c), "reached": True, "title": c["title"],
                       "events": c["events"], "pictures": c["pictures"]} if ok(c) else
                      {"n": c["n"], "number": number_of(c), "reached": False, "title": None}) if gated else
                     {"n": c["n"], "title": c["title"], "drawable": c["drawable"], "screened": c["drawable"] is not None,
                      "events": c["events"], "pictures": c["pictures"], "drawn": c["drawn"], "chosen": c["chosen"],
                      "number": number_of(c)}
                     for c in rows]
        planned_plates = plates if gated else got["plates"]
        ports = got["new_portraits"]
        faces_n, faces_planned = got.get("new_faces", 0), got.get("faces", 0)     # drawn like portraits, with the portrait model
        prov = provider or getattr(image, "provider", None) or next(iter(llm.IMAGE_PROVIDERS))
        name = model or getattr(image, "name", None) or llm.IMAGE_PROVIDERS[prov]["default"]
        # Portraits are priced with their own image model (`portraitProvider` / `portraitModel`; a model alone is one of
        # the scene provider's), else the scenes' one.
        pprov = portraitProvider if portraitProvider is not None else prov
        if pprov not in llm.IMAGE_PROVIDERS:
            raise ArtRefusal(422, "bad-provider", f"No image provider {pprov!r} for portraits.")
        pname = portraitModel if portraitModel is not None else \
            (name if pprov == prov else llm.IMAGE_PROVIDERS[pprov]["default"])
        if not llm.image_model(pprov, pname):
            raise ArtRefusal(422, "bad-model", f"Unknown image model {pname!r} for portraits.")
        # each at the level its model is drawn at: the one asked for, else the nearest it offers (`llm.nearest_quality`)
        squal, pqual = llm.nearest_quality(prov, name, quality), llm.nearest_quality(pprov, pname, quality)
        each = [llm.image_price(prov, name, squal, "landscape"), llm.image_price(pprov, pname, pqual, "portrait")]
        price = None if (plates and each[0] is None) or ((ports or faces_n) and each[1] is None) else \
            round(plates * (each[0] or 0) + (ports + faces_n) * (each[1] or 0), 4)
        high = ports + extra_max
        price_max = None if price is None or (high and each[1] is None) else round(price + extra_max * (each[1] or 0), 4)
        # a portrait version after the first is compared with the one before (two small calls) and a share are drawn once more
        versions = got.get("new_versions", 0) + sum(il.counts(bi, level=None).get("new_versions", 0)
                                                    for bi in range(len(il.books) - 1) if il.books[bi].b.draw
                                                    and il.books[bi].epub is not None)
        if versions + extra_max and price is not None:
            cheap = jobs.text_choice("cheap")
            calls = artmod.version_calls_price(*(cheap or (None, None))[:2])
            more = lambda n: n * (calls + (artmod.DRIFT_RATE * (each[1] or 0) if artmod.DRIFT_CHECK else 0))      # noqa: E731
            price = round(price + more(versions), 4)
            price_max = None if price_max is None else round(price_max + more(versions + extra_max), 4)
        check_ = None
        if check and (pickerProvider is None) != (pickerModel is None):
            raise ArtRefusal(422, "bad-picker", "Give both pickerProvider and pickerModel, or neither.")
        if check and pickerProvider is not None:
            try:
                choice = text_choice_config({"provider": pickerProvider, "model": pickerModel}, "choosing calls")
                jobs.check_text_choice(choice, "choosing calls")
            except ValueError as e:
                raise ArtRefusal(422, "bad-picker", str(e)) from e
            ref = choice
        else:
            got_ = jobs.text_choice("cheap") if check else None    # the run's picker by default (`JobManager._art`)
            ref = {"provider": got_[0], "model": got_[1]} if got_ else None
        if check and ref and llm.vision(ref["provider"], ref["model"]) is not False:
            one = artmod.check_price(ref.get("provider"), ref.get("model"))
            one = artmod.CHECK_FALLBACK if one is None else one
            verify = artmod.verify_price(ref.get("provider"), ref.get("model"))
            verify = artmod.VERIFY_FALLBACK if verify is None else verify

            def with_check(total, n_plates: int, n_ports: int):
                if total is None:
                    return None
                # a check per picture, and for the share expected to have a major fault one fix and its verification
                return round(total + (n_plates + n_ports + faces_n) * (one + artmod.FIX_RATE * verify)
                             + artmod.FIX_RATE * (n_plates * (each[0] or 0) + (n_ports + faces_n) * (each[1] or 0)), 4)
            check_ = {"each": round(one, 6), "verify": round(verify, 6), "fixRate": artmod.FIX_RATE,
                      "price": None if price is None else round(with_check(price, plates, ports) - price, 4),
                      "priceMax": None if price_max is None else round(with_check(price_max, plates, high) - price_max, 4),
                      "provider": ref["provider"], "model": ref["model"]}
            price, price_max = with_check(price, plates, ports), with_check(price_max, plates, high)
        fid_ = None
        if fidelity:
            fmodel = jobs.vision_model(None, tier="strong")
            fref = artmod.model_ref(fmodel) if fmodel is not None else None
            if fref:
                fone = artmod.check_price(fref.get("provider"), fref.get("model"), artmod.FIDELITY_TOKENS)
                fone = artmod.CHECK_FALLBACK if fone is None else fone
                fverify = artmod.verify_price(fref.get("provider"), fref.get("model"))
                fverify = artmod.VERIFY_FALLBACK if fverify is None else fverify

                def with_fidelity(total, n_plates: int):
                    if total is None:
                        return None
                    # two checks per scene or plate, and for the share expected to be fixed one fix and its verification
                    # a picture is fixed at most once, whichever check found the fault (the cap holds max of the two rates): with
                    # the drawing check on, only what the fidelity rate adds to its fixes is new
                    extra = max(0.0, artmod.FIDELITY_FIX_RATE - (artmod.FIX_RATE if check_ else 0.0))
                    return round(total + n_plates * (2 * fone + extra * fverify) + extra * n_plates * (each[0] or 0), 4)
                fid_ = {"each": round(fone, 6), "verify": round(fverify, 6), "fixRate": artmod.FIDELITY_FIX_RATE,
                        "price": None if price is None else round(with_fidelity(price, plates) - price, 4),
                        "priceMax": None if price_max is None else round(with_fidelity(price_max, plates) - price_max, 4),
                        "provider": fref["provider"], "model": fref["model"]}
                price, price_max = with_fidelity(price, plates), with_fidelity(price_max, plates)
        return {**({"check": check_} if check_ else {}), **({"fidelity": fid_} if fid_ else {}), "pictures": plates + ports + faces_n,
                "plates": plates, "portraits": ports, "faces": faces_planned, "newFaces": faces_n, "price": price, "provider": prov,
                "picturesMax": plates + high + faces_n, "portraitsMax": high, "priceMax": price_max,
                **({"entities": ecfg["entities"], "until": ecfg["until"], "finished": ecfg["finished"]} if ecfg else {}),
                "model": name, "quality": squal, "portraitProvider": pprov, "portraitModel": pname, "portraitQuality": pqual,
                "level": level, "chapters": chapters_,
                "planned": {"pictures": planned_plates + got["portraits"] + faces_planned, "plates": planned_plates,
                            "portraits": got["portraits"], **({"faces": faces_planned} if fcast else {})}}

    def served_width(w: int | None, thumb: int | None) -> int | None:
        """The width a picture route was asked for (`resize.width_of`), a width not served being 422."""
        try:
            return resize.width_of(w, thumb)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    def sized_file(p: Path, width: int | None, *, original: str | None = None, keep: bool = True, held: bool = False,
                   headers: dict | None = None) -> FileResponse:
        """A picture file as a route answers it: an original or a copy made for `?w=` is kept for good (`keep`, for URLs
        whose bytes never change), while an original standing in for a copy that could not be made is `no-cache`, since
        it is not what `?w=` names (the browser asks again once the server can resize)."""
        media = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp"}.get(p.suffix, original or "application/octet-stream")
        fell_back = bool(width) and not resize.made(p, width, arts.cache)
        cache = ("private, max-age=31536000, immutable" if keep and not fell_back
                 else "private, no-cache" if held else "no-cache")     # held: a reported position allowed it, the URL does not say so
        return FileResponse(p, media_type=media, headers={"Cache-Control": cache, "X-Content-Type-Options": "nosniff", **(headers or {})})

    @app.get("/api/art/{text_hash}/refs/{sha}")
    def art_ref_file(text_hash: str, sha: str, w: int | None = None, thumb: int | None = None):
        """One of the person's uploaded reference pictures, by content (so cached a day as it never changes); `?w=` and
        `?thumb=1` give a WebP copy as for a set's picture, kept for good, or the original with `no-cache` when no copy
        can be made."""
        width = served_width(w, thumb)
        p = arts.ref_variant(text_hash, sha, width) if width else arts.ref_path(text_hash, sha)
        if p is None:
            raise HTTPException(404, "no such picture")
        if width:
            return sized_file(p, width, original=artstore.REF_MIME.get(p.suffix[1:]))
        return FileResponse(p, media_type=artstore.REF_MIME[p.suffix[1:]],
                            headers={"Cache-Control": "max-age=86400", "X-Content-Type-Options": "nosniff"})

    def hidden_picture(text_hash: str, style: str, pid: str, request: Request, p, finished, i) -> str | None:
        """404 for a picture the reader's position (when known) does not reach. Returns where a known position came from
        ("request" or "held"), None when it is unknown."""
        if not (artstore.HASH.fullmatch(text_hash) and artstore.SLUG.fullmatch(style)):
            return None
        m = arts.manifest(text_hash, style)
        rec = next((r for r in (m or {}).get("pictures", []) if r.get("id") == pid), None)
        if rec is None:
            return None
        keys = [i] if i else keys_of_hash(text_hash)
        item = library.get(i) if i else next((it for k in keys if (it := library.get(k))), None)
        if item is None:       # no index holds this edition any more: nothing says where the reader is
            return None
        if rec.get("kind") == "face" and i and item["doc"].get("kind") == "index" \
                and artstore.text_hash(item["doc"]) != text_hash:
            return hidden_earlier_face(item, i, text_hash, rec, request, p, finished)
        ctx = {"item": item, "doc": item["doc"], "hash": text_hash}
        reach, pos, whole = art_reach(ctx, i, request, p, finished) if i else art_reach(ctx, None, request, p, finished)
        if not reach.known:
            return None
        if not shown.visible_art({"pictures": [rec]}, {a["id"]: n for n, a in enumerate(item["doc"].get("anchors", []))},
                                 pos, whole):
            raise HTTPException(404, "no such picture")
        return reach.source

    def hidden_earlier_face(item: dict, i: str, text_hash: str, rec: dict, request: Request, p, finished) -> str | None:
        """The face file route for a face filed in an EARLIER book (`text_hash`), asked for by a reader of the book whose index
        key is `i`: the face shows by `shown.face_shown` (the character has appeared in the reader's book by the position, or
        the earlier book is finished). Another book's face that is not an earlier book of this one is 404. An unknown position
        serves it, as for every picture (the id is the hash of the bytes)."""
        ctx = {"item": item, "doc": item["doc"], "hash": artstore.text_hash(item["doc"])}
        reach, pos, whole = art_reach(ctx, i, request, p, finished)
        if not reach.known:
            return None
        fdoc = next((d["doc"] for k in keys_of_hash(text_hash) if (d := library.get(k)) and d["doc"].get("kind") == "index"), None)
        fkey = book_tag(fdoc) if fdoc else None
        if fkey is None or fkey not in earlier_keys(ctx):
            raise HTTPException(404, "no such picture")
        ords = {a["id"]: n for n, a in enumerate(item["doc"].get("anchors", []))}
        if not shown.face_shown(rec, here=False, ords=ords, firsts=shown.first_appearances(item["doc"], ords), position=pos,
                                whole=whole, book_finished=fkey in (reach.finished or [])):
            raise HTTPException(404, "no such picture")
        return reach.source

    @app.get("/api/art/{text_hash}/{style}/{pid}")
    def art_file(text_hash: str, style: str, pid: str, request: Request, w: int | None = None, thumb: int | None = None,
                 p: str | None = None, finished: str | None = None, i: str | None = None):
        """A picture: the original, or with `?w=` (160, 320, 640 or 1280; `?thumb=1` is 320) a WebP copy no wider than
        that, made once under `art-cache/`. Any other width is 422. The id is the hash of the bytes, so a URL never
        changes what it serves. When the reader's position is known (`p`, `finished`, `i` the index key, else the held
        one) a picture past it is 404, as it is in the manifest (SPEC §7.5); with none it is served, since the id cannot
        be guessed."""
        width = served_width(w, thumb)
        source = hidden_picture(text_hash, style, pid, request, p, finished, i)
        keep = source != "held"      # a position the Reader reported is not in the URL, so what it allowed may not be kept
        try:
            p = arts.variant(text_hash, style, pid, width) if width else arts.path(text_hash, style, pid)
        except KeyError:
            p = None
        if p is None:
            raise HTTPException(404, "no such picture")
        return sized_file(p, width, keep=keep, held=not keep)

    @app.post("/api/library/{key}/art/run")
    async def art_run(key: str, request: Request):
        """Pictures for this index as a run on the queue (the build form's pictures stage, on an existing index)."""
        body = await json_body(request)

        @art_route
        def work():
            ctx = art_index(key)
            art_epub(ctx)
            owner = next((e for e in catalog.entries() if any(v["key"] == key for v in e["versions"])), None)
            try:
                cfg = art_config(body.get("art", body))
                if cfg["chapters"]:     # each chosen chapter must be one of this book's (plan numbers, as the estimate lists)
                    il = illustrator(ctx, cfg["style"], cfg["quality"], cfg["provider"], cfg["model"], text_needed=False,
                                     portraits=cfg["portraits"])[0]
                    chapter_choice(cfg, il.books[-1].chapters)
                cfg, also = entity_choice(ctx, cfg)     # an entry's portraits through the book, up to the reader's position
                job = jobs.submit_art(key, cfg, index_path=str(ctx["item"]["path"]),
                                      book_id=(owner or {}).get("localId") or "", text_hash=ctx["hash"],
                                      title=ctx["doc"].get("work", {}).get("title") or key, also=also)
            except MissingKey as e:
                raise ArtRefusal(409, "no-key", e.detail("start"), extra={"provider": e.provider}) from e
            except ValueError as e:
                raise ArtRefusal(422, "bad-config", str(e)) from e
            except RuntimeError as e:
                raise ArtRefusal(409, "busy", str(e)) from e
            return job_json(job)
        return await work()

    # ---- faces: one face per character per series, filed in the set of the book its facts come from (art.py, Part 1) ----
    # Kept apart from the scene routes: `art_prompt`, `art_soften` and `art_draw` hand a body with `kind: "face"` to these.

    def face_illustrator(ctx: dict, style: str, quality: str, body: dict, **kw):
        """The pipeline for a face: every earlier book of the series with its set writable (a face is filed in the book its
        facts come from, and its facts are cached in the set of the character's first book), with its EPUB when it is here,
        the portrait image model of the request."""
        return illustrator(ctx, style, quality, *art_image_choice(body, "face"), face_books=True, **kw)

    class FaceLocks:
        """Every set of the pipeline's books held in one order, one at a time per set, for the length of a face request."""
        def __init__(self, il, style: str) -> None:
            self.keys = sorted({(artstore.text_hash(b.doc), arts.resolve(artstore.text_hash(b.doc), style)[0]) for b in il.books})

        def __enter__(self):
            self.stack = contextlib.ExitStack()
            for k in self.keys:
                self.stack.enter_context(arts.lock(*k))
            return self

        def __exit__(self, *exc):
            return self.stack.__exit__(*exc)

    def face_set(il, job, style: str) -> tuple[str, str]:
        """(edition hash, set slug) of the set a face job is filed in."""
        fh = artstore.text_hash(il.books[job.bi].doc)
        return fh, arts.resolve(fh, style)[0]

    def face_drawn(il, c: dict, target: str, style: str) -> bool:
        fh = artstore.text_hash(il.books[c["bi"]].doc)
        slug_ = arts.resolve(fh, style)[0]
        return any(r.get("kind") == "face" and r.get("target") == target and r.get("from") == c["anchor"]
                   for r in (arts.manifest(fh, slug_) or {}).get("pictures", []))

    def face_job(il, ctx: dict, body: dict, fin: list[str], style: str):
        """The Job of the face a reader at `p` asks for: the earliest face of the character not yet drawn whose anchor the
        reader has reached (a first face first, a second face only once the first is drawn, since it takes it as reference);
        with no position only the first face. 422 `bad-target`, `bad-kind` (only a person or creature), `not-visible`, `no-face`
        (nothing about how the character looks is stated up to there: a generic face is never drawn), 404 `no-target`, 409
        `has-face` (every face reached is drawn: redraw it from its picture), 502 `model-failed` (the facts call failed)."""
        target = body.get("target")
        if not isinstance(target, str) or not target:
            raise ArtRefusal(422, "bad-target", "Say whose face to draw.")
        if body.get("p", body.get("anchor")) is None:
            raise ArtRefusal(422, "bad-position", "A face is drawn for where the reader is: give the position, p.")
        given, at = art_position(ctx, body)
        if at is None:
            raise ArtRefusal(422, "not-visible", "You haven't reached that yet.")
        last = len(il.books) - 1
        fset = frozenset(fin)
        try:       # checks the entry and makes the face facts (one cheap call, cached); which face is chosen below
            job = il.job("face", target, bi=last, at=at, finished=fset)
        except artmod.NotVisible as e:
            raise ArtRefusal(422, "not-visible", "You haven't reached that yet.") from e
        except artmod.TextFailed as e:
            raise ArtRefusal(502, "model-failed", str(e)[:200] or "The text model failed.") from e
        except ValueError as e:
            if "no such entry" in str(e):
                raise ArtRefusal(404, "no-target", "There is no such entry in this index.") from e
            raise ArtRefusal(422, "bad-kind", "Only a person or a creature has a face.") from e
        chain = il.face_plan(target, make=False) or []
        ords = il.books[last].ord_of
        firsts = shown.first_appearances(ctx["doc"], ords)

        def reached(c: dict) -> bool:
            """The reader may have this face (`shown.face_shown`): one filed in this book once its anchor is at or before the
            position; one filed in an earlier book once that book is finished or the character has appeared here."""
            if c["bi"] == last:
                return at is None or ords[c["anchor"]] <= ords[at]
            return book_tag(il.books[c["bi"]].doc) in fin or (at is not None and firsts.get(target, len(ords)) <= ords[at])
        reach = [c for c in chain if reached(c)]
        if not reach:
            raise ArtRefusal(422, "not-visible", "You haven't reached that yet.")
        todo = [c for c in reach if c["facts"] and not face_drawn(il, c, target, style)]
        if not todo and any(c["facts"] for c in reach):
            raise ArtRefusal(409, "has-face", "This character already has a face here. Draw it again from its picture.")
        pick = todo[0] if todo else reach[0]
        if (pick["bi"], pick["anchor"]) != (job.bi, job.anchor):
            job = il.job("face", target, bi=pick["bi"], at=pick["anchor"], finished=fset, looks="cached")
        if not job.facts:
            raise ArtRefusal(422, "no-face", NO_FACE)
        return job

    NO_FACE = "Nothing in the book says how this character looks yet, so there is no face to draw."

    def face_failed(e: Exception) -> ArtRefusal:
        """A face prompt's failure as the sheet reads it."""
        if isinstance(e, artmod.NotVisible):
            return ArtRefusal(422, "not-visible", "You haven't reached that yet.")
        if isinstance(e, artmod.TextFailed):
            return ArtRefusal(502, "model-failed", str(e)[:200] or "The text model failed.")
        if isinstance(e, artmod.Dropped):
            if str(e).startswith("skipped: no face described"):
                return ArtRefusal(422, "no-face", NO_FACE)
            return ArtRefusal(422, "dropped", str(e), e.say)
        return ArtRefusal(422, "dropped", str(e))

    def face_prompt_of(il, job):
        try:
            return il.make_prompt(job)
        except (artmod.NotVisible, artmod.TextFailed, artmod.Dropped, ValueError) as e:
            raise face_failed(e) from e

    def face_facts_json(ctx: dict, facts, body: dict, fin: list[str]) -> list[dict]:
        """A face's facts as the reader may be sent them (`shown.visible_face_facts`), at the position of the request (none
        sent: nothing is visible)."""
        doc = ctx["doc"]
        ords = {a["id"]: n for n, a in enumerate(doc.get("anchors", []))}
        p = body.get("p", body.get("anchor"))
        whole = isinstance(p, (int, float)) and not isinstance(p, bool) and p >= 1
        _, at = art_position(ctx, body)
        pos = len(ords) - 1 if whole else ords.get(at, -1) if at else -1
        items = {f["id"]: f.get("from") for e in doc.get("entities", []) for f in e.get("facets", []) if isinstance(f.get("id"), str)}
        return shown.visible_face_facts(facts, book=book_tag(doc), items=items, ords=ords, position=pos, finished=fin,
                                        whole=whole) if at else []

    def face_held(out: dict, facts, held_facts, words=DRAWING_TEXT) -> dict:
        """`out` (a reply about a face) with `faceFacts` as gated and, when any sentence is held back, the words written from
        them removed (the prompt in every part): what the manifest does."""
        out = {**out, "faceFacts": held_facts}
        if len(held_facts) != len(facts or []):
            for k in words:
                out.pop(k, None)
        return out

    def face_guard(ctx: dict, rec: dict, body: dict, note: str = "") -> None:
        """Redraw and fix of a face: no words from the caller (`bad-note`), and only for a reader at a position (`bad-position`)
        who has the face (`shown.visible_at`, its own book's anchors: its `from` at or before `p`), else 404 `no-picture`, as a hidden picture."""
        if note:
            raise ArtRefusal(422, "bad-note", "A face is made from what the book says, so it takes no note.")
        if body.get("p", body.get("anchor")) is None:
            raise ArtRefusal(422, "bad-position", "A face is drawn for where the reader is: give the position, p.")
        _, at = art_position(ctx, body)
        ords = {a["id"]: n for n, a in enumerate(ctx["doc"].get("anchors", []))}
        if at is None or not shown.visible_at(rec.get("from"), ords, ords[at]):
            raise ArtRefusal(404, "no-picture", "no such picture")

    def face_reply(ctx: dict, out: dict, rec: dict, body: dict, fin: list[str]) -> dict:
        """A redraw's or fix's answer for a face, as the manifest would send the record."""
        return face_held(out, rec.get("faceFacts"), face_facts_json(ctx, rec.get("faceFacts") or [], body, fin))

    def face_answer(ctx: dict, il, image, job, pr, style: str, quality: str, body: dict, fin: list[str]) -> dict:
        """The prompt route's answer for a face, filed where the face goes: its set (`slug`, `textHash`, `book`) and its facts
        as the reader may see them."""
        out = prompt_answer(ctx, il, image, job, pr, style, quality, body, fin)
        fh, fslug = face_set(il, job, style)
        return face_held({**out, "slug": fslug, "textHash": fh, "book": book_tag(il.books[job.bi].doc)}, job.facts,
                         face_facts_json(ctx, job.facts, body, fin), ("prompt", "body", "scene"))

    def face_prompt(ctx: dict, key: str, body: dict) -> dict:
        style = art_style(body.get("style"))
        quality = body.get("quality") or "standard"
        fin = art_finished(ctx, body)
        art_busy(ctx["hash"])
        il, image, _ = face_illustrator(ctx, style, quality, body, tier="strong", writer=art_writer(body))
        for b in il.books:
            art_busy(artstore.text_hash(b.doc))
        with FaceLocks(il, style):
            job = face_job(il, ctx, body, fin, style)
            pr = face_prompt_of(il, job)
        out = face_answer(ctx, il, image, job, pr, style, quality, body, fin)
        remember_prompt(prompt_key(key, job, fin), pr, out["slug"])
        return out

    def face_soften(ctx: dict, key: str, body: dict, refused: str, reason: str) -> dict:
        style = art_style(body.get("style"))
        quality = body.get("quality") or "standard"
        fin = art_finished(ctx, body)
        art_busy(ctx["hash"])
        il, image, _ = face_illustrator(ctx, style, quality, body, tier="strong", writer=art_writer(body))
        with FaceLocks(il, style):
            job = face_job(il, ctx, body, fin, style)      # the face the refused prompt was for: nothing was drawn since
            if not server_written(il, ctx["hash"], style, prompt_key(key, job, fin), refused):
                raise ArtRefusal(422, "bad-prompt", "Only the face's own prompt can be rewritten.")
            try:
                pr = il.soften(job, refused, reason, finished=set(fin))
            except (artmod.NotVisible, artmod.TextFailed, artmod.Dropped, ValueError) as e:
                raise face_failed(e) from e
            remember_soft(prompt_key(key, job, fin), pr)
        return face_answer(ctx, il, image, job, pr, style, quality, body, fin)

    def face_draw(ctx: dict, key: str, body: dict, given: str) -> dict:
        """Draw a face into the set of the book it is filed in, one journal entry. The words are the server's own, never the
        client's: the cached prompt of the face job (written on a miss), or with `softened: true` its latest rewrite
        (`face_soften`). A `prompt` that is sent must be that text (else 422 `bad-prompt`); it is otherwise ignored. A face takes
        no reference pictures of the person's, and a redraw keeps its facts."""
        if body.get("refs"):
            raise ArtRefusal(422, "bad-refs", "A face takes no reference pictures.")
        style = art_style(body.get("style"))
        art_busy(ctx["hash"])
        fin = art_finished(ctx, body)
        soft = body.get("softened", False)
        if not isinstance(soft, bool):
            raise ArtRefusal(422, "bad-config", "softened must be true or false.")
        check = body.get("check", False)
        if not isinstance(check, bool):
            raise ArtRefusal(422, "bad-config", "check must be true or false.")
        checker = art_picker(body) if check else None
        il, image, _ = face_illustrator(ctx, style, body.get("quality") or "standard", body, tier="strong", writer=art_writer(body),
                                        checker=checker, check=check and checker is not None)
        if image is None:
            raise ArtRefusal(409, "no-image-key", "Add a Gemini or OpenAI key in Settings to draw pictures.")
        for b in il.books:
            art_busy(artstore.text_hash(b.doc))
        with FaceLocks(il, style):
            job = face_job(il, ctx, body, fin, style)
            k = prompt_key(key, job, fin)
            fh, fslug = face_set(il, job, style)
            if soft:
                softs = recall_softs(k)
                if not softs:
                    raise ArtRefusal(422, "bad-prompt", "There is no rewritten prompt for this face to draw.")
                pr = softs[-1]
            else:
                pr, made_in = recall_prompt(k, with_slug=True)
                if pr is None:
                    pr = face_prompt_of(il, job)
            if given and not written_as(il, ctx["hash"], style, pr, given):
                raise ArtRefusal(422, "bad-prompt", "A face is drawn from what the book says about the character, so its "
                                                    "words can't be changed.")
            text_ = " ".join(pr.text.split()) if not given else " ".join(given.split())
            pr = copy.copy(pr)
            pr.shape = job.shape or artmod.SHAPE_OF["face"]
            pr.references = picked_references(il, job, pr, frozenset(fin))   # a second face's first face, from this set
            pr.inherits = []           # a face carries nothing of an earlier book beyond its facts, whatever a reference is
            rec = draw_given(il, job, pr, text_)
            entry = journal_art(key, [], {"op": "add", "textHash": fh, "style": fslug, "added": [rec["id"]]},
                                "drew a picture (face)")
        pj = {**rec, "url": f"/api/art/{fh}/{fslug}/{rec['id']}", "book": book_tag(il.books[job.bi].doc), "textHash": fh}
        return {**face_reply(ctx, pj, rec, body, fin), "slug": fslug, "undo": entry["id"]}

    @app.post("/api/library/{key}/art/prompt")
    async def art_prompt(key: str, request: Request):
        """Write the prompt for one picture (one writer call, nothing drawn). The answer has the prompt whole and in its parts
        (`body`, the `style` sentence, `noText`) with the sentence of every style (`styles`, by slug), so the sheet changes
        style, shape, quality, provider or model without asking again; plus anchor, references, price, slug, inherits."""
        body = await json_body(request)

        @art_route
        def work():
            ctx = art_index(key)
            if body.get("kind") == "face":
                return face_prompt(ctx, key, body)
            style = art_style(body.get("style"))
            art_busy(ctx["hash"])
            quality = body.get("quality") or "standard"
            fin = art_finished(ctx, body)
            slug_ = arts.resolve(ctx["hash"], style)[0]
            first = portraits_first(body)
            with arts.lock(ctx["hash"], slug_):
                il, image, slug_ = illustrator(ctx, style, quality, *art_image_choice(body, body.get("kind")),
                                               tier="strong", writer=art_writer(body),
                                               portrait_choice=art_image_choice(body, "portrait"))
                given, at = art_position(ctx, body)
                args = (il, body.get("kind"), body.get("target"), given, at, body.get("shape"), fin)
                job, pr = prompt_for(il, args, first)
            out = prompt_answer(ctx, il, image, job, pr, style, quality, body, fin)
            remember_prompt(prompt_key(key, job, fin, first), pr, slug_)
            return out
        return await work()

    def prompt_answer(ctx: dict, il, image, job, pr, style: str, quality: str, body: dict, fin) -> dict:
        """The prompt route's answer for one written Prompt (the soften route answers the same shape)."""
        slug_, stored = arts.resolve(ctx["hash"], style)
        body_, sentence, no_text = prompt_parts(il, pr, stored)
        # The price of the chosen provider and quality, also before its key is added.
        ip, im = art_image_choice(body, job.kind)
        prov = ip or getattr(image, "provider", None) or next(iter(llm.IMAGE_PROVIDERS))
        name = im or getattr(image, "name", None) or llm.IMAGE_PROVIDERS[prov]["default"]
        # `model` stays the image model (the sheet's Model choice, the portrait one for a portrait, place or thing when
        # sent); `writer` names the text model that wrote the prompt: the request's choice, else the strong tier
        chosen = text_choice_config(body.get("writer")) if body.get("writer") is not None else None
        wp, wn = (chosen["provider"], chosen["model"]) if chosen else (jobs.text_choice("strong") or (None, None))
        if isinstance(getattr(pr, "written_by", None), dict):     # the model that did write it, when it has a name
            wp, wn = pr.written_by.get("provider"), pr.written_by.get("model")
        out = {"prompt": pr.text, "body": body_, "writer": {"provider": wp, "model": wn}, "style": sentence, "noText": no_text,
               "styles": style_sentences(il, ctx["hash"]), "scene": pr.scene, "anchor": pr.anchor, "shape": pr.shape,
               "kind": job.kind, "target": job.target, "references": ref_json(il, pr.references, slug_),
               "figures": figures_json(il, pr, slug_), "provider": prov, "model": name, "quality": llm.nearest_quality(prov, name, quality),
               "price": llm.image_price(prov, name, llm.nearest_quality(prov, name, quality), pr.shape), "slug": slug_,
               "inherits": list(pr.inherits), "partial": pr.partial, "finished": fin,
               # a comic page's event ids in panel order (the Reader captions them from its own view); null otherwise
               "panels": list(pr.panels) if getattr(pr, "panels", None) is not None else None}
        # the recurring figures whose portrait is drawn first, [{entity, anchor}] (empty: none), and what drawing them costs at
        # the portrait image model and its writer (null: price unknown); `price` stays the picture's own
        owed = [{"entity": p["entity"], "anchor": p["anchor"]} for p in getattr(pr, "pending", None) or []]
        out["portraitsFirst"] = owed
        out["portraitsPrice"] = il.portraits_price(owed) if owed else 0.0
        return out

    @app.post("/api/library/{key}/art/soften")
    async def art_soften(key: str, request: Request):
        """Rewrite a prompt the image model refused so the same moment can be drawn (one writer call, strong tier, nothing
        drawn): the prompt route's body plus `text` (what was refused) and `reason` (the provider's words). Gated like the
        prompt route and answered in its shape. Never cached as the job's prompt. When the refused text was the server's own
        at the job's anchor (`server_written`), the reply is remembered beside it (`remember_soft`), so a draw of it counts as
        server text and an entity picture keeps its first-look anchor; a refused text the person wrote is rewritten from the
        material at the reader's position (`at_position`), answers that anchor, and is not remembered, so its draw is filed
        there too."""
        body = await json_body(request)

        @art_route
        def work():
            ctx = art_index(key)
            style = art_style(body.get("style"))
            refused = " ".join(str(body.get("text") or "").split())
            reason = " ".join(str(body.get("reason") or "").split())
            if not refused or len(refused) > 4000:
                raise ArtRefusal(422, "bad-prompt", "Give the refused prompt, at most 4,000 characters.")
            if len(reason) > 300:
                raise ArtRefusal(422, "bad-reason", "Keep the reason to 300 characters.")
            if body.get("kind") == "face":
                return face_soften(ctx, key, body, refused, reason)
            art_busy(ctx["hash"])
            quality = body.get("quality") or "standard"
            fin = art_finished(ctx, body)
            slug_ = arts.resolve(ctx["hash"], style)[0]
            first = portraits_first(body)
            with arts.lock(ctx["hash"], slug_):
                il, image, slug_ = illustrator(ctx, style, quality, *art_image_choice(body, body.get("kind")),
                                               tier="strong", writer=art_writer(body),
                                               portrait_choice=art_image_choice(body, "portrait"))
                given, at = art_position(ctx, body)
                job = art_job(il, body.get("kind"), body.get("target"), given, at, body.get("shape"), fin)
                if not hasattr(il, "soften"):
                    raise ArtRefusal(501, "unavailable", "This server can't rewrite a refused prompt yet.")
                # An entity's picture shows from its first look only for text the server wrote from there; a refused text
                # it did not write (the person's edit) may use anything read up to the position, so the rewrite is written
                # from the material at the position and answers that anchor.
                k = prompt_key(key, job, fin, first)
                if job.kind == "comic":
                    # a page's anchor moves with the position: its text is filed where the server wrote it, or at the position
                    placed = comic_place(il, ctx["hash"], style, k, job, refused, at)
                    own = placed is None or isinstance(placed, tuple)
                    if isinstance(placed, tuple):      # its own page's material, remembered under that page's key
                        k = placed[1]
                    elif placed == "position" and later_than(il, job, at):
                        job.anchor = at                # the person's text: rewritten from everything up to the position
                else:
                    own = server_written(il, ctx["hash"], style, k, refused)
                    if not own:
                        at_position(il, job, at)
                try:
                    pr = il.soften(job, refused, reason, finished=set(fin), **({} if first else {"portraits_first": False}))
                except artmod.NotVisible as e:
                    raise ArtRefusal(422, "not-visible", "You haven't reached that yet.") from e
                except artmod.TextFailed as e:
                    raise ArtRefusal(502, "model-failed", str(e)[:200] or "The text model failed.") from e
                except artmod.Dropped as e:
                    raise ArtRefusal(422, "dropped", str(e), e.say) from e
                except ValueError as e:
                    raise ArtRefusal(422, "dropped", str(e)) from e
                if own:
                    remember_soft(k, pr)
            return prompt_answer(ctx, il, image, job, pr, style, quality, body, fin)
        return await work()

    @app.post("/api/library/{key}/art/draw")
    async def art_draw(key: str, request: Request):
        """Draw one picture with the given prompt (the person may have edited it) and file it: the new record, undone like an edit."""
        body = await json_body(request)

        @art_route
        def work():
            ctx = art_index(key)
            style = art_style(body.get("style"))
            text_ = " ".join(str(body.get("prompt") or "").split())
            if body.get("kind") == "face":      # the words are the server's: a prompt is optional and only checked
                if len(text_) > 4000:
                    raise ArtRefusal(422, "bad-prompt", "Give the prompt to draw, at most 4,000 characters.")
                return face_draw(ctx, key, body, text_)
            if not text_ or len(text_) > 4000:
                raise ArtRefusal(422, "bad-prompt", "Give the prompt to draw, at most 4,000 characters.")
            items = refs_request(ctx, body.get("refs"))     # the person's own pictures, checked before any call
            art_busy(ctx["hash"])
            fin = art_finished(ctx, body)
            check = body.get("check", False)
            if not isinstance(check, bool):
                raise ArtRefusal(422, "bad-config", "check must be true or false.")
            # with `check`, the picture is looked at for drawing faults by a model that sees pictures (`picker`, else the
            # first configured one) and fixed once; none that can: drawn unchecked, as the pipeline does. That model makes
            # the check only: every other choosing call stays with the usual picker.
            checker = art_picker(body) if check else None
            fidelity = body.get("fidelity", False)     # the picture is also checked against its moment, twice (a strong model)
            if not isinstance(fidelity, bool):
                raise ArtRefusal(422, "bad-config", "fidelity must be true or false.")
            fid_model = jobs.vision_model(None, tier="strong") if fidelity else None
            slug_ = arts.resolve(ctx["hash"], style)[0]
            first = portraits_first(body)
            with arts.lock(ctx["hash"], slug_):
                il, image, slug_ = illustrator(ctx, style, body.get("quality") or "standard",
                                               *art_image_choice(body, body.get("kind")), tier="strong",
                                               writer=art_writer(body),   # a cache miss writes as the sheet does
                                               checker=checker, check=check and checker is not None,
                                               fidelity=fid_model is not None, fidelity_checker=fid_model,
                                               portrait_choice=art_image_choice(body, "portrait"))
                if image is None:
                    raise ArtRefusal(409, "no-image-key", "Add a Gemini or OpenAI key in Settings to draw pictures.")
                known = known_descriptions(ctx) if items else {}
                describer = ref_describer(image, items, known)     # 409 before any call when none can describe them
                given, at = art_position(ctx, body)
                args = (il, body.get("kind"), body.get("target"), given, at, body.get("shape"), fin)
                job = art_job(*args)
                # The prompt route's Prompt, whatever style it was asked in, for its anchor, sources and references (the
                # person's text is drawn); a miss writes it once.
                pr, made_in = recall_prompt(prompt_key(key, job, fin, first), with_slug=True)
                missed = pr is None
                placed = None
                if job.kind == "comic" and missed:
                    # a page the server wrote at another frontier is found (or refused) before anything is written
                    placed = comic_place(il, ctx["hash"], style, prompt_key(key, job, fin, first), job, text_, at)
                    if isinstance(placed, tuple):
                        pr, made_in, missed = placed[0], "", False   # its references are taken again at its anchor
                if missed:
                    job, pr = prompt_for(il, args, first)
                    remember_prompt(prompt_key(key, job, fin, first), copy.copy(pr), slug_)
                    made_in = slug_
                k = prompt_key(key, job, fin, first)
                written = server_match(il, ctx["hash"], style, k, text_, fresh=copy.copy(pr))
                own = written is not None
                if job.kind == "comic" and not isinstance(placed, tuple):
                    placed = comic_place(il, ctx["hash"], style, k, job, text_, at, fresh=copy.copy(pr))
                    if isinstance(placed, tuple):       # the page the sheet kept while the reader moved on
                        pr, made_in = placed[0], ""     # its references are taken again at its anchor
                        written = placed[0]
                    elif placed == "position":
                        # the person's own text, or a page written for another set of finished books: shown from where it
                        # was drawn, and its words hidden until every earlier book is finished, on a cache hit too, since
                        # it may carry what the cached prompt's `inherits` does not
                        if later_than(il, job, at):
                            job.anchor = pr.anchor = at
                        pr.inherits = sorted(set(pr.inherits) | set(earlier_keys(ctx)))
                pr = restyled(il, job, pr, slug_, made_in)
                # clothes are recorded only for the server's own text, as that text (or its soften reply) names them
                dress_as(pr, placed[0] if isinstance(placed, tuple) else written)
                if missed and text_ != " ".join(pr.text.split()):
                    # The text drawn is not the prompt just written for this reader, so it may come from one written for a
                    # reader with more books finished: it is hidden until every earlier book is (`partial` is this request's).
                    pr.inherits = sorted(set(pr.inherits) | set(earlier_keys(ctx)))
                # An entity's picture shows from its first look only when the text drawn is the server's own, written from
                # the material there (the prompt, in any style, or a soften reply of it); any other text (the person's
                # edit) may use whatever the reader has read, so it is filed at the reader's position.
                if not own and at_position(il, job, at):
                    pr.anchor = job.anchor
                old_rec = replaced_record(ctx, il, job, slug_, at, fin, body.get("replaces"))
                refs_ = user_refs(ctx, image, items, known, describer)
                if not first:
                    pr.pending = []
                try:
                    rec = draw_given(il, job, pr, text_, refs_, first)
                except ArtRefusal:
                    # the scene was refused after its portraits were drawn: they stay, and are one step to undo
                    if il.first_drawn:
                        journal_art(key, [], {"op": "add", "textHash": ctx["hash"], "style": slug_,
                                              "added": [r["id"] for r in il.first_drawn]},
                                    f"drew {len(il.first_drawn)} portraits before a scene")
                    raise
                first_drawn = list(il.first_drawn)       # the portraits drawn before the scene, one step with it
                added = [rec["id"], *(r["id"] for r in first_drawn)]
                if old_rec is None:
                    entry = journal_art(key, [], {"op": "add", "textHash": ctx["hash"], "style": slug_, "added": added},
                                        f"drew a picture ({rec['kind']})" + (f" and {len(first_drawn)} portraits first"
                                                                              if first_drawn else ""))
                else:
                    entry = take_place_of(key, ctx["hash"], slug_, old_rec, rec, also=[r["id"] for r in first_drawn])
                    rec = {**rec, "replaces": old_rec["id"]}
            out = {**picture_json(ctx, slug_, rec), "slug": slug_, "undo": entry["id"]}
            if first_drawn:
                out["portraitsDrawn"] = [picture_json(ctx, slug_, r) for r in first_drawn]
            return out
        return await work()

    def replaced_record(ctx: dict, il, job, slug_: str, at: str | None, fin, pid) -> dict | None:
        """The picture a draw from the sheet takes the place of (`replaces`), or None: one of the same set, kind and target,
        that the reader can see by the same gate as the target (its anchor at or before the position, and nothing from an
        earlier book the reader has not finished). Checked before anything is drawn."""
        if pid is None:
            return None
        if not isinstance(pid, str) or not pid:
            raise ArtRefusal(422, "bad-replaces", "replaces must be a picture id.")
        rec = next((r for r in (arts.manifest(ctx["hash"], slug_) or {}).get("pictures", []) if r.get("id") == pid), None)
        if rec is None:
            raise ArtRefusal(422, "bad-replaces", "That picture is not in this style's pictures.")
        seen = art_read(ctx, rec)       # a picture of another version of this index counts as what it maps to here
        if seen.get("kind") != job.kind or seen.get("target") != job.target:
            raise ArtRefusal(422, "bad-replaces", "That picture is of something else.")
        ords = il.books[job.bi].ord_of
        unfinished = set(earlier_keys(ctx)) - set(fin) if fin is not None else set()
        if (seen.get("from") not in ords or (at is not None and ords[seen["from"]] > ords[at])
                or unfinished & set(seen.get("inherits") or [])):
            raise ArtRefusal(422, "not-visible", "You haven't reached that picture yet.")
        return rec

    def take_place_of(key: str, h: str, slug_: str, old_rec: dict, new: dict, what: str = "drew a picture again",
                      carry: dict | None = None, also: list[str] = ()) -> dict:
        """File `new` (already in the set) in the place of `old_rec`: the new record `replaces` it and the old leaves the set
        with its file, both kept in one journal entry (op `redraw`) whose undo puts the old one back. Under the set's lock."""
        pid = old_rec["id"]
        old = arts.path(h, slug_, pid)
        entry = journal_art(key, [old] if old and old.name != new["file"] else [],
                            {"op": "redraw", "textHash": h, "style": slug_, "removed": [old_rec], "added": [new["id"], *also]},
                            f"{what} ({old_rec['kind']})")
        try:
            man = arts.manifest(h, slug_)
            for r in man["pictures"]:
                if r["id"] == new["id"]:
                    r["replaces"] = pid
                    r.update(carry or {})
                    if "inherits" not in old_rec and "inherits" not in new:
                        r.pop("inherits", None)
            man["pictures"] = [r for r in man["pictures"] if r["id"] != pid or r["id"] == new["id"]]
            man["cost"] = round(sum(r.get("cost") or 0 for r in man["pictures"]), 6)
            arts.save(h, slug_, man)
            if old is not None and new["file"] != old.name:
                old.unlink(missing_ok=True)
        except Exception:
            identity.discard(entry["id"])
            raise
        return entry

    def art_record(ctx: dict, pid: str) -> tuple[str, dict]:
        hit = arts.find(ctx["hash"], pid)
        if hit is None:
            raise ArtRefusal(404, "no-picture", "no such picture")
        return hit

    # ---- the person's own reference pictures (`refs`): uploads kept by content per edition (`ArtStore.put_ref`)

    GONE_REF = "That reference picture is no longer here. Add it again."
    # what one of the person's pictures is for: the whole picture, the subject of a portrait, place or thing, or one figure
    APPLIES_TO = frozenset({"scene", "subject", *artmod.LABELS})

    def refs_request(ctx: dict, raw, absent_ok: bool = True) -> list[dict]:
        """The `refs` of a draw, redraw or `PUT .../refs`, checked before any call: at most 4, distinct shas, each one the
        edition's `refs/` holds, a note of at most 120 characters after collapsing whitespace, and `appliesTo` "scene" (also
        for a missing or null one), "subject" or one figure label A to F (the pipeline decides whether it fits the picture).
        [{sha, ext, note, appliesTo}];
        422 `bad-refs` with a sentence. None (no `refs`) is none, unless `absent_ok` is off (redraw's `"refs": null`, PUT).
        Each one checked is renewed (`ArtStore.touch_ref`), so it is never pruned while it is being drawn with."""
        def bad(why: str):
            return ArtRefusal(422, "bad-refs", why)
        if raw is None and absent_ok:
            return []
        if not isinstance(raw, list):
            raise bad("refs must be a list of reference pictures.")
        if len(raw) > artstore.MAX_USER_REFS:
            raise bad(f"Send at most {artstore.MAX_USER_REFS} reference pictures.")
        out, seen = [], set()
        for r in raw:
            sha = r.get("sha") if isinstance(r, dict) else None
            if not isinstance(sha, str) or not artstore.SHA.fullmatch(sha):
                raise bad("Each reference picture needs the sha its upload answered.")
            note = r.get("note")
            if note is not None and not isinstance(note, str):
                raise bad("A reference picture's note must be text.")
            note = " ".join((note or "").split())
            if len(note) > artstore.REF_NOTE_CHARS:
                raise bad(f"Keep each note to {artstore.REF_NOTE_CHARS} characters.")
            applies = r.get("appliesTo")
            if applies is None:
                applies = "scene"
            if not isinstance(applies, str) or applies not in APPLIES_TO:
                raise bad('A reference picture applies to "scene", "subject" or one figure label, A to F.')
            if sha in seen:
                raise bad("Each reference picture can be sent once.")
            seen.add(sha)
            p = arts.touch_ref(ctx["hash"], sha)
            if p is None:
                raise bad(GONE_REF)
            out.append({"sha": sha, "ext": p.suffix[1:], "note": note, "appliesTo": applies})
        return out

    def refs_record(items: list[dict]) -> list[dict]:
        """Checked refs as a record keeps them: `appliesTo` only when it is not "scene", so older records read the same."""
        return [{k: v for k, v in r.items() if k != "appliesTo"}
                | ({"appliesTo": r["appliesTo"]} if r.get("appliesTo", "scene") != "scene" else {}) for r in items]

    def stored_refs(ctx: dict, rec: dict) -> list[dict]:
        """A record's `userRefs` as stored, each still in `refs/` (one that is gone is left out, as a reference that is), with
        `appliesTo` as stored, a missing or unknown one read as "scene"."""
        out = []
        for r in rec.get("userRefs") or []:
            p = arts.touch_ref(ctx["hash"], r["sha"]) if isinstance(r, dict) and isinstance(r.get("sha"), str) else None
            if p is not None:
                out.append({"sha": r["sha"], "ext": p.suffix[1:],
                            "note": " ".join(str(r.get("note") or "").split())[:artstore.REF_NOTE_CHARS],
                            "appliesTo": (r["appliesTo"] if isinstance(r.get("appliesTo"), str)
                                          and r["appliesTo"] in APPLIES_TO else "scene"),
                            **({"description": r["description"]} if isinstance(r.get("description"), str) else {})})
        return out

    def known_descriptions(ctx: dict, *recs: dict) -> dict[tuple[str, str], str]:
        """(sha, note) -> a description already made of that picture for that note, from the given records first, then any
        record of the edition's sets: a picture is described once, and a redraw makes no new call."""
        out: dict[tuple[str, str], str] = {}
        pool = [r for r in recs if r]
        for st in arts.styles(ctx["hash"]):
            pool += (arts.manifest(ctx["hash"], st["slug"]) or {}).get("pictures", [])
        for rec in pool:
            for r in rec.get("userRefs") or [] if isinstance(rec, dict) else []:
                if isinstance(r, dict) and isinstance(r.get("description"), str) and isinstance(r.get("sha"), str):
                    out.setdefault((r["sha"], " ".join(str(r.get("note") or "").split())), r["description"])
        return out

    def takes_references(image) -> bool:
        """Whether the image backend takes pictures as input (`image_takes`)."""
        return True if image is None else image_takes(image.provider, image.name)

    def ref_describer(image, items: list[dict], known: dict):
        """The vision model that describes the person's pictures for an image model that takes none (the one Describe
        uses), or None when nothing needs describing. 409 `no-vision-model` when some do and no model can see pictures."""
        if not items or takes_references(image) or all((r["sha"], r["note"]) in known for r in items):
            return None
        model = jobs.describe_model()
        if model is None:
            raise ArtRefusal(409, "no-vision-model", "This image model can't take pictures, and no model that can see "
                                                     "pictures is set up to describe them. Draw without them, or add a "
                                                     "Claude, OpenAI or Gemini key in Settings.")
        return model

    def user_refs(ctx: dict, image, items: list[dict], known: dict, describer=None) -> list:
        """The pipeline's `art.UserRef`s for the checked `items`: the bytes from `refs/`, and for an image model that takes
        no pictures each one's description (a known one reused, else one `describe_reference` call on `describer`)."""
        takes = takes_references(image)
        out = []
        for r in items:
            got = arts.ref_bytes(ctx["hash"], r["sha"])
            if got is None:
                raise ArtRefusal(422, "bad-refs", GONE_REF)
            data, mime, _ = got
            desc = None
            if not takes:
                desc = known.get((r["sha"], r["note"]))
                if desc is None:
                    try:
                        desc = artmod.describe_reference(describer, data, mime, r["note"])
                    except ValueError as e:
                        raise ArtRefusal(502, "model-failed", "A reference picture could not be described. Try again, or "
                                                              "draw without it.") from e
            out.append(artmod.UserRef(data=data, mime=mime, sha=r["sha"], note=r["note"], description=desc,
                                      applies=r.get("appliesTo") or "scene"))
        return out

    @app.post("/api/library/{key}/art/refs")
    async def art_ref_upload(key: str, file: UploadFile = File(...)):
        """Keep one of the person's own reference pictures for a drawing (multipart `file`), checked by its bytes only (as a
        style's reference picture): {sha, ext, width, height, bytes, url}. Kept by content in the edition's `refs/`; one no
        picture lists goes after a day. Pictures are not the index, so this works on community and example indexes too."""
        try:
            ctx = art_index(key)
            if library.edition_path(ctx["hash"]) is None:
                raise ArtRefusal(404, "no-edition", "The book file for this index is not here, so pictures can't be made for it.")
            data = await stylesmod.read_upload(file)
            got = await asyncio.get_running_loop().run_in_executor(None, arts.put_ref, ctx["hash"], data)
        except ArtRefusal as e:
            return art_error(e.status, e.code, e.detail)
        except stylesmod.StyleError as e:
            return art_error(e.status, e.code, e.detail)
        return {k: got[k] for k in ("sha", "ext", "width", "height", "bytes")} | {
            "url": f"/api/art/{ctx['hash']}/refs/{got['sha']}"}

    @app.put("/api/library/{key}/art/{pid}/refs")
    async def art_refs_put(key: str, pid: str, request: Request):
        """Change the person's reference pictures of a drawn picture without drawing (remove one, change a note): only what
        a redraw reuses, never the picture. One journal entry (`op: "refs"`), undone like an edit."""
        body = await json_body(request)

        @art_route
        def work():
            ctx = art_index(key)
            slug_, rec = art_record(ctx, pid)
            art_busy(ctx["hash"])
            if "refs" not in body:
                raise ArtRefusal(422, "bad-refs", "Send the reference pictures to keep as refs.")
            items = refs_request(ctx, body.get("refs"), absent_ok=False)
            fin = art_finished(ctx, body)
            with arts.lock(ctx["hash"], slug_):
                slug_, rec = art_record(ctx, pid)       # read again under the lock
                if body.get("p", body.get("anchor")) is not None or body.get("finished") is not None:
                    il, _, _ = illustrator(ctx, slug_, text_needed=False)
                    art_gate(ctx, il, rec, body, fin)
                known = known_descriptions(ctx, rec)
                new = [{**r, **({"description": known[(r["sha"], r["note"])]} if (r["sha"], r["note"]) in known else {})}
                       for r in refs_record(items)]
                before = rec.get("userRefs")
                # `was` keeps the old list under a `userRefs` key, so the uploads it names stay while the undo can bring them back
                entry = journal_art(key, [], {"op": "refs", "textHash": ctx["hash"], "style": slug_, "id": pid,
                                              "was": {"userRefs": before} if before else {}, "userRefs": new},
                                    "changed a picture's reference pictures")
                try:
                    man = arts.manifest(ctx["hash"], slug_)
                    for r in man["pictures"]:
                        if r.get("id") == pid:
                            if new:
                                r["userRefs"] = new
                            else:
                                r.pop("userRefs", None)
                            rec = r
                    arts.save(ctx["hash"], slug_, man)
                except Exception:
                    identity.discard(entry["id"])
                    raise
            return {**picture_json(ctx, slug_, rec), "slug": slug_, "undo": entry["id"]}
        return await work()

    @app.delete("/api/library/{key}/art/{pid}")
    def art_delete(key: str, pid: str):
        """Remove a picture; undone like an edit (`POST /api/library/{key}/undo/{id}`)."""
        try:
            ctx = art_index(key)
            slug_, rec = art_record(ctx, pid)
            art_busy(ctx["hash"])
            with arts.lock(ctx["hash"], slug_):
                f = arts.path(ctx["hash"], slug_, pid)
                entry = journal_art(key, [f] if f else [], {"op": "delete", "textHash": ctx["hash"], "style": slug_,
                                                            "removed": [rec]}, f"removed a picture ({rec['kind']})")
                try:
                    arts.remove(ctx["hash"], slug_, pid)
                except Exception:
                    identity.discard(entry["id"])
                    raise
        except ArtRefusal as e:
            return art_error(e.status, e.code, e.detail)
        return {"removed": pid, "undo": entry["id"]}

    def redraw_references(il, rec: dict, pid: str) -> list[tuple[int, dict]]:
        """The references a record was drawn with, found again: a plain id in this set (any book of the run), a `{set, id}`
        likeness in that other style's set of the same book's edition (read through it by `Illustrator.reference_bytes`).
        One that is gone, or malformed, is left out."""
        out = []
        for ref in rec.get("references") or []:
            if isinstance(ref, str):
                if ref != pid:
                    out += [(j, r) for j in range(len(il.books)) for r in il.man[j]["pictures"] if r["id"] == ref][:1]
            elif isinstance(ref, dict) and isinstance(ref.get("set"), str) and isinstance(ref.get("id"), str):
                for j in range(len(il.books)):
                    hit = next((r for slug, _, lm in il.like[j] if slug == ref["set"]
                                for r in lm.get("pictures", []) if r.get("id") == ref["id"]), None)
                    if hit is not None:
                        out.append((j, {**hit, "set": ref["set"]}))
                        break
        return out

    @app.post("/api/library/{key}/art/{pid}/redraw")
    async def art_redraw(key: str, pid: str, request: Request):
        """Draw a picture again, with the person's note put first in its prompt; the new record `replaces` the old,
        which leaves the set and is kept for undo. A stored reference drawn after the picture's moment (its `from`) is never
        sent again, whatever the kind (`Illustrator.reference_reached`), with or without `p`; one left out is drawn without,
        as a reference that is gone. An optional `p` is the reader's position (as the prompt route's), still checked."""
        body = await json_body(request) if int(request.headers.get("content-length") or 0) else {}
        note = " ".join(str(body.get("note") or "").split())

        @art_route
        def work():
            if len(note) > 300:
                raise ArtRefusal(422, "bad-note", "Keep the note to 300 characters.")
            ctx = art_index(key)
            slug_, rec = art_record(ctx, pid)
            # the person's pictures: the record's own as stored, unless `refs` replaces them (`[]` drops them all)
            given_refs = refs_request(ctx, body["refs"], absent_ok=False) if "refs" in body else None
            art_busy(ctx["hash"])
            if rec.get("kind") == "face":
                face_guard(ctx, rec, body, note)
            with arts.lock(ctx["hash"], slug_):
                slug_, rec = art_record(ctx, pid)       # read again under the lock: a `PUT .../refs` that came first stands
                prov = rec.get("provider") if rec.get("provider") in llm.IMAGE_PROVIDERS else None
                mod = rec.get("model") if prov and llm.image_model(prov, rec.get("model") or "") else None
                qual = rec.get("quality") if rec.get("quality") in QUALITIES else "standard"
                il, image, slug_ = illustrator(ctx, slug_, qual, prov, mod)
                if image is None:
                    raise ArtRefusal(409, "no-image-key", "Add a Gemini or OpenAI key in Settings to draw pictures.")
                # a picture of another version of this index is drawn again for what it maps to here (target and moment);
                # the stored record is what the journal keeps
                stale_panels(ctx, rec)
                stored_rec, rec = rec, art_read(ctx, rec)
                if rec.get("kind") not in artmod.SHAPE_OF or rec.get("from") not in il.books[-1].ord_of or rec.get("target") is None:
                    raise ArtRefusal(409, "stale", "This picture no longer fits the index, so it can't be drawn again.")
                panels = [x for x in rec.get("panels") or [] if isinstance(x, str)] if rec["kind"] == "comic" else []
                job = artmod.Job(rec["kind"], rec["target"], len(il.books) - 1, rec["from"], shape=rec.get("shape") or "",
                                 panels=panels,
                                 facts=[dict(f) for f in rec.get("faceFacts") or [] if isinstance(f, dict)] if rec["kind"] == "face" else [])
                if body.get("p", body.get("anchor")) is not None:
                    art_position(ctx, body)         # checked as before (422 `bad-position`); the rule below needs no position
                # every kind sends again only references drawn at or before its moment, with or without `p`
                refs = [(j, r) for j, r in redraw_references(il, rec, pid) if il.reference_reached(job, j, r)]
                figures = None      # older records and non-scenes: no labels, drawn as before
                if rec.get("kind") in artmod.SCENE_KINDS and isinstance(rec.get("figures"), list):
                    figures = [{"label": f["label"], "entity": f["entity"], **worn_json(f)} for f in rec["figures"]
                               if isinstance(f, dict) and isinstance(f.get("label"), str) and isinstance(f.get("entity"), str)]
                # a portrait drawn with the older half-length frame is drawn again with the mid-chest one
                text_ = (note.rstrip(".") + ". " if note else "") + artmod.with_label_note(
                    artmod.reframed(rec["kind"], rec["prompt"], il.style_sentence()), rec["kind"])
                # The text is the old prompt's, so is the earlier-book content it carries: `inherits` (and `partial`) go
                # with it, or the Reader would show a prompt it had hidden until those books are finished. A record from
                # before `inherits` existed gets none on the new one either, so the Reader keeps treating it as unknown.
                pr = artmod.Prompt(text=text_, scene=text_, anchor=rec["from"], shape=rec.get("shape") or job.shape,
                                   references=refs, sources=[rec["from"]] if rec.get("stored") else list(rec.get("sources") or [rec["from"]]),
                                   inherits=[k for k in rec.get("inherits") or [] if isinstance(k, str)],
                                   partial=bool(rec.get("partial")),
                                   notes=[(rec["target"], rec["appearance"])] if rec.get("appearance") else [],
                                   version=rec.get("notes"), body=text_, figures=figures,
                                   written_by=dict(rec["writer"]) if isinstance(rec.get("writer"), dict) else None,
                                   panels=panels if rec["kind"] == "comic" else None,
                                   **({"no_text": artmod.COMIC_NO_TEXT} if rec["kind"] == "comic" else {}))
                items = given_refs if given_refs is not None else stored_refs(ctx, rec)
                known = known_descriptions(ctx, rec) if items else {}
                refs_ = user_refs(ctx, image, items, known, ref_describer(image, items, known))
                new = draw_given(il, job, pr, text_, refs_)
                if "inherits" not in rec:
                    new.pop("inherits", None)
                entry = take_place_of(key, ctx["hash"], slug_, stored_rec, new)
            out = {**picture_json(ctx, slug_, {**new, "replaces": pid}), "slug": slug_, "undo": entry["id"]}
            return face_reply(ctx, out, new, body, art_finished(ctx, body)) if new.get("kind") == "face" else out
        return await work()

    def art_gate(ctx: dict, il, rec: dict, body: dict, fin: list[str] | None) -> None:
        """A picture asked about by the reader must be one they can see: its anchor at or before `p` (when given) and
        nothing from an earlier book they have not finished (`inherits`, the gate the Reader applies)."""
        ords = il.books[-1].ord_of
        rec = art_read(ctx, rec)        # a picture of another version of this index is gated by what it maps to here
        if rec.get("kind") not in artmod.SHAPE_OF or rec.get("from") not in ords:
            raise ArtRefusal(409, "stale", "This picture no longer fits the index.")
        if body.get("p", body.get("anchor")) is not None:
            _, at = art_position(ctx, body)
            if at is None or ords[rec["from"]] > ords[at]:
                raise ArtRefusal(422, "not-visible", "You haven't reached that picture yet.")
            if rec.get("stored") and rec.get("kind") in artmap.ENTITY_KINDS:     # the mapped entry must be revealed too
                ent = next((e for e in ctx["doc"].get("entities", []) if e["id"] == rec.get("target")), None)
                if ent is None or ords.get(ent.get("from"), len(ords)) > ords[at]:
                    raise ArtRefusal(422, "not-visible", "You haven't reached that picture yet.")
        # A record with no `inherits` list (drawn before it existed) in a later series book waits for every earlier book,
        # as the Reader's `unfinishedSources` has it.
        inh = rec.get("inherits")
        need = {k for k in inh if isinstance(k, str)} if isinstance(inh, list) else set(earlier_keys(ctx))
        unfinished = set(earlier_keys(ctx)) - set(fin) if fin is not None else set()
        if unfinished & need:
            raise ArtRefusal(422, "not-visible", "You haven't reached that picture yet.")

    SEVERITIES = ("major", "minor")
    FAULT_KINDS = ("drawing", "text", "style")

    def fault_json(f: dict) -> dict:
        """A fault as the routes answer it: {what, where, severity, kind}, a missing or unknown severity read as major and
        a missing or unknown kind as drawing (an older pipeline's list, a person's own line)."""
        sev, kind = f.get("severity"), f.get("kind")
        return {"what": f.get("what", ""), "where": f.get("where", ""), "severity": sev if sev in SEVERITIES else "major",
                "kind": kind if kind in FAULT_KINDS else "drawing"}

    @app.post("/api/library/{key}/art/{pid}/check")
    async def art_check(key: str, pid: str, request: Request):
        """Look at one picture for drawing faults (an extra hand, a melted face, a sword through a hand...): one call on a
        text model that can see pictures (`picker` when the body sends one, else the strong tier, `art_checker`), with the
        picture's stored prompt as context. Answers {faults: [{what, where, severity, kind}], cost, model: {provider, model}};
        nothing is written."""
        body = await json_body(request) if int(request.headers.get("content-length") or 0) else {}

        @art_route
        def work():
            ctx = art_index(key)
            slug_, rec = art_record(ctx, pid)
            art_busy(ctx["hash"])
            fin = art_finished(ctx, body)
            checker = art_checker(body)
            if checker is None:
                raise ArtRefusal(409, "no-vision", "None of the models set up here can see pictures. Add a Claude, OpenAI "
                                                   "or Gemini key in Settings to check them.")
            il, _, slug_ = illustrator(ctx, slug_, text_needed=False, picker=checker)
            art_gate(ctx, il, rec, body, fin)
            got = il.check_picture(rec, bi=len(il.books) - 1)
            if not got.checked:
                if il.no_vision:
                    raise ArtRefusal(409, "no-vision", f"The model can't see pictures: {il.no_vision}"[:300])
                if got.why == "the picture file is missing":
                    raise ArtRefusal(409, "stale", "The picture file is missing.")
                raise ArtRefusal(502, "model-failed", (got.why or "The check failed.")[:200])
            return {"faults": [fault_json(f) for f in got.faults], "cost": round(got.cost, 6),
                    "model": artmod.model_ref(checker)}
        return await work()

    def fix_request(body: dict, need: bool = True) -> tuple[list[dict], str]:
        """The faults and note of a fix request, checked: 0 to 8 faults, each {what: 1 to 200 characters, where: 0 to
        120, severity: major or minor (missing: major), kind: drawing, text or style (missing: drawing, and then not
        passed on)}, a note of at most 300, and (with `need`) at least one fault or a
        note. Raises 422 `bad-fix`."""
        raw = body.get("faults", [])
        note = body.get("note") or ""
        if not isinstance(raw, list) or len(raw) > artmod.MAX_FIX_FAULTS or not isinstance(note, str):
            raise ArtRefusal(422, "bad-fix", "List at most 8 things to fix.")
        faults = []
        for f in raw:
            what = f.get("what") if isinstance(f, dict) else None
            where = f.get("where", "") if isinstance(f, dict) else None
            if not isinstance(what, str) or not isinstance(where if where is not None else "", str):
                raise ArtRefusal(422, "bad-fix", "Each thing to fix needs what is wrong.")
            sev = f.get("severity", "major")
            if sev is None:
                sev = "major"
            if sev not in SEVERITIES:
                raise ArtRefusal(422, "bad-fix", "A fault's severity is major or minor.")
            kind = f.get("kind")
            if kind is not None and kind not in FAULT_KINDS:
                raise ArtRefusal(422, "bad-fix", "A fault's kind is drawing, text or style.")
            what, where = " ".join(what.split()), " ".join((where or "").split())
            if not 1 <= len(what) <= artmod.FAULT_CHARS or len(where) > artmod.WHERE_CHARS:
                raise ArtRefusal(422, "bad-fix", "Say what is wrong in at most 200 characters, and where in at most 120.")
            faults.append({"what": what, "where": where, "severity": sev, **({"kind": kind} if kind else {})})
        note = " ".join(note.split())
        if len(note) > artmod.FIX_NOTE_CHARS:
            raise ArtRefusal(422, "bad-fix", "Keep the note to 300 characters.")
        if need and not faults and not note:
            raise ArtRefusal(422, "bad-fix", "Say what to fix.")
        return faults, note

    def verified_json(verdict, of: int) -> dict:
        """A fix verdict (`art.Verdict`) as `fixes[-1].verified` holds it: counts of the faults put right and partly put
        right, out of `of`, each fault's result and the new faults the fix added."""
        results = [r for r in getattr(verdict, "results", None) or [] if isinstance(r, dict)]
        return {"fixed": sum(r.get("fixed") == "yes" for r in results),
                "partly": sum(r.get("fixed") == "partly" for r in results), "of": of,
                "results": results, "new": [fault_json(f) for f in getattr(verdict, "new", None) or [] if isinstance(f, dict)]}

    UNCHANGED = "The model sent the picture back unchanged, so your picture is kept."

    @app.post("/api/library/{key}/art/{pid}/fix")
    async def art_fix(key: str, pid: str, request: Request):
        """Fix the drawing faults of a picture: one edit by the image model that drew it (its provider, model, quality and
        shape), the picture itself the only reference, everything but the listed faults kept; then one call on the checker
        (`art_checker`, as the check route's) comparing the two pictures, the note judged as the last item. A hand fix the
        person paid for is never thrown away unseen (`keep_doubtful=True`): only an edit that came back byte-identical is
        422 `unchanged` with its `verified` and `fixCost`, and nothing is filed. A changed picture the checker says fixed
        nothing is filed all the same, its `verified` carrying `doubtful: true`. The new record takes the old one's place
        as a redraw does (one journal entry, undone like an edit; the stored prompt is unchanged) and the reply carries
        `verified` (null when the verdict failed or no model can see pictures) and `beforeUrl`, the replaced picture while
        the entry is live (`/before`), so Before/After and Keep the original (the undo) work for a doubtful fix too."""
        body = await json_body(request)

        @art_route
        def work():
            faults, note = fix_request(body)
            c0 = art_index(key)
            r0 = art_record(c0, pid)[1]
            if r0.get("kind") == "face":
                face_guard(c0, r0, body, note)
            return file_fix(key, pid, body,
                            lambda il, rec, checker: il.fix(rec, faults, note, bi=len(il.books) - 1,
                                                            verify=checker is not None, checker=checker,
                                                            keep_doubtful=True),
                            "fixed a picture")
        return await work()

    def file_fix(key: str, pid: str, body: dict, edit, what: str) -> dict:
        """What the fix and the panel-fix routes share: the gates, the record's own image model, one `edit(il, rec,
        checker)` that returns the new record (or raises `FixUnchanged`, `ImageRefused`, `ValueError`), then the new record
        takes the old one's place (one journal entry, `what`) and the reply carries `verified` and `beforeUrl`. A 422
        `unchanged` serves the pipeline's own verdict as it built it (its results, never a count made from the request)."""
        ctx = art_index(key)
        slug_, rec = art_record(ctx, pid)
        art_busy(ctx["hash"])
        fin = art_finished(ctx, body)
        checker = art_checker(body)
        with arts.lock(ctx["hash"], slug_):
            slug_, rec = art_record(ctx, pid)       # read again under the lock
            prov = rec.get("provider") if rec.get("provider") in llm.IMAGE_PROVIDERS else None
            mod = rec.get("model") if prov and llm.image_model(prov, rec.get("model") or "") else None
            qual = rec.get("quality") if rec.get("quality") in QUALITIES else "standard"
            il, image, slug_ = illustrator(ctx, slug_, qual, prov, mod, text_needed=False)
            if image is None:
                which = llm.PROVIDERS[prov]["label"] if prov else "Gemini or OpenAI"
                raise ArtRefusal(409, "no-image-key", f"Add a {which} key in Settings to fix this picture.")
            art_gate(ctx, il, rec, body, fin)
            try:
                new = edit(il, rec, checker)
            except images.ImageRefused as e:
                raise ArtRefusal(422, "refused", f"refused: {e.reason[:160]}") from e
            except ValueError as e:
                if "missing" in str(e):
                    raise ArtRefusal(409, "stale", "The picture file is missing.") from e
                raise ArtRefusal(422, "bad-fix", str(e)) from e
            except artmod.FixUnchanged as e:
                v = getattr(e, "verdict", None)
                raise ArtRefusal(422, "unchanged", UNCHANGED, extra={
                    "verified": verified_json(v, len(getattr(v, "results", None) or [])) if v is not None else None,
                    "fixCost": round(getattr(e, "cost", 0) or 0, 6)}) from e
            if "inherits" not in rec:
                new.pop("inherits", None)
            kept = arts.path(ctx["hash"], slug_, pid)
            before = kept is not None and kept.name != new["file"]
            # the fix sends none of the person's pictures (an edit keeps the picture's own look), but they stay with it
            # for a redraw
            carry = {"userRefs": rec["userRefs"]} if rec.get("userRefs") and not new.get("userRefs") else None
            new = {**new, **(carry or {})}
            entry = take_place_of(key, ctx["hash"], slug_, rec, new, what, carry)
        last = (new.get("fixes") or [{}])[-1]
        verified = last.get("verified")
        out = {**picture_json(ctx, slug_, {**new, "replaces": pid}), "slug": slug_, "undo": entry["id"],
               "fixCost": last.get("cost") or 0,
               "verified": ({**verified, "new": [fault_json(f) for f in verified.get("new") or []]}
                            if isinstance(verified, dict) else None),
               "beforeUrl": f"/api/library/{key}/art/{new['id']}/before" if before else None}
        return face_reply(ctx, out, new, body, fin) if new.get("kind") == "face" else out

    @app.post("/api/library/{key}/art/{pid}/panel")
    async def art_panel(key: str, pid: str, request: Request):
        """Fix one panel of a comic page: `{k, text?, note?, faults?, p?, finished?}`. One edit of the whole page by the
        image model that drew it, then only panel k's box is pasted into the original (`Illustrator.fix_panel`); filed and
        answered as the fix route does (`verified`, `doubtful` in it, `beforeUrl`, `fixCost`, `undo`, 422 `unchanged` only
        for a panel that came back as it was, and `refused`), the
        journal entry saying "fixed panel k of a comic". 422 `not-comic`, `bad-panel`, `bad-fix`."""
        body = await json_body(request)

        @art_route
        def work():
            ctx = art_index(key)
            _, rec = art_record(ctx, pid)
            if rec.get("kind") != "comic":
                raise ArtRefusal(422, "not-comic", "Only a comic page has panels.")
            stale_panels(ctx, rec)
            k = body.get("k")
            n = len([x for x in rec.get("panels") or [] if isinstance(x, str)])
            if not isinstance(k, int) or isinstance(k, bool) or not 1 <= k <= n:
                raise ArtRefusal(422, "bad-panel", "Choose one of the page's panels.")
            text_ = body.get("text") or ""
            if not isinstance(text_, str):
                raise ArtRefusal(422, "bad-fix", "The panel's text must be text.")
            text_ = " ".join(text_.split())
            if len(text_) > artmod.PANEL_TEXT_CHARS:
                raise ArtRefusal(422, "bad-fix", f"Keep the panel's text to {artmod.PANEL_TEXT_CHARS} characters.")
            faults, note = fix_request(body, need=False)
            if not faults and not note and not text_:
                raise ArtRefusal(422, "bad-fix", "Say what to fix.")
            return file_fix(key, pid, body,
                            lambda il, r, checker: il.fix_panel(r, k, text_, note, faults, bi=len(il.books) - 1,
                                                                verify=checker is not None, checker=checker,
                                                                keep_doubtful=True),
                            f"fixed panel {k} of a comic")
        return await work()

    # ---- the book's picture style: the style new pictures of this book start from (one per edition, a setting) ---------

    def live_style(slug_: str | None) -> dict | None:
        """The picker's row of a style that is still offered (built-in or saved in `StyleStore`), else None."""
        if not isinstance(slug_, str):
            return None
        return next((st for st in style_store.all() if st["slug"] == slug_), None)

    def book_style_json(h: str) -> dict:
        """{style, name, text, builtin} of the edition's saved picture style; all null when none is saved or the saved slug
        is no longer a live style (the file is left as it is, so a style made again under that name comes back)."""
        got = arts.book_style(h)
        st = live_style((got or {}).get("style"))
        if st is None:
            return {"style": None, "name": None, "text": None, "builtin": None}
        return {"style": st["slug"], "name": st["name"], "text": st["text"], "builtin": st["builtin"]}

    @app.get("/api/library/{key}/art/style")
    @art_route
    def book_style_get(key: str):
        """The book's picture style: what new pictures of it start from. Not the index, so community and example indexes
        have one too."""
        return book_style_json(art_index(key)["hash"])

    @app.put("/api/library/{key}/art/style")
    async def book_style_put(key: str, request: Request):
        """Set ({style: slug}) or clear ({style: null}) the book's picture style. A slug that is not a live style is 422
        `bad-style`. A setting, not content: no journal entry, and it never changes a picture or an art set."""
        body = await json_body(request)

        @art_route
        def work():
            ctx = art_index(key)
            if "style" not in body:
                raise ArtRefusal(422, "bad-style", "Say which style, or null to clear it.")
            raw = body.get("style")
            if raw is not None and live_style(raw) is None:
                raise ArtRefusal(422, "bad-style", "That is not one of the styles.")
            arts.set_book_style(ctx["hash"], raw)
            return book_style_json(ctx["hash"])
        return await work()

    # ---- style previews: one scene of the book in every style, per image provider (web/previews.py) -------------------
    # The scene comes from the opening, or from anything reached at the reader's position `p` (the Reader sends it); a
    # stored scene past the position asked with is never shown, nor its pictures served.

    def with_held(request: Request, key: str, ctx: dict, p, finished):
        """`p` and `finished` of a request that sent neither, from the position the Reader last reported (SPEC §7.5): the
        previews offer a book's opening only when no position is known at all."""
        if p is not None or finished is not None:
            return p, finished
        rc = reach_of(request, [key], None, None, ctx["doc"])
        if rc.p is None and not rc.whole:
            return p, finished
        return ("1" if rc.whole else str(rc.p)), (",".join(rc.finished or []) or None)

    def preview_upto(ctx: dict, p, finished) -> tuple[str | None, int | None]:
        """(anchor, reach) of the reader's position (`p`: a word fraction or an anchor id, finished mode, as the art
        routes): the anchor, None without `p` (or before the first anchor), and the block the reader is in (`reach_seq`,
        None without `p`), so a chapter that starts after it is unread. `finished` ("key,key" or a list) is checked as the
        art routes check it; the previews never use an earlier book, so it changes nothing else."""
        if isinstance(finished, str):
            finished = [k for k in finished.split(",") if k.strip()]
        art_finished(ctx, {"finished": finished})
        if p is None:
            return None, None
        if isinstance(p, str):
            p = query_position(ctx, p)
        _, at = art_position(ctx, {"p": p})
        return at, reach_seq(ctx, p)

    def preview_il(ctx: dict, need: bool = True):
        """An Illustrator over the index for the previews (no model, writes nothing); None without the EPUB unless `need`."""
        try:
            book = art_epub(ctx)
        except ArtRefusal:
            if need:
                raise
            return None
        return previewsmod.illustrator(ctx["doc"], book, art_prior(ctx), None, preview_seed(ctx["hash"]))

    def preview_moments(ctx: dict, need: bool = True, upto: str | None = None, keep: frozenset[str] = frozenset(),
                        reach: int | None = None):
        """(Illustrator, moments) of an index, no model call: the opening's, plus everything reached at anchor `upto`
        (`keep`: `previews.keeps`), never a moment of a chapter that starts after block `reach`; (None, []) without the
        EPUB unless `need`."""
        il = preview_il(ctx, need)
        return (None, []) if il is None else (il, previewsmod.moments(il, is_story, upto, keep, reach))

    def preview_seed(h: str) -> dict | None:
        sets = arts.styles(h)
        return arts.manifest(h, sets[0]["slug"]) if sets else None

    def doc_reached(doc: dict, anchor, upto: str | None) -> bool:
        """Whether anchor `anchor` of the index is at or before `upto` by ordinal (False when either is unknown)."""
        order = {a.get("id"): n for n, a in enumerate(doc.get("anchors") or [])}
        return anchor in order and upto in order and order[anchor] <= order[upto]

    def preview_shown(ctx: dict, il, scene, upto: str | None, reach: int | None = None) -> bool:
        """Whether a stored scene may be shown to a reader at `upto` (None: no position): an opening scene (one drawn from
        the opening, `opening` absent on older records, all of which were) still in the opening as the book reads now, or
        any scene whose anchor is reached at `upto`. With `reach` (the block the reader is in) an opening scene of a
        chapter that starts after it is not shown: its chapter is unread. Without the EPUB an opening scene as drawn,
        unless a position was sent (then nothing can be placed, so nothing is shown)."""
        if not isinstance(scene, dict):
            return False
        if upto is not None and doc_reached(ctx["doc"], scene.get("anchor"), upto):
            return True
        if scene.get("opening", True) is False:
            return False
        if il is None:
            return reach is None
        return previewsmod.in_opening(il, scene, is_story) and \
            previewsmod.chapter_reached(il, scene.get("kind"), scene.get("target"), scene.get("anchor"), reach)

    def preview_scene_json(scene: dict | None) -> dict | None:
        if not isinstance(scene, dict):
            return None
        return {k: scene.get(k) for k in ("kind", "target", "chapter", "storyChapter", "summary", "writer", "chosen",
                                          "created")}

    def preview_estimate_json(plan: dict) -> dict:
        return {"pictures": plan["pictures"], "price": plan["price"], "styles": plan["styles"],
                "providers": [{"provider": r["provider"], "label": llm.PROVIDERS.get(r["provider"], {}).get("label", r["provider"]),
                               "model": r["model"], "quality": r["quality"], "price": r["price"],
                               "pictures": len(r["styles"])} for r in plan["providers"]]}

    def preview_target(ctx: dict, raw, upto: str | None = None, reach: int | None = None) -> tuple[dict, dict | None, bool]:
        """(the moment a previews job would draw, the stored data, whether the scene is new): 422 `no-moments` when there are
        none, `not-visible` for a moment of the book past the position (asked for, or the stored scene when none is asked
        for), `bad-scene` for a target that is no moment at all."""
        cur = preview_store.get(ctx["hash"])
        stored = (cur or {}).get("scene")
        il, moments = preview_moments(ctx, upto=upto, keep=previewsmod.keeps(raw, stored), reach=reach)
        if not moments:
            raise ArtRefusal(422, "no-moments", "The first chapters of this book have no moments to draw.")
        m = previewsmod.choose(moments, raw, stored)
        whole = il.scene_moments(-1, None, story=is_story) or []
        later = {(getattr(x, "kind", None), getattr(x, "target", None)) for x in whole}
        if m is None:
            if any(t == raw for _, t in later):
                raise ArtRefusal(422, "not-visible", "You haven't reached that scene yet.")
            raise ArtRefusal(422, "bad-scene", "Choose one of the scenes offered.")
        if raw is None and isinstance(stored, dict) and not preview_shown(ctx, il, stored, upto, reach) and \
                (stored.get("kind"), stored.get("target")) in later:
            # never replace a scene the person chose further on from where it can't be seen: say so instead
            raise ArtRefusal(422, "not-visible", "These previews show a later scene. Choose a scene, or open the book "
                                                 "in the Reader to see it.")
        return m, cur, not previewsmod.same_scene(stored, m)

    @app.get("/api/library/{key}/previews")
    @art_route
    def previews_get(key: str, request: Request, p: str | None = None, finished: str | None = None):
        """The book's own style previews: the scene (never its prompt), one URL per provider and style with whether it is
        stale, the moments a person may choose instead (the opening's, and with `p` everything reached there), whether a
        previews job is under way, and the book's picture style. A stored scene not shown at this position answers
        `scene: null`, `providers: {}` and `hidden: true`, never its chapter or summary."""
        ctx = art_index(key)
        h = ctx["hash"]
        p, finished = with_held(request, key, ctx, p, finished)
        try:
            upto, reach = preview_upto(ctx, p, finished)
        except ArtRefusal as e:
            if e.code != "no-edition":
                raise
            # the book file is gone, so the position can't be placed: a request that sent one reaches nothing (a stored
            # scene is hidden, its file 404s); with no position, the opening only
            upto, reach = None, (None if p is None else -1)
        data = preview_store.get(h) or {}
        scene = data.get("scene")
        il, moments = preview_moments(ctx, need=False, upto=upto, keep=previewsmod.keeps(None, scene), reach=reach)
        hidden = isinstance(scene, dict) and not preview_shown(ctx, il, scene, upto, reach)
        if hidden:
            scene = None
        words = jobs.preview_styles()
        providers = {}
        pq = f"&p={quote(p, safe='')}" if p is not None and scene else ""
        if scene:
            for prov, per in (data.get("items") or {}).items():
                if prov not in llm.IMAGE_PROVIDERS or not isinstance(per, dict):
                    continue
                row = {}
                for slug_, it in per.items():
                    if slug_ not in words or not isinstance(it, dict) or preview_store.path(h, prov, slug_) is None:
                        continue
                    ref = artmod.style_reference(slug_) if slug_ not in artmod.STYLES else None
                    row[slug_] = {"url": f"/api/previews/{h}/{prov}/{slug_}?v={int(it.get('created') or 0)}{pq}",
                                  "model": it.get("model"), "quality": it.get("quality"),
                                  "stale": previewsmod.stale(it, words[slug_], ref.sha if ref else None)}
                if row:
                    providers[prov] = row
        return {"scene": preview_scene_json(scene), "providers": providers, "hidden": hidden,
                "moments": [previewsmod.public_moment(m) for m in moments], "drawing": jobs.previewing(h),
                "bookStyle": book_style_json(h)}

    @app.get("/api/previews/{text_hash}/{provider}/{slug}")
    def preview_file(text_hash: str, provider: str, slug: str, request: Request, p: str | None = None,
                     v: str | None = None, w: int | None = None, thumb: int | None = None):
        """A preview's file, only when listed and only when the previews GET would show its scene (`preview_shown`): an
        opening scene still in the opening as the book reads now, or a scene reached at `p`, checked against each index of
        that edition (any one that shows it will do). 404 otherwise, as for a file not listed. `?w=` and `?thumb=1` give
        a WebP copy (after the same gate), kept for good only while `v` is the listed preview's `created` (the URL the
        previews GET hands out); the original stays `no-cache`."""
        width = served_width(w, thumb)
        f = preview_store.path(text_hash, provider, slug)
        if f is None:
            raise HTTPException(404, "no such preview")
        scene = (preview_store.get(text_hash) or {}).get("scene")
        ok = False
        if isinstance(scene, dict):
            for it in library.scan().values():
                if it["doc"].get("kind") != "index" or artstore.text_hash(it["doc"]) != text_hash:
                    continue
                ctx = {"item": it, "doc": it["doc"], "hash": text_hash}
                pi = with_held(request, it["key"], ctx, p, None)[0]       # else the position the Reader reported
                try:
                    upto, reach = preview_upto(ctx, pi, None)
                except ArtRefusal:
                    upto, reach = None, (None if pi is None else -1)    # a position this index can't place reaches nothing
                try:
                    il = preview_il(ctx, need=False)
                except Exception:           # noqa: BLE001 - an index that can't be read never opens the gate
                    continue
                if preview_shown(ctx, il, scene, upto, reach):
                    ok = True
                    break
        if not ok:
            raise HTTPException(404, "no such preview")
        if width:
            item = (((preview_store.get(text_hash) or {}).get("items") or {}).get(provider) or {}).get(slug) or {}
            current = v is not None and v == str(int(item.get("created") or 0))
            out = resize.replace_copy(f, arts.cache / "previews" / text_hash, f"{provider}-{slug}", width)
            return sized_file(out, width, keep=current)
        return FileResponse(f, media_type=previewsmod.MIME.get(f.suffix[1:], "application/octet-stream"),
                            headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"})

    def preview_list(raw: str | None) -> list[str] | None:
        return None if raw is None else [x for x in raw.split(",") if x.strip()]

    @app.get("/api/library/{key}/previews/estimate")
    @art_route
    def previews_estimate(key: str, request: Request, scene: str | None = None, redraw: bool = False, styles: str | None = None,
                          providers: str | None = None, p: str | None = None, finished: str | None = None):
        """What drawing the previews would cost, no model call: every style (or `styles`, "slug,slug") for each image
        provider with a key (or `providers`), at its default model's cheapest level, square; with the same scene, only the
        styles not drawn yet or stale (all with `redraw`). `price` null when a picture to draw has no known price. `p` and
        `finished` as the previews GET: a scene is chosen among what is reached there."""
        ctx = art_index(key)
        try:
            cfg = previews_config({"styles": preview_list(styles), "providers": preview_list(providers),
                                   "scene": scene or None, "redraw": redraw})
        except ValueError as e:
            raise ArtRefusal(422, "bad-config", str(e)) from e
        p, finished = with_held(request, key, ctx, p, finished)
        upto, reach = preview_upto(ctx, p, finished)
        _, _, fresh = preview_target(ctx, cfg["scene"], upto, reach)
        return preview_estimate_json(jobs.preview_plan(ctx["hash"], cfg["styles"], cfg["providers"], fresh=fresh,
                                                       redraw=cfg["redraw"]))

    @app.post("/api/library/{key}/previews")
    async def previews_post(key: str, request: Request):
        """Queue the book's style previews ({scene?: a moment's target, redraw?: bool, styles?, providers?, p?, finished?});
        answers the job. With `p` the scene may be any moment reached there."""
        body = await json_body(request)

        @art_route
        def work():
            ctx = art_index(key)
            try:
                cfg = previews_config({k: v for k, v in body.items() if k not in ("upto", "reach", "p", "finished")})
            except ValueError as e:
                raise ArtRefusal(422, "bad-config", str(e)) from e
            upto, reach = preview_upto(ctx, body.get("p"), body.get("finished"))
            if not any(jobs.keys(p) for p in (cfg["providers"] or llm.IMAGE_PROVIDERS)):
                raise ArtRefusal(409, "no-image-key", "Add a Gemini or OpenAI key in Settings to draw style previews.")
            m, _, fresh = preview_target(ctx, cfg["scene"], upto, reach)
            if fresh and jobs.text_choice("cheap") is None:
                raise ArtRefusal(409, "no-text-model", "Style previews need a cloud model to write the scene. Add a key in Settings.")
            if jobs.previewing(ctx["hash"]):
                raise ArtRefusal(409, "busy", "Style previews are already being drawn for this book.")
            plan = jobs.preview_plan(ctx["hash"], cfg["styles"], cfg["providers"], fresh=fresh, redraw=cfg["redraw"])
            if plan["price"] is not None and plan["price"] > previewsmod.CAP:
                raise ArtRefusal(422, "bad-config", f"That would cost more than ${previewsmod.CAP:.2f}.")
            owner = next((e for e in catalog.entries() if any(v["key"] == key for v in e["versions"])), None)
            title = ctx["doc"].get("work", {}).get("title") or key
            try:
                job = jobs.submit_previews(key, {**cfg, "scene": m["target"] if cfg["scene"] else None, "upto": upto,
                                                 "reach": reach},
                                           index_path=str(ctx["item"]["path"]), book_id=(owner or {}).get("localId") or "",
                                           title=title, text_hash=ctx["hash"], catalog_key=(owner or {}).get("key"))
            except ValueError as e:
                raise ArtRefusal(422, "bad-config", str(e)) from e
            except RuntimeError as e:
                raise ArtRefusal(409, "busy", str(e)) from e
            return job_json(job)
        return await work()

    @app.delete("/api/library/{key}/previews")
    @art_route
    def previews_delete(key: str):
        ctx = art_index(key)
        if jobs.previewing(ctx["hash"]):
            raise ArtRefusal(409, "busy", "Style previews are being drawn for this book. Stop that run first.")
        shutil.rmtree(arts.cache / "previews" / ctx["hash"], ignore_errors=True)   # their resized copies, derived data
        return {"removed": preview_store.remove(ctx["hash"])}

    def after_build(job) -> str | None:
        """A finished build asked for style previews (`stylePreviews` in its config): queue them when the edition has
        none yet and an image provider has a key. The line goes into the build's log."""
        if job.config.get("stylePreviews") is not True:
            return None
        key = art_key_for(job)
        item = library.get(key) if key else None
        if item is None or item["doc"].get("kind") != "index":
            return None
        h = artstore.text_hash(item["doc"])
        if not artstore.HASH.fullmatch(h) or preview_store.get(h) or jobs.previewing(h):
            return None
        if not any(jobs.keys(p) for p in llm.IMAGE_PROVIDERS):
            return "style previews: not drawn (add a Gemini or OpenAI key in Settings to draw them)"
        plan = jobs.preview_plan(h, None, None, fresh=True)
        if plan["price"] is not None and plan["price"] > previewsmod.CAP:
            return f"style previews: not drawn (they would cost more than ${previewsmod.CAP:.2f})"
        title = item["doc"].get("work", {}).get("title") or job.book_title
        jobs.submit_previews(key, {}, index_path=str(item["path"]), book_id=job.book_id, title=title, text_hash=h,
                             catalog_key=job.config.get("catalog_key"))
        cost = "price unknown" if plan["price"] is None else f"about ${plan['price']:.2f}"
        return f"style previews: queued, {plan['pictures']} pictures, {cost}"
    jobs.after_build = after_build

    @app.get("/api/library/{key}/art/removed")
    def art_removed(key: str, request: Request, p: str | None = None, finished: str | None = None):
        """The pictures taken out (op `delete`) that can still be put back with `POST .../undo/{entry}`: the live journal
        entries of this book's group no later change touches, newest first, at most 20, each as
        {entry, at, what, kind, target, chapter, style, url}. Gated like the picture itself (`gate_art`: the position `p` and
        `finished`, else the one the Reader reported; nothing past it is listed, an unread chapter is named by its number
        only). `url` serves the kept file (`.../art/removed/{entry}/file`)."""
        try:
            ctx = art_index(key)
            p, finished = with_held(request, key, ctx, p, finished)
            return {"removed": removed_items(ctx, key, request, p, finished)}
        except ArtRefusal as e:
            return art_error(e.status, e.code, e.detail)

    def removed_items(ctx: dict, key: str, request: Request, p, finished, only: str | None = None) -> list[dict]:
        found = []
        for e, snap in identity.removed_pictures(key, ctx["hash"], limit=None):
            if only is not None and e["id"] != only:
                continue
            a = e["art"]
            rec = next((r for r in a.get("removed") or [] if isinstance(r, dict) and isinstance(r.get("id"), str)), None)
            name = rec.get("file") if rec else None
            if rec is None or not (isinstance(name, str) and artstore.FILE.fullmatch(name) and name.startswith(f"{rec['id']}.")):
                continue
            f = (snap / name).resolve()
            if not f.is_relative_to(snap.resolve()) or not f.is_file():
                continue
            found.append((e, rec, f))
        if not found:
            return []
        # as the art manifest reads a record (`picture_json`): mapped onto this index first, so an entity picture is never
        # shown from before its entity's `from`; `finished` as the manifest takes it (`all` = this book is finished)
        out = {"pictures": [{**art_read(ctx, rec), "_entry": e["id"]} for e, rec, _ in found], "styles": [], "world": None}
        out = gate_art(ctx, key, out, request, p, finished)
        at = {e["id"]: e for e, _, _ in found}
        return [{"entry": r["_entry"], "at": at[r["_entry"]]["at"], "what": at[r["_entry"]].get("what"), "kind": r.get("kind"),
                 "target": r.get("target"), "chapter": r.get("chapter"), "style": at[r["_entry"]]["art"].get("style"),
                 "url": f"/api/library/{key}/art/removed/{r['_entry']}/file"} for r in out["pictures"]][:20]       # the cap comes after the gate

    @app.get("/api/library/{key}/art/removed/{entry}/file")
    def art_removed_file(key: str, entry: str, request: Request, p: str | None = None, finished: str | None = None):
        """The file of a removed picture still in the list, with the same gate; 404 otherwise. `no-cache`."""
        try:
            ctx = art_index(key)
            p, finished = with_held(request, key, ctx, p, finished)
            if not removed_items(ctx, key, request, p, finished, only=entry):
                return art_error(404, "no-picture", "no such picture")
            e = identity.entry(key, entry)       # the one `removed_items` just gated, by id (not the newest 20)
            snap = identity.dir / entry
            rec = next((r for r in ((e or {}).get("art") or {}).get("removed") or [] if isinstance(r, dict) and r.get("id")), None)
            if rec is None or not snap.is_dir():
                return art_error(404, "no-picture", "no such picture")
        except ArtRefusal as ex:
            return art_error(ex.status, ex.code, ex.detail)
        mime = rec.get("mime") if rec.get("mime") in ("image/png", "image/jpeg", "image/webp") else "image/png"
        return FileResponse(snap / rec["file"], media_type=mime, headers={"Cache-Control": "no-cache"})

    @app.get("/api/library/{key}/art/{pid}/before")
    def art_before(key: str, pid: str, request: Request, p: str | None = None, finished: str | None = None,
                   w: int | None = None, thumb: int | None = None):
        """The picture a fix (or a redraw) replaced with `pid`: the file the journal entry that filed `pid` kept for its
        undo, served only while that entry is live (not undone) and with the gate of the picture itself (`p`, the reader's
        position, and `finished`, "key,key" of the earlier books they finished; both optional, as the check route's).
        404 `no-before` when there is none. `?w=` gives a WebP copy, as for any picture, but every answer stays
        `no-cache`, since undo takes the file away."""
        width = served_width(w, thumb)
        try:
            ctx = art_index(key)
            p, finished = with_held(request, key, ctx, p, finished)       # a position the Reader reported counts too
            slug_, rec = art_record(ctx, pid)
            fin = art_finished(ctx, {"finished": None if finished is None else
                                     [k for k in finished.split(",") if k.strip()]})
            gate = {} if p is None else {"p": query_position(ctx, p)}
            hit = identity.art_entry_filing(key, ctx["hash"], slug_, pid)
            if hit is None:
                raise ArtRefusal(404, "no-before", "There is no earlier picture to show.")
            entry, snap = hit
            old = next((r for r in entry["art"].get("removed") or [] if isinstance(r, dict)), None)
            name = old.get("file") if old else None
            # only a picture file as the store names one (`<id>.<ext>` of the replaced record), inside the snapshot
            f = None
            if isinstance(name, str) and artstore.FILE.fullmatch(name) and name.startswith(f"{old.get('id')}."):
                f = (snap / name).resolve()
                if not f.is_relative_to(snap.resolve()) or not f.is_file():
                    f = None
            if f is None:
                raise ArtRefusal(404, "no-before", "There is no earlier picture to show.")
            il, _, slug_ = illustrator(ctx, slug_, text_needed=False)
            art_gate(ctx, il, rec, gate, fin)
            art_gate(ctx, il, old, gate, fin)
        except ArtRefusal as e:
            if e.code == "not-visible":      # an image past the position is simply not found
                return art_error(404, "no-before", "There is no earlier picture to show.")
            return art_error(e.status, e.code, e.detail, e.why)
        mime = old.get("mime") if old.get("mime") in ("image/png", "image/jpeg", "image/webp") else "image/png"
        if width:   # the replaced picture's id is the hash of its bytes, so its copy is the one that set's route would make
            out = resize.copy(f, arts.cache / ctx["hash"] / slug_ / f"{old['id']}.w{width}.webp", width)
            return sized_file(out, width, original=mime, keep=False)
        return FileResponse(f, media_type=mime, headers={"Cache-Control": "no-cache"})

    @app.put("/api/library/{key}/art/world")
    async def art_world(key: str, request: Request):
        """The person's own note on the book's world, the writer's background note. It is the edition's, not a style's: kept
        in `art/<textHash>/background.json` and read for every set (`ArtStore.sink`), each set's own `world` written from it
        too (what an older server reads). All or nothing: a failure puts back what was written, and only then is there a
        journal entry, whose undo puts the file and every set back. Nothing writes a world note automatically any more."""
        body = await json_body(request)
        try:
            ctx = art_index(key)
            art_style(body.get("style"))     # the sheet names its style; the note is the book's whatever it is
            text_ = " ".join(str(body.get("text") or "").split())
            if not text_ or len(text_) > artstore.MAX_WORLD:
                raise ArtRefusal(422, "bad-text", f"Write the world note in 1 to {artstore.MAX_WORLD} characters.")
            art_busy(ctx["hash"])
            h = ctx["hash"]
            # The person's words come from no passage, so nothing is held back for them: the book's first anchor.
            bg = {"text": text_, "from": ctx["doc"]["anchors"][0]["id"], "edited": True,
                  "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            world = artstore.world_of(bg)
            with arts.lock(h, "background"):
                was_bg = arts.background(h)          # an older per-style note becomes the file first, so undo returns to it
                written: dict[str, object] = {}       # slug -> the stored world it had

                def put_back() -> None:
                    for sl, old in written.items():
                        with arts.lock(h, sl):
                            m = arts.manifest(h, sl)
                            if m is not None:
                                m["world"] = old
                                arts.save(h, sl, m)
                    arts.set_background(h, was_bg)
                try:
                    for st in arts.styles(h):
                        sl = st["slug"]
                        with arts.lock(h, sl):
                            m = arts.manifest(h, sl)
                            if m is None:
                                continue
                            old = m.get("world")
                            m["world"] = world
                            arts.save(h, sl, m)
                            written[sl] = old
                    arts.set_background(h, bg)
                    entry = journal_art(key, [], {"op": "world", "textHash": h, "background": was_bg, "sets": written},
                                        "changed the world note")
                except Exception:
                    put_back()
                    raise
        except ArtRefusal as e:
            return art_error(e.status, e.code, e.detail)
        return {"world": world, "undo": entry["id"]}

    # ---- duplicate entities ----------------------------------------------------------------------

    def not_community(key: str) -> None:
        """A community index is read-only: it is somebody else's work, replaced as a whole by a newer version."""
        item = library.get(key)
        if item is not None and item["source"] == "community":
            raise HTTPException(409, "A community index can't be changed here. It is read-only.")

    @app.get("/api/library/{key}/duplicates")
    def duplicates(key: str):
        try:
            return identity.duplicates(key)
        except KeyError as e:
            raise HTTPException(404, "no such index") from e

    @app.post("/api/library/{key}/duplicates/check")
    def check_duplicates(key: str):
        not_community(key)
        try:
            return identity.check(key)
        except KeyError as e:
            raise HTTPException(404, "no such index") from e
        except LookupError as e:
            raise HTTPException(409, str(e)) from e

    @app.post("/api/library/{key}/merge")
    async def merge_entities(key: str, request: Request):
        not_community(key)
        body = await request.json()
        pairs = [(str(x["keep"]), str(x["drop"]), str(x["name"]) if x.get("name") else None)
                 for x in body.get("pairs", []) if isinstance(x, dict) and x.get("keep") and x.get("drop")]
        if not pairs:
            raise HTTPException(400, "nothing to merge")
        try:
            if body.get("reveal") is not None:
                # A hidden identity, joined only from the paragraph where the book reveals it.
                return editor.merge(key, pairs, reveal=body["reveal"], manual=body.get("manual") is True)
            if body.get("manual") is True:
                return editor.merge(key, pairs)    # the person's own pick: the manual checks apply (every merge is recorded)
            return identity.merge(key, pairs)   # a panel or suggestion merge: recorded too
        except KeyError as e:
            raise HTTPException(404, "no such index") from e
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        except BadMerge as e:
            raise HTTPException(400, str(e)) from e
        except HiddenIdentity as e:
            return JSONResponse({"detail": str(e), "code": e.code}, status_code=409)
        except (RuntimeError, ValueError) as e:
            raise HTTPException(409, str(e)) from e

    @app.post("/api/library/{key}/tidy-names")
    def tidy_names(key: str):
        not_community(key)
        try:
            return identity.tidy_names(key)
        except KeyError as e:
            raise HTTPException(404, "no such index") from e
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        except (RuntimeError, ValueError) as e:
            raise HTTPException(409, str(e)) from e

    @app.post("/api/library/{key}/merge/{merge_id}/undo")
    @app.post("/api/library/{key}/undo/{merge_id}")
    def undo_change(key: str, merge_id: str):
        """Undo the latest journal entry, a merge, a hand edit or a change to the pictures (both routes do the same).
        Pictures are not part of the index, so their changes undo on a community index too."""
        try:
            last = identity.entry(key, merge_id)    # any live entry: an older pictures one is checked by `identity.undo`
        except KeyError as e:
            raise HTTPException(404, "no such index") from e
        art_entry = (last or {}).get("kind") == "art" and isinstance(last.get("art"), dict)
        if not art_entry:
            not_community(key)
        elif any(jobs.drawing(h_) for h_ in [last["art"]["textHash"], *(a["textHash"] for a in last["art"].get("also", []))]):
            raise HTTPException(409, "Pictures are being drawn for this book. Undo once that run has finished.")
        try:
            if art_entry:   # only the records the entry touched: pictures drawn since stay
                return identity.undo(key, merge_id, revert=art_revert)
            return editor.undo(key, merge_id)
        except KeyError as e:
            raise HTTPException(404, "no such index") from e
        except (LookupError, RuntimeError) as e:
            raise HTTPException(409, str(e)) from e

    # ---- editing by hand ---------------------------------------------------------------------

    @app.post("/api/library/{key}/edits")
    async def edit_index(key: str, request: Request):
        """Apply one edit (see editor.py for the operations) as one undoable step."""
        not_community(key)
        op = await request.json()
        try:
            return editor.apply(key, op, user=who(request))
        except KeyError as e:
            raise HTTPException(404, "no such index") from e
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        except WordingError as e:
            return JSONResponse({"detail": str(e), "code": "wording"}, status_code=422)
        except EditError as e:
            raise HTTPException(400, str(e)) from e
        except (RuntimeError, ValueError) as e:
            raise HTTPException(409, str(e)) from e

    @app.post("/api/catalog/books/{key}/handmade")
    async def handmade(key: str, request: Request):
        """An empty index for a library book, to be written by hand in the Reader's edit mode."""
        body = await request.json() if int(request.headers.get("content-length") or 0) else {}
        local = prepare(key)
        e = catalog.entry(key)
        path = books.path(local)
        series_id = e["series"]["id"] if e["series"] else None
        try:
            doc = editor.blank(parsed(path), path, license=str(body.get("license") or "CC0-1.0"), user=who(request),
                               series_id=series_id, book_key=slug(e["title"]) if series_id else None)
        except EditError as ex:
            raise HTTPException(409, str(ex)) from ex
        if series_id:
            write_manifest(series_id)
        stem = f"{slug(e['title']) or 'book'}-{uuid.uuid4().hex[:12]}"
        out = data_dir / "indexes" / f"{stem}.lore.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
        return {"key": f"generated--{stem}.lore"}

    @app.post("/api/library/{key}/distinct")
    async def mark_distinct(key: str, request: Request):
        not_community(key)
        body = await request.json()
        a, b = str(body.get("a", "")), str(body.get("b", ""))
        if not a or not b or a == b:
            raise HTTPException(400, "two different entity ids are needed")
        try:
            identity.mark_distinct(key, a, b)
        except KeyError as e:
            raise HTTPException(404, "no such index") from e
        return {"ok": True}

    @app.get("/api/editions/{text_hash}")
    def edition(text_hash: str, request: Request, p: str | None = None, finished: str | None = None,
                i: str | None = None, build: bool = False):
        """The book file's description: chapters with their starts, words and numbers, and the word counts per block. A
        chapter after the reader's position (`p`, `finished`, else the held one; `i` the index key it is read in) is
        named by its number only (SPEC §7.5); `build=1`, a tool choosing chapters to index, gets the titles whole."""
        path_ = library.edition_path(text_hash)
        if path_ is None:
            raise HTTPException(404, "book file for this edition not found")
        out = library.describe_edition(path_)
        if want_full(build):
            return out
        out = kind_only(out)
        keys = [i] if i else (lambda: keys_of_hash(text_hash))
        doc = (library.get(i) or {}).get("doc") if i else None
        book = parsed(path_)
        at = at_of(reach_of(request, keys, p, finished, doc), book, doc)
        if at != "all":
            for c, named in zip(out["chapters"], name_chapters(out["chapters"], book, at)):
                c["title"] = named["title"]
        return out

    @app.get("/api/editions/{text_hash}/blocks")
    def edition_blocks(text_hash: str, request: Request, seq: int = 0, before: int = 2, after: int = 2,
                       i: str | None = None, p: str | None = None, finished: str | None = None, edit: bool = False):
        """A passage of the book around paragraph `seq`, for choosing a reveal point by hand. The chapter's title is its
        name at the reader's position (`p`, `finished`, else the held one; SPEC §7.5), and paragraphs after that position
        are left out, unless `edit=1`: the editing screen of an index built here, where a person must reach any paragraph to
        anchor something there (it still names an unread chapter by number only)."""
        path_ = library.edition_path(text_hash)
        if path_ is None:
            raise HTTPException(404, "book file for this edition not found")
        doc = (library.get(i) or {}).get("doc") if i else None
        book = parsed(path_)
        out = editor.passage(book, seq, before, after, doc=doc)
        reach = reach_of(request, [i] if i else (lambda: keys_of_hash(text_hash, request)), p, finished, doc)
        at = at_of(reach, book, doc)
        if at == "all":
            return out
        if out.get("chapter"):
            rows = book_rows(path_, book)
            names = name_chapters(rows, book, at)
            out["chapter"] = {**out["chapter"], "title": names[out["chapter"]["n"] - 1]["title"]}
        if not edit:
            last = at["seq"] if isinstance(at, dict) else -1
            out["blocks"] = [b for b in out["blocks"] if b["seq"] <= last]
        return out

    # ---- community indexes ------------------------------------------------------------------------

    def audit_plan():
        """The model that checks claims: the first configured cloud provider's strong model (Claude first),
        with its price. None without a cloud key: a small local judge gives numbers that aren't comparable."""
        for p in jobs.configured():
            spec = llm.PROVIDERS[p]
            name = keys.config(p).get("model") if p == "custom" else spec["strong"]
            if name:
                known = next((m for m in spec["models"] if m["id"] == name), None)
                return {"provider": p, "name": name, "label": known["label"] if known else name,
                        "price": known["price"] if known else None}
        return None

    def audit_model():
        plan = audit_plan()
        return jobs.cloud_model(plan["provider"], plan["name"]) if plan else None

    community = Community(data_dir, catalog, library, reader=parsed, model=audit_model, plan=audit_plan)
    app.state.community = community
    app.state.bookorbit_client = bo_client    # for tests of overlapping Book Orbit calls

    @app.exception_handler(bookorbit.BookOrbitSignedOut)
    async def bookorbit_signed_out(request: Request, exc: bookorbit.BookOrbitSignedOut):
        """Every route that needs Book Orbit answers a dead session the same way, with one plain sentence."""
        return JSONResponse({"code": "bookorbit-signed-out", "detail": bookorbit.SIGNED_OUT}, status_code=409)

    @app.exception_handler(CommunityError)
    async def community_error(request: Request, exc: CommunityError):
        body = {"detail": exc.detail}
        if exc.code:
            body["code"] = exc.code
        return JSONResponse(body, status_code=exc.status)

    @app.get("/api/community")
    def community_config():
        return community.config()

    @app.put("/api/community")
    async def community_set(request: Request):
        body = await json_body(request)
        return community.configure(body["enabled"] if "enabled" in body else KEEP, body.get("url"))

    @app.get("/api/community/books/{key}")
    def community_books(key: str):
        return community.books(key)

    @app.post("/api/community/fetch")
    async def community_fetch(request: Request):
        body = await json_body(request)
        return await asyncio.to_thread(community.fetch_index, str(body.get("catalogKey") or ""),
                                       str(body.get("id") or ""), body.get("digest"))

    @app.get("/api/community/preview/{digest_hex}")
    def community_preview(digest_hex: str):
        return community.preview(digest_hex)

    @app.post("/api/community/install")
    async def community_install(request: Request):
        body = await json_body(request)
        return await asyncio.to_thread(community.install, str(body.get("catalogKey") or ""),
                                       str(body.get("id") or ""), body.get("digest"))

    @app.delete("/api/community/installed/{key}")
    def community_uninstall(key: str):
        got = community.uninstall(key)
        readings.forget(key)        # the held position goes with the index
        return got

    @app.post("/api/community/audit")
    async def community_audit(request: Request):
        body = await json_body(request)
        return await asyncio.to_thread(community.audit_preview, body.get("digest"))

    @app.post("/api/community/share/{key}/check")
    def community_share_check(key: str):
        return community.share_check(key)

    @app.post("/api/community/share/{key}/audit")
    async def community_share_audit(key: str):
        return await asyncio.to_thread(community.share_audit, key)

    @app.get("/api/community/share/{key}/bundle")
    def community_share_bundle(key: str):
        data, name = community.share_bundle(key)
        return Response(data, media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    proto = protocol.install(app, library, parsed, api_token_value=api_token)   # /v0 and /.well-known/lorekeeper, see protocol.py

    NOT_FOUND_JSON = ("/api/", "/v0/", "/static/", "/docs/", "/css/", "/fonts/", "/vendor/", "/.well-known/")

    other_errors = app.exception_handlers[StarletteHTTPException]   # the protocol's: problem+json under /v0, JSON elsewhere

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        path = request.url.path
        if (exc.status_code == 404 and request.method == "GET" and "text/html" in request.headers.get("accept", "")
                and not any(path.startswith(p) for p in NOT_FOUND_JSON) and path != "/openapi.json"):
            page = NOT_FOUND_PAGE.replace("{path}", html.escape(path))
            return HTMLResponse(page, status_code=404, headers={"Cache-Control": "no-cache"})
        return await other_errors(request, exc)
    return app
