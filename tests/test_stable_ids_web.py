"""A second build of the same edition through the web app keeps the first build's ids, so a hand edit made on the
first is put back by id on the second."""

import json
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
