"""Recaps revealed at the end of their own chapter when it closes on a short line (recap_ends)."""
from lorekeeper import anchors, recap_ends, text, validate
from lorekeeper.epub import Block, Book, Chapter


def _book(paras):
    """paras: [(chapter index, sentence)]; each sentence its own block."""
    blocks, chapters = [], []
    for i, (ch, s) in enumerate(paras):
        if len(chapters) <= ch:
            chapters.append(Chapter(f"Chapter {ch + 1}", i))
        blocks.append(Block(i, 0, text.words(s), s))
    return Book(blocks=blocks, chapters=chapters)


LONG = "the {} grey river ran slowly past the old mill at the bottom of the hill"
BOOK = _book([(0, LONG.format("first")), (0, LONG.format("second")), (0, "Oh God, he said."),
              (1, "Two"), (1, LONG.format("third")), (1, LONG.format("fourth"))])


def test_a_short_last_line_keeps_the_recap_in_its_chapter():
    el = anchors.eligible(BOOK.blocks)
    assert recap_ends.end_block(BOOK, el, 2) == 1          # not 4, the next chapter's first paragraph


def test_a_long_tail_keeps_the_old_place():
    long_tail = _book([(0, LONG.format("first")), *[(0, "Short line here now.")] * 0,
                       (0, "One two three four five."), (0, "One two three four fives."), (0, "Six seven eight nine ten."),
                       (0, "Eleven twelve thirteen fourteen."), (0, "a b c d e"), (0, "f g h i j"), (0, "k l m n o"),
                       (1, LONG.format("third"))])
    el = anchors.eligible(long_tail.blocks)
    assert recap_ends.end_block(long_tail, el, 7) == 8      # 33 words after the last long block: past TAIL_WORDS


def test_an_eligible_last_block_is_its_own_end():
    el = anchors.eligible(BOOK.blocks)
    assert recap_ends.end_block(BOOK, el, 1) == 1
    assert recap_ends.end_block(BOOK, el, 5) == 5


def _index():
    a = lambda seq: {"id": f"a{seq}", "seq": seq, "fp": BOOK.blocks[seq].fingerprint}
    return {"lorekeeper": "0.1", "id": "t", "title": "T", "kind": "index",
            "editions": [{"textHash": text.text_hash(b.words for b in BOOK.blocks), "builtFrom": True}],
            "anchors": [a(0), a(4), a(5)], "coverage": {"through": "a5", "complete": True},
            "entities": [], "events": [], "relations": [],
            "recaps": [{"id": "t.chapter.1", "from": "a4", "text": "The river ran past the mill.", "evidence": ["a4"],
                        "scope": "chapter", "title": "Chapter 1"},
                       {"id": "t.recap.1", "from": "a4", "text": "So far the river ran past the mill.", "evidence": ["a0", "a4"]},
                       {"id": "t.chapter.2", "from": "a5", "text": "The river kept running.", "evidence": ["a5"],
                        "scope": "chapter", "title": "Chapter 2"}]}


def test_repair_moves_the_recap_and_the_story_so_far_with_it():
    res = recap_ends.repair(_index(), BOOK, [])
    assert res.ok, res.problems
    by = {r["id"]: r for r in res.doc["recaps"]}
    assert by["t.chapter.1"]["from"] == by["t.recap.1"]["from"]
    new = next(x for x in res.doc["anchors"] if x["id"] == by["t.chapter.1"]["from"])
    assert new["seq"] == 1
    assert by["t.chapter.1"]["evidence"] == [new["id"]]
    assert by["t.recap.1"]["evidence"][-1] == new["id"]
    assert by["t.chapter.2"]["from"] == "a5"                 # anchored inside its own chapter: untouched
    assert [x["seq"] for x in res.doc["anchors"]] == sorted(x["seq"] for x in res.doc["anchors"])
    assert len(res.changes) == 2


def test_repair_leaves_a_clean_index_alone():
    doc = _index()
    doc["recaps"] = doc["recaps"][2:]
    res = recap_ends.repair(doc, BOOK, [])
    assert res.ok and not res.changed


def test_a_shared_anchor_with_the_next_chapters_own_recap_is_left():
    doc = _index()
    doc["recaps"].insert(2, {"id": "t.chapter.9", "from": "a4", "text": "The river froze.", "evidence": ["a4"],
                             "scope": "chapter", "title": "Chapter 2"})
    res = recap_ends.repair(doc, BOOK, [])
    assert res.ok and not res.changed


def test_a_title_cut_at_120_characters_still_matches():
    long = "A" * 130
    book = Book(blocks=BOOK.blocks, chapters=[Chapter(long, 0), Chapter("Two", 3)])
    doc = _index()
    doc["recaps"][0]["title"] = long[:120]
    res = recap_ends.repair(doc, book, [])
    assert res.ok and len(res.changes) == 2
