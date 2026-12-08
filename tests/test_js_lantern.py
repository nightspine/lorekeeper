"""The Reader's lantern (static/js/lantern.js), run in Node: its words come only from what the position has reached."""
import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_lantern_js():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_lantern.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
