"""backfill-settings (the scene window, offered places, the place-only check) and backfill-groups (person to group ties)
with a scripted model: nothing past an anchor is sent, nothing else in the index is touched."""
import json
import re

import pytest

from lorekeeper import backfill, cli, epub, generate
from lorekeeper.llm import Usage
from tests.test_generate import FakeLLM, _run, book_path, make_epub  # noqa: F401


class Where:
    """Answers the settings ask per event summary: a `(where, place)` pair or a plain place text. The fact-check is
    faithful: a claim is supported only when its place is in the passage it was given (the prefix), unless `lenient`;
    `later` adds a later list; `unsupported` names places to reject outright. Every call is recorded."""
    name = "fake"

    def __init__(self, wheres, unsupported=(), lenient=False, later=False):
        self.wheres, self.unsupported, self.lenient, self.later = wheres, unsupported, lenient, later
        self.calls, self.prefixes, self.asks, self.checks = [], [], [], []
        self.usage = Usage()

    def complete(self, system, prompt, schema, prefix=None):
        self.calls.append(prompt)
        self.prefixes.append(prefix)
        self.usage.calls += 1
        self.usage.cost_usd += 0.01
        if "verdicts" in schema.get("properties", {}):
            self.checks.append((prompt, prefix))
            lines = [l for l in prompt.splitlines() if l.startswith("s0:")]
            def ok(l):
                place = l.split("the scene is at: ")[1].split(". Judge only")[0].lower()
                place = place[4:] if place.startswith("the ") else place
                return not any(u in l for u in self.unsupported) and (self.lenient or place in (prefix or "").lower())
            return {"verdicts": [{"id": l.split(":")[0], "verdict": "supported" if ok(l) else "unsupported", "because": "x"} for l in lines],
                    "later": [{"id": l.split(":")[0], "p": 2} for l in lines] if self.later else [], "moments": []}
        self.asks.append((prompt, prefix))
        summary = re.search(r"^Event: (.*)$", prompt, re.M).group(1)
        ans = next((w for k, w in self.wheres.items() if k in summary), "none")
        where, place = ans if isinstance(ans, tuple) else (ans, "none")
        return {"where": where, "place": place}


REAL_STORY_RULE = {"test_a_cast_list_is_no_evidence_for_a_tie", "test_a_prologue_before_the_first_chapter_is_story_and_is_sent",
                   "test_a_short_section_then_back_matter_title_then_chapter_one_leaves_chapter_one_story",
                   "test_text_before_the_first_toc_entry_is_not_story", "test_an_event_in_a_prologue_is_asked_and_one_in_a_cast_list_is_not"}


@pytest.fixture(autouse=True)
def short_test_books_are_story(request, monkeypatch):
    """The test EPUBs' chapters are a few words long, which the build's 60-word rule would call front matter; the
    tests of that rule itself keep it."""
    if request.node.name not in REAL_STORY_RULE:
        monkeypatch.setattr(backfill, "not_story", lambda book: set())


@pytest.fixture
def indexed(book_path, tmp_path):
    ix, _, _ = _run(book_path, tmp_path)
    for ev in ix["events"]:
        ev.pop("setting", None)
    path = tmp_path / "idx" / "x.lore.json"
    path.parent.mkdir()
    path.write_text(json.dumps(ix, indent=2) + "\n")
    return path, ix, book_path, tmp_path


def _skeleton(doc):
    d = json.loads(json.dumps(doc))
    for ev in d["events"]:
        ev.pop("setting", None)
    d.get("provenance", {}).pop("updated", None)
    return d


def _event(doc, summary):
    return next(e for e in doc["events"] if e["summary"] == summary)


def _blocks_after(book, doc, summary_part):
    ev = next(e for e in doc["events"] if summary_part in e["summary"])
    from lorekeeper import anchors
    at = anchors.resolve(doc["anchors"], book.blocks)[ev["from"]]
    return [b.raw for b in book.blocks if b.seq > at]


# ---------------------------------------------------------------- the spoiler rule

def test_the_window_holds_no_text_after_the_anchor(indexed):
    path, ix, bp, tmp = indexed
    doc, book = json.loads(path.read_text()), epub.read(bp)
    model = Where({"lighthouse": "the old lighthouse", "letter": "the lighthouse", "Pike": "the lighthouse"}, lenient=True)
    backfill.backfill(doc, book, model)
    assert model.asks
    for (ask, prefix), ev in zip(model.asks, doc["events"]):
        for later in _blocks_after(book, doc, ev["summary"][:12]):
            assert later not in prefix and later not in ask          # a sentinel: every paragraph past the anchor
    for _, prefix in model.checks:
        assert "left by boat" not in prefix
    for it in backfill.plan(doc, book):
        assert max(it["seqs"]) <= it["at"]


