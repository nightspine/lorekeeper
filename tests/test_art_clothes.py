"""Each figure of a scene wears what fits that moment (add-scene-clothing): the scene writer reads the book's paragraphs just
before the moment (<before_moment>), dresses every labelled figure for it and names each one's clothes in its reply
(`clothes`), which code checks against the text and keeps on the prompt's and the record's figures. The reference notes say
the face comes from the reference picture and the clothes from the description. Portraits, places and things are as before.
Scripted fake models only."""

import re

from lorekeeper import art, epub, text
from tests.test_art import (CH1, Image, Mem, Seeing, Text, base_doc, book, comic_doc, doc, ent, event, portrait, recap,
                            typed_doc, writer_calls)

# chapter Two of a small book: a scene break (block 8), the moment at block 11, a later paragraph in the same chapter (12) and
# the next chapter (13...) both stating clothes no reader at the moment has reached
TWO = ["At dawn a hooded Stranger came to the mill and asked Oren for a bed that night.",           # 6
       "Gabriel stood at the gate in his blue riding coat and tall boots, waiting for the rain.",   # 7
       "Interlude",                                                                                 # 8: a scene break
       "Mira pulled her wet grey shawl tighter as she crossed the yard to the mill door.",         # 9
       "Oren barred the door and Mira watched the dark road from the narrow window.",               # 10
       "The Stranger left before sunrise and Mira found only a silver coin on the table.",          # 11: the moment
       "Later Mira changed into a scarlet nightdress and Gabriel put on a velvet cape."]            # 12: after it
THREE = ["Mira wore a golden ballgown to the harvest dance and Gabriel a crimson sash.",            # 13
         "The dance went on until the candles burned low in the long barn by the river."]           # 14
LATER = ("scarlet nightdress", "velvet cape", "golden ballgown", "crimson sash")

DRESSED = ("Figure A, a young woman in a wet grey shawl and a plain dress, kneels by the table of a stone mill kitchen in the "
           "pale light of dawn, holding a small coin up to the window. Figure B, a hooded traveller in a long dark cloak, stands "
           "in the doorway behind her with his face hidden. Figure C, a tall rider in a riding coat and tall boots, waits at the "
           "gate outside. The room is plain, built of rough grey stone, lit by a low fire.")
WHO = {"A": "a young woman in a wet grey shawl and a plain dress", "B": "a hooded traveller in a long dark cloak",
       "C": "a tall rider in a riding coat and tall boots"}


def dressed(prompt):
    """DRESSED when the material labels figures A, B and C; else a scene that calls each label it was given."""
    labels = re.findall(r'<(?:entry) name="[^"]*"[^>]*? figure="([A-F])"', prompt)
    if labels == ["A", "B", "C"]:
        return DRESSED
    return ("A plain room of rough grey stone in a mill at dawn, lit by a low fire and the pale light from one narrow window, "
            "with a wooden table and a bench along the wall." + "".join(f" Figure {x}, {WHO.get(x, 'a figure')}, waits by the wall."
                                                                       for x in labels))


CLOTHES = [{"figure": "A", "text": "a wet grey shawl and a plain dress"}, {"figure": "B", "text": "a long dark cloak"},
           {"figure": "C", "text": "a riding coat and tall boots"}]


def clothes_doc():
    bk = book(("One", CH1), ("Two", TWO), ("Three", THREE))
    ents = [ent("mira", "Mira", facets=[portrait("mira", "a4", "A slight young woman of about twenty with dark braided hair.")]),
            ent("oren", "Oren", frm="a1", facets=[portrait("oren", "a3", "The old miller, broad, with white hair.")]),
            ent("stranger", "the Stranger", frm="a6", facets=[portrait("stranger", "a6", "A hooded traveller of middle height.")]),
            ent("gabriel", "Gabriel", frm="a7", facets=[portrait("gabriel", "a7", "A tall fair rider who brings news.")])]
    evs = [event(1, 0, "Mira walks to the mill with a basket and waits at the gate.", ["mira"]),
           event(2, 6, "A hooded stranger comes to the mill asking for a bed.", ["stranger", "oren"], "turn"),
           event(3, 11, "The stranger leaves and Mira finds a silver coin while Gabriel waits outside.",
                 ["mira", "stranger", "gabriel"]),
           event(4, 13, "Mira goes to the harvest dance.", ["mira", "gabriel"])]
    return doc(bk, entities=ents, events=evs, recaps=[recap(1, 5, "One"), recap(2, 12, "Two"), recap(3, 14, "Three")]), bk


