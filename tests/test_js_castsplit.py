"""The Reader's "In this chapter" / "Met earlier" split (static/js/castsplit.js), run in Node: nothing past the position is listed."""
import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_castsplit_js():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_castsplit.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
