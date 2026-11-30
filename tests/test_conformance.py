import re

import pytest
from jsonschema import Draft202012Validator

from lorekeeper import conformance, validate

from .conftest import ROOT

CASES = conformance.cases(ROOT / "conformance")


@pytest.mark.parametrize("path", CASES, ids=[p.stem for p in CASES])
def test_case(path):
    ok, expected, actual = conformance.check(path)
    assert actual == expected
    Draft202012Validator(validate.schema("view")).validate(actual)


def test_cases_exist():
    assert len(CASES) >= 10


SERVER = conformance.server_cases(ROOT / "conformance")


@pytest.mark.parametrize("path", SERVER, ids=[p.stem for p in SERVER])
def test_server_case(path):
    """SPEC §7.5: the server's port of the browser rules gives the same answers."""
    ok, expected, actual = conformance.check_server(path)
    if ok is None:
        pytest.skip("lorekeeper.shown is not there yet")
    assert actual == expected


def test_server_cases_cover_every_rule():
    import json
    rules = {json.loads(p.read_text())["rule"] for p in SERVER}
    assert rules == {"chapter-names", "masked-text", "art", "mentions-chart"}


def _reached(ch, case):
    """SPEC §7.4 on a case's own inputs: the chapter starts at or before the position (unknown: unread)."""
    at = case["at"]
    if at == "all":
        return True
    if not at:
        return False
    if "seq" in at:
        return ch["start"] <= at["seq"]
    total, chs = case.get("totalWords"), case["chapters"]
    if not total or any("words" not in x for x in chs):
        return False
    after = sum(x["words"] for x in chs[chs.index(ch):])
    return (total - after) / total <= at["p"] + 1e-9


def test_server_cases_name_no_unread_title():
    """Independent of any implementation: an expected chapter name past the position is never a title, and an
    expected mentions chart has no row past the position and no total."""
    import json
    for p in SERVER:
        c = json.loads(p.read_text())
        if c["rule"] == "chapter-names" and c["at"] != "all":
            titles = {ch["title"] for ch in c["chapters"]}
            for ch, name in zip(c["chapters"], c["expect"]):
                if name != ch["title"]:
                    assert name not in titles and not any(t in name for t in titles), (p.name, name)
        if c["rule"] == "masked-text" and c["at"] != "all":
            for ch in c["chapters"]:
                if len(ch["title"]) >= 3 and not _reached(ch, c):
                    word = re.compile(rf"(?<![^\W_]){re.escape(ch['title'])}(?![^\W_])", re.I)
                    assert not any(word.search(t) for t in c["expect"]), (p.name, ch["title"])
        if c["rule"] == "mentions-chart":
            assert set(c["expect"]) == {"chapters", "current"}, p.name
            starts = [ch["start"] for ch in c["chapters"] if ch["story"]]
            reached = sum(s <= c["seq"] for s in starts)
            assert all(r["n"] <= reached for r in c["expect"]["chapters"]), p.name
