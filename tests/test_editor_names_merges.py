"""Choosing an entry's display name and merging two entries by hand: the editor op, the merge route's
extra checks, and both surviving a rebuild."""

import json
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")

from lorekeeper.web import editor as editor_mod  # noqa: E402

from .test_merge import _ent, _index  # noqa: E402
from .test_web import client  # noqa: E402, F401


def post(client, key, status=200, **op):
    r = client.post(f"/api/library/{key}/edits", json=op)
    assert r.status_code == status, r.text
    return r.json()


def names(doc, eid):
    return [(n["value"], n["kind"], n["from"]) for e in doc["entities"] if e["id"] == eid for n in e["names"]]


def put(tmp_path, stem, doc):
    p = tmp_path / "data" / "indexes" / f"{stem}.lore.json"
    p.write_text(json.dumps(doc))
    return p


def stranger(extra_primary=True):
    e = _ent("gabriel", ["The Stranger"], "a1")
    e["names"] += [{"value": "Gabriel", "kind": "alias", "from": "a3"}]
    if extra_primary:
        e["names"] += [{"value": "Lord Gabriel", "kind": "primary", "from": "a4"}]
    return e


def test_a_name_becomes_the_display_name_from_its_own_point(client, tmp_path):
    p = put(tmp_path, "b", _index([stranger()]))
    key = "generated--b.lore"
    r = post(client, key, op="set-display-name", entity="gabriel", index=1)
    assert r["what"] == "Made Gabriel the name of The Stranger"
    # Before the chosen name the reader keeps the name they knew; the later primary steps down.
    assert names(json.loads(p.read_text()), "gabriel") == [
        ("The Stranger", "primary", "a1"), ("Gabriel", "primary", "a3"), ("Lord Gabriel", "alias", "a4")]
    assert post(client, key, 400, op="set-display-name", entity="gabriel", index=1)["detail"].endswith("is already the name of The Stranger")
    assert post(client, key, 400, op="set-display-name", entity="gabriel", index=9)["detail"]
    assert client.post(f"/api/library/{key}/undo/{r['undo']}").status_code == 200
    assert names(json.loads(p.read_text()), "gabriel")[2] == ("Lord Gabriel", "primary", "a4")
    sidecar = [json.loads(f.read_text()) for f in (tmp_path / "data" / "edits").glob("*.json")]
    assert not sidecar or not sidecar[0]["edits"]


def test_the_chosen_name_wins_a_tie_at_its_own_anchor(client, tmp_path):
    e = _ent("x", ["Old"], "a2")
    e["names"].append({"value": "New", "kind": "alias", "from": "a2"})
    p = put(tmp_path, "t", _index([e]))
    post(client, "generated--t.lore", op="set-display-name", entity="x", index=1)
    assert names(json.loads(p.read_text()), "x") == [("Old", "alias", "a2"), ("New", "primary", "a2")]


def series(tmp_path):
    def book(name, ents):
        d = {**_index(ents), "id": f"s.{name}", "series": {"id": "s", "book": name}}
        return put(tmp_path, name, d)
    one = _ent("g", ["The Stranger"], "a1")
    one["names"].append({"value": "Gabriel", "kind": "alias", "from": "a3"})
    two = _ent("g", ["The Stranger"], "a1")
    two["names"] += [{"value": "Gabriel", "kind": "alias", "from": "a2"}, {"value": "The Black Lion", "kind": "primary", "from": "a4"}]
    three = _ent("g", ["The Black Lion"], "a1")
    paths = [book("one", [one]), book("two", [two]), book("three", [three])]
    (tmp_path / "data" / "indexes" / "s.series.json").write_text(json.dumps(
        {"lorekeeper": "0.1", "kind": "series", "id": "s", "title": "S",
         "books": [{"key": k, "title": k} for k in ("one", "two", "three")],
         "orders": {"publication": ["one", "two", "three"]}, "defaultOrder": "publication"}))
    return paths


