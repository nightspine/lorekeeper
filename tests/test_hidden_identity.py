"""A hidden identity is never joined before the book reveals it: the join audit (`joins`), the merge guards (a pair
the judge marked hidden, a fold that would make an entry show two names before the text links them), a merge given
the paragraph of the reveal, and splitting an entry back in two. Every name and sentence here is invented."""

import json

import pytest

from lorekeeper import epub, joins, merge, text, validate

from .test_merge import _ent, _index


def blocks_of(paras):
    return [epub.Block(seq=i, spine=0, words=text.words(p), raw=p) for i, p in enumerate(paras)]


def doc_for(blocks, ents, seqs=None, events=(), relations=()):
    """An index over `blocks` with an anchor `a<seq>` on each of `seqs` (default: every block of 6+ words)."""
    seqs = seqs if seqs is not None else [b.seq for b in blocks if len(b.words) >= 6]
    d = _index(ents, relations, events)
    d["anchors"] = [{"id": f"a{s}", "fp": blocks[s].fingerprint, "seq": s} for s in seqs]
    d["coverage"] = {"complete": True, "through": f"a{seqs[-1]}"}
    d["editions"] = [{"textHash": text.text_hash(b.words for b in blocks), "builtFrom": True}]
    return d


def person(eid, names):
    """names: [(value, seq)]; the first is primary."""
    return {"id": eid, "type": "person", "from": f"a{names[0][1]}",
            "names": [{"value": v, "kind": "primary" if i == 0 else "alias", "from": f"a{s}"} for i, (v, s) in enumerate(names)],
            "facets": []}


# ---- the audit ---------------------------------------------------------------------------------------------------

BOOK = blocks_of([
    "The rebels whispered that Ashen would come for the mines.",           # 0
    "Rain fell on the camp for three long and miserable days.",            # 1
    "Tobin Hale taught the young recruits how to hold a blade.",           # 2
    "Nobody in the barracks slept well during that long winter.",          # 3
    "Sevro, whom the others call Goblin, laughed at the new recruits.",    # 4
    "The recruits marched north beneath a grey and heavy sky.",            # 5
    "Tobin Hale pulled off the mask and told them he was the one.",        # 6
    "Everyone in the hall now knew that Ashen had been teaching them.",    # 7
])


def test_an_alias_named_in_the_same_paragraph_is_no_early_join():
    d = doc_for(BOOK, [person("sevro", [("Sevro", 4), ("Goblin", 4)])])
    assert joins.early_joins(d, BOOK) == []


def test_forms_of_one_name_are_one_group():
    assert joins.name_groups(["Tobin Hale", "Tobin", "Mr. Hale", "Ashen"]) == [["Tobin Hale", "Tobin", "Mr. Hale"], ["Ashen"]]


def test_names_shown_together_before_the_text_links_them_are_an_early_join():
    d = doc_for(BOOK, [person("ashen", [("Ashen", 0), ("Tobin Hale", 2)])])
    [j] = joins.early_joins(d, BOOK)
    # Shown together from block 2; the first paragraphs that hold a name of each, or neighbours, are 6 and 7.
    assert (j.entity, j.names_a, j.names_b, j.anchor, j.shown, j.linked) == ("ashen", ["Ashen"], ["Tobin Hale"], "a2", 2, 6)
    assert j.shown_pct < j.linked_pct and not j.unused
    assert "joins Ashen and Tobin Hale" in j.line()
    # Named from the paragraph after the link: fine.
    later = doc_for(BOOK, [person("ashen", [("Ashen", 0), ("Tobin Hale", 7)])])
    assert joins.early_joins(later, BOOK) == []


def test_neighbouring_paragraphs_link_from_the_first_of_the_two():
    assert joins.first_link([6], [7]) == 6 and joins.first_link([0, 9], [5]) is None and joins.first_link([3], [3]) == 3


