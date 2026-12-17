"""Локальная история проверок и журнал событий (SQLite, только stdlib).

Хранилище переживает перезапуск GUI: файл по умолчанию `logs/history.db`
(каталог `logs/` в `.gitignore`). В историю пишутся только метаданные проверки
и её результат (для повторной выгрузки PDF/JSON/HTML); исходный текст работы
не сохраняется. Ключи API не пишутся ни в историю, ни в журнал; строки журнала
дополнительно проходят маскирование секретов.

Ограничения размера: последние `max_history` проверок и `max_journal` записей
журнала (старые вытесняются автоматически).
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

LEVELS = ("info", "warn", "error")
SEVERITIES = ("critical", "major", "minor", "info")
MAX_MESSAGE = 1200
MAX_DETAIL_STR = 600
MAX_DETAILS_JSON = 8000

SECRET_KEYS = {
    "api_key", "apikey", "api-key", "authorization", "access_token",
    "refresh_token", "token", "password", "secret", "client_secret", "key",
}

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


def _sanitize(value: Any, depth: int = 0) -> Any:
    """Рекурсивно убрать секреты из details и ограничить длину строк."""
    if depth > 6:
        return "…"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _clip(redact(value), MAX_DETAIL_STR)
    if isinstance(value, dict):
        out: Dict[str, Any] = {}
        for k, v in value.items():
            key = str(k)
            if key.strip().lower() in SECRET_KEYS:
                out[key] = "‹скрыто›"
            else:
                out[key] = _sanitize(v, depth + 1)
        return out
    if isinstance(value, (list, tuple, set)):
        return [_sanitize(v, depth + 1) for v in list(value)[:50]]
    return _clip(redact(value), MAX_DETAIL_STR)


def _num(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class HistoryStore:
    """История проверок и журнал событий в одном SQLite-файле."""

    def __init__(self, path: "str | Path" = "logs/history.db",
                 max_history: int = 200, max_journal: int = 2000) -> None:
        self.max_history = max(1, int(max_history))
        self.max_journal = max(1, int(max_journal))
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
                result_json TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_history_created ON history(created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_history_status ON history(status);

            CREATE TABLE IF NOT EXISTS journal (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                level TEXT NOT NULL DEFAULT 'info',
                source TEXT NOT NULL DEFAULT 'server',
                event TEXT NOT NULL DEFAULT '',
                message TEXT NOT NULL DEFAULT '',
                details_json TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_journal_ts ON journal(ts);
            CREATE INDEX IF NOT EXISTS idx_journal_level ON journal(level);
            """
        )

    def _prune_locked(self) -> None:
        if self.max_history > 0:
            self._conn.execute(
                "DELETE FROM history WHERE id NOT IN "
                "(SELECT id FROM history ORDER BY id DESC LIMIT ?)",
                (self.max_history,),
            )
        if self.max_journal > 0:
            self._conn.execute(
                "DELETE FROM journal WHERE id NOT IN "
                "(SELECT id FROM journal ORDER BY id DESC LIMIT ?)",
                (self.max_journal,),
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
        self.add_journal(
            f"После перезапуска прервано незавершённых проверок: {len(ids)}",
            level="warn", source="history", event="recover_interrupted",
            details={"count": len(ids), "history_ids": ids[:30]},
        )
        return len(ids)

    # --- история проверок -------------------------------------------------------

    def add_history(self, *, job_id: str = "", file_name: str = "", source: str = "text",
                    file_size: Optional[int] = None, provider: str = "", model: str = "",
                    recheck: bool = False, use_cache: bool = True,
                    text_chars: Optional[int] = None, status: str = "queued",
                    created_at: Optional[float] = None) -> int:
        now = time.time() if created_at is None else float(created_at)
        clean_name = _clip(redact(file_name), 255)
        clean_source = _clip(source, 40) or "text"
        clean_provider = _clip(provider, 60)
        clean_model = _clip(model, 160)
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO history (
                    job_id, created_at, status, file_name, source, file_size,
                    provider, model, recheck, use_cache, text_chars
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (str(job_id or ""), now, str(status or "queued"), clean_name, clean_source,
                 int(file_size) if file_size is not None else None,
                 clean_provider, clean_model, int(bool(recheck)), int(bool(use_cache)),
                 int(text_chars) if text_chars is not None else None),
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
            try:
                result_json = json.dumps(payload, ensure_ascii=False, default=str)
            except Exception:  # noqa: BLE001 — результат всё равно фиксируем в истории
                result_json = None
            self._conn.execute(
                """
                UPDATE history SET status=?, finished_at=?, error=NULL,
                    provider=?, model=?, rd=?, logic=?, total=?,
                    findings_count=?, critical_count=?, major_count=?, minor_count=?, info_count=?,
                    cache_hits=?, partial=?, text_chars=?, duration_ms=?, result_json=?
                WHERE id=?
                """,
                (status, now, _clip(provider, 60), _clip(model, 160),
                 _num(scores.get("rd")), _num(scores.get("logic")), _num(scores.get("total")),
                 len(findings), sev["critical"], sev["major"], sev["minor"], sev["info"],
                 cache_hits, partial, text_chars,
                 int(duration_ms) if duration_ms is not None else None, result_json, hid),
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
                    "job_id",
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

    # --- журнал событий ---------------------------------------------------------

    def add_journal(self, message: str, *, level: str = "info", source: str = "server",
                    event: str = "", details: Optional[Dict[str, Any]] = None,
                    ts: Optional[float] = None) -> int:
        lvl = str(level or "info").strip().lower()
        if lvl not in LEVELS:
            lvl = "info"
        safe_message = _clip(redact(message), MAX_MESSAGE)
        safe_details = _sanitize(details) if details else None
        details_json: Optional[str] = None
        if safe_details is not None:
            try:
                details_json = json.dumps(safe_details, ensure_ascii=False, default=str)
            except Exception:  # noqa: BLE001
                details_json = None
            if details_json and len(details_json) > MAX_DETAILS_JSON:
                details_json = json.dumps(
                    {"truncated": True, "keys": sorted(safe_details.keys())},
                    ensure_ascii=False,
                )
        now = time.time() if ts is None else float(ts)
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO journal (ts, level, source, event, message, details_json) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (now, lvl, _clip(source, 40) or "server", _clip(event, 60),
                 safe_message, details_json),
            )
            self._prune_locked()
            self._conn.commit()
            return int(cur.lastrowid)

    def _journal_entry(self, row: sqlite3.Row) -> Dict[str, Any]:
        details: Any = None
        if row["details_json"]:
            try:
                details = json.loads(row["details_json"])
            except Exception:  # noqa: BLE001
                details = None
        return {
            "id": int(row["id"]),
            "ts": row["ts"],
            "level": row["level"],
            "source": row["source"],
            "event": row["event"] or "",
            "message": row["message"] or "",
            "details": details,
        }

    def _journal_filtered_locked(self, level: Optional[str], q: Optional[str],
                                 since_id: Optional[int]) -> List[Dict[str, Any]]:
        rows = self._conn.execute("SELECT * FROM journal ORDER BY id ASC").fetchall()
        entries = [self._journal_entry(r) for r in rows]
        if since_id is not None:
            entries = [e for e in entries if e["id"] > int(since_id)]
        lvl = (level or "").strip().lower()
        if lvl in LEVELS:
            entries = [e for e in entries if e["level"] == lvl]
        needle = (q or "").strip().casefold()
        if needle:
            def _match(entry: Dict[str, Any]) -> bool:
                hay = " ".join((
                    str(entry.get("message") or ""),
                    str(entry.get("source") or ""),
                    str(entry.get("event") or ""),
                    json.dumps(entry.get("details"), ensure_ascii=False, default=str)
                    if entry.get("details") is not None else "",
                )).casefold()
                return needle in hay
            entries = [e for e in entries if _match(e)]
        return entries

    def list_journal(self, limit: int = 200, level: Optional[str] = None,
                     q: Optional[str] = None,
                     since_id: Optional[int] = None) -> List[Dict[str, Any]]:
        limit = max(1, min(int(limit), 5000))
        with self._lock:
            entries = self._journal_filtered_locked(level, q, since_id)
        if since_id is not None:
            return entries[:limit]
        return entries[-limit:]

    def journal_query(self, limit: int = 200, level: Optional[str] = None,
                      q: Optional[str] = None,
                      since_id: Optional[int] = None) -> Dict[str, Any]:
        limit = max(1, min(int(limit), 2000))
        with self._lock:
            entries = self._journal_filtered_locked(level, q, since_id)
            matched = len(entries)
            if since_id is not None:
                page = entries[:limit]
            else:
                page = entries[-limit:]
            stats = self._journal_stats_locked()
        return {"entries": page, "matched": matched, **stats}

    def _journal_stats_locked(self) -> Dict[str, Any]:
        total = int(self._conn.execute("SELECT COUNT(*) AS n FROM journal").fetchone()["n"])
        max_id = self._conn.execute("SELECT COALESCE(MAX(id), 0) AS m FROM journal").fetchone()["m"]
        rows = self._conn.execute(
            "SELECT level, COUNT(*) AS n FROM journal GROUP BY level"
        ).fetchall()
        return {
            "total": total,
            "max_id": int(max_id or 0),
            "counts": {str(r["level"]): int(r["n"]) for r in rows},
            "levels": list(LEVELS),
        }

    def journal_stats(self) -> Dict[str, Any]:
        with self._lock:
            return self._journal_stats_locked()

    def clear_journal(self) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM journal")
            self._conn.commit()
            return int(cur.rowcount or 0)

    def export_journal(self, format: str = "log", level: Optional[str] = None,
                       q: Optional[str] = None, limit: int = 5000) -> str:
        fmt = (format or "log").strip().lower()
        with self._lock:
            entries = self._journal_filtered_locked(level, q, None)
        if limit and limit > 0:
            entries = entries[-int(limit):]
        if fmt == "jsonl":
            return "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries)
        lines: List[str] = []
        for e in entries:
            try:
                stamp = datetime.fromtimestamp(float(e["ts"])).strftime("%Y-%m-%d %H:%M:%S")
            except Exception:  # noqa: BLE001
                stamp = "—"
            lvl = str(e.get("level") or "info").upper().ljust(5)
            src = str(e.get("source") or "")
            ev = str(e.get("event") or "")
            head = f"{stamp} [{lvl}] {src}/{ev}".rstrip("/")
            line = f"{head}: {e.get('message') or ''}"
            if e.get("details"):
                line += " | " + json.dumps(e["details"], ensure_ascii=False, default=str)
            lines.append(line)
        return "\n".join(lines) + ("\n" if lines else "")
