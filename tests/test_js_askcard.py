"""The Ask card (static/js/ask.js createAsk) built and driven in Node on a fake DOM: its scope line, source chips and
what it asks the server (see tests/js/run_askcard.mjs)."""
import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_askcard_js():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_askcard.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
