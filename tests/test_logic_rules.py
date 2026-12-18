"""Тесты загрузки пользовательского файла правил для агента логики.

Всё оффлайн: dry-run, фейковый providers.chat, локальный HTTP-сервер на
127.0.0.1, временная БД истории (tests/conftest.py). Ключи синтетические.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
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
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import logic_rules  # noqa: E402
import orchestrate as orchestrate_mod  # noqa: E402
import providers  # noqa: E402
from history import HistoryStore  # noqa: E402
from orchestrate import LLM_CACHE, agent_logic, orchestrate  # noqa: E402

GOOD = (ROOT / "fixtures" / "report_good.txt").read_text(encoding="utf-8")
MID = (ROOT / "fixtures" / "report_mid.txt").read_text(encoding="utf-8")
BAD = (ROOT / "fixtures" / "report_bad.txt").read_text(encoding="utf-8")
FAKE_KEY = "MDAwMDAwMDAtMDAwMC00MDAwLTgwMDAtMDAwMDAwMDAwMDAx.0123456789abcdef0123456789abcdef"

CUSTOM_RULES = """# Мои правила логики

| Код | Критерий | Severity | Вес |
|---|---|---|---|
| LOG-01 | Цель работы сформулирована | major | 0.50 |
| LOG-09 | Заключение присутствует и не пустое | critical | 0.30 |
| LOG-77 | УНИКАЛЬНЫЙ КРИТЕРИЙ: оформление списка литературы | major | 0.20 |
"""

CLOUD_RULES = """| Код | Критерий | Severity | Вес |
|---|---|---|---|
| LOG-10 | Критерий A: цель и методика согласованы | minor | 0.7 |
| LOG-20 | Критерий B: выводы опираются на результаты | major | 0.3 |
"""

# Структура по РД в порядке, но слово «цель» отсутствует → LOG-01 defect.
STRUCT_NO_GOAL = (
    "Введение\nОписание работы.\n"
    "1 Раздел\nТекст отчёта.\n"
    "где x — параметр.\n"
    "Заключение\nВывод сделан.\n"
    "Список использованных источников\n1. Источник.\n"
)


def _cfg(**overrides):
    base = {
        "weights": {"rd": 0.5, "logic": 0.5},
        "threshold": 0.7,
        "mode": "dry-run",
        "timeout_sec": 30,
        "retries": 1,
        "max_tokens_budget": 8000,
        "dry_run": {"force_unavailable": []},
        "cache": {"enabled": True},
        "cloud_ai": {"provider": "cloudru", "api_key": "", "model": "GigaChat/GigaChat-4-708B-A41"},
    }
    base.update(overrides)
    return base


def _cloud_cfg(rules_text: str, **overrides):
    cfg = _cfg(provider="cloudru", logic_rules=logic_rules.load_rules_text(rules_text, "rules.md"))
    cfg["cloud_ai"] = {"provider": "cloudru", "api_key": FAKE_KEY,
                       "model": "GigaChat/GigaChat-4-708B-A41"}
    cfg.update(overrides)
    return cfg


# --- парсер и валидация файла правил ------------------------------------------

def test_default_criteria_file_parsed():
    rules = logic_rules.load_rules_file(ROOT / "skills" / "criteria_logic.md")
    assert rules["count"] == 9
    assert rules["codes"] == [f"LOG-0{i}" for i in range(1, 10)]
    first = rules["rules"]["LOG-01"]
    assert first["severity"] == "critical" and first["weight"] == 0.15
    assert "Цель сформулирована" in first["criterion"]
    assert rules["name"] == "criteria_logic.md"
    assert len(rules["sha256"]) == 64
    summary = logic_rules.summary(rules)
    assert summary["mode"] == "custom" and summary["criteria"] == 9
    assert "criterion" not in summary  # в метаданные не попадает текст правил


def test_parse_rules_variants_and_defaults():
    text = """
