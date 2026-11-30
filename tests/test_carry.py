"""carry.carry_places: an event with no setting of its own takes the place an earlier event of the same scene linked, and
reads nothing past that event. The separators the text model drops are found from the raw XHTML."""
import copy
import zipfile
from collections import Counter

from lorekeeper import art, carry, epub, text

from .test_art import Mem, Text, Image, ent, writer_calls, tag


def blocks_of(*paras):
    return [epub.Block(seq=i, spine=0, words=text.words(p), raw=p) for i, p in enumerate(paras)]


LONG = "The party went on along the road in the grey cold light of the early morning, saying very little."
PARAS = [LONG] * 20
# 0-5 chapter one (a heading block at 3), 6-12 chapter two, 13-19 chapter three
PARAS[3] = "The Cellar"
STARTS = [0, 6, 13]


def index(events):
    anchors = [{"id": f"a{i}", "seq": i, "fp": "x"} for i in range(20)]
    place = lambda eid, name, frm="a0": {**ent(eid, name, "place", frm), "names": [{"value": name, "kind": "primary", "from": frm}]}
    ents = [place("hall", "the Great Hall"), place("cellar", "the Wine Cellar"), place("garden", "the Rose Garden", "a9"),
            ent("ann", "Ann", frm="a0")]
    return {"anchors": anchors, "entities": ents, "events": events}


def ev(i, at, summary="They talk it over for a while.", place=None, setting=None):
    e = {"id": f"e{i}", "from": f"a{at}", "summary": summary, "entities": ["ann"], "evidence": [f"a{at}"]}
    if setting or place:
        e["setting"] = {"text": setting or "somewhere", **({"place": place} if place else {})}
    return e


def run(events, breaks=frozenset(), paras=PARAS, starts=STARTS, stats=None):
    d = index(events)
    return carry.carry_places(d, {a["id"]: a["seq"] for a in d["anchors"]}, blocks_of(*paras), starts, breaks, stats)


def test_a_later_event_with_no_setting_takes_the_place_and_a_chain_carries():
    got = run([ev(1, 0, place="hall", setting="the hall"), ev(2, 1), ev(3, 2)])
    assert got == {"e2": "hall", "e3": "hall"}
    assert run([ev(1, 0), ev(2, 1)]) == {}              # nothing linked, nothing carried


def test_each_condition_stops_a_carry():
    st = Counter()
    base = ev(1, 4, place="hall", setting="the hall")
    assert run([base, ev(2, 5, setting="a corridor")], stats=st) == {} and st["own setting"] == 1    # a setting of its own, unlinked
    assert run([base, ev(2, 7)], stats=st) == {} and st["chapter"] == 1                               # next chapter
    assert run([ev(1, 7, place="hall", setting="the hall"), ev(2, 8, "They sit in the Wine Cellar and wait.")], stats=st) == {}
    assert st["named another place"] == 1
    assert run([ev(1, 7, place="hall", setting="the hall"), ev(2, 8, "They leave the Great Hall at last.")]) == {"e2": "hall"}  # names P: carries
    assert run([ev(1, 7, place="hall", setting="the hall"), ev(2, 8, "Ann says nothing at all.")]) == {"e2": "hall"}
    assert run([ev(1, 4, place="hall", setting="the hall"), ev(2, 5)], stats=st) == {"e2": "hall"} and st["break"] == 0
    # block 3 is a heading ("The Cellar"): an event before it and one after it are in two scenes
    assert run([ev(1, 2, place="hall", setting="the hall"), ev(2, 4)], stats=st) == {} and st["break"] == 1


def test_a_chain_stops_where_a_link_fails_and_an_unlinked_setting_holds_nothing_back_to_it():
    events = [ev(1, 7, place="hall", setting="the hall"), ev(2, 8), ev(3, 9, setting="the road"), ev(4, 10)]
    # e3 has its own unlinked setting: e4 does not reach back past it to the hall
    assert run(events) == {"e2": "hall"}
    # a break in the middle of a chain: events after it carry nothing from before it
    events = [ev(1, 7, place="hall", setting="the hall"), ev(2, 8), ev(3, 11), ev(4, 12)]
    assert run(events, breaks={9}) == {"e2": "hall"}


def test_a_separator_the_blocks_do_not_show_is_a_break_between_the_two_blocks_it_stands_between():
    events = [ev(1, 7, place="hall", setting="the hall"), ev(2, 9), ev(3, 10)]
    assert run(events, breaks={8}) == {}                 # between 8 and 9: e2 is across it
    assert run(events, breaks={9}) == {"e2": "hall"}     # between 9 and 10: e3 is across it, e2 is not
    assert run(events, breaks={6}) == {"e2": "hall", "e3": "hall"}   # before D: not between


def test_a_place_not_revealed_by_the_events_own_point_is_not_a_competitor():
    # the Rose Garden is first named at a9: the summary at a8 names it, but no such place is known yet
    assert run([ev(1, 7, place="hall", setting="the hall"), ev(2, 8, "They walk in the Rose Garden.")]) == {"e2": "hall"}
    assert run([ev(1, 7, place="hall", setting="the hall"), ev(2, 10, "They walk in the Rose Garden.")]) == {}


