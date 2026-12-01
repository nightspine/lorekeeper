"""`lorekeeper repair-identity`: another person's names leave an entry, a relative's titled name leaves, the book's
credits are not cast. No model."""
import copy
import json

import pytest

from lorekeeper import cli, epub, identity_repair as ir, merge, text, validate

from .conftest import corpus_epub

TEXTS = [
    "A Novel by Anna Writer and Company",                                          # 0 title page
    "To my dear friend Hommy Beg",                                                 # 1 dedication
    "Printed in the year of grace by Anna Writer",                                 # 2 imprint
    "Chapter I",                                                                   # 3
    "Arthur Holmwood walked up the long road to the old house with Quincey Morris beside him.",   # 4
    "Quincey was quiet while Arthur spoke of his father Lord Godalming and the estate at length.",  # 5
    "Mrs. Westenra was naturally anxious concerning Lucy Westenra and sent for the doctor that day.",  # 6
    "Mrs. Westenra kissed Lucy and went upstairs to rest quietly in her small room tonight.",  # 7
    "Chapter II",                                                                  # 8
    "Jack Seward kept his diary by the window every single night of the week, and wrote down what the patients said "
    "at breakfast, at noon and in the evening, because the asylum was quiet and the long hours had to be filled by something, and so he wrote, and wrote again, until dawn.",    # 9
    "Morris laughed loudly at the supper table and Arthur could not help but smile.",  # 10
]
CHAPTERS = (("Title page", 0), ("Chapter I", 3), ("Chapter II", 8))


def make_book() -> epub.Book:
    blocks = [epub.Block(i, 0 if i < 3 else 1 if i < 8 else 2, text.words(t), t) for i, t in enumerate(TEXTS)]
    return epub.Book(blocks=blocks, chapters=[epub.Chapter(t, s) for t, s in CHAPTERS])


def nm(v, a, kind="alias"):
    return {"value": v, "kind": kind, "from": a}


def fc(i, a, t):
    return {"id": i, "from": a, "basis": "stated", "evidence": [a], "text": t}


def make_index(book) -> dict:
    th = text.text_hash(b.words for b in book.blocks)
    anchors = [{"id": f"a{s}", "fp": book.blocks[s].fingerprint, "seq": s} for s in (0, 1, 4, 5, 6, 7, 9, 10)]
    doc = {
        "lorekeeper": "0.1", "kind": "index", "id": "test.book",
        "work": {"title": "Test", "authors": ["Someone"], "language": "en"},
        "editions": [{"textHash": th, "builtFrom": True}],
        "coverage": {"complete": True, "through": "a10"},
        "provenance": {"created": "2026-11-29T00:00:00Z", "license": "CC0-1.0"},
        "anchors": anchors,
        "entities": [
            # one entry holding two people: Arthur and Quincey
            {"id": "arthur", "type": "person", "from": "a4",
             "names": [nm("Arthur Holmwood", "a4", "primary"), nm("Quincey Morris", "a4"), nm("Quincey", "a5"),
                       nm("Morris", "a10", "primary"), nm("Lord Godalming", "a5")],
             "facets": [fc("f.a1", "a4", "A young gentleman of means."),
                        fc("f.a2", "a5", "Quincey Morris is a quiet companion.")]},
            # a daughter holding her mother's titled name as a primary
            {"id": "lucy", "type": "person", "from": "a6",
             "names": [nm("Lucy Westenra", "a6", "primary"), nm("Mrs. Westenra", "a6", "primary")],
             "facets": [fc("f.l1", "a6", "A young woman who rests upstairs.")]},
            {"id": "seward", "type": "person", "from": "a9",
             "names": [nm("Jack Seward", "a9", "primary")], "facets": [fc("f.s1", "a9", "Keeps a diary.")]},
            # the book's credits
            {"id": "anna-writer", "type": "person", "from": "a0",
             "names": [nm("Anna Writer", "a0", "primary")], "facets": [fc("f.w1", "a0", "The listed author.")]},
            {"id": "hommy-beg", "type": "person", "from": "a1",
             "names": [nm("Hommy Beg", "a1", "primary")], "facets": []},
        ],
        "relations": [
            {"id": "r.1", "src": "arthur", "dst": "lucy", "label": "knows", "from": "a6", "basis": "stated", "evidence": ["a6"]},
            {"id": "r.2", "src": "anna-writer", "dst": "seward", "label": "wrote about", "from": "a9", "basis": "stated",
             "evidence": ["a9"]},
        ],
        "events": [
            {"id": "e.1", "from": "a5", "entities": ["arthur"], "summary": "Quincey Morris stays quiet on the road.",
             "evidence": ["a5"]},
            {"id": "e.2", "from": "a5", "entities": ["arthur"], "summary": "Arthur Holmwood talks of his father.",
             "evidence": ["a5"]},
            {"id": "e.3", "from": "a10", "entities": ["arthur", "anna-writer"], "summary": "Supper ends in laughter.",
             "evidence": ["a10"]},
        ],
        "recaps": [],
    }
    assert validate.check_index(doc, []) == [], validate.check_index(doc, [])
    return doc


