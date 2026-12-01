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

FILL = ["Rain fell on the camp for three long and miserable days.",
        "Nobody in the barracks slept well during that long winter.",
        "The recruits marched north beneath a grey and heavy sky.",
        "Smoke rose from the forges all through the cold morning.",
        "The river ran high and brown after the spring storms.",
        "Bread was short in the camp until the convoy arrived."]

BOOK = blocks_of([
    "The rebels whispered that Ashen would come for the mines.",           # 0
    FILL[0], FILL[1],                                                      # 1, 2
    "Tobin Hale taught the young recruits how to hold a blade.",           # 3
    FILL[2], FILL[3], FILL[4],                                             # 4-6
    "Sevro, whom the others call Goblin, laughed at the new recruits.",    # 7
    FILL[5], FILL[0] + " Again.", FILL[1] + " Again.",                     # 8-10
    "Tobin Hale pulled off the mask and told them he was the one.",        # 11
    "Everyone in the hall now knew that Ashen had been teaching them.",    # 12
])


def test_an_alias_named_in_the_same_paragraph_is_no_early_join():
    d = doc_for(BOOK, [person("sevro", [("Sevro", 7), ("Goblin", 7)])])
    assert joins.early_joins(d, BOOK) == []


def test_forms_of_one_name_are_one_group():
    assert joins.name_groups(["Tobin Hale", "Tobin", "Mr. Hale", "Ashen"]) == [["Tobin Hale", "Tobin", "Mr. Hale"], ["Ashen"]]


def test_names_shown_together_before_the_text_links_them_are_an_early_join():
    d = doc_for(BOOK, [person("ashen", [("Ashen", 0), ("Tobin Hale", 3)])])
    [j] = joins.early_joins(d, BOOK)
    # Shown together from block 3; neighbouring paragraphs 11 and 12 are the first to hold one of each.
    assert (j.entity, j.names_a, j.names_b, j.anchor, j.shown, j.linked) == ("ashen", ["Ashen"], ["Tobin Hale"], "a3", 3, 11)
    assert j.shown_pct < j.linked_pct and not j.unused
    assert "joins Ashen and Tobin Hale" in j.line()
    # Named from the paragraph that links them: fine.
    later = doc_for(BOOK, [person("ashen", [("Ashen", 0), ("Tobin Hale", 11)])])
    assert joins.early_joins(later, BOOK) == []


def test_neighbouring_paragraphs_link_from_the_first():
    assert joins.first_link([6], [7]) == 6 and joins.first_link([0, 9], [5]) is None and joins.first_link([3], [3]) == 3
    # Two apart is a passing co-mention, not a link ("Fitchner" in a toast, "Ares" two paragraphs on).
    assert joins.first_link([6], [8]) is None


def test_a_name_is_used_whatever_the_order_of_its_words():
    book = blocks_of(["Proctor Mercury taught the evening class in the tower.", FILL[0], FILL[1], FILL[2],
                      "Loki tore away the golden mask: it was Proctor Mercury."])
    d = doc_for(book, [person("m", [("Mercury Proctor", 0), ("Loki", 0)])])
    [j] = joins.early_joins(d, book)
    assert j.linked == 4 and not j.unused       # used at 0 and 4, never as "Mercury Proctor"


def test_links_are_transitive():
    book = blocks_of(["They call him Lazarus now; his mother named him Darrow.", FILL[0], FILL[1], FILL[2],
                      "Darrow took a new name in the school: Reaper.", FILL[3]])
    # Lazarus and Reaper are never near each other, but each is linked to Darrow before both are shown.
    d = doc_for(book, [person("d", [("Darrow", 0), ("Lazarus", 0), ("Reaper", 4)])])
    assert joins.early_joins(d, book) == []
    early = doc_for(book, [person("d", [("Darrow", 0), ("Lazarus", 0), ("Reaper", 0)])])
    assert sorted((j.names_a[0], j.names_b[0], j.linked) for j in joins.early_joins(early, book)) == [
        ("Darrow", "Reaper", 4), ("Lazarus", "Reaper", 4)]


