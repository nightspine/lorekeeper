"""The vendored foliate-js (static/vendor/foliate) is upstream's files unchanged: every file has its sha256 in
checksums.json, and nothing is there that the list does not name. Run this file with --write after an update."""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIR = ROOT / "src/lorekeeper/web/static/vendor/foliate"
LIST = DIR / "checksums.json"


def _files():
    return sorted(str(p.relative_to(DIR)) for p in DIR.rglob("*") if p.is_file() and p != LIST)


def _sha(name):
    return hashlib.sha256((DIR / name).read_bytes()).hexdigest()


def test_vendored_foliate_matches_checksums():
    want = json.loads(LIST.read_text())["files"]
    assert sorted(want) == _files(), "a vendored file was added or removed without updating checksums.json"
    for name, sha in want.items():
        assert _sha(name) == sha, f"{name} changed without its checksum"


def test_vendored_foliate_has_licences_and_commit():
    for name in ("LICENSE", "vendor/zip.LICENSE", "README.md"):
        assert (DIR / name).is_file()
    assert "MIT License" in (DIR / "LICENSE").read_text()
    assert "78914aef4466eb960965702401634c2cb348e9b1" in (DIR / "README.md").read_text()
    assert json.loads(LIST.read_text())["commit"] in (DIR / "README.md").read_text()


if __name__ == "__main__" and "--write" in sys.argv:
    commit = json.loads(LIST.read_text())["commit"] if LIST.exists() else ""
    LIST.write_text(json.dumps({"upstream": "https://github.com/johnfactotum/foliate-js", "commit": commit,
                                "files": {f: _sha(f) for f in _files()}}, indent=2) + "\n")
