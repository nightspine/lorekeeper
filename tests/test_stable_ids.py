"""stableids.stabilize: a rebuild keeps the previous version's ids for the same things and never gives one to another."""

import copy
import json
from pathlib import Path

import pytest

from lorekeeper import stableids, validate
from lorekeeper.stableids import ID_FIELDS, NOT_RENAMED, stabilize

ROOT = Path(__file__).resolve().parent.parent
ANCHORS = [{"id": f"toc01.para{i:02d}", "fp": f"{i:016x}", "seq": i} for i in range(1, 60)]


def ent(eid, names, type="person", facets=(), at="toc01.para01"):
    return {"id": eid, "type": type, "from": at,
            "names": [{"value": n, "kind": "primary" if i == 0 else "alias", "from": at} for i, n in enumerate(names)],
            "facets": [{"id": fid, "from": at, "text": t, "basis": "stated", "evidence": [at], **extra}
                       for fid, t, extra in ((f + ({},))[:3] if len(f) == 2 else f for f in facets)]}


def ev(eid, at, summary, entities=(), **extra):
    return {"id": eid, "from": at, "summary": summary, "entities": list(entities), "evidence": [at], **extra}


def doc(entities=(), events=(), relations=(), recaps=(), **extra):
    return {"lorekeeper": "0.1", "kind": "index", "id": "book", "work": {"title": "Book", "authors": ["A"], "language": "en"},
            "editions": [{"textHash": "a" * 64, "fileHash": "b" * 64, "label": "x.epub", "builtFrom": True}],
            "coverage": {"complete": True, "through": "toc01.para59"}, "provenance": {"created": "2026-01-01T00:00:00Z"},
            "anchors": copy.deepcopy(ANCHORS), "entities": list(entities), "relations": list(relations),
            "events": list(events), "recaps": list(recaps), **extra}


def ids(d, kind):
    return [x["id"] for x in d[kind]]


def test_same_id_and_name_is_kept_even_when_the_type_changed():
    prev = doc([ent("bloofer-lady", ["bloofer lady"], "term")])
    new = doc([ent("bloofer-lady", ["Bloofer Lady"], "creature")])
    out, rep = stabilize(new, prev)
    assert ids(out, "entities") == ["bloofer-lady"] and rep["kept"]["entities"] == [1, 1]


def test_a_name_rule_match_takes_the_previous_id_everywhere_it_is_used():
    prev = doc([ent("van-helsing", ["Van Helsing", "the Professor"]), ent("lucy", ["Lucy"]), ent("whitby", ["Whitby"], "place")],
               relations=[{"id": "book.rel.1", "src": "van-helsing", "dst": "lucy", "label": "treats", "from": "toc01.para05",
                           "basis": "stated", "evidence": ["toc01.para05"]}])
    new = doc([ent("abraham-van-helsing", ["Abraham Van Helsing", "Van Helsing"],
                   facets=[("book.abraham-van-helsing.1", "A Dutch physician.")]),
               ent("lucy", ["Lucy"]), ent("whitby", ["Whitby"], "place")],
              events=[ev("book.ev.1", "toc01.para05", "Van Helsing examines Lucy.", ["abraham-van-helsing", "lucy"],
                         setting={"text": "Whitby", "place": "whitby"})],
              relations=[{"id": "book.rel.1", "src": "abraham-van-helsing", "dst": "lucy", "label": "treats", "from": "toc01.para05",
                          "basis": "stated", "evidence": ["toc01.para05"]}])
    out, rep = stabilize(new, prev)
    assert ids(out, "entities") == ["van-helsing", "lucy", "whitby"]
    assert out["events"][0]["entities"] == ["van-helsing", "lucy"] and out["events"][0]["setting"]["place"] == "whitby"
    assert (out["relations"][0]["src"], out["relations"][0]["dst"]) == ("van-helsing", "lucy")
    assert out["entities"][0]["facets"][0]["id"] == "book.van-helsing.1"
    assert rep["renamed"]["entities"] == {"abraham-van-helsing": "van-helsing"}


def test_a_new_entity_that_fits_two_previous_ones_matches_neither():
    prev = doc([ent("jonathan-harker", ["Jonathan Harker"]), ent("jonathan-trent", ["Jonathan Trent"])])
    new = doc([ent("jonathan", ["Jonathan"])])
    out, _ = stabilize(new, prev)
    assert ids(out, "entities") == ["jonathan"]


