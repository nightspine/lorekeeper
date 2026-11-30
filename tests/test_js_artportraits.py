"""artportraits.js: the pictures portraits a scene draws first gives a range while some looks are not checked."""

import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_portraits_first_words():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_artportraits.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
