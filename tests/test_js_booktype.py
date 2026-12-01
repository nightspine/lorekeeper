"""booktype.js: the Book view's typography and theme rules."""

import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_book_type_rules():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_booktype.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
