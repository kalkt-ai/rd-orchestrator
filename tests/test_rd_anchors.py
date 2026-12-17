"""Тесты доработок v1.1: правила РД и якоря в тексте, кэш ответов модели,
перепроверка замечаний, события конвейера и анимация в GUI.

Всё оффлайн: сеть и реальные ключи не используются (dry-run, фейковый chat,
локальный HTTP-сервер на 127.0.0.1).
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

import providers  # noqa: E402
import rd_rules  # noqa: E402
from cache import TTLCache, make_key  # noqa: E402
from jobs import JobQueue  # noqa: E402
from orchestrate import (  # noqa: E402
    LLM_CACHE, _RE_UNIT_NOSPACE, normalize_cloud_verdict, orchestrate,
    recheck_deterministic,
)
from report_pdf import build_pdf, report_html, report_json  # noqa: E402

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


def _cloud_cfg(**overrides):
    base = _cfg(
        provider="cloudru",
        mode="cloud_ai",
        cloud_ai={"provider": "cloudru", "api_key": FAKE_KEY,
                  "model": "GigaChat/GigaChat-4-708B-A41"},
    )
    base.update(overrides)
    return base


@pytest.fixture(autouse=True)
def _clean_llm_cache():
    LLM_CACHE.clear()
    yield
    LLM_CACHE.clear()


# --- каталог правил РД и якоря -------------------------------------------------

def test_rules_catalog_parsed_from_checklist():
    rules = rd_rules.load_rules()
    assert len(rules) == 59
    r16 = rules["RD-16"]
    assert r16["clause"] == "5.1"
    assert r16["severity"] == "major"
    assert r16["scope"] == "text"
    assert "точк" in r16["requirement"].lower() or "заголов" in r16["requirement"].lower()
    assert rules["RD-08"]["severity"] == "critical"
    assert rd_rules.rule_info("rd-30")["clause"] == "5.6"
    assert rd_rules.rule_info("XX-99") is None


def test_recommendation_known_and_fallback():
    assert "заголов" in rd_rules.recommendation("RD-16").lower()
    generic = rd_rules.recommendation("RD-01")
    assert "РД" in generic
    assert rd_rules.recommendation("XX-99").startswith("Приведите")


def test_find_anchor_exact_line_column_and_section():
    quote = "Мощность вентилятора в установке составляет 100кВт при температуре 40°С,"
    a = rd_rules.find_anchor(MID, quote)
    assert a["found"] is True and a["kind"] == "quote" and a["partial"] is False
    lines = MID.splitlines()
    assert quote in lines[a["line"] - 1]
    assert a["section"] == "2.1 Расчётный пример"
    assert a["column"] == lines[a["line"] - 1].find(quote) + 1
    assert MID[a["start"]:a["end"]] == quote
    assert a["fragment"] == quote
    assert "строка 28" in rd_rules.anchor_label(a)


def test_find_anchor_handles_extra_spaces_and_partial_quote():
    # лишние пробелы в цитате — нормализуем и всё равно находим
    spaced = rd_rules.find_anchor(MID, "Мощность   вентилятора\tв установке")
    assert spaced["found"] and spaced["kind"] == "quote"
    # модель склеила цитату с выдуманной строкой — находим реальную строку
    partial = rd_rules.find_anchor(
        MID,
        "Выдуманное начало цитаты\n"
        "Мощность вентилятора в установке составляет 100кВт при температуре 40°С,",
    )
    assert partial["found"] and partial["kind"] == "partial" and partial["partial"] is True
    assert partial["fragment"].startswith("Мощность вентилятора")


def test_find_anchor_not_found_and_empty():
    a = rd_rules.find_anchor(MID, "этой цитаты в тексте точно нет")
    assert a["found"] is False and a["kind"] == "not_found" and a["line"] is None
    assert "не найдена" in rd_rules.anchor_label(a)
    assert rd_rules.find_anchor(MID, "")["found"] is False
    assert rd_rules.find_anchor("", "что-то")["found"] is False


def test_enrich_finding_adds_rule_anchor_recommendation():
    f = {"agent": "rd", "code": "RD-16", "status": "defect", "severity": "major",
         "message": "заголовок с точкой", "quote": "1.1 Обязательные элементы."}
    out = rd_rules.enrich_finding(f, MID)
    assert out["rule"]["code"] == "RD-16" and out["rule"]["clause"] == "5.1"
    assert out["rule"]["requirement"]
    assert out["anchor"]["found"] is True and out["anchor"]["line"] == 13
    assert out["anchor"]["section"] == "1.1 Обязательные элементы"
    assert out["recommendation"]
    assert out["verified"] is True


def test_enrich_finding_missing_structure_and_bad_quote():
    missing = {"agent": "rd", "code": "RD-08", "status": "defect", "severity": "critical",
               "message": "нет введения", "quote": "отсутствует: Введение"}
    rd_rules.enrich_finding(missing, MID)
    assert missing["anchor"]["kind"] == "missing" and missing["anchor"]["found"] is False
    assert missing["verified"] is True

    bogus = {"agent": "rd", "code": "RD-30", "status": "defect", "severity": "major",
             "message": "модель выдумала цитату", "quote": "100кВт в тексте которого нет"}
    rd_rules.enrich_finding(bogus, MID)
    assert bogus["anchor"]["found"] is False and bogus["verified"] is False
    assert bogus["rule"]["clause"] == "5.6"

    logic = {"agent": "logic", "code": "LOG-04", "status": "defect", "severity": "major",
             "message": "бездоказательный маркер", "quote": "результаты очевидно стабильны"}
    rd_rules.enrich_finding(logic, MID)
    assert "rule" not in logic  # у логики свои критерии, не РД
    assert logic["anchor"]["found"] is True and logic["verified"] is True


def test_unit_regex_accepts_space_and_rejects_glued():
    assert _RE_UNIT_NOSPACE.search("100кВт")
    assert _RE_UNIT_NOSPACE.search("40°С")
    assert _RE_UNIT_NOSPACE.search("40°C")
    assert not _RE_UNIT_NOSPACE.search("100 кВт")
    assert not _RE_UNIT_NOSPACE.search("40 °С")
    assert not _RE_UNIT_NOSPACE.search("степень 40 без единицы")


def test_orchestrate_dry_run_enriches_all_findings_with_anchors():
    res = orchestrate(MID, _cfg(), report_path="fixtures/report_mid.txt")
    assert res["status"] == "pass_with_remarks"
    rd_findings = [f for f in res["findings"] if f["agent"] == "rd"]
    assert [f["code"] for f in rd_findings] == ["RD-16", "RD-27", "RD-30"]
    for f in rd_findings:
        assert f["rule"]["code"] == f["code"]
        assert f["rule"]["clause"] and f["rule"]["requirement"]
        assert f["recommendation"]
        assert f["anchor"]["found"] is True and f["verified"] is True
        line = MID.splitlines()[f["anchor"]["line"] - 1]
        assert f["quote"][:40] in line
        assert f["anchor"]["section"]
    logic_findings = [f for f in res["findings"] if f["agent"] == "logic"]
    assert [f["code"] for f in logic_findings] == ["LOG-04"]
    assert logic_findings[0]["anchor"]["found"] is True

    bad = orchestrate(BAD, _cfg(), report_path="fixtures/report_bad.txt")
    rd08 = next(f for f in bad["findings"] if f["code"] == "RD-08")
    assert rd08["rule"]["clause"] == "4"
    assert rd08["anchor"]["kind"] == "missing" and rd08["verified"] is True
    for f in bad["findings"]:
        assert "anchor" in f and "verified" in f


# --- кэш ответов модели ----------------------------------------------------------

def test_ttl_cache_hit_miss_eviction_expiry_and_clear():
    c = TTLCache(max_entries=2, ttl_sec=60)
    assert c.get("a") is None
    c.set("a", 1)
    c.set("b", 2)
    assert c.get("a") == 1  # "a" становится самым свежим (LRU)
    c.set("c", 3)           # вытесняется "b" — самая старая запись
    assert c.get("b") is None
    assert c.get("a") == 1 and c.get("c") == 3
    st = c.stats()
    assert st["entries"] == 2 and st["hits"] == 3 and st["misses"] >= 2
    assert 0.0 <= st["hit_rate"] <= 1.0
    assert c.clear() == 2
    assert c.stats()["entries"] == 0 and c.stats()["hits"] == 0

    short = TTLCache(max_entries=4, ttl_sec=0.02)
    short.set("x", 1)
    time.sleep(0.05)
    assert short.get("x") is None
    assert short.stats()["entries"] == 0
    assert make_key("a", 1) == make_key("a", 1) != make_key("a", 2)


def _verdict_json(agent, defect_codes=()):
    defects = set(defect_codes)
    codes = (("RD-08", 0.40, "critical"), ("RD-16", 0.15, "major"), ("RD-20", 0.15, "major"),
             ("RD-27", 0.15, "major"), ("RD-30", 0.15, "major")) if agent == "rd" else (
        ("LOG-01", 0.25, "major"), ("LOG-04", 0.25, "major"),
        ("LOG-08", 0.25, "major"), ("LOG-09", 0.25, "critical"))
    quotes = {
        "RD-16": "1.1 Обязательные элементы.",
        "RD-27": "Lпр = Мпр Куд Кпр,       (2.1)",
        "RD-30": "Мощность вентилятора в установке составляет 100кВт при температуре 40°С,",
        "LOG-04": "Таким образом, задачи выполнены, и результаты очевидно стабильны.",
    }
    items = []
    for code, weight, sev in codes:
        items.append({
            "code": code, "status": "defect" if code in defects else "ok",
            "severity": sev, "message": "нарушение" if code in defects else "выполнено",
            "quote": quotes.get(code, ""), "confidence": 0.9,
        })
    total = sum(w for _, w, _ in codes)
    ok = sum(w for c, w, _ in codes if c not in defects)
    return json.dumps({"status": "pass", "score": round(ok / total, 3), "items": items},
                      ensure_ascii=False)


class _FakeCloud:
    """Фейковый providers.chat: отвечает по типу системного промпта."""

    def __init__(self, rd_defects=("RD-16", "RD-30"), logic_defects=(),
                 recheck=None, fail_recheck=False):
        self.calls = []
        self.rd_defects = tuple(rd_defects)
        self.logic_defects = tuple(logic_defects)
        self.recheck = recheck or {"checks": [
            {"code": "RD-16", "quote": "1.1 Обязательные элементы.", "verdict": "confirm",
             "reason": "заголовок с точкой"},
            {"code": "RD-30", "quote": "100кВт", "verdict": "reject",
             "reason": "пробел в исходнике есть"},
        ]}
        self.fail_recheck = fail_recheck

    def __call__(self, messages, cfg):
        self.calls.append(messages)
        sysmsg = messages[0]["content"]
        if "контролёр качества" in sysmsg:
            if self.fail_recheck:
                raise RuntimeError("recheck model down")
            return json.dumps(self.recheck, ensure_ascii=False)
        if "нормоконтролёр" in sysmsg:
            return _verdict_json("rd", self.rd_defects)
        return _verdict_json("logic", self.logic_defects)


def test_cloud_cache_hit_on_second_run_and_disable_switch(monkeypatch):
    fake = _FakeCloud()
    monkeypatch.setattr(providers, "chat", fake)
    cfg = _cloud_cfg()
    events1 = []
    out1 = orchestrate(MID, cfg, on_event=events1.append)
    assert len(fake.calls) == 2
    assert out1["meta"]["cache_hits"] == 0
    assert not any(e["type"] == "cache_hit" for e in events1)
    assert out1["findings"][0]["rule"]["clause"] == "5.1"
    assert out1["findings"][0]["anchor"]["found"] is True

    events2 = []
    out2 = orchestrate(MID, cfg, on_event=events2.append)
    assert len(fake.calls) == 2  # повторно модель не вызывалась
    assert out2["meta"]["cache_hits"] == 2
    assert [e["agent"] for e in events2 if e["type"] == "cache_hit"] == ["rd", "logic"]
    assert out2["status"] == out1["status"] and out2["scores"] == out1["scores"]
    assert LLM_CACHE.stats()["hits"] >= 2

    # с выключенным кэшем запросы уходят в модель снова
    off = _cloud_cfg(cache={"enabled": False})
    out3 = orchestrate(MID, off)
    assert len(fake.calls) == 4
    assert out3["meta"]["cache_hits"] == 0

    # другой ключ — другой ключ кэша (секрет не смешивается с чужим)
    other = _cloud_cfg()
    other["cloud_ai"] = dict(other["cloud_ai"])
    other["cloud_ai"]["api_key"] = FAKE_KEY.replace("0123456789abcdef", "fedcba9876543210")
    orchestrate(MID, other)
    assert len(fake.calls) == 6


def test_cloud_events_include_cache_hit_and_recheck(monkeypatch):
    fake = _FakeCloud(rd_defects=("RD-16", "RD-30"))
    monkeypatch.setattr(providers, "chat", fake)
    cfg = _cloud_cfg(recheck=True)
    events = []
    out = orchestrate(MID, cfg, on_event=events.append)
    types = [e["type"] for e in events]
    assert types[0] == "orchestrator"
    assert "agent_start" in types and "agent_done" in types
    assert "recheck_start" in types and "recheck_done" in types
    assert "aggregate" in types

    # RD-30 отклонён перепроверкой → снято, балл РД пересчитан: 0.85
    rd_done = next(e for e in events if e["type"] == "agent_done" and e["agent"] == "rd")
    assert rd_done["score"] == 0.85 and rd_done["defects"] == 1
    rd_rc = next(e for e in events if e["type"] == "recheck_done" and e["agent"] == "rd")
    assert rd_rc["confirmed"] == 1 and rd_rc["rejected"] == 1 and rd_rc["mode"] == "model"
    assert out["meta"]["recheck_used"] is True
    assert [f["code"] for f in out["findings"]] == ["RD-16"]
    assert out["findings"][0]["recheck_verdict"] == "confirm"
    assert out["findings"][0]["anchor"]["line"] == 13
    assert out["scores"]["rd"] == 0.85
    assert out["scores"]["total"] == pytest.approx(0.925)
    assert out["status"] == "pass"
    rc = out["meta"]["agent_meta"]["rd"]["recheck"]
    assert rc["mode"] == "model"
    assert rc["confirmed"] == 1 and rc["rejected"] == 1 and len(rc["checks"]) == 2
    checks_rd = {c["code"]: c for c in out["meta"]["checks"]["rd"]}
    assert checks_rd["RD-30"]["status"] == "ok"
    assert checks_rd["RD-30"]["recheck_verdict"] == "reject"
    assert checks_rd["RD-16"]["recheck_verdict"] == "confirm"

    # повторный запуск: и ответы агентов, и перепроверка берутся из кэша
    calls_before = len(fake.calls)
    out2 = orchestrate(MID, cfg)
    assert len(fake.calls) == calls_before
    assert out2["meta"]["cache_hits"] == 2
    assert out2["scores"] == out["scores"]


def test_recheck_failure_does_not_lose_result(monkeypatch):
    fake = _FakeCloud(rd_defects=("RD-16",), fail_recheck=True)
    monkeypatch.setattr(providers, "chat", fake)
    events = []
    out = orchestrate(MID, _cloud_cfg(recheck=True), on_event=events.append)
    assert any(e["type"] == "agent_warning" and e["agent"] == "rd" for e in events)
    assert "error" in out["meta"]["agent_meta"]["rd"]["recheck"]
    assert any(f["code"] == "RD-16" for f in out["findings"])  # результат сохранён
    assert out["scores"]["rd"] == 0.85


def test_normalize_cloud_verdict_then_enrich_marks_fabricated_quote(monkeypatch):
    data = json.loads(_verdict_json("rd", ("RD-30",)))
    for it in data["items"]:
        if it["code"] == "RD-30":
            it["quote"] = "фраза которой нет в работе"
    monkeypatch.setattr(providers, "chat", lambda messages, cfg: json.dumps(data, ensure_ascii=False))
    out = orchestrate(MID, _cloud_cfg())
    f = out["findings"][0]
    assert f["code"] == "RD-30" and f["verified"] is False
    assert f["anchor"]["kind"] == "not_found"
    assert f["rule"]["clause"] == "5.6"


# --- перепроверка (детерминированная) -------------------------------------------

def test_recheck_deterministic_rejects_unfounded_and_recomputes():
    verdict = {
        "agent": "rd", "status": "fail", "score": 0.0,
        "items": [
            {"agent": "rd", "code": "RD-08", "status": "ok", "severity": "critical",
             "weight": 0.40, "message": "ok", "quote": ""},
            {"agent": "rd", "code": "RD-16", "status": "defect", "severity": "major",
             "weight": 0.15, "message": "выдумка", "quote": "такой строки в тексте нет"},
            {"agent": "rd", "code": "RD-20", "status": "defect", "severity": "major",
             "weight": 0.15, "message": "реальное", "quote": "1.1 Обязательные элементы."},
        ],
        "meta": {},
    }
    out = recheck_deterministic("rd", verdict, MID)
    rc = out["meta"]["recheck"]
    assert rc["mode"] == "anchor" and rc["confirmed"] == 1 and rc["rejected"] == 1
    assert out["items"][1]["status"] == "ok"
    assert out["items"][1]["recheck_verdict"] == "reject"
    assert out["items"][2]["recheck_verdict"] == "confirm"
    # ок: RD-08 0.40 + снятый RD-16 0.15 = 0.55 из 0.70 → 0.786
    assert out["score"] == 0.786
    assert out["status"] == "pass"  # критичных дефектов не осталось


def test_orchestrate_dry_run_recheck_anchor_mode():
    cfg = _cfg(recheck=True)
    events = []
    res = orchestrate(MID, cfg, on_event=events.append)
    assert res["meta"]["recheck_used"] is True
    rd_rc = res["meta"]["agent_meta"]["rd"]["recheck"]
    logic_rc = res["meta"]["agent_meta"]["logic"]["recheck"]
    assert rd_rc["mode"] == "anchor" and rd_rc["confirmed"] == 3 and rd_rc["rejected"] == 0
    assert logic_rc["mode"] == "anchor" and logic_rc["confirmed"] == 1
    assert any(e["type"] == "recheck_done" and e.get("mode") == "anchor" for e in events)
    assert res["scores"] == orchestrate(MID, _cfg())["scores"]

    bad = orchestrate(BAD, _cfg(recheck=True))
    assert bad["scores"] == orchestrate(BAD, _cfg())["scores"]
    assert bad["status"] == "fail"


def test_cloud_fallback_recheck_uses_anchor_mode(monkeypatch):
    monkeypatch.delenv("CLOUD_AI_API_KEY", raising=False)
    events = []
    out = orchestrate(BAD, _cloud_cfg(recheck=True), on_event=events.append)
    assert out["meta"]["fallback_agents"] == ["rd", "logic"]
    assert [e["type"] for e in events].count("agent_error") == 2
    rc_events = [e for e in events if e["type"] == "recheck_done"]
    assert len(rc_events) == 2 and all(e["mode"] == "anchor" for e in rc_events)
    assert out["meta"]["agent_meta"]["rd"]["recheck"]["mode"] == "anchor"
    assert out["meta"]["agent_meta"]["rd"]["fallback"] is True
    codes = {f["code"] for f in out["findings"]}
    assert "CLOUD_FALLBACK" in codes and "RD-08" in codes


# --- события жизненного цикла и очередь ------------------------------------------

def test_orchestrate_emits_pipeline_events_with_details():
    events = []
    res = orchestrate(MID, _cfg(), report_path="fixtures/report_mid.txt", on_event=events.append)
    types = [e["type"] for e in events]
    assert types == ["orchestrator", "agent_start", "agent_done",
                     "agent_start", "agent_done", "aggregate"]
    orch = events[0]
    assert orch["provider"] == "dry-run" and orch["chars"] == len(MID)
    assert orch["cache_enabled"] is True and orch["recheck"] is False
    starts = [e for e in events if e["type"] == "agent_start"]
    assert [e["agent"] for e in starts] == ["rd", "logic"]
    assert [e["pct"] for e in starts] == [10, 45]
    assert "РД" in starts[0]["label"] and "логик" in starts[1]["label"].lower()
    dones = {e["agent"]: e for e in events if e["type"] == "agent_done"}
    assert dones["rd"]["status"] == "pass" and dones["rd"]["score"] == 0.55
    assert dones["rd"]["defects"] == 3 and dones["rd"]["duration_ms"] >= 0
    assert dones["logic"]["score"] == 0.75 and dones["logic"]["defects"] == 1
    agg = events[-1]
    assert agg["rule"] == "D4" and agg["status"] == res["status"]
    assert agg["total"] == res["scores"]["total"] and agg["threshold"] == 0.7


def test_job_queue_collects_progress_events():
    q = JobQueue(max_jobs=5)

    def fn(progress):
        progress("Этап 1", 30)
        progress.emit("custom_event", value=42, message="привет")
        progress.emit({"type": "second_event"})
        progress.emit("dict_with_fields", pct=77)
        return {"ok": True}

    job_id = q.submit(fn)
    deadline = time.time() + 5
    job = None
    while time.time() < deadline:
        job = q.get(job_id)
        if job and job["state"] in ("done", "error"):
            break
        time.sleep(0.01)
    assert job and job["state"] == "done"
    events = job["events"]
    types = [e["type"] for e in events]
    assert types == ["queued_done", "custom_event", "second_event", "dict_with_fields", "job_done"]
    assert [e["seq"] for e in events] == [1, 2, 3, 4, 5]
    assert all(isinstance(e["ts"], float) for e in events)
    assert events[1]["value"] == 42 and events[1]["message"] == "привет"
    assert events[3]["pct"] == 77


# --- отчёты: правило, якорь, рекомендация -----------------------------------------

def test_report_html_shows_rule_anchor_and_fix():
    res = orchestrate(MID, _cfg())
    doc = report_html(res, "report_mid.txt", "dry-run", "dry-run")
    assert "п. 5.1 РД КнАГУ 013-2016" in doc
    assert "Требование РД" in doc
    assert "Где в работе:" in doc
    assert "раздел «1.1 Обязательные элементы»" in doc
    assert "цитата подтверждена в тексте" in doc
    assert "Как исправить:" in doc
    assert "1.1 Обязательные элементы." in doc
    # в таблице проверенных пунктов есть колонка с пунктом РД
    assert "<th>Пункт РД</th>" in doc and "п. 5.6" in doc


def test_report_json_contains_enriched_findings():
    res = orchestrate(MID, _cfg())
    payload = json.loads(report_json(res, "report_mid.txt", "dry-run", "dry-run"))
    f = payload["result"]["findings"][0]
    assert f["code"] == "RD-16" and f["rule"]["clause"] == "5.1"
    assert f["anchor"]["line"] == 13 and f["verified"] is True
    assert f["recommendation"]


def test_build_pdf_with_anchors_creates_document(tmp_path):
    pytest.importorskip("reportlab")
    res = orchestrate(MID, _cfg())
    out = build_pdf(res, tmp_path / "mid.pdf", "report_mid.txt", "dry-run", "dry-run")
    data = out.read_bytes()
    assert data.startswith(b"%PDF") and len(data) > 3000
    try:
        from pypdf import PdfReader
    except Exception:  # pragma: no cover
        return
    text = "\n".join((p.extract_text() or "") for p in PdfReader(str(out)).pages)
    assert "RD-16" in text
    assert "5.1" in text


def test_report_html_without_findings_ok():
    res = orchestrate(GOOD, _cfg())
    doc = report_html(res, "report_good.txt", "dry-run", "dry-run")
    assert "Замечаний нет" in doc
    assert "<th>Пункт РД</th>" in doc


# --- GUI: разметка конвейера и HTTP API -------------------------------------------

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


def test_gui_page_has_animated_pipeline_and_options(gui_server):
    page = urllib.request.urlopen(gui_server + "/", timeout=5).read().decode("utf-8")
    for marker in ("Конвейер агентов", "node-orch", "node-rd", "node-logic",
                   "node-agg", "node-report", "Журнал агентов", "Перепроверка замечаний моделью",
                   "Кэшировать ответы модели", "Очистить кэш", "useCache", "recheck",
                   "applyEvent", "agent_error", "agent_done", "cache_hit", "recheck_done",
                   "aggregate", "@keyframes spin", "@keyframes flowY"):
        assert marker in page, marker


def test_gui_js_element_ids_exist_and_no_double_lookup(gui_server):
    """Регрессия: el(el('rdBar')) возвращал null и ронял applyEvent
    («Cannot read properties of null (reading 'style')») после вердикта агента."""
    import re
    page = urllib.request.urlopen(gui_server + "/", timeout=5).read().decode("utf-8")
    assert "el(el(" not in page
    ids = set(re.findall(r'id="([A-Za-z0-9_-]+)"', page))
    used = set(re.findall(r"el\('([A-Za-z0-9_-]+)'\)", page))
    for marker in ("'rdBar'", "'logicBar'", '"rdBar"', '"logicBar"'):
        assert marker in page, marker
    assert "@keyframes" in page and "function applyEvent" in page
    assert used <= ids, sorted(used - ids)


def test_gui_cache_endpoints(gui_server):
    LLM_CACHE.clear()
    st = json.loads(urllib.request.urlopen(gui_server + "/api/cache", timeout=5).read())
    assert st["ok"] is True and st["entries"] == 0
    assert {"entries", "max_entries", "ttl_sec", "hits", "misses", "hit_rate"} <= set(st)
    LLM_CACHE.set("probe", "1")
    st = json.loads(urllib.request.urlopen(gui_server + "/api/cache", timeout=5).read())
    assert st["entries"] == 1
    req = urllib.request.Request(gui_server + "/api/cache", data=b"{}",
                                 headers={"Content-Type": "application/json"}, method="POST")
    out = json.loads(urllib.request.urlopen(req, timeout=5).read())
    assert out["ok"] is True and out["cleared"] == 1
    st = json.loads(urllib.request.urlopen(gui_server + "/api/cache", timeout=5).read())
    assert st["entries"] == 0


def test_gui_check_reports_events_anchors_and_recheck(gui_server):
    body = urllib.parse.urlencode({"text": MID, "provider": "dry-run",
                                   "recheck": "1", "use_cache": "0"}).encode()
    req = urllib.request.Request(gui_server + "/api/check", data=body,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    job_id = json.loads(urllib.request.urlopen(req, timeout=10).read())["job_id"]
    deadline = time.time() + 15
    job = None
    while time.time() < deadline:
        job = json.loads(urllib.request.urlopen(f"{gui_server}/api/job/{job_id}", timeout=5).read())
        if job["state"] in ("done", "error"):
            break
        time.sleep(0.03)
    assert job["state"] == "done", job.get("error")
    assert job["progress"] == 100
    types = [e["type"] for e in job["events"]]
    for t in ("queued_done", "extract_start", "extract_done", "orchestrator", "agent_start",
              "recheck_start", "recheck_done", "agent_done", "aggregate", "report", "job_done"):
        assert t in types, t
    assert types.index("extract_done") < types.index("agent_start")
    assert types.index("aggregate") < types.index("report") < types.index("job_done")

    result = job["result"]["result"]
    assert job["result"]["recheck"] is True
    assert result["meta"]["recheck_used"] is True
    assert result["meta"]["text_chars"] == len(MID)
    assert result["meta"]["structure_headings"] == 0
    assert result["meta"]["agent_meta"]["rd"]["recheck"]["mode"] == "anchor"
    rd = [f for f in result["findings"] if f["agent"] == "rd"]
    assert rd and all(f["rule"]["clause"] and f["anchor"]["found"] for f in rd)

    html_doc = urllib.request.urlopen(
        f"{gui_server}/api/job/{job_id}/report.html", timeout=5).read().decode("utf-8")
    assert "Требование РД" in html_doc and "Где в работе:" in html_doc and "Как исправить:" in html_doc
    pdf = urllib.request.urlopen(f"{gui_server}/api/job/{job_id}/report.pdf", timeout=10).read()
    if pdf.startswith(b"%PDF"):
        assert len(pdf) > 3000
    else:  # fallback без reportlab — печатный HTML
        assert b"<html" in pdf


def test_gui_config_exposes_recheck_and_cache_defaults(gui_server):
    cfg = json.loads(urllib.request.urlopen(gui_server + "/api/config", timeout=5).read())
    assert cfg["recheck_default"] is False
    assert cfg["cache_enabled_default"] is True
    assert "cache" in cfg and "cloudru" in cfg["models"]
    health = json.loads(urllib.request.urlopen(gui_server + "/api/health", timeout=5).read())
    assert health["version"] == "v1.1" and "cache" in health
