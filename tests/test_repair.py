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


# ---- a name first used for a relative (QA-005) -----------------------------------------------------------------

KIN_TEXTS = [
    "Chapter I",                                                                                  # 0
    "Mr. Holmwood is the Hon. Arthur Holmwood, only son of Lord Godalming, and he comes soon.",    # 1 the father's name
    "The coach rattled on through the dark pass toward the castle.",                              # 2
    "Lord Godalming, though so dear a friend, would have no claim in the world now.",             # 3 Arthur's own
]


def kin_book() -> epub.Book:
    blocks = [epub.Block(i, 0, text.words(t), t) for i, t in enumerate(KIN_TEXTS)]
    return epub.Book(blocks=blocks, chapters=[epub.Chapter("Chapter I", 0)])


def kin_index(book, last_block=True) -> dict:
    th = text.text_hash(b.words for b in book.blocks)
    anchors = [anchor(book, 1), anchor(book, 2)] + ([anchor(book, 3)] if last_block else [])
    return {
        "lorekeeper": "0.1", "kind": "index", "id": "test.kin",
        "work": {"title": "Test", "authors": ["Someone"], "language": "en"},
        "editions": [{"textHash": th, "builtFrom": True}],
        "coverage": {"complete": False, "through": "a2"},
        "provenance": {"created": "2026-11-29T00:00:00Z", "license": "CC0-1.0"},
        "anchors": anchors,
        "entities": [
            {"id": "arthur", "type": "person", "from": "a1",
             "names": [{"value": "Arthur Holmwood", "kind": "primary", "from": "a1"},
                       {"value": "Lord Godalming", "kind": "primary", "from": "a1"}],
             "facets": []},
            {"id": "father", "type": "person", "from": "a1",       # the father: his name at 1 is right
             "names": [{"value": "Lord Godalming", "kind": "primary", "from": "a1"},
                       {"value": "Godalming", "kind": "alias", "from": "a1"}],
             "facets": [{"id": "f.1", "from": "a1", "basis": "stated", "evidence": ["a1"], "text": "Father of Arthur."}]},
        ],
        "relations": [], "events": [], "recaps": [],
    }


def test_is_relative_use_reads_a_kin_phrase_about_the_entry():
    s = KIN_TEXTS[1]
    assert validate.is_relative_use("Lord Godalming", ["Arthur Holmwood", "Lord Godalming"], s)
    assert not validate.is_relative_use("Lord Godalming", ["Lord Godalming", "Godalming"], s)   # part of the name
    assert not validate.is_relative_use("Lord Godalming", ["Arthur Holmwood"], KIN_TEXTS[3])    # no kin phrase
    assert validate.is_relative_use("Mrs. Westenra", ["Lucy"], "Lucy, the daughter of Mrs. Westenra, was ill.")
    assert validate.is_relative_use("Mrs. Westenra", ["Lucy"], "Mrs. Westenra's daughter Lucy was ill.")
    assert not validate.relative_use("Mrs. Westenra", ["Lucy"], "Lucy was ill. Her mother Mrs. Westenra sat by.")
    assert validate.relative_use("Lord Godalming", ["Arthur Holmwood"], KIN_TEXTS[1])
    # a block that also uses the name for the entry is no relative use
    assert not validate.relative_use("Lord Godalming", ["Arthur Holmwood"],
                                     KIN_TEXTS[1] + " Lord Godalming came in at last.")


def test_sentences_keep_titles_and_initials():
    assert validate.sentences("Mr. Holmwood met Dr. J. Seward. Then he left! Did he? Yes.") == [
        "Mr. Holmwood met Dr. J. Seward.", "Then he left!", "Did he?", "Yes."]


def test_the_generator_reads_kin_phrases_the_same_way():
    from lorekeeper import generate
    assert generate.KIN_WORDS == validate.RELATIVE_WORDS
    assert generate.names_a_relative("Mrs. Westenra", ["her mother Mrs. Westenra"])
    assert not generate.names_a_relative("Mrs. Westenra", ["Mrs. Westenra came in"])


