"""Web API end to end with a scripted model: upload, run, events, stop/resume, library, editions."""

import json
import time
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from lorekeeper import generate, llm  # noqa: E402
from lorekeeper.web import app as web_app  # noqa: E402
from lorekeeper.web import jobs as web_jobs  # noqa: E402

from .test_generate import FakeLLM, make_epub  # noqa: E402


class SlowFake(FakeLLM):
    """Scripted model that can be held mid-run, to test stopping between chunks."""
    gate = None

    def complete(self, system, prompt, schema, prefix=None):
        if self.gate is not None:
            self.gate()
        return super().complete(system, prompt, schema, prefix)


@pytest.fixture
def client(tmp_path, monkeypatch):
    fake = SlowFake()
    monkeypatch.setattr(llm, "Ollama", lambda **kw: fake)
    app = web_app.create_app(tmp_path / "data", [], [], ollama_url="http://127.0.0.1:9",
                             allowed_hosts=("testserver",), auth=False)
    with TestClient(app, headers={"X-Lorekeeper": "1"}) as c:
        c.fake = fake
        yield c


def wait_for(client, job_id, statuses, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        job = client.get(f"/api/jobs/{job_id}?finished=all").json()
        if job["status"] in statuses:
            return job
        time.sleep(0.05)
    raise AssertionError(f"job stuck in {job['status']}")


def upload(client, tmp_path):
    path = make_epub(tmp_path / "lighthouse.epub")
    r = client.post("/api/books", files={"file": ("lighthouse.epub", path.read_bytes(), "application/epub+zip")})
    assert r.status_code == 200, r.text
    return r.json()


def test_about_names_the_version(client, monkeypatch):
    import importlib.metadata
    import tomllib
    assert client.get("/api/about").json() == {"version": importlib.metadata.version("lorekeeper"), "resizes": True}
    def missing(name):
        raise importlib.metadata.PackageNotFoundError(name)
    monkeypatch.setattr(importlib.metadata, "version", missing)   # not installed: pyproject.toml's
    pyproject = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    assert web_app.lorekeeper_version() == pyproject["project"]["version"]
    monkeypatch.setattr(tomllib, "load", lambda f: {})          # neither: still an answer
    assert client.get("/api/about").json() == {"version": "unknown", "resizes": True}


def test_upload_rejects_non_epub(client):
    r = client.post("/api/books", files={"file": ("x.epub", b"not a zip", "application/epub+zip")})
    assert r.status_code == 400


def test_upload_describes_book(client, tmp_path):
    book = upload(client, tmp_path)
    assert book["title"] == "The Lighthouse"
    assert [c["title"] for c in book["chapters"]] == ["Chapter One", "Chapter Two"]
    assert client.get("/api/books").json()[0]["id"] == book["id"]


def test_ollama_offline_is_reported_not_raised(client):
    status = client.get("/api/ollama").json()
    assert status["ok"] is False and "gemma4:12b-it-qat" in status["throughput"]


def test_full_run_events_library_and_edition(client, tmp_path):
    book = upload(client, tmp_path)
    job = client.post("/api/jobs", json={"book_id": book["id"], "config": {"chunk_words": 5000}}).json()
    done = wait_for(client, job["id"], {"done", "failed"})
    assert done["status"] == "done", done["error"]
    assert done["report"]["validation_errors"] == []

    with client.stream("GET", f"/api/jobs/{job['id']}/events?finished=all") as r:
        events = []
        for line in r.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
                if events[-1]["type"] == "done":
                    break
    types = [e["type"] for e in events]
    assert types[:3] == ["queued", "running", "start"]
    assert {"chunk", "phase", "chunk_done", "recap", "log"} <= set(types)
    added = [a for e in events if e["type"] == "chunk_done" for a in e["added"]]
    assert any(a["kind"] == "entity" and a["name"] == "Alice Marlow" for a in added)

    lib = client.get("/api/library").json()
    entry = next(i for i in lib["indexes"] if i["source"] == "generated")
    assert entry["hasEdition"] is True
    doc = client.get(f"/api/library/{entry['key']}").json()
    edition = client.get(f"/api/editions/{doc['editions'][0]['textHash']}").json()
    assert len(edition["blockWords"]) == 9
    assert client.get(f"/api/jobs/{job['id']}/download").status_code == 200


def test_stop_between_chunks_then_resume(client, tmp_path):
    import threading
    book = upload(client, tmp_path)
    release = threading.Event()
    calls = {"n": 0}

    def gate():
        calls["n"] += 1
        if calls["n"] > 3:          # let chunk 1 (extract, rephrase, verify) through, hold chunk 2
            release.wait(5)
    client.fake.gate = gate
    job = client.post("/api/jobs", json={"book_id": book["id"], "config": {"chunk_words": 5000}}).json()
    deadline = time.time() + 5
    while calls["n"] <= 3 and time.time() < deadline:
        time.sleep(0.02)
    assert client.post(f"/api/jobs/{job['id']}/stop").json()["status"] == "stopping"
    release.set()
    stopped = wait_for(client, job["id"], {"stopped", "done", "failed"})
    # The chapter in flight finishes (checkpointed); the next chunk is never started.
    assert stopped["status"] in ("stopped", "done")
    if stopped["status"] == "stopped":
        client.fake.gate = None
        client.post(f"/api/jobs/{job['id']}/resume")
        assert wait_for(client, job["id"], {"done", "failed"})["status"] == "done"


def test_paths_never_come_from_requests(client):
    assert client.get("/api/library/..--..--etc--passwd").status_code == 404
    assert client.delete("/api/books/../../x").status_code in (404, 405)


def test_mutations_need_the_csrf_header(client, tmp_path):
    path = make_epub(tmp_path / "x.epub")
    r = client.post("/api/books", files={"file": ("x.epub", path.read_bytes())}, headers={"X-Lorekeeper": ""})
    assert r.status_code == 403
    assert client.get("/api/books").status_code == 200          # reads are unaffected


def test_foreign_host_is_rejected(client):
    assert client.get("/api/books", headers={"host": "evil.example"}).status_code == 403


class StubModels:
    good = "sk-ant-api03-" + "a" * 40

    def __init__(self, key):
        self.key = key

    def list(self, limit=1):
        import anthropic
        if self.key != self.good:
            raise anthropic.AuthenticationError("bad key", response=__import__("httpx").Response(
                401, request=__import__("httpx").Request("GET", "https://api.anthropic.com")), body=None)
        return []


@pytest.fixture
def stub_anthropic(monkeypatch):
    anthropic = pytest.importorskip("anthropic")

    class Stub:
        def __init__(self, api_key=None, **kw):
            self.models = StubModels(api_key)
    monkeypatch.setattr(anthropic, "Anthropic", Stub)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return StubModels.good


def test_anthropic_key_flow(client, tmp_path, stub_anthropic):
    import os, stat
    assert client.get("/api/claude?fresh=true").json()["source"] is None
    r = client.put("/api/providers/anthropic", json={"api_key": "not-a-key"})
    assert r.status_code == 400
    r = client.put("/api/providers/anthropic", json={"api_key": "sk-ant-api03-" + "b" * 40})
    assert r.status_code == 400 and "rejected" in r.json()["detail"]
    r = client.put("/api/providers/anthropic", json={"api_key": stub_anthropic})
    assert r.status_code == 200
    status = r.json()
    assert status["ok"] and status["source"] == "settings"
    assert stub_anthropic not in json.dumps(status)              # never echoed back in full
    assert status["masked"].startswith("sk-ant-") and status["masked"].endswith("aaaa")
    secret_file = tmp_path / "data" / "secrets.json"
    assert stat.S_IMODE(os.stat(secret_file).st_mode) == 0o600
    assert client.delete("/api/providers/anthropic").json()["source"] is None


def test_claude_jobs_get_the_saved_key(client, tmp_path, stub_anthropic, monkeypatch):
    seen = {}
    real_make = llm.make
    monkeypatch.setattr(llm, "make", lambda provider, model=None, api_key=None, **kw:
                        seen.update(provider=provider, key=api_key) or client.fake)
    client.put("/api/providers/anthropic", json={"api_key": stub_anthropic})
    book = upload(client, tmp_path)
    job = client.post("/api/jobs", json={"book_id": book["id"],
                                         "config": {"provider": "claude", "chunk_words": 5000}}).json()
    wait_for(client, job["id"], {"done", "failed"})
    assert seen == {"provider": "claude", "key": stub_anthropic}
    assert stub_anthropic not in json.dumps(client.get(f"/api/jobs/{job['id']}?finished=all").json())
    monkeypatch.setattr(llm, "make", real_make)


def test_runs_cut_off_by_a_restart_resume_automatically(tmp_path):
    from lorekeeper.web.jobs import BookStore, Job, JobManager
    from dataclasses import asdict
    root = tmp_path / "jobs"
    root.mkdir()
    for jid, status in [("aaa", "running"), ("bbb", "stopping"), ("ccc", "done")]:
        (root / f"{jid}.json").write_text(json.dumps(asdict(Job(id=jid, book_id="x", book_title="t", config={},
                                                                 output=str(tmp_path / f"{jid}.json"), status=status))))
    mgr = JobManager.__new__(JobManager)
    mgr.root, mgr.jobs, mgr.events, mgr._resume_on_start = root, {}, {}, []
    import threading
    mgr.lock = threading.Lock()
    mgr._load()
    assert mgr.jobs["aaa"].status == "queued" and mgr.jobs["aaa"].resume is True
    assert mgr._resume_on_start == ["aaa"]
    assert mgr.jobs["bbb"].status == "stopped"
    assert mgr.jobs["ccc"].status == "done"


def test_uploaded_books_show_their_epub_cover(client, tmp_path):
    jpeg = b"\xff\xd8\xff\xe0fake-jpeg"
    with_cover = make_epub(tmp_path / "c.epub", title="Covered", ch1=["A different first paragraph, long enough to count as text here.",
                                                                       "And a second paragraph so this book differs from the others."], cover=jpeg)
    b = client.post("/api/books", files={"file": ("c.epub", with_cover.read_bytes())}).json()
    plain = upload(client, tmp_path)
    books = {x["key"]: x for x in client.get("/api/catalog").json()["books"]}
    assert books[f"up:{b['id']}"]["cover"] == f"/api/catalog/cover/up:{b['id']}"
    assert books[f"up:{plain['id']}"]["cover"] is None
    r = client.get(f"/api/catalog/cover/up:{b['id']}")
    assert r.status_code == 200 and r.content == jpeg and r.headers["content-type"] == "image/jpeg"
    assert client.get(f"/api/catalog/cover/up:{plain['id']}").status_code == 404
    assert client.get("/api/catalog/cover/up:..%2F..%2Fsecrets").status_code == 404


def test_duplicates_merge_undo_and_distinct(client, tmp_path):
    from .test_merge import _ent, _index
    ix = _index([_ent("dior", ["Dior"], "a1", facets=[("a1", "A thief.")]),
                 _ent("dior-lachance", ["Dior LaChance"], "a3", facets=[("a3", "Gives a full name.")]),
                 _ent("chloe", ["Chloe"]), _ent("chloe-sauvage", ["Chloe Sauvage"], "a2")])
    path = tmp_path / "data" / "indexes" / "b.lore.json"
    path.write_text(json.dumps(ix))
    key = "generated--b.lore"
    pairs = client.get(f"/api/library/{key}/duplicates").json()["pairs"]
    assert {(p["keep"], p["drop"]) for p in pairs} == {("dior", "dior-lachance"), ("chloe", "chloe-sauvage")}

    r = client.post(f"/api/library/{key}/merge", json={"pairs": [{"keep": "dior", "drop": "dior-lachance"}]}).json()
    assert r["merged"] == 1 and r["undo"]
    assert [e["id"] for e in json.loads(path.read_text())["entities"]] == ["dior", "chloe", "chloe-sauvage"]
    dup = client.get(f"/api/library/{key}/duplicates").json()
    assert dup["undo"]["id"] == r["undo"] and len(dup["pairs"]) == 1

    assert client.post(f"/api/library/{key}/merge/{r['undo']}/undo").status_code == 200
    assert len(json.loads(path.read_text())["entities"]) == 4

    assert client.post(f"/api/library/{key}/distinct", json={"a": "chloe", "b": "chloe-sauvage"}).json()["ok"]
    assert {(p["keep"], p["drop"]) for p in client.get(f"/api/library/{key}/duplicates").json()["pairs"]} == {("dior", "dior-lachance")}
    assert client.post(f"/api/library/{key}/merge", json={"pairs": []}).status_code == 400


def test_bulk_merge_follows_chains(client, tmp_path):
    from .test_merge import _ent, _index
    ix = _index([_ent("nico", ["Nicolette"], "a1"), _ent("nico-c", ["Nicolette Chastain"], "a2"), _ent("nico-v", ["Viscontessa Nicolette"], "a3")])
    path = tmp_path / "data" / "indexes" / "n.lore.json"
    path.write_text(json.dumps(ix))
    pairs = [{"keep": "nico", "drop": "nico-c"}, {"keep": "nico-c", "drop": "nico-v"}]
    assert client.post("/api/library/generated--n.lore/merge", json={"pairs": pairs}).json()["merged"] == 2
    assert [e["id"] for e in json.loads(path.read_text())["entities"]] == ["nico"]


def test_tidy_names_fixes_old_merges(client, tmp_path):
    from .test_merge import _ent, _index
    e = _ent("gabriel", ["Gabriel de León", "Killer (narrator)"], "a1", facets=[("a1", "Gabriel rides north.")])
    e["names"][1]["kind"] = "primary"            # what an older merge left behind
    path = tmp_path / "data" / "indexes" / "g.lore.json"
    path.write_text(json.dumps(_index([e])))
    r = client.post("/api/library/generated--g.lore/tidy-names").json()
    assert r["fixed"] == 1 and r["names"] == ["Gabriel de León"]
    names = json.loads(path.read_text())["entities"][0]["names"]
    assert [n["value"] for n in names if n["kind"] == "primary"] == ["Gabriel de León"]
    assert client.post("/api/library/generated--g.lore/tidy-names").json()["fixed"] == 0


def test_obvious_duplicates_merge_automatically(client, tmp_path, monkeypatch):
    """Sure by name and judged the same: merged without asking. A shared alias (maybe a hidden
    identity) or a pair the model calls different is left for review."""
    from lorekeeper.web.secrets import SecretStore

    from .test_merge import _ent, _index
    ix = _index([_ent("dior", ["Dior"], "a1"), _ent("dior-lachance", ["Dior LaChance"], "a3"),
                 _ent("chloe", ["Chloe"]), _ent("chloe-sauvage", ["Chloe Sauvage"], "a2"),
                 _ent("gabriel", ["Gabriel", "The Stranger"]), _ent("stranger", ["The Stranger"], "a2")])
    path = tmp_path / "data" / "indexes" / "b.lore.json"
    path.write_text(json.dumps(ix))
    SecretStore(tmp_path / "data" / "secrets.json").set("anthropic_api_key", "sk-ant-test-000000000000")

    class Judge:
        name = "judge"
        def complete(self, system, prompt, schema, prefix=None):
            blocks = prompt.split("\nP")[1:]
            return {"verdicts": [{"id": f"P{b.split(':')[0]}", "verdict": "different" if "Sauvage" in b else "same"} for b in blocks]}
    monkeypatch.setattr(llm, "make", lambda *a, **kw: Judge())
    key = "generated--b.lore"
    client.get(f"/api/library/{key}/duplicates")              # starts the check in the background
    for _ in range(100):
        dup = client.get(f"/api/library/{key}/duplicates").json()
        if not dup["checking"] and dup["undo"]:
            break
        time.sleep(0.05)
    ids = [e["id"] for e in json.loads(path.read_text())["entities"]]
    assert "dior-lachance" not in ids                          # fuller name + judged same: merged
    assert {"chloe-sauvage", "stranger"} <= set(ids)           # judged different / shared alias: left
    assert dup["undo"]["auto"] and dup["undo"]["keepNames"] == ["Dior"]
    assert {(p["keep"], p["drop"]) for p in dup["pairs"]} >= {("gabriel", "stranger")}


def test_checker_policy_proper_names_proposals_and_different_pairs(client, tmp_path, monkeypatch):
    """A shared proper-name alias merges on "same"; a shared descriptor does not. Pairs a model proposes
    from descriptions are judged too: merged when every name is proper, listed otherwise, and gone when
    judged different. Pairs judged different are not listed at all, and the merge records why.
    (Two full names with no word in common, "Edmund Hale" and "Nedley Brook", never merge by a shared
    alias, see `merge.two_people`, so the second entry here has a single name.)"""
    from lorekeeper.web.secrets import SecretStore

    from .test_merge import _ent, _index
    f = lambda *t: [("a1", x) for x in t]   # noqa: E731
    ix = _index([
        _ent("edmund", ["Edmund Hale", "Ned"], "a1", facets=f("Heir to the Hale estate.")),
        _ent("nedley", ["Nedley", "Ned"], "a2", facets=f("Heir to the Hale estate, called Ned.")),
        _ent("gabriel", ["Gabriel", "The Stranger"], "a1", facets=f("A knight.")),
        _ent("stranger", ["The Stranger"], "a2", facets=f("A knight in grey.")),
        _ent("aldous", ["Aldous Venn"], "a1", facets=f("Keeper of the lighthouse.")),
        _ent("aldo", ["Uncle Aldo"], "a2", facets=f("Keeper of the lighthouse, Mina's uncle.")),
        _ent("mara", ["Mara Quill"], "a1", facets=f("A weaver.")),
        _ent("weaver", ["the Weaver"], "a2", facets=f("A weaver.")),
        _ent("orrin", ["Orrin Pike"], "a1", facets=f("A smith.")),
        _ent("nell", ["Old Nell"], "a2", facets=f("A smith's wife.")),
        _ent("wren", ["Wren Ashby"], "a1", facets=f("A duke's daughter.")),
        _ent("worm", ["Worm"], "a2", facets=f("A scullery maid.")),
    ])
    path = tmp_path / "data" / "indexes" / "c.lore.json"
    path.write_text(json.dumps(ix))
    SecretStore(tmp_path / "data" / "secrets.json").set("anthropic_api_key", "sk-ant-test-000000000000")
    prompts = []

    class Judge:
        name = "judge"

        def complete(self, system, prompt, schema, prefix=None):
            if "pairs" in schema["properties"]:   # propose: the pairs the names can't show
                rows = [ln for ln in prompt.splitlines() if ln.startswith("E") and ":" in ln]
                num = lambda who: next(ln.split(":")[0] for ln in rows if who in ln)   # noqa: E731
                return {"pairs": [{"a": num(a), "b": num(b)} for a, b in
                                  (("Aldous Venn", "Uncle Aldo"), ("Mara Quill", "the Weaver"), ("Orrin Pike", "Old Nell"), ("Wren Ashby", "Worm"))]}
            prompts.append(prompt)
            out = []
            for block in prompt.split("\nP")[1:]:
                out.append({"id": f"P{block.split(':')[0]}", "because": "the entries agree",
                            "verdict": "different" if "Nell" in block else "same", "hidden": "Worm" in block})
            return {"verdicts": out}
    monkeypatch.setattr(llm, "make", lambda *a, **kw: Judge())
    key = "generated--c.lore"
    client.get(f"/api/library/{key}/duplicates")
    for _ in range(100):
        dup = client.get(f"/api/library/{key}/duplicates").json()
        if not dup["checking"] and dup["undo"]:
            break
        time.sleep(0.05)
    ids = {e["id"] for e in json.loads(path.read_text())["entities"]}
    assert "nedley" not in ids and "aldo" not in ids                  # proper-name alias, proper-name proposal: merged
    assert {"stranger", "weaver", "nell"} <= ids                      # descriptors stay; "different" stays apart
    left = {(p["keep"], p["drop"]) for p in dup["pairs"]}
    assert ("gabriel", "stranger") in left and ("mara", "weaver") in left   # review
    # Same, but the book hides it: never merged, and never listed in the reading view (that alone would tell).
    assert ("wren", "worm") not in left and "worm" in ids
    assert ("orrin", "nell") not in left                              # judged different: not listed
    assert len(prompts) >= 1 and "Heir to the Hale estate" in prompts[0]
    entry = json.loads(next((tmp_path / "data" / "merges").glob("*/entry.json")).read_text())
    assert entry["auto"] and set(entry["because"]) == {"edmund|nedley", "aldous|aldo"}


def test_a_name_that_fits_two_people_is_not_merged_even_if_each_pair_is_judged_the_same(client, tmp_path, monkeypatch):
    from lorekeeper.web.secrets import SecretStore

    from .test_merge import _ent, _index
    ix = _index([_ent("chloe", ["Chloe"], "a1", facets=[("a1", "A novice.")]),
                 _ent("sauvage", ["Chloe Sauvage"], "a2", facets=[("a2", "A novice.")]),
                 _ent("brun", ["Chloe Brun"], "a2", facets=[("a2", "A novice.")])])
    path = tmp_path / "data" / "indexes" / "d.lore.json"
    path.write_text(json.dumps(ix))
    SecretStore(tmp_path / "data" / "secrets.json").set("anthropic_api_key", "sk-ant-test-000000000000")

    class Judge:
        name = "judge"

        def complete(self, system, prompt, schema, prefix=None):
            if "pairs" in schema["properties"]:
                return {"pairs": []}
            return {"verdicts": [{"id": f"P{b.split(':')[0]}", "verdict": "same", "because": "x", "hidden": False}
                                 for b in prompt.split("\nP")[1:]]}
    monkeypatch.setattr(llm, "make", lambda *a, **kw: Judge())
    key = "generated--d.lore"
    client.get(f"/api/library/{key}/duplicates")
    for _ in range(100):
        dup = client.get(f"/api/library/{key}/duplicates").json()
        if not dup["checking"] and not dup["unjudged"]:
            break
        time.sleep(0.05)
    assert {e["id"] for e in json.loads(path.read_text())["entities"]} == {"chloe", "sauvage", "brun"}
    assert dup["undo"] is None and len(dup["pairs"]) == 2


def test_titled_single_word_forms_do_not_block_an_approved_merge(client, tmp_path, monkeypatch):
    """"Mr. Holmwood" and "Lord Godalming" are one-word forms once the title is stripped, so they never
    count as two different full names; judged the same (not hidden) through the shared "Arthur" they merge."""
    from lorekeeper.web.secrets import SecretStore

    from .test_merge import _ent, _index
    ix = _index([_ent("holmwood", ["Mr. Holmwood", "Arthur"], "a1", facets=[("a1", "Lucy's fiance.")]),
                 _ent("godalming", ["Lord Godalming", "Arthur", "Godalming"], "a2", facets=[("a2", "Lucy's fiance.")])])
    path = tmp_path / "data" / "indexes" / "e.lore.json"
    path.write_text(json.dumps(ix))
    SecretStore(tmp_path / "data" / "secrets.json").set("anthropic_api_key", "sk-ant-test-000000000000")

    class Judge:
        name = "judge"

        def complete(self, system, prompt, schema, prefix=None):
            if "pairs" in schema["properties"]:
                return {"pairs": []}
            return {"verdicts": [{"id": f"P{b.split(':')[0]}", "verdict": "same", "because": "x", "hidden": False}
                                 for b in prompt.split("\nP")[1:]]}
    monkeypatch.setattr(llm, "make", lambda *a, **kw: Judge())
    key = "generated--e.lore"
    client.get(f"/api/library/{key}/duplicates")
    for _ in range(100):
        dup = client.get(f"/api/library/{key}/duplicates").json()
        if not dup["checking"] and dup["undo"]:
            break
        time.sleep(0.05)
    assert [e["id"] for e in json.loads(path.read_text())["entities"]] == ["holmwood"]


def test_finished_runs_write_descriptions_when_a_claude_key_is_set(tmp_path, monkeypatch):
    from lorekeeper.web.secrets import SecretStore
    fake, asked = SlowFake(), []
    monkeypatch.setattr(llm, "Ollama", lambda **kw: fake)

    class Describer:
        usage = llm.Usage()
        cancel = None

        def __init__(self, **kw):
            asked.append(kw["name"])

        def complete(self, system, prompt, schema, prefix=None):
            return {"text": "A lighthouse keeper who tends the lamp."}
    monkeypatch.setattr(llm, "Claude", Describer)
    (tmp_path / "data").mkdir()
    SecretStore(tmp_path / "data" / "secrets.json").set("anthropic_api_key", "sk-test")
    app = web_app.create_app(tmp_path / "data", [], [], ollama_url="http://127.0.0.1:9", allowed_hosts=("testserver",), auth=False)
    with TestClient(app, headers={"X-Lorekeeper": "1"}) as c:
        c.fake = fake
        book = upload(c, tmp_path)
        job = c.post("/api/jobs", json={"book_id": book["id"], "config": {"chunk_words": 5000}}).json()
        done = wait_for(c, job["id"], {"done", "failed"})
    assert done["status"] == "done", done["error"]
    assert "portraits" in done["report"] and "failed" not in done["report"]["portraits"]
    assert asked == ["claude-haiku-5-5"]   # descriptions only: book arcs skip a local run


def test_without_a_cloud_key_descriptions_are_skipped(client, tmp_path):
    book = upload(client, tmp_path)
    job = client.post("/api/jobs", json={"book_id": book["id"], "config": {"chunk_words": 5000}}).json()
    done = wait_for(client, job["id"], {"done", "failed"})
    assert done["report"]["portraits"] == {"skipped": "no cloud key"}


# ---- bring your own key: any provider --------------------------------------------------------

@pytest.fixture
def cloud(client, monkeypatch):
    """No provider keys in the environment, and /models answered by a stub: the good key is 'good-key-123'."""
    for p in llm.PROVIDERS.values():
        monkeypatch.delenv(p["key_env"], raising=False)
    for v in ("CUSTOM_BASE_URL", "CUSTOM_MODEL"):
        monkeypatch.delenv(v, raising=False)
    calls = []

    def fake_list(provider, key, base_url=None, timeout=8):
        calls.append((provider, base_url))
        if provider != "custom" and key != "good-key-123":
            raise llm.ProviderError(f"{llm.PROVIDERS[provider]['label']} rejected this API key.", 401)
        return ["live-model-1", llm.PROVIDERS[provider]["default"] or "x"]
    monkeypatch.setattr(llm, "live_models", fake_list)
    client.calls = calls
    return client


def by_id(client, fresh=False):
    r = client.get("/api/providers" + ("?fresh=true" if fresh else ""))
    assert r.status_code == 200
    return {p["id"]: p for p in r.json()["providers"]}


def test_providers_listing_shows_every_provider_and_env_keys_masked(cloud, monkeypatch):
    ps = by_id(cloud)
    assert list(ps) == list(llm.PROVIDERS)
    assert not any(p["configured"] for p in ps.values())
    assert ps["gemini"]["key_env"] == "GEMINI_API_KEY" and ps["gemini"]["key_url"]
    monkeypatch.setenv("GEMINI_API_KEY", "good-key-123")
    g = by_id(cloud, fresh=True)["gemini"]
    assert g["configured"] and g["source"] == "environment" and g["ok"]
    assert "good-key-123" not in json.dumps(g) and g["masked"]
    assert [m["id"] for m in g["liveModels"]] == ["live-model-1"]       # presets are not repeated
    assert g["default"] == "gemini-2.5-flash" and g["cheap"] and g["strong"]


def test_put_refuses_a_key_that_fails_the_test_and_never_saves_it(cloud, tmp_path):
    r = cloud.put("/api/providers/openai", json={"key": "wrong-key-12345"})
    assert r.status_code == 400 and "rejected" in r.json()["detail"]
    assert not by_id(cloud)["openai"]["configured"]
    r = cloud.put("/api/providers/openai", json={"key": "good-key-123"})
    assert r.status_code == 200
    st = r.json()
    assert st["configured"] and st["source"] == "settings" and st["ok"] and "good-key-123" not in json.dumps(st)
    assert json.loads((tmp_path / "data" / "secrets.json").read_text())["openai_api_key"] == "good-key-123"
    assert not by_id(cloud, fresh=True)["openai"]["error"]
    after = cloud.delete("/api/providers/openai").json()
    assert not after["configured"]


def test_custom_server_needs_a_url_and_a_model_but_no_key(cloud):
    assert cloud.put("/api/providers/custom", json={"model": "m"}).status_code == 400
    assert cloud.put("/api/providers/custom", json={"base_url": "http://localhost:1234/v1"}).status_code == 400
    r = cloud.put("/api/providers/custom", json={"base_url": "http://localhost:1234/v1/", "model": "local-1"})
    assert r.status_code == 200
    c = r.json()
    assert c["configured"] and c["base_url"] == "http://localhost:1234/v1" and c["model"] == "local-1"
    assert c["default"] == "local-1" and c["masked"] is None
    assert cloud.calls[-1] == ("custom", "http://localhost:1234/v1")


def test_anthropic_alias_is_the_claude_provider(client, tmp_path, stub_anthropic):
    r = client.put("/api/providers/anthropic", json={"api_key": stub_anthropic})
    assert r.status_code == 200 and r.json()["source"] == "settings"
    claude = {p["id"]: p for p in client.get("/api/providers").json()["providers"]}["claude"]
    assert claude["configured"] and claude["ok"] and claude["source"] == "settings"
    assert json.loads((tmp_path / "data" / "secrets.json").read_text())["anthropic_api_key"] == stub_anthropic
    assert client.put("/api/providers/claude", json={"key": "sk-ant-api03-" + "b" * 40}).status_code == 400
    assert client.put("/api/providers/nope", json={"key": "x" * 20}).status_code == 404


def test_job_with_provider_gemini_builds_an_openai_compatible_model(cloud, tmp_path, monkeypatch):
    seen = {}
    real_make = llm.make

    def spy(provider, model=None, api_key=None, base_url=None, **kw):
        m = real_make(provider, model, api_key=api_key, base_url=base_url, **kw)
        seen.update(provider=provider, model=model, key=api_key, kind=type(m).__name__)
        return cloud.fake
    monkeypatch.setattr(llm, "make", spy)
    book = upload(cloud, tmp_path)
    # no key yet: the run is refused up front with a plain sentence, nothing queued and no API call
    r = cloud.post("/api/jobs", json={"book_id": book["id"], "config": {"provider": "gemini", "chunk_words": 5000}})
    assert r.status_code == 409 and r.json() == {"code": "no-key", "provider": "gemini",
                                                 "detail": "Add a Gemini key in Settings to start this run."}
    assert cloud.get("/api/jobs").json() == [] and not seen
    assert cloud.post("/api/jobs", json={"book_id": book["id"], "config": {"provider": "nope"}}).status_code == 400

    cloud.put("/api/providers/gemini", json={"key": "good-key-123"})
    job = cloud.post("/api/jobs", json={"book_id": book["id"], "config": {
        "provider": "gemini", "model": "gemini-2.5-flash-lite", "chunk_words": 5000}}).json()
    done = wait_for(cloud, job["id"], {"done", "failed"})
    assert done["status"] == "done", done["error"]
    assert seen["kind"] == "OpenAICompatible" and seen["key"] == "good-key-123"
    events = (tmp_path / "data" / "jobs" / f"{job['id']}.events.jsonl").read_text()
    assert events and "good-key-123" not in json.dumps(cloud.get(f"/api/jobs/{job['id']}?finished=all").json()) + events


def test_descriptions_use_the_cheap_model_of_a_configured_provider(cloud, tmp_path, monkeypatch):
    picked = []
    real_make = llm.make
    monkeypatch.setattr(llm, "make", lambda provider, model=None, **kw: picked.append((provider, model)) or cloud.fake)
    # no cloud provider: nothing
    book = upload(cloud, tmp_path)
    j = cloud.post("/api/jobs", json={"book_id": book["id"], "config": {"chunk_words": 5000}}).json()
    assert wait_for(cloud, j["id"], {"done", "failed"})["report"]["portraits"] == {"skipped": "no cloud key"}
    # only OpenAI configured, run on the local model: OpenAI's cheap model writes them
    cloud.put("/api/providers/openai", json={"key": "good-key-123"})
    picked.clear()
    j = cloud.post("/api/jobs", json={"book_id": book["id"], "config": {"chunk_words": 5000}}).json()
    wait_for(cloud, j["id"], {"done", "failed"})
    assert ("openai", llm.PROVIDERS["openai"]["cheap"]) in picked
    # a run on Gemini writes them with Gemini even though OpenAI comes first
    cloud.put("/api/providers/gemini", json={"key": "good-key-123"})
    picked.clear()
    j = cloud.post("/api/jobs", json={"book_id": book["id"], "config": {"provider": "gemini", "chunk_words": 5000}}).json()
    wait_for(cloud, j["id"], {"done", "failed"})
    assert picked[-1] == ("gemini", llm.PROVIDERS["gemini"]["cheap"])
    monkeypatch.setattr(llm, "make", real_make)


def test_checker_prefers_claude_then_the_first_configured_provider(tmp_path, monkeypatch):
    from lorekeeper.web.jobs import JobManager
    for p in llm.PROVIDERS.values():
        monkeypatch.delenv(p["key_env"], raising=False)
    have = {"openai": "k1", "gemini": "k2"}
    made = []
    monkeypatch.setattr(llm, "make", lambda provider, model=None, **kw: made.append((provider, model)) or object())
    from lorekeeper.web.jobs import BookStore
    mgr = JobManager(tmp_path / "jobs", BookStore(tmp_path / "b"), tmp_path / "i", "http://127.0.0.1:9", keys=have.get)
    assert mgr.configured() == ["openai", "gemini"]
    assert mgr.cheap_model("gemini") is not None and made[-1] == ("gemini", "gemini-2.5-flash")
    have["claude"] = "k0"
    mgr.cheap_model(None)
    assert made[-1] == ("claude", "claude-haiku-5-5")


def test_a_run_never_remerges_pairs_a_person_separated(client, tmp_path, monkeypatch):
    """Options.distinct is filled from the catalog's "not the same" pairs for the run's series."""
    from lorekeeper import generate
    seen = {}
    real_run = generate.run

    def spy(book, model, opts, *a, **kw):
        seen["distinct"] = set(opts.distinct)
        return real_run(book, model, opts, *a, **kw)
    monkeypatch.setattr(generate, "run", spy)
    state = tmp_path / "data" / "library.json"
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps({"distinct": {"series:the-keepers": [["a", "b"]]}, "defaults": {}, "series": {}, "links": {}}))
    book = upload(client, tmp_path)
    job = client.post("/api/jobs", json={"book_id": book["id"], "config": {
        "chunk_words": 5000, "series_id": "the-keepers", "book_key": "one"}}).json()
    wait_for(client, job["id"], {"done", "failed"})
    assert seen["distinct"] == {frozenset(("a", "b"))}
    # a build outside any series reads the group of its own index file
    job = client.post("/api/jobs", json={"book_id": book["id"], "config": {"chunk_words": 5000}}).json()
    wait_for(client, job["id"], {"done", "failed"})
    assert seen["distinct"] == set()


