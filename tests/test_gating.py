"""Spoiler properties asserted directly, independent of the generated conformance views."""

import json
from pathlib import Path

import pytest

from lorekeeper.gating import Position, view


def _ent(v, eid):
    return next((e for e in v["entities"] if e["id"] == eid), None)


def _facet_ids(v, eid):
    e = _ent(v, eid)
    return [f["id"] for f in e["facets"]] if e else []


def test_nothing_before_first_anchor(scarlet, series):
    v = view([scarlet], Position("study-in-scarlet", None), series)
    assert v["entities"] == [] and v["events"] == [] and v["recap"] is None


def test_entity_hidden_until_named(scarlet, series):
    v = view([scarlet], Position("study-in-scarlet", "ch1.para12"), series)
    assert _ent(v, "holmes") is None  # described by Stamford, not yet named
    v = view([scarlet], Position("study-in-scarlet", "ch1.para14"), series)
    assert _ent(v, "holmes")["name"] == "Sherlock Holmes"


def test_reveal_is_inclusive_of_the_anchor(scarlet, series):
    assert "sis.holmes.13" not in _facet_ids(view([scarlet], Position("study-in-scarlet", "ch2.para21"), series), "holmes")
    assert "sis.holmes.13" in _facet_ids(view([scarlet], Position("study-in-scarlet", "ch2.para24"), series), "holmes")


def test_replaced_facet_moves_to_history(scarlet, series):
    before = view([scarlet], Position("study-in-scarlet", "ch2.para24"), series)
    assert "sis.holmes.8" in _facet_ids(before, "holmes")
    after = view([scarlet], Position("study-in-scarlet", "ch2.para28"), series)
    holmes = _ent(after, "holmes")
    assert "sis.holmes.8" not in [f["id"] for f in holmes["facets"]]
    # the first profile, the replaced first arc, then the replaced fact, in reveal order
    assert [f["id"] for f in holmes["history"]] == ["sis.holmes.p1", "sis.holmes.a1", "sis.holmes.8"]


def test_display_name_follows_latest_primary(scarlet, series):
    v = view([scarlet], Position("study-in-scarlet", "ch1.para60"), series)
    assert _ent(v, "baker-street")["name"] == "Baker Street"
    v = view([scarlet], Position("study-in-scarlet", "ch2.para01"), series)
    e = _ent(v, "baker-street")
    assert e["name"] == "221B Baker Street" and e["aliases"] == ["Baker Street"]


def test_later_book_never_leaks(scarlet, four, series):
    v = view([scarlet, four], Position("study-in-scarlet", "ch2.para51"), series)
    assert all(f["book"] == "study-in-scarlet" for e in v["entities"] for f in e["facets"])
    assert _ent(v, "mary-morstan") is None


READ = {"study-in-scarlet"}  # the reader says they finished book 1


def test_earlier_book_merges_when_finished(scarlet, four, series):
    v = view([scarlet, four], Position("sign-of-four", "ch1.para01"), series, finished=READ)
    assert _ent(v, "watson")["name"] == "John H. Watson"
    assert "sis.holmes.17" in _facet_ids(v, "holmes")


def test_no_earlier_book_is_finished_by_default(scarlet, four, series):
    # Spoiler property (SPEC §7.1): with `finished` absent a reader of book 2 has read nothing earlier, so book 1's
    # entities, names, facets, profiles, arcs, relations, events and recaps stay hidden, and so do carried entries.
    for idx in ([scarlet, four], [four]):
        for anchor in ("ch1.para01", "ch1.para17", "ch2.para40"):
            v = view(idx, Position("sign-of-four", anchor), series)
            assert v == view(idx, Position("sign-of-four", anchor), series, finished=set())
            assert "study-in-scarlet" not in json.dumps(v)
            assert not any(i.startswith("sis.") for i in _ids_in(v))
    read = view([scarlet, four], Position("sign-of-four", "ch1.para17"), series, finished=READ)
    assert "study-in-scarlet" in json.dumps(read)  # the property is not vacuous


def _ids_in(v):
    """Every item id anywhere in a view."""
    out, todo = set(), [v]
    while todo:
        x = todo.pop()
        if isinstance(x, dict):
            if isinstance(x.get("id"), str):
                out.add(x["id"])
            todo.extend(x.values())
        elif isinstance(x, list):
            todo.extend(x)
    return out


def test_unfinished_earlier_book_is_hidden(scarlet, four, series):
    v = view([scarlet, four], Position("sign-of-four", "ch1.para17"), series, finished=set())
    assert all(f["book"] == "sign-of-four" for e in v["entities"] for f in e["facets"])
    assert _ent(v, "watson")["name"] == "Watson"


