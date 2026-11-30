import copy
import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "sherlock-holmes"
CORPUS = ROOT / "corpus"
# The corpus files CI fetches (tests/fetch_corpus.py); only these must be there under LOREKEEPER_REQUIRE_CORPUS.
FETCHED = {b["path"] for b in json.loads((Path(__file__).with_name("corpus.json")).read_text())["books"]}


def _load(name: str) -> dict:
    return json.loads((EXAMPLES / name).read_text())


@pytest.fixture
def scarlet() -> dict:
    return copy.deepcopy(_load("study-in-scarlet.json"))


@pytest.fixture
def four() -> dict:
    return copy.deepcopy(_load("sign-of-four.json"))


@pytest.fixture
def series() -> dict:
    return _load("series.json")


def corpus_epub(rel: str) -> Path:
    """EPUBs are downloaded, not committed (see README). Skip tests that need a missing one, unless
    LOREKEEPER_REQUIRE_CORPUS is set (CI sets it after fetching them), when a missing one fails."""
    path = CORPUS / rel
    if not path.exists():
        if os.environ.get("LOREKEEPER_REQUIRE_CORPUS") and rel in FETCHED:
            pytest.fail(f"corpus file {rel} is missing and LOREKEEPER_REQUIRE_CORPUS is set: "
                        "run uv run python tests/fetch_corpus.py")
        pytest.skip(f"corpus file {rel} not downloaded")
    return path
