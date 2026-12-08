"""Home's hero track (static/js/homelit.js) shows only the person's own position, run in Node; and Home reads no chapter data."""
import shutil
import subprocess

import pytest

from .conftest import ROOT


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_homelit_js():
    r = subprocess.run(["node", str(ROOT / "tests/js/run_homelit.mjs")], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr


def test_home_reads_no_index_or_chapter_data():
    """Home and its hero draw from the Reading list and the catalog only: no gating, steps, chapter or art module is
    imported, so nothing past a position (a chapter name, a count, a picture) can reach the page."""
    import re

    src = (ROOT / "src/lorekeeper/web/static/js/home.js").read_text()
    imported = set(re.findall(r'from "\./([a-z]+)\.js"', src))
    assert imported <= {"api", "app", "build", "openversion", "reading", "homelit", "dom", "examplecard"}, imported
    assert "api.library(" in src and "readTitles" not in src
    for call in ("api.toc", "api.editions", "api.readChapter", "api.art", "api.index(", "api.view"):
        assert call not in src, call
