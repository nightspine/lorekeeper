from lorekeeper import epub, validate

from .conftest import corpus_epub


def _errors(issues):
    return [str(i) for i in issues if i.level == "error"]


def _facet(index, fid):
    return next(f for e in index["entities"] for f in e["facets"] if f["id"] == fid)


def test_examples_are_valid(scarlet, four, series):
    assert _errors(validate.check_index(scarlet)) == []
    assert _errors(validate.check_series(series, [scarlet, four])) == []


def test_examples_valid_against_their_books(scarlet, four):
    assert _errors(validate.check_against_book(scarlet, epub.blocks(corpus_epub("pg244/pg244.epub")))) == []
    assert _errors(validate.check_against_book(four, epub.blocks(corpus_epub("pg2097/pg2097.epub")))) == []


def test_evidence_after_reveal(scarlet):
    _facet(scarlet, "sis.holmes.1")["evidence"].append("ch2.para50")
    assert any("comes after the reveal point" in e for e in _errors(validate.check_index(scarlet)))


def test_unknown_anchor(scarlet):
    _facet(scarlet, "sis.holmes.1")["from"] = "ch9.para99"
    assert any("unknown anchor" in e for e in _errors(validate.check_index(scarlet)))


def test_replaces_must_point_backwards(scarlet):
    _facet(scarlet, "sis.holmes.1")["replaces"] = ["sis.holmes.14"]
    assert any("revealed later" in e for e in _errors(validate.check_index(scarlet)))


def test_duplicate_item_ids(scarlet):
    _facet(scarlet, "sis.holmes.2")["id"] = "sis.holmes.1"
    assert any("duplicate item id" in e for e in _errors(validate.check_index(scarlet)))


def test_reveal_past_coverage(scarlet):
    scarlet["coverage"]["through"] = "ch2.para01"
    assert any("after coverage.through" in e for e in _errors(validate.check_index(scarlet)))


def test_relation_before_entity(scarlet, four, series):
    scarlet["relations"][0]["from"] = "pt1.note"  # Murray not yet introduced
    assert any("before it is revealed" in e for e in _errors(validate.check_series(series, [scarlet, four])))
    del scarlet["series"]  # standalone: no earlier book could have introduced him
    assert any("before it is revealed" in e for e in _errors(validate.check_index(scarlet)))


def test_cross_book_reference_needs_prior_book(scarlet, four, series):
    # Validated alone, book 2's reference into book 1 is only a warning...
    assert _errors(validate.check_index(four)) == []
    # ...but with book 1 present, a bad reference is an error.
    four["relations"][0]["replaces"] = ["sis.rel.does-not-exist"]
    assert _errors(validate.check_series(series, [scarlet, four]))


def test_verbatim_quote_rejected(scarlet):
    _facet(scarlet, "sis.bakerst.1")["text"] = "I have my eye on a suite in Baker Street, he said."
    issues = validate.check_against_book(scarlet, epub.blocks(corpus_epub("pg244/pg244.epub")))
    assert any("consecutive words" in e for e in _errors(issues))


def test_schema_errors_short_circuit(scarlet):
    del scarlet["anchors"]
    assert _errors(validate.check_index(scarlet))


def test_book_kind_known_unknown_and_empty(scarlet):
    assert not _errors(validate.check_index(scarlet))
    scarlet["bookKind"] = "self-help"
    assert not _errors(validate.check_index(scarlet))
    scarlet["bookKind"] = "cookbook"
    assert not _errors(validate.check_index(scarlet))
    scarlet["bookKind"] = ""
    assert _errors(validate.check_index(scarlet))


def test_book_kind_on_series_manifest(scarlet, four, series):
    series["bookKind"] = "fiction"
    assert not _errors(validate.check_series(series, [scarlet, four]))
    series["bookKind"] = ""
    assert _errors(validate.check_series(series, [scarlet, four]))


def test_book_kind_in_view_and_lookup_schemas():
    view = {"lorekeeper": "0.1", "kind": "view", "bookKind": "non-fiction",
            "position": {"book": None, "anchor": None}, "coverage": {"complete": True, "through": "a1", "exhausted": False},
            "entities": [], "relations": [], "relationHistory": [], "events": [], "recap": None, "chapters": []}
    assert not _errors(validate.check_schema(view, "view"))
    view["bookKind"] = ""
    assert _errors(validate.check_schema(view, "view"))
    row = {"id": "a.b", "title": "T", "bookKind": "self-help", "match": "text", "complete": True,
           "digest": "sha256:" + "0" * 64, "href": "/v0/indexes/a.b"}
    lookup = {"$schema": "https://json-schema.org/draft/2020-12/schema",
              "$defs": validate.schema("api")["$defs"], "$ref": "#/$defs/lookup"}
    from jsonschema import Draft202012Validator as V
    assert not list(V(lookup).iter_errors({"results": [row]}))
    row["bookKind"] = ""
    assert list(V(lookup).iter_errors({"results": [row]}))


