"""Тесты новых компонентов v1.0: экстрактор, провайдеры, облачный фолбэк,
отчёты (HTML/PDF), очередь задач и HTTP-API веб-интерфейса.

Все тесты оффлайн: сеть/ключи не нужны (dry-run и локальный сервер на 127.0.0.1).
"""

import json
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from extract_text import extract_text  # noqa: E402
from jobs import JobQueue  # noqa: E402
from orchestrate import normalize_cloud_verdict, orchestrate  # noqa: E402
from providers import models_for, parse_json_object, provider_choices  # noqa: E402
from report_pdf import build_pdf, report_html, report_json  # noqa: E402

GOOD = (ROOT / "fixtures" / "report_good.txt").read_text(encoding="utf-8")


def _cfg(**overrides):
    base = {
        "weights": {"rd": 0.5, "logic": 0.5},
        "threshold": 0.7,
        "mode": "dry-run",
        "timeout_sec": 30,
        "retries": 1,
        "max_tokens_budget": 8000,
        "dry_run": {"force_unavailable": []},
        "cloud_ai": {"provider": "gigachat", "api_key": "", "model": "GigaChat"},
    }
    base.update(overrides)
    return base


# --- экстрактор -----------------------------------------------------------------

def test_extract_txt_returns_text_and_structure():
    out = extract_text(ROOT / "fixtures" / "report_good.txt")
    assert "error" not in out
    assert "Структура отчёта" in out["text"]
    levels = {h["level"] for h in out["structure"]}
    assert 1 in levels and 2 in levels
    assert all(h["type"] == "heading" for h in out["structure"])


def test_extract_missing_file_returns_error(tmp_path):
    out = extract_text(tmp_path / "nope.txt")
    assert "error" in out


def test_extract_unknown_binary_returns_error(tmp_path):
    bad = tmp_path / "broken.pdf"
    bad.write_bytes(b"not a real pdf")
    out = extract_text(bad)
    assert "error" in out


# --- провайдеры -----------------------------------------------------------------

def test_parse_json_object_plain_and_fenced():
    assert parse_json_object('{"a": 1}') == {"a": 1}
    assert parse_json_object('```json\n{"a": 2}\n```') == {"a": 2}
    assert parse_json_object('Вот результат: {"a": 3} — готово') == {"a": 3}
    with pytest.raises(ValueError):
        parse_json_object("без json")


def test_provider_catalog():
    ids = [p["id"] for p in provider_choices()]
    assert ids == ["dry-run", "gigachat", "openai"]
    assert "GigaChat" in models_for("gigachat")
    assert models_for("dry-run") == ["dry-run"]


# --- нормализация вердикта модели ----------------------------------------------

def test_normalize_cloud_verdict_pass_all_ok():
    raw = json.dumps({"status": "pass", "score": 1.0, "items": [
        {"code": "RD-08", "status": "ok", "severity": "critical", "message": "на месте"},
        {"code": "RD-16", "status": "ok", "severity": "major", "message": "без точек"},
    ]})
    v = normalize_cloud_verdict("rd", raw)
    assert v["status"] == "pass"
    assert v["score"] == 1.0
    assert len(v["items"]) == 2


def test_normalize_cloud_verdict_critical_forces_fail():
    raw = json.dumps({"status": "pass", "items": [
        {"code": "RD-08", "status": "defect", "severity": "critical",
         "message": "нет введения", "quote": "1 Структура"},
        {"code": "RD-16", "status": "ok", "severity": "major"},
    ]})
    v = normalize_cloud_verdict("rd", raw)
    assert v["status"] == "fail"
    assert v["score"] == pytest.approx(0.273, abs=1e-3)


def test_normalize_cloud_verdict_major_only_stays_pass():
    raw = json.dumps({"status": "fail", "items": [
        {"code": "LOG-01", "status": "defect", "severity": "major", "message": "нет цели"},
        {"code": "LOG-09", "status": "ok", "severity": "critical"},
    ]})
    v = normalize_cloud_verdict("logic", raw)
    assert v["status"] == "pass"  # D7: fail агента только при critical
    assert v["score"] == pytest.approx(0.5)


def test_normalize_cloud_verdict_unknown_code_kept():
    raw = json.dumps({"items": [{"code": "XX-99", "status": "defect", "severity": "minor"}]})
    v = normalize_cloud_verdict("rd", raw)
    assert v["items"][0]["code"] == "XX-99"
    assert v["items"][0]["weight"] == 0.0


def test_load_env_file_sets_missing_vars(tmp_path, monkeypatch):
    from providers import load_env_file
    env = tmp_path / ".env"
    env.write_text('# comment\nRD_TEST_KEY="abc:def"\nexport RD_TEST_TWO=2\n', encoding="utf-8")
    monkeypatch.delenv("RD_TEST_KEY", raising=False)
    monkeypatch.delenv("RD_TEST_TWO", raising=False)
    loaded = load_env_file(env)
    assert loaded["RD_TEST_KEY"] == "abc:def"
    import os
    assert os.environ["RD_TEST_KEY"] == "abc:def"
    monkeypatch.setenv("RD_TEST_TWO", "existing")
    load_env_file(env)
    assert os.environ["RD_TEST_TWO"] == "existing"


