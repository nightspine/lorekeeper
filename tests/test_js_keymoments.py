"""The Read tab's key moments (static/js/keymoments.js), run in Node: which visible events get a figure in the text, and
where a figure goes."""
import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_keymoments_js():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_keymoments.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