def test_the_name_reaches_every_book_of_the_series(client, tmp_path):
    one, two, three = series(tmp_path)
    post(client, "generated--one.lore", op="set-display-name", entity="g", index=1)
    d1, d2, d3 = (json.loads(p.read_text()) for p in (one, two, three))
    assert names(d1, "g") == [("The Stranger", "primary", "a1"), ("Gabriel", "primary", "a3")]
    # Book two holds the name too: from its own point, and its later primary steps down.
    assert names(d2, "g") == [("The Stranger", "primary", "a1"), ("Gabriel", "primary", "a2"), ("The Black Lion", "alias", "a4")]
    # Book three lacks it: nothing is added, its primaries are later than anything in book one.
    assert names(d3, "g") == [("The Black Lion", "alias", "a1")]


def test_a_later_book_is_not_touched_by_a_name_chosen_in_an_earlier_one_only_when_it_has_none(client, tmp_path):
    one, two, three = series(tmp_path)
    # Chosen in book two: book one holds the name too, and keeps its earlier primary.
    post(client, "generated--two.lore", op="set-display-name", entity="g", index=1)
    d1 = json.loads(one.read_text())
    assert names(d1, "g") == [("The Stranger", "primary", "a1"), ("Gabriel", "primary", "a3")]


def fresh(tmp_path, ents, th="a" * 64):
    """An editor with no library (no book file) and a freshly built index on disk."""
    ed = editor_mod.Editor(None, SimpleNamespace(edition_path=lambda h: None), tmp_path / "data")
    tmp_path.mkdir(exist_ok=True)
    doc = {**_index(ents), "editions": [{"textHash": th, "builtFrom": True}]}
    path = tmp_path / "fresh.lore.json"
    path.write_text(json.dumps(doc))
    return ed, doc, path


def record(ed, doc, op, target, j="j1"):
    ed._record(doc, op, target, j)


def test_a_chosen_name_survives_a_rebuild_that_picked_another(tmp_path):
    ed, doc, path = fresh(tmp_path, [stranger()])
    record(ed, doc, {"op": "set-display-name", "entity": "gabriel", "index": 1}, {"entity": "gabriel", "text": "Gabriel"})
    # The rebuild's own ranking made "Lord Gabriel" the one primary, "Gabriel" an alias at a3.
    got = ed.reapply(path)
    assert got == {"applied": 1, "skipped": 0}
    assert names(json.loads(path.read_text()), "gabriel") == [
        ("The Stranger", "primary", "a1"), ("Gabriel", "primary", "a3"), ("Lord Gabriel", "alias", "a4")]
    # Already so in the new build: counted as applied, not skipped.
    assert ed.reapply(path) == {"applied": 1, "skipped": 0}


def test_a_rename_after_the_choice_still_lands(tmp_path):
    ed, doc, path = fresh(tmp_path, [stranger()])
    record(ed, doc, {"op": "set-display-name", "entity": "gabriel", "index": 1}, {"entity": "gabriel", "text": "Gabriel"}, "j1")
    record(ed, doc, {"op": "edit-name", "entity": "gabriel", "index": 1, "value": "Gabriel de León"}, {"entity": "gabriel", "text": "Gabriel"}, "j2")
    assert ed.reapply(path) == {"applied": 2, "skipped": 0}
    assert ("Gabriel de León", "primary", "a3") in names(json.loads(path.read_text()), "gabriel")


def test_the_choice_is_skipped_when_the_name_is_gone(tmp_path):
    ed, doc, path = fresh(tmp_path, [_ent("gabriel", ["The Stranger"], "a1")])
    record(ed, doc, {"op": "set-display-name", "entity": "gabriel", "index": 1}, {"entity": "gabriel", "text": "Gabriel"})
    assert ed.reapply(path) == {"applied": 0, "skipped": 1}


def two_people(tmp_path):
    a = _ent("dior", ["Dior"], "a1", facets=[("a1", "A street thief.")])
    b = _ent("dior-lachance", ["Dior LaChance"], "a3", facets=[("a3", "Gives a full name.")])
    return fresh(tmp_path, [a, b])


def test_a_recorded_merge_is_replayed_by_id_and_edits_follow_it(tmp_path):
    ed, doc, path = two_people(tmp_path)
    record(ed, doc, {"op": "merge", "keep": "dior", "drop": "dior-lachance", "name": "Dior LaChance"},
           {"keepNames": ["Dior"], "dropNames": ["Dior LaChance"]}, "m1")
    record(ed, doc, {"op": "set-type", "entity": "dior-lachance", "type": "creature"}, {"entity": "dior-lachance"}, "e1")
    got = ed.reapply(path)
    out = json.loads(path.read_text())
    assert [e["id"] for e in out["entities"]] == ["dior"]
    assert names(out, "dior")[0][:2] == ("Dior", "alias") and ("Dior LaChance", "primary", "a3") in names(out, "dior")
    # The edit aimed at the merged-away entry was retargeted to the one it went into.
    assert got == {"applied": 2, "skipped": 0} and out["entities"][0]["type"] == "creature"