class Dressing(Seeing):
    """The scripted writer (with eyes, for the fix) that answers a scene with `scene` and `clothes` (each a value, or a
    function of the writer's prompt; `clothes` None: no list at all, as an older writer)."""

    def __init__(self, scene=dressed, clothes=CLOTHES, **kw):
        super().__init__(scene=scene, **kw)
        self.clothes = clothes

    def complete(self, system, prompt, schema, prefix=None, images=()):
        out = super().complete(system, prompt, schema, prefix, images)
        if system in (art.SCENE_WRITER, art.COMIC_WRITER) and self.clothes is not None:
            out = {**out, "clothes": self.clothes(prompt) if callable(self.clothes) else self.clothes}
        return out


def il_for(d, bk, t=None, im=None, sink=None, **kw):
    il = art.Illustrator([art.Book(d, bk, sink or Mem())], t or Dressing(), im or Image(), "ink", portraits="all",
                         workers=1, log=lambda *_: None, pause=0, **kw)
    return il, il.text


def block_of(writer: str, tag: str) -> str:
    m = re.search(rf"<{tag}>(.*?)</{tag}>", writer, re.S)
    return m.group(1) if m else ""


# ---- the material


def test_before_moment_holds_the_chapter_back_to_a_scene_break_and_never_the_passage_or_after_the_anchor():
    d, bk = clothes_doc()
    il, t = il_for(d, bk)
    job = il.job("event", "e3", at="a11")
    pr = il.make_prompt(job)
    w = writer_calls(t)[-1]
    passage, before = block_of(w, "passage"), block_of(w, "before_moment")
    assert TWO[4] in passage and TWO[5] in passage                # blocks 10 and 11: the moment and one before it
    assert TWO[3] in before and TWO[3] not in passage             # block 9, just before the passage
    assert "Interlude" not in before and TWO[0] not in before     # the scene break stops the window
    assert TWO[4] not in before                                   # never a block the passage sends
    assert w.index("<before_moment>") > w.index("</passage>") and w.count("<before_moment>") == 1
    for words in LATER:                                           # after the anchor, and the next chapter: never
        assert words not in w and words not in pr.check
    # its blocks are sources of the picture, all at or before the anchor
    assert "a9" in pr.sources and all(d["anchors"][[a["id"] for a in d["anchors"]].index(a)]["seq"] <= 11 for a in pr.sources)
    assert art.SCENE_WRITER in t.systems and "<before_moment>: " in art.SCENE_WRITER


def test_a_figure_no_sent_paragraph_names_gets_its_latest_paragraph_of_the_chapter_never_a_later_one():
    d, bk = clothes_doc()
    il, t = il_for(d, bk)
    il.make_prompt(il.job("event", "e3", at="a11"))
    before = block_of(writer_calls(t)[-1], "before_moment")
    # Gabriel is named only at block 7, before the scene break, and at block 12, after the moment: block 7 is sent, 12 never
    assert TWO[1] in before and "velvet cape" not in before
    assert before.index(TWO[1]) < before.index(TWO[3]) and "…" in before     # reading order, with the gap marked
    # a figure the passage already names gets none (Mira and the Stranger are named at blocks 10 and 11)
    assert TWO[0] not in before


def test_the_window_is_cut_to_before_words_keeping_the_latest_paragraphs(monkeypatch):
    d, bk = clothes_doc()
    il, t = il_for(d, bk)
    monkeypatch.setattr(art, "BEFORE_WORDS", 20)
    text_, used = il.before_moment(0, il.books[0].chapter_of("a11"), [10, 11], 11)
    assert used == [9] and text_ == TWO[3]
    text_, used = il.before_moment(0, il.books[0].chapter_of("a11"), [10, 11], 11,
                                   [("gabriel", ["Gabriel"])])
    # the window gives way to the paragraph naming a figure no other paragraph names, within the same budget
    assert used == [7] and text_ == TWO[1]
    monkeypatch.setattr(art, "BEFORE_WORDS", 500)
    assert il.before_moment(0, il.books[0].chapter_of("a11"), [], 7)[1] == [6, 7]   # no passage: back from the anchor
    # never past the anchor, even for a figure only named after it
    assert il.before_moment(0, il.books[0].chapter_of("a11"), [10, 11], 11, [("gabriel", ["Gabriel"])])[1] == [7, 9]
    assert 12 not in il.before_moment(0, il.books[0].chapter_of("a12"), [11], 11, [("gabriel", ["velvet"])])[1]


