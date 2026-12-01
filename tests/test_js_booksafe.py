"""What the Book view takes out of an EPUB before foliate shows it (static/js/booksafe.js), run in Node: scripts, frames,
handlers and script URLs go, an ordinary chapter is unchanged and its blocks are counted the same."""
import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_booksafe_js():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_booksafe.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
