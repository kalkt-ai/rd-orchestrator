"""Локальная история проверок (SQLite, только stdlib).

Хранилище переживает перезапуск GUI: файл по умолчанию `logs/history.db`
(каталог `logs/` в `.gitignore`). В историю пишутся только метаданные проверки
и её результат (для повторной выгрузки PDF/JSON/HTML); исходный текст работы
не сохраняется. Ключи API не пишутся в историю, имена файлов и ошибки
проходят маскирование секретов.

Ограничение размера: последние `max_history` проверок (старые вытесняются
автоматически).
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SEVERITIES = ("critical", "major", "minor", "info")
MAX_MESSAGE = 1200

# Порядок важен: сначала ключ формата Cloud.ru (base64.hex), потом заголовки,
# присваивания секретов и длинные base64-строки (ключи GigaChat и т.п.).
_SECRET_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"[A-Za-z0-9+/=_-]{16,}\.[0-9a-fA-F]{16,}"),
    re.compile(r"(?i)\b(?:bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(
        r"(?i)\b(api[_-]?key|apikey|authorization|access[_-]?token|refresh[_-]?token|"
        r"token|secret|password|client[_-]?secret)\b\s*[:=]\s*(?:(?:bearer|basic)\s+)?[^\s,;]+"
    ),
    re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{40,}={0,2}(?![A-Za-z0-9+/=])"),
)


def redact(text: Any) -> str:
    """Заменить похожие на секреты фрагменты на «‹скрыто›»."""
    value = str(text if text is not None else "")

    def _assign(match: re.Match[str]) -> str:
        return match.group(1) + ": ‹скрыто›"

    for idx, pattern in enumerate(_SECRET_PATTERNS):
        if idx == 2:
            value = pattern.sub(_assign, value)
        else:
            value = pattern.sub("‹скрыто›", value)
    return value


def _clip(text: Any, limit: int) -> str:
    value = str(text if text is not None else "")
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 1)] + "…"


def _num(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class HistoryStore:
    """История проверок в SQLite-файле."""

    def __init__(self, path: "str | Path" = "logs/history.db",
                 max_history: int = 200) -> None:
        self.max_history = max(1, int(max_history))
        self._is_memory = str(path) == ":memory:"
        if self._is_memory:
            self.path: "str | Path" = ":memory:"
            db_path = ":memory:"
        else:
            p = Path(path)
            p.parent.mkdir(parents=True, exist_ok=True)
            self.path = p
            db_path = str(p)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False, timeout=10.0)
        self._conn.row_factory = sqlite3.Row
        self._closed = False
        with self._lock:
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._init_schema()
            self._prune_locked()
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                try:
                    self._conn.commit()
                finally:
                    self._conn.close()
                    self._closed = True

    # --- схема и обслуживание ---------------------------------------------------

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL,
                started_at REAL,
                finished_at REAL,
                status TEXT NOT NULL DEFAULT 'queued',
                file_name TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT 'text',
                file_size INTEGER,
                provider TEXT NOT NULL DEFAULT '',
                model TEXT NOT NULL DEFAULT '',
                recheck INTEGER NOT NULL DEFAULT 0,
                use_cache INTEGER NOT NULL DEFAULT 1,
                error TEXT,
                rd REAL,
                logic REAL,
                total REAL,
                findings_count INTEGER NOT NULL DEFAULT 0,
                critical_count INTEGER NOT NULL DEFAULT 0,
                major_count INTEGER NOT NULL DEFAULT 0,
                minor_count INTEGER NOT NULL DEFAULT 0,
                info_count INTEGER NOT NULL DEFAULT 0,
                cache_hits INTEGER NOT NULL DEFAULT 0,
                partial INTEGER NOT NULL DEFAULT 0,
                text_chars INTEGER,
                duration_ms INTEGER,
                logic_rules_name TEXT NOT NULL DEFAULT '',
                logic_rules_sha TEXT NOT NULL DEFAULT '',
                logic_rules_count INTEGER NOT NULL DEFAULT 0,
                result_json TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_history_created ON history(created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_history_status ON history(status);
            """
        )
        # миграция существующей БД (logs/history.db прошлых версий)
        cols = {str(r[1]) for r in self._conn.execute("PRAGMA table_info(history)").fetchall()}
        for col, ddl in (
            ("logic_rules_name", "TEXT NOT NULL DEFAULT ''"),
            ("logic_rules_sha", "TEXT NOT NULL DEFAULT ''"),
            ("logic_rules_count", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if col not in cols:
                self._conn.execute(f"ALTER TABLE history ADD COLUMN {col} {ddl}")

    def _prune_locked(self) -> None:
        if self.max_history > 0:
            self._conn.execute(
                "DELETE FROM history WHERE id NOT IN "
                "(SELECT id FROM history ORDER BY id DESC LIMIT ?)",
                (self.max_history,),
            )

    def recover_unfinished(self) -> int:
        """Пометить проверки, не завершённые до перезапуска сервера."""
        now = time.time()
        with self._lock:
            rows = self._conn.execute(
                "SELECT id FROM history WHERE status IN ('queued', 'running') ORDER BY id"
            ).fetchall()
            if not rows:
                return 0
            ids = [int(r["id"]) for r in rows]
            self._conn.execute(
                "UPDATE history SET status='error', error=?, finished_at=? "
                "WHERE status IN ('queued', 'running')",
                ("проверка прервана перезапуском сервера", now),
            )
            self._conn.commit()
        return len(ids)

    # --- история проверок -------------------------------------------------------

    def add_history(self, *, job_id: str = "", file_name: str = "", source: str = "text",
                    file_size: Optional[int] = None, provider: str = "", model: str = "",
                    recheck: bool = False, use_cache: bool = True,
                    text_chars: Optional[int] = None, status: str = "queued",
                    created_at: Optional[float] = None,
                    logic_rules_name: str = "", logic_rules_sha: str = "",
                    logic_rules_count: int = 0) -> int:
        now = time.time() if created_at is None else float(created_at)
        clean_name = _clip(redact(file_name), 255)
        clean_source = _clip(source, 40) or "text"
        clean_provider = _clip(redact(provider), 60)
        clean_model = _clip(redact(model), 160)
        clean_rules_name = _clip(redact(logic_rules_name), 255)
        clean_rules_sha = _clip(logic_rules_sha or "", 64)
        try:
            rules_count = max(0, int(logic_rules_count or 0))
        except (TypeError, ValueError):
            rules_count = 0
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO history (
                    job_id, created_at, status, file_name, source, file_size,
                    provider, model, recheck, use_cache, text_chars,
                    logic_rules_name, logic_rules_sha, logic_rules_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (str(job_id or ""), now, str(status or "queued"), clean_name, clean_source,
                 int(file_size) if file_size is not None else None,
                 clean_provider, clean_model, int(bool(recheck)), int(bool(use_cache)),
                 int(text_chars) if text_chars is not None else None,
                 clean_rules_name, clean_rules_sha, rules_count),
            )
            self._prune_locked()
            self._conn.commit()
            return int(cur.lastrowid)

    def mark_running(self, history_id: int) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE history SET status='running', "
                "started_at=COALESCE(started_at, ?) WHERE id=? AND status IN ('queued', 'running')",
                (time.time(), int(history_id)),
            )
            self._conn.commit()

    def finish_history(self, history_id: int, payload: Optional[Dict[str, Any]] = None,
                       error: Optional[str] = None,
                       duration_ms: Optional[int] = None) -> Optional[Dict[str, Any]]:
        now = time.time()
        hid = int(history_id)
        with self._lock:
            row = self._conn.execute("SELECT * FROM history WHERE id=?", (hid,)).fetchone()
            if not row:
                return None
            if duration_ms is None:
                started = row["started_at"]
                duration_ms = max(0, int((now - float(started)) * 1000)) if started else None
            if error is not None:
                self._conn.execute(
                    "UPDATE history SET status='error', error=?, finished_at=?, "
                    "duration_ms=? WHERE id=?",
                    (_clip(redact(str(error)), MAX_MESSAGE), now,
                     int(duration_ms) if duration_ms is not None else None, hid),
                )
                self._conn.commit()
                return self._history_entry_locked(hid)

            payload = payload if isinstance(payload, dict) else {}
            result = payload.get("result") if isinstance(payload.get("result"), dict) else {}
            meta = result.get("meta") if isinstance(result.get("meta"), dict) else {}
            scores = result.get("scores") if isinstance(result.get("scores"), dict) else {}
            findings = result.get("findings") if isinstance(result.get("findings"), list) else []
            sev = {name: 0 for name in SEVERITIES}
            for item in findings:
                if isinstance(item, dict):
                    key = str(item.get("severity") or "info").lower()
                    if key in sev:
                        sev[key] += 1
            status = str(result.get("status") or "error")
            provider = str(payload.get("provider") or meta.get("provider") or row["provider"] or "")
            model = str(payload.get("model") or meta.get("model") or row["model"] or "")
            cache_hits = int(meta.get("cache_hits") or 0)
            partial = int(bool(result.get("partial")))
            text_chars = meta.get("text_chars")
            if text_chars is not None:
                try:
                    text_chars = int(text_chars)
                except (TypeError, ValueError):
                    text_chars = None
            if text_chars is None:
                text_chars = row["text_chars"]
            logic_meta = meta.get("logic_rules") if isinstance(meta.get("logic_rules"), dict) else {}
            rules_name = str(logic_meta.get("name") or row["logic_rules_name"] or "")
            rules_sha = str(logic_meta.get("sha256") or row["logic_rules_sha"] or "")
            try:
                rules_count = int(logic_meta.get("criteria") or row["logic_rules_count"] or 0)
            except (TypeError, ValueError):
                rules_count = int(row["logic_rules_count"] or 0)
            try:
                result_json = json.dumps(payload, ensure_ascii=False, default=str)
            except Exception:  # noqa: BLE001 — результат всё равно фиксируем в истории
                result_json = None
            self._conn.execute(
                """
                UPDATE history SET status=?, finished_at=?, error=NULL,
                    provider=?, model=?, rd=?, logic=?, total=?,
                    findings_count=?, critical_count=?, major_count=?, minor_count=?, info_count=?,
                    cache_hits=?, partial=?, text_chars=?, duration_ms=?, result_json=?,
                    logic_rules_name=?, logic_rules_sha=?, logic_rules_count=?
                WHERE id=?
                """,
                (status, now, _clip(redact(provider), 60), _clip(redact(model), 160),
                 _num(scores.get("rd")), _num(scores.get("logic")), _num(scores.get("total")),
                 len(findings), sev["critical"], sev["major"], sev["minor"], sev["info"],
                 cache_hits, partial, text_chars,
                 int(duration_ms) if duration_ms is not None else None, result_json,
                 _clip(redact(rules_name), 255), _clip(rules_sha or "", 64),
                 max(0, rules_count), hid),
            )
            self._conn.commit()
            return self._history_entry_locked(hid)

    def _history_entry(self, row: sqlite3.Row, include_payload: bool = False) -> Dict[str, Any]:
        scores = None
        if row["rd"] is not None or row["logic"] is not None or row["total"] is not None:
            scores = {"rd": row["rd"], "logic": row["logic"], "total": row["total"]}
        entry: Dict[str, Any] = {
            "id": int(row["id"]),
            "job_id": row["job_id"] or "",
            "created_at": row["created_at"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "status": row["status"],
            "file_name": row["file_name"] or "",
            "source": row["source"] or "",
            "file_size": row["file_size"],
            "provider": row["provider"] or "",
            "model": row["model"] or "",
            "recheck": bool(row["recheck"]),
            "use_cache": bool(row["use_cache"]),
            "error": row["error"],
            "scores": scores,
            "findings_count": int(row["findings_count"] or 0),
            "severities": {
                "critical": int(row["critical_count"] or 0),
                "major": int(row["major_count"] or 0),
                "minor": int(row["minor_count"] or 0),
                "info": int(row["info_count"] or 0),
            },
            "cache_hits": int(row["cache_hits"] or 0),
            "partial": bool(row["partial"]),
            "text_chars": row["text_chars"],
            "duration_ms": row["duration_ms"],
            "logic_rules_name": row["logic_rules_name"] or "",
            "logic_rules_sha256": row["logic_rules_sha"] or "",
            "logic_rules_count": int(row["logic_rules_count"] or 0),
            "has_report": bool(row["result_json"]),
        }
        if include_payload:
            payload = None
            if row["result_json"]:
                try:
                    payload = json.loads(row["result_json"])
                except Exception:  # noqa: BLE001
                    payload = None
            entry["payload"] = payload
        return entry

    def _history_entry_locked(self, history_id: int,
                              include_payload: bool = False) -> Optional[Dict[str, Any]]:
        row = self._conn.execute("SELECT * FROM history WHERE id=?", (int(history_id),)).fetchone()
        return self._history_entry(row, include_payload) if row else None

    def get_history(self, history_id: int,
                    include_payload: bool = True) -> Optional[Dict[str, Any]]:
        with self._lock:
            return self._history_entry_locked(history_id, include_payload=include_payload)

    def get_report_payload(self, history_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT result_json FROM history WHERE id=?", (int(history_id),)
            ).fetchone()
        if not row or not row["result_json"]:
            return None
        try:
            payload = json.loads(row["result_json"])
        except Exception:  # noqa: BLE001
            return None
        return payload if isinstance(payload, dict) else None

    def list_history(self, limit: int = 50, offset: int = 0,
                     status: Optional[str] = None,
                     q: Optional[str] = None) -> Dict[str, Any]:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        needle = (q or "").strip().casefold()
        status_filter = (status or "").strip()
        with self._lock:
            rows = self._conn.execute("SELECT * FROM history ORDER BY id DESC").fetchall()
        entries = [self._history_entry(r) for r in rows]
        total_all = len(entries)
        if status_filter:
            entries = [e for e in entries if e["status"] == status_filter]
        if needle:
            def _match(entry: Dict[str, Any]) -> bool:
                hay = " ".join(str(entry.get(k) or "") for k in (
                    "file_name", "provider", "model", "status", "source", "error",
                    "job_id", "logic_rules_name",
                )).casefold()
                return needle in hay
            entries = [e for e in entries if _match(e)]
        total = len(entries)
        page = entries[offset: offset + limit]
        return {
            "entries": page,
            "total": total,
            "total_all": total_all,
            "limit": limit,
            "offset": offset,
            "stats": self.history_stats(),
        }

    def history_stats(self) -> Dict[str, Any]:
        with self._lock:
            total = int(self._conn.execute("SELECT COUNT(*) AS n FROM history").fetchone()["n"])
            rows = self._conn.execute(
                "SELECT status, COUNT(*) AS n FROM history GROUP BY status"
            ).fetchall()
            reports = int(self._conn.execute(
                "SELECT COUNT(*) AS n FROM history WHERE result_json IS NOT NULL"
            ).fetchone()["n"])
        return {
            "total": total,
            "with_report": reports,
            "by_status": {str(r["status"]): int(r["n"]) for r in rows},
        }

    def delete_history(self, history_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM history WHERE id=?", (int(history_id),))
            self._conn.commit()
            return bool(cur.rowcount)

    def clear_history(self) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM history")
            self._conn.commit()
            return int(cur.rowcount or 0)
