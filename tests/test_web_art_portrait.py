"""The face kind is gone from the routes (portraits follow the timeline): old clients get 422 `bad-kind`, the estimate and the run
config carry no faces, and a legacy `face` record in a set is served as a portrait at its own anchor with the file untouched.
Scripted text and image models (tests/test_art.py); no network."""

import json

import pytest

pytest.importorskip("fastapi")

from lorekeeper import art  # noqa: E402

from .test_art import png  # noqa: E402
from .test_web_art import GeminiFake, env, run_set  # noqa: E402,F401

KEY = "examples--mill"


def put_legacy_face(env, pid="p0000face", at="a5"):
    folder = env.data / "art" / env.hash / "ink"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "art.json"
    m = json.loads(path.read_text()) if path.exists() else art.blank(env.hash, "ink")
    rec = {"id": pid, "kind": "face", "target": "mira", "chapter": "", "from": at, "sources": [at], "file": pid + ".png",
           "mime": "image/png", "width": 64, "height": 64, "references": [], "cost": 0.0, "provider": "gemini",
           "model": GeminiFake.name, "quality": "standard", "inherits": [], "notes": art.NOTE_VERSION, "prompt": "A face.",
           "shape": "portrait", "faceFacts": [{"item": "bk.mira.f1", "book": "mill", "text": "She has dark braided hair."}]}
    (folder / rec["file"]).write_bytes(png(64, 64, b"face"))
    m["pictures"] = [*m["pictures"], rec]
    path.write_text(json.dumps(m))
    return path


def test_old_clients_asking_for_a_face_get_bad_kind(env):
    env.key()
    ask = {"kind": "face", "target": "mira", "style": "ink", "p": "a13"}
    for route, extra in (("prompt", {}), ("draw", {"prompt": "A face."}), ("soften", {"text": "A face.", "reason": "x"})):
        r = env.c.post(f"/api/library/{KEY}/art/{route}", json={**ask, **extra})
        assert r.status_code == 422 and r.json()["code"] == "bad-kind", (route, r.text)
        assert "portrait" in r.json()["detail"]


def test_the_estimate_and_the_run_config_carry_no_faces(env):
    env.key()
    r = env.c.get("/api/art/estimate", params={"key": KEY, "faces": "cast"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "faces" not in body and "newFaces" not in body and "faces" not in body["planned"]
    from lorekeeper.web import jobs as jobs_mod
    cfg = jobs_mod.art_config({"style": "ink", "cap": 5, "faces": "cast"})
    assert "faces" not in cfg


def test_a_legacy_face_is_served_as_a_portrait_and_the_file_is_left_alone(env):
    env.key()
    path = put_legacy_face(env)
    before = path.read_text()
    m = env.c.get(f"/api/library/{KEY}/art", params={"style": "ink", "p": "a13"}).json()
    rec = next(r for r in m["pictures"] if r["id"] == "p0000face")
    assert rec["kind"] == "portrait" and rec["from"] == "a5" and "faceFacts" not in rec and "wasFace" not in rec
    assert "earlierFaces" not in m
    # held back before its anchor, as any portrait is
    early = env.c.get(f"/api/library/{KEY}/art", params={"style": "ink", "p": "a2"}).json()
    assert all(r["id"] != "p0000face" for r in early["pictures"])
    assert path.read_text() == before
    assert env.c.get(f"/api/art/{env.hash}/ink/p0000face").status_code == 200


def test_a_legacy_face_can_be_redrawn_as_a_portrait(env):
    env.key()
    put_legacy_face(env)
    r = env.c.post(f"/api/library/{KEY}/art/p0000face/redraw", json={})
    assert r.status_code == 200, r.text
    assert r.json()["kind"] == "portrait" and r.json()["replaces"] == "p0000face"


def test_a_fix_note_on_a_persons_portrait_is_refused_but_the_checkers_faults_stay(env):
    env.key()
    ask = {"kind": "portrait", "target": "mira", "style": "ink", "p": "a13"}
    got = env.c.post(f"/api/library/{KEY}/art/prompt", json=ask).json()
    drawn = env.c.post(f"/api/library/{KEY}/art/draw", json={**ask, "prompt": got["prompt"]}).json()
    fault = {"what": "an extra finger", "where": "left hand"}
    r = env.c.post(f"/api/library/{KEY}/art/{drawn['id']}/fix", json={"faults": [fault], "note": "make her older"})
    assert r.status_code == 422 and r.json()["code"] == "bad-note", r.text
    r = env.c.post(f"/api/library/{KEY}/art/{drawn['id']}/fix", json={"faults": [fault]})
    assert r.status_code == 200, r.text
    # a place still takes a note
    place = {"kind": "place", "target": "mill", "style": "ink", "p": "a13"}
    pg = env.c.post(f"/api/library/{KEY}/art/prompt", json=place).json()
    pd = env.c.post(f"/api/library/{KEY}/art/draw", json={**place, "prompt": pg["prompt"]}).json()
    r = env.c.post(f"/api/library/{KEY}/art/{pd['id']}/fix", json={"note": "the wheel is crooked"})
    assert r.status_code == 200, r.text
