"""Тесты истории загрузок и журнала событий (SQLite, stdlib) и GUI API.

Всё оффлайн: dry-run, локальный HTTP-сервер на 127.0.0.1, временная БД в tmp_path
(см. tests/conftest.py — autouse-фикстура history_store).
"""

from __future__ import annotations

import json
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from history import HistoryStore, redact  # noqa: E402
from orchestrate import orchestrate  # noqa: E402

GOOD = (ROOT / "fixtures" / "report_good.txt").read_text(encoding="utf-8")
MID = (ROOT / "fixtures" / "report_mid.txt").read_text(encoding="utf-8")
BAD = (ROOT / "fixtures" / "report_bad.txt").read_text(encoding="utf-8")
FAKE_KEY = "MDAwMDAwMDAtMDAwMC00MDAwLTgwMDAtMDAwMDAwMDAwMDAx.0123456789abcdef0123456789abcdef"


def _cfg(**overrides):
    base = {
        "weights": {"rd": 0.5, "logic": 0.5},
        "threshold": 0.7,
        "mode": "dry-run",
        "timeout_sec": 30,
        "retries": 1,
        "max_tokens_budget": 8000,
        "dry_run": {"force_unavailable": []},
    }
    base.update(overrides)
    return base


def _payload(text: str = MID, file: str = "report_mid.txt") -> dict:
    res = orchestrate(text, _cfg())
    return {"result": res, "file": file, "provider": "dry-run", "model": "dry-run",
            "recheck": False, "use_cache": True}


# --- HistoryStore: персистентность, ротация, фильтры ---------------------------

def test_history_store_persists_across_reopen(tmp_path):
    db = tmp_path / "history.db"
    store = HistoryStore(db, max_history=10, max_journal=10)
    hid = store.add_history(job_id="job1", file_name="mid.txt", source="text",
                            provider="dry-run", model="gpt-dry", recheck=True,
                            text_chars=1234)
    store.mark_running(hid)
    payload = _payload()
    store.finish_history(hid, payload=payload, duration_ms=42)
    store.add_journal("Задача поставлена в очередь", source="job", event="job_queued",
                      details={"history_id": hid})
    store.close()

    reopened = HistoryStore(db, max_history=10, max_journal=10)
    try:
        entry = reopened.get_history(hid)
        assert entry and entry["job_id"] == "job1" and entry["file_name"] == "mid.txt"
        assert entry["recheck"] is True
        assert entry["status"] == payload["result"]["status"]
        assert entry["scores"]["rd"] == payload["result"]["scores"]["rd"]
        assert entry["scores"]["total"] == payload["result"]["scores"]["total"]
        assert entry["findings_count"] == len(payload["result"]["findings"])
        assert entry["text_chars"] == 1234
        assert entry["duration_ms"] == 42
        assert entry["has_report"] is True
        assert entry["payload"]["result"]["status"] == payload["result"]["status"]
        assert entry["payload"]["provider"] == "dry-run"

        journal = reopened.list_journal()
        assert len(journal) == 1 and journal[0]["event"] == "job_queued"
        assert journal[0]["details"]["history_id"] == hid
        stats = reopened.history_stats()
        assert stats["total"] == 1 and stats["with_report"] == 1
        assert reopened.journal_stats()["total"] == 1
    finally:
        reopened.close()


def test_history_and_journal_rotation_limits(tmp_path):
    store = HistoryStore(tmp_path / "h.db", max_history=3, max_journal=5)
    try:
        ids = [store.add_history(file_name=f"f{i}.txt") for i in range(6)]
        left = [e["id"] for e in store.list_history(limit=50)["entries"]]
        assert left == list(reversed(ids[-3:]))
        assert store.list_history(limit=50)["total_all"] == 3

        for i in range(9):
            store.add_journal(f"событие {i}", event="probe")
        entries = store.list_journal(limit=50)
        assert [e["message"] for e in entries] == [f"событие {i}" for i in range(4, 9)]
    finally:
        store.close()


