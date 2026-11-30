"""A second build of the same edition through the web app keeps the first build's ids, so a hand edit made on the
first is put back by id on the second."""

import json
from pathlib import Path
import re

import pytest

pytest.importorskip("fastapi")

from .test_editor import doc_of, edit  # noqa: E402
from .test_web import client, upload, wait_for  # noqa: E402, F401


def build(client, book):
    job = client.post("/api/jobs", json={"book_id": book["id"], "config": {"chunk_words": 5000}}).json()
    done = wait_for(client, job["id"], {"done", "failed"})
    assert done["status"] == "done", done
    return done


def generated(client):
    return [i["key"] for i in client.get("/api/library").json()["indexes"] if i["source"] == "generated"]


def test_a_rebuild_keeps_the_ids_of_the_version_it_replaces(client, tmp_path):
    book = upload(client, tmp_path)
    build(client, book)
    (key,) = generated(client)
    # The first version as an earlier model run might have written it: another slug for the keeper, other counters.
    path = next((tmp_path / "data" / "indexes").glob("*.lore.json"))
    text = path.read_text().replace("ezra-pike", "pike-the-keeper")
    text = re.sub(r'\.ev\.(\d+)"', lambda m: f'.ev.{int(m.group(1)) + 40}"', text)
    path.write_text(text)
    first = doc_of(client, key)
    ev_ids = [e["id"] for e in first["events"]]
    assert "pike-the-keeper" in [e["id"] for e in first["entities"]] and all(int(i.rsplit(".", 1)[1]) > 40 for i in ev_ids)

    edit(client, key, op="edit-name", entity="pike-the-keeper", index=0, value="Ezra Pike the keeper")
    done = build(client, book)
    key2 = next(k for k in generated(client) if k != key)
    second = doc_of(client, key2)

    assert [e["id"] for e in second["entities"] if e["id"] == "pike-the-keeper"] == ["pike-the-keeper"]
    assert "ezra-pike" not in [e["id"] for e in second["entities"]]
    assert [e["id"] for e in second["events"]] == ev_ids          # the same events keep their ids, not ev.1, ev.2...
    assert all("ezra-pike" not in json.dumps(x) for x in (second["events"], second["relations"]))
    pike = next(e for e in second["entities"] if e["id"] == "pike-the-keeper")
    assert pike["names"][0]["value"] == "Ezra Pike the keeper"      # the hand edit, put back by id
    assert done["report"]["edits"] == {"applied": 1, "skipped": 0}


def first_version(client, tmp_path, rename="pike-the-keeper"):
    book = upload(client, tmp_path)
    build(client, book)
    (key,) = generated(client)
    path = next((tmp_path / "data" / "indexes").glob("*.lore.json"))
    path.write_text(path.read_text().replace("ezra-pike", rename))
    return book, key, path


def ids_of(client, key):
    return [e["id"] for e in doc_of(client, key)["entities"]]


def test_a_pair_marked_not_the_same_on_the_replaced_version_is_honoured(client, tmp_path):
    book, key, _ = first_version(client, tmp_path)
    # the person ruled the two ids apart on the version being replaced (a standalone book: its own key)
    assert client.post(f"/api/library/{key}/distinct", json={"a": "pike-the-keeper", "b": "ezra-pike"}).status_code == 200
    build(client, book)
    key2 = next(k for k in generated(client) if k != key)
    assert "pike-the-keeper" not in ids_of(client, key2) and "ezra-pike" in ids_of(client, key2)


def test_a_version_not_built_from_this_exact_text_is_never_the_previous_one(client, tmp_path):
    book, key, path = first_version(client, tmp_path)
    d = json.loads(path.read_text().replace("pike-the-keeper", "zzz-keeper"))
    d["editions"][0].pop("builtFrom")           # the catalog counts a missing flag as exact; stabilize does not
    d["provenance"]["updated"] = "2099-01-01T00:00:00Z"
    (path.parent / "newer.lore.json").write_text(json.dumps(d))     # newer, but not exact
    build(client, book)
    key3 = next(k for k in generated(client) if k not in (key, "generated--newer.lore"))
    assert "pike-the-keeper" in ids_of(client, key3) and "zzz-keeper" not in ids_of(client, key3)


def test_portraits_written_after_the_build_take_the_previous_ids(client, tmp_path, monkeypatch):
    from lorekeeper.web import jobs as jobs_mod
    book, key, path = first_version(client, tmp_path)
    d = json.loads(path.read_text())
    pike = next(e for e in d["entities"] if e["id"] == "pike-the-keeper")
    text = "Pike is a quiet lighthouse keeper with a grey beard and a weathered face."
    pike["facets"].append({"id": f"{d['id']}.pike-the-keeper.portrait-3", "kind": "profile", "from": pike["from"], "basis": "stated",
                           "evidence": [pike["from"]], "text": text})
    path.write_text(json.dumps(d))

    def fake_portraits(self, job, book_, prior, flag):    # the stage, without a model: one portrait, numbered from 1
        out = Path(job.output)
        doc = json.loads(out.read_text())
        e = next(x for x in doc["entities"] if x["id"] == "pike-the-keeper")
        e["facets"].append({"id": f"{doc['id']}.pike-the-keeper.portrait-1", "kind": "profile", "from": e["from"], "basis": "stated",
                            "evidence": [e["from"]], "text": text})
        out.write_text(json.dumps(doc))
        return {}
    monkeypatch.setattr(jobs_mod.JobManager, "_portraits", fake_portraits)
    build(client, book)
    key2 = next(k for k in generated(client) if k != key)
    e = next(x for x in doc_of(client, key2)["entities"] if x["id"] == "pike-the-keeper")
    assert [f["id"] for f in e["facets"] if ".portrait-" in f["id"]] == [f"{doc_of(client, key2)['id']}.pike-the-keeper.portrait-3"]
