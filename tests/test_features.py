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
    assert ids == ["dry-run", "cloudru", "gigachat", "openai"]
    assert "GigaChat" in models_for("gigachat")
    assert "GigaChat/GigaChat-4-708B-A41" in models_for("cloudru")
    assert models_for("dry-run") == ["dry-run"]


# --- Cloud.ru Foundation Models ------------------------------------------------

CLOUDRU_KEY = "MDAwMDAwMDAtMDAwMC00MDAwLTgwMDAtMDAwMDAwMDAwMDAx.0123456789abcdef0123456789abcdef"  # синтетический ключ формата base64(uuid).hex


def test_looks_like_cloudru_key():
    from providers import looks_like_cloudru_key
    assert looks_like_cloudru_key(CLOUDRU_KEY)
    assert looks_like_cloudru_key("  " + CLOUDRU_KEY + "\n")
    assert not looks_like_cloudru_key(GIGA_KEY)
    assert not looks_like_cloudru_key("")
    assert not looks_like_cloudru_key("abc.def")


def test_cloudru_chat_uses_foundation_models_endpoint(monkeypatch):
    import providers
    fake = _FakeRequests([_Resp(200, {"choices": [{"message": {"content": ' {"status":"pass"} '}}]})])
    monkeypatch.setattr(providers, "requests", fake)
    out = providers.chat([{"role": "user", "content": "hi"}],
                         {"provider": "cloudru", "api_key": CLOUDRU_KEY, "model": ""})
    assert out == '{"status":"pass"}'
    url, kw = fake.calls[0]
    assert url == "https://foundation-models.api.cloud.ru/v1/chat/completions"
    assert kw["headers"]["Authorization"] == f"Bearer {CLOUDRU_KEY}"
    assert kw["json"]["model"] == providers.CLOUDRU_MODEL_DEFAULT
    assert kw["json"]["max_tokens"] == 4096


def test_gigachat_provider_with_cloudru_key_autoroutes(monkeypatch):
    import providers
    providers._token_cache.clear()
    fake = _FakeRequests([_Resp(200, {"choices": [{"message": {"content": "ok"}}]})])
    monkeypatch.setattr(providers, "requests", fake)
    out = providers.chat([{"role": "user", "content": "hi"}],
                         {"provider": "gigachat", "api_key": CLOUDRU_KEY, "model": "GigaChat"})
    assert out == "ok"
    assert len(fake.calls) == 1
    assert fake.calls[0][0].startswith("https://foundation-models.api.cloud.ru/v1/")


def test_cloudru_chat_error_message_includes_hint(monkeypatch):
    import providers
    fake = _FakeRequests([_Resp(401, {"message": "Invalid API key"})])
    monkeypatch.setattr(providers, "requests", fake)
    with pytest.raises(RuntimeError) as ei:
        providers.chat([{"role": "user", "content": "hi"}],
                       {"provider": "cloudru", "api_key": CLOUDRU_KEY, "model": "GigaChat/GigaChat-4-708B-A41"})
    msg = str(ei.value)
    assert "Cloud.ru" in msg and "401" in msg and "Invalid API key" in msg and "ключ" in msg.lower()


def test_cloudru_chat_empty_content_reports_reason(monkeypatch):
    import providers
    fake = _FakeRequests([_Resp(200, {"choices": [{"message": {"content": "", "reasoning": "..."}}]})])
    monkeypatch.setattr(providers, "requests", fake)
    with pytest.raises(RuntimeError) as ei:
        providers.chat([{"role": "user", "content": "hi"}],
                       {"provider": "cloudru", "api_key": CLOUDRU_KEY, "model": "GigaChat/GigaChat-4-708B-A41"})
    assert "пустой ответ" in str(ei.value)


def test_check_key_cloudru_lists_models(monkeypatch):
    import providers
    fake = _FakeRequests([], gets=[_Resp(200, {"data": [{"id": "GigaChat/GigaChat-4-708B-A41"}, {"id": "x/y"}]})])
    monkeypatch.setattr(providers, "requests", fake)
    detail = providers.check_key({"provider": "cloudru", "api_key": CLOUDRU_KEY})
    assert "ключ принят Cloud.ru" in detail and "2" in detail
    url, kw = fake.get_calls[0]
    assert url == "https://foundation-models.api.cloud.ru/v1/models"
    assert kw["headers"]["Authorization"] == f"Bearer {CLOUDRU_KEY}"
    # даже если выбран GigaChat, ключ формата Cloud.ru уходит в Cloud.ru
    fake2 = _FakeRequests([], gets=[_Resp(200, {"data": []})])
    monkeypatch.setattr(providers, "requests", fake2)
    detail2 = providers.check_key({"provider": "gigachat", "api_key": CLOUDRU_KEY})
    assert "Cloud.ru" in detail2