def ids(doc):
    out = {e["id"] for e in doc["entities"]}
    for e in doc["entities"]:
        out |= {f["id"] for f in e["facets"]}
    out |= {x["id"] for k in ("relations", "events", "recaps") for x in doc.get(k, [])}
    return out


def texts(doc):
    return {f["id"]: f["text"] for e in doc["entities"] for f in e["facets"]} | \
           {r["id"]: r["label"] for r in doc["relations"]} | {e["id"]: e["summary"] for e in doc["events"]}


def by_id(doc, eid):
    return next(e for e in doc["entities"] if e["id"] == eid)


def test_credits_are_found_by_the_book_not_a_word_list():
    book = make_book()
    doc = make_index(book)
    front = ir.front_blocks(book.blocks, book.chapters)
    assert front == {0, 1, 2}
    cred = [e["id"] for e in doc["entities"] if ir.credits_only(e, book.blocks, book.chapters, doc["anchors"])]
    assert cred == ["anna-writer", "hommy-beg"]


def test_a_person_in_the_dedication_and_the_story_is_cast():
    book = make_book()
    blocks = list(book.blocks)
    blocks[1] = epub.Block(1, 0, text.words("To my dear friend Jack Seward"), "To my dear friend Jack Seward")
    book = epub.Book(blocks=blocks, chapters=book.chapters)
    seward = {"id": "s", "type": "person", "names": [nm("Jack Seward", "a9")], "facets": []}
    assert not ir.credits_only(seward, book.blocks, book.chapters)


def test_a_preface_in_the_storys_voice_is_not_front_matter():
    book = make_book()
    chapters = [epub.Chapter("Preface", 0), epub.Chapter("Chapter I", 3), epub.Chapter("Chapter II", 8)]
    assert ir.front_blocks(book.blocks, chapters) == {1}          # only the dedication-shaped block


def test_credits_removed_with_their_ties_and_mentions():
    book = make_book()
    doc = make_index(book)
    res = ir.repair_identity(doc, book, [])
    assert res.ok, res.problems
    assert {"anna-writer", "hommy-beg"}.isdisjoint({e["id"] for e in res.doc["entities"]})
    assert [r["id"] for r in res.doc["relations"]] == ["r.1"]
    assert by_id(res.doc, "arthur") is not None
    assert all("anna-writer" not in e["entities"] for e in res.doc["events"])
    assert res.count("credits") == 2


def test_quincey_gets_his_own_entry_and_arthur_keeps_his():
    book = make_book()
    doc = make_index(book)
    res = ir.repair_identity(doc, book, [])
    assert res.ok, res.problems
    arthur, quincey = by_id(res.doc, "arthur"), by_id(res.doc, "quincey-morris")
    assert {n["value"] for n in arthur["names"]} == {"Arthur Holmwood", "Lord Godalming"}
    assert {n["value"] for n in quincey["names"]} == {"Quincey Morris", "Quincey", "Morris"}
    assert merge.two_people([n["value"] for n in arthur["names"]]) == []
    assert [n["value"] for n in arthur["names"] if n["kind"] == "primary"] == ["Arthur Holmwood"]
    assert quincey["from"] == "a4"
    # the facet naming only Quincey goes with him; the event too, since it names only him
    assert [f["id"] for f in quincey["facets"]] == ["f.a2"]
    assert [f["id"] for f in arthur["facets"]] == ["f.a1"]
    ev = {e["id"]: e["entities"] for e in res.doc["events"]}
    assert ev["e.1"] == ["quincey-morris"] and ev["e.2"] == ["arthur"]
    assert ev["e.3"] == ["arthur"]            # names neither: left on the entry (the author is gone)