def test_a_relatives_name_is_early_for_the_entry_but_not_for_the_relative():
    book = kin_book()
    doc = kin_index(book)
    own = validate.own_first_uses(doc, book.blocks, book.chapters)
    assert own == {("arthur", tuple(text.words("Lord Godalming"))): 3}
    errs = [(i.where, i.message) for i in validate.check_against_book(doc, book.blocks, book.chapters)
            if i.level == "error"]
    assert errs == [("entities[0].names[1] (arthur)", "spoiler: name 'Lord Godalming' is revealed before the book "
                     "first uses it for this entry (first used at seq 3)")]
    res = repair.repair(doc, book, [])
    assert res.ok, res.problems
    [ch] = res.changes
    assert (ch.entity, ch.name, ch.old_seq, ch.new_seq, ch.relative) == ("arthur", "Lord Godalming", 1, 3, 1)
    assert res.doc["entities"][0]["from"] == "a1"                  # Arthur Holmwood still names him at 1
    assert res.doc["entities"][1] == doc["entities"][1]            # the father is left alone
    assert not repair.repair(res.doc, book, []).changed


def test_a_name_used_only_for_a_relative_is_reported_and_left():
    book = kin_book()
    book.blocks[3] = epub.Block(3, 0, text.words(KIN_TEXTS[2] + " again"), KIN_TEXTS[2] + " again")
    doc = kin_index(book)
    issues = [(i.level, i.message) for i in validate.check_against_book(doc, book.blocks, book.chapters)]
    assert ("warning", "name 'Lord Godalming' is used only for a relative in the story text (first at seq 1)") in issues
    res = repair.repair(doc, book, [])
    assert res.ok and not res.changed                              # kept; the identity repair removes such names
    assert res.relative_only == [("arthur", "Lord Godalming", 1)]


def test_place_orders_by_seq_hint_and_repair_refuses_an_index_it_would_make_worse():
    """Round 2: an anchor that cannot be found (hint 150, no such fingerprint) sits before one that resolves; placing by
    where anchors resolve would slide a new anchor past it and reveal its facet earlier. Hints order the insert, which
    leaves the index's problems where they were, so the repair refuses it rather than write a worse copy."""
    from lorekeeper import anchors as anchors_mod
    book = make_book()
    doc = make_index(book)
    doc["anchors"].insert(1, {"id": "lost", "fp": "0" * 16, "seq": 150})       # unresolved, hint out of order
    doc["entities"][0]["facets"][0].update({"from": "lost", "evidence": ["a5"]})  # a facet that hangs on it
    fresh = copy.deepcopy(doc)
    anchors = doc["anchors"]
    resolved = anchors_mod.resolve(anchors, book.blocks)
    assert resolved["lost"] is None
    aid, created = anchors_mod.place(anchors, book.blocks, book.chapters, 8, resolved)
    assert created and [a["id"] for a in anchors].index(aid) < [a["id"] for a in anchors].index("lost")
    res = repair.repair(fresh, book, [])
    assert not res.ok and res.problems                                           # refused: nothing to write
    # without `resolved` (the editor) the hint is all there is
    wrong = {"id": "liar", "fp": book.blocks[9].fingerprint, "seq": 8}
    assert anchors_mod.place([dict(wrong)], book.blocks, book.chapters, 8) == ("liar", False)


def _lost_index(book, hint):
    """Anchors a5, "lost" (no such fingerprint; the hint, or none), a11; a facet hangs on "lost", which gates at 11 (the
    next anchor that resolves). The name "Mrs. Harker" is revealed at 5 and first used at 8: the repair mints at 8."""
    doc = make_index(book)
    lost = {"id": "lost", "fp": "0" * 16}
    if hint is not None:
        lost["seq"] = hint
    doc["anchors"] = [anchor(book, 5), lost, anchor(book, 11)]
    doc["coverage"]["through"] = "a11"
    doc["relations"], doc["events"] = [], []
    doc["entities"] = doc["entities"][:2]
    doc["entities"][1]["facets"] = [{"id": "f.m1", "from": "lost", "basis": "stated", "evidence": ["a5"],
                                     "text": "A letter writer."}]
    assert validate.check_index(doc, []) == []
    return doc


def test_a_repair_never_reveals_anything_earlier_than_before():
    """Round 3: a minted anchor placed after an unresolved one would pull what hangs on that one earlier (11 -> 8)."""
    book = make_book()
    for hint in (7, None):                                  # a hint below the mint's block (8), and none
        doc = _lost_index(book, hint)
        res = repair.repair(doc, book, [])
        assert not res.ok, hint
        assert any("f.m1" in p and "earlier than before (11)" in p for p in res.problems), res.problems