def test_event_setting_rules(scarlet, four, series):
    import copy

    def errors(ix, prior=()):
        return [i for i in validate.check_index(ix, list(prior)) if i.level == "error"]

    ok = copy.deepcopy(scarlet)
    ok["events"][0]["setting"] = {"text": "a b c d e f g h"}   # eight words
    assert errors(ok) == []
    ok["events"][0]["setting"] = {"text": "the battle of Maiwand", "place": "maiwand"}
    assert errors(ok) == []
    for setting in ({"text": "a b c d e f g h i"}, {"text": ""}, {"text": " padded"}, {"place": "maiwand"},
                    {"text": "x", "extra": 1}):
        bad = copy.deepcopy(scarlet)
        bad["events"][0]["setting"] = setting
        assert errors(bad), setting
    for place in ("no-such-entity", "watson"):   # unknown id; an entity that is not a place
        bad = copy.deepcopy(scarlet)
        bad["events"][0]["setting"] = {"text": "x", "place": place}
        assert errors(bad), place
    # A place from an earlier book is fine when the earlier books are supplied.
    later = copy.deepcopy(four)
    later["events"][0]["setting"] = {"text": "Baker Street", "place": "baker-street"}
    assert errors(later, [scarlet]) == []


def test_a_repeated_fingerprint_is_warned(monkeypatch):
    from lorekeeper import text
    texts = ["One two three four five six seven", "One two three four five six seven", "Eight nine ten eleven twelve thirteen"]
    blocks = [epub.Block(i, 0, text.words(t), t) for i, t in enumerate(texts)]
    fp = [text.fingerprint(b.words) for b in blocks]
    assert fp[0] == fp[1]
    ed = {"textHash": text.text_hash(b.words for b in blocks), "builtFrom": True}
    index = {"anchors": [{"id": "a0", "fp": fp[0], "seq": 0}, {"id": "a2", "fp": fp[2], "seq": 2}],
             "editions": [ed], "entities": [], "relations": [], "events": [], "recaps": []}
    got = [(i.level, i.where, i.message) for i in validate.check_against_book(index, blocks)]
    assert got == [("warning", "anchors[0]", "fingerprint is not unique in this edition")]


def _arc_errors(issues):
    return [e for e in _errors(issues) if "arc" in e]


def test_an_arc_replaces_only_an_arc_of_the_same_entity_and_book(scarlet, four, series):
    # The examples' own chain (sis.holmes.a2 replaces a1) is fine.
    assert _arc_errors(validate.check_index(scarlet)) == []
    # Another book's arc: each book keeps its own.
    _facet(four, "sof.holmes.a1")["replaces"] = ["sis.holmes.a2"]
    assert any("arc of another book" in e for e in _errors(validate.check_series(series, [scarlet, four])))
    # Another entity's arc.
    stamford = _facet(scarlet, "sis.stamford.2")
    stamford.update(kind="arc", replaces=["sis.holmes.a1"], **{"from": "ch2.para28"})
    assert any("arc of another entity" in e for e in _errors(validate.check_index(scarlet)))


def test_an_arc_may_not_replace_a_detail_nor_a_detail_an_arc(scarlet):
    _facet(scarlet, "sis.holmes.a1")["replaces"] = ["sis.holmes.1"]
    assert any("can replace only arcs" in e for e in _errors(validate.check_index(scarlet)))
    _facet(scarlet, "sis.holmes.a1").pop("replaces")
    _facet(scarlet, "sis.holmes.a2")["kind"] = "profile"       # a profile now replaces the arc a1
    assert any("only an arc can replace" in e for e in _errors(validate.check_index(scarlet)))


def test_an_arc_longer_than_400_characters_is_refused(scarlet):
    _facet(scarlet, "sis.holmes.a2")["text"] = "x" * 401
    assert validate.check_index(scarlet)
    _facet(scarlet, "sis.holmes.a2")["text"] = "x" * 400
    assert _errors(validate.check_index(scarlet)) == []


def test_an_item_cannot_replace_itself(scarlet):
    _facet(scarlet, "sis.holmes.a2")["replaces"] = ["sis.holmes.a2"]
    assert any("cannot replace itself" in e for e in _errors(validate.check_index(scarlet)))
    _facet(scarlet, "sis.holmes.a2")["replaces"] = ["sis.holmes.a1"]
    rel = scarlet["relations"][0]
    rel["replaces"] = [rel["id"]]
    assert any("cannot replace itself" in e for e in _errors(validate.check_index(scarlet)))


# ---- names before their first use ---------------------------------------------------------------------------

def _names(index, book, prior=None):
    return [(i.level, i.message) for i in validate.check_names(index, book.blocks, book.chapters, prior)]


