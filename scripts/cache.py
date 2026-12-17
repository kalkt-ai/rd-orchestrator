"""Потокобезопасный in-memory TTL/LRU-кэш (stdlib only).

Используется для ответов модели: одинаковый текст + модель + ключ + промпт
не отправляются повторно, экономится время и токены. На диск ничего не пишется.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, Optional


class TTLCache:
    def __init__(self, max_entries: int = 64, ttl_sec: float = 3600.0) -> None:
        self.max_entries = max(1, int(max_entries))
        self.ttl_sec = float(ttl_sec)
        self._data: "OrderedDict[str, tuple[float, Any]]" = OrderedDict()
        self._lock = threading.Lock()
        self._hits = 0
        self._misses = 0
        self._sets = 0

    def get(self, key: str) -> Optional[Any]:
        now = time.time()
        with self._lock:
            item = self._data.get(key)
            if item is None:
                self._misses += 1
                return None
            expires_at, value = item
            if expires_at <= now:
                self._data.pop(key, None)
                self._misses += 1
                return None
            self._data.move_to_end(key)
            self._hits += 1
            return value

    def set(self, key: str, value: Any) -> None:
        expires_at = time.time() + self.ttl_sec
        with self._lock:
            self._data[key] = (expires_at, value)
            self._data.move_to_end(key)
            self._sets += 1
            while len(self._data) > self.max_entries:
                self._data.popitem(last=False)

    def clear(self) -> int:
        with self._lock:
            n = len(self._data)
            self._data.clear()
            self._hits = self._misses = self._sets = 0
            return n

    def stats(self) -> Dict[str, Any]:
        now = time.time()
        with self._lock:
            alive = sum(1 for exp, _ in self._data.values() if exp > now)
            total = self._hits + self._misses
            return {
                "entries": alive,
                "max_entries": self.max_entries,
                "ttl_sec": self.ttl_sec,
                "hits": self._hits,
                "misses": self._misses,
                "sets": self._sets,
                "hit_rate": round(self._hits / total, 3) if total else 0.0,
            }


def make_key(*parts: Any) -> str:
    """Стабильный ключ кэша (sha256) из произвольных частей.

    Секреты (например, API-ключ) хэшируются вызывающим кодом до передачи сюда.
    """
    h = hashlib.sha256()
    for part in parts:
        h.update(str(part).encode("utf-8", "replace"))
        h.update(b"\x1f")
    return h.hexdigest()
