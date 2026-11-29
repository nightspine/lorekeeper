"""validate.early_text: nothing an index says comes before the book says it (SPEC §6), as warnings."""

import copy
import json

import pytest

from lorekeeper import epub, text, validate

from .conftest import ROOT, corpus_epub

EXAMPLES = [("dracula/dracula.json", "pg345/pg345.epub", []),
            ("sherlock-holmes/study-in-scarlet.json", "pg244/pg244.epub", []),
            ("sherlock-holmes/sign-of-four.json", "pg2097/pg2097.epub", ["pg244/pg244.epub"])]

# A small book: a title page, a contents page, then the story.
BOOK = [
    "The Lantern Book by Ada Quill",                                    # 0 title page
    "Contents",                                                         # 1 contents
    "Chapter One The Mill",                                             # 2
    "Chapter Two Bertram Comes Home",                                   # 3
    "Chapter Three The Wedding of Bertram and Sela",                    # 4
    "Chapter One The Mill",                                             # 5 story starts
    "The miller walked down to the river every morning before dawn.",  # 6
    "His daughter Sela kept the accounts and the keys of the mill.",   # 7
    "Chapter Two Bertram Comes Home",                                   # 8
    "Bertram came back from the ZOÖLOGICAL gardens with a heavy bag.", # 9
    "Chapter Three The Wedding of Bertram and Sela",                    # 10
]
CHAPTERS = [epub.Chapter("The Lantern Book", 0), epub.Chapter("Contents", 1),
            epub.Chapter("Chapter One The Mill", 5), epub.Chapter("Chapter Two Bertram Comes Home", 8),
            epub.Chapter("Chapter Three The Wedding of Bertram and Sela", 10)]


def _blocks(texts=BOOK, spine=None):
    return [epub.Block(i, (spine or {}).get(i, 0 if i == 0 else 1 if i < 5 else 2), text.words(t), t)
            for i, t in enumerate(texts)]


def _index(blocks, facets, anchors_at=(6, 7, 9), **extra):
    anchors = [{"id": f"a{s}", "fp": blocks[s].fingerprint, "seq": s} for s in anchors_at]
    ent = {"id": "miller", "type": "person", "from": anchors[0]["id"],
           "names": [{"value": "the miller", "from": anchors[0]["id"]}], "facets": facets}
    return {"anchors": anchors, "editions": [], "entities": [ent], "relations": [], "events": [],
            "recaps": [], **extra}


def _facet(fid, at, body, evidence=None):
    return {"id": fid, "from": at, "text": body, "evidence": evidence or [at]}


def _found(index, blocks=None, chapters=CHAPTERS, earlier=()):
    return [(i.level, i.where, i.message) for i in validate.early_text(index, blocks or _blocks(), chapters, earlier=earlier)]


def test_a_name_the_story_has_not_used_yet_is_flagged_with_its_first_use():
    b = _blocks()
    ix = _index(b, [_facet("f1", "a6", "A miller whose son Bertram is away.")])
    assert _found(ix, b) == [("warning", "f1", "spoiler: text uses Bertram before the book does (first used at seq 8)")]


def test_the_same_name_once_the_story_has_used_it_is_fine():
    b = _blocks()
    assert _found(_index(b, [_facet("f1", "a9", "A miller whose son Bertram is back.")]), b) == []


def test_the_contents_never_counts_as_a_use_with_or_without_its_own_toc_entry():
    b = _blocks()
    ix = _index(b, [_facet("f1", "a7", "Keeps the keys; her wedding to Bertram is ahead.")])
    want = [("warning", "f1", "spoiler: text uses Bertram before the book does (first used at seq 8)")]
    assert _found(ix, b) == want
    # A contents page with no toc entry of its own (pg345 has one, other books do not): found by its titles.
    assert _found(ix, b, chapters=[c for c in CHAPTERS if c.title != "Contents"]) == want


