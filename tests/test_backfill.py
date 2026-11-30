"""backfill-settings with a scripted model: no setting past what the passage supports, nothing else touched."""
import json
import re

import pytest

from lorekeeper import backfill, cli, epub, generate
from lorekeeper.llm import Usage
from tests.test_generate import FakeLLM, _run, book_path, make_epub  # noqa: F401


class Where:
    """Answers the ask with a scripted place per event summary, and the fact-check with a scripted verdict."""
    name = "fake"

    def __init__(self, wheres, unsupported=()):
        self.wheres, self.unsupported, self.calls = wheres, unsupported, []
        self.usage = Usage()

    def complete(self, system, prompt, schema, prefix=None):
        self.calls.append(prompt)
        self.usage.calls += 1
        self.usage.cost_usd += 0.01
        if "verdicts" in schema.get("properties", {}):
            lines = [l for l in prompt.splitlines() if "(setting" in l]
            return {"verdicts": [{"id": l.split(":")[0], "verdict": "unsupported" if any(u in l for u in self.unsupported) else "supported",
                                  "because": "x"} for l in lines], "later": [], "moments": []}
        events = re.findall(r"^(\d+)\. \(about paragraph \d+\) (.*)$", prompt, re.M)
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
    model = Where({"lighthouse": "inside the lighthouse", "hidden letter": "the Cellar of Atlantis"})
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
    model = Where({"lighthouse": "the lighthouse", "hidden letter": "the lighthouse"}, unsupported=["hidden letter"])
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
