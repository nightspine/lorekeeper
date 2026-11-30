"""A run never fails for a missing key: Start and Resume refuse it up front with 409 `no-key` and a plain sentence, leaving
the run as it was, and a run that reaches the worker without its key (removed while queued, a resume at start-up) ends
stopped, resumable, with one plain log line. Fake keys only; no model is ever called."""

import json
import time

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from lorekeeper import llm  # noqa: E402
from lorekeeper.web import app as web_app  # noqa: E402
from lorekeeper.web import jobs as jobs_mod  # noqa: E402
from lorekeeper.web.jobs import Job, MissingKey  # noqa: E402

from .test_generate import FakeLLM  # noqa: E402
from .test_web import upload, wait_for  # noqa: E402

EXCEPTION_NAME = ("ValueError", "MissingKey", "RuntimeError", "Error:")


@pytest.fixture
def client(tmp_path, monkeypatch):
    for p in llm.PROVIDERS.values():
        monkeypatch.delenv(p["key_env"], raising=False)
    for v in ("CUSTOM_BASE_URL", "CUSTOM_MODEL", "GOOGLE_API_KEY"):
        monkeypatch.delenv(v, raising=False)
    fake = FakeLLM()
    monkeypatch.setattr(llm, "Ollama", lambda **kw: fake)
    monkeypatch.setattr(llm, "make", lambda *a, **kw: fake)     # never a real backend, even with a fake key
    app = web_app.create_app(tmp_path / "data", [], [], ollama_url="http://127.0.0.1:9",
                             allowed_hosts=("testserver",), auth=False)
    with TestClient(app, headers={"X-Lorekeeper": "1"}) as c:
        c.jobs, c.data = app.state.jobs, tmp_path / "data"
        yield c


def put_job(c, status="stopped", kind="index", **config) -> Job:
    """A run record as the manager keeps one, without going through Start (which would refuse it now)."""
    job = Job(id=f"j{len(c.jobs.jobs):011d}", book_id="0" * 16, book_title="Lighthouse", kind=kind,
              config=config, output=str(c.data / "indexes" / "x.lore.json"), status=status)
    c.jobs.jobs[job.id] = job
    c.jobs.events[job.id] = []
    c.jobs._save(job)
    return job


def events(c, job_id):
    return list(c.jobs.events[job_id])


def no_exception_name(text: str) -> bool:
    return not any(w in (text or "") for w in EXCEPTION_NAME)


# ---- up front ----------------------------------------------------------------------------------

def test_resume_without_the_key_is_refused_and_the_run_stays_stopped(client):
    job = put_job(client, provider="claude", model="claude-haiku-5-5")
    before = client.get(f"/api/jobs/{job.id}?finished=all").json()
    r = client.post(f"/api/jobs/{job.id}/resume")
    assert r.status_code == 409
    assert r.json() == {"code": "no-key", "provider": "claude", "detail": "Add a Claude key in Settings to resume this run."}
    after = client.get(f"/api/jobs/{job.id}?finished=all").json()
    assert after == before and after["status"] == "stopped" and after["error"] is None
    assert events(client, job.id) == []


def test_resume_with_the_key_queues_it(client, monkeypatch):
    job = put_job(client, provider="claude", model="claude-haiku-5-5")
    job.report = {"noKey": MissingKey("claude", "a Claude key").json("resume")}
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-fake")
    monkeypatch.setattr(jobs_mod.JobManager, "_run", lambda self, job: None)    # queued is all this test needs
    r = client.post(f"/api/jobs/{job.id}/resume")
    assert r.status_code == 200 and r.json()["status"] == "queued" and not (r.json()["report"] or {}).get("noKey")


def test_a_failed_run_without_the_key_keeps_its_error(client):
    job = put_job(client, status="failed", provider="openai")
    job.error = "ProviderError: OpenAI rejected this API key."
    r = client.post(f"/api/jobs/{job.id}/resume")
    assert r.status_code == 409 and r.json()["detail"] == "Add an OpenAI key in Settings to resume this run."
    j = client.get(f"/api/jobs/{job.id}?finished=all").json()
    assert j["status"] == "failed" and j["error"] == "ProviderError: OpenAI rejected this API key."