def test_history_filters_search_and_delete(tmp_path):
    store = HistoryStore(tmp_path / "h.db")
    try:
        h1 = store.add_history(file_name="alpha_mid.txt", provider="dry-run")
        store.finish_history(h1, payload=_payload(MID, "alpha_mid.txt"))
        h2 = store.add_history(file_name="beta.docx", source="file", provider="cloudru",
                               model="GigaChat")
        store.finish_history(h2, error="модель недоступна: timeout")
        h3 = store.add_history(file_name="gamma.txt", provider="openai")
        store.finish_history(h3, payload=_payload(GOOD, "gamma.txt"))

        all_entries = store.list_history()["entries"]
        assert len(all_entries) == 3
        errs = store.list_history(status="error")["entries"]
        assert [e["id"] for e in errs] == [h2]
        assert "timeout" in (errs[0]["error"] or "")
        assert errs[0]["has_report"] is False and errs[0]["scores"] is None
        assert store.get_report_payload(h2) is None

        by_q = store.list_history(q="CLOUDRU")["entries"]
        assert [e["id"] for e in by_q] == [h2]
        by_q2 = store.list_history(q="gamma")["entries"]
        assert [e["id"] for e in by_q2] == [h3]
        page = store.list_history(limit=1, offset=1)["entries"]
        assert len(page) == 1 and page[0]["id"] == h2

        assert store.delete_history(h1) is True
        assert store.get_history(h1) is None
        assert store.delete_history(h1) is False
        assert store.clear_history() == 2
        assert store.history_stats()["total"] == 0
    finally:
        store.close()


def test_journal_filters_search_and_export(tmp_path):
    store = HistoryStore(tmp_path / "h.db")
    try:
        store.add_journal("сервер запущен", source="server", event="server_start")
        store.add_journal("кэш очищен: 3", source="cache", event="cache_cleared")
        store.add_journal("ошибка модели: timeout", level="warn", source="agent",
                          event="agent_error", details={"fallback": True})
        store.add_journal("проверка не выполнена", level="error", source="job",
                          event="job_error", details={"error": "boom"})
        stats = store.journal_stats()
        assert stats["total"] == 4 and stats["counts"] == {"info": 2, "warn": 1, "error": 1}

        warns = store.list_journal(level="warn")
        assert [e["event"] for e in warns] == ["agent_error"]
        found = store.journal_query(q="timeout")
        assert found["matched"] == 1 and found["entries"][0]["details"]["fallback"] is True
        latest = store.list_journal(limit=2)
        assert [e["event"] for e in latest] == ["agent_error", "job_error"]

        since = store.journal_query(since_id=latest[0]["id"] - 1)["entries"]
        assert [e["event"] for e in since] == ["agent_error", "job_error"]

        text_log = store.export_journal(format="log")
        assert "server/server_start: сервер запущен" in text_log
        assert "[WARN ] agent/agent_error: ошибка модели: timeout" in text_log
        jsonl = store.export_journal(format="jsonl", level="error")
        rows = [json.loads(x) for x in jsonl.strip().splitlines()]
        assert len(rows) == 1 and rows[0]["event"] == "job_error"
        assert store.export_journal(format="log", q="нет-такого") == ""

        assert store.clear_journal() == 4
        assert store.journal_stats()["total"] == 0
    finally:
        store.close()


def test_redaction_masks_secret_keys_in_messages_and_details(tmp_path):
    store = HistoryStore(tmp_path / "h.db")
    try:
        store.add_journal(
            f"ключ пользователя {FAKE_KEY} и Bearer abcdefghijklmnop1234567890",
            source="provider", event="key_probe",
            details={"api_key": FAKE_KEY, "Authorization": "Bearer " + FAKE_KEY,
                     "nested": {"token": "сверхсекретный", "provider": "cloudru"},
                     "cloud_key": "длинный-ключ-7999", "ok": False},
        )
        store.add_history(file_name="отчёт_" + FAKE_KEY + ".txt", provider="cloudru")
        store.add_journal("ошибка: api_key=" + FAKE_KEY + " не принят", level="error",
                          source="provider", event="key_rejected")

        dump = json.dumps(store.list_journal(limit=50), ensure_ascii=False)
        dump += store.export_journal(format="log") + store.export_journal(format="jsonl")
        dump += json.dumps(store.list_history(limit=50), ensure_ascii=False)
        assert FAKE_KEY not in dump
        assert "0123456789abcdef0123456789abcdef" not in dump
        assert "abcdefghijklmnop1234567890" not in dump
        assert "‹скрыто›" in dump
        details = store.list_journal()[0]["details"]
        assert details["api_key"] == "‹скрыто›"
        assert details["Authorization"] == "‹скрыто›"
        assert details["nested"]["token"] == "‹скрыто›"
        assert details["nested"]["provider"] == "cloudru"
        assert "7999" in details["cloud_key"]
        assert redact(f"Authorization: Bearer {FAKE_KEY}") == "Authorization: ‹скрыто›"

        long_msg = "x" * 5000
        store.add_journal(long_msg, event="long")
        assert len(store.list_journal()[-1]["message"]) <= 1200
    finally:
        store.close()