def test_a_name_the_text_never_uses_is_reported_as_unused():
    d = doc_for(BOOK, [person("ashen", [("Ashen", 0), ("the Masked Teacher", 2)])])
    [j] = joins.early_joins(d, BOOK)
    assert j.linked is None and j.unused == ["the Masked Teacher"]


def test_two_names_first_joined_in_a_later_book_are_caught_in_the_earlier_one():
    one = blocks_of([
        "The rebels whispered that Ashen would come for the mines.",
        "Rain fell on the camp for three long and miserable days.",
        "Tobin Hale taught the young recruits how to hold a blade.",
    ])
    two = blocks_of([
        "Tobin Hale returned to the academy at the start of spring.",
        "The students had not forgotten the long and bitter winter.",
        "Tobin Hale pulled off the mask, and the hall saw that he was Ashen.",
    ])
    three = blocks_of([
        "Ashen rode into the valley at the head of the army.",
        "The free people cheered from every roof along the road.",
        "Tobin Hale had no reason to hide his old face anymore.",
    ])
    d1 = doc_for(one, [person("ashen", [("Ashen", 0), ("Tobin Hale", 2)])])
    assert [j.linked for j in joins.early_joins(d1, one)] == [None]
    d2 = doc_for(two, [person("ashen", [("Tobin Hale", 0), ("Ashen", 2)])])
    assert joins.early_joins(d2, two, earlier=[one]) == []   # both shown only from the paragraph that links them
    d2early = doc_for(two, [person("ashen", [("Tobin Hale", 0), ("Ashen", 0)])])
    assert [j.linked for j in joins.early_joins(d2early, two, earlier=[one])] == [2]
    # The third book's own text never links them, but the second book did: read before it begins.
    d3 = doc_for(three, [person("ashen", [("Ashen", 0), ("Tobin Hale", 2)])])
    assert joins.early_joins(d3, three, earlier=[one, two]) == []
    assert len(joins.early_joins(d3, three)) == 1


def test_only_people_and_creatures_are_audited():
    d = doc_for(BOOK, [{**person("x", [("Ashen", 0), ("Tobin Hale", 2)]), "type": "place"}])
    assert joins.early_joins(d, BOOK) == []


def test_validate_warns_and_audit_joins_lists_them(tmp_path, capsys):
    from lorekeeper import cli

    from .test_generate import make_epub
    path = make_epub(tmp_path / "b.epub", ch1=[
        "The rebels whispered that Ashen would come for the mines.",
        "Rain fell on the camp for three long and miserable days.",
        "Tobin Hale taught the young recruits how to hold a blade."], ch2=[
        "Tobin Hale pulled off the mask and told them he was Ashen."])
    book = epub.read(path)
    d = doc_for(book.blocks, [person("ashen", [("Ashen", 1), ("Tobin Hale", 3)])])
    ix = tmp_path / "b.lore.json"
    ix.write_text(json.dumps(d))
    cli.main(["validate", str(ix), "--epub", str(path)])
    out = capsys.readouterr().out
    assert "entities[0]" in out and "joins Ashen and Tobin Hale at" in out and "before the text links them" in out
    assert cli.main(["audit-joins", str(ix), "--epub", str(path)]) == 0
    got = capsys.readouterr()
    line = got.out.strip()
    assert line.startswith(str(ix)) and "Ashen (ashen)" in line and "Ashen + Tobin Hale" in line and "\tC " in line
    assert "1 early join(s)" in got.err


# ---- merge.merge with a reveal ---------------------------------------------------------------------------------

def _book(name, ents):
    return {**_index(ents), "id": f"s.{name}", "series": {"id": "s", "book": name},
            "editions": [{"textHash": {"one": "a", "two": "b", "three": "c"}[name] * 64, "builtFrom": True}]}


