"""What each labelled figure wears in a scene (add-scene-clothing), carried through the web routes: the prompt and soften
answers, the draw and redraw replies and the art route serve each figure's `clothes` (and a comic's `panels`) as the
pipeline kept them; a draw of text that is not the server's own records none, a restyled draw keeps the cached prompt's.
Scripted models only (tests/test_art.py); no network."""

import json
import re

import pytest

pytest.importorskip("fastapi")

from lorekeeper import art  # noqa: E402

from .test_art import Text  # noqa: E402
from .test_web_art import KEY, env, pictures, run_set, short_world  # noqa: E402,F401

CH = "Chapter Two"     # e4, e5, e6


class Dressed(Text):
    """The scripted writer, but each labelled figure of a scene or comic is dressed in the text (`coat`) and the reply names
    it under `clothes`; a comic page's clothes hold for `panels` when set."""

    def __init__(self, coat="a plain grey coat", panels=None, **kw):
        super().__init__(**kw)
        self.coat, self.panels = coat, panels

    def complete(self, system, prompt, schema, prefix=None):
        out = super().complete(system, prompt, schema, prefix)
        if system == art.SCENE_WRITER:
            out["text"] = re.sub(r"Figure ([A-F]) waits", rf"Figure \1, in {self.coat}, waits", out["text"])
            out["clothes"] = [{"figure": x, "text": self.coat} for x in sorted(set(re.findall(r"Figure ([A-F])", out["text"])))]
        elif system == art.COMIC_WRITER:
            panels = out["panels"]
            for p in panels:
                p["text"] = re.sub(r"Figure ([A-F]) waits", rf"Figure \1, in {self.coat}, waits", p["text"])
            labels = sorted({x for p in panels for x in re.findall(r"Figure ([A-F])", p["text"])})
            out["clothes"] = [{"figure": x, "text": self.coat, **({"panels": self.panels} if self.panels else {})}
                              for x in labels]
        return out


def dressed(e, **kw):
    e.text = Dressed(**kw)
    e.key()
    run_set(e, portraits="all")
    return {"kind": "event", "target": "e6", "style": "ink"}


def worn(figures):
    return {f["label"]: f.get("clothes") for f in figures}


def test_the_prompt_draw_redraw_and_art_route_serve_each_figures_clothes(env):
    ask = dressed(env)
    got = env.c.post(f"/api/library/{KEY}/art/prompt", json=ask).json()
    assert got["figures"] and set(worn(got["figures"]).values()) == {"a plain grey coat"}, got["figures"]
    assert all("panels" not in f for f in got["figures"])
    rec = env.c.post(f"/api/library/{KEY}/art/draw", json={**ask, "prompt": got["prompt"]}).json()
    assert worn(rec["figures"]) == worn(got["figures"])
    # stored on the record, and served by the art route with the reference URLs
    served = next(p for p in pictures(env) if p["id"] == rec["id"])
    assert served["figures"] == rec["figures"]
    raw = json.loads((env.data / "art" / env.hash / "ink" / "art.json").read_text())
    assert worn(next(p for p in raw["pictures"] if p["id"] == rec["id"])["figures"]) == worn(got["figures"])
    # a same-prompt redraw keeps them, with a note put first too
    r = env.c.post(f"/api/library/{KEY}/art/{rec['id']}/redraw", json={})
    assert r.status_code == 200, r.text
    assert worn(r.json()["figures"]) == worn(got["figures"])
    r = env.c.post(f"/api/library/{KEY}/art/{r.json()['id']}/redraw", json={"note": "Closer"})
    assert r.status_code == 200 and worn(r.json()["figures"]) == worn(got["figures"])


def test_a_draw_of_the_persons_own_text_records_no_clothes(env):
    ask = dressed(env)
    got = env.c.post(f"/api/library/{KEY}/art/prompt", json=ask).json()
    edited = "Rain beats on the shutters. " + got["prompt"]     # still says the coat, but it is the person's text now
    rec = env.c.post(f"/api/library/{KEY}/art/draw", json={**ask, "prompt": edited}).json()
    assert rec["figures"] and all("clothes" not in f and "panels" not in f for f in rec["figures"]), rec["figures"]
    served = next(p for p in pictures(env) if p["id"] == rec["id"])
    assert all("clothes" not in f for f in served["figures"])
    # and its same-prompt redraw has none to keep
    r = env.c.post(f"/api/library/{KEY}/art/{rec['id']}/redraw", json={})
    assert r.status_code == 200 and all("clothes" not in f for f in r.json()["figures"])