def test_two_new_entities_claiming_one_previous_one_match_nothing():
    prev = doc([ent("count-dracula", ["Count Dracula", "Dracula"])])
    new = doc([ent("the-count", ["Count Dracula"]), ent("dracula", ["Dracula"])])
    out, _ = stabilize(new, prev)
    # `dracula` is the same id with agreeing names: it keeps the id; `the-count` also fits but the id is taken
    assert ids(out, "entities")[1] == "dracula" or ids(out, "entities") == ["the-count", "dracula"]
    assert "count-dracula" not in ids(out, "entities")


def test_a_shared_descriptor_is_never_evidence():
    # a hidden identity: "the stranger" is one person here and another there
    prev = doc([ent("count", ["Count Orlok", "the stranger"])])
    new = doc([ent("mr-smith", ["Mr. Smith", "the stranger"])])
    out, rep = stabilize(new, prev)
    assert ids(out, "entities") == ["mr-smith"] and rep["kept"]["entities"][0] == 0


def test_a_family_surname_is_never_evidence():
    prev = doc([ent("jonathan-harker", ["Jonathan Harker"]), ent("mina-harker", ["Mina Harker"])])
    new = doc([ent("harker", ["Harker"])])
    out, _ = stabilize(new, prev)
    assert ids(out, "entities") == ["harker"]


def test_a_pair_ruled_not_the_same_never_matches():
    prev = doc([ent("van-helsing", ["Van Helsing"])])
    new = doc([ent("abraham-van-helsing", ["Abraham Van Helsing", "Van Helsing"])])
    assert ids(stabilize(new, prev)[0], "entities") == ["van-helsing"]
    out, _ = stabilize(new, prev, distinct=[frozenset(("abraham-van-helsing", "van-helsing"))])
    assert ids(out, "entities") == ["abraham-van-helsing"]


def test_a_place_does_not_match_a_longer_place_name():
    prev = doc([ent("hampstead-heath", ["Hampstead Heath"], "place")])
    new = doc([ent("hampstead", ["Hampstead"], "place")])
    assert ids(stabilize(new, prev)[0], "entities") == ["hampstead"]


def test_an_entity_of_an_earlier_book_is_never_renamed():
    earlier = doc([ent("van-helsing", ["Van Helsing"])], id="book-one")
    prev = doc([ent("professor-van-helsing", ["Professor Van Helsing", "Van Helsing"])])
    new = doc([ent("van-helsing", ["Van Helsing", "Professor Van Helsing"])])
    out, _ = stabilize(new, prev, prior=[earlier])
    assert ids(out, "entities") == ["van-helsing"]


def test_an_unmatched_entity_on_an_id_the_previous_version_used_gets_a_fresh_one():
    prev = doc([ent("bag", ["the bag"], "object"), ent("bag-2", ["the carpet bag"], "object")])
    new = doc([ent("bag", ["the leather satchel"], "object")])
    out, _ = stabilize(new, prev)
    assert ids(out, "entities") == ["bag-3"]


def test_the_previous_id_goes_to_the_match_and_the_squatter_is_renumbered():
    prev = doc([ent("van-helsing", ["Van Helsing"])])
    new = doc([ent("abraham-van-helsing", ["Abraham Van Helsing"]), ent("van-helsing", ["the Dutch doctor"])])
    out, _ = stabilize(new, prev)
    assert ids(out, "entities") == ["van-helsing", "van-helsing-2"]


def test_unmatched_events_get_numbers_above_the_previous_highest_and_a_matched_one_keeps_its_id():
    prev = doc([ent("harker", ["Jonathan Harker"])],
               events=[ev("book.ev.1", "toc01.para10", "Harker reaches the castle at dusk and is met by the Count.", ["harker"]),
                       ev("book.ev.7", "toc01.para30", "Harker finds the doors of the castle locked.", ["harker"])])
    new = doc([ent("harker", ["Jonathan Harker"])],
              events=[ev("book.ev.1", "toc01.para40", "A storm breaks over the village far away.", ["harker"]),
                      ev("book.ev.2", "toc01.para10", "Harker reaches the castle at dusk, where the Count meets him.", ["harker"])])
    out, rep = stabilize(new, prev)
    got = {e["summary"][:7]: e["id"] for e in out["events"]}
    assert got["Harker "] == "book.ev.1" and got["A storm"] == "book.ev.8"
    assert rep["kept"]["events"] == [1, 2]


