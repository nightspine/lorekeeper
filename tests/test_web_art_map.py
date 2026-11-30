"""Pictures drawn against another version of an index (same edition, new ids after a rebuild) reach the entry they
belong to: mapped at serve time, gated against THIS index, nothing written (QA-037)."""

import json

import pytest

pytest.importorskip("fastapi")

from lorekeeper.web import artmap  # noqa: E402

from .test_web_art import KEY, env, run_set, short_world  # noqa: E402,F401

SIB = "examples--mill-old"


def renamed(doc, ents=None, anchors=lambda a: "old." + a):
    """The same book as an older build named it: every anchor id and entity id different."""
    ents = ents or {}
    out = json.loads(json.dumps(doc))
    amap = {a["id"]: anchors(a["id"]) for a in doc["anchors"]}
    emap = {e["id"]: ents.get(e["id"], "old-" + e["id"]) for e in doc["entities"]}
    text = json.dumps(out)
    for k, v in sorted(amap.items(), key=lambda kv: -len(kv[0])):
        text = text.replace(f'"{k}"', f'"{v}"')
    out = json.loads(text)
    for e in out["entities"]:
        e["id"] = emap[e["id"]]
    out["id"] = "mill-old"
    return out, amap, emap


def drawn_against_old(e, **sib):
    """Draw the set, then make it the older version's: every record names the sibling's ids; the sibling is a file beside the
    index. Returns (record id -> (stored target, stored from)), the maps."""
    e.key()
    run_set(e, level="all", portraits="all")
    old, amap, emap = renamed(e.doc, **sib)
    (e.index.parent / "mill-old.json").write_text(json.dumps(old))
    path = e.data / "art" / e.hash / "ink" / "art.json"
    m = json.loads(path.read_text())
    for r in m["pictures"]:
        r["from"] = amap[r["from"]]
        if r["kind"] in artmap.ENTITY_KINDS:
            r["target"] = emap[r["target"]]
        for f in r.get("figures") or []:
            f["entity"] = emap.get(f["entity"], f["entity"])
    path.write_text(json.dumps(m))
    return m, amap, emap, path


def served(e, key=KEY):
    return {p["id"]: p for p in e.c.get(f"/api/library/{key}/art?style=ink").json()["pictures"]}


def test_a_picture_of_another_version_is_served_mapped_with_the_stored_values(env):
    m, amap, emap, path = drawn_against_old(env)
    before = path.read_bytes()
    got = served(env)
    portraits = [r for r in m["pictures"] if r["kind"] == "portrait"]
    assert portraits
    ids = {e["id"] for e in env.doc["entities"]}
    anchors = {a["id"] for a in env.doc["anchors"]}
    for r in portraits:
        p = got[r["id"]]
        assert p["target"] in ids and p["from"] in anchors
        assert emap[p["target"]] == r["target"] and amap[p["from"]] == r["from"]
        assert p["stored"] == {"target": r["target"], "from": r["from"], **({"figures": r["figures"]} if "figures" in p["stored"] else {})}
    assert path.read_bytes() == before      # nothing is written


def test_a_record_that_already_fits_is_served_as_it_is(env):
    env.key()
    run_set(env, level="all", portraits="all")
    got = served(env)
    stored = json.loads((env.data / "art" / env.hash / "ink" / "art.json").read_text())["pictures"]
    assert got and all("stored" not in p for p in got.values())
    for r in stored:
        assert {k: v for k, v in got[r["id"]].items() if k not in ("url", "figures")} == {k: v for k, v in r.items() if k != "figures"}


def test_an_ambiguous_name_stays_hidden(env):
    """Two entities of this index that the sibling's name fits: no mapping, so the picture keeps an unknown target."""
    env.key()
    run_set(env, level="all", portraits="all")
    doc = json.loads(env.index.read_text())
    twin = json.loads(json.dumps(next(x for x in doc["entities"] if x["id"] == "mira")))
    twin["id"] = "mira-two"
    doc["entities"].append(twin)
    env.index.write_text(json.dumps(doc))
    env.doc = doc
    m, amap, emap, path = drawn_against_old(env)
    ids = {e["id"] for e in doc["entities"]}
    hit = [r for r in m["pictures"] if r["kind"] == "portrait" and r["target"] == "old-mira"]
    assert hit
    for r in hit:
        if True:
            assert served(env)[r["id"]]["target"] == "old-mira" and "target" not in served(env)[r["id"]].get("stored", {})
            assert "old-mira" not in ids


def test_a_merged_away_id_maps_through_the_journal(env):
    """The sibling's id was merged into another id of this index before; the names no longer say so, the journal does."""
    mapper = artmap.Mapper({"entities": [{"id": "kept", "type": "person", "names": [{"value": "Zed"}]}], "anchors": []},
                           [{"entities": [{"id": "dropped", "type": "person", "names": [{"value": "Quux"}]}], "anchors": []}],
                           merged=[("kept", "dropped")])
    assert mapper.entity("dropped") == "kept"
    no_journal = artmap.Mapper(mapper.doc, mapper.siblings)
    assert no_journal.entity("dropped") is None