def test_a_plate_takes_the_window_before_its_main_moments_passage():
    d, bk = clothes_doc()
    for e in d["events"]:                  # the chapter's turning point is the moment at block 11
        e["kind"] = "turn" if e["id"] == "e3" else None
    il, t = il_for(d, bk)
    job = il.job("plate", "Two")
    assert job.event["id"] == "e3" and job.anchor == "a12"       # the plate shows from the chapter's last anchor
    il.make_prompt(job)
    w = writer_calls(t)[-1]
    assert block_of(w, "before_moment") == TWO[3]                 # block 9: before the passage (10 to 12), after the break
    for words in LATER[2:]:                                       # the next chapter: never
        assert words not in w


def test_a_comic_gets_one_window_before_its_first_panels_passage():
    two = TWO[:2] + ["Oren swept the floor of the mill and banked the fire for the long night ahead of them."] + TWO[3:]
    bk = book(("One", CH1), ("Two", two), ("Three", THREE))
    d, _ = clothes_doc()
    d["anchors"] = [{"id": f"a{b.seq}", "seq": b.seq, "fp": b.fingerprint} for b in bk.blocks]
    d["events"] = [event(1, 0, "Mira walks to the mill with a basket and waits at the gate.", ["mira"]),
                   event(2, 10, "Oren bars the door while Mira watches the road.", ["oren", "mira"], "turn"),
                   event(3, 11, "The stranger leaves and Mira finds a silver coin.", ["mira", "stranger"], "turn")]
    il, t = il_for(d, bk)
    pr = il.make_prompt(il.job("comic", "Two", at="a11"))
    w = writer_calls(t)[-1]
    assert t.systems[-1] == art.COMIC_WRITER and w.count("<before_moment>") == 1
    before = block_of(w, "before_moment")
    # panel 1's passage is blocks 9 to 11 (its moment at 10, one either side): the window is the chapter before block 9
    assert two[2] in before and two[1] in before and two[0] in before and two[3] not in before and two[4] not in before
    assert w.index("<before_moment>") > w.rindex("</passage>")
    assert pr.panels == ["e2", "e3"]


def test_an_entity_picture_gets_no_before_moment_and_its_material_and_notes_are_as_before():
    d, bk = typed_doc()
    for kind, eid in (("portrait", "mira"), ("portrait", "wolf"), ("portrait", "armada"), ("place", "mill"), ("thing", "coin")):
        il, t = il_for(d, bk)
        job = il.job(kind, eid, at="a11")
        pr = il.make_prompt(job)
        w = writer_calls(t)[-1]
        assert "<before_moment>" not in w and "clothes" not in t.systems[-1] and "Dress every labelled" not in t.systems[-1]
        assert pr.figures is None
        rec = il.draw(job, pr)
        assert "figures" not in rec
        if kind != "portrait":            # a place or a thing is sent no reference picture, so no note at all
            assert pr.references == [] and il.image.calls[-1]["note"] == ""
    for w in (art.WRITER, art.PORTRAIT_WRITER, art.CREATURE_WRITER, art.GROUP_WRITER, art.PLACE_WRITER, art.THING_WRITER):
        assert "before_moment" not in w and '"clothes"' not in w


# ---- the reply's clothes, checked