def test_edits_follow_a_chain_of_merges(tmp_path):
    ed, doc, path = fresh(tmp_path, [_ent("a", ["Aa"], "a1"), _ent("b", ["Bb"], "a2"), _ent("c", ["Cc"], "a3")])
    record(ed, doc, {"op": "merge", "keep": "a", "drop": "b", "name": None}, {"keepNames": ["Aa"], "dropNames": ["Bb"]}, "m1")
    record(ed, doc, {"op": "merge", "keep": "c", "drop": "a", "name": None}, {"keepNames": ["Cc"], "dropNames": ["Aa", "Bb"]}, "m2")
    record(ed, doc, {"op": "set-type", "entity": "b", "type": "place"}, {"entity": "b"}, "e1")
    assert ed.reapply(path) == {"applied": 3, "skipped": 0}
    out = json.loads(path.read_text())
    assert [(e["id"], e["type"]) for e in out["entities"]] == [("c", "place")]


def test_replaying_a_merge_whose_kept_name_is_not_in_this_book_leaves_no_primary(tmp_path):
    ed, doc, path = fresh(tmp_path, [_ent("a", ["Aa"], "a1"), _ent("b", ["Bb"], "a2")])
    record(ed, doc, {"op": "merge", "keep": "a", "drop": "b", "name": "The Black Lion"}, {"keepNames": ["Aa", "The Black Lion"], "dropNames": ["Bb"]})
    assert ed.reapply(path) == {"applied": 1, "skipped": 0}
    assert [k for _, k, _ in names(json.loads(path.read_text()), "a")] == ["alias", "alias"]


def test_a_recorded_merge_finds_each_side_again_by_names(tmp_path):
    a = _ent("dior-1", ["Dior"], "a1")
    b = _ent("dior-lachance-2", ["Dior LaChance"], "a3")
    ed, doc, path = fresh(tmp_path, [a, b])
    record(ed, doc, {"op": "merge", "keep": "dior", "drop": "dior-lachance", "name": None},
           {"keepNames": ["Dior"], "dropNames": ["Dior LaChance"]})
    assert ed.reapply(path) == {"applied": 1, "skipped": 0}
    assert [e["id"] for e in json.loads(path.read_text())["entities"]] == ["dior-1"]


def test_a_recorded_merge_that_no_longer_applies_is_skipped(tmp_path):
    for n, ents in enumerate([[_ent("dior-1", ["Dior"], "a1")],                                            # one side gone
                 [_ent("d1", ["Dior"], "a1"), _ent("d2", ["Dior"], "a2"), _ent("d3", ["Dior LaChance"], "a3")]]):   # ambiguous
        (tmp_path / str(n)).mkdir()
        ed, doc, path = fresh(tmp_path / str(n), ents)
        record(ed, doc, {"op": "merge", "keep": "dior", "drop": "dior-lachance", "name": None},
               {"keepNames": ["Dior"], "dropNames": ["Dior LaChance"]})
        before = path.read_text()
        assert ed.reapply(path) == {"applied": 0, "skipped": 1}
        assert path.read_text() == before


def pair(tmp_path, key="m"):
    ix = _index([_ent("dior", ["Dior"], "a1", facets=[("a1", "A thief.")]),
                 _ent("dior-lachance", ["Dior LaChance"], "a3", facets=[("a3", "Gives a full name.")])])
    return put(tmp_path, key, ix), f"generated--{key}.lore"


