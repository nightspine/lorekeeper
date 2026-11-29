"""The entry's "Where it comes up" chart (static/js/mentions.js), run in Node: it stops at the chapter being read."""
import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_mentions_js():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_mentions.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