def test_lucys_mother_leaves_and_the_display_name_is_lucys():
    book = make_book()
    doc = make_index(book)
    res = ir.repair_identity(doc, book, [])
    assert res.ok, res.problems
    lucy, mother = by_id(res.doc, "lucy"), by_id(res.doc, "mrs-westenra")
    assert [(n["value"], n["kind"]) for n in lucy["names"]] == [("Lucy Westenra", "primary")]
    assert [n["value"] for n in mother["names"]] == ["Mrs. Westenra"] and mother["type"] == "person"
    assert mother["from"] == "a6"


def test_a_name_used_as_an_apposition_is_not_a_relative():
    book = make_book()
    blocks = list(book.blocks)
    t = "Lucy Westenra, Mrs. Westenra to the servants, sent for the doctor early that morning."
    blocks[6] = epub.Block(6, 1, text.words(t), t)
    book = epub.Book(blocks=blocks, chapters=book.chapters)
    doc = make_index(book)
    doc["anchors"][2]["fp"] = book.blocks[6].fingerprint
    res = ir.repair_identity(doc, book, [])
    assert res.ok, res.problems
    assert {n["value"] for n in by_id(res.doc, "lucy")["names"]} == {"Lucy Westenra", "Mrs. Westenra"}


def test_a_bare_given_name_is_reported_not_moved():
    book = make_book()
    doc = make_index(book)
    by_id(doc, "arthur")["names"].append(nm("Jack", "a10"))
    res = ir.repair_identity(doc, book, [])
    assert res.ok, res.problems
    assert "Jack" in {n["value"] for n in by_id(res.doc, "arthur")["names"]}
    assert any(s.kind == "left" and "'Jack'" in s.text() for s in res.steps)


def test_ids_and_texts_survive_anchors_never_move_earlier_and_a_second_run_changes_nothing():
    book = make_book()
    doc = make_index(book)
    res = ir.repair_identity(doc, book, [])
    assert res.ok, res.problems
    gone = {"anna-writer", "hommy-beg", "f.w1", "r.2"}
    assert ids(doc) - ids(res.doc) == gone
    assert ids(res.doc) - ids(doc) == {"quincey-morris", "mrs-westenra"}
    old, new = texts(doc), texts(res.doc)
    assert all(new[k] == old[k] for k in new)
    o = {a["id"]: i for i, a in enumerate(res.doc["anchors"])}
    before = {x["id"]: x["from"] for k in ("relations", "events") for x in doc[k]} | \
        {f["id"]: f["from"] for e in doc["entities"] for f in e["facets"]}
    after = {x["id"]: x["from"] for k in ("relations", "events") for x in res.doc[k]} | \
        {f["id"]: f["from"] for e in res.doc["entities"] for f in e["facets"]}
    od = {a["id"]: i for i, a in enumerate(doc["anchors"])}
    assert all(o[after[k]] >= od[before[k]] for k in after)
    # nothing folds in this book, so no entity's own `from` moves earlier either
    efrom = {e["id"]: e["from"] for e in doc["entities"]}
    assert all(o[e["from"]] >= od[efrom[e["id"]]] for e in res.doc["entities"] if e["id"] in efrom)
    assert validate.check_index(res.doc, []) == []
    again = ir.repair_identity(res.doc, book, [])
    assert again.ok and not again.changed and again.doc == res.doc


def test_the_input_is_not_changed():
    book = make_book()
    doc = make_index(book)
    snap = copy.deepcopy(doc)
    ir.repair_identity(doc, book, [])
    assert doc == snap