def test_two_different_events_at_one_anchor_do_not_match():
    prev = doc([], events=[ev("book.ev.1", "toc01.para10", "The coach leaves Bistritz for the Borgo Pass.", [])])
    new = doc([], events=[ev("book.ev.1", "toc01.para10", "The landlady presses a crucifix upon Harker.", [])])
    out, rep = stabilize(new, prev)
    assert ids(out, "events") == ["book.ev.2"] and rep["kept"]["events"] == [0, 1]


def test_two_alike_events_in_one_chapter_are_ambiguous_and_match_nothing():
    twin = "Van Helsing examines Lucy and finds no cause of her weakness."
    prev = doc([], events=[ev("book.ev.1", "toc01.para10", twin, []), ev("book.ev.2", "toc01.para11", twin, [])])
    new = doc([], events=[ev("book.ev.1", "toc01.para10", twin, [])])
    assert stabilize(new, prev)[1]["kept"]["events"] == [0, 1]


def test_facets_follow_their_entity_and_unmatched_ones_count_up_from_the_previous_highest():
    prev = doc([ent("van-helsing", ["Van Helsing"], facets=[("book.van-helsing.1", "A Dutch physician and scholar of old lore."),
                                                           ("book.van-helsing.4", "Carries a black bag of instruments.")])])
    new = doc([ent("abraham-van-helsing", ["Abraham Van Helsing"],
                   facets=[("book.abraham-van-helsing.1", "A Dutch physician and a scholar of old lore."),
                           ("book.abraham-van-helsing.2", "Kneels to pray before the coffin.")])])
    out, _ = stabilize(new, prev)
    assert [f["id"] for f in out["entities"][0]["facets"]] == ["book.van-helsing.1", "book.van-helsing.5"]


def test_facet_replaces_follow_the_rename():
    prev = doc([ent("lucy", ["Lucy"], facets=[("book.lucy.1", "A cheerful young woman.")])])
    new = doc([ent("lucy", ["Lucy"], facets=[("book.lucy.9", "A cheerful young woman."),
                                             ("book.lucy.10", "Pale and weak from illness.", {"replaces": ["book.lucy.9"]})])])
    out, _ = stabilize(new, prev)
    f = out["entities"][0]["facets"]
    assert [x["id"] for x in f] == ["book.lucy.1", "book.lucy.10"] and f[1]["replaces"] == ["book.lucy.1"]


def test_relations_and_recaps_keep_the_previous_id_when_one_to_one():
    rel = lambda i, label: {"id": i, "src": "a", "dst": "b", "label": label, "from": "toc01.para05", "basis": "stated", "evidence": ["toc01.para05"]}  # noqa: E731
    rc = lambda i, t: {"id": i, "from": "toc01.para09", "text": "Harker travels to the castle in the Carpathians and meets the Count.", "evidence": ["toc01.para09"], "scope": "chapter", "title": t}  # noqa: E731
    es = [ent("a", ["Aaron Vale"]), ent("b", ["Bella Crane"])]
    prev = doc(es, relations=[rel("book.rel.3", "ally of")], recaps=[rc("book.chapter.5", "Chapter One")])
    new = doc(copy.deepcopy(es), relations=[rel("book.rel.1", "ally of")], recaps=[rc("book.chapter.1", "Chapter One"), rc("book.chapter.2", "Chapter Two")])
    out, _ = stabilize(new, prev)
    assert ids(out, "relations") == ["book.rel.3"] and ids(out, "recaps") == ["book.chapter.5", "book.chapter.6"]


def test_no_id_the_previous_version_used_goes_to_something_it_was_not_matched_to():
    prev = doc([ent("a", ["Aaron Vale"]), ent("b", ["Bella Crane"])],
               events=[ev(f"book.ev.{i}", f"toc01.para{i:02d}", f"Unique happening number {i} with words {i}x {i}y {i}z", []) for i in range(1, 6)])
    new = doc([ent("b", ["Dorothy Gale"]), ent("c", ["Carl Dunn"])],
              events=[ev(f"book.ev.{i}", f"toc01.para{i + 20:02d}", f"Another occurrence {i} different{i} thing{i}", []) for i in range(1, 6)])
    out, rep = stabilize(new, prev)
    assert not set(ids(out, "entities")) & set(ids(prev, "entities")) - set(rep["matched"]["entities"])
    assert not set(ids(out, "events")) & set(ids(prev, "events"))


