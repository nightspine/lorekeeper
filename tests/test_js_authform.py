"""The change-password form (static/js/auth.js passwordForm) submitted in Node, with app.js and api.js stubbed."""
import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_authform_js():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_authform.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