def test_events_in_reading_order_not_index_order_and_same_anchor():
    events = [ev(2, 9), ev(1, 7, place="hall", setting="the hall")]
    assert run(events) == {"e2": "hall"}
    assert run([ev(1, 7, place="hall", setting="the hall"), ev(2, 7)]) == {"e2": "hall"}


def fixture_events():
    return [ev(1, 0, place="hall", setting="the hall"), ev(2, 1), ev(3, 2, "Ann goes down to the Wine Cellar alone."),
            ev(4, 4), ev(5, 5, place="cellar", setting="the cellar"), ev(6, 6), ev(7, 7, place="hall", setting="the hall"),
            ev(8, 8), ev(9, 10), ev(10, 11, "They stroll the Rose Garden together."), ev(11, 12, setting="the lane"), ev(12, 13),
            ev(13, 14, place="garden", setting="the garden"), ev(14, 16), ev(15, 18, "Ann goes back to the Great Hall."), ev(16, 19)]


def test_nothing_later_changes_a_result_the_prefix_property():
    events = fixture_events()
    breaks = {15}
    d = index(events)
    seqs = {a["id"]: a["seq"] for a in d["anchors"]}
    full = carry.carry_places(d, seqs, blocks_of(*PARAS), STARTS, breaks)
    assert set(full) == {"e2", "e8", "e9"}   # e14 is across the separator at 15
    order = sorted(range(len(events)), key=lambda k: (seqs[events[k]["from"]], k))
    for n, k in enumerate(order):
        e = events[k]
        at = int(e["from"][1:])
        cut = copy.deepcopy(d)
        keep = {events[j]["id"] for j in order[:n + 1]}
        cut["events"] = [x for x in cut["events"] if x["id"] in keep]
        cut["anchors"] = cut["anchors"][:at + 1]
        cut["entities"] = [x for x in cut["entities"] if int(x["from"][1:]) <= at]
        for x in cut["entities"]:
            x["names"] = [m for m in x["names"] if int(m["from"][1:]) <= at]
        part = carry.carry_places(cut, {a["id"]: a["seq"] for a in cut["anchors"]}, blocks_of(*PARAS)[:at + 1],
                                  [s for s in STARTS if s <= at], {b for b in breaks if b < at})
        assert part.get(e["id"]) == full.get(e["id"]), e["id"]


def test_the_separators_are_found_in_the_raw_text(tmp_path):
    body = ("<h2>One</h2><p>Alpha beta gamma delta epsilon zeta eta theta.</p><p>* * *</p>"
            "<p>Iota kappa lambda mu nu xi omicron pi rho.</p><hr/><p>Sigma tau upsilon phi chi psi omega again.</p>"
            "<p>Next block here with some more words in it.</p>")
    body2 = "<p>&#160;</p><p>Second file opens here with a plain paragraph of words.</p>"
    opf = ('<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="u">'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="u">x</dc:identifier><dc:title>T</dc:title></metadata>'
           '<manifest><item id="a" href="a.xhtml" media-type="application/xhtml+xml"/><item id="b" href="b.xhtml" media-type="application/xhtml+xml"/></manifest>'
           '<spine><itemref idref="a"/><itemref idref="b"/></spine></package>')
    path = tmp_path / "s.epub"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", '<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
                   '<rootfiles><rootfile full-path="content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        z.writestr("content.opf", opf)
        z.writestr("a.xhtml", f'<html xmlns="http://www.w3.org/1999/xhtml"><body>{body}</body></html>')
        z.writestr("b.xhtml", f'<html xmlns="http://www.w3.org/1999/xhtml"><body>{body2}</body></html>')
    before = epub.read(path)
    assert len(before.blocks) == 6      # h2, p, p, p, p | file two: p
    counts = Counter()
    # blocks: 0 One, 1 Alpha, 2 Iota, 3 Sigma, 4 Next, 5 Second
    assert carry.separators(before, counts) == {1, 2, 4} and counts == {"wordless": 2, "hr": 1}
    assert epub.read(path).blocks == before.blocks      # reading again changes nothing; the blocks are not touched
    assert carry.separators(epub.Book(blocks=[], chapters=[])) == set()