def strip_ids(d):
    """Everything but the ids: names, texts, anchors, every `from`, evidence."""
    d = copy.deepcopy(d)
    for e in d["entities"]:
        del e["id"]
        for f in e["facets"]:
            del f["id"]
            f.pop("replaces", None)
    for k in ("relations", "events", "recaps"):
        for x in d[k]:
            del x["id"]
            x.pop("replaces", None)
            x.pop("entities", None), x.pop("src", None), x.pop("dst", None)
            if "setting" in x:
                x["setting"].pop("place", None)
    return d


def scenario():
    prev = doc([ent("van-helsing", ["Van Helsing"], facets=[("book.van-helsing.1", "A Dutch physician.")]), ent("lucy", ["Lucy"])],
               events=[ev("book.ev.1", "toc01.para05", "Van Helsing examines Lucy and finds no cause.", ["van-helsing", "lucy"])],
               recaps=[{"id": "book.chapter.1", "from": "toc01.para09", "text": "Harker travels to the castle in the Carpathians and meets the Count.", "evidence": ["toc01.para09"], "scope": "chapter", "title": "One"}])
    new = doc([ent("abraham-van-helsing", ["Abraham Van Helsing"], facets=[("book.abraham-van-helsing.1", "A Dutch physician.")]), ent("lucy", ["Lucy"])],
              events=[ev("book.ev.4", "toc01.para05", "Van Helsing examines Lucy and finds no cause of it.", ["abraham-van-helsing", "lucy"])],
              recaps=[{"id": "book.chapter.9", "from": "toc01.para09", "text": "Harker travels to the castle in the Carpathians and meets the Count.", "evidence": ["toc01.para09"], "scope": "chapter", "title": "One"}])
    return new, prev


def test_nothing_but_ids_changes_and_a_second_pass_changes_nothing():
    new, prev = scenario()
    out, _ = stabilize(new, prev)
    assert strip_ids(out) == strip_ids(new) and out["anchors"] == new["anchors"]
    again, _ = stabilize(out, prev)
    assert again == out


def test_without_a_previous_version_nothing_changes():
    new, _ = scenario()
    assert stabilize(new, None)[0] == new


def test_the_input_document_is_not_changed():
    new, prev = scenario()
    before = copy.deepcopy(new)
    stabilize(new, prev)
    assert new == before


def schema_id_paths(schema):
    """Every path in the index schema whose value is an id (a `slug`), as `section.field[]` strings."""
    out = set()

    def deref(node):
        while "$ref" in node:
            node = schema
            for part in node_ref[0].lstrip("#/").split("/"):
                node = node[part]
        return node

    def walk(node, path):
        if "$ref" in node:
            target = node["$ref"]
            if target == "#/$defs/slug":
                out.add(path)
                return
            if target.startswith("#/$defs/"):
                node = {**schema["$defs"][target.split("/")[-1]], **{k: v for k, v in node.items() if k != "$ref"}}
        if node.get("type") == "array" and "items" in node:
            walk(node["items"], path + "[]")
        for name, sub in (node.get("properties") or {}).items():
            walk(sub, f"{path}.{name}" if path else name)

    walk({"type": "object", "properties": schema["properties"]}, "")
    return out


def test_stabilize_handles_every_field_of_the_schema_that_holds_an_id():
    schema = json.loads((ROOT / "schema" / "index.schema.json").read_text())
    found = schema_id_paths(schema)
    assert found, "the schema walk found nothing"
    unhandled = found - ID_FIELDS - NOT_RENAMED
    assert not unhandled, f"fields holding ids that stabilize neither renames nor lists as untouched: {sorted(unhandled)}"
    assert ID_FIELDS <= found