def test_app_files_are_revalidated(client):
    """After an upgrade a browser must not mix cached scripts and styles from the old version."""
    for path in ("/", "/static/js/app.js", "/static/css/base.css", "/css/base.css"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert r.headers["cache-control"] == "no-cache", path
    etag = client.get("/static/css/base.css").headers["etag"]
    assert client.get("/static/css/base.css", headers={"If-None-Match": etag}).status_code == 304


# ---- book kind (issue #13, phase 1) -----------------------------------------------------------

def stamp_kind(monkeypatch, kind=None):
    """Spy on generate.run: remember the Options it got and stamp `kind` on the index it wrote
    (the generator itself does that for real; this keeps the web layer's tests independent of it)."""
    seen = []
    real = web_jobs.generate.run

    def run(book, model, opts, book_path, out, **kw):
        seen.append(getattr(opts, "book_kind", "unset"))
        report = real(book, model, opts, book_path, out, **kw)
        if kind:
            d = json.loads(Path(out).read_text())
            d["bookKind"] = kind
            Path(out).write_text(json.dumps(d))
        return report
    monkeypatch.setattr(web_jobs.generate, "run", run)
    return seen


def test_a_book_reports_its_detected_kind_without_a_model(client, tmp_path):
    book = upload(client, tmp_path)
    assert set(book["bookKind"]) == {"detected", "basis", "why"}
    assert book["bookKind"]["detected"] == "fiction"
    assert book["bookKind"]["basis"] in ("subjects", "structure", "default")
    entry = next(e for e in client.get("/api/catalog?build=1").json()["books"] if e["localId"] == book["id"])
    assert entry["bookKind"] == book["bookKind"]
    assert client.get(f"/api/catalog/books/{entry['key']}?build=1").json()["bookKind"] == book["bookKind"]


def test_job_config_book_kind_reaches_the_options(client, tmp_path, monkeypatch):
    seen = stamp_kind(monkeypatch, "non-fiction")
    book = upload(client, tmp_path)
    for config in ({"chunk_words": 5000}, {"chunk_words": 5000, "book_kind": "auto"},
                   {"chunk_words": 5000, "book_kind": "self-help"}):
        job = client.post("/api/jobs", json={"book_id": book["id"], "config": config}).json()
        assert wait_for(client, job["id"], {"done", "failed"})["status"] == "done"
    assert seen == [None, None, "self-help"]


def test_library_entries_and_versions_carry_the_index_kind(client, tmp_path, monkeypatch):
    stamp_kind(monkeypatch, "non-fiction")
    book = upload(client, tmp_path)
    job = client.post("/api/jobs", json={"book_id": book["id"], "config": {"chunk_words": 5000}}).json()
    assert wait_for(client, job["id"], {"done", "failed"})["status"] == "done"
    lib = client.get("/api/library").json()
    assert [i["bookKind"] for i in lib["indexes"]] == ["non-fiction"]
    entry = next(e for e in client.get("/api/catalog").json()["books"] if e["localId"] == book["id"])
    assert [v["bookKind"] for v in entry["versions"]] == ["non-fiction"]


def test_an_index_without_a_kind_reads_null(client, tmp_path, monkeypatch):
    stamp_kind(monkeypatch, None)
    book = upload(client, tmp_path)
    job = client.post("/api/jobs", json={"book_id": book["id"], "config": {"chunk_words": 5000}}).json()
    assert wait_for(client, job["id"], {"done", "failed"})["status"] == "done"
    doc = client.get("/api/library").json()["indexes"][0]
    assert doc["bookKind"] is None or doc["bookKind"] == "fiction"   # the generator may stamp it itself


def series_manifest_after(client, tmp_path, monkeypatch, kinds, books=2):
    """Build books of one series, each stamped with the next of `kinds`; the manifest the last run wrote."""
    it = iter(kinds)
    real = web_jobs.generate.run

    def run(book, model, opts, book_path, out, **kw):
        report = real(book, model, opts, book_path, out, **kw)
        d = json.loads(Path(out).read_text())
        k = next(it)
        if k:
            d["bookKind"] = k
        else:
            d.pop("bookKind", None)
        Path(out).write_text(json.dumps(d))
        return report
    monkeypatch.setattr(web_jobs.generate, "run", run)
    ups = []
    for i, title in enumerate(["Lights One", "Lights Two"][:books], 1):
        meta = f'<meta name="calibre:series" content="Lights"/><meta name="calibre:series_index" content="{i}"/>'
        path = make_epub(tmp_path / f"b{i}.epub", title=title, series_meta=meta,
                         ch1=[f"Book {i}: Ezra Pike kept the old harbour light alone for twenty winters, and the sea took notice."] * 3)
        ups.append(client.post("/api/books", files={"file": (f"b{i}.epub", path.read_bytes())}).json())
    for up in ups[:len(kinds)]:   # the rest are in the series but never built
        job = client.post("/api/jobs", json={"config": {"catalog_key": f"up:{up['id']}", "chunk_words": 5000}}).json()
        assert wait_for(client, job["id"], {"done", "failed"})["status"] == "done"
    return json.loads((tmp_path / "data" / "indexes" / "lights.series.json").read_text())


def test_series_manifest_has_the_kind_only_when_every_book_agrees(client, tmp_path, monkeypatch):
    assert series_manifest_after(client, tmp_path, monkeypatch, ["self-help", "self-help"])["bookKind"] == "self-help"


def test_series_manifest_omits_a_mixed_or_missing_kind(client, tmp_path, monkeypatch):
    assert "bookKind" not in series_manifest_after(client, tmp_path, monkeypatch, ["fiction", "non-fiction"])


def test_series_manifest_omits_the_kind_while_a_book_has_no_index_yet(client, tmp_path, monkeypatch):
    assert "bookKind" not in series_manifest_after(client, tmp_path, monkeypatch, ["fiction"])


def test_job_book_kind_is_checked_at_submit(client, tmp_path):
    book = upload(client, tmp_path)
    for bad in (5, ["fiction"], "", "  ", {"a": 1}, True):
        r = client.post("/api/jobs", json={"book_id": book["id"], "config": {"book_kind": bad}})
        assert r.status_code == 422, bad
        assert "book_kind" in r.json()["detail"]
    assert client.get("/api/jobs").json() == []
    for ok in ("auto", "non-fiction", None):
        r = client.post("/api/jobs", json={"book_id": book["id"], "config": {"book_kind": ok, "chunk_words": 5000}})
        assert r.status_code == 200, ok
        wait_for(client, r.json()["id"], {"done", "failed"})


def test_catalog_build_checks_the_config_like_jobs_do(client, tmp_path):
    book = upload(client, tmp_path)
    keys = [f"up:{book['id']}"]
    for config, status in (({"book_kind": 5}, 422), ({"book_kind": ""}, 422), ({"book_kind": ["x"]}, 422),
                           ({"provider": "nope"}, 400)):
        r = client.post("/api/catalog/build", json={"keys": keys, "config": config})
        assert r.status_code == status, config
        r2 = client.post("/api/jobs", json={"book_id": book["id"], "config": config})
        assert r2.status_code == status, config
    assert client.get("/api/jobs").json() == []
    r = client.post("/api/catalog/build", json={"keys": keys, "config": {"book_kind": "auto", "chunk_words": 5000}})
    assert r.status_code == 200
    wait_for(client, r.json()["jobs"][0]["id"], {"done", "failed"})


def test_job_book_kind_is_stored_stripped(client, tmp_path):
    book = upload(client, tmp_path)
    job = client.post("/api/jobs", json={"book_id": book["id"], "config": {"book_kind": "  fiction ", "chunk_words": 5000}}).json()
    assert job["config"]["book_kind"] == "fiction"
    wait_for(client, job["id"], {"done", "failed"})
    r = client.post("/api/catalog/build", json={"keys": [f"up:{book['id']}"], "config": {"book_kind": " non-fiction\n", "chunk_words": 5000}})
    assert r.json()["jobs"][0]["config"]["book_kind"] == "non-fiction"
    wait_for(client, r.json()["jobs"][0]["id"], {"done", "failed"})


def test_a_manifest_failure_after_a_run_does_not_spoil_the_edits_result(client, tmp_path, monkeypatch):
    from lorekeeper.web.catalog import Catalog
    real = Catalog.series_manifest
    calls = []

    def flaky(self, series_id):
        calls.append(series_id)
        if len(calls) > 1:   # the first call is the one at submit
            raise OSError("disk full")
        return real(self, series_id)
    monkeypatch.setattr(Catalog, "series_manifest", flaky)
    meta = '<meta name="calibre:series" content="Lights"/><meta name="calibre:series_index" content="1"/>'
    path = make_epub(tmp_path / "s.epub", title="Lights One", series_meta=meta)
    up = client.post("/api/books", files={"file": ("s.epub", path.read_bytes())}).json()
    job = client.post("/api/jobs", json={"config": {"catalog_key": f"up:{up['id']}", "chunk_words": 5000}}).json()
    done = wait_for(client, job["id"], {"done", "failed"})
    assert done["status"] == "done"
    assert len(calls) >= 2
    assert not done["report"]["edits"].get("failed")
    assert "series manifest: not refreshed" in "".join(p.read_text() for p in (tmp_path / "data").rglob(f"*{job['id']}*events*"))



def test_chunk_mode_is_checked_kept_and_reaches_the_generator(client, tmp_path, monkeypatch):
    book = upload(client, tmp_path)
    for bad in ("chapters", 5, ["chapter"]):
        r = client.post("/api/jobs", json={"book_id": book["id"], "config": {"chunk_mode": bad}})
        assert r.status_code == 422 and "chunk_mode" in r.json()["detail"], bad
    seen = []
    real = generate.Generator.__init__

    def spy(self, *a, **kw):
        real(self, *a, **kw)
        seen.append((self.opts.chunk_mode, self.opts.max_part_words))
    monkeypatch.setattr(generate.Generator, "__init__", spy)
    for config, want in (({"chunk_mode": "chapter"}, "chapter"), ({"chunk_mode": "words"}, "words"), ({}, "words")):
        r = client.post("/api/jobs", json={"book_id": book["id"], "config": {**config, "chunk_words": 5000}})
        assert r.status_code == 200
        assert r.json()["config"].get("chunk_mode") == config.get("chunk_mode")
        wait_for(client, r.json()["id"], {"done", "failed"})
        assert seen[-1][0] == want
    assert seen[0][1] == generate.max_part_words("ollama", 16384)


def test_a_config_without_chunk_mode_plans_words_parts_on_a_cloud_provider(client, tmp_path, monkeypatch):
    # Old configs and API callers (and a run resumed after an upgrade) keep word-mode parts.
    book = upload(client, tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    seen = []
    real = generate.Generator.__init__

    def spy(self, *a, **kw):
        real(self, *a, **kw)
        seen.append(self.opts.chunk_mode)
    monkeypatch.setattr(generate.Generator, "__init__", spy)
    r = client.post("/api/jobs", json={"book_id": book["id"], "config": {"provider": "claude", "chunk_words": 5000}})
    if r.status_code != 200:
        pytest.skip(f"cloud job not creatable here: {r.text}")
    wait_for(client, r.json()["id"], {"done", "failed"})
    assert "chunk_mode" not in r.json()["config"]
    assert seen and seen[-1] == "words"
    assert generate.default_chunk_mode("claude") == "chapter"


def _cloud_app(tmp_path, monkeypatch, describer):
    from lorekeeper.web.secrets import SecretStore
    monkeypatch.setattr(llm, "Ollama", lambda **kw: SlowFake())
    describer.fake = SlowFake()
    monkeypatch.setattr(llm, "Claude", describer)
    (tmp_path / "data").mkdir(exist_ok=True)
    SecretStore(tmp_path / "data" / "secrets.json").set("anthropic_api_key", "sk-test")
    return web_app.create_app(tmp_path / "data", [], [], ollama_url="http://127.0.0.1:9", allowed_hosts=("testserver",), auth=False)


class _ArcWriter:
    usage = llm.Usage()
    cancel = None

    def __init__(self, **kw):
        pass

    fake = None
    name = "claude-haiku-5-5"

    def complete(self, system, prompt, schema, prefix=None):
        if "text" not in schema.get("properties", {}):
            return self.fake.complete(system, prompt, schema, prefix)   # the build itself: scripted
        return {"text": "A lighthouse keeper who tends the lamp."}


def test_finished_runs_end_with_the_book_arcs_stage(tmp_path, monkeypatch):
    from lorekeeper.web import jobs as jobs_mod
    called = []

    def fake_arcs(docs, model, log=print, prior=(), progress=None):
        d, _ = docs[0]
        called.append(len(prior))
        progress(1, 1)
        ent = d["entities"][0]
        ent["facets"].append({"id": f"{d['entities'][0]['id']}.arc-1", "kind": "arc", "from": ent["from"], "basis": "stated",
                              "evidence": [ent["from"]], "text": "Arrives at the lighthouse and meets the keeper."})
        return {"arcs": 1}
    monkeypatch.setattr(jobs_mod.book_arcs, "arcs", fake_arcs)
    app = _cloud_app(tmp_path, monkeypatch, _ArcWriter)
    with TestClient(app, headers={"X-Lorekeeper": "1"}) as c:
        book = upload(c, tmp_path)
        job = c.post("/api/jobs", json={"book_id": book["id"], "config": {"provider": "claude", "chunk_words": 5000}}).json()
        done = wait_for(c, job["id"], {"done", "failed"})
        events = (tmp_path / "data" / "jobs" / f"{job['id']}.events.jsonl").read_text()
    assert done["status"] == "done", done["error"]
    assert done["report"]["arcs"]["arcs"] == 1 and called == [0]
    assert events.index('"phase": "portraits"') < events.index('"phase": "arcs"') < events.rindex('"type": "done"')
    doc = json.loads(Path(done["output"]).read_text())
    assert [f["kind"] for e in doc["entities"] for f in e["facets"] if f.get("kind") == "arc"] == ["arc"]


def test_a_failing_arcs_stage_keeps_the_index(tmp_path, monkeypatch):
    from lorekeeper.web import jobs as jobs_mod

    def boom(*a, **kw):
        raise RuntimeError("model fell over")
    monkeypatch.setattr(jobs_mod.book_arcs, "arcs", boom)
    app = _cloud_app(tmp_path, monkeypatch, _ArcWriter)
    with TestClient(app, headers={"X-Lorekeeper": "1"}) as c:
        book = upload(c, tmp_path)
        job = c.post("/api/jobs", json={"book_id": book["id"], "config": {"provider": "claude", "chunk_words": 5000}}).json()
        done = wait_for(c, job["id"], {"done", "failed"})
    assert done["status"] == "done"
    assert "model fell over" in done["report"]["arcs"]["failed"]
    assert json.loads(Path(done["output"]).read_text())["entities"]


def test_without_a_cloud_key_book_arcs_are_skipped(client, tmp_path):
    book = upload(client, tmp_path)
    job = client.post("/api/jobs", json={"book_id": book["id"], "config": {"chunk_words": 5000}}).json()
    assert wait_for(client, job["id"], {"done", "failed"})["report"]["arcs"] == {"skipped": "local run"}


def test_arcs_get_the_earlier_books_as_prior(tmp_path, monkeypatch):
    from lorekeeper.web import jobs as jobs_mod
    seen = []

    def spy(docs, model, log=print, prior=(), progress=None):
        d, _ = docs[0]
        seen.append({"title": d["work"]["title"], "prior": [p["work"]["title"] for p in prior],
                     "events": [e["id"] for e in d.get("events", [])]})
        return {"arcs": 0}
    monkeypatch.setattr(jobs_mod.book_arcs, "arcs", spy)
    app = _cloud_app(tmp_path, monkeypatch, _ArcWriter)
    with TestClient(app, headers={"X-Lorekeeper": "1"}) as c:
        ups = []
        for i, title in enumerate(["Lights One", "Lights Two"], 1):
            meta = f'<meta name="calibre:series" content="Lights"/><meta name="calibre:series_index" content="{i}"/>'
            path = make_epub(tmp_path / f"b{i}.epub", title=title, series_meta=meta,
                             ch1=[f"Book {i}: Ezra Pike kept the old harbour light alone for twenty winters, and the sea took notice."] * 3)
            ups.append(c.post("/api/books", files={"file": (f"b{i}.epub", path.read_bytes())}).json())
        for up in ups:
            job = c.post("/api/jobs", json={"config": {"catalog_key": f"up:{up['id']}", "provider": "claude", "chunk_words": 5000}}).json()
            assert wait_for(c, job["id"], {"done", "failed"})["status"] == "done"
        assert seen[0]["prior"] == [] and len(seen[1]["prior"]) == 1 and seen[1]["prior"][0] != seen[1]["title"]


def test_arcs_are_written_after_recorded_edits_are_applied(tmp_path, monkeypatch):
    from lorekeeper.web import jobs as jobs_mod
    order = []
    monkeypatch.setattr(jobs_mod.book_arcs, "arcs", lambda *a, **kw: order.append("arcs") or {"arcs": 0})
    real = jobs_mod.JobManager._reapply_edits
    monkeypatch.setattr(jobs_mod.JobManager, "_reapply_edits", lambda self, job: order.append("edits") or real(self, job))
    app = _cloud_app(tmp_path, monkeypatch, _ArcWriter)
    with TestClient(app, headers={"X-Lorekeeper": "1"}) as c:
        book = upload(c, tmp_path)
        job = c.post("/api/jobs", json={"book_id": book["id"], "config": {"provider": "claude", "chunk_words": 5000}}).json()
        assert wait_for(c, job["id"], {"done", "failed"})["status"] == "done"
    assert order == ["edits", "arcs"]


def test_a_failing_arcs_stage_leaves_the_file_untouched(tmp_path, monkeypatch):
    from lorekeeper.web import jobs as jobs_mod

    def boom(docs, *a, **kw):
        docs[0][0]["entities"].clear()   # half-way through, then it fails
        raise RuntimeError("model fell over")
    monkeypatch.setattr(jobs_mod.book_arcs, "arcs", boom)
    app = _cloud_app(tmp_path, monkeypatch, _ArcWriter)
    before = {}
    real = jobs_mod.JobManager._arcs

    def snap(self, job, book, prior, flag):
        before["bytes"] = Path(job.output).read_bytes()
        return real(self, job, book, prior, flag)
    monkeypatch.setattr(jobs_mod.JobManager, "_arcs", snap)
    with TestClient(app, headers={"X-Lorekeeper": "1"}) as c:
        book = upload(c, tmp_path)
        job = c.post("/api/jobs", json={"book_id": book["id"], "config": {"provider": "claude", "chunk_words": 5000}}).json()
        done = wait_for(c, job["id"], {"done", "failed"})
    assert done["status"] == "done" and "failed" in done["report"]["arcs"]
    assert Path(done["output"]).read_bytes() == before["bytes"]


def test_a_model_that_cannot_be_built_does_not_fail_the_run(tmp_path, monkeypatch):
    from lorekeeper.web import jobs as jobs_mod
    app = _cloud_app(tmp_path, monkeypatch, _ArcWriter)
    n = []
    real = jobs_mod.JobManager.cheap_model

    def cheap(self, provider):
        n.append(1)
        raise ImportError("anthropic is not installed")
    monkeypatch.setattr(jobs_mod.JobManager, "cheap_model", cheap)
    with TestClient(app, headers={"X-Lorekeeper": "1"}) as c:
        book = upload(c, tmp_path)
        job = c.post("/api/jobs", json={"book_id": book["id"], "config": {"provider": "claude", "chunk_words": 5000}}).json()
        done = wait_for(c, job["id"], {"done", "failed"})
    assert done["status"] == "done", done["error"]
    assert "not installed" in done["report"]["arcs"]["failed"] and "not installed" in done["report"]["portraits"]["failed"]
    assert len(n) == 2


def test_a_local_run_skips_book_arcs_even_with_a_cloud_key(tmp_path, monkeypatch):
    from lorekeeper.web import jobs as jobs_mod
    called = []
    monkeypatch.setattr(jobs_mod.book_arcs, "arcs", lambda *a, **kw: called.append(1) or {"arcs": 0})
    app = _cloud_app(tmp_path, monkeypatch, _ArcWriter)
    with TestClient(app, headers={"X-Lorekeeper": "1"}) as c:
        book = upload(c, tmp_path)
        job = c.post("/api/jobs", json={"book_id": book["id"], "config": {"chunk_words": 5000}}).json()
        done = wait_for(c, job["id"], {"done", "failed"})
    assert done["report"]["arcs"] == {"skipped": "local run"} and not called


def test_arcs_only_fail_on_errors_they_introduce(tmp_path, monkeypatch):
    from lorekeeper import validate as v
    from lorekeeper.web import jobs as jobs_mod
    real = v.check_index
    state = {"broken": True}

    def check(d, *a, **kw):   # the index already had one error before the stage
        out = list(real(d, *a, **kw))
        if state["broken"]:
            out.append(v.Issue("error", "index", "already broken"))
        return out
    monkeypatch.setattr(jobs_mod.validate, "check_index", check)
    monkeypatch.setattr(jobs_mod.book_arcs, "arcs", lambda *a, **kw: {"arcs": 0})
    app = _cloud_app(tmp_path, monkeypatch, _ArcWriter)
    with TestClient(app, headers={"X-Lorekeeper": "1"}) as c:
        book = upload(c, tmp_path)
        job = c.post("/api/jobs", json={"book_id": book["id"], "config": {"provider": "claude", "chunk_words": 5000}}).json()
        done = wait_for(c, job["id"], {"done", "failed"})
    assert done["report"]["arcs"].get("arcs") == 0, done["report"]["arcs"]


def test_duplicates_are_computed_once_until_a_file_or_distinct_pair_changes(client, tmp_path, monkeypatch):
    from lorekeeper import merge
    from .test_merge import _ent, _index
    ix = _index([_ent("dior", ["Dior"], "a1", facets=[("a1", "A thief.")]),
                 _ent("dior-lachance", ["Dior LaChance"], "a3", facets=[("a3", "Gives a full name.")])])
    path = tmp_path / "data" / "indexes" / "b.lore.json"
    path.write_text(json.dumps(ix))
    key = "generated--b.lore"
    calls = []
    real = merge.candidates
    monkeypatch.setattr(merge, "candidates", lambda *a, **k: calls.append(1) or real(*a, **k))
    first = client.get(f"/api/library/{key}/duplicates").json()
    second = client.get(f"/api/library/{key}/duplicates").json()
    assert len(calls) == 1 and first["pairs"] == second["pairs"]
    # a changed file is picked up
    ix["entities"].append(_ent("chloe", ["Chloe"]))
    ix["entities"].append(_ent("chloe-sauvage", ["Chloe Sauvage"], "a2"))
    path.write_text(json.dumps(ix))
    pairs = client.get(f"/api/library/{key}/duplicates").json()["pairs"]
    assert len(calls) == 2 and {(p["keep"], p["drop"]) for p in pairs} == {("dior", "dior-lachance"), ("chloe", "chloe-sauvage")}
    # so is a new "not the same" pair
    client.post(f"/api/library/{key}/distinct", json={"a": "chloe", "b": "chloe-sauvage"})
    pairs = client.get(f"/api/library/{key}/duplicates").json()["pairs"]
    assert len(calls) == 3 and {(p["keep"], p["drop"]) for p in pairs} == {("dior", "dior-lachance")}


def test_edition_is_parsed_once_per_file_version(client, tmp_path, monkeypatch):
    from lorekeeper.web import app as appmod
    meta = upload(client, tmp_path)
    real = appmod.epub.blocks
    calls = []
    monkeypatch.setattr(appmod.epub, "blocks", lambda p: calls.append(1) or real(p))
    h = meta["textHash"] if "textHash" in meta else None
    assert h, meta
    a = client.get(f"/api/editions/{h}").json()
    n = len(calls)
    b = client.get(f"/api/editions/{h}").json()
    assert a == b and a["blockWords"] and len(calls) == n


def test_a_file_rewritten_during_the_computation_is_never_served_stale(client, tmp_path, monkeypatch):
    from lorekeeper import merge
    from .test_merge import _ent, _index
    a = _index([_ent("dior", ["Dior"], "a1", facets=[("a1", "A thief.")]),
                _ent("dior-lachance", ["Dior LaChance"], "a3", facets=[("a3", "Gives a full name.")])])
    b = _index([_ent("chloe", ["Chloe"]), _ent("chloe-sauvage", ["Chloe Sauvage"], "a2")])
    path = tmp_path / "data" / "indexes" / "b.lore.json"
    path.write_text(json.dumps(a))
    key = "generated--b.lore"
    real = merge.candidates
    once = []

    import shutil
    keep = tmp_path / "a-original.json"
    shutil.copy2(path, keep)   # the original bytes with their metadata, as an undo snapshot has them

    def racing(docs, distinct):
        if not once:   # the file is replaced after it was read and before the result is computed
            once.append(1)
            path.write_text(json.dumps(b))
        return real(docs, distinct)
    monkeypatch.setattr(merge, "candidates", racing)
    first = client.get(f"/api/library/{key}/duplicates").json()["pairs"]
    assert {(p["keep"], p["drop"]) for p in first} == {("dior", "dior-lachance")}   # computed from what it read
    second = client.get(f"/api/library/{key}/duplicates").json()["pairs"]
    assert {(p["keep"], p["drop"]) for p in second} == {("chloe", "chloe-sauvage")}
    shutil.copy2(keep, path)   # an undo puts the first bytes back, old mtime and all
    third = client.get(f"/api/library/{key}/duplicates").json()["pairs"]
    assert {(p["keep"], p["drop"]) for p in third} == {("dior", "dior-lachance")}


def test_edition_cache_notices_a_changed_epub(client, tmp_path):
    import os
    upload(client, tmp_path)
    from lorekeeper.web import app as appmod
    lib = appmod.Library.__new__(appmod.Library)
    lib._described = {}
    stored = next((tmp_path / "data" / "books").rglob("*.epub"))
    first = lib.describe_edition(stored)
    assert lib.describe_edition(stored) == first
    make_epub(tmp_path / "n.epub", title="Another", ch1=["A brand new first paragraph, long enough to count as text here.",
                                                         "And a second paragraph so this book differs from before."])
    stored.write_bytes((tmp_path / "n.epub").read_bytes())
    os.utime(stored, ns=(1, 1))
    changed = lib.describe_edition(stored)
    assert changed["title"] == "Another" and changed["textHash"] != first["textHash"]


def _lib_with(tmp_path, files):
    from lorekeeper.web import app as appmod
    from .test_merge import _index
    dirs = {}
    for (label, name), series in files.items():
        d = dirs.setdefault(label, tmp_path / label)
        d.mkdir(exist_ok=True)
        ix = _index([])
        ix["id"] = name
        if series:
            ix["series"] = {"id": series, "book": name}
        (d / f"{name}.lore.json").write_text(json.dumps(ix))
    return appmod.Library(list(dirs.items()), [])


def test_summary_marks_which_indexes_can_be_edited(tmp_path):
    lib = _lib_with(tmp_path, {("generated", "solo"): None, ("community", "theirs"): None,
                               ("generated", "s1"): "all-mine", ("generated", "s2"): "all-mine",
                               ("generated", "m1"): "mixed", ("community", "m2"): "mixed"})
    w = {i["id"]: i["writable"] for i in lib.summary()["indexes"]}
    assert w == {"solo": True, "theirs": False, "s1": True, "s2": True, "m1": False, "m2": False}


def test_get_reads_only_the_one_file(tmp_path, monkeypatch):
    lib = _lib_with(tmp_path, {("generated", "a"): None, ("generated", "b"): None, ("generated", "c"): None})
    read = []
    real = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: read.append(self.name) or real(self))
    item = lib.get("generated--b.lore")
    assert item["doc"]["id"] == "b" and read == ["b.lore.json"]
    assert lib.get("generated--nope") is None
    assert {k: v["stamp"] for k, v in lib.scan().items()}["generated--b.lore"] == item["stamp"]


def test_edition_is_parsed_once_and_gone_files_are_dropped(client, tmp_path, monkeypatch):
    from lorekeeper.web import app as appmod
    from lorekeeper.web.jobs import describe
    from lorekeeper import epub
    upload(client, tmp_path)
    stored = next((tmp_path / "data" / "books").rglob("*.epub"))
    lib = appmod.Library([], [])
    calls = []
    real = epub.read
    monkeypatch.setattr(appmod.epub, "read", lambda p: calls.append(1) or real(p))
    got = lib.describe_edition(stored)
    assert len(calls) == 1
    expected = {**describe(stored), "blockWords": [len(b.words) for b in real(stored).blocks]}
    assert got == expected
    other = tmp_path / "other.epub"
    make_epub(other, title="Other")
    lib.describe_edition(other)
    other.unlink()
    lib.describe_edition(stored.with_name(stored.name))   # a hit
    third = tmp_path / "third.epub"
    make_epub(third, title="Third", ch1=["Another first paragraph, long enough to count as text here.", "And a second paragraph for it."])
    lib.describe_edition(third)
    assert set(lib._described) == {stored, third}


def test_unknown_page_is_html_404_for_browsers_only(tmp_path):
    app = web_app.create_app(tmp_path / "data", [], [], ollama_url="http://127.0.0.1:9",
                             allowed_hosts=("testserver",), auth=False)
    with TestClient(app) as c:
        r = c.get("/definitely-not-a-page", headers={"Accept": "text/html,application/xhtml+xml"})
        assert r.status_code == 404 and r.headers["content-type"].startswith("text/html")
        assert 'href="/"' in r.text and 'href="/docs/"' in r.text and "/definitely-not-a-page" in r.text
        assert "/css/base.css" in r.text
        r = c.get("/<script>alert(1)</script>", headers={"Accept": "text/html"})
        assert r.status_code == 404 and "<script>alert" not in r.text and "&lt;script&gt;" in r.text
        r = c.get("/definitely-not-a-page", headers={"Accept": "application/json"})
        assert r.status_code == 404 and r.json() == {"detail": "Not Found"}
        for path in ("/api/nope", "/v0/nope", "/docs/nope.html", "/static/nope.js"):
            r = c.get(path, headers={"Accept": "text/html"})
            assert r.status_code == 404 and not r.headers["content-type"].startswith("text/html"), path