def test_a_reveal_leaves_earlier_books_alone_links_the_reveal_book_and_folds_later_ones():
    one = _book("one", [_ent("ares", ["Ares"], "a1", facets=[("a1", "Leads the rebels.")]),
                        _ent("fitch", ["Fitchner"], "a2", facets=[("a2", "A teacher.")])])
    two = _book("two", [_ent("ares", ["Ares"], "a1"), _ent("fitch", ["Fitchner"], "a2")])
    three = _book("three", [_ent("ares", ["Ares"], "a1"), _ent("fitch", ["Fitchner"], "a2", facets=[("a3", "Rebuilds the mines.")])])
    three["entities"][1]["facets"][0]["id"] = "three.fitch.0"
    before = json.dumps(one, sort_keys=True)
    changed = merge.merge([one, two, three], "ares", "fitch", reveal={0: None, 1: "a4"})
    assert changed == [1, 2]
    assert json.dumps(one, sort_keys=True) == before
    ents = {e["id"]: e for e in two["entities"]}
    assert [(n["value"], n["kind"], n["from"]) for n in ents["ares"]["names"]] == [("Ares", "primary", "a1"), ("Fitchner", "alias", "a4")]
    assert [(n["value"], n["kind"], n["from"]) for n in ents["fitch"]["names"]] == [("Fitchner", "primary", "a2"), ("Ares", "alias", "a4")]
    assert [e["id"] for e in three["entities"]] == ["ares"]
    assert {(n["value"], n["from"]) for n in three["entities"][0]["names"]} == {("Ares", "a1"), ("Fitchner", "a2")}
    assert validate.check_index(two, prior=[one]) == [] and validate.check_index(three, prior=[one, two]) == []


def test_a_reveal_before_an_entry_appears_names_it_from_its_own_point():
    two = _book("two", [_ent("ares", ["Ares"], "a3"), _ent("fitch", ["Fitchner"], "a1")])
    merge.link(two, "ares", "fitch", "a2", {"ares": "Ares", "fitch": "Fitchner"})
    ents = {e["id"]: e for e in two["entities"]}
    assert ents["ares"]["names"][-1] == {"value": "Fitchner", "kind": "alias", "from": "a3"}
    assert ents["ares"]["from"] == "a3" and ents["fitch"]["names"][-1]["from"] == "a2"
    # Already named so: nothing added.
    assert merge.link(two, "ares", "fitch", "a2", {"ares": "Ares", "fitch": "Fitchner"}) is False
    with pytest.raises(ValueError):
        merge.link(two, "ares", "fitch", "a9", {"ares": "Ares", "fitch": "Fitchner"})


# ---- the web app: the production case shape --------------------------------------------------------------------

fastapi = pytest.importorskip("fastapi")

from lorekeeper.web import editor as editor_mod  # noqa: E402

from .test_editor_names_merges import seen_identity  # noqa: E402, F401
from .test_generate import make_epub  # noqa: E402
from .test_web import client  # noqa: E402, F401

# Two chapters per book; seq 0 and the chapter-two heading are short headings.
B1 = (["Ashen sent word to the miners through the dark tunnels.",
       "Rain fell on the camp for three long and miserable days.",
       "Tobin Hale taught the young recruits how to hold a blade.",
       "Nobody in the barracks slept well during that long winter."],
      ["The recruits marched north beneath a grey and heavy sky.",
       "Soldiers loyal to Ashen waited in the hills beyond the river."])
B2 = (["Tobin Hale returned to the academy at the start of spring.",
       "The students had not forgotten the long and bitter winter.",
       "Ashen's raiders burned the granaries along the eastern road."],
      ["The council met in secret beneath the old citadel walls.",
       "Tobin Hale pulled off the mask, and the hall saw that he was Ashen.",
       "Nobody spoke for a long while after the hall went quiet."])
B3 = (["Ashen rode into the valley at the head of the free army.",
       "Tobin Hale had no reason to hide his old face from anyone now."],
      ["The mines reopened under the banners of the free people.",
       "Children played again in the yards beside the great forges."])