def test_recover_unfinished_marks_running_and_queued(tmp_path):
    db = tmp_path / "h.db"
    store = HistoryStore(db)
    q = store.add_history(file_name="queued.txt")
    r = store.add_history(file_name="running.txt")
    d = store.add_history(file_name="done.txt")
    store.mark_running(r)
    store.finish_history(d, payload=_payload(GOOD, "done.txt"))
    store.close()

    reopened = HistoryStore(db)
    try:
        assert reopened.recover_unfinished() == 2
        assert reopened.get_history(q)["status"] == "error"
        assert "перезапуск" in reopened.get_history(q)["error"]
        assert reopened.get_history(r)["status"] == "error"
        assert reopened.get_history(d)["status"] != "error"
        assert reopened.recover_unfinished() == 0
        events = [e["event"] for e in reopened.list_journal()]
        assert events == ["recover_interrupted"]
    finally:
        reopened.close()


# --- GUI HTTP API ---------------------------------------------------------------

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


def _get_json(url: str, timeout: float = 5) -> dict:
    return json.loads(urllib.request.urlopen(url, timeout=timeout).read())


def _post_form(url: str, fields: dict) -> dict:
    body = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(url, data=body,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    return _get_json_request(req, timeout=10)


def _get_json_request(req: urllib.request.Request, timeout: float = 10) -> dict:
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read())


def _wait_job(base: str, job_id: str, timeout: float = 20) -> dict:
    deadline = time.time() + timeout
    job = None
    while time.time() < deadline:
        job = _get_json(f"{base}/api/job/{job_id}")
        if job["state"] in ("done", "error"):
            return job
        time.sleep(0.03)
    raise AssertionError(f"job {job_id} not finished: {job and job.get('state')}")


