"""The Runs page's numbers (static/js/runstats.js), run in Node: whole-run totals over attempts, the Started cell."""
import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_runstats_js():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_runstats.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
