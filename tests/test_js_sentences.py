"""The Overview's recap preview (static/js/sentences.js), run in Node: no sentence ends on "Dr." or an initial."""
import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_sentences_js():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_sentences.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