def _multipart(fields: dict, file_field: str | None = None, filename: str = "",
               data: bytes = b"", ctype: str = "application/octet-stream"):
    boundary = "----rdtestboundary42"
    chunks = []
    for k, v in fields.items():
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        )
    if file_field:
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; '
            f'filename="{filename}"\r\nContent-Type: {ctype}\r\n\r\n'.encode()
        )
        chunks.append(data + b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def test_gui_check_persists_history_journal_and_reports_after_restart(gui_server, monkeypatch):
    import gui

    out = _post_form(gui_server + "/api/check",
                     {"text": MID, "provider": "dry-run", "recheck": "1",
                      "use_cache": "0", "source": "text"})
    job_id = out["job_id"]
    history_id = out["history_id"]
    assert isinstance(history_id, int)
    job = _wait_job(gui_server, job_id)
    assert job["state"] == "done", job.get("error")

    health = _get_json(gui_server + "/api/health")
    assert health["history"]["total"] == 1 and health["history"]["with_report"] == 1
    assert health["journal"]["total"] >= 5

    listing = _get_json(gui_server + "/api/history")
    assert listing["ok"] is True and listing["total"] == 1
    entry = listing["entries"][0]
    assert entry["id"] == history_id and entry["job_id"] == job_id
    assert entry["status"] == job["result"]["result"]["status"]
    assert entry["provider"] == "dry-run" and entry["recheck"] is True
    assert entry["use_cache"] is False and entry["has_report"] is True
    assert entry["scores"]["total"] == job["result"]["result"]["scores"]["total"]
    assert entry["file_name"] == "Вставленный текст"
    assert entry["source"] == "text" and entry["file_size"] is None
    assert "payload" not in entry

    detail = _get_json(f"{gui_server}/api/history/{history_id}")
    assert detail["entry"]["id"] == history_id
    assert detail["payload"]["result"]["status"] == entry["status"]
    # полный исходный текст работы в историю не попадает (только фрагменты-цитаты
    # замечаний и счётчик символов в результате)
    raw_db = Path(gui.HISTORY.path).read_bytes()
    decoded = raw_db.decode("utf-8", "ignore")
    assert MID not in decoded
    assert MID[:80] not in decoded
    assert "1.1 Обязательные элементы.\n" not in decoded
    assert entry["text_chars"] == len(MID)
    assert detail["payload"]["result"]["meta"]["text_chars"] == len(MID)

    events = [e["event"] for e in _get_json(gui_server + "/api/journal?limit=500")["entries"]]
    for ev in ("upload_received", "job_queued", "job_started", "extract_start",
               "extract_done", "orchestrator", "agent_start", "recheck_start",
               "recheck_done", "agent_done", "aggregate", "report", "job_done"):
        assert ev in events, ev
    assert events.index("upload_received") < events.index("job_queued") < events.index("job_started")
    assert events.index("job_started") < events.index("job_done")

    # --- имитация перезапуска сервера: новый HistoryStore на том же файле ---
    db_path = Path(gui.HISTORY.path)
    old = gui.HISTORY
    old.close()
    reopened = HistoryStore(db_path)
    monkeypatch.setattr(gui, "HISTORY", reopened)
    try:
        listing2 = _get_json(gui_server + "/api/history")
        assert listing2["total"] == 1 and listing2["entries"][0]["id"] == history_id
        assert listing2["entries"][0]["status"] == entry["status"]
        journal2 = _get_json(gui_server + "/api/journal?limit=500")
        assert any(e["event"] == "job_done" for e in journal2["entries"])
        assert any(e["event"] == "upload_received" for e in journal2["entries"])

        rep_json = _get_json(f"{gui_server}/api/history/{history_id}/report.json")
        assert rep_json["result"]["status"] == entry["status"]
        assert rep_json["report"] == "Вставленный текст"
        html_doc = urllib.request.urlopen(
            f"{gui_server}/api/history/{history_id}/report.html", timeout=5).read().decode("utf-8")
        assert "Требование РД" in html_doc and "Где в работе:" in html_doc
        pdf = urllib.request.urlopen(
            f"{gui_server}/api/history/{history_id}/report.pdf", timeout=10).read()
        if pdf.startswith(b"%PDF"):
            assert len(pdf) > 3000
        else:
            assert b"<html" in pdf
        dl = urllib.request.urlopen(
            f"{gui_server}/api/journal/download?format=log", timeout=5)
        assert dl.headers.get("Content-Type", "").startswith("text/plain")
        assert "upload_received" in dl.read().decode("utf-8")
        jsonl = urllib.request.urlopen(
            f"{gui_server}/api/journal/download?format=jsonl&level=info", timeout=5).read()
        rows = [json.loads(x) for x in jsonl.decode("utf-8").splitlines() if x.strip()]
        assert rows and all(r["level"] == "info" for r in rows)
    finally:
        reopened.close()


def test_gui_error_job_is_recorded_in_history_and_journal(gui_server, monkeypatch):
    import gui

    body, ctype = _multipart({"provider": "dry-run", "source": "file"},
                             file_field="file", filename="broken.pdf",
                             data=b"%PDF-1.4 not really a pdf", ctype="application/pdf")
    req = urllib.request.Request(gui_server + "/api/check", data=body,
                                 headers={"Content-Type": ctype})
    out = _get_json_request(req)
    assert isinstance(out["history_id"], int)
    job = _wait_job(gui_server, out["job_id"])
    assert job["state"] == "error" and job["error"]

    listing = _get_json(gui_server + "/api/history?status=error")
    assert listing["total"] == 1
    entry = listing["entries"][0]
    assert entry["id"] == out["history_id"] and entry["file_name"] == "broken.pdf"
    assert entry["has_report"] is False and entry["error"]
    assert entry["duration_ms"] is not None and entry["source"] == "file"
    assert entry["file_size"] > 0

    # отчёт по ошибке недоступен
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(f"{gui_server}/api/history/{entry['id']}/report.json", timeout=5)
    assert exc.value.code == 409

    events = [(e["event"], e["level"]) for e in
              _get_json(gui_server + "/api/journal?limit=200")["entries"]]
    assert ("job_started", "info") in events
    assert any(ev == "job_error" and lvl == "error" for ev, lvl in events)
    errs = _get_json(gui_server + "/api/journal?level=error")["entries"]
    assert any(e["event"] == "job_error" for e in errs)


def test_gui_rejections_and_testkey_are_journaled(gui_server):
    # пустой запрос
    req = urllib.request.Request(gui_server + "/api/check", data=b"",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=5)
    assert exc.value.code == 400
    # неизвестный провайдер
    with pytest.raises(urllib.error.HTTPError) as exc:
        _post_form(gui_server + "/api/check", {"text": MID, "provider": "nope"})
    assert exc.value.code == 400
    # неподдерживаемый формат файла
    body, ctype = _multipart({"provider": "dry-run"}, file_field="file",
                             filename="virus.exe", data=b"MZ")
    req = urllib.request.Request(gui_server + "/api/check", data=body,
                                 headers={"Content-Type": ctype})
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=5)
    assert exc.value.code == 400
    # проверка ключа: dry-run и отклонённый провайдер
    ok = _post_form(gui_server + "/api/test-key", {"provider": "dry-run"})
    assert ok["ok"] is True
    with pytest.raises(urllib.error.HTTPError) as exc:
        _post_form(gui_server + "/api/test-key", {"provider": "nope"})
    assert exc.value.code == 400

    journal = _get_json(gui_server + "/api/journal?limit=200")["entries"]
    events = [e["event"] for e in journal]
    assert events.count("check_rejected") == 3
    assert "key_checked" in events and "key_rejected" in events
    assert _get_json(gui_server + "/api/history")["total"] == 0

    # секретный ключ не должен попасть в журнал даже при проверке ключа
    req = urllib.request.Request(gui_server + "/api/check",
                                 data=urllib.parse.urlencode(
                                     {"text": MID, "provider": "nope",
                                      "api_key": FAKE_KEY}).encode(),
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    with pytest.raises(urllib.error.HTTPError):
        urllib.request.urlopen(req, timeout=5)
    dump = json.dumps(_get_json(gui_server + "/api/journal?limit=200"), ensure_ascii=False)
    assert FAKE_KEY not in dump


def test_gui_clear_cache_delete_history_and_clear_journal(gui_server):
    out = _post_form(gui_server + "/api/check", {"text": GOOD, "provider": "dry-run",
                                                 "use_cache": "0"})
    _wait_job(gui_server, out["job_id"])
    hid = out["history_id"]

    req = urllib.request.Request(gui_server + "/api/cache", data=b"{}",
                                 headers={"Content-Type": "application/json"}, method="POST")
    assert _get_json_request(req)["ok"] is True

    req = urllib.request.Request(f"{gui_server}/api/history/{hid}", method="DELETE")
    res = _get_json_request(req)
    assert res["ok"] is True and res["deleted"] == 1 and res["id"] == hid
    assert _get_json(gui_server + "/api/history")["total"] == 0
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(f"{gui_server}/api/history/{hid}", timeout=5)
    assert exc.value.code == 404

    out2 = _post_form(gui_server + "/api/check", {"text": GOOD, "provider": "dry-run",
                                                  "use_cache": "0"})
    _wait_job(gui_server, out2["job_id"])
    req = urllib.request.Request(f"{gui_server}/api/history", method="DELETE")
    assert _get_json_request(req)["cleared"] == 1
    assert _get_json(gui_server + "/api/history")["total"] == 0

    types = [e["event"] for e in _get_json(gui_server + "/api/journal?limit=500")["entries"]]
    for ev in ("cache_cleared", "history_deleted", "history_cleared"):
        assert ev in types, ev

    req = urllib.request.Request(f"{gui_server}/api/journal", method="DELETE")
    cleared = _get_json_request(req)
    assert cleared["ok"] is True and cleared["cleared"] >= 1
    journal = _get_json(gui_server + "/api/journal")
    assert journal["total"] == 0 and journal["entries"] == []


def test_gui_journal_bad_parameters(gui_server):
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(gui_server + "/api/journal?level=verbose", timeout=5)
    assert exc.value.code == 400
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(gui_server + "/api/history/abc", timeout=5)
    assert exc.value.code == 400
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(gui_server + "/api/history/99999/report.pdf", timeout=5)
    assert exc.value.code == 404


def test_spa_has_history_and_journal_panels(gui_server):
    page = urllib.request.urlopen(gui_server + "/", timeout=5).read().decode("utf-8")
    for marker in ("История загрузок", "Журнал системы", "historyCard", "journalCard",
                   "historySearch", "historyStatus", "historyRefresh", "historyClear",
                   "historyBody", "historyDetail", "historyEmpty", "histCount",
                   "journalList", "journalLevel", "journalSearch", "journalRefresh",
                   "journalClear", "journalDownloadLog", "journalDownloadJsonl",
                   "journalCount", "refreshHistory", "refreshJournal",
                   "findingCardHtml", "data-hist-detail", "data-hist-del",
                   "/api/history/", "/api/journal/download", "setInterval(refreshJournal"):
        assert marker in page, marker
    ids = __import__("re").findall(r'id="([A-Za-z0-9_-]+)"', page)
    assert len(ids) == len(set(ids)), "дублирующиеся id в SPA"
    # ключевые маркеры прежней версии на месте
    assert "applyEvent" in page and "node-orch" in page and 'id="eventLog"' in page
