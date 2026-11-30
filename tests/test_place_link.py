"""Linking an event's setting to a place entity: ranked, deterministic, never past the event."""
from lorekeeper.generate import match_place, relink



PLACES = [(i[0], list(i[1:])) for i in [("castle", "Castle Dracula"), ("krone", "Golden Krone"), ("demeter", "the Demeter"),
           ("hall", "Hall of Mirrors"), ("mars", "Mars"), ("whitby", "Whitby", "Whitby Abbey Town")]]


def test_exact_and_article_and_plural_and_alias():
    assert match_place("the Demeter", PLACES) == "demeter"
    assert match_place("Whitby Abbey Town", PLACES) == "whitby"           # an alias
    assert match_place("the Castles", [("c", ["Castle"])]) == "c"          # plural


def test_containment_both_ways_and_x_of_y():
    assert match_place("the Golden Krone Hotel", PLACES) == "krone"
    assert match_place("the great hall of Castle Dracula", PLACES) == "castle"
    assert match_place("the Demeter's deck", PLACES) == "demeter"
    assert match_place("Hall of Mirrors", PLACES) == "hall"
    assert match_place("Mirrors", PLACES) is None                           # one word inside a longer name: no
    assert match_place("the hall", PLACES) is None


def test_a_one_word_place_in_a_longer_setting_needs_a_capital():
    assert match_place("the mines of Mars", PLACES) == "mars"
    assert match_place("the mars rover", PLACES) is None


def test_a_tie_links_nothing_and_the_longest_wins():
    two = [("a", ["Old Tower"]), ("b", ["Old Tower"])]
    assert match_place("the Old Tower", two) is None
    nested = [("t", ["Phobos Tower"]), ("p", ["Phobos"])]
    assert match_place("the glen below Phobos", nested) == "p"
    assert match_place("the Phobos Tower gate", nested) == "t"
    both = [("a", ["Stone Hall"]), ("b", ["Stone Gate"])]
    assert match_place("the Stone Hall and the Stone Gate", both) is None


def _index(setting, place_from="a2", name_from="a2", ev_from="a2"):
    return {"anchors": [{"id": f"a{i}"} for i in range(5)],
            "entities": [{"id": "castle", "type": "place", "from": place_from,
                          "names": [{"value": "Castle Dracula", "kind": "primary", "from": name_from}]},
                         {"id": "bob", "type": "person", "from": "a0", "names": [{"value": "Castle Dracula", "from": "a0"}]}],
            "events": [{"id": "e1", "from": ev_from, "setting": {"text": setting}}, {"id": "e2", "from": "a1"}]}


def test_relink_writes_the_place_and_counts():
    ix = _index("the great hall of Castle Dracula")
    c = relink(ix)
    assert ix["events"][0]["setting"] == {"text": "the great hall of Castle Dracula", "place": "castle"}
    assert c["settings"] == 1 and c["linked"] == 1 and c["new"] == 1 and c["linked before"] == 0


def test_a_place_revealed_after_the_event_never_links():
    ix = _index("Castle Dracula", place_from="a4", ev_from="a2")
    assert relink(ix)["linked"] == 0 and "place" not in ix["events"][0]["setting"]
    ix = _index("Castle Dracula", place_from="a1", name_from="a4", ev_from="a2")   # the name came later
    assert relink(ix)["linked"] == 0


def test_a_link_that_no_longer_holds_goes_and_never_a_person():
    ix = _index("Castle Dracula", place_from="a4", ev_from="a2")
    ix["events"][0]["setting"]["place"] = "castle"
    assert relink(ix)["removed"] == 1 and "place" not in ix["events"][0]["setting"]


def test_the_tail_of_a_longer_name_or_after_a_capitalised_word_does_not_link():
    places = [("ceres", ["Ceres"])]
    assert match_place("the Ceres gate", places) == "ceres"
    assert match_place("beneath the wall of House Ceres", places) is None          # a capitalised word before it
    assert match_place("the Ceres gate", places, others=["House Ceres"]) == "ceres"  # not part of that name here
    assert match_place("the gate of House Ceres", places, others=["House Ceres"]) is None
    assert match_place("the road to Mount Olympus", [("o", ["Olympus"])], others=["Mount Olympus Guard"]) is None


def test_relink_does_not_link_a_group_name():
    ix = _index("House Castle Dracula")
    ix["entities"].append({"id": "house", "type": "group", "from": "a0",
                           "names": [{"value": "House Castle Dracula", "from": "a0"}]})
    assert relink(ix)["linked"] == 0