def test_a_series_book_needs_its_prior():
    book = make_book()
    doc = make_index(book)
    doc["series"] = {"id": "s", "book": "b"}
    assert not ir.repair_identity(doc, book, None).ok


def test_a_name_that_exists_as_its_own_entry_folds_into_it():
    book = make_book()
    doc = make_index(book)
    doc["entities"].append({"id": "q", "type": "person", "from": "a10",
                            "names": [nm("Quincey Morris", "a10", "primary")], "facets": []})
    res = ir.repair_identity(doc, book, [])
    assert res.ok, res.problems
    assert "quincey-morris" not in {e["id"] for e in res.doc["entities"]}
    assert {n["value"] for n in by_id(res.doc, "q")["names"]} >= {"Quincey Morris", "Quincey", "Morris"}
    assert by_id(res.doc, "q")["from"] == "a4"
    # the one allowed move earlier: an entry's own `from`, when names fold into an existing entry, to the earliest of
    # its names (the name was already on the old entry). No facet, tie or event moves earlier.
    od = {a["id"]: i for i, a in enumerate(doc["anchors"])}
    q = by_id(res.doc, "q")
    assert q["from"] == min((n["from"] for n in q["names"]), key=od.get)
    old = {x["id"]: x["from"] for k in ("relations", "events") for x in doc[k]} | \
        {f["id"]: f["from"] for e in doc["entities"] for f in e["facets"]}
    new = {x["id"]: x["from"] for k in ("relations", "events") for x in res.doc[k]} | \
        {f["id"]: f["from"] for e in res.doc["entities"] for f in e["facets"]}
    assert all(od[new[k]] >= od[old[k]] for k in new)


def test_cli_dry_run_writes_nothing_and_write_makes_a_backup(tmp_path, monkeypatch, capsys):
    book = make_book()
    doc = make_index(book)
    path = tmp_path / "x.lore.json"
    path.write_text(json.dumps(doc))
    monkeypatch.setattr(epub, "read", lambda p: book)
    argv = ["repair-identity", str(path), "--epub", "x.epub", "--backup", str(tmp_path / "bk")]
    assert cli.main(argv) == 0
    assert json.loads(path.read_text()) == doc and not (tmp_path / "bk").exists()
    assert "dry run" in capsys.readouterr().out
    assert cli.main([*argv, "--write"]) == 0
    done = json.loads(path.read_text())
    assert "quincey-morris" in ids(done)
    [backup] = list((tmp_path / "bk").iterdir())
    [saved] = list(backup.iterdir())
    assert saved.name.endswith("-" + path.name) and json.loads(saved.read_text()) == doc
    capsys.readouterr()
    assert cli.main([*argv, "--write"]) == 0
    assert "nothing to write" in capsys.readouterr().out


def test_an_edit_aimed_at_a_removed_entity_is_skipped_by_replay():
    from lorekeeper.web import editor
    ents = {"seward": {}}
    op = {"op": "add-name", "entity": "anna-writer", "value": "A. Writer"}
    ctx = editor._Ctx([], [{"entities": [{"id": "seward", "names": [], "facets": []}]}], 0, None, [])
    assert editor.Editor._retarget(ctx, op, {}) is None


def test_real_dracula_example_credits_and_idempotence(tmp_path):
    epub_path = corpus_epub("pg345/pg345.epub")
    from pathlib import Path
    src = Path(__file__).resolve().parents[1] / "examples/dracula/dracula.json"
    book = epub.read(str(epub_path))
    doc = json.loads(src.read_text())
    res = ir.repair_identity(doc, book, [])
    assert res.ok, res.problems
    # The example has been repaired (its credits are gone), so the repair leaves no credits entry and changes
    # nothing on a second run either way.
    assert not ids(res.doc) & {"bram-stoker", "project-gutenberg", "the-full-project-gutenbergtm-license", "hommybeg"}
    assert ir.repair_identity(res.doc, book, []).changed is False