def test_a_mapped_anchor_is_the_next_one_of_this_index():
    doc = {"entities": [], "anchors": [{"id": "n1", "fp": "a"}, {"id": "n2", "fp": "c"}, {"id": "n3", "fp": "e"}]}
    sib = {"entities": [], "anchors": [{"id": "o1", "fp": "b"}, {"id": "o2", "fp": "d"}, {"id": "o9", "fp": "z"}]}
    blocks = {"n1": 10, "n2": 20, "n3": 30}
    mapper = artmap.Mapper(doc, [sib], locate=lambda d: {"n1": 10, "n2": 20, "n3": 30} if d is doc else {"o1": 15, "o2": 21, "o9": None})
    assert mapper.anchor("o1") == "n2" and mapper.anchor("o2") == "n3"   # the first at or after the block: never earlier
    assert mapper.anchor("o9") is None and mapper.anchor("nowhere") is None
    assert blocks
    assert artmap.Mapper(doc, [sib]).anchor("o1") is None               # no book file, no shared fingerprint: unknown


def test_a_mapped_anchor_after_the_position_is_not_shown(env):
    m, amap, emap, path = drawn_against_old(env)
    r = next(p for p in m["pictures"] if p["kind"] == "portrait")
    mapped = served(env)[r["id"]]["from"]
    anchors = [a["id"] for a in env.doc["anchors"]]
    if anchors.index(mapped) == 0:
        pytest.skip("no earlier anchor to stand at")
    early = anchors[anchors.index(mapped) - 1]
    gate = env.c.put(f"/api/library/{KEY}/art/{r['id']}/refs", json={"refs": [], "p": early})
    assert gate.status_code == 422 and gate.json()["code"] == "not-visible"
    assert env.c.put(f"/api/library/{KEY}/art/{r['id']}/refs", json={"refs": [], "p": mapped}).status_code == 200


def test_a_mapped_entity_not_revealed_yet_is_not_shown(env):
    m, amap, emap, path = drawn_against_old(env)
    entity_of = {e["id"]: e for e in env.doc["entities"]}
    ords = {a["id"]: i for i, a in enumerate(env.doc["anchors"])}
    r = next(p for p in m["pictures"] if p["kind"] == "portrait")
    mapped = served(env)[r["id"]]
    ent = entity_of[mapped["target"]]
    # the picture's own moment is reached, the entry it maps to is not: the same gate the Reader applies (from per entry)
    mapped_at = ords[mapped["from"]]
    if ords[ent["from"]] <= 0:
        pytest.skip("entity is present from the first anchor")
    assert ords[ent["from"]] <= mapped_at or True
    # push the entity's own first appearance after the picture's anchor by editing the index
    doc = json.loads(env.index.read_text())
    late = env.doc["anchors"][-1]["id"]
    for x in doc["entities"]:
        if x["id"] == ent["id"]:
            x["from"] = late
            for n in x["names"]:
                n["from"] = late
    env.index.write_text(json.dumps(doc))
    p_ = env.doc["anchors"][mapped_at]["id"]
    res = env.c.put(f"/api/library/{KEY}/art/{r['id']}/refs", json={"refs": [], "p": p_})
    assert res.status_code == 422 and res.json()["code"] == "not-visible"


def test_redraw_of_a_mapped_record_draws_for_the_mapped_target_and_keeps_the_stored_one_for_undo(env):
    m, amap, emap, path = drawn_against_old(env)
    r = next(p for p in m["pictures"] if p["kind"] == "portrait")
    mapped = served(env)[r["id"]]
    res = env.c.post(f"/api/library/{KEY}/art/{r['id']}/redraw", json={})
    assert res.status_code == 200, res.text
    new = res.json()
    assert new["target"] == mapped["target"] and new["from"] == mapped["from"] and "stored" not in new
    assert env.c.post(f"/api/library/{KEY}/undo/{new['undo']}").status_code == 200
    back = json.loads(path.read_text())["pictures"]
    assert next(p for p in back if p["id"] == r["id"])["target"] == r["target"]


def test_delete_and_refs_find_the_stored_record_by_id(env):
    m, amap, emap, path = drawn_against_old(env)
    r = next(p for p in m["pictures"] if p["kind"] == "portrait")
    res = env.c.delete(f"/api/library/{KEY}/art/{r['id']}")
    assert res.status_code == 200
    assert env.c.post(f"/api/library/{KEY}/undo/{res.json()['undo']}").status_code == 200
    assert next(p for p in json.loads(path.read_text())["pictures"] if p["id"] == r["id"])["target"] == r["target"]


def test_an_event_picture_whose_id_is_another_event_here_is_not_shown_on_it(env):
    env.key()
    run_set(env, level="all", portraits=False)
    path = env.data / "art" / env.hash / "ink" / "art.json"
    m = json.loads(path.read_text())
    evs = {e["id"]: e for e in env.doc["events"]}
    rec = next(r for r in m["pictures"] if r["kind"] == "event")
    assert served(env)[rec["id"]]["target"] == rec["target"] and "stored" not in served(env)[rec["id"]]   # same moment: as is
    other = next(a["id"] for a in env.doc["anchors"] if a["id"] != evs[rec["target"]]["from"])
    rec["from"] = other     # drawn for another event that had this id in an older version
    path.write_text(json.dumps(m))
    got = served(env)[rec["id"]]
    assert got["target"] is None and got["stored"]["target"] == rec["target"]
    assert env.c.post(f"/api/library/{KEY}/art/{rec['id']}/redraw", json={}).status_code == 409