def test_a_hand_merge_is_recorded_and_undo_removes_the_record(client, tmp_path):
    p, key = pair(tmp_path)
    p.write_text(json.dumps({**json.loads(p.read_text()), "editions": [{"textHash": "b" * 64, "builtFrom": True}]}))
    body = {"manual": True, "pairs": [{"keep": "dior", "drop": "dior-lachance", "name": "Dior LaChance"}]}
    r = client.post(f"/api/library/{key}/merge", json=body).json()
    assert r["merged"] == 1 and "undistinct" not in r
    side = tmp_path / "data" / "edits" / f"{'b' * 64}.json"
    edits = json.loads(side.read_text())["edits"]
    assert edits[0]["op"] == {"op": "merge", "keep": "dior", "drop": "dior-lachance", "name": "Dior LaChance"}
    assert edits[0]["target"] == {"keepNames": ["Dior"], "dropNames": ["Dior LaChance"]} and edits[0]["journal"] == r["undo"]
    assert client.post(f"/api/library/{key}/undo/{r['undo']}").status_code == 200
    assert json.loads(side.read_text())["edits"] == []
    assert len(json.loads(p.read_text())["entities"]) == 2


def test_a_panel_merge_is_recorded_too(client, tmp_path):
    p, key = pair(tmp_path)
    p.write_text(json.dumps({**json.loads(p.read_text()), "editions": [{"textHash": "b" * 64, "builtFrom": True}]}))
    r = client.post(f"/api/library/{key}/merge", json={"pairs": [{"keep": "dior", "drop": "dior-lachance"}]}).json()
    assert r["merged"] == 1
    side = tmp_path / "data" / "edits" / f"{'b' * 64}.json"
    edits = json.loads(side.read_text())["edits"]
    assert edits[0]["op"]["op"] == "merge" and edits[0]["journal"] == r["undo"]
    assert edits[0]["target"] == {"keepNames": ["Dior"], "dropNames": ["Dior LaChance"]}
    # The rebuild brings the two apart again; replay joins them before anyone looks.
    fresh_doc = {**_index([_ent("dior", ["Dior"], "a1"), _ent("dior-lachance", ["Dior LaChance"], "a3")]),
                 "editions": [{"textHash": "b" * 64, "builtFrom": True}]}
    p.write_text(json.dumps(fresh_doc))
    ed = editor_mod.Editor(None, SimpleNamespace(edition_path=lambda h: None), tmp_path / "data")
    assert ed.reapply(p) == {"applied": 1, "skipped": 0}
    assert [e["id"] for e in json.loads(p.read_text())["entities"]] == ["dior"]


@pytest.fixture
def seen_identity(monkeypatch):
    from lorekeeper.web import identity
    box = []
    init = identity.Identity.__init__

    def grab(self, *a, **kw):
        init(self, *a, **kw)
        box.append(self)
    monkeypatch.setattr(identity.Identity, "__init__", grab)
    return box


def test_an_automatic_merge_is_recorded_replayed_and_undone(seen_identity, client, tmp_path):
    p, key = pair(tmp_path, "auto")
    th = "c" * 64
    p.write_text(json.dumps({**json.loads(p.read_text()), "editions": [{"textHash": th, "builtFrom": True}]}))
    ident = seen_identity[0]
    gid, _ = ident.group(key)
    from lorekeeper import merge as merge_mod

    def seed(st):
        st["judgeVersion"] = merge_mod.JUDGE_VERSION
        st.setdefault("verdicts", {}).setdefault(gid, {})["dior|dior-lachance"] = "same"
    ident.catalog.update_state(seed)
    out = ident.auto_merge(key)
    assert out["merged"] == 1, out
    side = tmp_path / "data" / "edits" / f"{th}.json"
    edits = json.loads(side.read_text())["edits"]
    assert len(edits) == 1 and edits[0]["op"]["op"] == "merge" and edits[0]["journal"] == out["undo"]
    # Rebuild: replay by id, and by names when the ids changed.
    ed = editor_mod.Editor(ident, SimpleNamespace(edition_path=lambda h: None), tmp_path / "data")
    for ids in (("dior", "dior-lachance"), ("d1", "d2")):
        doc = {**_index([_ent(ids[0], ["Dior"], "a1"), _ent(ids[1], ["Dior LaChance"], "a3")]),
               "editions": [{"textHash": th, "builtFrom": True}]}
        p.write_text(json.dumps(doc))
        assert ed.reapply(p) == {"applied": 1, "skipped": 0}
        assert len(json.loads(p.read_text())["entities"]) == 1
    # Undo takes the records away (the file as the merge left it is what undo restores over).
    p.write_text(json.dumps({**_index([_ent("dior", ["Dior"], "a1")]), "editions": [{"textHash": th, "builtFrom": True}]}))
    assert side.exists() and json.loads(side.read_text())["edits"]
    ed.undo(key, out["undo"])
    assert json.loads(side.read_text())["edits"] == []


