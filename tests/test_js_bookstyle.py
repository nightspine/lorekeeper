"""bookstyle.js: where a book's new-picture flows start, and the Picture style row's sentences."""

import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_book_style_helpers():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_bookstyle.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
