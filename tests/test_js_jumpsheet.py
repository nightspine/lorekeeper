"""jumpsheet.js: opening Jump and pressing Enter never moves the reader."""

import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_jump_sheet_never_moves_on_a_stray_enter():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_jumpsheet.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