def test_orchestrate_cloudru_without_key_falls_back(monkeypatch):
    monkeypatch.delenv("CLOUD_AI_API_KEY", raising=False)
    cfg = _cfg(provider="cloudru")
    out = orchestrate(GOOD, cfg, report_path="fixtures/report_good.txt")
    assert out["meta"]["mode"] == "cloud_ai"
    assert len(out["meta"]["cloud_errors"]) == 2
    assert out["status"] == "pass"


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


# --- GigaChat: ключ, OAuth, scope, ошибки --------------------------------------

import base64  # noqa: E402

GIGA_KEY = base64.b64encode(b"6f0b1291-c7f3-43c6-bb2e-9f3efb2dc98e:secret-xyz").decode()


class _Resp:
    def __init__(self, status, data=None, text=""):
        self.status_code = status
        self._data = data
        self.text = text

    def json(self):
        if self._data is None:
            raise ValueError("not json")
        return self._data


class _FakeRequests:
    def __init__(self, responses, gets=None):
        self.responses = list(responses)
        self.get_responses = list(gets or [])
        self.calls = []
        self.get_calls = []

    def post(self, url, **kw):
        self.calls.append((url, kw))
        return self.responses.pop(0)

    def get(self, url, **kw):
        self.get_calls.append((url, kw))
        return self.get_responses.pop(0)


def test_prepare_auth_key_accepts_base64_pair_and_whitespace():
    from providers import key_profile, prepare_auth_key
    pair = "6f0b1291-c7f3-43c6-bb2e-9f3efb2dc98e:secret-xyz"
    assert prepare_auth_key(GIGA_KEY) == GIGA_KEY
    assert prepare_auth_key(pair) == GIGA_KEY
    assert prepare_auth_key("  " + GIGA_KEY[:20] + "\n" + GIGA_KEY[20:] + "  ") == GIGA_KEY
    assert prepare_auth_key("Basic " + GIGA_KEY) == GIGA_KEY
    assert prepare_auth_key("6f0b1291-c7f3-43c6-bb2e-9f3efb2dc98e secret-xyz") == GIGA_KEY
    assert prepare_auth_key("6f0b1291-c7f3-43c6-bb2e-9f3efb2dc98esecret-xyz") == GIGA_KEY
    assert key_profile(GIGA_KEY)["shape"] == "base64_pair"
    assert key_profile(pair)["shape"] == "pair"
    assert key_profile("6f0b1291-c7f3-43c6-bb2e-9f3efb2dc98esecret-xyz")["shape"] == "pair_glued"


def test_key_profile_and_candidates_for_nonstandard_keys():
    from providers import auth_key_candidates, key_profile, prepare_auth_key
    with pytest.raises(ValueError):
        prepare_auth_key("   ")
    uuid = "12345678-1234-1234-1234-123456789012"
    prof = key_profile(uuid)
    assert prof["shape"] == "uuid_only" and "Client ID" in prof["summary"]
    cands = auth_key_candidates(uuid)
    assert len(cands) == 2 and cands[0]["key"] == uuid
    prof_plain = key_profile("!!!not-a-key!!!")
    assert prof_plain["shape"] == "plain" and "длина" in prof_plain["summary"]
    cands_plain = auth_key_candidates("!!!not-a-key!!!")
    assert len(cands_plain) == 2  # как есть + Base64
    assert "длина" in prof_plain["summary"]  # секрет не раскрывается


def test_gigachat_oauth_unknown_key_format_tries_candidates_and_explains(monkeypatch):
    import providers
    providers._token_cache.clear()
    monkeypatch.delenv("GIGACHAT_SCOPE", raising=False)
    resp = lambda: _Resp(400, {"code": 4, "message": "Can't decode 'Authorization' header"})  # noqa: E731
    fake = _FakeRequests([resp() for _ in range(6)])
    monkeypatch.setattr(providers, "requests", fake)
    with pytest.raises(RuntimeError) as ei:
        providers._gigachat_token("!!!not-a-key!!!")
    msg = str(ei.value)
    assert "HTTP 400" in msg and "decode" in msg.lower()
    assert "формат ключа" in msg and "обычная строка" in msg
    assert len(fake.calls) == 6  # 2 варианта ключа × 3 scope