# --- облачный режим с недоступной моделью: фолбэк, результат не теряется --------

def test_cloud_without_key_falls_back_to_offline(monkeypatch):
    monkeypatch.delenv("CLOUD_AI_API_KEY", raising=False)
    cfg = _cfg(provider="gigachat")
    out = orchestrate(GOOD, cfg, report_path="fixtures/report_good.txt")
    assert out["meta"]["mode"] == "cloud_ai"
    assert len(out["meta"]["cloud_errors"]) == 2
    codes = [f["code"] for f in out["findings"]]
    assert codes.count("CLOUD_FALLBACK") == 2
    assert out["status"] == "pass"  # оффлайн-эвристики на хорошем отчёте


# --- отчёты ---------------------------------------------------------------------

def test_report_html_contains_verdict_and_findings():
    result = orchestrate(GOOD, _cfg())
    result["findings"].append({"agent": "rd", "code": "RD-16", "severity": "major",
                               "message": "точка в заголовке", "quote": "1.1 Пример."})
    html_doc = report_html(result, "report_good.txt", "dry-run", "—")
    assert "Соответствует" in html_doc
    assert "RD-16" in html_doc
    assert "точка в заголовке" in html_doc


def test_report_json_is_valid():
    result = orchestrate(GOOD, _cfg())
    payload = json.loads(report_json(result, "report_good.txt", "dry-run", "—"))
    assert payload["report"] == "report_good.txt"
    assert payload["result"]["status"] == "pass"


def test_build_pdf_creates_file(tmp_path):
    pytest.importorskip("reportlab")
    result = orchestrate(GOOD, _cfg())
    out = build_pdf(result, tmp_path / "report.pdf", "report_good.txt", "dry-run", "—")
    assert out.exists()
    assert out.read_bytes().startswith(b"%PDF")
    assert out.stat().st_size > 1000


# --- очередь задач ---------------------------------------------------------------

def test_job_queue_runs_and_reports_progress():
    q = JobQueue(max_jobs=5)

    def fn(progress):
        progress("Этап 1", 30)
        progress("Этап 2", 80)
        return {"ok": True}

    job_id = q.submit(fn)
    deadline = time.time() + 5
    job = None
    while time.time() < deadline:
        job = q.get(job_id)
        if job and job["state"] in ("done", "error"):
            break
        time.sleep(0.02)
    assert job is not None and job["state"] == "done"
    assert job["progress"] == 100
    assert job["result"] == {"ok": True}


def test_job_queue_captures_error():
    q = JobQueue(max_jobs=5)

    def fn(progress):
        raise RuntimeError("boom")

    job_id = q.submit(fn)
    deadline = time.time() + 5
    job = None
    while time.time() < deadline:
        job = q.get(job_id)
        if job and job["state"] in ("done", "error"):
            break
        time.sleep(0.02)
    assert job["state"] == "error"
    assert "boom" in job["error"]


# --- HTTP API (локальный сервер) -------------------------------------------------

@pytest.fixture()
def gui_server():
    import gui
    srv = ThreadingHTTPServer(("127.0.0.1", 0), gui.Handler)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        srv.shutdown()


def test_gui_health_and_config(gui_server):
    health = json.loads(urllib.request.urlopen(gui_server + "/api/health", timeout=5).read())
    assert health["ok"] is True
    cfg = json.loads(urllib.request.urlopen(gui_server + "/api/config", timeout=5).read())
    assert cfg["default_provider"] in ("dry-run", "gigachat", "openai")
    assert any(p["id"] == "gigachat" for p in cfg["providers"])


def test_gui_check_end_to_end(gui_server):
    body = urllib.parse.urlencode({"text": GOOD, "provider": "dry-run"}).encode()
    req = urllib.request.Request(gui_server + "/api/check", data=body,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    job_id = json.loads(urllib.request.urlopen(req, timeout=10).read())["job_id"]

    deadline = time.time() + 15
    job = None
    while time.time() < deadline:
        job = json.loads(urllib.request.urlopen(f"{gui_server}/api/job/{job_id}", timeout=5).read())
        if job["state"] in ("done", "error"):
            break
        time.sleep(0.05)
    assert job["state"] == "done", job.get("error")
    assert job["result"]["result"]["status"] == "pass"

    report = json.loads(urllib.request.urlopen(
        f"{gui_server}/api/job/{job_id}/report.json", timeout=5).read())
    assert report["result"]["status"] == "pass"


def test_gui_rejects_empty_request(gui_server):
    req = urllib.request.Request(gui_server + "/api/check", data=b"",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=5)
    assert exc.value.code == 400