def test_a_hand_merge_takes_the_pair_out_of_not_the_same_and_undo_puts_it_back(client, tmp_path):
    p, key = pair(tmp_path)
    assert client.post(f"/api/library/{key}/distinct", json={"a": "dior", "b": "dior-lachance"}).json()["ok"]
    body = {"manual": True, "pairs": [{"keep": "dior", "drop": "dior-lachance", "name": "Dior"}]}
    r = client.post(f"/api/library/{key}/merge", json=body).json()
    assert r["undistinct"] is True
    assert client.post(f"/api/library/{key}/undo/{r['undo']}").status_code == 200
    # Back as it was: still marked "not the same", so the pair is not offered.
    assert client.get(f"/api/library/{key}/duplicates").json()["pairs"] == []
    assert client.post(f"/api/library/{key}/merge", json=body).json()["undistinct"] is True


def test_a_hand_merge_name_must_be_one_of_the_two(client, tmp_path):
    p, key = pair(tmp_path)
    r = client.post(f"/api/library/{key}/merge", json={"manual": True, "pairs": [{"keep": "dior", "drop": "dior-lachance", "name": "Nobody"}]})
    assert r.status_code == 400
    assert len(json.loads(p.read_text())["entities"]) == 2


def test_a_hand_merge_is_refused_while_a_run_writes_the_index(client, tmp_path, monkeypatch):
    p, key = pair(tmp_path)
    from lorekeeper.web import identity
    monkeypatch.setattr(identity.Identity, "_busy", lambda self, items: True)
    r = client.post(f"/api/library/{key}/merge", json={"manual": True, "pairs": [{"keep": "dior", "drop": "dior-lachance"}]})
    assert r.status_code == 409 and len(json.loads(p.read_text())["entities"]) == 2
    assert client.post(f"/api/library/{key}/edits", json={"op": "set-display-name", "entity": "dior", "index": 0}).status_code == 409



def test_the_duplicates_answer_lists_the_pairs_marked_not_the_same(client, tmp_path):
    p, key = pair(tmp_path)
    assert client.get(f"/api/library/{key}/duplicates").json()["distinct"] == []
    client.post(f"/api/library/{key}/distinct", json={"a": "dior-lachance", "b": "dior"})
    assert client.get(f"/api/library/{key}/duplicates").json()["distinct"] == [["dior", "dior-lachance"]]


def test_a_hand_merge_accepts_a_name_the_entry_has_in_any_book_and_records_them_all(client, tmp_path):
    one, two, three = series(tmp_path)
    for p in (one, two, three):
        d = json.loads(p.read_text())
        d["editions"] = [{"textHash": ("abc"[(one, two, three).index(p)] * 64), "builtFrom": True}]
        d["entities"].append(_ent("other", ["Someone"], "a2"))
        p.write_text(json.dumps(d))
    key = "generated--one.lore"
    # "The Stranger" is on g only in books one and two; book three (the last) knows it as "The Black Lion".
    r = client.post(f"/api/library/{key}/merge", json={"manual": True, "pairs": [{"keep": "g", "drop": "other", "name": "The Stranger"}]})
    assert r.status_code == 200 and r.json()["merged"] == 1
    side = json.loads(next((tmp_path / "data" / "edits").glob("a*.json")).read_text())
    assert {n.casefold() for n in side["edits"][0]["target"]["keepNames"]} == {"the stranger", "gabriel", "the black lion"}


def test_only_a_pair_that_merges_leaves_not_the_same(client, tmp_path):
    ix = _index([_ent("a", ["Aa"], "a1"), _ent("b", ["Bb"], "a2"), _ent("c", ["Cc"], "a3")])
    put(tmp_path, "q", ix)
    key = "generated--q.lore"
    client.post(f"/api/library/{key}/distinct", json={"a": "a", "b": "b"})
    client.post(f"/api/library/{key}/distinct", json={"a": "a", "b": "zzz"})
    r = client.post(f"/api/library/{key}/merge", json={"manual": True, "pairs": [
        {"keep": "a", "drop": "zzz"}, {"keep": "a", "drop": "c"}]}).json()
    assert r["merged"] == 1 and "undistinct" not in r
    assert client.get(f"/api/library/{key}/duplicates").json()["distinct"] == [["a", "b"], ["a", "zzz"]]


