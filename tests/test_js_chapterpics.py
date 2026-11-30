"""chapterpics.js: the pictures a chapter row shows."""

import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_chapter_pictures():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_chapterpics.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