def test_cross_book_replacement(scarlet, four, series):
    v = view([scarlet, four], Position("sign-of-four", "ch1.para17"), series, finished=READ)
    assert "sis.rel.watson-holmes.2" in [r["id"] for r in v["relationHistory"]]
    assert "sof.rel.watson-holmes" in [r["id"] for r in v["relations"]]


def test_carried_used_only_without_origin_index(scarlet, four, series):
    alone = view([four], Position("sign-of-four", "ch1.para17"), series, finished=READ)
    seen = lambda v: [f["id"] for f in _ent(v, "holmes")["facets"] + _ent(v, "holmes")["history"]]  # noqa: E731
    assert "sof.carried.holmes.1" in seen(alone)    # a profile by now superseded by book 2's own
    both = view([scarlet, four], Position("sign-of-four", "ch1.para17"), series, finished=READ)
    assert "sof.carried.holmes.1" not in seen(both)


def test_relation_needs_both_endpoints(scarlet, series):
    v = view([scarlet], Position("study-in-scarlet", "ch1.para05"), series)
    ids = {e["id"] for e in v["entities"]}
    assert all(r["src"] in ids and r["dst"] in ids for r in v["relations"])


def test_coverage_exhausted(scarlet, series):
    assert not view([scarlet], Position("study-in-scarlet", "ch2.para50"), series)["coverage"]["exhausted"]
    assert view([scarlet], Position("study-in-scarlet", "ch2.para51"), series)["coverage"]["exhausted"]


def test_unknown_anchor_rejected(scarlet, series):
    with pytest.raises(ValueError):
        view([scarlet], Position("study-in-scarlet", "nope"), series)


def _profile(v, eid):
    p = _ent(v, eid)["profile"]
    return p and p["id"]


def test_profile_follows_position(scarlet, series):
    at = lambda a: view([scarlet], Position("study-in-scarlet", a), series)  # noqa: E731
    assert _profile(at("ch1.para14"), "holmes") is None          # named, not yet described
    assert _profile(at("ch1.para18"), "holmes") == "sis.holmes.p1"
    later = at("ch2.para28")
    assert _profile(later, "holmes") == "sis.holmes.p2"
    holmes = _ent(later, "holmes")
    assert "sis.holmes.p1" in [f["id"] for f in holmes["history"]]
    assert not any(f["id"].startswith("sis.holmes.p") for f in holmes["facets"])   # profiles never list as facts
    assert _profile(at("ch2.para24"), "holmes") == "sis.holmes.p1"   # the later profile can't leak early


def test_profile_inherited_from_earlier_book(scarlet, four, series):
    start = view([scarlet, four], Position("sign-of-four", "ch1.para05"), series, finished=READ)
    assert _ent(start, "holmes")["profile"]["book"] == "study-in-scarlet"
    assert _profile(start, "watson") == "sis.watson.p1"
    on = view([scarlet, four], Position("sign-of-four", "ch1.para12"), series, finished=READ)
    assert _profile(on, "holmes") == "sof.holmes.p1"              # book 2 overrides
    assert _profile(on, "watson") == "sis.watson.p1"              # still inherited
    # Not finished book 1: nothing of it is inherited.
    unread = view([scarlet, four], Position("sign-of-four", "ch1.para05"), series, finished=set())
    assert _profile(unread, "holmes") is None


def test_profile_inherited_from_carried_entry(four, series):
    alone = view([four], Position("sign-of-four", "ch1.para05"), series, finished=READ)
    assert _profile(alone, "holmes") == "sof.carried.holmes.1"
    assert _profile(view([four], Position("sign-of-four", "ch1.para12"), series, finished=READ), "holmes") == "sof.holmes.p1"


def test_the_view_carries_an_event_kind_only_when_the_index_has_one(scarlet, series):
    v = view([scarlet], Position("study-in-scarlet", "ch2.para51"), series)
    kinds = {ev["id"]: ev.get("kind") for ev in v["events"]}
    assert kinds["sis.ev.meeting"] == "turn" and kinds["sis.ev.sergeant"] == "minor"
    assert "kind" not in next(ev for ev in v["events"] if ev["id"] == "sis.ev.maiwand")


def test_an_event_setting_appears_only_with_its_event(scarlet, series):
    # Spoiler property: no setting text and no place link for an event past the position.
    early = view([scarlet], Position("study-in-scarlet", "ch1.para05"), series)
    assert [ev["id"] for ev in early["events"]] == ["sis.ev.maiwand", "sis.ev.criterion"]
    assert {ev["id"]: ev["setting"] for ev in early["events"]}["sis.ev.criterion"] == \
        {"text": "the Criterion Bar", "place": "criterion-bar"}
    blob = repr(early)
    for later in ("lofty chamber", "221B Baker Street", "breakfast table"):
        assert later not in blob
    late = view([scarlet], Position("study-in-scarlet", "ch2.para24"), series)
    by_id = {ev["id"]: ev for ev in late["events"]}
    assert by_id["sis.ev.article"]["setting"] == {"text": "the breakfast table"}   # no place: no link
    assert all(ev["setting"].get("place") in {e["id"] for e in late["entities"]}
               for ev in late["events"] if ev.get("setting", {}).get("place"))


