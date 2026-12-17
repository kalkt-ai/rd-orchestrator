#!/usr/bin/env python3
"""Веб-интерфейс rd-orchestrator (v1.0, 2026): загрузка работы → проверка → отчёт.

Запуск:
    python scripts/gui.py                 # http://127.0.0.1:8080
    python scripts/gui.py --port 9090

Сценарий: пользователь выбирает PDF/DOCX/TXT (или вставляет текст), при желании
указывает провайдера/модель/ключ API (Cloud.ru / GigaChat / OpenAI), нажимает
«Проверить работу». Сервер извлекает текст, запускает оркестратор (РД + логика →
агрегация D4), показывает анимированный конвейер агентов (события задачи), вердикт,
замечания с якорями в тексте и пунктами РД; отчёт скачивается в PDF/JSON/HTML.
Опции: кэш ответов модели (в памяти) и перепроверка замечаний моделью.

Ключ API принимается только этим локальным сервером, в память задачи, на диск не
пишется. Режим dry-run работает без ключей (детерминированные агенты).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

from extract_text import extract_text
from history import HistoryStore
from jobs import JobQueue
from orchestrate import LLM_CACHE, orchestrate
from providers import CLOUDRU_BASE_URL, check_key, looks_like_cloudru_key, models_for, provider_choices
from report_pdf import build_pdf, report_html, report_json

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.yaml"
PORT_DEFAULT = 8080

PRESETS = {
    "good": "fixtures/report_good.txt",
    "mid": "fixtures/report_mid.txt",
    "bad": "fixtures/report_bad.txt",
}

QUEUE = JobQueue(max_jobs=50)

# Постоянное локальное хранилище (SQLite в logs/, см. config.yaml::history).
# None — хранилище ещё не открыто (создаётся лениво, чтобы импорт gui не трогал диск).
HISTORY: HistoryStore | None = None
_HISTORY_LOCK = threading.Lock()


def load_config() -> dict:
    with CONFIG_PATH.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


# --- история загрузок и журнал --------------------------------------------------

def get_history() -> HistoryStore:
    """Лениво открыть локальное хранилище истории и журнала (SQLite)."""
    global HISTORY
    if HISTORY is not None:
        return HISTORY
    with _HISTORY_LOCK:
        if HISTORY is None:
            cfg = load_config()
            h = cfg.get("history") if isinstance(cfg.get("history"), dict) else {}
            raw = os.getenv("RD_HISTORY_DB") or str(h.get("db_path") or "logs/history.db")
            if h.get("enabled", True) is False:
                path: str | Path = ":memory:"
            elif raw == ":memory:":
                path = ":memory:"
            else:
                p = Path(raw)
                path = p if p.is_absolute() else ROOT / p
            try:
                max_hist = int(h.get("max_entries", 200))
                max_jr = int(h.get("journal_max_entries", 2000))
            except (TypeError, ValueError):
                max_hist, max_jr = 200, 2000
            HISTORY = HistoryStore(path, max_history=max_hist, max_journal=max_jr)
    return HISTORY


def _journal(message: str, *, level: str = "info", source: str = "server",
             event: str = "", details: dict | None = None) -> int | None:
    """Записать событие в журнал; сбой журнала не должен ломать проверку."""
    try:
        return get_history().add_journal(message, level=level, source=source,
                                         event=event, details=details)
    except Exception:  # noqa: BLE001
        return None


def _int_param(qs: dict, name: str, default: int, lo: int, hi: int) -> int:
    try:
        value = int(str(qs.get(name, [default])[0]))
    except (TypeError, ValueError):
        value = default
    return max(lo, min(hi, value))


def _journal_pipeline_event(history_id: int | None, job_id: str, ev: dict) -> None:
    """Перевести событие конвейера в запись журнала (без текстов и ключей)."""
    if history_id is None:
        return
    try:
        t = str(ev.get("type") or "")
        details: dict = {"history_id": history_id, "job_id": job_id}
        if ev.get("agent"):
            details["agent"] = ev["agent"]
        agent = ev.get("agent")
        name = "Агент РД" if agent == "rd" else ("Агент логики" if agent == "logic" else "Агент")
        level, source, message = "info", "pipeline", ""

        if t == "orchestrator":
            source = "orchestrator"
            message = "Оркестратор: " + str(ev.get("message") or "подготовка")
            for key in ("provider", "model", "chars", "recheck", "cache_enabled"):
                if key in ev:
                    details[key] = ev[key]
        elif t == "extract_start":
            source = "upload"
            message = str(ev.get("message") or "Извлечение текста из файла")
        elif t == "extract_done":
            source = "upload"
            message = f"Текст готов: {ev.get('chars', 0)} символов, заголовков: {ev.get('headings', 0)}"
            details["chars"] = ev.get("chars", 0)
            details["headings"] = ev.get("headings", 0)
        elif t == "agent_start":
            source = "agent"
            mode = "облачная модель" if ev.get("mode") == "cloud" else "dry-run"
            message = f"{name}: запуск ({mode})"
            details["mode"] = ev.get("mode")
        elif t == "cache_hit":
            source = "cache"
            message = f"{name}: ответ взят из кэша (запрос к модели не потребовался)"
        elif t == "recheck_start":
            source = "agent"
            message = f"{name}: перепроверка замечаний (второй проход)"
        elif t == "recheck_done":
            source = "agent"
            confirmed = int(ev.get("confirmed") or 0)
            rejected = int(ev.get("rejected") or 0)
            message = f"{name}: перепроверка — подтверждено {confirmed}, отклонено {rejected}"
            details.update(confirmed=confirmed, rejected=rejected, mode=ev.get("mode"))
        elif t == "agent_warning":
            level, source = "warn", "agent"
            message = f"{name}: предупреждение — {ev.get('message') or ''}"
        elif t == "agent_error":
            level, source = "error", "agent"
            message = (f"{name}: ошибка модели — {ev.get('message') or 'ошибка'}"
                       + (" → офлайн-фолбэк" if ev.get("fallback") else ""))
            details["error"] = ev.get("message")
            details["fallback"] = bool(ev.get("fallback"))
        elif t == "agent_done":
            source = "agent" if not ev.get("cache_hit") else "cache"
            fallback = bool(ev.get("fallback"))
            status = ev.get("status")
            if fallback or status == "fail":
                level = "warn"
            message = (f"{name}: готово — {status}, балл {ev.get('score')}, "
                       f"замечаний {ev.get('defects', 0)}, {ev.get('duration_ms', 0)} мс")
            if ev.get("cache_hit"):
                message += " (из кэша)"
            if fallback:
                message += " (офлайн-фолбэк)"
            for key in ("status", "score", "defects", "duration_ms", "cache_hit", "fallback"):
                if key in ev:
                    details[key] = ev[key]
        elif t == "aggregate":
            source = "orchestrator"
            message = (f"Агрегация D4: {ev.get('status')}, балл {ev.get('total')} "
                       f"(порог {ev.get('threshold')})")
            for key in ("rule", "status", "total", "threshold"):
                if key in ev:
                    details[key] = ev[key]
        elif t == "report":
            source = "report"
            message = str(ev.get("message") or "Отчёт сформирован: PDF · JSON · HTML")
        else:
            return
        _journal(message, level=level, source=source, event=t, details=details)
    except Exception:  # noqa: BLE001 — журнал не должен ломать конвейер
        return


# --- HTML (SPA) ---------------------------------------------------------------

PAGE_PATH = Path(__file__).resolve().parent / "web_ui.html"
PAGE = PAGE_PATH.read_text(encoding="utf-8")


# --- multipart ----------------------------------------------------------------

def parse_multipart(raw: bytes, content_type: str) -> dict:
    """Разобрать multipart/form-data в {name: (filename, bytes)}."""
    fields: dict = {}
    if "boundary=" not in content_type:
        return fields
    boundary = content_type.split("boundary=", 1)[1].strip().strip('"').encode()
    for part in raw.split(b"--" + boundary):
        if b"Content-Disposition" not in part:
            continue
        head, _, body = part.partition(b"\r\n\r\n")
        if not _:
            continue
        body = body.rstrip(b"\r\n--")
        name_m = re.search(rb'name="([^"]*)"', head)
        file_m = re.search(rb'filename="([^"]*)"', head)
        if not name_m:
            continue
        name = name_m.group(1).decode("utf-8", "replace")
        filename = file_m.group(1).decode("utf-8", "replace") if file_m else None
        fields[name] = (filename, body)
    return fields


def text_field(fields: dict, name: str, default: str = "") -> str:
    item = fields.get(name)
    if not item:
        return default
    return item[1].decode("utf-8", "replace")


def truthy(value: str, default: bool = False) -> bool:
    if value is None:
        return default
    v = str(value).strip().lower()
    if v == "":
        return default
    return v in ("1", "true", "yes", "on", "да")


# --- задача проверки ----------------------------------------------------------

def make_job(body_text: str, upload_path: str | None, file_name: str,
             provider: str, model: str, api_key: str,
             recheck: bool = False, use_cache: bool = True,
             history_id: int | None = None, job_id: str = ""):
    """Собрать функцию задачи: извлечение -> оркестратор (события) -> отчёт."""

    def job(progress):
        base_emit = getattr(progress, "emit", None) or (lambda *a, **k: None)

        def emit(event=None, **fields):
            base_emit(event, **fields)
            if isinstance(event, dict):
                payload = {**event, **fields}
            else:
                payload = {"type": event, **fields} if event is not None else dict(fields)
            try:
                _journal_pipeline_event(history_id, job_id, payload)
            except Exception:  # noqa: BLE001
                pass

        progress("Извлечение текста", 8)
        emit("extract_start", message="Извлечение текста из файла")
        text = body_text
        structure = []
        if upload_path:
            extracted = extract_text(Path(upload_path))
            if "error" in extracted:
                raise RuntimeError(extracted["error"])
            text = extracted.get("text", "")
            structure = extracted.get("structure", [])
        if not text.strip():
            raise RuntimeError("текст работы пуст (не удалось извлечь содержимое)")
        emit("extract_done", chars=len(text), headings=len(structure),
             message="Текст извлечён")

        cfg = load_config()
        cloud = dict(cfg.get("cloud_ai") or {})
        actual_provider = provider
        if provider in ("gigachat", "cloud_ai"):
            if looks_like_cloudru_key(api_key):
                # ключ формата Cloud.ru (base64.hex): это Foundation Models, не OAuth GigaChat
                actual_provider = "cloudru"
                cloud["provider"] = "cloudru"
                cloud["base_url"] = CLOUDRU_BASE_URL
            else:
                cloud["provider"] = "gigachat"
        elif provider in ("cloudru", "cloud_ru"):
            actual_provider = "cloudru"
            cloud["provider"] = "cloudru"
            cloud["base_url"] = CLOUDRU_BASE_URL
        elif provider == "openai":
            cloud["provider"] = "openai"
        cfg["provider"] = actual_provider
        if model:
            cloud["model"] = model
        if api_key:
            cloud["api_key"] = api_key
        cfg["cloud_ai"] = cloud
        cfg["mode"] = "dry-run" if actual_provider == "dry-run" else "cloud_ai"
        cfg["recheck"] = bool(recheck)
        cache_cfg = dict(cfg.get("cache") or {}) if isinstance(cfg.get("cache"), dict) else {}
        cache_cfg["enabled"] = bool(use_cache)
        cfg["cache"] = cache_cfg

        def stage(label, pct):
            progress(label, 10 + int(pct * 0.8))

        result = orchestrate(text, cfg, report_path=file_name,
                             on_stage=stage, api_key=api_key or None, on_event=emit)
        result.setdefault("meta", {})["text_chars"] = len(text)
        result["meta"]["structure_headings"] = len(structure)
        progress("Формирование отчёта", 95)
        emit("report", message="Отчёт сформирован: PDF · JSON · HTML")
        model_used = str((result.get("meta") or {}).get("model") or cloud.get("model", ""))
        return {"result": result, "file": file_name,
                "provider": actual_provider, "model": model_used,
                "recheck": bool(recheck), "use_cache": bool(use_cache)}

    return job


# --- HTTP ---------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "rd-orchestrator/1.0"

    def log_message(self, fmt, *args):  # тихий лог
        pass

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload: dict) -> None:
        self._send(code, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    @staticmethod
    def _disposition(base: str, ext: str) -> str:
        """Content-Disposition с ASCII-запасным именем и RFC 5987 для кириллицы."""
        quoted = urllib.parse.quote(f"{base}{ext}", safe="")
        return f"attachment; filename=\"report{ext}\"; filename*=UTF-8''{quoted}"

    def _send_report(self, action: str, payload: dict) -> None:
        """Отдать отчёт (PDF/JSON/HTML) по сохранённому результату проверки."""
        result = payload.get("result") or {}
        fname = payload.get("file") or "report.txt"
        base = re.sub(r"[^\w\-.]+", "_", Path(fname).stem)[:60] or "report"
        provider = payload.get("provider", "")
        model = payload.get("model", "")
        if action == "report.json":
            body = report_json(result, fname, provider, model)
            self._send(200, body.encode("utf-8"), "application/json; charset=utf-8",
                       {"Content-Disposition": self._disposition(base, ".json")})
            return
        if action == "report.html":
            body = report_html(result, fname, provider, model)
            self._send(200, body.encode("utf-8"), "text/html; charset=utf-8")
            return
        if action == "report.pdf":
            out: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                    out = Path(tmp.name)
                build_pdf(result, out, fname, provider, model)
                data = out.read_bytes()
                self._send(200, data, "application/pdf",
                           {"Content-Disposition": self._disposition(base, ".pdf")})
            except Exception:  # noqa: BLE001 — fallback: печатный HTML
                body = report_html(result, fname, provider, model)
                self._send(200, body.encode("utf-8"), "text/html; charset=utf-8")
            finally:
                if out is not None:
                    out.unlink(missing_ok=True)
            return
        self._json(404, {"error": "unknown report format"})

    def do_GET(self):  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
            self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/api/health":
            payload: dict = {"ok": True, "version": "v1.1", **QUEUE.stats(),
                             "cache": LLM_CACHE.stats()}
            try:
                store = get_history()
                payload["history"] = store.history_stats()
                payload["journal"] = store.journal_stats()
            except Exception:  # noqa: BLE001 — история не должна ронять health
                payload["history"] = {"total": 0}
                payload["journal"] = {"total": 0}
            self._json(200, payload)
            return
        if path == "/api/cache":
            self._json(200, {"ok": True, **LLM_CACHE.stats()})
            return
        if path == "/api/config":
            cfg = load_config()
            default = str(cfg.get("provider") or "dry-run")
            if default not in ("dry-run", "cloudru", "gigachat", "openai"):
                default = "dry-run"
            cache_cfg = cfg.get("cache") if isinstance(cfg.get("cache"), dict) else {}
            self._json(200, {
                "providers": provider_choices(),
                "models": {p: models_for(p) for p in ("dry-run", "cloudru", "gigachat", "openai")},
                "default_provider": default,
                "server_key": bool(os.getenv("CLOUD_AI_API_KEY")),
                "recheck_default": bool(cfg.get("recheck", False)),
                "cache_enabled_default": bool(cache_cfg.get("enabled", True)),
                "cache": LLM_CACHE.stats(),
            })
            return
        if path.startswith("/api/preset/"):
            name = path.rsplit("/", 1)[-1]
            rel = PRESETS.get(name)
            if not rel:
                self._json(404, {"error": "unknown preset"})
                return
            file = ROOT / rel
            if not file.exists():
                self._json(404, {"error": "preset file missing"})
                return
            self._send(200, file.read_bytes(), "text/plain; charset=utf-8")
            return
        if path == "/api/history":
            try:
                qs = urllib.parse.parse_qs(parsed.query)
                limit = _int_param(qs, "limit", 100, 1, 500)
                offset = _int_param(qs, "offset", 0, 0, 1_000_000)
                status = (qs.get("status", [""])[0] or "").strip() or None
                if status and status.lower() == "all":
                    status = None
                q = (qs.get("q", [""])[0] or "").strip() or None
                data = get_history().list_history(limit=limit, offset=offset,
                                                  status=status, q=q)
                self._json(200, {"ok": True, **data})
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"ok": False, "error": str(exc)})
            return
        if path.startswith("/api/history/"):
            parts = [p for p in path.split("/") if p]
            try:
                history_id = int(parts[2])
                store = get_history()
            except (IndexError, ValueError):
                self._json(400, {"ok": False, "error": "bad history id"})
                return
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"ok": False, "error": str(exc)})
                return
            if len(parts) == 3:
                entry = store.get_history(history_id, include_payload=True)
                if not entry:
                    self._json(404, {"ok": False, "error": "history entry not found"})
                    return
                payload = entry.pop("payload", None)
                self._json(200, {"ok": True, "entry": entry, "payload": payload})
                return
            if len(parts) == 4 and parts[3] in ("report.json", "report.html", "report.pdf"):
                payload = store.get_report_payload(history_id)
                if not payload:
                    if not store.get_history(history_id, include_payload=False):
                        self._json(404, {"ok": False, "error": "history entry not found"})
                    else:
                        self._json(409, {"ok": False, "error": "отчёт по этой записи не сформирован"})
                    return
                if not payload.get("file"):
                    ent = store.get_history(history_id, include_payload=False)
                    payload["file"] = (ent or {}).get("file_name") or "report.txt"
                self._send_report(parts[3], payload)
                return
            self._json(404, {"ok": False, "error": "not found"})
            return
        if path == "/api/journal":
            try:
                qs = urllib.parse.parse_qs(parsed.query)
                limit = _int_param(qs, "limit", 200, 1, 2000)
                level = (qs.get("level", [""])[0] or "").strip().lower() or None
                if level == "all":
                    level = None
                if level and level not in ("info", "warn", "error"):
                    self._json(400, {"ok": False, "error": f"неизвестный уровень журнала: {level}"})
                    return
                q = (qs.get("q", [""])[0] or "").strip() or None
                since_id: int | None = None
                if "since_id" in qs and str(qs["since_id"][0]).strip() != "":
                    try:
                        since_id = int(str(qs["since_id"][0]))
                    except ValueError:
                        since_id = None
                res = get_history().journal_query(limit=limit, level=level, q=q,
                                                  since_id=since_id)
                self._json(200, {"ok": True, "entries": res["entries"],
                                 "count": len(res["entries"]), "matched": res["matched"],
                                 "total": res["total"], "max_id": res["max_id"],
                                 "counts": res["counts"], "levels": res["levels"]})
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"ok": False, "error": str(exc)})
            return
        if path == "/api/journal/download":
            try:
                qs = urllib.parse.parse_qs(parsed.query)
                fmt = (qs.get("format", ["log"])[0] or "log").strip().lower()
                if fmt not in ("log", "jsonl"):
                    fmt = "log"
                level = (qs.get("level", [""])[0] or "").strip().lower() or None
                if level not in ("info", "warn", "error"):
                    level = None
                q = (qs.get("q", [""])[0] or "").strip() or None
                body = get_history().export_journal(format=fmt, level=level, q=q)
                fname = ("rd-orchestrator-journal.jsonl" if fmt == "jsonl"
                         else "rd-orchestrator-journal.log")
                ctype = ("application/x-ndjson; charset=utf-8" if fmt == "jsonl"
                         else "text/plain; charset=utf-8")
                self._send(200, body.encode("utf-8"), ctype,
                           {"Content-Disposition": f"attachment; filename*=UTF-8''{fname}"})
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"ok": False, "error": str(exc)})
            return
        if path.startswith("/api/job/"):
            parts = [p for p in path.split("/") if p]
            job_id = parts[2] if len(parts) > 2 else ""
            job = QUEUE.get(job_id)
            if not job:
                self._json(404, {"error": "job not found"})
                return
            if len(parts) == 3:
                self._json(200, job)
                return
            action = parts[3]
            if job["state"] != "done" or not job.get("result"):
                self._json(409, {"error": "job is not finished"})
                return
            payload = job["result"]
            if action not in ("report.json", "report.html", "report.pdf"):
                self._json(404, {"error": "unknown report format"})
                return
            self._send_report(action, payload)
            return

        self._json(404, {"error": "not found"})

    def _test_key(self, raw: bytes, ctype: str) -> None:
        provider, model, api_key = "gigachat", "", ""
        try:
            data = json.loads(raw.decode("utf-8", "replace") or "{}")
            provider = str(data.get("provider") or "gigachat")
            model = str(data.get("model") or "")
            api_key = str(data.get("api_key") or "")
        except Exception:  # noqa: BLE001
            qs = urllib.parse.parse_qs(raw.decode("utf-8", "replace"))
            provider = qs.get("provider", ["gigachat"])[0]
            model = qs.get("model", [""])[0]
            api_key = qs.get("api_key", [""])[0]
        if provider == "dry-run":
            _journal("Проверка ключа (dry-run): ключ не требуется", source="provider",
                     event="key_checked", details={"provider": provider, "ok": True})
            self._json(200, {"ok": True, "detail": "оффлайн-режим: ключ не требуется"})
            return
        if provider not in ("gigachat", "cloud_ai", "cloudru", "openai"):
            _journal(f"Проверка ключа отклонена: неизвестный провайдер «{provider}»",
                     level="warn", source="provider", event="key_rejected",
                     details={"provider": provider, "ok": False, "error": "неизвестный провайдер"})
            self._json(400, {"ok": False, "error": f"неизвестный провайдер: {provider}"})
            return
        cfg = load_config()
        cloud = dict(cfg.get("cloud_ai") or {})
        if provider in ("cloudru", "cloud_ru") or (
                provider in ("gigachat", "cloud_ai") and looks_like_cloudru_key(api_key)):
            cloud["provider"] = "cloudru"
            cloud["base_url"] = CLOUDRU_BASE_URL
        elif provider in ("gigachat", "cloud_ai"):
            cloud["provider"] = "gigachat"
        else:
            cloud["provider"] = "openai"
        if model:
            cloud["model"] = model
        if api_key:
            cloud["api_key"] = api_key
        key_details = {"provider": provider, "model": model, "key_present": bool(api_key)}
        try:
            detail = check_key(cloud)
            _journal(f"Проверка ключа ({provider}{'/' + model if model else ''}): ключ принят — {detail}",
                     source="provider", event="key_checked",
                     details={**key_details, "ok": True, "detail": detail})
            self._json(200, {"ok": True, "detail": detail})
        except Exception as exc:  # noqa: BLE001
            _journal(f"Проверка ключа ({provider}{'/' + model if model else ''}): не принят — {exc}",
                     level="warn", source="provider", event="key_rejected",
                     details={**key_details, "ok": False, "error": str(exc)})
            self._json(400, {"ok": False, "error": str(exc)})

    def do_POST(self):  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        length = int(self.headers.get("content-length", 0))
        raw = self.rfile.read(length)
        ctype = self.headers.get("content-type", "")
        if parsed.path == "/api/test-key":
            try:
                self._test_key(raw, ctype)
            except Exception as exc:  # noqa: BLE001
                _journal(f"Проверка ключа: внутренняя ошибка — {exc}", level="error",
                         source="provider", event="key_error", details={"error": str(exc)})
                self._json(500, {"ok": False, "error": str(exc)})
            return
        if parsed.path == "/api/cache":
            cleared = LLM_CACHE.clear()
            _journal(f"Кэш ответов модели очищен: {cleared} записей", source="cache",
                     event="cache_cleared", details={"cleared": cleared,
                                                     "stats": LLM_CACHE.stats()})
            self._json(200, {"ok": True, "cleared": cleared, "stats": LLM_CACHE.stats()})
            return
        if parsed.path != "/api/check":
            self._json(404, {"error": "not found"})
            return

        try:
            source = "text"
            file_size: int | None = None
            if "multipart/form-data" in ctype:
                fields = parse_multipart(raw, ctype)
                text = text_field(fields, "text")
                provider = text_field(fields, "provider", "dry-run") or "dry-run"
                model = text_field(fields, "model")
                api_key = text_field(fields, "api_key")
                recheck = truthy(text_field(fields, "recheck", "0"))
                use_cache = truthy(text_field(fields, "use_cache", "1"), default=True)
                source = (text_field(fields, "source") or "").strip()[:40] or None
                upload = fields.get("file")
                file_name, upload_path = "", None
                if upload and upload[1]:
                    file_name = upload[0] or "upload.txt"
                    suffix = Path(file_name).suffix.lower() or ".txt"
                    if suffix not in (".pdf", ".docx", ".doc", ".txt"):
                        _journal(f"Загрузка отклонена: неподдерживаемый формат {suffix}",
                                 level="warn", source="upload", event="check_rejected",
                                 details={"reason": "unsupported_format", "suffix": suffix})
                        self._json(400, {"error": f"неподдерживаемый формат: {suffix}"})
                        return
                    file_size = len(upload[1])
                    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
                        tmp.write(upload[1])
                        upload_path = tmp.name
            else:
                qs = urllib.parse.parse_qs(raw.decode("utf-8", "replace"))
                text = qs.get("text", [""])[0]
                provider = qs.get("provider", ["dry-run"])[0] or "dry-run"
                model = qs.get("model", [""])[0]
                api_key = qs.get("api_key", [""])[0]
                recheck = truthy(qs.get("recheck", ["0"])[0])
                use_cache = truthy(qs.get("use_cache", ["1"])[0], default=True)
                source = (qs.get("source", [""])[0] or "").strip()[:40] or None
                file_name, upload_path = "", None

            if not source:
                source = "file" if upload_path else "text"
            if source.startswith("preset:"):
                if source.split(":", 1)[1] not in ("good", "mid", "bad"):
                    source = "text"
            elif source not in ("file", "text"):
                source = "file" if upload_path else "text"

            if not text.strip() and not upload_path:
                _journal("Запрос отклонён: нужен файл или текст работы", level="warn",
                         source="upload", event="check_rejected",
                         details={"reason": "empty_request"})
                self._json(400, {"error": "нужен файл или текст работы"})
                return
            if provider not in ("dry-run", "gigachat", "cloud_ai", "cloudru", "openai"):
                _journal(f"Запрос отклонён: неизвестный провайдер «{provider}»", level="warn",
                         source="upload", event="check_rejected",
                         details={"reason": "unknown_provider", "provider": provider})
                self._json(400, {"error": f"неизвестный провайдер: {provider}"})
                return

            job_id = uuid.uuid4().hex[:12]
            display_name = file_name
            if not display_name:
                if source.startswith("preset:"):
                    display_name = "Пример: " + source.split(":", 1)[1]
                else:
                    display_name = "Вставленный текст"
            text_source_chars = len(text) if (not upload_path and text) else None

            history_id: int | None = None
            try:
                history_id = get_history().add_history(
                    job_id=job_id, file_name=display_name, source=source,
                    file_size=file_size, provider=provider, model=model,
                    recheck=recheck, use_cache=use_cache,
                    text_chars=text_source_chars,
                )
            except Exception as exc:  # noqa: BLE001 — история не должна блокировать проверку
                _journal(f"Не удалось записать историю загрузки: {exc}", level="warn",
                         source="history", event="history_error", details={"error": str(exc)})

            src_label = {"file": "файл", "text": "текст"}.get(source, "пример " + source.split(":", 1)[-1])
            size_note = ""
            if file_size is not None:
                size_note = f", {file_size} байт"
            elif text_source_chars is not None:
                size_note = f", {text_source_chars} символов"
            _journal(
                f"Поступила работа: {display_name} ({src_label}{size_note}) · провайдер {provider}"
                + (" · ключ из формы" if api_key else ""),
                source="upload", event="upload_received",
                details={"history_id": history_id, "job_id": job_id,
                         "file_name": display_name, "source": source,
                         "file_size": file_size, "text_chars": text_source_chars,
                         "provider": provider, "model": model,
                         "recheck": recheck, "use_cache": use_cache,
                         "key_supplied": bool(api_key)},
            )

            job_fn = make_job(text, upload_path, file_name, provider, model, api_key,
                              recheck=recheck, use_cache=use_cache,
                              history_id=history_id, job_id=job_id)

            def tracked(progress, _job_fn=job_fn, _history_id=history_id, _job_id=job_id):
                if _history_id is not None:
                    try:
                        get_history().mark_running(_history_id)
                    except Exception:  # noqa: BLE001
                        pass
                    _journal(f"Проверка начата: {display_name} · провайдер {provider}",
                             source="job", event="job_started",
                             details={"history_id": _history_id, "job_id": _job_id,
                                      "file_name": display_name, "provider": provider,
                                      "model": model, "recheck": recheck,
                                      "use_cache": use_cache})
                t0 = time.perf_counter()
                try:
                    out = _job_fn(progress)
                except Exception as exc:  # noqa: BLE001
                    dur = int((time.perf_counter() - t0) * 1000)
                    if _history_id is not None:
                        try:
                            get_history().finish_history(_history_id, error=str(exc),
                                                         duration_ms=dur)
                        except Exception:  # noqa: BLE001
                            pass
                    _journal(f"Проверка не выполнена: {display_name} — {exc}",
                             level="error", source="job", event="job_error",
                             details={"history_id": _history_id, "job_id": _job_id,
                                      "file_name": display_name, "error": str(exc),
                                      "duration_ms": dur})
                    raise
                dur = int((time.perf_counter() - t0) * 1000)
                if _history_id is not None:
                    try:
                        get_history().finish_history(_history_id, payload=out,
                                                     duration_ms=dur)
                    except Exception as exc:  # noqa: BLE001
                        _journal(f"Не удалось обновить историю проверки: {exc}",
                                 level="warn", source="history", event="history_error",
                                 details={"history_id": _history_id, "error": str(exc)})
                result = out.get("result") or {}
                scores = result.get("scores") or {}
                findings = result.get("findings") or []
                meta = result.get("meta") or {}
                status = result.get("status") or "—"
                total = scores.get("total")
                dur_label = f"{dur} мс" if dur < 1000 else f"{dur / 1000:.1f} с"
                message = (f"Проверка завершена: {display_name} → {status}"
                           + (f", балл {total}" if total is not None else "")
                           + f", замечаний {len(findings)}, {dur_label}")
                _journal(message, source="job", event="job_done",
                         details={"history_id": _history_id, "job_id": _job_id,
                                  "file_name": display_name, "status": status,
                                  "scores": scores, "findings": len(findings),
                                  "duration_ms": dur, "provider": out.get("provider") or provider,
                                  "model": out.get("model") or meta.get("model") or model,
                                  "cache_hits": meta.get("cache_hits", 0),
                                  "partial": bool(result.get("partial"))})
                return out

            _journal(f"Задача поставлена в очередь: {display_name} · провайдер {provider}",
                     source="job", event="job_queued",
                     details={"history_id": history_id, "job_id": job_id,
                              "file_name": display_name, "provider": provider,
                              "recheck": recheck, "use_cache": use_cache})
            submitted_id = QUEUE.submit(tracked, meta={"file": file_name, "provider": provider,
                                                       "recheck": recheck, "use_cache": use_cache,
                                                       "history_id": history_id},
                                        job_id=job_id)
            self._json(200, {"job_id": submitted_id, "history_id": history_id})
        except Exception as exc:  # noqa: BLE001
            _journal(f"Не удалось поставить задачу: {exc}", level="error",
                     source="server", event="check_error", details={"error": str(exc)})
            self._json(500, {"error": str(exc)})

    def do_DELETE(self):  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            store = get_history()
            if path == "/api/history":
                cleared = store.clear_history()
                if cleared:
                    _journal(f"История загрузок очищена: {cleared} записей", source="history",
                             event="history_cleared", details={"cleared": cleared})
                self._json(200, {"ok": True, "cleared": cleared})
                return
            if path.startswith("/api/history/"):
                parts = [p for p in path.split("/") if p]
                try:
                    history_id = int(parts[2])
                except (IndexError, ValueError):
                    self._json(400, {"ok": False, "error": "bad history id"})
                    return
                entry = store.get_history(history_id, include_payload=False)
                if not entry:
                    self._json(404, {"ok": False, "error": "history entry not found"})
                    return
                store.delete_history(history_id)
                _journal(f"Запись истории #{history_id} удалена: {entry.get('file_name') or '—'}",
                         source="history", event="history_deleted",
                         details={"history_id": history_id, "file_name": entry.get("file_name")})
                self._json(200, {"ok": True, "deleted": 1, "id": history_id})
                return
            if path == "/api/journal":
                cleared = store.clear_journal()
                self._json(200, {"ok": True, "cleared": cleared})
                return
            self._json(404, {"ok": False, "error": "not found"})
        except Exception as exc:  # noqa: BLE001
            self._json(500, {"ok": False, "error": str(exc)})


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="gui", description="Веб-интерфейс rd-orchestrator")
    parser.add_argument("--port", type=int, default=PORT_DEFAULT)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args(argv)

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    try:
        store = get_history()
        recovered = store.recover_unfinished()
        store.add_journal(
            f"Сервер запущен: http://{args.host}:{args.port}",
            source="server", event="server_start",
            details={"host": args.host, "port": args.port, "pid": os.getpid(),
                     "recovered": recovered},
        )
    except Exception as exc:  # noqa: BLE001 — GUI работает и без журнала
        print(f"Предупреждение: история/журнал недоступны: {exc}")
    print(f"rd-orchestrator GUI: http://{args.host}:{args.port}  (dry-run / Cloud.ru / GigaChat / OpenAI; Ctrl+C — выход)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        _journal("Сервер остановлен", source="server", event="server_stop",
                 details={"pid": os.getpid()})
        print("\nОстановлено.")
        return 0
    finally:
        try:
            server.server_close()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
