"""Whether the Reader offers drawing (static/js/drawgate.js), from what GET /api/providers really answers: a Gemini key whose
check passes, one whose check fails (the provider unreachable, or the key rejected), and no key. A key whose check fails
still counts as set up, so "Draw this moment" stays in a book with no pictures yet (the picture sheet then says what is
wrong with the key). Only the HTTP call the key check makes (`llm._http`) is stubbed; nothing leaves the machine."""
import json
import shutil
import subprocess
import urllib.error

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from lorekeeper import llm  # noqa: E402
from lorekeeper.web import app as web_app  # noqa: E402

from .conftest import ROOT  # noqa: E402

GEMINI_LIST = {"models": [
    {"name": "models/gemini-2.5-flash", "displayName": "Gemini 2.5 Flash", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemini-3.1-flash-image-preview", "displayName": "Nano Banana 2", "supportedGenerationMethods": ["generateContent"]},
]}


def unreachable(*a, **k):
    raise urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))


def answer(tmp_path, monkeypatch, http, key="AIza-test-placeholder-key"):
    """The real /api/providers answer of a fresh server with only Gemini's key set, its key check answered by `http`."""
    for p in llm.PROVIDERS.values():
        monkeypatch.delenv(p["key_env"], raising=False)
    for v in ("CUSTOM_BASE_URL", "CUSTOM_MODEL", "GOOGLE_API_KEY"):
        monkeypatch.delenv(v, raising=False)
    if key:
        monkeypatch.setenv(llm.PROVIDERS["gemini"]["key_env"], key)
    monkeypatch.setattr(llm, "_http", http)
    app = web_app.create_app(tmp_path / "data", [], [], ollama_url="http://127.0.0.1:9", allowed_hosts=("testserver",), auth=False)
    with TestClient(app) as c:
        r = c.get("/api/providers")
    assert r.status_code == 200
    return r.json()


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_drawgate_js_on_real_provider_answers(tmp_path, monkeypatch):
    cases = {
        "ok": answer(tmp_path / "ok", monkeypatch, lambda *a: (200, GEMINI_LIST)),
        "unreachable": answer(tmp_path / "down", monkeypatch, unreachable),
        "rejected": answer(tmp_path / "bad", monkeypatch, lambda *a: (400, {"error": {"message": "API key not valid"}})),
        "none": answer(tmp_path / "none", monkeypatch, unreachable, key=None),
    }
    gem = {k: next(p for p in v["providers"] if p["id"] == "gemini") for k, v in cases.items()}
    # The shapes the test is about, as the server gives them.
    assert gem["ok"]["configured"] and gem["ok"]["ok"] and gem["ok"]["images"]["models"]
    assert gem["unreachable"]["configured"] and not gem["unreachable"]["ok"] and "Couldn't reach" in gem["unreachable"]["error"]
    assert gem["rejected"]["configured"] and not gem["rejected"]["ok"] and "rejected" in gem["rejected"]["error"]
    assert not gem["none"]["configured"] and not gem["none"]["ok"]
    fixture = tmp_path / "providers.json"
    fixture.write_text(json.dumps(cases))
    r = subprocess.run(["node", str(ROOT / "tests/js/run_drawgate.mjs"), str(fixture)], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