def test_a_place_link_to_an_entity_not_in_the_view_is_dropped_but_the_text_stays(scarlet, series):
    import copy
    ix = copy.deepcopy(scarlet)
    ix["events"][1]["setting"] = {"text": "the Criterion Bar", "place": "not-in-the-view"}
    v = view([ix], Position("study-in-scarlet", "ch1.para05"), series)
    assert v["events"][1]["setting"] == {"text": "the Criterion Bar"}


def test_the_view_carries_book_kind_only_when_the_index_has_one(scarlet, series):
    pos = Position("study-in-scarlet", "ch2.para51")
    assert "bookKind" not in view([scarlet], pos, series)
    v = view([{**scarlet, "bookKind": "self-help"}], pos, series)
    assert v["bookKind"] == "self-help"


def test_the_view_takes_book_kind_from_the_current_book_only(scarlet, four, series):
    v = view([{**scarlet, "bookKind": "non-fiction"}, four], Position("sign-of-four", "ch1.para12"), series, finished=READ)
    assert "bookKind" not in v


def _with_settings(scarlet):
    import copy
    ix = copy.deepcopy(scarlet)
    for ev in ix["events"]:
        ev.pop("setting", None)  # independent of the example's own settings
    for ev in ix["events"]:
        if ev["id"] == "sis.ev.meeting":
            ev["setting"] = {"text": "a laboratory", "place": "baker-street"}
        if ev["id"] == "sis.ev.maiwand":
            ev["setting"] = {"text": "the battlefield", "place": "maiwand"}
    return ix


def test_the_view_copies_an_event_setting_and_links_only_visible_places(scarlet, series):
    ix = _with_settings(scarlet)
    # baker-street is introduced at ch1.para52, after the meeting event (ch1.para35)
    v = view([ix], Position("study-in-scarlet", "ch1.para35"), series)
    evs = {e["id"]: e for e in v["events"]}
    assert evs["sis.ev.maiwand"]["setting"] == {"text": "the battlefield", "place": "maiwand"}
    assert evs["sis.ev.meeting"]["setting"] == {"text": "a laboratory"}
    v = view([ix], Position("study-in-scarlet", "ch1.para52"), series)
    evs = {e["id"]: e for e in v["events"]}
    assert evs["sis.ev.meeting"]["setting"] == {"text": "a laboratory", "place": "baker-street"}
    assert "setting" not in next(e for e in v["events"] if e["id"] == "sis.ev.criterion")


def test_no_setting_or_place_link_for_a_future_event(scarlet, series):
    ix = _with_settings(scarlet)
    v = view([ix], Position("study-in-scarlet", "ch1.para05"), series)
    assert all(e["id"] != "sis.ev.meeting" for e in v["events"])
    assert "a laboratory" not in json.dumps(v)
    assert "baker-street" not in json.dumps(v)


# ---- book arcs (SPEC §4.2, §7.3 rule 5) ---------------------------------------------------------
def _arc_ids(v, eid):
    e = _ent(v, eid)
    return [(a["id"], a["book"]) for a in e["arcs"]] if e else []


def _all_ids(v, eid):
    e = _ent(v, eid)
    if not e:
        return set()
    return {f["id"] for k in ("facets", "history", "arcs") for f in e[k]} | ({e["profile"]["id"]} if e["profile"] else set())


def test_an_arc_past_the_position_is_invisible(scarlet, series):
    at = lambda a: view([scarlet], Position("study-in-scarlet", a), series)  # noqa: E731
    assert _arc_ids(at("ch1.para58"), "holmes") == []                      # met, but no arc yet
    assert "sis.holmes.a1" not in _all_ids(at("ch1.para58"), "holmes")
    between = at("ch2.para24")
    assert _arc_ids(between, "holmes") == [("sis.holmes.a1", "study-in-scarlet")]
    assert "sis.holmes.a2" not in _all_ids(between, "holmes")              # not in arcs, facets or history


def test_an_unfinished_earlier_books_arc_is_invisible(scarlet, four, series):
    unread = view([scarlet, four], Position("sign-of-four", "ch2.para40"), series, finished=set())
    assert _arc_ids(unread, "holmes") == [("sof.holmes.a1", "sign-of-four")]
    assert not any(i.startswith("sis.") for i in _all_ids(unread, "holmes"))
    before = view([scarlet, four], Position("sign-of-four", "ch2.para22"), series, finished=set())
    assert _arc_ids(before, "holmes") == []