def test_a_series_name_choice_is_redone_by_a_rebuild_of_any_book_and_undone_everywhere(client, tmp_path):
    paths = series(tmp_path)
    originals = []
    for n, p in enumerate(paths):
        d = json.loads(p.read_text())
        d["editions"] = [{"textHash": "abc"[n] * 64, "builtFrom": True}]
        p.write_text(json.dumps(d))
        originals.append(d)
    # Chosen from book two: book one holds the name (choose), book three does not (demote).
    r = post(client, "generated--two.lore", op="set-display-name", entity="g", index=1)
    after = [json.loads(p.read_text()) for p in paths]
    modes = {}
    for n in range(3):
        side = tmp_path / "data" / "edits" / f"{'abc'[n] * 64}.json"
        recs = json.loads(side.read_text())["edits"] if side.exists() else []
        modes[n] = [(e["op"].get("mode"), e["journal"]) for e in recs]
    assert modes == {0: [("choose", r["undo"])], 1: [("choose", r["undo"])], 2: [("demote", r["undo"])]}
    ed = editor_mod.Editor(None, SimpleNamespace(edition_path=lambda h: None), tmp_path / "data")
    for n in (0, 2, 1):   # a rebuild of each book alone puts its part back
        paths[n].write_text(json.dumps(originals[n]))
        got = ed.reapply(paths[n])
        assert got == {"applied": 1, "skipped": 0}, (n, got)
        assert names(json.loads(paths[n].read_text()), "g") == names(after[n], "g")
    assert names(after[2], "g") == [("The Black Lion", "alias", "a1")]
    # Undo removes every record.
    assert client.post("/api/library/generated--two.lore/undo/" + r["undo"]).status_code == 200
    for n in range(3):
        side = tmp_path / "data" / "edits" / f"{'abc'[n] * 64}.json"
        assert not side.exists() or json.loads(side.read_text())["edits"] == []


def test_a_name_choice_recorded_without_a_mode_still_applies_as_a_choice(tmp_path):
    ed, doc, path = fresh(tmp_path, [stranger()])
    record(ed, doc, {"op": "set-display-name", "entity": "gabriel", "index": 1}, {"entity": "gabriel", "text": "Gabriel"})
    assert ed.reapply(path) == {"applied": 1, "skipped": 0}
    assert ("Gabriel", "primary", "a3") in names(json.loads(path.read_text()), "gabriel")


def test_a_demote_record_in_a_book_that_now_has_the_name_chooses_it(tmp_path):
    ed, doc, path = fresh(tmp_path, [stranger()])
    record(ed, doc, {"op": "set-display-name", "entity": "gabriel", "value": "Gabriel", "mode": "demote"},
           {"entity": "gabriel", "text": "Gabriel"})
    assert ed.reapply(path) == {"applied": 1, "skipped": 0}
    assert names(json.loads(path.read_text()), "gabriel")[1] == ("Gabriel", "primary", "a3")


def test_a_demote_record_for_an_entry_that_is_gone_is_skipped(tmp_path):
    ed, doc, path = fresh(tmp_path, [_ent("other", ["Other"], "a1")])
    record(ed, doc, {"op": "set-display-name", "entity": "gabriel", "value": "Gabriel", "mode": "demote"},
           {"entity": "gabriel", "text": "Gabriel"})
    assert ed.reapply(path) == {"applied": 0, "skipped": 1}