def test_names_the_book_never_shows_as_two_people_are_left_for_a_person():
    book = make_book()
    doc = make_index(book)
    by_id(doc, "seward")["names"].append(nm("Wilhelmina Hale", "a10"))
    res = ir.repair_identity(doc, book, [])
    assert res.ok, res.problems
    assert "Wilhelmina Hale" in {n["value"] for n in by_id(res.doc, "seward")["names"]}
    assert any(s.kind == "left" and "Wilhelmina Hale" in s.text() for s in res.steps)
    assert not any("hale" in e["id"] for e in res.doc["entities"])


def test_one_block_beside_the_entry_is_not_enough_to_move_a_title():
    book = make_book()
    blocks = list(book.blocks)
    t = "Lucy Westenra smiled at her mother and went upstairs to rest quietly in her small room."
    blocks[7] = epub.Block(7, 1, text.words(t), t)
    book = epub.Book(blocks=blocks, chapters=book.chapters)
    doc = make_index(book)
    doc["anchors"][5]["fp"] = book.blocks[7].fingerprint
    res = ir.repair_identity(doc, book, [])
    assert {n["value"] for n in by_id(res.doc, "lucy")["names"]} == {"Lucy Westenra", "Mrs. Westenra"}
    assert any(s.kind == "left" and "not enough" in s.text() for s in res.steps)


def test_the_merged_shape_keeps_the_id_with_the_person_it_is_named_for():
    """`mr-holmwood` holding Quincey's names, his the earliest: Arthur keeps the id, Quincey is split off."""
    book = make_book()
    doc = make_index(book)
    arthur = by_id(doc, "arthur")
    arthur["id"] = "mr-holmwood"
    arthur["names"] = [nm("Mr. Quincey P. Morris", "a4"), nm("Mr. Holmwood", "a4", "primary"), nm("Holmwood", "a5"),
                       nm("Arthur", "a5"), nm("Arthur Holmwood", "a6"), nm("Quincey Morris", "a5"), nm("Morris", "a10")]
    arthur["from"] = "a4"
    for r in doc["relations"]:
        if r["src"] == "arthur":
            r["src"] = "mr-holmwood"
    for e in doc["events"]:
        e["entities"] = ["mr-holmwood" if x == "arthur" else x for x in e["entities"]]
    assert validate.check_index(doc, []) == []
    res = ir.repair_identity(doc, book, [])
    assert res.ok, res.problems
    keep = by_id(res.doc, "mr-holmwood")
    assert {n["value"] for n in keep["names"]} == {"Mr. Holmwood", "Holmwood", "Arthur", "Arthur Holmwood"}
    assert {n["value"] for n in by_id(res.doc, "quincey-morris")["names"]} >= {"Mr. Quincey P. Morris", "Quincey Morris"}


def test_a_dedication_is_found_by_its_shape_in_any_spine_document():
    book = make_book()
    blocks = list(book.blocks)
    blocks[1] = epub.Block(1, 5, text.words("TO MY DEAR FRIEND HOMMY-BEG"), "TO MY DEAR FRIEND HOMMY-BEG")
    book = epub.Book(blocks=blocks, chapters=book.chapters)
    assert 1 in ir.front_blocks(book.blocks, book.chapters)
    e = {"id": "h", "type": "person", "names": [nm("Hommybeg", "a1")], "facets": []}
    assert ir.credits_only(e, book.blocks, book.chapters)       # spelt without the hyphen in the entry


def test_a_block_that_only_looks_like_a_dedication_in_the_story_is_story():
    book = make_book()
    assert 4 not in ir.front_blocks(book.blocks, book.chapters)
    assert ir.front_blocks(book.blocks, book.chapters).isdisjoint({4, 5, 6, 7, 9, 10})


def test_the_gate_compares_whole_issues_and_ignores_list_positions():
    book = make_book()
    doc = make_index(book)
    before = ir._issues(doc, book, [])
    shifted = copy.deepcopy(doc)
    shifted["entities"].insert(0, {"id": "zed", "type": "person", "from": "a4",
                                   "names": [nm("Zed Zero", "a4", "primary")], "facets": []})
    # an unused name is only a warning for the new entry; every old issue keeps its string
    assert before <= ir._issues(shifted, book, [])
    assert any("Zed Zero" in i for i in ir._issues(shifted, book, []) - before)