def test_the_writers_clothes_are_kept_on_the_prompt_and_the_record():
    d, bk = clothes_doc()
    il, t = il_for(d, bk)
    job = il.job("event", "e3", at="a11")
    pr = il.make_prompt(job)
    assert pr.figures == [{"label": "A", "entity": "mira", "portrait": False, "clothes": "a wet grey shawl and a plain dress"},
                          {"label": "B", "entity": "stranger", "portrait": False, "clothes": "a long dark cloak"},
                          {"label": "C", "entity": "gabriel", "portrait": False, "clothes": "a riding coat and tall boots"}]
    rec = il.draw(job, pr)
    assert rec["figures"] == [{"label": "A", "entity": "mira", "ref": None, "clothes": "a wet grey shawl and a plain dress"},
                              {"label": "B", "entity": "stranger", "ref": None, "clothes": "a long dark cloak"},
                              {"label": "C", "entity": "gabriel", "ref": None, "clothes": "a riding coat and tall boots"}]
    assert "clothes" not in pr.text and not il.report.dropped.get("dropped: clothes not in the description")


def test_each_clothes_drop_rule():
    d, bk = clothes_doc()
    t = Dressing(clothes=[
        {"figure": "D", "text": "a long dark cloak"},                       # a label the text does not use
        {"figure": "A", "text": "a golden ballgown with pearls and lace"},  # words the text does not have
        {"figure": "B", "text": "a long dark cloak like Mira wears"},       # a person's name
        {"figure": "C", "text": "a riding coat and tall boots, now soaked"},  # "now" wording
        {"figure": "A", "text": "in a wet grey shawl and a plain dress."},  # the first one for A that passes: kept, trimmed
        {"figure": "figure B", "text": "a long dark cloak"},                # "figure B" reads as B
        "not an entry", {"figure": "C"}, {"figure": "C", "text": 7}])
    il, _ = il_for(d, bk, t)
    pr = il.make_prompt(il.job("event", "e3", at="a11"))
    assert {f["label"]: f.get("clothes") for f in pr.figures} == {
        "A": "a wet grey shawl and a plain dress", "B": "a long dark cloak", "C": None}
    dropped = il.report.dropped
    assert dropped["dropped: clothes not in the description"] == 2
    assert dropped["dropped: clothes name check"] == 1 and dropped["dropped: clothes wording"] == 1


def test_clothes_in_allows_half_the_words_put_another_way():
    assert art.Illustrator.clothes_in("a wet grey shawl", "wrapped in a grey shawl, wet from the rain")
    assert art.Illustrator.clothes_in("a long dark cloak and hood", "a long dark cloak")      # 2 of 4 missing
    assert not art.Illustrator.clothes_in("a golden ballgown with pearls", "a long dark cloak")
    assert not art.Illustrator.clothes_in("the", "the")                                       # no content word


def test_a_reply_with_no_clothes_or_a_bad_list_is_as_before():
    d, bk = clothes_doc()
    for clothes in (None, "a cloak", {"A": "a cloak"}, []):
        il, _ = il_for(d, bk, Dressing(clothes=clothes))
        job = il.job("event", "e3", at="a11")
        pr = il.make_prompt(job)
        assert pr.figures == [{"label": "A", "entity": "mira", "portrait": False},
                              {"label": "B", "entity": "stranger", "portrait": False},
                              {"label": "C", "entity": "gabriel", "portrait": False}], clothes
        assert all("clothes" not in f for f in il.draw(job, pr)["figures"])


def test_the_rewrites_clothes_win():
    d, bk = clothes_doc()
    replies = iter([("Too short a text.", [{"figure": "A", "text": "a golden ballgown"}]), (DRESSED, CLOTHES[:1])])
    seen = []

    def scene(prompt):
        txt, clothes = next(replies)
        seen.append(clothes)
        return txt
    t = Dressing(scene=scene, clothes=lambda p: seen[-1])
    il, _ = il_for(d, bk, t)
    pr = il.make_prompt(il.job("event", "e3", at="a11"))
    assert [f.get("clothes") for f in pr.figures] == ["a wet grey shawl and a plain dress", None, None]


