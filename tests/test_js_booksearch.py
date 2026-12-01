"""The Book view's booksearch rules (static/js/booksearch.js), run in Node."""
import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_booksearch_js():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_booksearch.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
