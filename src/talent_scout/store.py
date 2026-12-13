"""Long-term memory: a LangGraph Store that survives between runs.

The agent compiles its graph with a store, and nodes read and write user
preferences through it. ``InMemoryStore`` alone loses everything when the
process exits, so ``JsonFileStore`` subclasses it and mirrors each write to a
JSON file. That keeps LangGraph's own Store API (namespaces, get/put/search)
while making preferences genuinely persistent across runs - which is the whole
point of the stretch goal.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from langgraph.store.memory import InMemoryStore

PREFERENCES_NAMESPACE = "preferences"


class JsonFileStore(InMemoryStore):
    """``InMemoryStore`` with a JSON file behind it."""

    def __init__(self, path: str | Path):
        super().__init__()
        self.path = Path(path)
        self._load()

    # -- persistence -------------------------------------------------------
    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            payload = json.loads(self.path.read_text())
        except (json.JSONDecodeError, OSError):
            return  # a corrupt store must never stop a run
        for namespace, items in payload.items():
            for key, value in items.items():
                super().put(tuple(namespace.split("|")), key, value)

    def _flush(self) -> None:
        payload: dict[str, dict[str, Any]] = {}
        for item in self.search(()):
            namespace = "|".join(item.namespace)
            payload.setdefault(namespace, {})[item.key] = item.value
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, default=str))
        tmp.replace(self.path)

    # -- BaseStore overrides ----------------------------------------------
    def put(self, namespace, key, value, index=None):  # type: ignore[override]
        super().put(namespace, key, value, index)
        self._flush()

    def delete(self, namespace, key):  # type: ignore[override]
        super().delete(namespace, key)
        self._flush()


def load_preferences(store, user_id: str) -> dict[str, Any]:
    """Read a user's remembered preferences. Never raises: a miss is just an empty dict."""
    if store is None:
        return {}
    try:
        item = store.get((PREFERENCES_NAMESPACE, user_id), "profile")
    except Exception:  # pragma: no cover - store backend issue
        return {}
    if item is None:
        return {}
    value = getattr(item, "value", None)
    return dict(value) if isinstance(value, dict) else {}


def save_preferences(store, user_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    """Merge ``updates`` into the stored profile and return the merged profile."""
    if store is None or not updates:
        return load_preferences(store, user_id)
    current = load_preferences(store, user_id)
    current.update({k: v for k, v in updates.items() if v is not None})
    try:
        store.put((PREFERENCES_NAMESPACE, user_id), "profile", current)
    except Exception:  # pragma: no cover - store backend issue
        return current
    return current