def test_a_word_the_story_never_uses_is_flagged():
    b = _blocks()
    ix = _index(b, [_facet("f1", "a7", "Keeps the keys of the Lantern Mill and the Harbour.")])
    assert _found(ix, b) == [("warning", "f1", "spoiler: text uses Harbour before the book does "
                                                "(never used in the story text)")]


def test_the_title_page_counts_as_a_use():
    b = _blocks()
    assert _found(_index(b, [_facet("f1", "a6", "A miller in a book by Quill.")]), b) == []


def test_capitals_and_accents_in_the_book_count():
    b = _blocks()
    ix = _index(b, [_facet("f1", "a9", "Back from the Zoological gardens.")])
    assert _found(ix, b) == []


def test_an_earlier_series_book_counts_as_read():
    b = _blocks()
    ix = _index(b, [_facet("f1", "a6", "A miller whose son Tobin is away.")])
    assert len(_found(ix, b)) == 1
    earlier = [epub.Block(0, 0, text.words("Tobin left the valley in the spring."), "Tobin left the valley in the spring.")]
    assert _found(ix, b, earlier=[earlier]) == []


@pytest.mark.parametrize("body, phrase", [
    ("Sela, whose later marriage to Bertram is ahead.", "whose later"),
    ("Sela, his future wife.", "his future"),
    ("Turns out to keep the keys.", "Turns out"),
    ("A miller who would later lose the mill.", "would later"),
])
def test_hindsight_wording_is_flagged(body, phrase):
    b = _blocks()
    got = _found(_index(b, [_facet("f1", "a9", body.replace("Sela", "Bertram"))]), b)
    assert [g for g in got if "hindsight" in g[2]] and phrase.lower() in got[0][2].lower()


def test_hindsight_is_checked_in_events_and_recaps_too():
    b = _blocks()
    ix = _index(b, [], events=[{"id": "e1", "from": "a9", "summary": "Bertram comes home, which will soon matter.",
                                "entities": ["miller"], "evidence": ["a9"]}])
    assert _found(ix, b) == [("warning", "e1", 'spoiler: hindsight wording "will soon"')]


def test_events_recaps_and_tie_labels_are_held_to_the_same_word_rule():
    b = _blocks()
    ix = _index(b, [], events=[{"id": "e1", "from": "a6", "summary": "The miller expects Bertram.",
                                "entities": ["miller"], "evidence": ["a6"]}],
                recaps=[{"id": "r1", "from": "a6", "scope": "chapter", "text": "The miller expects Bertram.", "evidence": ["a6"]}],
                relations=[{"id": "t1", "from": "a6", "src": "miller", "dst": "miller", "label": "father of Bertram",
                            "evidence": ["a6"]}])
    want = "spoiler: text uses Bertram before the book does (first used at seq 8)"
    assert sorted(_found(ix, b)) == [("warning", i, want) for i in ("e1", "r1", "t1")]
    for k in ("events", "recaps", "relations"):
        for it in ix[k]:
            it["from"] = "a9"
            it["evidence"] = ["a9"]
    assert _found(ix, b) == []


def test_an_early_name_that_opens_a_sentence_is_caught_when_the_index_lists_it():
    b = _blocks()
    ix = _index(b, [])
    ix["entities"].append({"id": "bertram", "type": "person", "from": "a9", "facets": [],
                           "names": [{"value": "Bertram", "from": "a9"}]})
    ix["events"] = [{"id": "e1", "from": "a6", "summary": "Bertram arrives at the mill.",
                     "entities": ["miller"], "evidence": ["a6"]},
                    {"id": "e2", "from": "a6", "summary": "Nobody arrives at the mill.",
                     "entities": ["miller"], "evidence": ["a6"]}]
    assert _found(ix, b) == [("warning", "e1", "spoiler: text uses Bertram before the book does (first used at seq 8)")]
    ix["events"][0]["from"] = "a9"
    assert _found(ix, b) == []
    ix["events"][0]["from"] = "a6"
    # Names the earlier books already list for someone are known to this book's reader.
    prior = [{"entities": [{"id": "bertram", "names": [{"value": "Bertram"}]}]}]
    assert [m for _, _, m in validate.early_text(ix, b, CHAPTERS, prior)] == []


