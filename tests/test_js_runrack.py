"""The Runs page's cards and monitor rack (static/js/runrack.js) in Node: numbers about a run, lamps, a track that never
passes what is done."""
import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_runrack_js():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_runrack.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