def test_a_book_whose_names_did_not_change_still_gets_the_choice_recorded(client, tmp_path):
    def book(name, ents, n):
        d = {**_index(ents), "id": f"s.{name}", "series": {"id": "s", "book": name}, "editions": [{"textHash": "abc"[n] * 64, "builtFrom": True}]}
        return put(tmp_path, name, d)
    one = _ent("g", ["Gabriel"], "a1")                       # already the only primary
    two = _ent("g", ["The Stranger"], "a1")
    two["names"].append({"value": "Gabriel", "kind": "alias", "from": "a2"})
    three = _ent("g", ["The Black Lion"], "a1")
    three["names"][0]["kind"] = "alias"                     # a later book with no primary at all
    paths = [book("one", [one], 0), book("two", [two], 1), book("three", [three], 2)]
    (tmp_path / "data" / "indexes" / "s.series.json").write_text(json.dumps(
        {"lorekeeper": "0.1", "kind": "series", "id": "s", "title": "S",
         "books": [{"key": k, "title": k} for k in ("one", "two", "three")],
         "orders": {"publication": ["one", "two", "three"]}, "defaultOrder": "publication"}))
    before_one = paths[0].read_text()
    r = post(client, "generated--two.lore", op="set-display-name", entity="g", index=1)
    assert paths[0].read_text() == before_one      # not rewritten
    modes = {}
    for n in range(3):
        side = tmp_path / "data" / "edits" / f"{'abc'[n] * 64}.json"
        modes[n] = [e["op"]["mode"] for e in json.loads(side.read_text())["edits"]] if side.exists() else []
    assert modes == {0: ["choose"], 1: ["choose"], 2: ["demote"]}
    ed = editor_mod.Editor(None, SimpleNamespace(edition_path=lambda h: None), tmp_path / "data")
    # Rebuild book one with a generator that crowns "The Stranger"; book three with a primary crowned.
    d1 = json.loads(before_one)
    d1["entities"][0]["names"] = [{"value": "The Stranger", "kind": "primary", "from": "a1"},
                                  {"value": "Gabriel", "kind": "alias", "from": "a1"}]
    paths[0].write_text(json.dumps(d1))
    assert ed.reapply(paths[0]) == {"applied": 1, "skipped": 0}
    assert ("Gabriel", "primary", "a1") in names(json.loads(paths[0].read_text()), "g")
    assert ("The Stranger", "alias", "a1") in names(json.loads(paths[0].read_text()), "g")
    d3 = json.loads(paths[2].read_text())
    d3["entities"][0]["names"][0]["kind"] = "primary"
    paths[2].write_text(json.dumps(d3))
    assert ed.reapply(paths[2]) == {"applied": 1, "skipped": 0}
    assert names(json.loads(paths[2].read_text()), "g") == [("The Black Lion", "alias", "a1")]
    assert client.post("/api/library/generated--two.lore/undo/" + r["undo"]).status_code == 200
    for n in range(3):
        side = tmp_path / "data" / "edits" / f"{'abc'[n] * 64}.json"
        assert not side.exists() or json.loads(side.read_text())["edits"] == []


def test_a_recorded_merge_is_not_replayed_onto_ids_that_now_belong_to_other_people(tmp_path):
    ed, doc, path = fresh(tmp_path, [_ent("a", ["Zed"], "a1"), _ent("b", ["Yara"], "a2")])
    record(ed, doc, {"op": "merge", "keep": "a", "drop": "b", "name": None},
           {"keepNames": ["Dior"], "dropNames": ["Dior LaChance"]})
    before = path.read_text()
    assert ed.reapply(path) == {"applied": 0, "skipped": 1}
    assert path.read_text() == before


def test_a_recorded_merge_with_changed_ids_finds_its_people_by_name(tmp_path):
    ed, doc, path = fresh(tmp_path, [_ent("a", ["Zed"], "a1"), _ent("dior", ["Dior"], "a2"), _ent("dl", ["Dior LaChance"], "a3")])
    record(ed, doc, {"op": "merge", "keep": "a", "drop": "dl", "name": None},
           {"keepNames": ["Dior"], "dropNames": ["Dior LaChance"]})
    assert ed.reapply(path) == {"applied": 1, "skipped": 0}
    assert sorted(e["id"] for e in json.loads(path.read_text())["entities"]) == ["a", "dior"]


def test_an_entry_holding_two_people_is_never_merged_automatically(seen_identity, client, tmp_path):
    ix = _index([_ent("arthur", ["Arthur Holmwood", "Mr. Quincey P. Morris", "Quincey Morris"], "a1"),
                 _ent("mr-holmwood", ["Mr. Arthur Holmwood"], "a3")])
    p = tmp_path / "data" / "indexes" / "q.lore.json"
    p.write_text(json.dumps(ix))
    key = "generated--q.lore"
    ident = seen_identity[0]
    gid, _ = ident.group(key)
    from lorekeeper import merge as merge_mod

    def seed(st):
        st["judgeVersion"] = merge_mod.JUDGE_VERSION
        st.setdefault("verdicts", {}).setdefault(gid, {})["arthur|mr-holmwood"] = "same"
    ident.catalog.update_state(seed)
    assert ident.auto_merge(key) == {"merged": 0}
    assert len(json.loads(p.read_text())["entities"]) == 2
    pair_ = next(q for q in ident.duplicates(key)["pairs"] if q["drop"] == "mr-holmwood")
    assert pair_["sure"] is False and pair_["caution"]