def test_the_window_runs_back_to_the_scene_start_and_not_past_the_chapter(indexed):
    path, ix, bp, tmp = indexed
    doc, book = json.loads(path.read_text()), epub.read(bp)
    items = {it["event"]["summary"]: it for it in backfill.plan(doc, book)}
    letter = next(v for k, v in items.items() if "hidden letter" in k)
    assert letter["seqs"] == [1, 2, 3, 4, 5]              # the whole scene before the letter, back to the chapter heading
    last = next(v for k, v in items.items() if "Pike admits" in k)
    assert last["seqs"] == [7]                            # a new chapter starts a new scene: chapter one is not sent


def test_a_place_revealed_after_the_anchor_is_never_offered_or_linked(indexed):
    path, ix, bp, tmp = indexed
    doc, book = json.loads(path.read_text()), epub.read(bp)
    doc["entities"].append({"id": "village", "type": "place", "from": "toc01.para05",
                            "names": [{"value": "the village", "kind": "primary", "from": "toc01.para05"}], "facets": []})
    first = _event(doc, "Alice arrives at the lighthouse.")
    it = next(i for i in backfill.plan(doc, book) if i["event"] is first)
    assert [i for i, _ in it["places"]] == ["lighthouse"]                  # "village" comes at paragraph 5
    model = Where({"lighthouse": ("the village", "village")}, lenient=True)
    res = backfill.backfill(doc, book, model)
    st = _event(doc, "Alice arrives at the lighthouse.")["setting"]
    assert "place" not in st and res["dropped"]["dropped: place id not offered"] == 1
    assert "village" not in model.asks[0][0].split("Known places:")[1]


def test_a_name_revealed_later_is_not_a_name_yet(indexed):
    path, ix, bp, tmp = indexed
    doc = json.loads(path.read_text())
    doc["entities"][1]["names"].append({"value": "Pike's Rock", "kind": "alias", "from": "toc01.para05"})
    it = next(i for i in backfill.plan(doc, epub.read(bp)) if i["event"]["from"] == "toc01.para01")
    assert it["places"] == [("lighthouse", ["lighthouse"])]


# ---------------------------------------------------------------- the ask, the check, the link

def test_settings_added_checked_linked_and_nothing_else_changes(indexed):
    path, ix, bp, tmp = indexed
    model = Where({"lighthouse": "inside the lighthouse", "hidden letter": "the Cellar of Atlantis"}, lenient=True)
    doc = json.loads(path.read_text())
    res = backfill.backfill(doc, epub.read(bp), model)
    by = {ev["summary"]: ev for ev in doc["events"]}
    assert by["Alice arrives at the lighthouse."]["setting"]["text"] == "the lighthouse"
    assert "setting" not in by["Alice finds a hidden letter."]                  # a word the book never used: dropped
    assert res["added"] == 1 and "dropped: setting names a word the book hasn't used" in res["dropped"]
    assert _skeleton(doc) == _skeleton(ix)                                       # ids, anchors, froms untouched


def test_the_model_names_an_offered_place_and_its_own_name_stands_in_for_long_words(indexed):
    path, ix, bp, tmp = indexed
    doc, book = json.loads(path.read_text()), epub.read(bp)
    long = "the place where she arrived on the northern cliffs that grey morning"
    res = backfill.backfill(doc, book, Where({"lighthouse": (long, "lighthouse")}))
    assert _event(doc, "Alice arrives at the lighthouse.")["setting"] == {"text": "lighthouse", "place": "lighthouse"}
    assert res["linked_new"] == 1
    d2 = json.loads(path.read_text())
    backfill.backfill(d2, book, Where({"lighthouse": ("the lighthouse", "no-such-place")}))
    assert _event(d2, "Alice arrives at the lighthouse.")["setting"]["place"] == "lighthouse"   # match_place is the fallback


def test_the_check_is_about_the_place_only(indexed):
    path, ix, bp, tmp = indexed
    doc = json.loads(path.read_text())
    model = Where({"lighthouse": "the lighthouse"})
    backfill.backfill(doc, epub.read(bp), model)
    prompt = model.checks[0][0]
    assert "Judge only the place" in prompt and "Alice arrives at the lighthouse." not in prompt


