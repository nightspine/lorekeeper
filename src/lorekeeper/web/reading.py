"""Where each signed-in user is in each index, as the Reader last reported it (`PUT /api/library/{key}/reading`).

A hint for gating only (SPEC §7.5): it never moves the Reader and Book Orbit's position still drives it. One JSON file,
`lorekeeper-data/reading.json`, mode 0600, written atomically like `secrets.py`:
`{"users": {name: {indexKey: {"p": 0..1, "finished": [book key | "all"], "at": epoch seconds}}}}`.
With sign-in off every request is the one shared user.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

MAX_PER_USER = 500          # the oldest entries go past this
MAX_FINISHED = 100


class Readings:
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
    def clean(entry) -> dict | None:
        """One stored entry as `{p, finished, at}`, or None when it is not well formed."""
        if not isinstance(entry, dict):
            return None
        p, fin, at = entry.get("p"), entry.get("finished"), entry.get("at")
        if isinstance(p, bool) or not isinstance(p, (int, float)) or not 0 <= p <= 1:
            return None
        if not isinstance(fin, list) or not all(isinstance(x, str) for x in fin):
            fin = []
        return {"p": float(p), "finished": fin[:MAX_FINISHED],
                "at": at if isinstance(at, (int, float)) and not isinstance(at, bool) else 0}

    def any(self, user: str) -> bool:
        return bool(self._read()["users"].get(user))

    def get(self, user: str, key: str) -> dict | None:
        return self.clean((self._read()["users"].get(user) or {}).get(key))

    def newest(self, user: str, keys) -> dict | None:
        """The most recently reported entry among `keys` (the index keys of one book or edition)."""
        best = None
        mine = self._read()["users"].get(user) or {}
        for k in keys:
            e = self.clean(mine.get(k))
            if e and (best is None or e["at"] > best["at"]):
                best = e
        return best

    def put(self, user: str, key: str, p: float, finished: list[str]) -> dict:
        entry = {"p": float(p), "finished": list(dict.fromkeys(finished))[:MAX_FINISHED], "at": round(time.time(), 3)}
        with self._lock:
            data = self._read()
            mine = data["users"].setdefault(user, {})
            mine[key] = entry
            if len(mine) > MAX_PER_USER:
                for old in sorted(mine, key=lambda k: (mine[k] or {}).get("at", 0))[:len(mine) - MAX_PER_USER]:
                    del mine[old]
            self._write(data)
        return entry

    def forget(self, key: str) -> None:
        """Drop every user's entry for an index that left the library."""
        with self._lock:
            data = self._read()
            changed = False
            for mine in data["users"].values():
                if isinstance(mine, dict) and key in mine:
                    del mine[key]
                    changed = True
            if changed:
                self._write(data)