def test_a_repair_that_adds_an_issue_is_not_kept(monkeypatch):
    book = make_book()
    doc = make_index(book)
    real = ir._issues
    calls = []

    def fake(d, b, p):
        calls.append(1)
        return real(d, b, p) | ({"error: x: made by the repair"} if len(calls) > 1 else set())
    monkeypatch.setattr(ir, "_issues", fake)
    res = ir.repair_identity(doc, book, [])
    assert not res.ok and "made by the repair" in res.problems[0]


def test_two_indexes_with_one_file_name_get_two_backups_and_never_overwrite(tmp_path, monkeypatch, capsys):
    book = make_book()
    doc = make_index(book)
    a, b = tmp_path / "a" / "x.lore.json", tmp_path / "b" / "x.lore.json"
    for p in (a, b):
        p.parent.mkdir()
        p.write_text(json.dumps(doc))
    monkeypatch.setattr(epub, "read", lambda p: book)
    argv = ["repair-identity", str(a), str(b), "--epub", "x.epub", "x.epub", "--backup", str(tmp_path / "bk"), "--write"]
    assert cli.main(argv) == 0
    [stamp] = list((tmp_path / "bk").iterdir())
    saved = sorted(x.name for x in stamp.iterdir())
    assert len(saved) == 2 and len(set(saved)) == 2 and all(n.endswith("-x.lore.json") for n in saved)
    assert all(json.loads(x.read_text()) == doc for x in stamp.iterdir())


@pytest.mark.parametrize("name", ["pg345/pg345.epub"])
def test_real_dracula_dedication_is_credits_and_the_note_is_story(name):
    book = epub.read(str(corpus_epub(name)))
    front = ir.front_blocks(book.blocks, book.chapters)
    assert 10 in front and 39 not in front                     # "TO MY DEAR FRIEND HOMMY-BEG"; "How these papers..."
    hommy = {"id": "h", "type": "person", "names": [nm("Hommybeg", "x"), nm("Hommy-Beg", "x")], "facets": []}
    assert ir.credits_only(hommy, book.blocks, book.chapters)


def test_a_narrative_lead_in_that_opens_with_for_is_story():
    """"For three days ..." beside long paragraphs in its spine document is not a dedication."""
    book = make_book()
    blocks = list(book.blocks)
    t = "For three days Ivor Quill rode toward the coast."
    blocks[2] = epub.Block(2, 9, text.words(t), t)       # a spine document of its own, after the title page
    long = " ".join(["word"] * 45)
    blocks[1] = epub.Block(1, 9, text.words(long), long)
    book = epub.Book(blocks=blocks, chapters=book.chapters)
    assert 2 not in ir.front_blocks(book.blocks, book.chapters)
    ivor = {"id": "i", "type": "person", "names": [nm("Ivor Quill", "a0")], "facets": []}
    assert not ir.credits_only(ivor, book.blocks, book.chapters)


def test_a_to_block_in_a_section_titled_as_a_dedication_is_one_even_beside_long_text():
    book = make_book()
    blocks = list(book.blocks)
    long = " ".join(["word"] * 45)
    blocks[2] = epub.Block(2, 0, text.words(long), long)
    book = epub.Book(blocks=blocks, chapters=[epub.Chapter("Dedication", 0), epub.Chapter("Chapter I", 3),
                                              epub.Chapter("Chapter II", 8)])
    assert 1 in ir.front_blocks(book.blocks, book.chapters)


def test_repair_identity_takes_every_prior_when_the_flag_is_repeated(monkeypatch):
    from lorekeeper import cli
    seen = []
    monkeypatch.setattr(cli, "cmd_repair_identity", lambda args: seen.append(args.prior) or 0)
    cli.main(["repair-identity", "c.json", "--epub", "c.epub", "--prior", "a.json", "--prior", "b.json"])
    cli.main(["repair-identity", "c.json", "--epub", "c.epub", "--prior", "a.json", "b.json"])
    assert seen == [["a.json", "b.json"], ["a.json", "b.json"]]