def test_the_picture_pipeline_uses_the_carried_place_only_when_visible_and_only_for_scenes(tmp_path):
    from .test_art import place_doc, labelled_sink, scene_writer, MILL_NOW
    bk, d = place_doc(link=False)
    d["events"][3]["setting"] = {"text": "the mill", "place": "mill"}        # e4 (a6, chapter two) linked; e5 (a8), e6 (a9) not
    d["events"][4].pop("setting", None)
    w, pr, il = scene_writer(d, bk, "event", "e5", at="a8", sink=labelled_sink(d))
    assert tag(w, "setting_entry") == MILL_NOW                              # e5 takes the mill from e4
    w, pr, il = scene_writer(d, bk, "event", "e6", at="a11", sink=labelled_sink(d))
    assert tag(w, "setting_entry") == MILL_NOW                              # a chain
    assert il._carried(0) == {"e5": "mill", "e6": "mill"}
    # chapter one's e3 (a4) is after e2 (a1) in chapter one: neither links, nothing carries into it from chapter two
    w, pr, il = scene_writer(d, bk, "event", "e3", at="a8", sink=labelled_sink(d))
    assert "<setting_entry" not in w
    # a portrait never gets one
    w, pr, il = scene_writer(d, bk, "portrait", "mira", at="a11", sink=labelled_sink(d))
    assert "<setting_entry" not in w
    # a plate takes its main moment's carried place
    d["events"][4]["kind"] = "turn"
    w, pr, il = scene_writer(d, bk, "plate", "Two", at="a11", sink=labelled_sink(d))
    assert il.job("plate", "Two").event["id"] in ("e4", "e5") and tag(w, "setting_entry") == MILL_NOW


def test_the_best_match_over_every_revealed_place_decides_not_each_place_alone():
    d = index([ev(1, 7, place="rose", setting="the rose garden"), ev(2, 8, "They reach the Rose Garden.")])
    d["entities"].append({**ent("rose", "the Rose Garden", "place", "a0"), "names": [{"value": "the Rose Garden", "kind": "primary", "from": "a0"}]})
    d["entities"].append({**ent("rose2", "Rose Garden", "place", "a0"), "names": [{"value": "Rose", "kind": "primary", "from": "a0"}]})
    seqs = {a["id"]: a["seq"] for a in d["anchors"]}
    assert carry.carry_places(d, seqs, blocks_of(*PARAS), STARTS) == {"e2": "rose"}


def test_a_container_that_only_wraps_text_is_no_separator(tmp_path):
    def epub_of(body):
        opf = ('<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="u">'
               '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="u">x</dc:identifier><dc:title>T</dc:title></metadata>'
               '<manifest><item id="a" href="a.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="a"/></spine></package>')
        path = tmp_path / f"w{abs(hash(body))}.epub"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("mimetype", "application/epub+zip")
            z.writestr("META-INF/container.xml", '<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
                       '<rootfiles><rootfile full-path="content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
            z.writestr("content.opf", opf)
            z.writestr("a.xhtml", f'<html xmlns="http://www.w3.org/1999/xhtml"><body>{body}</body></html>')
        return epub.read(path)
    one, two = "<p>Alpha beta gamma delta epsilon zeta eta theta.</p>", "<p>Iota kappa lambda mu nu xi omicron pi rho.</p>"
    assert carry.separators(epub_of(one + "<ul><li>" + two + "</li></ul>")) == set()          # a list item holding a paragraph
    assert carry.separators(epub_of(one + "<ul><li></li></ul>" + two)) == {0}               # an empty one still separates
    div = '<div class="p">Alpha beta gamma delta epsilon zeta eta theta and more words follow here.</div>'
    assert carry.separators(epub_of("<div class='wrap'>" + div * 3 + "</div>")) == set()    # Calibre divs in a wordless wrapper
    after = '<div class="p">Iota kappa lambda mu nu xi omicron pi rho sigma tau upsilon.</div>'
    assert carry.separators(epub_of(div + '<div class="wrap">' + after + "</div>")) == set()   # a wrapper after a kept div
    assert carry.separators(epub_of(div + '<div class="gap"></div>' + after)) == {0}
    assert carry.separators(epub_of(one + "<p>* * *</p>" + two)) == {0}


def test_a_link_to_an_earlier_books_place_starts_a_chain_and_the_view_decides_at_use():
    from .test_art import series_docs, MILL_THEN
    bk1, d1, bk2, d2 = series_docs()
    d1["entities"][2]["facets"] = [{"id": "b1.mill.p", "kind": "profile", "from": "a0", "basis": "stated", "evidence": ["a0"], "text": MILL_THEN}]
    d2["events"][0]["setting"] = {"text": "the mill door", "place": "mill"}    # book 1's place, not in this document
    d2["events"][1]["from"] = d2["events"][0]["from"].replace("a1", "a2")           # the second event: same chapter, no setting
    d2["events"][1]["evidence"] = [d2["events"][1]["from"]]

    def prompt(finished):
        t = Text(picks=lambda s: True)
        il = art.Illustrator([art.Book(d1, bk1, Mem(), None, draw=False), art.Book(d2, bk2, Mem())], t, Image(), "ink",
                             portraits="all", workers=1, log=lambda *_: None, pause=0)
        assert il._carried(1) == {"e2": "mill"}
        pr = il.make_prompt(il.job("event", "e2", at=d2["events"][1]["from"], finished=finished))
        return writer_calls(t)[-1], pr
    w, pr = prompt({"b1"})
    assert tag(w, "setting_entry") == MILL_THEN and "b1" in pr.inherits
    w, pr = prompt(set())
    assert "<setting_entry" not in w and "slate roof" not in w and pr.inherits == []