def test_a_name_the_text_never_uses_is_reported_as_unused():
    d = doc_for(BOOK, [person("ashen", [("Ashen", 0), ("the Masked Teacher", 3)])])
    [j] = joins.early_joins(d, BOOK)
    assert j.linked is None and j.unused == ["the Masked Teacher"]


def test_two_names_first_joined_in_a_later_book_are_caught_in_the_earlier_one():
    one = blocks_of(["The rebels whispered that Ashen would come for the mines.", FILL[0], FILL[1], FILL[2],
                     "Tobin Hale taught the young recruits how to hold a blade."])
    two = blocks_of(["Tobin Hale returned to the academy at the start of spring.", FILL[0], FILL[1], FILL[2],
                     "Tobin Hale pulled off the mask, and the hall saw that he was Ashen."])
    three = blocks_of(["Ashen rode into the valley at the head of the army.", FILL[3], FILL[4], FILL[5],
                       "Tobin Hale had no reason to hide his old face anymore."])
    d1 = doc_for(one, [person("ashen", [("Ashen", 0), ("Tobin Hale", 4)])])
    assert [j.linked for j in joins.early_joins(d1, one)] == [None]
    d2 = doc_for(two, [person("ashen", [("Tobin Hale", 0), ("Ashen", 4)])])
    assert joins.early_joins(d2, two, earlier=[one]) == []   # both shown only from the paragraph that links them
    d2early = doc_for(two, [person("ashen", [("Tobin Hale", 0), ("Ashen", 0)])])
    assert [j.linked for j in joins.early_joins(d2early, two, earlier=[one])] == [4]
    # The third book's own text never links them, but the second book did: read before it begins.
    d3 = doc_for(three, [person("ashen", [("Ashen", 0), ("Tobin Hale", 4)])])
    assert joins.early_joins(d3, three, earlier=[one, two]) == []
    assert len(joins.early_joins(d3, three)) == 1


def test_only_people_and_creatures_are_audited():
    d = doc_for(BOOK, [{**person("x", [("Ashen", 0), ("Tobin Hale", 2)]), "type": "place"}])
    assert joins.early_joins(d, BOOK) == []


def test_validate_warns_and_audit_joins_lists_them(tmp_path, capsys):
    from lorekeeper import cli

    from .test_generate import make_epub
    path = make_epub(tmp_path / "b.epub", ch1=[
        "The rebels whispered that Ashen would come for the mines.", FILL[0], FILL[1], FILL[2],
        "Tobin Hale taught the young recruits how to hold a blade."], ch2=[FILL[3], FILL[4],
        "Tobin Hale pulled off the mask and told them he was Ashen."])
    book = epub.read(path)
    d = doc_for(book.blocks, [person("ashen", [("Ashen", 1), ("Tobin Hale", 5)])])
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

# Two chapters per book; seq 0 and the chapter-two heading (seq 6) are short headings. Names of the two never stand
# within two paragraphs of each other, except in book two's reveal (seq 9).
B1 = (["Ashen sent word to the miners through the dark tunnels.", FILL[0], FILL[1],
       "Tobin Hale taught the young recruits how to hold a blade.", FILL[2]],
      [FILL[3], FILL[4], "Soldiers loyal to Ashen waited in the hills beyond the river."])
B2 = (["Tobin Hale returned to the academy at the start of spring.", FILL[0], FILL[1], FILL[2],
       "Ashen's raiders burned the granaries along the eastern road."],
      [FILL[3], FILL[4], "Tobin Hale pulled off the mask, and the hall saw that he was Ashen.", FILL[5]])
B3 = (["Ashen rode into the valley at the head of the free army.", FILL[0], FILL[1], FILL[2],
       "Tobin Hale had no reason to hide his old face from anyone now."],
      [FILL[3], FILL[4], FILL[5]])
POS = {"one": (1, 4), "two": (5, 1), "three": (1, 5)}      # (Ashen's seq, Tobin Hale's seq) in each book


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


def _series(tmp_path, names, **orders):
    (tmp_path / "data" / "indexes" / "s.series.json").write_text(json.dumps(
        {"lorekeeper": "0.1", "kind": "series", "id": "s", "title": "S", "books": [{"key": k, "title": k} for k in names],
         "orders": {"publication": list(names), **orders}, "defaultOrder": "publication"}))


