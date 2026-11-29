"""artkind.js: an entry picture's frame and default shape by its type."""

import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_artkind_rules():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_artkind.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