def test_a_place_the_checker_does_not_support_is_dropped(indexed):
    path, ix, bp, tmp = indexed
    model = Where({"lighthouse": "the lighthouse", "hidden letter": "the floorboards"}, unsupported=["floorboards"], lenient=True)
    doc = json.loads(path.read_text())
    res = backfill.backfill(doc, epub.read(bp), model)
    assert res["added"] == 1 and res["dropped"]["dropped: setting not in the text"] == 1


def test_a_later_list_from_the_checker_drops_the_setting(indexed):
    path, ix, bp, tmp = indexed
    doc = json.loads(path.read_text())
    res = backfill.backfill(doc, epub.read(bp), Where({"lighthouse": "the lighthouse"}, lenient=True, later=True))
    assert res["added"] == 0 and res["dropped"]["dropped: setting shown only after its event"] >= 1


def test_no_check_keeps_the_proposal_and_makes_no_check_call(indexed):
    path, ix, bp, tmp = indexed
    doc = json.loads(path.read_text())
    model = Where({"lighthouse": "the lighthouse"}, unsupported=["lighthouse"])
    res = backfill.backfill(doc, epub.read(bp), model, check=False)
    assert res["added"] == 1 and model.checks == []


def test_a_place_shown_only_in_the_next_paragraph_is_dropped_and_never_sent(indexed):
    path, ix, bp, tmp = indexed
    doc = json.loads(path.read_text())
    model = Where({"lighthouse": "the village", "Pike admits": "the boat"})
    res = backfill.backfill(doc, epub.read(bp), model)
    assert "setting" not in _event(doc, "Alice arrives at the lighthouse.") and "setting" not in _event(doc, "Pike admits Tom stayed.")
    assert res["added"] == 0
    sent = "\n".join(model.calls) + "\n".join(p or "" for p in model.prefixes)
    assert "left by boat" not in sent


def test_a_word_capitalised_mid_sentence_in_the_window_keeps_its_capital(indexed):
    path, ix, bp, tmp = indexed
    doc = json.loads(path.read_text())
    backfill.backfill(doc, epub.read(bp), Where({"Pike admits": "Pike's cottage"}, lenient=True))
    assert _event(doc, "Pike admits Tom stayed.")["setting"]["text"] == "Pike's cottage"


def test_only_events_with_no_setting_are_asked_and_existing_ones_are_kept(indexed):
    path, ix, bp, tmp = indexed
    doc = json.loads(path.read_text())
    _event(doc, "Alice arrives at the lighthouse.")["setting"] = {"text": "the lighthouse"}
    model = Where({"lighthouse": "elsewhere", "hidden letter": "the lighthouse"}, lenient=True)
    res = backfill.backfill(doc, epub.read(bp), model)
    assert res["asked"] == 2 and _event(doc, "Alice arrives at the lighthouse.")["setting"] == {"text": "the lighthouse", "place": "lighthouse"}


# ---------------------------------------------------------------- the command

def test_write_makes_a_bak_provenance_and_report(indexed):
    path, ix, bp, tmp = indexed
    original = path.read_text()
    doc = json.loads(original)
    res = backfill.backfill(doc, epub.read(bp), Where({"lighthouse": "the lighthouse"}))
    backfill.write(path, doc, res, set())
    assert path.with_name(path.name + ".bak").read_text() == original
    assert json.loads(path.read_text())["provenance"]["updated"]
    line = json.loads(path.with_name(path.name + ".report").read_text())["backfill"][0]
    assert line["settings added"] == res["added"] and "linked before" in line and "cost" in line


def test_the_cap_stops_before_going_over(indexed):
    path, ix, bp, tmp = indexed
    doc = json.loads(path.read_text())
    model = Where({"lighthouse": "the lighthouse"})
    res = backfill.backfill(doc, epub.read(bp), model, price=(1000.0, 1000.0), cap=0.001)
    assert res["stopped"] and model.calls == [] and res["added"] == 0
    with pytest.raises(ValueError):
        backfill.backfill(doc, epub.read(bp), model, cap=1.0)                     # no price: a cap cannot be kept


def test_refused_while_a_job_writes_it_and_for_a_community_index(indexed):
    path, ix, bp, tmp = indexed
    data = tmp / "data"
    (data / "jobs").mkdir(parents=True)
    (data / "jobs" / "j.json").write_text(json.dumps({"id": "j", "status": "running", "output": f"lorekeeper-data/indexes/{path.name}"}))
    with pytest.raises(backfill.Refused):
        backfill.check_writable(path, data)
    (data / "jobs" / "j.json").write_text(json.dumps({"id": "j", "status": "done", "output": f"x/{path.name}"}))
    backfill.check_writable(path, data)
    com = data / "community" / "indexes" / "c.lore.json"
    com.parent.mkdir(parents=True)
    com.write_text("{}")
    with pytest.raises(backfill.Refused):
        backfill.check_writable(com, data)