def test_a_comic_keeps_page_clothes_and_the_panels_they_hold_for():
    bk, d = comic_doc()

    def panels(prompt):
        n = len(re.findall(r'<moment n="(\d+)"', prompt))
        labels = re.findall(r'<entry name="[^"]*"[^>]*? figure="([A-F])"', prompt)
        first = ("A young woman stands at the wooden gate of a grey stone mill in soft morning light, with the river bright "
                 "beyond the wheel and low green hills behind." + "".join(f" Figure {x} waits by the wall in a long dark cloak."
                                                                         for x in labels))
        return {"panels": [{"n": k, "text": first} for k in range(1, n + 1)]}
    t = Dressing(comic=panels, clothes=[{"figure": "A", "text": "a long dark cloak", "panels": [1, 2, 99, "x"]},
                                        {"figure": "B", "text": "a long dark cloak", "panels": [1, 2, 3]}])
    il, _ = il_for(d, bk, t)
    pr = il.make_prompt(il.job("comic", "Two", at="a9"))
    got = {f["label"]: {k: v for k, v in f.items() if k in ("clothes", "panels")} for f in pr.figures}
    assert got["A"] == {"clothes": "a long dark cloak", "panels": [1, 2]}
    assert got["B"] == {"clothes": "a long dark cloak"}           # every panel of the page: no panels kept
    assert art.COMIC_SCHEMA["properties"]["clothes"]["items"]["properties"]["panels"]["type"] == "array"


# ---- the notes sent with the references


def test_the_figure_note_takes_the_face_from_the_reference_and_the_clothes_from_the_description():
    refs = [(0, {"id": "p1", "kind": "portrait"})]
    note = art.Illustrator.reference_note("event", refs, ["A"])
    assert note == "Reference picture 1 is figure A. " + art.FIGURE_NOTE + " " + art.CHEST_UP
    assert "face, hair, colouring and build from their reference picture" in art.FIGURE_NOTE
    assert "their clothes from the description" in art.FIGURE_NOTE and "never the clothes the portrait shows" in art.CHEST_UP
    other = [(0, {"id": "p1", "set": "anime"})]
    assert "never their clothes" in art.Illustrator.reference_note("event", other, ["A"])
    assert "never their clothes" in art.Illustrator.likeness_note(other)          # an older prompt with no labels
    # a portrait's own earlier picture keeps its words, which say nothing of clothes
    assert art.Illustrator.reference_note("portrait", other) == art.SAME_FIGURE + " " + art.LIKENESS.format(
        which="Reference picture 1 is", them="it")
    assert "clothes" not in art.SAME_FIGURE and "clothes" not in art.LIKENESS


def test_the_new_figure_note_is_sent_with_labelled_references():
    d, bk = clothes_doc()
    sink = Mem()
    il, _ = il_for(d, bk, sink=sink)
    rec = il.draw(il.job("portrait", "mira", at="a9"))
    assert rec["kind"] == "portrait"
    job = il.job("event", "e3", at="a11")
    pr = il.make_prompt(job)
    assert pr.figures[0] == {"label": "A", "entity": "mira", "clothes": "a wet grey shawl and a plain dress"}
    il.draw(job, pr)
    call = il.image.calls[-1]
    assert call["note"].startswith("Reference picture 1 is figure A. " + art.FIGURE_NOTE) and art.FIGURE_NOTE not in call["prompt"]


# ---- what keeps them


def test_a_same_prompt_redraw_keeps_the_clothes_and_a_persons_own_words_record_none_they_lost():
    d, bk = clothes_doc()
    il, _ = il_for(d, bk)
    job = il.job("event", "e3", at="a11")
    pr = il.make_prompt(job)
    again = il.draw(job, pr, text=pr.text)
    assert [f.get("clothes") for f in again["figures"]] == [c["text"] for c in CLOTHES]
    own = pr.text.replace("in a long dark cloak", "in white robes")
    mine = il.draw(job, pr, text=own)
    assert [f.get("clothes") for f in mine["figures"]] == ["a wet grey shawl and a plain dress", None,
                                                          "a riding coat and tall boots"]


def test_a_fix_keeps_the_clothes():
    d, bk = clothes_doc()
    il, _ = il_for(d, bk)
    rec = il.draw(il.job("event", "e3", at="a11"))
    fixed = il.fix(rec, [{"what": "an extra hand on the woman", "where": "figure A"}])
    assert fixed["figures"] == rec["figures"] and fixed["figures"][0]["clothes"] == "a wet grey shawl and a plain dress"