def _upload(client, tmp_path, name, chapters):
    path = make_epub(tmp_path / f"{name}.epub", title=name.title(), ch1=chapters[0], ch2=chapters[1])
    r = client.post("/api/books", files={"file": (f"{name}.epub", path.read_bytes(), "application/epub+zip")})
    assert r.status_code == 200, r.text
    return epub.read(path)


def _write(tmp_path, name, book, ents, seqs=None):
    d = doc_for(book.blocks, ents, seqs)
    d["id"], d["series"] = f"s.{name}", {"id": "s", "book": name}
    p = tmp_path / "data" / "indexes" / f"{name}.lore.json"
    p.write_text(json.dumps(d))
    return p, f"generated--{name}.lore"


def _series(tmp_path, names):
    (tmp_path / "data" / "indexes" / "s.series.json").write_text(json.dumps(
        {"lorekeeper": "0.1", "kind": "series", "id": "s", "title": "S", "books": [{"key": k, "title": k} for k in names],
         "orders": {"publication": list(names)}, "defaultOrder": "publication"}))


@pytest.fixture
def saga(client, tmp_path):
    """Three books. Ashen (a rebel leader) and Tobin Hale (a teacher) are two entries in every book; the second book
    reveals they are one at seq 6 ("Tobin Hale pulled off the mask..."), the first never says so."""
    books = [_upload(client, tmp_path, n, ch) for n, ch in (("one", B1), ("two", B2), ("three", B3))]
    out = []
    for name, book, a, t in (("one", books[0], 1, 3), ("two", books[1], 3, 1), ("three", books[2], 1, 2)):
        ents = [person("ashen", [("Ashen", a)]), person("tobin", [("Tobin Hale", t)])]
        out.append(_write(tmp_path, name, book, ents))
    _series(tmp_path, ["one", "two", "three"])
    return books, out


def _judge(ident, key, verdict="same", hidden=True):
    gid, _ = ident.group(key)

    def seed(st):
        st["judgeVersion"] = merge.JUDGE_VERSION
        st.setdefault("verdicts", {}).setdefault(gid, {})["ashen|tobin"] = verdict
        st.setdefault("hidden", {}).setdefault(gid, {})["ashen|tobin"] = hidden
        st.setdefault("because", {}).setdefault(gid, {})["ashen|tobin"] = "B unmasks himself as A late in book two."
        # The names alone never pair them: a model proposed it from the descriptions.
        st.setdefault("proposals", {})[gid] = {"sig": ident._cast_sig(docs), "pairs": [{"keep": "ashen", "drop": "tobin"}]}
    _, items = ident.group(key)
    docs = [it["doc"] for it in items]
    ident.catalog.update_state(seed)
    ident._tried.add(gid)       # no background check in these tests
    return gid


def _names(p, eid):
    return [(n["value"], n["from"]) for e in json.loads(p.read_text())["entities"] if e["id"] == eid for n in e["names"]]


def test_a_hidden_pair_is_never_merged_in_one_click(seen_identity, client, saga):
    _, [(p1, k1), (p2, k2), (p3, k3)] = saga
    ident = seen_identity[0]
    _judge(ident, k1)
    before = [p.read_bytes() for p in (p1, p2, p3)]
    for body in ({"pairs": [{"keep": "ashen", "drop": "tobin"}]},
                 {"pairs": [{"keep": "tobin", "drop": "ashen"}]},
                 {"manual": True, "pairs": [{"keep": "ashen", "drop": "tobin", "name": "Ashen"}]}):
        r = client.post(f"/api/library/{k1}/merge", json=body)
        assert r.status_code == 409, r.text
        assert r.json() == {"detail": "The book keeps it hidden that these are one until later. Give the paragraph "
                                      "where it is revealed.", "code": "hidden-identity"}
    assert [p.read_bytes() for p in (p1, p2, p3)] == before
    assert ident.auto_merge(k1) == {"merged": 0}
    pair = next(q for q in client.get(f"/api/library/{k1}/duplicates").json()["pairs"] if {q["keep"], q["drop"]} == {"ashen", "tobin"})
    assert pair["hidden"] is True and pair["sure"] is False and pair["because"]


