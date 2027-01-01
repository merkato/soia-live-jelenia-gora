"""Obszar obsługiwany przez aplikację: jeden zestaw danych, bez kont i logowania.

W `soia-live-2403` ten moduł obsługuje wiele obszarów; tu zostaje ten sam interfejs, żeby
pozostały kod był wspólny.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from .dataset import load_dataset
from .engine import Engine


def area_label(meta: dict[str, Any]) -> str:
    return meta.get("obszar") or f"powiat {meta['nazwa']}"


class Areas:
    """Silnik jednego obszaru, wczytywany przy pierwszym użyciu."""

    def __init__(self, root: Path):
        self.root = root
        self.meta = json.loads((root / "meta.json").read_text(encoding="utf-8"))
        self._engine: Engine | None = None
        self._lock = threading.Lock()

    def codes(self) -> list[str]:
        return [self.meta["teryt"]]

    def describe(self, code: str) -> dict[str, Any]:
        return {"code": code, "name": area_label(self.meta), "created": self.meta["created"]}

    def get(self, code: str) -> Engine | None:
        if code != self.meta["teryt"]:
            return None
        with self._lock:
            if self._engine is None:
                self._engine = Engine(load_dataset(self.root))
            return self._engine
