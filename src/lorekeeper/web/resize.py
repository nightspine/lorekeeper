"""Resized WebP copies of pictures (`?w=`), for every route that serves one: the art sets, the person's reference
pictures, a book's style previews, saved style previews and style reference pictures.

A copy is derived data, made on the first request and kept under `lorekeeper-data/art-cache/`; deleting the folder is
always safe. When a copy cannot be made (Pillow missing, a file it cannot read) the original is served instead, never an
error, and the route marks that answer `no-cache`, since it is not what `?w=` names. `problem()` says once whether
Pillow imports, for the start-up warning and `GET /api/about`.
"""

from __future__ import annotations

import io
import logging
import threading
import uuid
from pathlib import Path

log = logging.getLogger(__name__)

WIDTHS = (160, 320, 640, 1280)   # the widths a picture is served at besides the original (`?w=`)
QUALITY = 78
WARNING = ("Pictures are served full size: Pillow is missing. "
           "Run uv sync --extra web, or pip install 'lorekeeper[web]'.")

_problem: list[str | None] = []      # memo of `problem()`: [] not checked yet
_locks: dict[Path, threading.Lock] = {}
_guard = threading.Lock()
_warned = False


def problem() -> str | None:
    """Why pictures cannot be resized here ("ModuleNotFoundError: No module named 'PIL'"), or None when they can. Checked
    once per process."""
    if not _problem:
        try:
            from PIL import Image, features  # noqa: F401
            why = None if features.check("webp") else "Pillow was built without WebP"
        except Exception as e:  # noqa: BLE001 - any failure to import means no copies
            why = f"{type(e).__name__}: {e}"
        _problem.append(why)
    return _problem[0]


def width_of(w: int | None, thumb: int | None = None) -> int | None:
    """The width asked for: `w`, else 320 for `thumb`, else None (the original). Raises ValueError for a width not served."""
    width = w if w is not None else (320 if thumb else None)
    if width is not None and width not in WIDTHS:
        raise ValueError(f"w must be one of {', '.join(map(str, WIDTHS))}")
    return width


def stamp(src: Path) -> str:
    """A short tag of a file's current bytes on disk (size and modification time), for copies of files that are replaced
    in place under the same name (previews, style pictures), so a copy of the old file is never served for the new one."""
    st = src.stat()
    return f"{st.st_size:x}-{st.st_mtime_ns:x}"


def copy(src: Path, dest: Path, width: int) -> Path:
    """`dest`, a WebP copy of `src` at `min(width, its width)`, made now unless it exists; `src` itself when no copy can
    be made. Callers check `src` (it must be a file the store lists) and choose `dest` under the cache."""
    if dest.is_file():
        return dest
    if problem() is not None:
        _warn(problem())
        return src
    with _guard:
        lock = _locks.setdefault(dest, threading.Lock())
    with lock:
        if dest.is_file():
            return dest
        try:
            from PIL import Image
            with Image.open(src) as im:
                im.load()
                if im.mode not in ("RGB", "RGBA"):
                    im = im.convert("RGBA" if "A" in im.getbands() or "transparency" in im.info else "RGB")
                if im.width > width:
                    im = im.resize((width, max(1, round(im.height * width / im.width))), Image.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, "WEBP", quality=QUALITY, method=2)
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(f"{dest.name}.{uuid.uuid4().hex}.tmp")
            tmp.write_bytes(buf.getvalue())
            tmp.replace(dest)
        except Exception as e:     # noqa: BLE001 - a file Pillow cannot read: serve the original
            _warn(f"{type(e).__name__}: {e}")
            return src
        finally:
            with _guard:
                _locks.pop(dest, None)
    return dest


def replace_copy(src: Path, folder: Path, prefix: str, width: int) -> Path:
    """`copy` for a file replaced in place: the copy is `<folder>/<prefix>.<stamp>.w<width>.webp`, and copies of the same
    prefix and width made from an older file are deleted when a new one is made."""
    dest = folder / f"{prefix}.{stamp(src)}.w{width}.webp"
    fresh = not dest.is_file()
    out = copy(src, dest, width)
    if fresh and out == dest:
        for old in folder.glob(f"{prefix}.*.w{width}.webp"):
            if old != dest and old.name.count(".") == dest.name.count("."):
                old.unlink(missing_ok=True)
    return out


def made(p: Path, width: int | None, cache: Path) -> bool:
    """Whether a route's answer is the copy `?w=` names (True), not the original standing in for it."""
    return bool(width) and p.is_relative_to(cache)


def _warn(why: str | None) -> None:
    global _warned
    if not _warned:
        _warned = True
        log.warning("cannot make resized pictures (%s); serving originals", why)
