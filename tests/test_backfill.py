"""backfill-settings with a scripted model: no setting past what the passage supports, nothing else touched."""
import json
import re

import pytest

from lorekeeper import backfill, cli, epub, generate
from lorekeeper.llm import Usage
from tests.test_generate import FakeLLM, _run, book_path, make_epub  # noqa: F401


class Where:
    """Answers the ask with a scripted place per event summary. The fact-check is faithful: a claim is supported
    only when its place is in the passage it was given (the prefix), unless `lenient`; `later` makes it add a
    later list; `unsupported` names claims to reject outright."""
    name = "fake"

    def __init__(self, wheres, unsupported=(), lenient=False, later=False):
        self.wheres, self.unsupported, self.lenient, self.later = wheres, unsupported, lenient, later
        self.calls, self.prefixes = [], []
        self.usage = Usage()

    def complete(self, system, prompt, schema, prefix=None):
        self.calls.append(prompt)
        self.prefixes.append(prefix)
        self.usage.calls += 1
        self.usage.cost_usd += 0.01
        if "verdicts" in schema.get("properties", {}):
            lines = [l for l in prompt.splitlines() if l.startswith("s0:")]
            def ok(l):
                place = l.split("happens in: ")[1].lower()
                place = place[4:] if place.startswith("the ") else place
                return not any(u in l for u in self.unsupported) and (self.lenient or place in (prefix or "").lower())
            return {"verdicts": [{"id": l.split(":")[0], "verdict": "supported" if ok(l) else "unsupported", "because": "x"} for l in lines],
                    "later": [{"id": l.split(":")[0], "p": 2} for l in lines] if self.later else [], "moments": []}
        events = re.findall(r"^Event (\d+): (.*)$", prompt, re.M)
        return {"events": [{"n": int(n), "where": next((w for k, w in self.wheres.items() if k in text), "none")}
                           for n, text in events]}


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


def test_settings_added_checked_linked_and_nothing_else_changes(indexed):
    path, ix, bp, tmp = indexed
    model = Where({"lighthouse": "inside the lighthouse", "hidden letter": "the Cellar of Atlantis"}, lenient=True)
    doc = json.loads(path.read_text())
    book = epub.read(bp)
    res = backfill.backfill(doc, book, model)
    by = {ev["summary"]: ev for ev in doc["events"]}
    assert by["Alice arrives at the lighthouse."]["setting"]["text"] == "the lighthouse"
    assert "setting" not in by["Alice finds a hidden letter."]                  # a word the book never used: dropped
    assert res["added"] == 1 and "dropped: setting names a word the book hasn't used" in res["dropped"]
    assert _skeleton(doc) == _skeleton(ix)                                       # ids, anchors, froms untouched


def test_a_place_the_checker_does_not_support_is_dropped(indexed):
    path, ix, bp, tmp = indexed
    model = Where({"lighthouse": "the lighthouse", "hidden letter": "the lighthouse"}, unsupported=["hidden letter"], lenient=True)
    doc = json.loads(path.read_text())
    res = backfill.backfill(doc, epub.read(bp), model)
    assert res["added"] == 1 and res["dropped"]["dropped: setting not in the text"] == 1


def test_a_place_entity_gets_linked(indexed):
    path, ix, bp, tmp = indexed
    doc = json.loads(path.read_text())
    res = backfill.backfill(doc, epub.read(bp), Where({"lighthouse": "the lighthouse"}))
    assert (res["linked_before"], res["linked_after"]) == (0, 1) and res["relink"]["settings"] == res["added"]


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


def test_dry_run_calls_and_writes_nothing(indexed, capsys):
    path, ix, bp, tmp = indexed
    before = path.read_text()
    rc = cli.main(["backfill-settings", str(path), "--epub", str(bp), "--dry-run", "--data", str(tmp / "nodata")])
    out = capsys.readouterr().out
    assert rc == 0 and "Nothing was called or written" in out and "to ask" in out
    assert path.read_text() == before and not path.with_name(path.name + ".bak").exists()


def test_the_command_refuses_a_running_job(indexed, capsys):
    path, ix, bp, tmp = indexed
    data = tmp / "data"
    (data / "jobs").mkdir(parents=True)
    (data / "jobs" / "j.json").write_text(json.dumps({"id": "j", "status": "queued", "output": f"a/{path.name}"}))
    assert cli.main(["backfill-settings", str(path), "--epub", str(bp), "--dry-run", "--data", str(data)]) == 1


def _event(doc, summary):
    return next(e for e in doc["events"] if e["summary"] == summary)


def test_a_place_shown_only_in_the_next_paragraph_is_dropped_and_never_sent(indexed):
    path, ix, bp, tmp = indexed
    doc = json.loads(path.read_text())
    # "the village" is in the paragraph after the first event's own, "the boat" after the third's.
    model = Where({"lighthouse": "the village", "Pike admits": "the boat"})
    res = backfill.backfill(doc, epub.read(bp), model)
    assert "setting" not in _event(doc, "Alice arrives at the lighthouse.") and "setting" not in _event(doc, "Pike admits Tom stayed.")
    assert res["added"] == 0
    sent = "\n".join(model.calls) + "\n".join(p or "" for p in model.prefixes)
    assert "vanished from the village" not in sent and "left by boat" not in sent      # nothing past an event is shown


def test_a_later_list_from_the_checker_drops_the_setting(indexed):
    path, ix, bp, tmp = indexed
    doc = json.loads(path.read_text())
    res = backfill.backfill(doc, epub.read(bp), Where({"lighthouse": "the lighthouse"}, lenient=True, later=True))
    assert res["added"] == 0 and res["dropped"]["dropped: setting shown only after its event"] >= 1


def test_a_place_that_is_in_another_events_text_gives_the_earlier_event_nothing(indexed):
    path, ix, bp, tmp = indexed
    doc = json.loads(path.read_text())
    # All three events sit in one batch; the model names the floorboards for the first one too (it is in the second's text).
    model = Where({"lighthouse": "the floorboards", "hidden letter": "the floorboards"})
    res = backfill.backfill(doc, epub.read(bp), model)
    assert "setting" not in _event(doc, "Alice arrives at the lighthouse.")
    assert _event(doc, "Alice finds a hidden letter.")["setting"]["text"] == "the floorboards"
    assert res["added"] == 1 and len(model.calls) == 3                      # one ask and a check for each place proposed


def test_a_capital_is_judged_on_the_events_own_window(indexed):
    path, ix, bp, tmp = indexed
    doc = json.loads(path.read_text())
    # The third event's window has no lowercase "lighthouse"... the second event's has none either, but the batch has.
    model = Where({"hidden letter": "Lighthouse"}, lenient=True)
    backfill.backfill(doc, epub.read(bp), model)
    assert _event(doc, "Alice finds a hidden letter.")["setting"]["text"] == "Lighthouse"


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


def test_the_command_refuses_another_edition(indexed, tmp_path, capsys):
    path, ix, bp, tmp = indexed
    other = make_epub(tmp_path / "other.epub", ch1=["A completely different first paragraph of some other book entirely."])
    assert cli.main(["backfill-settings", str(path), "--epub", str(other), "--dry-run", "--data", str(tmp / "d")]) == 1
    assert "not the edition" in capsys.readouterr().err
