"""The person's own bookmarks in the Book view (`/api/library/{key}/bookmarks`).

One JSON file, `lorekeeper-data/bookmarks.json`, mode 0600, written atomically like `reading.py`:
`{"users": {name: {indexKey: [{"id", "seq", "cfi", "p", "note", "created"}]}}}`. With sign-in off every request is the one
shared user. A bookmark is the person's own: it never reaches an index, `/v0`, a share bundle or a registry.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

MAX_PER_INDEX = 500
MAX_PER_USER = 5000
NOTE_CHARS = 200
CFI_CHARS = 512


class BadBookmark(ValueError):
    """A refusal with a sentence for the person (422 `bad-bookmark`)."""


def clean_note(note) -> str:
    if note is None:
        return ""
    if not isinstance(note, str):
        raise BadBookmark("The note must be text.")
    note = re.sub(r"\s+", " ", note).strip()
    if len(note) > NOTE_CHARS:
        raise BadBookmark(f"A note can be at most {NOTE_CHARS} characters.")
    return note


def clean_new(body: dict, blocks: int) -> dict:
    """The fields of a new bookmark from a request body; `blocks` is the edition's block count."""
    seq, cfi, p = body.get("seq"), body.get("cfi"), body.get("p")
    if isinstance(seq, bool) or not isinstance(seq, int) or not 0 <= seq < blocks:
        raise BadBookmark("That place is not in this book.")
    if cfi is None:
        cfi = ""
    elif not isinstance(cfi, str) or len(cfi) > CFI_CHARS or (cfi and not cfi.startswith("epubcfi(")):
        raise BadBookmark("The page address is not valid.")
    if isinstance(p, bool) or not isinstance(p, (int, float)) or not 0 <= p <= 1:
        raise BadBookmark("The position must be a number from 0 to 1.")
    return {"seq": seq, "cfi": cfi, "p": float(p), "note": clean_note(body.get("note"))}


def _good(row) -> bool:
    return (isinstance(row, dict) and isinstance(row.get("id"), str) and isinstance(row.get("seq"), int)
            and not isinstance(row.get("seq"), bool))


class Bookmarks:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, json.JSONDecodeError):
            return {"users": {}}
        return data if isinstance(data, dict) and isinstance(data.get("users"), dict) else {"users": {}}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)

    @staticmethod
    def _rows(data: dict, user: str, key: str) -> list:
        mine = data["users"].get(user)
        rows = mine.get(key) if isinstance(mine, dict) else None
        return [r for r in rows if _good(r)] if isinstance(rows, list) else []

    def list(self, user: str, key: str) -> list[dict]:
        return sorted(self._rows(self._read(), user, key), key=lambda r: r.get("created", 0))

    def add(self, user: str, key: str, fields: dict) -> dict:
        with self._lock:
            data = self._read()
            mine = data["users"].setdefault(user, {})
            if not isinstance(mine, dict):
                mine = data["users"][user] = {}
            rows = self._rows(data, user, key)
            if len(rows) >= MAX_PER_INDEX:
                raise BadBookmark(f"A book can hold {MAX_PER_INDEX} bookmarks. Delete some first.")
            if sum(len(self._rows(data, user, k)) for k in mine) >= MAX_PER_USER:
                raise BadBookmark(f"You can keep {MAX_PER_USER} bookmarks in all. Delete some first.")
            ids = {r["id"] for r in rows}
            while True:
                bid = "b" + secrets.token_hex(4)
                if bid not in ids:
                    break
            row = {"id": bid, **fields, "created": round(time.time(), 3)}
            mine[key] = [*rows, row]
            self._write(data)
        return row

    def set_note(self, user: str, key: str, bid: str, note: str) -> dict | None:
        with self._lock:
            data = self._read()
            rows = self._rows(data, user, key)
            for r in rows:
                if r["id"] == bid:
                    r["note"] = note
                    data["users"][user][key] = rows
                    self._write(data)
                    return r
        return None

    def delete(self, user: str, key: str, bid: str) -> bool:
        with self._lock:
            data = self._read()
            rows = self._rows(data, user, key)
            kept = [r for r in rows if r["id"] != bid]
            if len(kept) == len(rows):
                return False
            if kept:
                data["users"][user][key] = kept
            else:
                del data["users"][user][key]
            self._write(data)
        return True

    def forget(self, key: str) -> None:
        """Drop every user's bookmarks for an index that left the library."""
        with self._lock:
            data = self._read()
            changed = False
            for mine in data["users"].values():
                if isinstance(mine, dict) and key in mine:
                    del mine[key]
                    changed = True
            if changed:
                self._write(data)