def test_counts_as_use_skips_a_contents_list_but_not_the_front_matter():
    from .test_repair import make_book
    book = make_book()
    assert validate.counts_as_use(book.blocks, book.chapters) == set(range(4, 12))     # the "Contents" toc section
    assert validate.counts_as_use(book.blocks) == set(range(4, 12))                    # no toc: by the lines' shape
    real = epub.read(corpus_epub("pg345/pg345.epub"))
    skipped = {b.seq for b in real.blocks} - validate.counts_as_use(real.blocks, real.chapters)
    assert skipped == set(range(11, 39))           # the contents list; the dedication (10) and the note (39) count
    assert validate.counts_as_use(real.blocks) == validate.counts_as_use(real.blocks, real.chapters)


def test_a_cast_list_section_never_counts():
    real = epub.read(corpus_epub("pg1524/pg1524.epub"))
    cast = next(c for c in real.chapters if c.title.startswith("Dramatis"))
    assert cast.start not in validate.counts_as_use(real.blocks, real.chapters)


def test_first_uses_is_the_spoiler_gates_rule():
    from lorekeeper import registry, text

    from .test_repair import make_book, make_index
    book = make_book()
    doc = make_index(book)
    firsts = validate.first_uses(doc, book.blocks, book.chapters)
    assert firsts[tuple(text.words("Mrs. Harker"))] == 8            # not 2, the contents line
    assert firsts[tuple(text.words("Jonathan Harker"))] == 5
    assert firsts[tuple(text.words("the ghost"))] is None
    gate = registry.spoiler_gate(doc, book.blocks, book.chapters)
    assert (gate["found"], gate["early"]) == (2, 1)


def test_an_early_name_is_an_error_and_a_never_used_one_a_warning():
    from .test_repair import make_book, make_index
    book = make_book()
    doc = make_index(book)
    assert _names(doc, book) == [
        ("error", "spoiler: name 'Mrs. Harker' is revealed before the book first uses it (first used at seq 8)"),
        ("warning", "name 'the ghost' is never used in the story text")]
    # exactly at its first-use block passes
    doc["anchors"].insert(2, {"id": "a8", "fp": book.blocks[8].fingerprint, "seq": 8})
    m = doc["entities"][1]
    m["names"][0]["from"] = "a8"
    assert ("error", "spoiler: name 'Mrs. Harker' is revealed before the book first uses it (first used at seq 8)") \
        not in _names(doc, book)


def test_an_earlier_books_name_is_exempt_and_unknown_earlier_books_warn():
    from .test_repair import make_book, make_index
    book = make_book()
    doc = make_index(book, series={"id": "s", "book": "two"})
    early = "spoiler: name 'Mrs. Harker' is revealed before the book first uses it (first used at seq 8)"
    assert ("warning", early) in _names(doc, book, None)           # a returning name, maybe
    assert ("error", early) in _names(doc, book, [{"entities": []}])
    earlier = {"entities": [{"id": "mrs-harker", "type": "person", "names": [{"value": "mrs. harker", "from": "x"}]}]}
    assert not [m for _, m in _names(doc, book, [earlier]) if "Mrs. Harker" in m]
    other = {"entities": [{"id": "someone-else", "type": "person", "names": [{"value": "Mrs. Harker", "from": "x"}]}]}
    assert ("error", early) in _names(doc, book, [other])          # the same name on another entity is no exemption


def test_series_prior_needs_every_earlier_book(scarlet, four, series):
    assert validate.series_prior(series, [scarlet, four], 1) == [scarlet]
    assert validate.series_prior(series, [four], 0) is None
    assert validate.series_prior(series, [scarlet], 0) == []


def test_validate_cli_with_series_exempts_earlier_books_names(capsys):
    from lorekeeper import cli
    corpus_epub("pg2097/pg2097.epub")
    ex = "examples/sherlock-holmes"
    assert cli.main(["validate", f"{ex}/study-in-scarlet.json", f"{ex}/sign-of-four.json", "--series",
                     f"{ex}/series.json", "--epub", str(corpus_epub("pg2097/pg2097.epub"))]) == 0
    out = capsys.readouterr().out
    assert "'Watson' is revealed" not in out
    # alone, with no earlier book to exempt it, a returning name is only ever a warning, never an error
    assert cli.main(["validate", f"{ex}/sign-of-four.json", "--epub", str(corpus_epub("pg2097/pg2097.epub"))]) == 0


def test_an_early_name_is_a_finding_not_a_refusal_when_sharing():
    from lorekeeper import registry

    from .test_repair import make_book, make_index
    book = make_book()
    doc = make_index(book)
    bundle, rep = registry.make_bundle(doc, blocks=book.blocks, chapters=book.chapters, now="2026-11-29T00:00:00Z")
    assert bundle is not None
    assert rep["spoilerGate"]["early"] == 1
    assert any(i.level == "warning" and i.message.startswith("spoiler: name") for i in rep["issues"])
    assert {a["kind"] for a in bundle["attestations"]} == {"book-checks", "spoiler-gate"}