def test_a_restyled_draw_keeps_the_cached_prompts_clothes(env):
    ask = dressed(env)
    got = env.c.post(f"/api/library/{KEY}/art/prompt", json=ask).json()
    n = len(env.text.prompts)
    # the sheet rebuilds the text from the body with the new style's sentence (`composePrompt`)
    sentence = got["styles"]["watercolour"]
    restyled = " ".join(x for x in (got["body"], sentence, got["noText"]) if x)
    rec = env.c.post(f"/api/library/{KEY}/art/draw", json={**ask, "style": "watercolour", "prompt": restyled}).json()
    assert len(env.text.prompts) == n                     # the cached prompt, no second writer call
    assert worn(rec["figures"]) == worn(got["figures"]) and "a plain grey coat" in worn(rec["figures"]).values()


def test_a_draw_of_a_soften_reply_records_the_soften_replys_clothes(env):
    ask = dressed(env)
    got = env.c.post(f"/api/library/{KEY}/art/prompt", json=ask).json()
    env.text.coat = "a long dark cloak"
    soft = env.c.post(f"/api/library/{KEY}/art/soften", json={**ask, "text": got["prompt"], "reason": "IMAGE_SAFETY"})
    assert soft.status_code == 200, soft.text
    soft = soft.json()
    assert set(worn(soft["figures"]).values()) == {"a long dark cloak"}
    rec = env.c.post(f"/api/library/{KEY}/art/draw", json={**ask, "prompt": soft["prompt"]}).json()
    assert set(worn(rec["figures"]).values()) == {"a long dark cloak"}
    # the first prompt's text is still the server's too, with its own clothes
    rec = env.c.post(f"/api/library/{KEY}/art/draw", json={**ask, "prompt": got["prompt"]}).json()
    assert set(worn(rec["figures"]).values()) == {"a plain grey coat"}


def test_a_comic_serves_its_figures_clothes_and_their_panels(env):
    env.text = Dressed(panels=[1])
    env.key()
    body = {"kind": "comic", "target": CH, "style": "ink", "p": 1.0}
    got = env.c.post(f"/api/library/{KEY}/art/prompt", json=body)
    assert got.status_code == 200, got.text
    got = got.json()
    if not got["figures"]:
        pytest.skip("the scripted page labels no figure")
    assert all(f.get("clothes") == "a plain grey coat" and f.get("panels") == [1] for f in got["figures"]), got["figures"]
    rec = env.c.post(f"/api/library/{KEY}/art/draw", json={**body, "prompt": got["prompt"]}).json()
    assert [(f.get("clothes"), f.get("panels")) for f in rec["figures"]] == [(f["clothes"], f["panels"]) for f in got["figures"]]
    served = next(p for p in pictures(env) if p["id"] == rec["id"])
    assert served["figures"] == rec["figures"]
    r = env.c.post(f"/api/library/{KEY}/art/{rec['id']}/redraw", json={"p": 1.0})
    assert r.status_code == 200, r.text
    assert [(f.get("clothes"), f.get("panels")) for f in r.json()["figures"]] == [(f["clothes"], f["panels"]) for f in got["figures"]]


def test_malformed_clothes_on_a_record_are_never_served(env):
    ask = dressed(env)
    got = env.c.post(f"/api/library/{KEY}/art/prompt", json=ask).json()
    rec = env.c.post(f"/api/library/{KEY}/art/draw", json={**ask, "prompt": got["prompt"]}).json()
    path = env.data / "art" / env.hash / "ink" / "art.json"
    man = json.loads(path.read_text())
    figs = next(p for p in man["pictures"] if p["id"] == rec["id"])["figures"]
    figs[0]["clothes"], figs[0]["panels"] = {"x": 1}, [1]
    if len(figs) > 1:
        figs[1]["panels"] = ["1", True]
    path.write_text(json.dumps(man))
    served = next(p for p in pictures(env) if p["id"] == rec["id"])
    assert "clothes" not in served["figures"][0] and "panels" not in served["figures"][0]
    if len(figs) > 1:
        assert served["figures"][1]["clothes"] == "a plain grey coat" and "panels" not in served["figures"][1]
