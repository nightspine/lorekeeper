"""What a chapter may be called (static/js/chaptershown.js), run in Node: a chapter after the position by its number only."""
import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_chaptershown_js():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_chaptershown.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