@pytest.mark.parametrize("cmd", ["backfill-settings", "backfill-groups"])
def test_dry_run_calls_and_writes_nothing(indexed, capsys, cmd):
    path, ix, bp, tmp = indexed
    before = path.read_text()
    rc = cli.main([cmd, str(path), "--epub", str(bp), "--dry-run", "--data", str(tmp / "nodata")])
    out = capsys.readouterr().out
    assert rc == 0 and "Nothing was called or written" in out and "to ask" in out
    assert path.read_text() == before and not path.with_name(path.name + ".bak").exists()


@pytest.mark.parametrize("cmd", ["backfill-settings", "backfill-groups"])
def test_the_command_refuses_a_running_job(indexed, cmd):
    path, ix, bp, tmp = indexed
    data = tmp / "data"
    (data / "jobs").mkdir(parents=True)
    (data / "jobs" / "j.json").write_text(json.dumps({"id": "j", "status": "queued", "output": f"a/{path.name}"}))
    assert cli.main([cmd, str(path), "--epub", str(bp), "--dry-run", "--data", str(data)]) == 1


@pytest.mark.parametrize("cmd", ["backfill-settings", "backfill-groups"])
def test_the_command_refuses_a_community_index_and_another_edition(indexed, tmp_path, capsys, cmd):
    path, ix, bp, tmp = indexed
    other = make_epub(tmp_path / "other.epub", ch1=["A completely different first paragraph of some other book entirely."])
    assert cli.main([cmd, str(path), "--epub", str(other), "--dry-run", "--data", str(tmp / "d")]) == 1
    assert "not the edition" in capsys.readouterr().err
    com = tmp / "data" / "community" / "indexes" / "c.lore.json"
    com.parent.mkdir(parents=True)
    com.write_text(path.read_text())
    assert cli.main([cmd, str(com), "--epub", str(bp), "--dry-run", "--data", str(tmp / "data")]) == 1
    assert "community" in capsys.readouterr().err


def test_a_wrong_edition_is_refused_and_an_unchanged_index_is_not_written(indexed, tmp_path):
    path, ix, bp, tmp = indexed
    other = make_epub(tmp_path / "other.epub", ch1=["A completely different first paragraph of some other book entirely."])
    with pytest.raises(backfill.Refused):
        backfill.check_edition(json.loads(path.read_text()), epub.read(other), path.name)
    backfill.check_edition(json.loads(path.read_text()), epub.read(bp), path.name)
    before = path.read_text()
    doc = json.loads(before)
    res = backfill.backfill(doc, epub.read(bp), Where({}))                 # the model says "none" for every event
    assert res["changed"] is False and backfill.write(path, doc, res, set()) is False
    assert path.read_text() == before and not path.with_name(path.name + ".bak").exists()
    assert not path.with_name(path.name + ".report").exists()


# ---------------------------------------------------------------- group ties

class Groups(Where):
    """Answers the group ask with scripted ties per person's first name; the check supports a tie unless its label is in `unsupported`."""

    def __init__(self, ties, unsupported=(), later=False, unsure=False, moments=False):
        super().__init__({}, unsupported=unsupported, later=later)
        self.ties, self.unsure, self.moments = ties, unsure, moments

    def complete(self, system, prompt, schema, prefix=None):
        self.calls.append(prompt)
        self.prefixes.append(prefix)
        self.usage.calls += 1
        self.usage.cost_usd += 0.01
        if "verdicts" in schema.get("properties", {}):
            self.checks.append((prompt, prefix))
            lines = [l for l in prompt.splitlines() if l.startswith("s0:")]
            return {"verdicts": [{"id": "s0", "verdict": "unsupported" if any(u in l for u in self.unsupported) else "unsure" if self.unsure else "supported", "because": "x"} for l in lines],
                    "later": [{"id": "s0", "p": 2} for _ in lines] if self.later else [],
                    "moments": ["s0" for _ in lines] if self.moments else []}
        self.asks.append((prompt, prefix))
        who = re.search(r"^Person or creature: (.*)$", prompt, re.M).group(1)
        ans = next((v for k, v in self.ties.items() if who.startswith(k)), [])
        ties = [dict(t) if not callable(t) else t(prefix) for t in ans]
        return {"ties": [{"role": "member", **t} for t in ties]}


