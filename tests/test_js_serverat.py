"""serverat.js: the position query sent with the requests the server gates."""

import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_position_query():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_serverat.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
