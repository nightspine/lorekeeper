"""A scene drawn from the sheet first draws the portraits its recurring figures lack (`portraitsFirst` on the prompt, soften
and draw routes): the prompt answers who and the price, draw files the portraits in the scene's set and answers them beside
the scene, one Undo takes them all away, and the person can decline. Scripted models (tests/test_art.py); no network."""

import json

import pytest

pytest.importorskip("fastapi")

from lorekeeper import art, llm  # noqa: E402

from .test_web_art import GEMINI, KEY, env, pictures, short_world, undo  # noqa: E402,F401

ASK = {"kind": "event", "target": "e6", "style": "ink", "p": 1.0}        # Mira (three events) and the Stranger (two)


def portrait_price(shape=None):
    shape = shape or art.shape_for("portrait", "person")
    return llm.image_price("gemini", GEMINI, "standard", shape)


def test_the_prompt_answers_who_is_drawn_first_and_what_it_costs(env):
    env.key()
    got = env.c.post(f"/api/library/{KEY}/art/prompt", json=ASK)
    assert got.status_code == 200, got.text
    got = got.json()
    assert [p["entity"] for p in got["portraitsFirst"]] == ["mira"] and got["portraitsFirst"][0]["anchor"]
    assert got["portraitsPrice"] == pytest.approx(portrait_price() + art.PORTRAIT_PROMPT_FALLBACK, abs=1e-6)
    assert got["price"] == llm.image_price("gemini", GEMINI, "standard", got["shape"])      # the scene's own
    assert env.image.calls == []                                                            # nothing drawn yet
    # no position, no portraits first; declined, none either; and the writer was told only when they will exist
    plain = env.c.post(f"/api/library/{KEY}/art/prompt", json={k: v for k, v in ASK.items() if k != "p"}).json()
    assert plain["portraitsFirst"] == [] and plain["portraitsPrice"] == 0.0
    no = env.c.post(f"/api/library/{KEY}/art/prompt", json={**ASK, "portraitsFirst": False}).json()
    assert no["portraitsFirst"] == [] and no["portraitsPrice"] == 0.0
    assert env.text.scenes()[-1].count('portrait="yes"') == 0
    assert env.c.post(f"/api/library/{KEY}/art/prompt", json={**ASK, "portraitsFirst": "no"}).status_code == 422
    # a portrait's own prompt owes nothing
    own = env.c.post(f"/api/library/{KEY}/art/prompt", json={"kind": "portrait", "target": "mira", "style": "ink", "p": 1.0}).json()
    assert own["portraitsFirst"] == []


def test_the_portrait_price_follows_the_portrait_image_model(env, monkeypatch):
    env.key()

    def make_image(provider, model=None, api_key=None, base_url=None):
        m = type(env.image)()
        m.provider, m.name = provider, model or GEMINI
        return m
    monkeypatch.setattr(llm, "make_image", make_image)
    got = env.c.post(f"/api/library/{KEY}/art/prompt", json={**ASK, "provider": "gemini", "model": GEMINI, "portraitModel": "gemini-3-pro-image"}).json()
    assert got["model"] == GEMINI
    pro = llm.image_price("gemini", "gemini-3-pro-image", "standard", art.shape_for("portrait", "person"))
    assert got["portraitsPrice"] == pytest.approx(pro + art.PORTRAIT_PROMPT_FALLBACK, abs=1e-6)


def test_draw_draws_the_portraits_first_and_one_undo_removes_all_of_them(env):
    env.key()
    got = env.c.post(f"/api/library/{KEY}/art/prompt", json=ASK).json()
    rec = env.c.post(f"/api/library/{KEY}/art/draw", json={**ASK, "prompt": got["prompt"]})
    assert rec.status_code == 200, rec.text
    rec = rec.json()
    assert len(env.image.calls) == 2 and len(env.image.calls[1]["references"]) == 1
    drawn = rec["portraitsDrawn"]
    assert [p["target"] for p in drawn] == ["mira"] and drawn[0]["kind"] == "portrait" and drawn[0]["url"].startswith("/api/art/")
    mira = next(f for f in rec["figures"] if f["entity"] == "mira")
    assert mira["ref"] and mira["ref"].endswith(drawn[0]["id"])
    assert {p["id"] for p in pictures(env)} == {rec["id"], drawn[0]["id"]}
    # the portrait is in the manifest at its own first appearance, before the scene
    assert next(p for p in pictures(env) if p["id"] == drawn[0]["id"])["from"] != rec["from"]
    undo(env, rec["undo"])
    assert pictures(env) == []
    # drawing the scene again reuses the portrait it needs no more: it is gone, so it is drawn again
    again = env.c.post(f"/api/library/{KEY}/art/draw", json={**ASK, "prompt": got["prompt"]}).json()
    assert [p["target"] for p in again["portraitsDrawn"]] == ["mira"]