def test_a_multi_word_name_opening_a_sentence_is_shown_whole():
    b = _blocks()
    ix = _index(b, [])
    ix["entities"].append({"id": "bs", "type": "person", "from": "a9", "facets": [],
                           "names": [{"value": "Bertram Comes", "from": "a9"}]})
    ix["recaps"] = [{"id": "r1", "from": "a6", "scope": "chapter", "text": "Bertram Comes back. Then it rains.",
                     "evidence": ["a6"]}]
    assert [m for _, _, m in _found(ix, b)] == ["spoiler: text uses Bertram Comes before the book does (first used at seq 8)"]


HON = ["The Lantern Book by Ada Quill", "Contents",
       "Chapter One The Mill", "Chapter Two Mr Hawkins Calls", "Chapter Three Dr Seward Keeps The Asylum",
       "Chapter One The Mill",
       "The miller walked down to the river every morning before dawn.",          # 6
       "Mr. Hawkins came home from the office with the papers and the keys.",     # 7
       "Dr. Seward keeps the asylum on the hill above the village and the mill.", # 8
       "Mrs. Harker wrote the long letter about the will to the old miller.",     # 9
       "Zoological gardens lie behind the mill and the old river wall."]          # 10


def _hon(body, listed, at="a6", spine=None):
    b = _blocks(HON)
    anchors = [{"id": f"a{s}", "fp": b[s].fingerprint, "seq": s} for s in (6, 7, 8, 9)]
    ents = [{"id": f"p{i}", "type": "person", "from": "a6", "facets": [], "names": [{"value": v, "from": "a6"}]}
            for i, v in enumerate(listed)]
    ents[0]["facets"] = [_facet("f1", at, body)]
    ix = {"anchors": anchors, "editions": [], "entities": ents, "relations": [], "events": [], "recaps": []}
    return [m for _, _, m in _found(ix, b, chapters=CHAPTERS[:2] + [epub.Chapter("Chapter One", 5)])]


@pytest.mark.parametrize("body, listed, word, seq", [
    ("She writes to Mr. Hawkins before anyone arrives.", ["Mr. Hawkins", "Peter Hawkins"], "Hawkins", 7),
    ("Dr. Seward keeps the asylum, she says.", ["Dr. John Seward"], "Seward", 8),
    ("She writes to Mrs. Harker about the will.", ["Mrs. Harker", "Mina Harker"], "Harker", 9),
])
def test_a_name_after_an_honorific_is_still_checked(body, listed, word, seq):
    got = _hon(body, listed)
    assert f"spoiler: text uses {word} before the book does (first used at seq {seq})" in got


def test_an_honorific_does_not_end_a_sentence_but_a_real_full_stop_does():
    # "Mr. Hawkins arrives" opening an event is found as the listed name; a later sentence after a full stop
    # still starts afresh ("Then" is ordinary).
    got = _hon("Mr. Hawkins arrives. Then it rains.", ["Mr. Hawkins"])
    assert got == ["spoiler: text uses Mr Hawkins before the book does (first used at seq 7)"]