def test_a_merge_given_the_reveal_joins_them_only_from_there(seen_identity, client, saga, tmp_path):
    books, [(p1, k1), (p2, k2), (p3, k3)] = saga
    ident = seen_identity[0]
    gid = _judge(ident, k1)
    before1 = p1.read_bytes()
    r = client.post(f"/api/library/{k2}/merge", json={"pairs": [{"keep": "ashen", "drop": "tobin"}],
                                                       "reveal": {"book": k2, "seq": 6}})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["merged"] == 1 and out["revealed"] is True
    assert p1.read_bytes() == before1                                     # the first book: untouched
    d2 = json.loads(p2.read_text())
    reveal = next(a["id"] for a in d2["anchors"] if a["seq"] == 6)
    assert _names(p2, "ashen") == [("Ashen", "a3"), ("Tobin Hale", reveal)]
    assert _names(p2, "tobin") == [("Tobin Hale", "a1"), ("Ashen", reveal)]
    d3 = json.loads(p3.read_text())
    assert [e["id"] for e in d3["entities"]] == ["ashen"]                 # the third book: folded
    assert {v for v, _ in _names(p3, "ashen")} == {"Ashen", "Tobin Hale"}
    assert [i for i in validate.check_index(d2) if i.level == "error"] == []
    # Not offered again; recorded for both changed books with how each takes it.
    assert not [q for q in client.get(f"/api/library/{k1}/duplicates").json()["pairs"] if {q["keep"], q["drop"]} == {"ashen", "tobin"}]
    side = {p.name: json.loads(p.read_text())["edits"] for p in (tmp_path / "data" / "edits").glob("*.json")}
    th = {n: d["editions"][0]["textHash"] for n, d in (("one", json.loads(p1.read_text())), ("two", d2), ("three", d3))}
    assert f"{th['one']}.json" not in side
    rec2 = side[f"{th['two']}.json"][0]["op"]
    assert rec2["reveal"] == {"book": "two", "seq": 6, "shown": {"ashen": "Ashen", "tobin": "Tobin Hale"}}
    assert side[f"{th['three']}.json"][0]["op"]["reveal"]["book"] == "two"

    # A rebuild of the reveal book links them again from the paragraph; one of the third book folds them.
    ed = editor_mod.Editor(None, ident.library, tmp_path / "data")
    for p, name, book, a, t in ((p2, "two", books[1], 3, 1), (p3, "three", books[2], 1, 2)):
        _write(tmp_path, name, book, [person("ashen", [("Ashen", a)]), person("tobin", [("Tobin Hale", t)])])
        assert ed.reapply(p) == {"applied": 1, "skipped": 0}
    assert _names(p2, "tobin")[-1] == ("Ashen", reveal) and _names(p2, "ashen")[-1] == ("Tobin Hale", reveal)
    assert [e["id"] for e in json.loads(p3.read_text())["entities"]] == ["ashen"]

    # Undo forgets it, and the pair is suggested again (still hidden).
    assert ident.catalog.state()["revealed"][gid] == [["ashen", "tobin", "two"]]
    assert client.post(f"/api/library/{k2}/undo/{out['undo']}").status_code == 200
    assert ident.catalog.state()["revealed"][gid] == []
    assert [q["hidden"] for q in client.get(f"/api/library/{k1}/duplicates").json()["pairs"]
            if {q["keep"], q["drop"]} == {"ashen", "tobin"}] == [True]