def test_an_ollama_run_needs_no_key(client, monkeypatch):
    job = put_job(client, provider="ollama")
    monkeypatch.setattr(jobs_mod.JobManager, "_run", lambda self, job: None)
    assert client.post(f"/api/jobs/{job.id}/resume").status_code == 200


def test_start_without_the_key_is_refused(client, tmp_path):
    book = upload(client, tmp_path)
    r = client.post("/api/jobs", json={"book_id": book["id"], "config": {"provider": "claude", "chunk_words": 5000}})
    assert r.status_code == 409
    assert r.json() == {"code": "no-key", "provider": "claude", "detail": "Add a Claude key in Settings to start this run."}
    assert client.get("/api/jobs").json() == []
    r = client.post("/api/jobs", json={"book_id": book["id"], "config": {"provider": "custom"}})
    assert r.status_code == 409 and r.json()["detail"] == "Add a custom server address in Settings to start this run."


def test_start_for_a_catalog_book_is_refused_before_the_book_is_fetched(client, monkeypatch):
    r = client.post("/api/jobs", json={"config": {"provider": "xai", "catalog_key": "bookorbit--1"}})
    assert r.status_code == 409 and r.json()["detail"] == "Add an xAI key in Settings to start this run."


def test_a_build_resumed_into_its_pictures_needs_an_image_key(client, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-fake")
    job = put_job(client, provider="claude", art={"style": "ink", "provider": None, "writer": None})
    job.progress = {"resumeFrom": "art"}
    r = client.post(f"/api/jobs/{job.id}/resume")
    assert r.status_code == 409 and r.json() == {"code": "no-key", "provider": None,
                                                 "detail": "Add a Gemini or OpenAI key in Settings to resume this run."}
    job.progress = {}       # a build that stopped before its pictures stage: the index is the run
    monkeypatch.setattr(jobs_mod.JobManager, "_run", lambda self, job: None)
    assert client.post(f"/api/jobs/{job.id}/resume").status_code == 200


def test_a_pictures_run_needs_its_image_key_and_a_text_model(client, monkeypatch):
    job = put_job(client, kind="art", art={"style": "ink", "provider": "gemini", "writer": None})
    r = client.post(f"/api/jobs/{job.id}/resume")
    assert r.status_code == 409 and r.json()["provider"] == "gemini"
    assert r.json()["detail"] == "Add a Gemini key in Settings to resume this run."
    monkeypatch.setenv("GEMINI_API_KEY", "g-fake")      # Gemini can write the prompts too, so this is enough
    monkeypatch.setattr(jobs_mod.JobManager, "_run_art", lambda self, job: None)
    assert client.post(f"/api/jobs/{job.id}/resume").status_code == 200
    job2 = put_job(client, kind="art", art={"style": "ink", "provider": "gemini",
                                            "writer": {"provider": "claude", "model": "claude-haiku-5-5"}})
    r = client.post(f"/api/jobs/{job2.id}/resume")
    assert r.status_code == 409 and r.json()["detail"] == "Add a Claude key in Settings to resume this run."


def test_a_pictures_run_without_a_text_model_is_refused(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g-fake")
    monkeypatch.setattr(jobs_mod.JobManager, "cheap_model", lambda self, provider=None: None)
    job = put_job(client, kind="art", art={"style": "ink", "provider": None, "writer": None})
    r = client.post(f"/api/jobs/{job.id}/resume")
    assert r.status_code == 409 and r.json()["detail"] == "Add a cloud model key in Settings to resume this run."


def test_a_previews_run_needs_an_image_key(client, monkeypatch):
    job = put_job(client, kind="previews", text_hash="a" * 64, providers=None)
    r = client.post(f"/api/jobs/{job.id}/resume")
    assert r.status_code == 409 and r.json()["detail"] == "Add a Gemini or OpenAI key in Settings to resume this run."
    job = put_job(client, kind="previews", text_hash="a" * 64, providers=["openai"])
    r = client.post(f"/api/jobs/{job.id}/resume")
    assert r.status_code == 409 and r.json()["provider"] == "openai"
    monkeypatch.setenv("OPENAI_API_KEY", "sk-fake")
    monkeypatch.setattr(jobs_mod.JobManager, "_run_previews", lambda self, job: None)
    assert client.post(f"/api/jobs/{job.id}/resume").status_code == 200


# ---- at run time -------------------------------------------------------------------------------

def stopped_plainly(c, job_id, provider, what):
    j = wait_for(c, job_id, {"stopped", "failed", "done"})
    assert j["status"] == "stopped" and j["error"] is None
    assert j["report"]["noKey"]["provider"] == provider and j["report"]["noKey"]["code"] == "no-key"
    for _ in range(200):    # the status is set before the events are emitted: wait for the stopped event itself
        evs = events(c, job_id)
        if evs and evs[-1]["type"] == "stopped":
            break
        time.sleep(0.01)
    lines = [e["line"] for e in evs if e["type"] == "log"]
    assert any(what in line and "Settings" in line for line in lines), lines
    assert evs[-1]["type"] == "stopped" and evs[-1]["reason"] == "no-key"
    assert all(e["type"] != "failed" for e in evs)
    assert all(no_exception_name(json.dumps(e)) for e in evs)
    return j


def queue(c, job):
    job.status = "queued"
    c.jobs._save(job)
    c.jobs.queue.put(job.id)


def test_a_queued_run_whose_key_went_ends_stopped(client):
    job = put_job(client, status="queued", provider="claude")
    queue(client, job)
    j = stopped_plainly(client, job.id, "claude", "a Claude key is not set up")
    assert j["report"]["noKey"]["detail"] == "Add a Claude key in Settings to resume this run."


def test_a_key_removed_after_the_worker_looked_still_ends_stopped(client, tmp_path, monkeypatch):
    """The worker's check passed, then the key went before the run built its model."""
    book = upload(client, tmp_path)
    job = put_job(client, status="queued", provider="claude")
    job.book_id = book["id"]
    real = jobs_mod.JobManager.missing_key
    monkeypatch.setattr(jobs_mod.JobManager, "missing_key", lambda self, *a, **kw: None)
    queue(client, job)
    stopped_plainly(client, job.id, "claude", "a Claude key is not set up")
    monkeypatch.setattr(jobs_mod.JobManager, "missing_key", real)


def test_queued_pictures_and_previews_runs_without_keys_end_stopped(client):
    art = put_job(client, status="queued", kind="art", art={"style": "ink", "provider": "gemini", "writer": None})
    queue(client, art)
    stopped_plainly(client, art.id, "gemini", "a Gemini key is not set up")
    pv = put_job(client, status="queued", kind="previews", text_hash="a" * 64)
    queue(client, pv)
    stopped_plainly(client, pv.id, None, "a Gemini or OpenAI key is not set up")


def test_a_pictures_run_whose_image_key_went_mid_way_ends_stopped(client, monkeypatch):
    """`_art` skips for want of an image key after the worker's check: a pictures run is then stopped, not done."""
    job = put_job(client, status="queued", kind="art", art={"style": "ink", "level": "main", "cap": 10})
    monkeypatch.setattr(jobs_mod.JobManager, "missing_key", lambda self, *a, **kw: None)
    monkeypatch.setattr(client.jobs, "art_inputs", lambda job: ({}, None, []))
    monkeypatch.setattr(jobs_mod.JobManager, "_art", lambda self, job, *a: {"skipped": "no image key"})
    queue(client, job)
    stopped_plainly(client, job.id, None, "a Gemini or OpenAI key is not set up")


def test_a_real_failure_stays_failed(client):
    job = put_job(client, status="queued", provider="ollama")      # its book is not in the store
    queue(client, job)
    assert wait_for(client, job.id, {"stopped", "failed", "done"})["status"] == "failed"


def test_an_older_no_key_failure_loads_as_stopped(tmp_path, monkeypatch):
    for p in llm.PROVIDERS.values():
        monkeypatch.delenv(p["key_env"], raising=False)
    root = tmp_path / "data" / "jobs"
    root.mkdir(parents=True)
    rec = {"id": "old000000001", "book_id": "0" * 16, "book_title": "Lighthouse", "config": {"provider": "claude"},
           "output": str(tmp_path / "x.lore.json"), "status": "failed", "created": time.time(),
           "error": "ValueError: No API key for Claude. Add one in Settings."}
    (root / "old000000001.json").write_text(json.dumps(rec))
    other = {**rec, "id": "old000000002", "error": "ValueError: unknown provider 'nope'"}
    (root / "old000000002.json").write_text(json.dumps(other))
    m = jobs_mod.JobManager(root, jobs_mod.BookStore(tmp_path / "books"), tmp_path / "idx", "http://127.0.0.1:9")
    j = m.jobs["old000000001"]
    assert j.status == "stopped" and j.error is None
    assert j.report["noKey"] == {"code": "no-key", "provider": "claude",
                                 "detail": "Add a Claude key in Settings to resume this run."}
    assert m.jobs["old000000002"].status == "failed"


# ---- round 2 -----------------------------------------------------------------------------------

def test_building_several_books_without_the_key_is_refused_before_any_book_is_fetched(client, monkeypatch):
    fetched = []
    monkeypatch.setattr(jobs_mod.JobManager, "submit", lambda self, *a, **kw: fetched.append(a))
    r = client.post("/api/catalog/build", json={"keys": ["bookorbit--1", "bookorbit--2"], "config": {"provider": "claude"}})
    assert r.status_code == 409
    assert r.json() == {"code": "no-key", "provider": "claude", "detail": "Add a Claude key in Settings to start this run."}
    assert not fetched and client.get("/api/jobs").json() == []


def test_a_chosen_picture_writer_without_its_key_is_no_key_not_a_bad_config(client, tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "g-fake")
    book = upload(client, tmp_path)
    art = {"style": "ink", "level": "main", "cap": 10, "writer": {"provider": "claude", "model": "claude-haiku-5-5"}}
    r = client.post("/api/jobs", json={"book_id": book["id"], "config": {"provider": "gemini", "art": art}})
    assert r.status_code == 409 and r.json()["provider"] == "claude"
    assert r.json()["detail"] == "Add a Claude key in Settings to start this run."
    art = {"style": "ink", "level": "main", "cap": 10, "portraitProvider": "openai"}
    r = client.post("/api/catalog/build", json={"keys": ["x"], "config": {"provider": "gemini", "art": art}})
    assert r.status_code == 409 and r.json()["provider"] == "openai"
    assert client.get("/api/jobs").json() == []


def test_a_migrated_run_replays_no_exception(tmp_path, monkeypatch):
    for p in llm.PROVIDERS.values():
        monkeypatch.delenv(p["key_env"], raising=False)
    root = tmp_path / "data" / "jobs"
    root.mkdir(parents=True)
    err = "ValueError: No API key for Claude. Add one in Settings."
    rec = {"id": "old000000001", "book_id": "0" * 16, "book_title": "Lighthouse", "config": {"provider": "claude"},
           "output": str(tmp_path / "x.lore.json"), "status": "failed", "created": time.time(), "error": err}
    (root / "old000000001.json").write_text(json.dumps(rec))
    evs = [{"n": 0, "t": 1.0, "type": "queued"}, {"n": 1, "t": 2.0, "type": "running"},
           {"n": 2, "t": 3.0, "type": "failed", "error": err, "trace": "Traceback ... ValueError: No API key"}]
    (root / "old000000001.events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in evs))
    m = jobs_mod.JobManager(root, jobs_mod.BookStore(tmp_path / "books"), tmp_path / "idx", "http://127.0.0.1:9")
    stream = m.events_after("old000000001", 0)
    assert [e["type"] for e in stream] == ["queued", "running", "stopped"]
    assert stream[-1] == {"n": 2, "t": 3.0, "type": "stopped", "reason": "no-key", "provider": "claude",
                          "detail": "Add a Claude key in Settings to resume this run."}
    on_disk = (root / "old000000001.events.jsonl").read_text()
    assert no_exception_name(on_disk) and "Traceback" not in on_disk
    saved = json.loads((root / "old000000001.json").read_text())
    assert saved["status"] == "stopped" and saved["error"] is None and saved["report"]["noKey"]["provider"] == "claude"
