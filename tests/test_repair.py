"""`lorekeeper repair-names`: names revealed before the book first uses them move to that first use, no model."""
import copy
import json

from lorekeeper import epub, repair, text, validate

from .conftest import corpus_epub

TEXTS = [
    "Contents",                                                            # 0  a contents list: never a use
    "Chapter I. Jonathan Harker",                                          # 1
    "Chapter II. Mrs. Harker writes",                                      # 2
    "Chapter III. The end",                                                # 3
    "Chapter I",                                                           # 4
    "Jonathan Harker left Munich early in the morning by train.",          # 5
    "The coach rattled on through the dark pass toward the castle.",       # 6
    "Short line.",                                                         # 7
    "Letter to Mrs. Harker from the old professor.",                       # 8  first use of "Mrs. Harker"
    "Mrs. Harker read the letter by the fire that night.",                 # 9
    "Chapter II",                                                          # 10
    "The professor arrived in the morning with his bag and his books.",    # 11
]


def make_book(texts=TEXTS, chapters=(("Contents", 0), ("Chapter I", 4), ("Chapter II", 10))) -> epub.Book:
    blocks = [epub.Block(i, 0 if i < 4 else 1, text.words(t), t) for i, t in enumerate(texts)]
    return epub.Book(blocks=blocks, chapters=[epub.Chapter(t, s) for t, s in chapters])


def anchor(book, seq, aid=None):
    return {"id": aid or f"a{seq}", "fp": book.blocks[seq].fingerprint, "seq": seq}


def make_index(book, **extra) -> dict:
    """Jonathan at 5; "Mrs. Harker" revealed at 5 too (the bug), with a detail, a replacing detail, a tie and an
    event before her first use at 8; "the ghost" never used."""
    th = text.text_hash(b.words for b in book.blocks)
    doc = {
        "lorekeeper": "0.1", "kind": "index", "id": "test.book",
        "work": {"title": "Test", "authors": ["Someone"], "language": "en"},
        "editions": [{"textHash": th, "builtFrom": True}],
        "coverage": {"complete": False, "through": "a6"},
        "provenance": {"created": "2026-11-29T00:00:00Z", "license": "CC0-1.0"},
        "anchors": [anchor(book, 5), anchor(book, 6), anchor(book, 11)],
        "entities": [
            {"id": "jonathan", "type": "person", "from": "a5",
             "names": [{"value": "Jonathan Harker", "kind": "primary", "from": "a5"}],
             "facets": [{"id": "f.j1", "from": "a5", "basis": "stated", "evidence": ["a5"], "text": "A traveller."}]},
            {"id": "mrs-harker", "type": "person", "from": "a5",
             "names": [{"value": "Mrs. Harker", "kind": "primary", "from": "a5"}],
             "facets": [{"id": "f.m1", "from": "a5", "basis": "stated", "evidence": ["a5"], "text": "A letter writer."},
                        {"id": "f.m2", "from": "a6", "basis": "stated", "evidence": ["a6"], "text": "Reads by the fire.",
                         "replaces": ["f.m1"]}]},
            {"id": "ghost", "type": "person", "from": "a6",
             "names": [{"value": "the ghost", "kind": "primary", "from": "a6"}], "facets": []},
        ],
        "relations": [{"id": "r.1", "src": "mrs-harker", "dst": "jonathan", "label": "wife of", "from": "a6",
                       "basis": "stated", "evidence": ["a6"]}],
        "events": [{"id": "e.1", "from": "a6", "entities": ["mrs-harker"], "summary": "She writes a letter home.",
                    "evidence": ["a6"]},
                   {"id": "e.2", "from": "a5", "entities": ["jonathan"], "summary": "He leaves Munich by train.",
                    "evidence": ["a5"]}],
        "recaps": [],
    }
    doc.update(extra)
    assert validate.check_index(doc, []) == [], validate.check_index(doc, [])
    return doc


def _strip_from(doc: dict) -> dict:
    """Everything a repair may not change: ids and texts (the anchors and every `from` and coverage left out)."""
    d = copy.deepcopy(doc)
    d.pop("anchors")
    d.pop("coverage")

    def walk(x):
        if isinstance(x, dict):
            x.pop("from", None)
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(d)
    return d


