"""Общие фикстуры тестов: изоляция локальной истории и журнала.

Каждый тест получает собственный временный SQLite-файл (в tmp_path), поэтому
`bash scripts/test.sh` не создаёт и не читает `logs/history.db` в репозитории.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))


@pytest.fixture(autouse=True)
def history_store(tmp_path, monkeypatch):
    import gui
    from history import HistoryStore

    store = HistoryStore(tmp_path / "history.db")
    monkeypatch.setattr(gui, "HISTORY", store, raising=False)
    yield store
    store.close()
