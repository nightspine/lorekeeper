"""The browser modules' import graph: every named import of a ./x.js module has its export (tests/js/run_imports.mjs).
A missing re-export stops the Reader loading in a browser, which no unit test of a single module notices."""

import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_every_named_import_has_its_export():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_imports.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
