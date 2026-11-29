"""artclothes.js: the figure lines with clothes, the Fix form's clothes rows, and clothesIn against art.Illustrator.clothes_in."""

import json
import shutil
import subprocess

import pytest

from lorekeeper.art import Illustrator

from .conftest import ROOT

BODY = ("Figure A, a young woman in a grey travelling dress and a dark woollen cloak, stands at the cliff edge at dusk. "
        "Figure B, a tall old man in a long black coat buttoned to the throat, waits by the carriage, scarred hands bare.")
CASES = [
    ("a grey travelling dress and a cloak", BODY),
    ("a grey travel-dress", BODY),
    ("a white nightdress and bare feet", BODY),
    ("a long black coat", BODY),
    ("a long black coat, gloves and a top hat", BODY),
    ("woollen cloaks", BODY),
    ("the", BODY),
    ("plain working clothes of the period", BODY),
    ("a dark coat of the period", "Figure A in a dark coat."),
    ("Ãlvaro's embroidered doublet", "Figure A in an embroidered doublet."),
    ("chainmail and a surcoat", "Figure A in chain mail and a surcoat."),
    ("a nightshirt", "Figure A wakes in a night shirt."),
]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_clothes_lines_and_rows(tmp_path):
    vectors = [{"clothes": c, "text": t, "kept": Illustrator.clothes_in(c, t)} for c, t in CASES]
    assert {v["kept"] for v in vectors} == {True, False}
    path = tmp_path / "clothes.json"
    path.write_text(json.dumps(vectors))
    r = subprocess.run(["node", str(ROOT / "tests/js/run_artclothes.mjs"), str(path)], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "clothesIn matches" in r.stdout