| Код | Критерий | Severity | Вес |
|---|---|---|---|
| log–10 | Критерий с тире | CRITICAL | 0,25 |
| LOG-20 | Без тяжести и веса |
| LOG-30 | Только тяжесть | minor |
| LOG-40 | Только вес | 0.75 |
| XX-7 | Другой префикс | info | 2 |
"""
    rules = logic_rules.parse_rules(text)
    assert rules["LOG-10"] == {"code": "LOG-10", "criterion": "Критерий с тире",
                               "severity": "critical", "weight": 0.25}
    assert rules["LOG-20"]["severity"] == "major" and rules["LOG-20"]["weight"] == 1.0
    assert rules["LOG-30"]["severity"] == "minor" and rules["LOG-30"]["weight"] == 1.0
    assert rules["LOG-40"]["severity"] == "major" and rules["LOG-40"]["weight"] == 0.75
    assert rules["XX-7"]["severity"] == "info" and rules["XX-7"]["weight"] == 2.0


@pytest.mark.parametrize("text,needle", [
    ("", "пуст"),
    ("просто текст без таблицы", "не найдено критериев"),
    ("| LOG-01 |  | critical | 0.5 |", "пустой текст критерия"),
    ("| LOG-01 | A | major | 0.5 |\n| LOG-01 | B | major | 0.5 |", "повторно"),
    ("| LOG-01 | A | major | -1 |", "отрицательным"),
    ("| LOG-01 | A | major | 0 |", "больше нуля"),
])
def test_load_rules_text_rejects_bad_content(text, needle):
    with pytest.raises(logic_rules.RulesError) as ei:
        logic_rules.load_rules_text(text, "rules.md")
    assert needle in str(ei.value).lower()


def test_load_rules_bytes_rejects_bad_format_size_encoding():
    with pytest.raises(logic_rules.RulesError) as ei:
        logic_rules.load_rules_bytes(b"| LOG-01 | A | major | 1 |", "rules.pdf")
    assert "формат" in str(ei.value) and ".md" in str(ei.value)
    with pytest.raises(logic_rules.RulesError) as ei:
        logic_rules.load_rules_bytes(b"", "rules.md")
    assert "пуст" in str(ei.value)
    with pytest.raises(logic_rules.RulesError) as ei:
        logic_rules.load_rules_bytes(b"\xff\xfe\x00bad", "rules.txt")
    assert "UTF-8" in str(ei.value)
    big = b"| LOG-01 | A | major | 1 |\n" * 5000
    with pytest.raises(logic_rules.RulesError) as ei:
        logic_rules.load_rules_bytes(big, "rules.md")
    assert "большой" in str(ei.value)
    with pytest.raises(logic_rules.RulesError) as ei:
        logic_rules.load_rules_file(ROOT / "fixtures" / "nope_rules.md")
    assert "не найден" in str(ei.value)


def test_load_rules_bytes_accepts_utf8_bom_and_markdown():
    rules = logic_rules.load_rules_bytes(
        "\ufeff| LOG-05 | Критерий | minor | 1 |".encode("utf-8"), "Мои правила.md")
    assert rules["name"] == "Мои правила.md"
    assert rules["codes"] == ["LOG-05"] and rules["rules"]["LOG-05"]["severity"] == "minor"


# --- dry-run с пользовательскими правилами -------------------------------------

def test_dry_run_uses_custom_weights_and_severity_and_skips_unknown():
    cfg = _cfg(logic_rules=logic_rules.load_rules_text(CUSTOM_RULES, "my_rules.md"))
    # цель не сформулирована (LOG-01 defect, major), заключение есть (LOG-09 ok,
    # critical), LOG-77 в оффлайне не проверяется → not_applicable.
    out = orchestrate(STRUCT_NO_GOAL, cfg)
    logic = out["meta"]["agent_meta"]["logic"]
    assert logic["criteria_version"] == "custom"
    lr = logic["logic_rules"]
    assert lr["name"] == "my_rules.md" and lr["criteria"] == 3
    assert lr["evaluated"] == 2 and lr["offline_skipped"] == ["LOG-77"]
    checks = {c["code"]: c for c in out["meta"]["checks"]["logic"]}
    assert set(checks) == {"LOG-01", "LOG-09", "LOG-77"}
    assert checks["LOG-01"]["status"] == "defect" and checks["LOG-01"]["severity"] == "major"
    assert checks["LOG-09"]["status"] == "ok"
    assert checks["LOG-77"]["status"] == "not_applicable"
    # вес: LOG-09 0.30 из (0.50 + 0.30) = 0.375; LOG-77 (0.20) не в знаменателе
    assert out["scores"]["logic"] == pytest.approx(0.375)
    # major-дефект не даёт fail агенту; итог 0.6875 ниже порога → pass_with_remarks
    verdict = agent_logic(STRUCT_NO_GOAL, cfg)
    assert verdict["status"] == "pass" and verdict["score"] == pytest.approx(0.375)
    assert out["status"] == "pass_with_remarks"
    assert [f["code"] for f in out["findings"]] == ["LOG-01"]
    assert out["findings"][0]["severity"] == "major"
    assert out["meta"]["logic_rules"]["name"] == "my_rules.md"
    assert out["meta"]["logic_rules"]["criteria"] == 3
    assert out["meta"]["logic_rules"]["codes"] == ["LOG-01", "LOG-09", "LOG-77"]
    # текст критериев из файла правил в результат/историю не попадает
    dumped = json.dumps(out, ensure_ascii=False)
    assert "УНИКАЛЬНЫЙ КРИТЕРИЙ" not in dumped
    assert "оформление списка литературы" not in dumped


def test_dry_run_custom_critical_defect_fails_logic():
    rules = logic_rules.load_rules_text(
        "| LOG-01 | Цель работы | critical | 0.6 |\n"
        "| LOG-09 | Заключение | critical | 0.4 |\n", "crit.md")
    cfg = _cfg(logic_rules=rules)
    out = orchestrate(STRUCT_NO_GOAL, cfg)
    verdict = agent_logic(STRUCT_NO_GOAL, cfg)
    assert verdict["status"] == "fail" and verdict["score"] == pytest.approx(0.4)
    assert out["status"] == "fail"
    assert {f["code"] for f in out["findings"]} == {"LOG-01"}
    # severity из файла: оба критерия major → нет fail, итог 0.6 → замечания
    rules2 = logic_rules.load_rules_text(
        "| LOG-01 | Цель работы | major | 0.8 |\n"
        "| LOG-09 | Заключение | major | 0.2 |\n", "crit2.md")
    cfg2 = _cfg(logic_rules=rules2)
    out2 = orchestrate(STRUCT_NO_GOAL, cfg2)
    verdict2 = agent_logic(STRUCT_NO_GOAL, cfg2)
    assert verdict2["status"] == "pass" and verdict2["score"] == pytest.approx(0.2)
    assert out2["scores"]["logic"] == pytest.approx(0.2)
    assert out2["status"] == "pass_with_remarks"


def test_default_dry_run_has_no_logic_rules_meta():
    out = orchestrate(GOOD, _cfg())
    assert "logic_rules" not in out["meta"]
    assert out["meta"]["agent_meta"]["logic"]["criteria_version"] == "v1.0"
    assert {c["code"] for c in out["meta"]["checks"]["logic"]} == {
        "LOG-01", "LOG-04", "LOG-08", "LOG-09"}


# --- облачный режим: промпт, нормализация, кэш, перепроверка -------------------

class _FakeCloudRules:
    def __init__(self, logic_payload=None, recheck=None, rd_payload=None):
        self.calls = []
        self.logic_payload = logic_payload or {"status": "pass", "items": []}
        self.rd_payload = rd_payload or {"status": "pass", "score": 1.0, "items": []}
        self.recheck = recheck

    def __call__(self, messages, cfg):
        self.calls.append(messages)
        sysmsg = messages[0]["content"]
        if "контролёр качества" in sysmsg:
            return json.dumps(self.recheck or {"checks": []}, ensure_ascii=False)
        if "нормоконтролёр" in sysmsg:
            return json.dumps(self.rd_payload, ensure_ascii=False)
        return json.dumps(self.logic_payload, ensure_ascii=False)


def test_cloud_custom_rules_prompt_normalization_and_cache(monkeypatch):
    LLM_CACHE.clear()
    fake = _FakeCloudRules(logic_payload={"status": "fail", "items": [
        # модель заявляет critical, но в файле правил у LOG-10 тяжесть minor
        {"code": "LOG-10", "status": "defect", "severity": "critical",
         "message": "нет методики", "quote": "Текст отчёта"},
        {"code": "LOG-20", "status": "ok", "severity": "minor", "message": "выводы есть"},
        # чужой код не из правил — вес 0, на балл не влияет
        {"code": "LOG-01", "status": "defect", "severity": "critical", "message": "чужой код"},
    ]})
    monkeypatch.setattr(providers, "chat", fake)
    cfg = _cloud_cfg(CLOUD_RULES)
    out = orchestrate(MID, cfg)

    # промпт логики содержит критерии/веса/тяжести из файла
    logic_msgs = [m for m in fake.calls if "загруженного файла правил" in m[0]["content"]]
    assert len(logic_msgs) == 1
    prompt = logic_msgs[0][0]["content"]
    assert "LOG-10 — 0.7, minor: Критерий A: цель и методика согласованы" in prompt
    assert "LOG-20 — 0.3, major: Критерий B: выводы опираются на результаты" in prompt
    assert "rules.md" in prompt
    # RD-промпт не изменился
    rd_msgs = [m for m in fake.calls if "нормоконтролёр" in m[0]["content"]]
    assert len(rd_msgs) == 1 and "LOG-10" not in rd_msgs[0][0]["content"]

    checks = {c["code"]: c for c in out["meta"]["checks"]["logic"]}
    assert checks["LOG-10"]["severity"] == "minor"          # тяжесть принудительно из файла
    assert checks["LOG-10"]["status"] == "defect"
    assert checks["LOG-20"]["severity"] == "major" and checks["LOG-20"]["status"] == "ok"
    # чужой код LOG-01 (нет в файле правил) не получает critical и не влияет на балл
    assert checks["LOG-01"]["severity"] == "major"
    assert out["scores"]["logic"] == pytest.approx(0.3)
    # LOG-10 minor (не critical) → агент pass; итог 0.65 < 0.7 → pass_with_remarks
    rules_obj = logic_rules.load_rules_text(CLOUD_RULES, "rules.md")
    v = orchestrate_mod.normalize_cloud_verdict(
        "logic", json.dumps(fake.logic_payload, ensure_ascii=False),
        code_meta=orchestrate_mod._logic_code_meta(rules_obj), force_severity=True)
    assert v["status"] == "pass" and v["score"] == pytest.approx(0.3)
    assert out["status"] == "pass_with_remarks"
    assert out["meta"]["logic_rules"]["name"] == "rules.md"
    assert out["meta"]["logic_rules"]["criteria"] == 2
    assert out["meta"]["agent_meta"]["logic"]["logic_rules"]["criteria"] == 2

    # повторный запуск с теми же правилами — ответы из кэша
    calls_before = len(fake.calls)
    out2 = orchestrate(MID, cfg)
    assert len(fake.calls) == calls_before
    assert out2["meta"]["cache_hits"] == 2 and out2["scores"] == out["scores"]

    # другие правила (изменён текст/вес) → другой промпт и другой ключ кэша
    other = logic_rules.load_rules_text(
        "| LOG-10 | Критерий A: изменённая формулировка | minor | 0.4 |\n"
        "| LOG-20 | Критерий B: выводы опираются на результаты | major | 0.6 |\n",
        "rules.md")
    cfg2 = _cloud_cfg(CLOUD_RULES)
    cfg2["logic_rules"] = other
    out3 = orchestrate(MID, cfg2)
    new_calls = fake.calls[calls_before:]
    # RD-промпт/текст прежние → RD из кэша; логика с новым промптом — новый вызов
    assert len(new_calls) == 1
    assert "изменённая формулировка" in new_calls[0][0]["content"]
    assert out3["scores"]["logic"] == pytest.approx(0.6)
    assert out3["meta"]["cache_hits"] == 1
    assert out3["meta"]["logic_rules"]["criteria"] == 2


def test_cloud_recheck_recomputes_score_with_custom_rules(monkeypatch):
    LLM_CACHE.clear()
    fake = _FakeCloudRules(
        logic_payload={"items": [
            {"code": "LOG-10", "status": "defect", "severity": "minor",
             "message": "спорно", "quote": "Текст отчёта"},
            {"code": "LOG-20", "status": "ok", "severity": "major", "message": "ок"},
        ]},
        recheck={"checks": [
            {"code": "LOG-10", "quote": "Текст отчёта", "verdict": "reject",
             "reason": "критерий выполнен"},
        ]},
    )
    monkeypatch.setattr(providers, "chat", fake)
    out = orchestrate(MID, _cloud_cfg(CLOUD_RULES, recheck=True))
    logic = out["meta"]["agent_meta"]["logic"]
    rc = logic["recheck"]
    assert rc["mode"] == "model" and rc["confirmed"] == 0 and rc["rejected"] == 1
    # отклонённый LOG-10 (0.7) снят → балл 1.0 по весам пользовательских правил
    assert out["scores"]["logic"] == 1.0
    assert not any(f["code"] == "LOG-10" for f in out["findings"])
    assert out["status"] == "pass"
    checks = {c["code"]: c for c in out["meta"]["checks"]["logic"]}
    assert checks["LOG-10"]["status"] == "ok" and checks["LOG-10"]["recheck_verdict"] == "reject"


def test_cloud_fallback_with_custom_rules_uses_offline_custom(monkeypatch):
    monkeypatch.delenv("CLOUD_AI_API_KEY", raising=False)
    cfg = _cloud_cfg(CUSTOM_RULES)
    cfg["cloud_ai"]["api_key"] = ""
    out = orchestrate(BAD, cfg)
    assert out["meta"]["fallback_agents"] == ["rd", "logic"]
    logic = out["meta"]["agent_meta"]["logic"]
    assert logic.get("fallback") is True
    assert logic["criteria_version"] == "custom"
    assert logic["logic_rules"]["name"] == "rules.md"
    assert {c["code"] for c in out["meta"]["checks"]["logic"]} == {"LOG-01", "LOG-09", "LOG-77"}
    assert out["meta"]["logic_rules"]["criteria"] == 3


# --- GUI/API -------------------------------------------------------------------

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


def _get_json_request(req: urllib.request.Request, timeout: float = 10) -> dict:
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read())


def _post_form(url: str, fields: dict) -> dict:
    body = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(url, data=body,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    return _get_json_request(req, timeout=10)


def _wait_job(base: str, job_id: str, timeout: float = 20) -> dict:
    deadline = time.time() + timeout
    job = None
    while time.time() < deadline:
        job = _get_json(f"{base}/api/job/{job_id}")
        if job["state"] in ("done", "error"):
            return job
        time.sleep(0.03)
    raise AssertionError(f"job {job_id} not finished: {job and job.get('state')}")


def _multipart(fields: dict, files: dict | None = None):
    """files: {field: (filename, bytes)}."""
    boundary = "----rdrulesboundary42"
    chunks = []
    for k, v in fields.items():
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        )
    for field, (filename, data) in (files or {}).items():
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; '
            f'filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode()
        )
        chunks.append(data + b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def test_gui_multipart_logic_rules_end_to_end(gui_server):
    import gui
    body, ctype = _multipart(
        {"provider": "dry-run", "text": MID, "recheck": "0", "use_cache": "0"},
        files={"logic_rules": ("мои_правила.md", CUSTOM_RULES.encode("utf-8"))},
    )
    req = urllib.request.Request(gui_server + "/api/check", data=body,
                                 headers={"Content-Type": ctype})
    out = _get_json_request(req)
    job = _wait_job(gui_server, out["job_id"])
    assert job["state"] == "done", job.get("error")
    result = job["result"]["result"]
    lr = result["meta"]["logic_rules"]
    assert lr["name"] == "мои_правила.md" and lr["criteria"] == 3 and lr["mode"] == "custom"
    checks = {c["code"]: c for c in result["meta"]["checks"]["logic"]}
    assert set(checks) == {"LOG-01", "LOG-09", "LOG-77"}
    assert checks["LOG-77"]["status"] == "not_applicable"

    # история: имя/хэш/число критериев, но не текст правил и не ключ API
    entry = _get_json(f"{gui_server}/api/history/{out['history_id']}")["entry"]
    assert entry["logic_rules_name"] == "мои_правила.md"
    assert entry["logic_rules_count"] == 3
    assert len(entry["logic_rules_sha256"]) == 64
    raw_db = Path(gui.HISTORY.path).read_bytes().decode("utf-8", "ignore")
    assert "мои_правила.md" in raw_db
    assert "УНИКАЛЬНЫЙ КРИТЕРИЙ" not in raw_db
    assert "УНИКАЛЬНЫЙ КРИТЕРИЙ" not in json.dumps(entry, ensure_ascii=False)
    listing = _get_json(gui_server + "/api/history?q=" + urllib.parse.quote("мои_правила"))
    assert listing["total"] == 1
    cfg = _get_json(gui_server + "/api/config")
    assert cfg["logic_rules"]["max_bytes"] == logic_rules.MAX_RULES_BYTES
    assert cfg["logic_rules"]["default"]["criteria"] == 9


def test_gui_urlencoded_logic_rules_text_and_redaction(gui_server):
    import gui
    fields = {"text": GOOD, "provider": "dry-run", "use_cache": "0",
              "logic_rules": CUSTOM_RULES,
              "logic_rules_name": "правила_" + FAKE_KEY + ".md"}
    out = _post_form(gui_server + "/api/check", fields)
    job = _wait_job(gui_server, out["job_id"])
    assert job["state"] == "done", job.get("error")
    result = job["result"]["result"]
    assert result["meta"]["logic_rules"]["criteria"] == 3
    entry = _get_json(f"{gui_server}/api/history/{out['history_id']}")["entry"]
    assert "‹скрыто›" in entry["logic_rules_name"]
    assert FAKE_KEY not in entry["logic_rules_name"]
    assert len(entry["logic_rules_sha256"]) == 64  # sha256 не маскируется
    raw_db = Path(gui.HISTORY.path).read_bytes().decode("utf-8", "ignore")
    assert FAKE_KEY not in raw_db


def test_gui_rejects_bad_logic_rules_without_history(gui_server):
    cases = [
        ("rules.pdf", CUSTOM_RULES.encode("utf-8"), "формат"),
        ("rules.md", b"", "пуст"),
        ("rules.md", b"prosto tekst bez tablicy", "не найдено критериев"),
        ("rules.txt", b"\xff\xfe\x00bad", "UTF-8"),
        ("rules.md", (b"| LOG-01 | A | major | 1 |\n" * 5000), "большой"),
    ]
    for filename, data, needle in cases:
        body, ctype = _multipart(
            {"provider": "dry-run", "text": MID},
            files={"logic_rules": (filename, data)},
        )
        req = urllib.request.Request(gui_server + "/api/check", data=body,
                                     headers={"Content-Type": ctype})
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req, timeout=10)
        assert exc.value.code == 400, (filename, needle)
        err = json.loads(exc.value.read().decode("utf-8"))["error"]
        assert needle in err, (filename, needle, err)
    assert _get_json(gui_server + "/api/history")["total"] == 0


def test_spa_has_logic_rules_upload_and_no_duplicate_ids(gui_server):
    import re
    page = urllib.request.urlopen(gui_server + "/", timeout=5).read().decode("utf-8")
    for marker in ("3 · Правила логики", "rulesDrop", "rulesFile", "rulesPick",
                   "rulesClear", "rulesName", "rulesTitle", "rulesHint",
                   "state.rulesFile", "fd.append('logic_rules'",
                   "logic_rules", "logic_rules_name", "not_applicable",
                   'accept=".md,.txt,.markdown"'):
        assert marker in page, marker
    ids = re.findall(r'id="([A-Za-z0-9_-]+)"', page)
    assert len(ids) == len(set(ids)), "дублирующиеся id в SPA"


# --- CLI -----------------------------------------------------------------------

def test_cli_logic_rules_flag(tmp_path):
    rules_file = tmp_path / "my_rules.md"
    rules_file.write_text(CUSTOM_RULES, encoding="utf-8")
    p = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "run.py"),
         "--report", "fixtures/report_mid.txt", "--config", "config.yaml",
         "--logic-rules", str(rules_file)],
        capture_output=True, text=True, cwd=str(ROOT), encoding="utf-8")
    assert p.returncode == 0, p.stderr
    out = json.loads(p.stdout)
    assert out["meta"]["logic_rules"]["name"] == "my_rules.md"
    assert out["meta"]["logic_rules"]["criteria"] == 3
    assert {c["code"] for c in out["meta"]["checks"]["logic"]} == {"LOG-01", "LOG-09", "LOG-77"}

    bad = tmp_path / "rules.pdf"
    bad.write_text(CUSTOM_RULES, encoding="utf-8")
    p2 = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "run.py"),
         "--report", "fixtures/report_mid.txt", "--config", "config.yaml",
         "--logic-rules", str(bad)],
        capture_output=True, text=True, cwd=str(ROOT), encoding="utf-8")
    assert p2.returncode == 2
    assert "файл правил логики" in p2.stderr and "формат" in p2.stderr


# --- история: миграция старой БД -------------------------------------------------

def test_history_migrates_old_db_and_stores_rules_meta(tmp_path):
    db = tmp_path / "old_history.db"
    conn = sqlite3.connect(str(db))
    conn.executescript(
        """
        CREATE TABLE history (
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
            error TEXT, rd REAL, logic REAL, total REAL,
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
        INSERT INTO history (created_at, status, file_name) VALUES (1.0, 'done', 'old.txt');
        """
    )
    conn.commit()
    conn.close()

    store = HistoryStore(db)
    try:
        old = store.list_history()["entries"][0]
        assert old["file_name"] == "old.txt"
        assert old["logic_rules_name"] == "" and old["logic_rules_count"] == 0
        hid = store.add_history(
            file_name="new.txt", logic_rules_name="rules.md",
            logic_rules_sha="a" * 64, logic_rules_count=4,
        )
        store.finish_history(hid, payload={"result": {"status": "pass", "meta": {}}})
        entry = store.get_history(hid)
        assert entry["logic_rules_name"] == "rules.md"
        assert entry["logic_rules_sha256"] == "a" * 64
        assert entry["logic_rules_count"] == 4
    finally:
        store.close()