def test_a_second_scene_reuses_the_portrait_and_draws_nothing_more_for_it(env):
    env.key()
    got = env.c.post(f"/api/library/{KEY}/art/prompt", json=ASK).json()
    env.c.post(f"/api/library/{KEY}/art/draw", json={**ASK, "prompt": got["prompt"]})
    n = len(env.image.calls)
    again = env.c.post(f"/api/library/{KEY}/art/prompt", json=ASK).json()
    assert again["portraitsFirst"] == [] and again["portraitsPrice"] == 0.0
    rec = env.c.post(f"/api/library/{KEY}/art/draw", json={**ASK, "prompt": again["prompt"]}).json()
    assert len(env.image.calls) == n + 1 and "portraitsDrawn" not in rec


def test_the_person_may_decline_and_the_scene_is_drawn_alone(env):
    env.key()
    ask = {**ASK, "portraitsFirst": False}
    got = env.c.post(f"/api/library/{KEY}/art/prompt", json=ask).json()
    rec = env.c.post(f"/api/library/{KEY}/art/draw", json={**ask, "prompt": got["prompt"]}).json()
    assert len(env.image.calls) == 1 and "portraitsDrawn" not in rec
    assert [p["id"] for p in pictures(env)] == [rec["id"]]
    # a prompt cached for the portraits is not the one a reader who declined them gets
    yes = env.c.post(f"/api/library/{KEY}/art/prompt", json=ASK).json()
    assert yes["portraitsFirst"]
    rec = env.c.post(f"/api/library/{KEY}/art/draw", json={**ask, "prompt": got["prompt"]}).json()
    assert "portraitsDrawn" not in rec


def test_a_refused_portrait_does_not_stop_the_scene(env):
    env.key()
    env.image.refuse = [lambda prompt, n: prompt.startswith(art.PORTRAIT_FRAME)]
    got = env.c.post(f"/api/library/{KEY}/art/prompt", json=ASK).json()
    r = env.c.post(f"/api/library/{KEY}/art/draw", json={**ASK, "prompt": got["prompt"]})
    assert r.status_code == 200, r.text
    rec = r.json()
    assert "portraitsDrawn" not in rec and rec["kind"] == "event"
    assert next(f for f in rec["figures"] if f["entity"] == "mira")["ref"] is None


def test_a_refused_scene_keeps_the_portraits_drawn_for_it_as_one_step_to_undo(env):
    env.key()
    env.image.refuse = [lambda prompt, n: not prompt.startswith(art.PORTRAIT_FRAME)]
    got = env.c.post(f"/api/library/{KEY}/art/prompt", json=ASK).json()
    r = env.c.post(f"/api/library/{KEY}/art/draw", json={**ASK, "prompt": got["prompt"]})
    assert r.status_code == 422 and r.json()["code"] == "refused"
    held = pictures(env)
    assert [p["kind"] for p in held] == ["portrait"]
    entries = [json.loads(p.read_text()) for p in (env.data / "merges").glob("*/entry.json")]
    mine = [e for e in entries if e.get("art", {}).get("added") == [held[0]["id"]]]
    assert len(mine) == 1
    undo(env, mine[0]["id"])
    assert pictures(env) == []


def test_a_soften_reply_is_asked_the_same_way(env):
    env.key()
    got = env.c.post(f"/api/library/{KEY}/art/prompt", json=ASK).json()
    soft = env.c.post(f"/api/library/{KEY}/art/soften", json={**ASK, "text": got["prompt"], "reason": "IMAGE_SAFETY"})
    assert soft.status_code == 200, soft.text
    assert [p["entity"] for p in soft.json()["portraitsFirst"]] == ["mira"]
    soft = env.c.post(f"/api/library/{KEY}/art/soften", json={**ASK, "portraitsFirst": False, "text": got["prompt"],
                                                              "reason": "IMAGE_SAFETY"}).json()
    assert soft["portraitsFirst"] == []


def test_a_draw_that_replaces_a_picture_takes_the_portraits_into_its_one_step(env):
    env.key()
    ask = {**ASK, "portraitsFirst": False}
    first = env.c.post(f"/api/library/{KEY}/art/draw", json={**ask, "prompt": env.c.post(f"/api/library/{KEY}/art/prompt", json=ask).json()["prompt"]}).json()
    got = env.c.post(f"/api/library/{KEY}/art/prompt", json=ASK).json()
    rec = env.c.post(f"/api/library/{KEY}/art/draw", json={**ASK, "prompt": got["prompt"], "replaces": first["id"]})
    assert rec.status_code == 200, rec.text
    rec = rec.json()
    assert rec["replaces"] == first["id"] and [p["target"] for p in rec["portraitsDrawn"]] == ["mira"]
    undo(env, rec["undo"])
    assert [p["id"] for p in pictures(env)] == [first["id"]]