def test_every_renamed_field_is_actually_rewritten():
    """Fill every ID_FIELDS path with a marked id and check each one comes back changed."""
    prev = doc([ent("pv", ["Aaron Vale"], facets=[("book.pv.1", "Old facet text here")]), ent("pl", ["Old Place"], "place")],
               events=[ev("book.ev.1", "toc01.para05", "Old event text about things", ["pv"])],
               relations=[{"id": "book.rel.1", "src": "pv", "dst": "pl", "label": "at", "from": "toc01.para05", "basis": "stated", "evidence": ["toc01.para05"]}],
               recaps=[{"id": "book.chapter.1", "from": "toc01.para09", "text": "Harker travels to the castle in the Carpathians and meets the Count.", "evidence": ["toc01.para09"], "scope": "chapter", "title": "One"}])
    new = doc([ent("nv", ["Aaron Vale"], facets=[("book.nv.1", "Old facet text here"),
                                                 ("book.nv.2", "Newer facet", {"replaces": ["book.nv.1"]})]),
               ent("npl", ["Old Place"], "place")],
              events=[ev("book.ev.9", "toc01.para05", "Old event text about things", ["nv"], setting={"text": "Old Place", "place": "npl"})],
              relations=[{"id": "book.rel.9", "src": "nv", "dst": "npl", "label": "at", "from": "toc01.para05", "basis": "stated", "evidence": ["toc01.para05"]},
                         {"id": "book.rel.10", "src": "nv", "dst": "npl", "label": "left", "from": "toc01.para06", "basis": "stated",
                          "evidence": ["toc01.para06"], "replaces": ["book.rel.9"]}],
              recaps=[{"id": "book.chapter.9", "from": "toc01.para09", "text": "Harker travels to the castle in the Carpathians and meets the Count.", "evidence": ["toc01.para09"], "scope": "chapter", "title": "One"}])
    out, _ = stabilize(new, prev)
    assert ids(out, "entities") == ["pv", "pl"] and out["events"][0]["id"] == "book.ev.1"
    assert out["events"][0]["entities"] == ["pv"] and out["events"][0]["setting"]["place"] == "pl"
    assert [r["src"] for r in out["relations"]] == ["pv", "pv"] and out["relations"][0]["id"] == "book.rel.1"
    assert out["relations"][1]["replaces"] == ["book.rel.1"] and out["recaps"][0]["id"] == "book.chapter.1"
    assert out["entities"][0]["facets"][1]["replaces"] == ["book.pv.1"]


def test_a_different_edition_is_not_stabilized_against():
    new, prev = scenario()
    prev["editions"][0]["textHash"] = "c" * 64
    assert not stableids.same_edition(new, prev) and stableids.same_edition(new, new)


EXAMPLE = ROOT / "examples" / "dracula" / "dracula.json"
EPUB = ROOT / "corpus" / "pg345" / "pg345.epub"


def renamed_copy(d):
    """The example as an earlier build might have written it: other slugs, other counters."""
    s = json.dumps(d)
    for a, b in (("abraham-van-helsing", "van-helsing"), ("jonathan-harker", "harker-jonathan"), ("count-dracula", "the-count")):
        s = s.replace(a, b)
    d = json.loads(s)
    for i, e in enumerate(d["events"]):
        e["id"] = f"{d['id']}.ev.{1000 + i}"
    return d


@pytest.mark.skipif(not EXAMPLE.exists(), reason="no example index")
def test_a_stabilized_real_index_keeps_the_previous_ids_and_still_validates():
    new = json.loads(EXAMPLE.read_text())
    prev = renamed_copy(new)
    out, rep = stabilize(new, prev)
    assert strip_ids(out) == strip_ids(new)
    assert rep["kept"]["entities"][0] == rep["kept"]["entities"][1] == len(new["entities"])
    assert ids(out, "events") == ids(prev, "events") and ids(out, "entities") == ids(prev, "entities")
    assert [str(e) for e in validate.check_index(out) if e.level == "error"] == []
    if EPUB.exists():
        from lorekeeper import epub
        book = epub.read(EPUB)
        assert [str(e) for e in validate.check_against_book(out, book.blocks, chapters=book.chapters) if e.level == "error"] == []


