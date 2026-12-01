"""The Book view's mapping rules (static/js/bookmap.js), run in Node: which block a page is at, where a seq is, and
how unmapped sections, Book Orbit's line and the view's own moves are handled."""
import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_bookmap_js():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_bookmap.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