def test_a_reveal_needs_a_book_of_the_series_and_a_paragraph(seen_identity, client, saga):
    _, [(p1, k1), (p2, k2), (p3, k3)] = saga
    _judge(seen_identity[0], k1)
    for reveal in ({"book": "nope", "seq": 6}, {"book": k2, "seq": "six"}, {"book": k2, "seq": 999}, {"book": k2}):
        r = client.post(f"/api/library/{k2}/merge", json={"pairs": [{"keep": "ashen", "drop": "tobin"}], "reveal": reveal})
        assert r.status_code == 400, (reveal, r.text)


def test_a_merge_that_would_join_names_before_the_text_links_them_is_refused(seen_identity, client, saga):
    """No judge verdict at all: the book's own text decides."""
    _, [(p1, k1), (p2, k2), (p3, k3)] = saga
    ident = seen_identity[0]
    gid, _ = ident.group(k1)
    ident._tried.add(gid)
    r = client.post(f"/api/library/{k1}/merge", json={"pairs": [{"keep": "ashen", "drop": "tobin"}]})
    assert r.status_code == 409 and r.json()["code"] == "early-join"
    assert r.json()["detail"].startswith("The book keeps it hidden")
    # An automatic merge skips it rather than failing.
    def seed(st):
        st["judgeVersion"] = merge.JUDGE_VERSION
        st.setdefault("verdicts", {}).setdefault(gid, {})["ashen|tobin"] = "same"
    ident.catalog.update_state(seed)
    assert ident.merge(k1, [("ashen", "tobin", None)], auto=True) == {"merged": 0, "files": 0, "skipped": 1}


def test_a_merge_the_text_supports_goes_through(seen_identity, client, tmp_path):
    book = _upload(client, tmp_path, "solo", (
        ["The rebels whispered that a hero would come for the mines.",
         "Sevro, whom the others call Goblin, laughed at the new recruits.",
         "Rain fell on the camp for three long and miserable days."],
        ["The recruits marched north beneath a grey and heavy sky.",
         "Goblin cut the ropes of the bridge before anyone could stop him."]))
    p, key = _write(tmp_path, "solo", book, [person("sevro", [("Sevro", 2)]), person("goblin", [("Goblin", 2)])])
    d = json.loads(p.read_text())
    d.pop("series")
    p.write_text(json.dumps(d))
    r = client.post(f"/api/library/{key}/merge", json={"pairs": [{"keep": "sevro", "drop": "goblin"}]})
    assert r.status_code == 200 and r.json()["merged"] == 1, r.text


# ---- splitting an entry ----------------------------------------------------------------------------------------

