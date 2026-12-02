"""Home opens a book's default version (static/js/openversion.js), run in Node."""
import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_openversion_js():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_openversion.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