def test_generate_keeps_the_previous_versions_ids_and_logs_it(tmp_path):
    import re

    from lorekeeper import epub, generate

    from .test_generate import FakeLLM, make_epub
    path = make_epub(tmp_path / "lighthouse.epub")
    first = tmp_path / "first.lore.json"
    generate.run(epub.read(path), FakeLLM(), generate.Options(), path, first, log=lambda m: None)
    # an earlier version with other ids for the same things
    text = first.read_text().replace("ezra-pike", "pike-the-keeper")
    text = re.sub(r'\.ev\.(\d+)"', lambda m: f'.ev.{int(m.group(1)) + 40}"', text)
    prev = json.loads(text)
    logs = []
    second = tmp_path / "second.lore.json"
    generate.run(epub.read(path), FakeLLM(), generate.Options(previous=prev), path, second, log=logs.append)
    doc = json.loads(second.read_text())
    assert "pike-the-keeper" in ids(doc, "entities") and "ezra-pike" not in ids(doc, "entities")
    assert ids(doc, "events") == ids(prev, "events")
    assert any(line.startswith("kept ids: ") and "events" in line for line in logs)
    assert [str(e) for e in validate.check_index(doc) if e.level == "error"] == []
    # without it the run is what it always was
    plain = tmp_path / "plain.lore.json"
    generate.run(epub.read(path), FakeLLM(), generate.Options(), path, plain, log=lambda m: None)
    assert "ezra-pike" in ids(json.loads(plain.read_text()), "entities")
    # a different edition is left alone
    other = json.loads(text)
    other["editions"][0]["textHash"] = "0" * 64
    logs.clear()
    generate.run(epub.read(path), FakeLLM(), generate.Options(previous=other), path, tmp_path / "third.lore.json", log=logs.append)
    assert any("another edition" in line for line in logs)


def test_a_titled_wife_never_takes_the_husbands_id():
    prev = doc([ent("abraham-van-helsing", ["Abraham Van Helsing"])])
    wife_only = doc([ent("mrs-van-helsing", ["Mrs. Van Helsing"]), ent("the-professor", ["the Professor"])])
    out, rep = stabilize(wife_only, prev)
    assert "abraham-van-helsing" not in ids(out, "entities") and rep["kept"]["entities"][0] == 0


def test_husband_and_wife_both_present_each_keep_their_own_id():
    prev = doc([ent("van-helsing", ["Abraham Van Helsing", "Van Helsing"]), ent("mrs-van-helsing", ["Mrs. Van Helsing"])])
    new = doc([ent("abraham-van-helsing", ["Abraham Van Helsing", "Van Helsing"]), ent("madam-helsing", ["Mrs. Van Helsing"])])
    out, _ = stabilize(new, prev)
    assert ids(out, "entities") == ["van-helsing", "mrs-van-helsing"]


def test_a_tail_form_is_evidence_only_when_nobody_else_carries_the_surname():
    prev = doc([ent("abraham-van-helsing", ["Abraham Van Helsing"])])
    alone = doc([ent("van-helsing", ["Van Helsing"])])
    assert ids(stabilize(alone, prev)[0], "entities") == ["abraham-van-helsing"]
    crowded = doc([ent("van-helsing", ["Van Helsing"]), ent("lena-van-helsing", ["Lena Van Helsing"])])
    assert "abraham-van-helsing" not in ids(stabilize(crowded, prev)[0], "entities")
    elsewhere = doc([ent("van-helsing", ["Van Helsing"])])
    prev2 = doc([ent("abraham-van-helsing", ["Abraham Van Helsing"]), ent("lena-van-helsing", ["Lena Van Helsing"])])
    assert "abraham-van-helsing" not in ids(stabilize(elsewhere, prev2)[0], "entities")


def test_a_chapter_part_that_says_something_else_gets_a_fresh_id():
    rc = lambda i, t: {"id": i, "from": "toc01.para09", "text": t, "evidence": ["toc01.para09"], "scope": "chapter", "title": "One"}  # noqa: E731
    prev = doc([], recaps=[rc("book.chapter.1", "Harker travels east by train and reaches Bistritz.")])
    same = doc([], recaps=[rc("book.chapter.4", "Harker travels east by train and arrives at Bistritz.")])
    other = doc([], recaps=[rc("book.chapter.4", "Lucy sleepwalks to the churchyard above Whitby harbour.")])
    assert ids(stabilize(same, prev)[0], "recaps") == ["book.chapter.1"]
    assert ids(stabilize(other, prev)[0], "recaps") == ["book.chapter.4"] or ids(stabilize(other, prev)[0], "recaps") == ["book.chapter.5"]
    assert "book.chapter.1" not in ids(stabilize(other, prev)[0], "recaps")


def test_a_single_tie_of_a_kind_is_the_same_only_when_worded_alike():
    es = [ent("a", ["Aaron Vale"]), ent("b", ["Bella Crane"])]
    rel = lambda i, label: {"id": i, "src": "a", "dst": "b", "label": label, "kind": "romance", "from": "toc01.para05", "basis": "stated", "evidence": ["toc01.para05"]}  # noqa: E731
    prev = doc(es, relations=[rel("book.rel.1", "fiancée of")])
    assert ids(stabilize(doc(copy.deepcopy(es), relations=[rel("book.rel.5", "wife of")]), prev)[0], "relations") == ["book.rel.5"]
    assert ids(stabilize(doc(copy.deepcopy(es), relations=[rel("book.rel.5", "Fiancée of")]), prev)[0], "relations") == ["book.rel.1"]


