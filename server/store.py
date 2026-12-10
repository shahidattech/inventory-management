"""
Small JSON-file persistence for data the API writes at runtime (tasks, purchase orders, restock orders).

The read-only demo datasets in data/ are loaded once by mock_data.py and never modified.
Writable collections live in a separate state directory (default: server/state/, gitignored)
so that clicking around the UI never dirties tracked files in this public repo.

Set STATE_DIR to point somewhere else (tests use a temp directory).
"""

import json
import os
import tempfile
import threading
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
STATE_DIR = Path(os.environ.get("STATE_DIR", BASE_DIR / "state"))
SEED_DIR = BASE_DIR / "data"


class JsonCollection:
    """A list of dicts persisted to one JSON file.

    FastAPI runs sync endpoints in a thread pool, so every read-modify-write
    happens under a lock. Writes go to a temp file that is then renamed over the
    target, so a crash mid-write cannot leave a truncated file behind.
    """

    def __init__(self, filename: str, seed_filename: str | None = None):
        self.path = STATE_DIR / filename
        self._lock = threading.Lock()
        self._items = self._load(seed_filename)

    def _load(self, seed_filename):
        if self.path.exists():
            with open(self.path) as f:
                return json.load(f)
        # First run: start from the committed seed file if there is one.
        if seed_filename and (SEED_DIR / seed_filename).exists():
            with open(SEED_DIR / seed_filename) as f:
                return json.load(f)
        return []

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        with os.fdopen(fd, "w") as f:
            json.dump(self._items, f, indent=2)
        os.replace(tmp, self.path)

    def all(self) -> list:
        with self._lock:
            return [dict(item) for item in self._items]

    def find(self, **match) -> dict | None:
        with self._lock:
            for item in self._items:
                if all(item.get(k) == v for k, v in match.items()):
                    return dict(item)
        return None

    def insert(self, item: dict, at_start: bool = False) -> dict:
        with self._lock:
            if at_start:
                self._items.insert(0, item)
            else:
                self._items.append(item)
            self._save()
        return dict(item)

    def update(self, item_id: str, changes: dict) -> dict | None:
        with self._lock:
            for item in self._items:
                if item.get("id") == item_id:
                    item.update(changes)
                    self._save()
                    return dict(item)
        return None

    def delete(self, item_id: str) -> bool:
        with self._lock:
            before = len(self._items)
            self._items = [i for i in self._items if i.get("id") != item_id]
            if len(self._items) == before:
                return False
            self._save()
            return True

    def reset(self, items: list | None = None):
        """Replace the contents (used by tests)."""
        with self._lock:
            self._items = list(items or [])
            self._save()


tasks = JsonCollection("tasks.json")
purchase_orders = JsonCollection("purchase_orders.json", seed_filename="purchase_orders.json")
restock_orders = JsonCollection("restock_orders.json")