def test_accents_are_folded_on_both_sides_for_sentence_openers():
    b = _blocks()      # the book spells it ZOÖLOGICAL (block 9, anchor a9)
    ix = _index(b, [_facet("f1", "a9", "Zoological gardens lie behind the mill.")])
    ix["entities"][0]["names"].append({"value": "Zoological", "from": "a9"})
    assert _found(ix, b) == []                         # unaccented text and name, accented book
    # The other way round: the text is accented, the book has the word later without the accent: it is the
    # same word, so it is early (first used at seq 9), not "never used".
    b2 = _blocks([t.replace("ZOÖLOGICAL", "zoological") for t in BOOK])
    ix = _index(b2, [_facet("f1", "a6", "Zoölogical gardens lie behind the mill.")])
    ix["entities"][0]["names"].append({"value": "Zoölogical", "from": "a6"})
    assert _found(ix, b2) == [("warning", "f1", "spoiler: text uses Zoological before the book does "
                                                "(first used at seq 9)")]
    # And a book that never uses it: never used.
    b3 = _blocks([t.replace("ZOÖLOGICAL", "botanical") for t in BOOK])
    ix = _index(b3, [_facet("f1", "a6", "Zoölogical gardens lie behind the mill.")])
    ix["entities"][0]["names"].append({"value": "Zoölogical", "from": "a6"})
    assert _found(ix, b3)[0][2] == "spoiler: text uses Zoological before the book does (never used in the story text)"


def test_an_events_setting_is_read_too():
    b = _blocks()
    ix = _index(b, [], events=[{"id": "e1", "from": "a6", "summary": "The miller walks to the river.",
                                "entities": ["miller"], "evidence": ["a6"], "setting": {"text": "the grounds of Bertram"}}])
    assert _found(ix, b) == [("warning", "e1", "spoiler: text uses Bertram before the book does (first used at seq 8)")]


def test_an_evidence_anchor_that_does_not_resolve_is_its_own_warning():
    b = _blocks()
    ix = _index(b, [_facet("f1", "a6", "A miller.", evidence=["a7"])])
    ix["anchors"][1]["fp"] = "0" * 16
    got = _found(ix, b)
    assert ("warning", "f1", "evidence anchor 'a7' is not found in this edition") in got
    assert not [g for g in got if "table of contents" in g[2]]


@pytest.mark.parametrize("body, phrase", [
    ("The passages never show the mill.", "The passages"),
    ("Described in the companion's notes.", "the companion"),
    ("This passage is about the mill.", "This passage"),
])
def test_text_about_the_text_is_flagged(body, phrase):
    b = _blocks()
    got = _found(_index(b, [_facet("f1", "a6", body)]), b)
    assert ("warning", "f1", f'spoiler: talks about the text, not the story "{phrase}"') in got


def test_a_companion_way_on_a_ship_is_not_about_the_text():
    b = _blocks()
    assert _found(_index(b, [_facet("f1", "a6", "A stranger came up the companion-way.")]), b) == []


def test_evidence_only_in_the_contents_is_flagged():
    b = _blocks()
    ix = _index(b, [_facet("f1", "a6", "A miller.", evidence=["c3"])], anchors_at=(3, 6, 7, 9))
    ix["anchors"][0]["id"] = "c3"
    ix["entities"][0]["from"] = ix["entities"][0]["names"][0]["from"] = "a6"
    assert ("warning", "f1", "spoiler: evidence only in the table of contents") in _found(ix, b)
    ix["entities"][0]["facets"][0]["evidence"] = ["c3", "a6"]
    assert _found(ix, b) == []


def test_an_unresolved_anchor_takes_the_next_resolved_block():
    b = _blocks()
    ix = _index(b, [_facet("f1", "a7", "A miller whose son Bertram is back.", evidence=["a6"])])
    ix["anchors"][1]["fp"] = "0" * 16          # a7 no longer resolves: it reads at a9's block
    assert _found(ix, b) == []


def test_findings_are_warnings_in_check_against_book():
    b = _blocks()
    ix = _index(b, [_facet("f1", "a6", "A miller whose son Bertram is away.")])
    got = validate.check_against_book(ix, b, CHAPTERS)
    assert [i.level for i in got if i.message.startswith("spoiler:")] == ["warning"]


# ---- the examples, against their books ----

def _example(rel):
    return json.loads((ROOT / "examples" / rel).read_text())