def test_split_entity_moves_names_details_events_and_ties_into_a_new_entry(client, tmp_path):
    ares = _ent("ares", ["Ares", "Fitchner", "Proctor Fitchner"], "a1", facets=[("a1", "Leads the rebels."), ("a2", "Teaches the recruits.")])
    ares["names"][1]["from"] = ares["names"][2]["from"] = "a2"
    other = _ent("pupil", ["Pupil"], "a1")
    ix = _index([ares, other],
                relations=[{"id": "r1", "src": "pupil", "dst": "ares", "label": "student of", "from": "a2", "basis": "stated", "evidence": ["a2"]},
                           {"id": "r2", "src": "ares", "dst": "pupil", "label": "hunted by", "from": "a1", "basis": "stated", "evidence": ["a1"]}],
                events=[{"id": "e1", "from": "a3", "summary": "The teacher marks the pupil's sparring.", "entities": ["ares", "pupil"], "evidence": ["a3"]},
                        {"id": "e2", "from": "a1", "summary": "The rebels burn the depot.", "entities": ["ares"], "evidence": ["a1"]}])
    p = tmp_path / "data" / "indexes" / "sp.lore.json"
    p.write_text(json.dumps({**ix, "editions": [{"textHash": "d" * 64, "builtFrom": True}]}))
    key = "generated--sp.lore"
    op = {"op": "split-entity", "entity": "ares", "names": [1, 2], "facets": ["ares.1"], "events": ["e1"],
          "relations": ["r1"], "name": "Fitchner"}
    r = client.post(f"/api/library/{key}/edits", json=op)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["id"] == "fitchner" and out["what"] == "Split Fitchner, Proctor Fitchner off Ares"
    d = json.loads(p.read_text())
    ents = {e["id"]: e for e in d["entities"]}
    assert [n["value"] for n in ents["ares"]["names"]] == ["Ares"] and [f["id"] for f in ents["ares"]["facets"]] == ["ares.0"]
    assert [(n["value"], n["kind"]) for n in ents["fitchner"]["names"]] == [("Fitchner", "primary"), ("Proctor Fitchner", "alias")]
    assert ents["fitchner"]["from"] == "a2" and ents["fitchner"]["type"] == "person"
    assert [f["id"] for f in ents["fitchner"]["facets"]] == ["ares.1"]
    evs = {e["id"]: e for e in d["events"]}
    assert evs["e1"]["entities"] == ["fitchner", "pupil"] and evs["e2"]["entities"] == ["ares"]
    rels = {x["id"]: x for x in d["relations"]}
    assert rels["r1"]["dst"] == "fitchner" and rels["r2"]["src"] == "ares"
    assert [i for i in validate.check_index(d) if i.level == "error"] == []
    side = json.loads((tmp_path / "data" / "edits" / f"{'d' * 64}.json").read_text())["edits"]
    assert side[-1]["target"] == {"entity": "ares", "names": ["Fitchner", "Proctor Fitchner"], "facets": ["Teaches the recruits."],
                                  "events": ["The teacher marks the pupil's sparring."], "relations": [["pupil", "ares", "student of"]]}
    # Undo, then a rebuild (new facet ids, the same texts) gets the same split from the record.
    assert client.post(f"/api/library/{key}/undo/{out['undo']}").status_code == 200
    assert [e["id"] for e in json.loads(p.read_text())["entities"]] == ["ares", "pupil"]
    ed = editor_mod.Editor(None, type("L", (), {"edition_path": staticmethod(lambda h: None)})(), tmp_path / "data")
    ed._record(json.loads(p.read_text()), side[-1]["op"], side[-1]["target"], "j1")
    rebuilt = json.loads(p.read_text())
    for e in rebuilt["entities"]:
        for f in e["facets"]:
            f["id"] = f["id"].replace("ares.", "ares-x.")
    rebuilt["events"][0]["id"] = "e9"
    p.write_text(json.dumps(rebuilt))
    assert ed.reapply(p) == {"applied": 1, "skipped": 0}
    d = json.loads(p.read_text())
    ents = {e["id"]: e for e in d["entities"]}
    assert [f["text"] for f in ents["fitchner"]["facets"]] == ["Teaches the recruits."]
    assert next(e for e in d["events"] if e["id"] == "e9")["entities"] == ["fitchner", "pupil"]


def test_split_entity_refuses_what_it_cannot_do(client, tmp_path):
    ares = _ent("ares", ["Ares", "Fitchner"], "a1", facets=[("a1", "Leads the rebels.")])
    ares["names"][1]["from"] = "a3"
    p = tmp_path / "data" / "indexes" / "sq.lore.json"
    p.write_text(json.dumps(_index([ares])))
    key = "generated--sq.lore"
    for op, words in (({"names": [0, 1]}, "at least one name"),
                      ({"names": []}, "one or more"),
                      ({"names": [7]}, "one or more"),
                      ({"names": [1], "facets": ["ares.0"]}, "before its first name"),
                      ({"names": [0]}, "move it too"),
                      ({"names": [1], "name": "Ares"}, "names that move"),
                      ({"names": [1], "events": ["nope"]}, "not an event")):
        r = client.post(f"/api/library/{key}/edits", json={"op": "split-entity", "entity": "ares", **op})
        assert r.status_code == 400 and words in r.json()["detail"], (op, r.text)
    assert len(json.loads(p.read_text())["entities"]) == 1