def test_portraits_and_arcs_written_after_the_build_follow_the_previous_ids():
    e = lambda facets: ent("lucy", ["Lucy"], facets=facets)  # noqa: E731
    p = lambda i, t, **x: (i, t, x)  # noqa: E731
    prev = doc([e([p("book.lucy.1", "A cheerful young woman."),
                   p("book.lucy.portrait-1", "Lucy is a cheerful young woman with fair hair.", kind="profile"),
                   p("book.lucy.portrait-2", "Lucy is pale and weak, with two small wounds on her throat.", kind="profile"),
                   p("book.lucy.arc-1", "Lucy falls ill and is attacked at night in Whitby.", kind="arc")])])
    new = doc([e([p("book.lucy.1", "A cheerful young woman."),
                  p("book.lucy.portrait-1", "Lucy is pale and weak, with two small wounds on her throat.", kind="profile"),
                  p("book.lucy.portrait-2", "Lucy rises as an Un-Dead woman with sharp teeth and a cruel smile.", kind="profile"),
                  p("book.lucy.arc-1", "Lucy falls ill and is attacked at night in Whitby by the Count.", kind="arc")])])
    out, _ = stabilize(new, prev, scope="portraits")
    got = {f["text"][:12]: f["id"] for f in out["entities"][0]["facets"]}
    assert got["Lucy is pale"] == "book.lucy.portrait-2" and got["Lucy rises a"] == "book.lucy.portrait-3"
    assert got["A cheerful y"] == "book.lucy.1"
    assert got["Lucy falls i"] == "book.lucy.arc-1"       # arcs untouched by the portraits pass
    out2, _ = stabilize(new, prev, scope="arcs")
    assert [f["id"] for f in out2["entities"][0]["facets"] if f.get("kind") == "arc"] == ["book.lucy.arc-1"]
    assert [f["id"] for f in out2["entities"][0]["facets"] if ".portrait-" in f["id"]] == ["book.lucy.portrait-1", "book.lucy.portrait-2"]
    # a changed arc that no longer reads alike gets a number above the previous highest
    new["entities"][0]["facets"][-1]["text"] = "Lucy dies and is buried in the tomb at Kingstead."
    out3, _ = stabilize(new, prev, scope="arcs")
    assert out3["entities"][0]["facets"][-1]["id"] == "book.lucy.arc-2"
    again, _ = stabilize(out, prev, scope="portraits")
    assert again == out


# Three pairs from the QA Dracula versions that are different moments, as the reviewer judged them.
DIFFERENT_MOMENTS = [
    ("A workman opens the Piccadilly house door with keys, and the group enters after him.",
     "The workman's basket of tools used to open the Piccadilly house door.", []),   # no entity in common: 0.45 words, score 0.42
    ("Mina and Van Helsing set out overland from Veresti toward the Borgo Pass, with a carriage, horses and provisions.",
     "Mina and Van Helsing reach Veresti at noon and Van Helsing buys a carriage and horses for the road.", ["mina", "van-helsing"]),
    ("Mr. Swales is found dead on the seat, and the dog is kicked and dragged onto the tombstone.",
     "The sea-captain's funeral takes place, and Mr. Swales is found dead on the seat, his neck broken.", ["swales"]),
]


@pytest.mark.parametrize("new_text,old_text,who", DIFFERENT_MOMENTS)
def test_different_moments_close_together_do_not_match(monkeypatch, new_text, old_text, who):
    prev = doc([], events=[ev("book.ev.1", "toc01.para10", old_text, who)])
    new = doc([], events=[ev("book.ev.1", "toc01.para10", new_text, who)])
    assert stabilize(new, prev)[1]["kept"]["events"] == [0, 1]
    monkeypatch.setattr(stableids, "EVENT_FLOOR", 0.3)        # the constants of round 1: all three used to match
    monkeypatch.setattr(stableids, "EVENT_SCORE", 0.4)
    assert stabilize(new, prev)[1]["kept"]["events"] == [1, 1]