def test_a_refused_scene_rewritten_quieter_keeps_the_clothes_its_own_reply_gives():
    d, bk = clothes_doc()
    calls = []

    def clothes(prompt):
        calls.append(prompt)
        return CLOTHES if "refused to draw" not in prompt else [{"figure": "A", "text": "a plain dress"}]
    im = Image(refuse=[lambda prompt, n: n == 1])
    il, _ = il_for(d, bk, Dressing(clothes=clothes), im=im)
    rec = il.draw(il.job("event", "e3", at="a11"))
    assert il.report.softened == 1 and any("refused to draw" in p for p in calls)
    assert [f.get("clothes") for f in rec["figures"]] == ["a plain dress", None, None]
    # and soften, asked for on the sheet, answers with the softened reply's clothes
    il2, _ = il_for(d, bk, Dressing(clothes=clothes))
    job = il2.job("event", "e3", at="a11")
    soft = il2.soften(job, il2.make_prompt(job).text, "safety")
    assert [f.get("clothes") for f in soft.figures] == ["a plain dress", None, None]


def test_the_scene_writer_rules_say_what_the_brief_asks_and_name_no_book():
    w = art.SCENE_WRITER
    assert "Dress every labelled figure you draw for this moment" in w and 'with portrait="yes" too' in w
    assert "Their clothes are still yours to give." in w and "plain clothes of the story's period and place" in w
    assert "never a colour, pattern, insignia or particular garment" in w and w.endswith(
        f"at most {art.CLOTHES_CHARS} characters}}.")
    assert "Say what each labelled figure wears in the first panel they are in" in art.COMIC_WRITER
    assert '"panels": the numbers of the panels those clothes are worn in' in art.COMIC_WRITER
    for name in ("Mira", "Dracula", "Harker", "Lucy", "Darrow", "Mina"):
        assert name not in art.SCENE_CLOTHES and name not in art.FIGURE_NOTE and name not in art.CHEST_UP


def test_the_spoiler_rule_holds_for_every_scene_kind():
    d, bk = clothes_doc()
    for kind, target, at in (("event", "e3", "a11"), ("plate", "Two", None), ("comic", "Two", "a11")):
        il, t = il_for(d, bk)
        try:
            pr = il.make_prompt(il.job(kind, target, at=at))
        except art.TooFewMoments:
            continue
        upto = il.books[0].seq_of[pr.anchor]
        w = writer_calls(t)[-1]
        for s, raw in enumerate(b.raw for b in bk.blocks):
            if s > upto and len(text.words(raw)) >= 6:
                assert raw not in w, (kind, s)
        assert "golden ballgown" not in w and "crimson sash" not in w, kind
    assert isinstance(epub.Block, type)


# ---- review round 1


def test_a_clothes_text_opening_with_a_name_the_book_has_not_used_is_dropped():
    d, bk = clothes_doc()
    t = Dressing(clothes=[{"figure": "A", "text": "in Whitby coat"},              # "in " trimmed: "Whitby" opens it
                          {"figure": "B", "text": "The long dark cloak"},          # an ordinary opening word passes
                          {"figure": "C", "text": "a riding coat of Bistritz cut"}])  # a name later in the text
    il, _ = il_for(d, bk, t)
    pr = il.make_prompt(il.job("event", "e3", at="a11"))
    assert {f["label"]: f.get("clothes") for f in pr.figures} == {"A": None, "B": "The long dark cloak", "C": None}
    assert il.report.dropped["dropped: clothes name check"] == 2


def test_a_scene_break_the_passage_already_sends_stops_the_window():
    d, bk = clothes_doc()
    il, _ = il_for(d, bk)
    ch = il.books[0].chapter_of("a11")
    # the passage's context reaches back to the break at block 8 before the moment's cited paragraph at 9
    assert il.before_moment(0, ch, [8, 9, 10], 11, cited=[9]) == ("", [])
    # with no break before the cited paragraph, the window is as before
    assert il.before_moment(0, ch, [10, 11], 11, cited=[11])[1] == [9]


def test_a_figure_paragraph_that_never_fits_leaves_the_window_as_it_was(monkeypatch):
    d, bk = clothes_doc()
    il, _ = il_for(d, bk)
    ch = il.books[0].chapter_of("a11")
    monkeypatch.setattr(art, "BEFORE_WORDS", 16)
    # block 9 (16 words) fills the window; Gabriel's paragraph at block 7 (17 words) can never fit: the window stays
    assert il.before_moment(0, ch, [10, 11], 11, [("gabriel", ["Gabriel"])]) == (TWO[3], [9])