def _auto(seen_identity, tmp_path, ents, verdict, stem):
    ix = _index([_ent(i, ns, a) for i, ns, a in ents])
    p = tmp_path / "data" / "indexes" / f"{stem}.lore.json"
    p.write_text(json.dumps(ix))
    key = f"generated--{stem}.lore"
    ident = seen_identity[0]
    gid, _ = ident.group(key)
    from lorekeeper import merge as merge_mod

    def seed(st):
        st["judgeVersion"] = merge_mod.JUDGE_VERSION
        st.setdefault("verdicts", {}).setdefault(gid, {})[f"{ents[0][0]}|{ents[1][0]}"] = verdict
    ident.catalog.update_state(seed)
    ident.auto_merge(key)
    return len(json.loads(p.read_text())["entities"]), ident, key


def test_a_judged_same_titled_surname_pair_still_merges_automatically(seen_identity, client, tmp_path):
    # Professor Snape / Severus Snape, Dr. Seward / John Seward: the judge read both entries and said same.
    n, ident, key = _auto(seen_identity, tmp_path, [("snape", ["Severus Snape"], "a1"), ("prof", ["Professor Snape"], "a3")], "same", "snape")
    assert n == 1
    n, _, _ = _auto(seen_identity, tmp_path, [("john", ["John Seward"], "a1"), ("dr", ["Dr. Seward"], "a3")], "same", "seward")
    assert n == 1


def test_the_relative_shape_merges_only_on_a_same_verdict(seen_identity, client, tmp_path):
    ents = [("mary", ["Mary Morstan", "Miss Morstan"], "a1"), ("captain", ["Captain Morstan"], "a3")]
    n, ident, key = _auto(seen_identity, tmp_path, ents, "different", "morstan-d")
    assert n == 2
    # Accepted: with "same" it merges, as before; the judge's reading of both entries is the guard here.
    n, _, _ = _auto(seen_identity, tmp_path, ents, "same", "morstan-s")
    assert n == 1


def test_a_union_conflict_is_never_merged_automatically(seen_identity, client, tmp_path):
    """"Edmund Hale" and "Nedley Brook" share only the alias "Ned": no verdict merges two full names."""
    ents = [("edmund", ["Edmund Hale", "Ned"], "a1"), ("nedley", ["Nedley Brook", "Ned"], "a3")]
    n, ident, key = _auto(seen_identity, tmp_path, ents, "same", "ned")
    assert n == 2
    pair_ = next(q for q in ident.duplicates(key)["pairs"] if q["drop"] == "nedley")
    assert pair_["sure"] is False and pair_["cautionKind"] == "two-people"


def test_a_proposal_is_cautioned_from_the_names_of_every_book(seen_identity, client, tmp_path):
    """Book 1's entry holds two people; book 2's copy holds one name. The caution reads both."""
    one = _index([_ent("arthur", ["Arthur Holmwood", "Quincey Morris"], "a1"), _ent("art", ["Art"], "a2")])
    two = _index([_ent("arthur", ["Arthur Holmwood"], "a1"), _ent("art", ["Art"], "a2")])
    ident = seen_identity[0]
    items = [{"source": "generated", "doc": one, "key": "k1"}, {"source": "generated", "doc": two, "key": "k2"}]
    ident.group = lambda key: ("g", items)
    ident._candidates = lambda gid, its: []
    ident._proposals = lambda gid, docs: [{"keep": "arthur", "drop": "art"}]
    ident.verdicts = lambda gid: {"arthur|art": "same"}
    ident._busy = lambda its: False
    ident._texted = lambda gid: {}
    ident._tried.add("g")
    out = ident.duplicates("any")
    p = next(q for q in out["pairs"] if q["drop"] == "art")
    assert p["sure"] is False and p["cautionKind"] == "two-people"