def _para(prefix, word):
    return next(int(m.group(1)) for m in re.finditer(r"^\[(\d+)\] (.*)$", prefix, re.M) if word in m.group(2))


@pytest.fixture
def with_group(indexed):
    path, ix, bp, tmp = indexed
    doc = json.loads(path.read_text())
    doc["entities"].append({"id": "keepers", "type": "group", "from": "toc02.para01",
                            "names": [{"value": "the Keepers", "kind": "primary", "from": "toc02.para01"}], "facets": []})
    path.write_text(json.dumps(doc, indent=2) + "\n")
    return path, doc, bp, tmp


def test_a_tie_is_revealed_no_earlier_than_its_paragraph_the_person_or_the_group(with_group):
    path, doc, bp, tmp = with_group
    book = epub.read(bp)
    ords = {a["id"]: i for i, a in enumerate(doc["anchors"])}
    model = Groups({"Ezra Pike": [lambda p: {"group": "keepers", "para": _para(p, "quiet man"), "label": "member of"}]})
    res = backfill.backfill_groups(doc, book, model)
    assert res["added"] == 1
    rel = doc["relations"][-1]
    assert (rel["src"], rel["dst"]) == ("ezra-pike", "keepers")
    ent = {e["id"]: e for e in doc["entities"]}
    for floor in ("toc01.para03", ent["ezra-pike"]["from"], ent["keepers"]["from"]):
        assert ords[rel["from"]] >= ords[floor]
    assert rel["from"] == "toc02.para01"                   # the group is revealed after the paragraph that states the tie
    assert rel["evidence"] == ["toc01.para03"] and rel["basis"] == "stated"


def test_the_tie_is_a_plain_relation_with_no_kind_a_new_id_and_no_new_entity(with_group):
    path, doc, bp, tmp = with_group
    before_ids = [r["id"] for r in doc["relations"]]
    n_entities = len(doc["entities"])
    model = Groups({"Alice": [lambda p: {"group": "keepers", "para": _para(p, "Alice"), "label": "a keeper"}]})
    backfill.backfill_groups(doc, epub.read(bp), model)
    new = [r for r in doc["relations"] if r["id"] not in before_ids]
    assert len(new) == 1 and "kind" not in new[0] and new[0]["id"] == "the-lighthouse.rel.2"
    assert [r["id"] for r in doc["relations"][:len(before_ids)]] == before_ids and len(doc["entities"]) == n_entities
    assert _skeleton({**doc, "relations": []}) == _skeleton({**json.loads(path.read_text()), "relations": []})


def test_role_other_is_dropped_and_the_role_reaches_the_claim(with_group):
    path, doc, bp, tmp = with_group
    ties = {"Ezra Pike": [lambda p: {"group": "keepers", "para": _para(p, "quiet"), "label": "fought alongside", "role": "other"}]}
    res = backfill.backfill_groups(json.loads(json.dumps(doc)), epub.read(bp), m := Groups(ties))
    assert res["added"] == 0 and res["dropped"]["dropped: not membership"] == 1 and m.checks == []
    for role, words in (("leader", "leads, and so belongs to,"), ("former member", "was a member of"), ("member", "is a member of")):
        ties = {"Ezra Pike": [lambda p, r=role: {"group": "keepers", "para": _para(p, "quiet"), "label": "Laerd of", "role": r}]}
        d = json.loads(json.dumps(doc))
        res = backfill.backfill_groups(d, epub.read(bp), m := Groups(ties))
        assert res["added"] == 1 and f"Ezra Pike {words} the Keepers" in m.checks[0][0]
        assert d["relations"][-1]["label"] == {"leader": "leader of", "former member": "former member of", "member": "member of"}[role]
        assert 'labelled "Laerd of"' in m.checks[0][0]                    # the model's phrase is only context for the check
    ties = {"Ezra Pike": [lambda p: {"group": "keepers", "para": _para(p, "quiet"), "label": "member of", "role": "friend"}]}
    assert backfill.backfill_groups(json.loads(json.dumps(doc)), epub.read(bp), Groups(ties))["dropped"]["dropped: not membership"] == 1


def test_a_kin_label_and_an_unoffered_group_are_dropped(with_group):
    path, doc, bp, tmp = with_group
    model = Groups({"Ezra Pike": [lambda pre: {"group": "keepers", "para": _para(pre, "quiet"), "label": "son of"},
                                  lambda pre: {"group": "nobody", "para": _para(pre, "quiet"), "label": "member of"},
                                  lambda pre: {"group": "keepers", "para": 99, "label": "member of"}]})
    res = backfill.backfill_groups(doc, epub.read(bp), model)
    assert res["added"] == 0 and res["changed"] is False
    assert res["dropped"]["dropped: family label, not membership"] == 1
    assert res["dropped"]["dropped: group not offered or paragraph invalid"] == 2
    assert model.checks == []                                 # none of them reached the check