def test_gigachat_oauth_400_reports_api_reason_and_tries_scopes(monkeypatch):
    import providers
    providers._token_cache.clear()
    monkeypatch.delenv("GIGACHAT_SCOPE", raising=False)
    resp = lambda: _Resp(400, {"code": 4, "message": "Can't decode 'Authorization' header"})  # noqa: E731
    fake = _FakeRequests([resp(), resp(), resp()])
    monkeypatch.setattr(providers, "requests", fake)
    with pytest.raises(RuntimeError) as ei:
        providers._gigachat_token(GIGA_KEY)
    msg = str(ei.value)
    assert "400" in msg
    assert "decode" in msg.lower()
    assert "ключ" in msg.lower()
    assert [c[1]["data"]["scope"] for c in fake.calls] == [
        "GIGACHAT_API_PERS", "GIGACHAT_API_CORP", "GIGACHAT_API_B2B"]


def test_gigachat_oauth_falls_back_to_other_scope(monkeypatch):
    import providers
    providers._token_cache.clear()
    monkeypatch.delenv("GIGACHAT_SCOPE", raising=False)
    fake = _FakeRequests([
        _Resp(400, {"message": "scope is not allowed"}),
        _Resp(200, {"access_token": "tok-corp", "expires_at": time.time() + 1500}),
    ])
    monkeypatch.setattr(providers, "requests", fake)
    token, scope = providers._gigachat_token(GIGA_KEY)
    assert token == "tok-corp"
    assert scope == "GIGACHAT_API_CORP"
    # повторный вызов берёт токен из кэша и не ходит в сеть
    assert providers._gigachat_token(GIGA_KEY) == ("tok-corp", "GIGACHAT_API_CORP")
    assert len(fake.calls) == 2


def test_gigachat_chat_uses_new_endpoint_and_returns_content(monkeypatch):
    import providers
    providers._token_cache.clear()
    fake = _FakeRequests([
        _Resp(200, {"access_token": "tok", "expires_at": 9999999999999}),
        _Resp(200, {"choices": [{"message": {"content": '{"status":"pass"}'}}]}),
    ])
    monkeypatch.setattr(providers, "requests", fake)
    out = providers.chat([{"role": "user", "content": "hi"}],
                         {"provider": "gigachat", "api_key": GIGA_KEY, "model": "gigachat-pro"})
    assert out == '{"status":"pass"}'
    url, kw = fake.calls[1]
    assert url == "https://api.giga.chat/v1/chat/completions"
    assert kw["headers"]["Authorization"] == "Bearer tok"
    assert kw["json"]["model"] == "GigaChat-Pro"
    assert kw["json"]["max_tokens"] == 4096


def test_gigachat_chat_error_includes_status_and_message(monkeypatch):
    import providers
    providers._token_cache.clear()
    fake = _FakeRequests([
        _Resp(200, {"access_token": "tok", "expires_at": 9999999999999}),
        _Resp(401, {"status": 401, "message": "Unauthorized"}),
        _Resp(200, {"access_token": "tok2", "expires_at": 9999999999999}),
        _Resp(402, {"status": 402, "message": "Payment required: не хватает токенов"}),
    ])
    monkeypatch.setattr(providers, "requests", fake)
    with pytest.raises(RuntimeError) as ei:
        providers.chat([{"role": "user", "content": "hi"}],
                       {"provider": "gigachat", "api_key": GIGA_KEY, "model": "GigaChat"})
    msg = str(ei.value)
    assert "402" in msg and "токенов" in msg


def test_provider_check_key_reports_scope(monkeypatch):
    import providers
    providers._token_cache.clear()
    fake = _FakeRequests([_Resp(200, {"access_token": "tok", "expires_at": time.time() + 1500})])
    monkeypatch.setattr(providers, "requests", fake)
    detail = providers.check_key({"provider": "gigachat", "api_key": GIGA_KEY})
    assert "ключ принят" in detail and "GIGACHAT_API_PERS" in detail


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


def test_gui_test_key_endpoint(gui_server):
    body = json.dumps({"provider": "dry-run"}).encode()
    req = urllib.request.Request(gui_server + "/api/test-key", data=body,
                                 headers={"Content-Type": "application/json"})
    out = json.loads(urllib.request.urlopen(req, timeout=5).read())
    assert out["ok"] is True
    # мусорный ключ GigaChat: 400 с понятным объяснением, а не голый HTTP Error
    body = json.dumps({"provider": "gigachat", "api_key": "abc"}).encode()
    req = urllib.request.Request(gui_server + "/api/test-key", data=body,
                                 headers={"Content-Type": "application/json"})
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=5)
    assert exc.value.code == 400
    err = json.loads(exc.value.read().decode("utf-8"))
    assert "ключ" in err["error"].lower()


def test_gui_rejects_empty_request(gui_server):
    req = urllib.request.Request(gui_server + "/api/check", data=b"",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=5)
    assert exc.value.code == 400