def test_revealed_earlier_ignores_moves_to_later_blocks():
    book = make_book()
    doc = make_index(book)
    res = repair.repair(doc, book, [])
    assert res.ok and repair.revealed_earlier(doc, res.doc, book.blocks) == []
    gone = copy.deepcopy(res.doc)
    gone["anchors"] = [a for a in gone["anchors"] if a["id"] != "a5"]       # an anchor that disappears is reported
    assert repair.revealed_earlier(res.doc, gone, book.blocks) == ["anchor a5 would be gone"]


def test_a_repair_never_moves_an_anchor_earlier_even_when_no_item_hangs_on_it():
    """Round 4: pictures and notes outside the index key on anchors. "lost" (hint 7, gates at 11) has nothing of the index
    on it once the repair moves everything off; the mint at 8 goes after it and would pull it to 8."""
    book = make_book()
    doc = make_index(book)
    doc["anchors"] = [anchor(book, 5), {"id": "lost", "fp": "0" * 16, "seq": 7}, anchor(book, 11)]
    doc["coverage"]["through"] = "a11"
    doc["relations"], doc["events"] = [], []
    doc["entities"] = doc["entities"][:2]
    doc["entities"][1]["facets"] = []
    assert validate.check_index(doc, []) == []
    res = repair.repair(doc, book, [])
    assert not res.ok
    assert any(p.startswith("anchor lost would be revealed at seq 8, earlier than before (11)") for p in res.problems), res.problems


def test_a_repair_will_not_mint_an_anchor_past_the_last_one():
    """Round 5: with no edition file the Reader scales by the highest seq hint, so a new highest hint would move every
    other anchor earlier on screen; the repair refuses a first use past the index's last anchor."""
    book = make_book()
    doc = make_index(book)
    doc["anchors"] = [anchor(book, 5), anchor(book, 6)]                  # the first use of "Mrs. Harker" is at 8
    doc["coverage"]["through"] = "a6"
    doc["relations"], doc["events"] = [], []
    doc["entities"] = doc["entities"][:2]
    doc["entities"][1]["facets"] = []
    assert validate.check_index(doc, []) == []
    res = repair.repair(doc, book, [])
    assert not res.ok and not res.changed
    assert res.problems == ["first use of 'Mrs. Harker' (seq 8) is past the index's last anchor"]
    doc["anchors"].append(anchor(book, 11))                              # an anchor after it: the mint at 8 is inside
    doc["coverage"]["through"] = "a11"
    assert repair.repair(doc, book, []).ok


def test_the_ceiling_is_the_highest_seq_hint_not_where_a_hintless_anchor_resolves():
    """Round 6: a5, a6 and a tail with no seq whose fingerprint is block 11; a first use at 8 is past every hint, which
    would raise the highest hint (the Reader's scale with no edition file), so it is refused though 11 resolves further."""
    book = make_book()
    doc = make_index(book)
    doc["anchors"] = [anchor(book, 5), anchor(book, 6), {"id": "tail", "fp": book.blocks[11].fingerprint}]
    doc["coverage"]["through"] = "tail"
    doc["relations"], doc["events"] = [], []
    doc["entities"] = doc["entities"][:2]
    doc["entities"][1]["facets"] = []
    assert validate.check_index(doc, []) == []
    res = repair.repair(doc, book, [])
    assert not res.ok and not res.changed
    assert res.problems == ["first use of 'Mrs. Harker' (seq 8) is past the index's last anchor"]
    for a in doc["anchors"]:                                  # with no hint anywhere the resolved block is the ceiling
        a.pop("seq", None)
    assert repair.repair(doc, book, []).ok


def test_repair_names_takes_every_prior_when_the_flag_is_repeated(monkeypatch):
    """`--prior A --prior B` and `--prior A B` both give the repair every earlier book, in order (a repeated
    flag once kept only the last one, so a third series book was refused as missing its earlier books)."""
    from lorekeeper import cli
    seen = []
    monkeypatch.setattr(cli, "cmd_repair_names", lambda args: seen.append(args.prior) or 0)
    cli.main(["repair-names", "c.json", "--epub", "c.epub", "--prior", "a.json", "--prior", "b.json"])
    cli.main(["repair-names", "c.json", "--epub", "c.epub", "--prior", "a.json", "b.json"])
    assert seen == [["a.json", "b.json"], ["a.json", "b.json"]]