def test_the_label_comes_from_the_role_not_the_models_words(with_group):
    path, doc, bp, tmp = with_group
    ties = {"Ezra Pike": [lambda p: {"group": "keepers", "para": _para(p, "quiet"), "role": "leader",
                                     "label": "proclaimed liathe, led the whole of it for a long time"}]}
    res = backfill.backfill_groups(doc, epub.read(bp), Groups(ties))
    assert res["added"] == 1 and doc["relations"][-1]["label"] == "leader of"


@pytest.mark.parametrize("label", ["daughter of", "wife of the Keepers", "servant of", "mother"])
def test_kin_labels(label):
    assert backfill.kin_label(label)


@pytest.mark.parametrize("label", ["member of", "a Gold", "pupil of", "Slytherin player", "High Abbot of"])
def test_membership_labels_pass(label):
    assert not backfill.kin_label(label)


def test_the_check_drops_an_unsupported_tie_and_a_later_one(with_group):
    path, doc, bp, tmp = with_group
    ties = {"Ezra Pike": [lambda pre: {"group": "keepers", "para": _para(pre, "quiet"), "label": "member of"}]}
    res = backfill.backfill_groups(json.loads(json.dumps(doc)), epub.read(bp), Groups(ties, unsupported=["member of"]))
    assert res["added"] == 0 and res["dropped"]["dropped: tie not in the text"] == 1
    res = backfill.backfill_groups(json.loads(json.dumps(doc)), epub.read(bp), Groups(ties, unsure=True))
    assert res["added"] == 0 and res["dropped"]["dropped: tie not in the text"] == 1                  # unsure is not enough for a tie
    res = backfill.backfill_groups(json.loads(json.dumps(doc)), epub.read(bp), Groups(ties, later=True))
    assert res["added"] == 0 and res["dropped"]["dropped: tie shown only after its paragraph"] == 1


def test_a_pair_that_is_already_tied_is_not_offered_again(with_group):
    path, doc, bp, tmp = with_group
    doc["relations"].append({"id": "the-lighthouse.rel.2", "src": "ezra-pike", "dst": "keepers", "label": "keeper of",
                             "from": "toc02.para01", "basis": "stated", "evidence": ["toc02.para01"]})
    items = backfill.plan_groups(doc, epub.read(bp))
    assert "ezra-pike" not in {i["eid"] for i in items}              # the only group is already his: nothing to ask


def test_group_cap_stops_and_no_group_means_no_call(with_group, indexed):
    path, doc, bp, tmp = with_group
    model = Groups({})
    res = backfill.backfill_groups(doc, epub.read(bp), model, price=(1000.0, 1000.0), cap=0.001)
    assert res["stopped"] and model.calls == []
    plain = json.loads(indexed[0].read_text())
    plain["entities"] = [e for e in plain["entities"] if e["type"] != "group"]
    assert backfill.plan_groups(plain, epub.read(bp)) == []


def test_a_kindless_tie_carries_the_groups_look_into_the_portrait_material():
    from tests.test_art import fresh, guild_doc, writer_calls
    bk, d = guild_doc()
    d["relations"] = [{"id": "rel1", "src": "oren", "dst": "crows", "label": "member of", "from": "a3", "basis": "stated", "evidence": ["a3"]}]
    il, t = fresh(d, bk)
    il.make_prompt(il.job("portrait", "oren", at="a11"))
    [w] = writer_calls(t)
    assert '<entry name="the Crows" type="group">A band of thieves.' in w and "kind" not in d["relations"][0]


def test_an_earlier_books_place_and_group_are_offered_with_prior(indexed):
    path, ix, bp, tmp = indexed
    doc, book = json.loads(path.read_text()), epub.read(bp)
    prior = [{"entities": [{"id": "harbour", "type": "place", "from": "x", "names": [{"value": "the harbour", "from": "x"}], "facets": []},
                           {"id": "guild", "type": "group", "from": "x", "names": [{"value": "the Guild", "from": "x"}], "facets": []}]}]
    it = next(i for i in backfill.plan(doc, book, prior) if i["event"]["from"] == "toc01.para01")
    assert ("harbour", ["the harbour"]) in it["places"]
    assert any(g == "guild" for i in backfill.plan_groups(doc, book, prior) for g, _ in i["groups"])