@pytest.mark.parametrize("rel, book, earlier", EXAMPLES, ids=[e[0] for e in EXAMPLES])
def test_the_examples_say_nothing_before_the_book_does(rel, book, earlier):
    bk = epub.read(corpus_epub(book))
    prior = [epub.blocks(corpus_epub(p)) for p in earlier]
    found = [str(i) for i in validate.early_text(_example(rel), bk.blocks, bk.chapters, earlier=prior)
             if "talks about the text" not in i.message]
    assert found == []


@pytest.mark.parametrize("rel, book, earlier", EXAMPLES, ids=[e[0] for e in EXAMPLES])
@pytest.mark.xfail(reason="the Dracula example's pictures-era profiles still say \"the passages\" "
                          "(spec-keeper to rewrite); drop this mark and the filter above when it does", strict=False)
def test_the_examples_never_talk_about_the_text(rel, book, earlier):
    bk = epub.read(corpus_epub(book))
    found = [str(i) for i in validate.early_text(_example(rel), bk.blocks, bk.chapters) if "talks about the text" in i.message]
    assert found == []


def test_a_planted_early_name_in_the_dracula_example_is_caught():
    bk = epub.read(corpus_epub("pg345/pg345.epub"))
    ix = copy.deepcopy(_example("dracula/dracula.json"))
    first = ix["anchors"][next(i for i, a in enumerate(ix["anchors"]) if a.get("seq", 0) >= 44)]["id"]
    ent = next(e for e in ix["entities"] if e["facets"])
    ent["facets"].append({"id": "planted.1", "from": first, "evidence": [first],
                          "text": "Travels to meet Van Helsing, the Amsterdam doctor."})
    got = [i.message for i in validate.early_text(ix, bk.blocks, bk.chapters) if i.where == "planted.1"]
    assert "spoiler: text uses Van before the book does (first used at seq 492)" in got
    assert "spoiler: text uses Helsing before the book does (first used at seq 492)" in got
    # The check is a warning: validate --epub still passes the file.
    issues = validate.check_against_book(ix, bk.blocks, bk.chapters)
    assert {i.level for i in issues if i.where == "planted.1"} == {"warning"}


def test_the_fetched_corpus_is_the_examples_edition():
    """tests/corpus.json pins the text each example was built from: the two may not drift apart."""
    pins = {b["path"]: b["textHash"] for b in json.loads((ROOT / "tests" / "corpus.json").read_text())["books"]}
    for rel, book, _ in EXAMPLES:
        built = {e["textHash"] for e in _example(rel)["editions"] if e.get("builtFrom")}
        assert pins[book] in built, rel


def test_validate_matches_each_epub_to_its_index_whatever_the_flag_order(tmp_path, capsys):
    """`--epub` files are paired with indexes by the edition each was built from, and the earlier book is
    the one before in the series, not the one given first."""
    import shutil

    from lorekeeper import cli
    scarlet = ROOT / "examples" / "sherlock-holmes" / "study-in-scarlet.json"
    four = ROOT / "examples" / "sherlock-holmes" / "sign-of-four.json"
    series = ROOT / "examples" / "sherlock-holmes" / "series.json"
    p244, p2097, p345 = (corpus_epub(x) for x in ("pg244/pg244.epub", "pg2097/pg2097.epub", "pg345/pg345.epub"))
    base = [str(scarlet), str(four), "--series", str(series)]
    assert cli.main(["validate", *base, "--epub", str(p244), "--epub", str(p2097)]) == 0
    straight = capsys.readouterr().out
    assert cli.main(["validate", *base, "--epub", str(p2097), "--epub", str(p244)]) == 0
    assert capsys.readouterr().out == straight
    # Reversed index order too: Scarlet is still read before Sign of Four.
    assert cli.main(["validate", str(four), str(scarlet), "--series", str(series),
                     "--epub", str(p2097), "--epub", str(p244)]) == 0
    capsys.readouterr()
    # A book that is no index's edition is refused.
    assert cli.main(["validate", *base, "--epub", str(p244), "--epub", str(p345)]) == 2
    assert "not the edition" in capsys.readouterr().err
