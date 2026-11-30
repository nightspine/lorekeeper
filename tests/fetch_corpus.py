"""Fetch the corpus EPUBs listed in tests/corpus.json into corpus/ and check each one.

    uv run python tests/fetch_corpus.py [--dest corpus] [--tries 5]

A file already in place is only checked, so a warm CI cache never touches the network. A
download is tried at each URL in turn, with backoff between rounds. Each file must carry the
pinned text (its `textHash`, the edition the example indexes were built from): a known sha256 is
accepted at once, an unknown file with the same text is accepted with a warning (Gutenberg
rebuilds its EPUBs), and any other text fails, as does a book that cannot be fetched at all.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = Path(__file__).with_name("corpus.json")
TIMEOUT = 60


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def text_hash(path: Path) -> str | None:
    from lorekeeper import epub, text
    try:
        return text.text_hash(b.words for b in epub.blocks(path))
    except (zipfile.BadZipFile, KeyError, ValueError, OSError):
        return None


def check(path: Path, book: dict) -> tuple[bool, str]:
    """(usable, what to say)."""
    digest = sha256(path)
    if digest in book["sha256"]:
        return True, f"ok {book['path']} (sha256 {digest[:12]})"
    if not zipfile.is_zipfile(path):
        return False, f"{book['path']}: not an EPUB (a maintenance page or an error page?)"
    th = text_hash(path)
    if th == book["textHash"]:
        return True, (f"::warning::{book['path']}: a new file (sha256 {digest}) with the pinned text; "
                      f"add its sha256 to tests/corpus.json")
    return False, (f"{book['path']}: the text has changed (textHash {th}, pinned {book['textHash']}). "
                   "Gutenberg has revised this book, so the example indexes no longer match it.")


def fetch(book: dict, dest: Path, tries: int, wait: float) -> str:
    target = dest / book["path"]
    if target.exists():
        ok, msg = check(target, book)
        if ok:
            return msg
        if "text has changed" in msg:
            raise SystemExit(f"error: {msg}")
        target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    last = "no URL tried"
    for attempt in range(tries):
        if attempt:
            time.sleep(wait * 2 ** (attempt - 1))
        for url in book["urls"]:
            with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as tmp:
                part = Path(tmp.name)
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "lorekeeper-ci (corpus fetch)"})
                with urllib.request.urlopen(req, timeout=TIMEOUT) as r, part.open("wb") as f:
                    while chunk := r.read(1 << 20):
                        f.write(chunk)
                ok, msg = check(part, book)
                if ok:
                    part.replace(target)
                    return f"{msg} from {url}"
                if "text has changed" in msg:
                    raise SystemExit(f"error: {msg} ({url})")
                last = f"{msg} ({url})"
            except OSError as e:     # URLError, HTTPError, timeouts
                last = f"{url}: {e}"
            finally:
                part.unlink(missing_ok=True)
        print(f"retrying {book['path']} after: {last}", file=sys.stderr)
    raise SystemExit(f"error: could not fetch {book['path']} after {tries} rounds; last: {last}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dest", type=Path, default=ROOT / "corpus")
    ap.add_argument("--tries", type=int, default=5)
    ap.add_argument("--wait", type=float, default=10.0, help="seconds before the second round, doubled after")
    args = ap.parse_args(argv)
    for book in json.loads(MANIFEST.read_text())["books"]:
        print(fetch(book, args.dest, args.tries, args.wait))
    return 0


if __name__ == "__main__":
    sys.exit(main())