@pytest.fixture
def saga(client, tmp_path):
    """Three books. Ashen (a rebel leader) and Tobin Hale (a teacher) are two entries in every book; the second book
    reveals they are one at seq 9 ("Tobin Hale pulled off the mask..."), the first never says so."""
    books = [_upload(client, tmp_path, n, ch) for n, ch in (("one", B1), ("two", B2), ("three", B3))]
    out = []
    for name, book in zip(("one", "two", "three"), books):
        a, t = POS[name]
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
    # The reading view never hears of the pair, nor of the judge's reason (that alone would tell the secret).
    dup = client.get(f"/api/library/{k1}/duplicates")
    assert not [q for q in dup.json()["pairs"] if {q["keep"], q["drop"]} == {"ashen", "tobin"}]
    assert "because" not in dup.text and "unmasks" not in dup.text


def test_a_merge_given_the_reveal_joins_them_only_from_there(seen_identity, client, saga, tmp_path):
    books, [(p1, k1), (p2, k2), (p3, k3)] = saga
    ident = seen_identity[0]
    gid = _judge(ident, k1)
    before1 = p1.read_bytes()
    r = client.post(f"/api/library/{k2}/merge", json={"pairs": [{"keep": "ashen", "drop": "tobin"}],
                                                       "reveal": {"book": k2, "seq": 9}})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["merged"] == 1 and out["revealed"] is True
    assert p1.read_bytes() == before1                                     # the first book: untouched
    d2 = json.loads(p2.read_text())
    reveal = next(a["id"] for a in d2["anchors"] if a["seq"] == 9)
    assert _names(p2, "ashen") == [("Ashen", "a5"), ("Tobin Hale", reveal)]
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
    assert rec2["reveal"] == {"book": "two", "seq": 9, "fp": books[1].blocks[9].fingerprint,
                              "shown": {"ashen": "Ashen", "tobin": "Tobin Hale"}}
    assert side[f"{th['three']}.json"][0]["op"]["reveal"]["book"] == "two"

    # A rebuild of the reveal book links them again from the paragraph; one of the third book folds them.
    ed = editor_mod.Editor(None, ident.library, tmp_path / "data")
    for p, name, book in ((p2, "two", books[1]), (p3, "three", books[2])):
        a, t = POS[name]
        _write(tmp_path, name, book, [person("ashen", [("Ashen", a)]), person("tobin", [("Tobin Hale", t)])])
        assert ed.reapply(p) == {"applied": 1, "skipped": 0}
    assert _names(p2, "tobin")[-1] == ("Ashen", reveal) and _names(p2, "ashen")[-1] == ("Tobin Hale", reveal)
    assert [e["id"] for e in json.loads(p3.read_text())["entities"]] == ["ashen"]

    # Undo forgets it (the pair is hidden again, and still not offered).
    assert ident.catalog.state()["revealed"][gid] == [["ashen", "tobin", "two"]]
    assert client.post(f"/api/library/{k2}/undo/{out['undo']}").status_code == 200
    assert ident.catalog.state()["revealed"][gid] == []
    r = client.post(f"/api/library/{k1}/merge", json={"pairs": [{"keep": "ashen", "drop": "tobin"}]})
    assert r.status_code == 409