def test_only_the_latest_visible_arc_of_a_book_is_current(scarlet, four, series):
    v = view([scarlet], Position("study-in-scarlet", "ch2.para28"), series)
    holmes = _ent(v, "holmes")
    assert _arc_ids(v, "holmes") == [("sis.holmes.a2", "study-in-scarlet")]
    assert "sis.holmes.a1" in [f["id"] for f in holmes["history"]]
    assert not any(f["id"].startswith("sis.holmes.a") for f in holmes["facets"])   # arcs never list as details
    # Across the series: one arc per book, in reading order, never inherited into the next book's slot.
    both = view([scarlet, four], Position("sign-of-four", "ch2.para24"), series, finished=READ)
    assert _arc_ids(both, "holmes") == [("sis.holmes.a2", "study-in-scarlet"), ("sof.holmes.a1", "sign-of-four")]
    early = view([scarlet, four], Position("sign-of-four", "ch1.para05"), series, finished=READ)
    assert _arc_ids(early, "holmes") == [("sis.holmes.a2", "study-in-scarlet")]


def test_every_view_entity_has_arcs(scarlet, series):
    v = view([scarlet], Position("study-in-scarlet", "ch2.para51"), series)
    assert all(isinstance(e["arcs"], list) for e in v["entities"])
    assert _ent(v, "watson")["arcs"] == []


def test_a_standalone_index_has_at_most_one_arc_with_no_book():
    from pathlib import Path
    ix = json.loads((Path(__file__).resolve().parents[1] / "conformance/fixtures/standalone-arcs.json").read_text())
    at = lambda a: view([ix], Position(None, a))  # noqa: E731
    assert _arc_ids(at("p1"), "ada") == []
    assert _arc_ids(at("p3"), "ada") == [("x.ada.a2", None)]
    assert "x.ada.a3" not in _all_ids(at("p3"), "ada")
    assert _arc_ids(at("p4"), "ada") == [("x.ada.a3", None)]


def test_the_latest_arc_of_a_book_wins_even_without_replaces(scarlet, series):
    # §7.3 rule 5 follows position, not the replaced set: drop `replaces` and the result is the same.
    holmes = next(e for e in scarlet["entities"] if e["id"] == "holmes")
    for f in holmes["facets"]:
        if f.get("kind") == "arc":
            f.pop("replaces", None)
    v = view([scarlet], Position("study-in-scarlet", "ch2.para28"), series)
    assert _arc_ids(v, "holmes") == [("sis.holmes.a2", "study-in-scarlet")]
    assert "sis.holmes.a1" in [f["id"] for f in _ent(v, "holmes")["history"]]
    assert not any(f["id"].startswith("sis.holmes.a") for f in _ent(v, "holmes")["facets"])


def _referenced(v):
    """Every entity id a view mentions outside its own entities list."""
    refs = {x for r in v["relations"] + v["relationHistory"] for x in (r["src"], r["dst"])}
    for ev in v["events"]:
        refs.update(ev["entities"])
        if ev.get("setting", {}).get("place"):
            refs.add(ev["setting"]["place"])
    return refs


def test_an_event_never_names_an_entity_of_an_unfinished_earlier_book(scarlet, four, series):
    """SPEC §7.3 rule 10: Stamford is only in book 1, and his id is his name."""
    import copy
    b2 = copy.deepcopy(four)
    next(e for e in b2["events"] if e["id"] == "sof.ev.cocaine")["entities"].append("stamford")
    pos = Position("sign-of-four", "ch1.para07")
    for indexes in ([scarlet, b2], [b2]):
        v = view(indexes, pos, series, finished=set())
        assert "stamford" not in json.dumps(v)
        assert next(e for e in v["events"] if e["id"] == "sof.ev.cocaine")["entities"] == ["watson", "holmes"]
    v = view([scarlet, b2], pos, series, finished={"study-in-scarlet"})
    assert _ent(v, "stamford") is not None
    assert "stamford" in next(e for e in v["events"] if e["id"] == "sof.ev.cocaine")["entities"]


def test_a_view_names_only_entities_it_shows(scarlet, four, series):
    """At every anchor of the series, finished or not, every id a view references is one of its entities."""
    for book, ix in (("study-in-scarlet", scarlet), ("sign-of-four", four)):
        for fin in (set(), {"study-in-scarlet"}):
            for a in [None, *(x["id"] for x in ix["anchors"])]:
                v = view([scarlet, four], Position(book, a), series, finished=fin)
                assert _referenced(v) <= {e["id"] for e in v["entities"]}, (book, a, fin)


def test_every_conformance_view_names_only_entities_it_shows():
    from lorekeeper import conformance
    root = Path(__file__).resolve().parents[1] / "conformance"
    for path in conformance.cases(root):
        v = json.loads(path.read_text())["expect"]
        assert _referenced(v) <= {e["id"] for e in v["entities"]}, path.name