def test_the_match_fallback_sees_every_visible_non_place(indexed):
    path, ix, bp, tmp = indexed
    doc, book = json.loads(path.read_text()), epub.read(bp)
    doc["entities"] += [{"id": "hall", "type": "place", "from": "toc01.para01", "names": [{"value": "Hall", "kind": "primary", "from": "toc01.para01"}], "facets": []},
                        {"id": "mirrors", "type": "object", "from": "toc01.para01", "names": [{"value": "Hall of Mirrors", "kind": "primary", "from": "toc01.para01"}], "facets": []}]
    it = next(i for i in backfill.plan(doc, book) if i["event"]["from"] == "toc01.para01")
    assert backfill._match(doc, it, "Hall of Mirrors", None) is None            # the thing owns that name, not the place Hall
    assert backfill._match(doc, it, "the Hall", None) == "hall"


def test_an_offered_id_stands_only_when_the_checked_words_name_that_place(indexed):
    path, ix, bp, tmp = indexed
    doc, book = json.loads(path.read_text()), epub.read(bp)
    doc["entities"].append({"id": "village", "type": "place", "from": "toc01.para01",
                            "names": [{"value": "the village", "kind": "primary", "from": "toc01.para01"}], "facets": []})
    res = backfill.backfill(doc, book, Where({"lighthouse": ("the lighthouse", "village")}, lenient=True))
    st = _event(doc, "Alice arrives at the lighthouse.")["setting"]
    assert st == {"text": "the lighthouse", "place": "lighthouse"}              # the words win: linked by match_place
    assert res["linked_new"] == 1
    d2 = json.loads(path.read_text())
    backfill.backfill(d2, book, Where({"lighthouse": ("by the sea", "lighthouse")}, lenient=True))
    assert "place" not in _event(d2, "Alice arrives at the lighthouse.")["setting"]   # words that name no place: no link


def test_titles_and_articles_are_not_one_word_names(tmp_path):
    bp = make_epub(tmp_path / "h.epub", ch1=["Mr. Watson greeted The Holmes at the door of the house on the hill.",
                                              "Holmes said nothing to Mr. Watson about the visitor that day.",
                                              "Later Mr. Smith left the house on the hill without a word to anyone at all."])
    ent = lambda i, t, n: {"id": i, "type": t, "from": "a", "names": [{"value": n, "kind": "primary", "from": "a"}], "facets": []}  # noqa: E731
    doc = {"entities": [ent("holmes", "person", "Mr. The Holmes"), ent("watson", "person", "Dr. Watson"), ent("g", "group", "the Yard")],
           "relations": []}
    items = {i["eid"]: i for i in backfill.plan_groups(doc, epub.read(bp))}
    assert items["holmes"]["names"] == ["Mr. The Holmes", "Holmes"] and items["watson"]["names"] == ["Dr. Watson", "Watson"]
    assert len(items["holmes"]["seqs"]) == 2 and len(items["watson"]["seqs"]) == 2       # "Mr." and "The" alone name no one


def test_the_sample_fills_the_word_budget_and_keeps_first_and_last():
    class B:
        def __init__(self, n):
            self.blocks = [type("X", (), {"words": ["w"] * 50})() for _ in range(n)]
    book = B(200)
    got = backfill._sample(book, list(range(200)))
    assert len(got) * 50 <= backfill.PERSON_WORDS and len(got) * 50 > backfill.PERSON_WORDS - 50
    assert 0 in got and 199 in got and got == sorted(got)
    assert max(b - a for a, b in zip(got, got[1:])) < 60                  # spread over the book, not a cluster


def test_the_group_cap_is_checked_before_every_check(with_group):
    path, doc, bp, tmp = with_group
    doc["entities"].append({"id": "wardens", "type": "group", "from": "toc02.para01",
                            "names": [{"value": "the Wardens", "kind": "primary", "from": "toc02.para01"}], "facets": []})
    book = epub.read(bp)
    price = (0.5, 0.5)
    pike = next(i for i in backfill.plan_groups(doc, book) if i["eid"] == "ezra-pike")
    passage, _ = backfill._gwindow(pike, book)
    one_check = backfill._cost(backfill._tok(backfill.PERSON_WORDS + backfill.CHECK_WORDS + backfill.OVERHEAD_WORDS), backfill.CHECK_OUT_TOKENS, price)
    first = backfill._cost(backfill._tok(len(passage.split()) + len(backfill._gask(pike).split()) + backfill.SYSTEM_WORDS), backfill.OUT_TOKENS, price) + one_check
    # the fake bills 0.01 a call; the people asked before Pike tie nothing: room for Pike's ask and his first check, not his second
    n = [i["eid"] for i in backfill.plan_groups(doc, book)].index("ezra-pike")
    cap = max(0.01 * n + first, 0.01 * (n + 1) + one_check) + 0.001
    assert cap < 0.01 * (n + 2) + one_check
    ties = {"Ezra Pike": [lambda p: {"group": "keepers", "para": _para(p, "quiet"), "label": "member of"},
                          lambda p: {"group": "wardens", "para": _para(p, "quiet"), "label": "member of"}]}
    model = Groups(ties)
    res = backfill.backfill_groups(doc, book, model, price=price, cap=cap)
    assert res["stopped"] and len(model.asks) == n + 1 and len(model.checks) == 1   # Pike is asked; the second check never ran
    assert res["added"] == 1


