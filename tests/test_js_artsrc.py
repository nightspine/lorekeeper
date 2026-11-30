"""artsrc.js: picture URLs at the served widths, for set pictures and the style card routes."""

import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_picture_size_urls():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_artsrc.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