def test_the_mrs_harker_shape_moves_to_its_first_use_with_what_needs_it():
    book = make_book()
    doc = make_index(book)
    errs = [str(i) for i in validate.check_against_book(doc, book.blocks, book.chapters) if i.level == "error"]
    assert errs == ["error: entities[1].names[0] (mrs-harker): spoiler: name 'Mrs. Harker' is revealed before the "
                    "book first uses it (first used at seq 8)"]
    res = repair.repair(doc, book, [])
    assert res.ok, res.problems
    [ch] = res.changes
    assert (ch.entity, ch.name, ch.old_seq, ch.new_seq, ch.created) == ("mrs-harker", "Mrs. Harker", 5, 8, True)
    new = res.doc
    aid = ch.anchor
    assert aid == "toc02.para04"                                  # the generator's id scheme
    assert [a["id"] for a in new["anchors"]] == ["a5", "a6", aid, "a11"]
    m = new["entities"][1]
    assert m["from"] == aid and m["names"][0]["from"] == aid
    assert [f["from"] for f in m["facets"]] == [aid, aid]        # f.m2 replaces f.m1, so it follows it
    assert new["relations"][0]["from"] == aid and new["events"][0]["from"] == aid
    assert new["events"][1]["from"] == "a5"                        # Jonathan's event stays
    assert new["coverage"]["through"] == aid
    assert ch.moved == {"facet": 2, "tie": 1, "event": 1}
    assert res.unused == [("ghost", "the ghost")]
    assert _strip_from(new) == _strip_from(doc)                     # no id or text changed
    assert doc["entities"][1]["from"] == "a5"                       # the input is untouched
    assert [i for i in validate.check_index(new) + validate.check_against_book(new, book.blocks, book.chapters)
            if i.level == "error"] == []
    again = repair.repair(new, book, [])                           # idempotent
    assert again.ok and not again.changed and again.doc == new


def test_an_existing_anchor_at_the_first_use_is_reused():
    book = make_book()
    doc = make_index(book)
    doc["anchors"].insert(2, anchor(book, 8, "ch1.letter"))
    res = repair.repair(doc, book, [])
    assert res.ok and res.changes[0].anchor == "ch1.letter" and not res.changes[0].created
    assert res.anchors_added == 0


def test_a_series_book_needs_the_earlier_books_and_their_names_are_exempt():
    book = make_book()
    doc = make_index(book, series={"id": "s", "book": "two"})
    assert not repair.repair(doc, book, None).ok                   # a returning name cannot be told from an early one
    earlier = {"entities": [{"id": "mrs-harker", "type": "person", "names": [{"value": "MRS. HARKER", "from": "x"}]}]}
    res = repair.repair(doc, book, [earlier])
    assert res.ok and not res.changed


def test_a_name_with_no_anchor_after_its_first_use_is_left_and_not_kept():
    texts = TEXTS[:8] + ["Mrs. Harker."]                           # first use in a block too short to carry an anchor
    book = make_book(texts, (("Contents", 0), ("Chapter I", 4)))
    doc = make_index(make_book())
    doc["anchors"] = [anchor(book, 5), anchor(book, 6)]
    doc["events"] = doc["events"][1:]
    doc["relations"] = []
    doc["editions"] = [{"textHash": text.text_hash(b.words for b in book.blocks), "builtFrom": True}]
    res = repair.repair(doc, book, [])
    assert res.stuck == [("mrs-harker", "Mrs. Harker", 8)]
    assert not res.ok and not res.changed


def test_cli_dry_run_then_write_with_a_backup(tmp_path, monkeypatch):
    book = make_book()
    doc = make_index(book)
    path = tmp_path / "book.lore.json"
    path.write_text(json.dumps(doc))
    monkeypatch.setattr(epub, "read", lambda p: book)
    from lorekeeper import cli

    def run(*extra):
        return cli.main(["repair-names", str(path), "--epub", "x.epub", "--backup", str(tmp_path / "bk"), *extra])
    assert run() == 0
    assert json.loads(path.read_text()) == doc                      # dry run: nothing written
    assert run("--write") == 0
    written = json.loads(path.read_text())
    assert written["entities"][1]["names"][0]["from"] == "toc02.para04"
    [backup] = list((tmp_path / "bk").glob("*/book.lore.json"))
    assert json.loads(backup.read_text()) == doc
    assert run("--write") == 0                                      # idempotent: nothing more to write
    assert json.loads(path.read_text()) == written


def test_the_mrs_harker_shape_on_dracula(tmp_path):
    book = epub.read(corpus_epub("pg345/pg345.epub"))
    doc = json.loads(open("examples/dracula/dracula.json").read())
    j = next(e for e in doc["entities"] if e["id"] == "jonathan-harker")
    at = j["names"][0]["from"]
    doc["entities"].append({"id": "mrs-harker", "type": "person", "from": at,
                            "names": [{"value": "Mrs. Harker", "kind": "primary", "from": at}], "facets": []})
    firsts = validate.first_uses(doc, book.blocks, book.chapters)
    first = firsts[tuple(text.words("Mrs. Harker"))]
    assert "Mrs. Harker" in book.blocks[first].raw
    errs = [i.message for i in validate.check_against_book(doc, book.blocks, book.chapters) if i.level == "error"]
    assert f"spoiler: name 'Mrs. Harker' is revealed before the book first uses it (first used at seq {first})" in errs
    res = repair.repair(doc, book, [])
    assert res.ok, res.problems
    ch = next(c for c in res.changes if c.entity == "mrs-harker")
    assert ch.new_seq >= first
    assert _strip_from(res.doc) == _strip_from(doc)
    assert not [i for i in validate.check_against_book(res.doc, book.blocks, book.chapters)
                if i.level == "error" and "spoiler: name" in i.message]
    assert not repair.repair(res.doc, book, []).changed
