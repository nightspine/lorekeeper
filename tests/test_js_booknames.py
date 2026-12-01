"""The Book view's lit names (static/js/booknames.js), run in Node."""
import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_booknames_js():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_booknames.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