def test_a_tie_the_checker_calls_a_moment_is_dropped(with_group):
    path, doc, bp, tmp = with_group
    ties = {"Ezra Pike": [lambda pre: {"group": "keepers", "para": _para(pre, "quiet"), "label": "member of"}]}
    res = backfill.backfill_groups(doc, epub.read(bp), Groups(ties, moments=True))
    assert res["added"] == 0 and res["dropped"]["dropped: an action, not a tie"] == 1


def _sections_book(sections):
    """sections: [(title or None, [paragraph...])]; None = text before the first toc entry."""
    from lorekeeper import text
    blocks, chapters = [], []
    for sp, (title, paras) in enumerate(sections):
        if title is not None:
            chapters.append(epub.Chapter(title, len(blocks)))
        for raw in paras:
            blocks.append(epub.Block(seq=len(blocks), spine=sp, words=text.words(raw), raw=raw))
    return type("B", (), {"blocks": blocks, "chapters": chapters, "path": None, "docs": None})()


LONG = "Ezra Pike of the Keepers " + "walked on through the wet and the dark " * 8      # over 60 words
STORY = ["The road was long and Ezra Pike walked it alone until the rain came down hard."] * 3


def _synthetic_book(head="Dramatis Personae"):
    return _sections_book([(head, [LONG]), ("Chapter I", STORY + ["filler " * 30])])


def _pike():
    return {"entities": [{"id": "ezra-pike", "type": "person", "from": "a1", "names": [{"value": "Ezra Pike", "from": "a1"}], "facets": []},
                         {"id": "keepers", "type": "group", "from": "a1", "names": [{"value": "the Keepers", "from": "a1"}], "facets": []}],
            "anchors": [], "events": [], "relations": []}


def test_a_cast_list_is_no_evidence_for_a_tie():
    items = backfill.plan_groups(_pike(), _synthetic_book())
    assert [i["eid"] for i in items] == ["ezra-pike"]
    assert 0 not in items[0]["seqs"] and items[0]["seqs"]      # the cast list's block is never sent
    assert 0 in backfill.not_story(_synthetic_book())


def test_a_prologue_before_the_first_chapter_is_story_and_is_sent():
    book = _synthetic_book("Prologue")
    assert backfill.not_story(book) == set()
    assert 0 in backfill.plan_groups(_pike(), book)[0]["seqs"]


def test_a_short_section_then_back_matter_title_then_chapter_one_leaves_chapter_one_story():
    book = _sections_book([("Epigraph", ["Short words."]), ("Excerpt from the next book", [LONG]), ("Chapter I", STORY + ["filler " * 30])])
    assert backfill.not_story(book) == {0, 1}        # the build's latch: nothing began before the excerpt; chapter one is story
    assert 2 in backfill.plan_groups(_pike(), book)[0]["seqs"]


def test_text_before_the_first_toc_entry_is_not_story():
    book = _sections_book([(None, [LONG]), ("Chapter I", STORY + ["filler " * 30])])
    assert backfill.not_story(book) == {0}
    assert 0 not in backfill.plan_groups(_pike(), book)[0]["seqs"]


def test_an_event_in_a_prologue_is_asked_and_one_in_a_cast_list_is_not():
    from lorekeeper import anchors, text
    for head, asked in (("Prologue", True), ("Dramatis Personae", False)):
        book = _synthetic_book(head)
        fp = text.fingerprint(book.blocks[0].words)
        doc = {"anchors": [{"id": "a0", "fp": fp, "seq": 0}], "entities": [],
               "events": [{"id": "e1", "summary": "Pike is sworn.", "from": "a0", "evidence": ["a0"]}]}
        assert anchors.resolve(doc["anchors"], book.blocks).get("a0") == 0
        assert bool(backfill.plan(doc, book)) is asked