def test_a_reveal_needs_a_book_of_the_series_and_a_paragraph(seen_identity, client, saga):
    _, [(p1, k1), (p2, k2), (p3, k3)] = saga
    _judge(seen_identity[0], k1)
    for reveal in ({"book": "nope", "seq": 9}, {"book": k2, "seq": "six"}, {"book": k2, "seq": 999}, {"book": k2}):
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
    assert side[-1]["target"] == {"entity": "ares", "left": ["Ares"], "names": ["Fitchner", "Proctor Fitchner"],
                                  "facets": ["Teaches the recruits."],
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
    # The rebuild also names both entries anew: found again by their names, and the tie by label and direction.
    for e in rebuilt["entities"]:
        e["id"] = {"ares": "ares-b", "pupil": "pupil-b"}[e["id"]]
    for ev in rebuilt["events"]:
        ev["entities"] = [{"ares": "ares-b", "pupil": "pupil-b"}[x] for x in ev["entities"]]
    for r_ in rebuilt["relations"]:
        r_["id"] = r_["id"] + "b"
        r_["src"], r_["dst"] = ({"ares": "ares-b", "pupil": "pupil-b"}[r_[k]] for k in ("src", "dst"))
    p.write_text(json.dumps(rebuilt))
    assert ed.reapply(p) == {"applied": 1, "skipped": 0}
    d = json.loads(p.read_text())
    ents = {e["id"]: e for e in d["entities"]}
    assert [f["text"] for f in ents["fitchner"]["facets"]] == ["Teaches the recruits."]
    assert next(e for e in d["events"] if e["id"] == "e9")["entities"] == ["fitchner", "pupil-b"]
    rels = {x["id"]: x for x in d["relations"]}
    assert (rels["r1b"]["src"], rels["r1b"]["dst"]) == ("pupil-b", "fitchner") and rels["r2b"]["src"] == "ares-b"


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


def test_split_entity_takes_an_id_moves_arcs_and_minds_settings(client, tmp_path):
    ares = _ent("ares", ["Ares", "Fitchner"], "a1", facets=[("a1", "Leads the rebels."), ("a3", "Teaches the recruits.")])
    ares["names"][1]["from"] = "a2"
    ares["facets"].append({"id": "ares.arc", "kind": "arc", "from": "a3", "basis": "stated", "evidence": ["a3"],
                           "text": "Teaches the recruits and marks their sparring."})
    hall = {**_ent("hall", ["the Hall"], "a1"), "type": "place"}
    hall["names"].append({"value": "Old Hall", "kind": "alias", "from": "a3"})
    ev = {"id": "e1", "from": "a1", "summary": "A meeting is held in the hall.", "entities": [], "evidence": ["a1"],
          "setting": {"text": "the hall", "place": "hall"}}
    p = tmp_path / "data" / "indexes" / "sa.lore.json"
    p.write_text(json.dumps({**_index([ares, hall], events=[ev]), "editions": [{"textHash": "e" * 64, "builtFrom": True}]}))
    key = "generated--sa.lore"
    post = lambda **op: client.post(f"/api/library/{key}/edits", json={"op": "split-entity", **op})  # noqa: E731
    # An event that names the entry only as its setting counts as something left before the first remaining name.
    r = post(entity="hall", names=[0])
    assert r.status_code == 400 and "move it too" in r.json()["detail"]
    assert post(entity="ares", names=[1], id="Bad Id").status_code == 400
    assert post(entity="ares", names=[1], id="hall").json()["detail"] == "the id 'hall' is taken by another entry"
    r = post(entity="ares", names=[1], facets=["ares.1", "ares.arc"], id="teacher")
    assert r.status_code == 200, r.text
    ents = {e["id"]: e for e in json.loads(p.read_text())["entities"]}
    assert [f["id"] for f in ents["teacher"]["facets"]] == ["ares.1", "ares.arc"]
    assert ents["teacher"]["facets"][1]["text"] == "Teaches the recruits and marks their sparring."


def test_split_entity_id_is_unique_in_this_index_and_kind_elsewhere(seen_identity, client, tmp_path):
    one = {**_index([_ent("ares", ["Ares", "Fitchner"], "a1"), _ent("fitchner", ["Fitchner"], "a1")]),
           "id": "s.one", "series": {"id": "s", "book": "one"}}
    one["entities"][0]["names"][1]["from"] = "a2"
    other = {**_index([{**_ent("fitchner", ["Fitchner"], "a1"), "type": "place"}]), "id": "s.zz", "series": {"id": "s", "book": "zz"}}
    d = tmp_path / "data" / "indexes"
    (d / "one.lore.json").write_text(json.dumps(one))
    (d / "zz.lore.json").write_text(json.dumps(other))
    _series(tmp_path, ["one", "zz"])
    seen_identity[0]._tried.add("series:s")
    r = client.post("/api/library/generated--one.lore/edits", json={"op": "split-entity", "entity": "ares", "names": [1]})
    # "fitchner" is a person in this index and a place in another book: the slug moves on.
    assert r.status_code == 200 and r.json()["id"] == "fitchner-2", r.text


def test_a_series_commit_checks_against_the_earlier_books(seen_identity, client, tmp_path):
    """A setting that points at a place before it is revealed is an error, not a warning, in a series book."""
    ed = lambda c: [{"textHash": c * 64, "builtFrom": True}]  # noqa: E731
    one = {**_index([_ent("a", ["A"], "a1")]), "id": "s.one", "series": {"id": "s", "book": "one"}, "editions": ed("a")}
    two = {**_index([{**_ent("pl", ["Pl"], "a3"), "type": "place"}]), "id": "s.two", "series": {"id": "s", "book": "two"},
           "editions": ed("b")}
    d = tmp_path / "data" / "indexes"
    (d / "one.lore.json").write_text(json.dumps(one))
    (d / "two.lore.json").write_text(json.dumps(two))
    _series(tmp_path, ["one", "two"])
    ident = seen_identity[0]
    gid, items = ident.group("generated--two.lore")
    docs = [it["doc"] for it in items]
    docs[1]["events"] = [{"id": "e", "from": "a1", "summary": "Something happens somewhere.", "entities": [],
                          "evidence": ["a1"], "setting": {"text": "there", "place": "pl"}}]
    with pytest.raises(ValueError, match="before it is revealed"):
        ident._commit(gid, items, docs, {1}, {"keepNames": [], "dropNames": []})


def test_the_mercury_proctor_shape_is_refused_and_skipped(seen_identity, client, tmp_path):
    """The book writes the name the other way round ("Proctor Mercury") and unmasks him paragraphs after the entry
    shows both: the one-click merge is refused as an early join, an automatic one is skipped."""
    book = _upload(client, tmp_path, "masks", (
        ["Proctor Mercury taught the evening class in the high tower.", FILL[0], FILL[1], FILL[2],
         "Loki stalked the halls of the castle in a golden mask."],
        [FILL[3], FILL[4], "Loki tore away the golden mask: it was Proctor Mercury."]))
    p, key = _write(tmp_path, "masks", book, [person("mercury", [("Mercury Proctor", 1)]), person("loki", [("Loki", 5)])])
    d = json.loads(p.read_text())
    d.pop("series")
    p.write_text(json.dumps(d))
    ident = seen_identity[0]
    ident._tried.add(key)
    r = client.post(f"/api/library/{key}/merge", json={"pairs": [{"keep": "mercury", "drop": "loki"}]})
    assert r.status_code == 409 and r.json()["code"] == "early-join", r.text
    assert ident.merge(key, [("mercury", "loki", None)], auto=True)["skipped"] == 1
    assert len(json.loads(p.read_text())["entities"]) == 2


def test_a_name_the_text_never_uses_blocks_an_automatic_merge_only(seen_identity, client, tmp_path):
    book = _upload(client, tmp_path, "unused", (["Ashen sent word to the miners through the dark tunnels.", FILL[0]],
                                                [FILL[1], FILL[2]]))
    p, key = _write(tmp_path, "unused", book, [person("ashen", [("Ashen", 1)]), person("mask", [("the Masked Teacher", 2)])])
    d = json.loads(p.read_text())
    d.pop("series")
    p.write_text(json.dumps(d))
    ident = seen_identity[0]
    ident._tried.add(key)
    assert ident.merge(key, [("ashen", "mask", None)], auto=True)["skipped"] == 1
    r = client.post(f"/api/library/{key}/merge", json={"pairs": [{"keep": "ashen", "drop": "mask"}]})
    assert r.status_code == 200 and r.json()["merged"] == 1, r.text      # a person's merge: they decided


def test_the_reveal_names_are_the_reveal_books_own(seen_identity, client, saga, tmp_path):
    """A later book shows Tobin Hale by a later title: the reveal book never gets that title."""
    books, [(p1, k1), (p2, k2), (p3, k3)] = saga
    a, t = POS["three"]
    _write(tmp_path, "three", books[2], [person("ashen", [("Ashen", a)]),
                                         person("tobin", [("the Iron Teacher", t), ("Tobin Hale", t)])])
    _judge(seen_identity[0], k1)
    r = client.post(f"/api/library/{k2}/merge", json={"pairs": [{"keep": "ashen", "drop": "tobin"}], "reveal": {"book": k2, "seq": 9}})
    assert r.status_code == 200, r.text
    assert [v for v, _ in _names(p2, "ashen")] == ["Ashen", "Tobin Hale"]
    side = [json.loads(x.read_text())["edits"] for x in (tmp_path / "data" / "edits").glob("*.json")]
    assert all(e["op"]["reveal"]["shown"] == {"ashen": "Ashen", "tobin": "Tobin Hale"} for edits in side for e in edits)


def test_a_book_earlier_in_any_reading_order_is_left_unchanged(seen_identity, client, saga, tmp_path):
    books, [(p1, k1), (p2, k2), (p3, k3)] = saga
    _series(tmp_path, ["one", "two", "three"], chronological=["one", "three", "two"])
    _judge(seen_identity[0], k1)
    before = p3.read_bytes()
    r = client.post(f"/api/library/{k2}/merge", json={"pairs": [{"keep": "ashen", "drop": "tobin"}], "reveal": {"book": k2, "seq": 9}})
    assert r.status_code == 200, r.text
    assert p3.read_bytes() == before                     # read before book two in one of the orders
    assert len(json.loads(p2.read_text())["entities"]) == 2


def test_a_rebuild_does_not_replay_an_old_merge_of_a_pair_linked_later(seen_identity, client, saga, tmp_path):
    """An edits record from before the guard (no reveal) of a pair the first book never links."""
    books, [(p1, k1), (p2, k2), (p3, k3)] = saga
    ident = seen_identity[0]
    ident._tried.add("series:s")
    ed = editor_mod.Editor(ident, ident.library, tmp_path / "data")
    doc = json.loads(p1.read_text())
    ed._record(doc, {"op": "merge", "keep": "ashen", "drop": "tobin", "name": None},
               {"keepNames": ["Ashen"], "dropNames": ["Tobin Hale"]}, "old")
    got = ed.reapply(p1)
    assert got["held"] == 1 and got["applied"] == 0
    assert len(json.loads(p1.read_text())["entities"]) == 2
    assert ed.edits_for(doc)                              # the record stays, for a merge from the reveal
    # The same record in the third book (the text of book two links them first) is replayed.
    d3 = json.loads(p3.read_text())
    ed._record(d3, {"op": "merge", "keep": "ashen", "drop": "tobin", "name": None},
               {"keepNames": ["Ashen"], "dropNames": ["Tobin Hale"]}, "old3")
    assert ed.reapply(p3) == {"applied": 1, "skipped": 0}
    # A pair the judge marked hidden is held whatever the text says.
    _judge(ident, k1)
    _write(tmp_path, "three", books[2], [person("ashen", [("Ashen", POS["three"][0])]), person("tobin", [("Tobin Hale", POS["three"][1])])])
    assert ed.reapply(p3)["held"] == 1


def test_a_reveal_replay_whose_paragraph_is_gone_is_skipped(seen_identity, client, saga, tmp_path):
    books, [(p1, k1), (p2, k2), (p3, k3)] = saga
    ed = editor_mod.Editor(None, seen_identity[0].library, tmp_path / "data")
    doc = json.loads(p2.read_text())
    op = {"op": "merge", "keep": "ashen", "drop": "tobin", "name": None,
          "reveal": {"book": "two", "seq": 9, "fp": "0" * 16, "shown": {"ashen": "Ashen", "tobin": "Tobin Hale"}}}
    ed._record(doc, op, {"keepNames": ["Ashen"], "dropNames": ["Tobin Hale"]}, "r")
    before = p2.read_bytes()
    assert ed.reapply(p2) == {"applied": 0, "skipped": 1}
    assert p2.read_bytes() == before


def test_a_reveal_never_takes_a_name_from_a_book_later_in_any_order(seen_identity, client, saga, tmp_path):
    """Tobin is absent from the reveal book; book three (later in publication, earlier in the chronological order)
    calls him "the Iron Teacher". Book three is left alone, and Ashen in book two gains book one's "Tobin Hale" only
    if book one is earlier in every order: here it is."""
    books, [(p1, k1), (p2, k2), (p3, k3)] = saga
    _series(tmp_path, ["one", "two", "three"], chronological=["one", "three", "two"])
    _write(tmp_path, "two", books[1], [person("ashen", [("Ashen", POS["two"][0])])])
    _write(tmp_path, "three", books[2], [person("ashen", [("Ashen", POS["three"][0])]),
                                         person("tobin", [("the Iron Teacher", POS["three"][1])])])
    _judge(seen_identity[0], k1)
    r = client.post(f"/api/library/{k2}/merge", json={"pairs": [{"keep": "ashen", "drop": "tobin"}], "reveal": {"book": k2, "seq": 9}})
    assert r.status_code == 200, r.text
    assert [v for v, _ in _names(p2, "ashen")] == ["Ashen", "Tobin Hale"]
    assert "the Iron Teacher" not in p2.read_text()
    # Without book one's name either (book one lacks Tobin), nothing is added to Ashen at all.
    seen_identity[0].undo(k2, r.json()["undo"])
    _write(tmp_path, "one", books[0], [person("ashen", [("Ashen", POS["one"][0])])])
    _write(tmp_path, "two", books[1], [person("ashen", [("Ashen", POS["two"][0])]), person("tobin", [("Tobin Hale", 10)])])
    r = client.post(f"/api/library/{k2}/merge", json={"pairs": [{"keep": "ashen", "drop": "tobin"}], "reveal": {"book": k2, "seq": 9}})
    assert r.status_code == 200, r.text
    # Tobin's only name in book two comes after the reveal paragraph: Ashen is not given it ahead of its own anchor.
    assert [v for v, _ in _names(p2, "ashen")] == ["Ashen"]
    assert "the Iron Teacher" not in p2.read_text()


def test_merge_reveal_names_reads_only_the_reveal_anchor_and_earlier_books():
    ix = _book("two", [_ent("ares", ["Ares"], "a1"), _ent("fitch", ["Fitchner"], "a3")])
    later = _book("three", [_ent("fitch", ["Lord Fitchner"], "a1")])
    early = _book("one", [_ent("fitch", ["Fitchner of Old"], "a1")])
    assert merge.reveal_names([early, ix, later], "ares", "fitch", {0: None, 1: "a2", 2: None}) == {"ares": "Ares"}
    assert merge.reveal_names([early, ix, later], "ares", "fitch", {0: None, 1: "a2", 2: None}, earlier=[0]) == {
        "ares": "Ares", "fitch": "Fitchner of Old"}
    assert merge.reveal_names([early, ix, later], "ares", "fitch", {1: "a3"}) == {"ares": "Ares", "fitch": "Fitchner"}


def test_split_entity_id_must_have_one_type_across_the_group(seen_identity, client, tmp_path):
    d = tmp_path / "data" / "indexes"
    mk = lambda name, ents: {**_index(ents), "id": f"s.{name}", "series": {"id": "s", "book": name}}  # noqa: E731
    two = mk("two", [_ent("ares", ["Ares", "Ex"], "a1")])
    two["entities"][0]["names"][1]["from"] = "a2"
    (d / "one.lore.json").write_text(json.dumps(mk("one", [{**_ent("ex", ["Ex Hall"], "a1"), "type": "place"}])))
    (d / "two.lore.json").write_text(json.dumps(two))
    (d / "three.lore.json").write_text(json.dumps(mk("three", [_ent("ex", ["Ex"], "a1")])))
    _series(tmp_path, ["one", "two", "three"])
    seen_identity[0]._tried.add("series:s")
    # "ex" is a place in book one and a person in book three: not free for a person.
    r = client.post("/api/library/generated--two.lore/edits", json={"op": "split-entity", "entity": "ares", "names": [1], "id": "ex"})
    assert r.status_code == 400 and "taken" in r.json()["detail"]
    r = client.post("/api/library/generated--two.lore/edits", json={"op": "split-entity", "entity": "ares", "names": [1]})
    assert r.status_code == 200 and r.json()["id"] == "ex-2", r.text
