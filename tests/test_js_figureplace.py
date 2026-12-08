"""Pictures in the text stay in their own chapter, in both views (figureplan.js, bookfigures.js, keymoments.js), run in Node
on The Devils' chapter map."""
import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_figureplace_js():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_figureplace.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
