"""Тесты оркестратора (Этап 3): усечение текста, вызов агентов с таймаутом/
ретраем, частичный результат при отказе, сквозной конвейер на фикстурах.
"""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from orchestrate import (  # noqa: E402
    truncate, estimate_tokens, orchestrate, run_agent, agent_rd, agent_logic,
    AgentUnavailable,
)
from aggregate import aggregate_verdict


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


# --- усечение ------------------------------------------------------------------

def test_truncate_short_text_unchanged():
    text = "короткий отчёт\n" * 3
    assert truncate(text, 1000) == text


def test_truncate_long_keeps_ends_with_join_marker():
    text = "\n".join(f"строка {i}" for i in range(1, 401))
    out = truncate(text, 50)  # бюджет ~200 символов -> по ~100 с каждого конца
    assert out.startswith("строка 1")
    assert out.endswith("строка 400")
    assert "[…]" in out


def test_estimate_tokens_is_positive():
    assert estimate_tokens("абвгд" * 10) > 0


# --- агенты (детерминированные text-scope проверки v1.0) ------------------------

def test_agent_rd_perfect_on_good_fixture():
    text = (ROOT / "fixtures" / "report_good.txt").read_text(encoding="utf-8")
    verdict = agent_rd(text, _cfg())
    assert verdict["status"] == "pass"
    assert verdict["score"] == pytest.approx(1.0)


def test_agent_rd_mid_and_bad_levels():
    mid = (ROOT / "fixtures" / "report_mid.txt").read_text(encoding="utf-8")
    bad = (ROOT / "fixtures" / "report_bad.txt").read_text(encoding="utf-8")
    assert agent_rd(mid, _cfg())["score"] < agent_rd(text=(ROOT / "fixtures" / "report_good.txt").read_text(encoding="utf-8"), config=_cfg())["score"]
    assert agent_rd(bad, _cfg())["status"] == "fail"


def test_agent_logic_good_is_pass_and_bad_is_fail():
    good = (ROOT / "fixtures" / "report_good.txt").read_text(encoding="utf-8")
    bad = (ROOT / "fixtures" / "report_bad.txt").read_text(encoding="utf-8")
    assert agent_logic(good, _cfg())["status"] == "pass"
    assert agent_logic(bad, _cfg())["status"] == "fail"


# --- run_agent: форсированный отказ (детерминированно, без реального таймаута) ---

def test_run_agent_force_unavailable_returns_unavailable():
    cfg = _cfg(dry_run={"force_unavailable": ["rd"]}, timeout_sec=0.01, retries=0)
    res = run_agent(agent_rd, "rd", "текст", cfg)
    assert res["unavailable"] is True
    assert res["status"] == "fail"
    assert res["score"] == 0.0


def test_run_agent_unknown_name_raises():
    with pytest.raises(ValueError):
        run_agent(agent_rd, "ghost", "текст", _cfg())


# --- конвейер: частичный результат при отказе одного агента --------------------

def test_orchestrate_partial_when_one_agent_down():
    cfg = _cfg(dry_run={"force_unavailable": ["logic"]})
    text = (ROOT / "fixtures" / "report_good.txt").read_text(encoding="utf-8")
    out = orchestrate(text, cfg, report_path="fixtures/report_good.txt")
    assert out["partial"] is True
    assert any(f["code"] == "AGENT_UNAVAILABLE" and f["agent"] == "logic" for f in out["findings"])
    assert out["status"] == "fail"  # отказ агента = fail по D4 (баллы 0)


def test_orchestrate_full_pipeline_matches_golden():
    cfg = _cfg()
    text = (ROOT / "fixtures" / "report_good.txt").read_text(encoding="utf-8")
    out = orchestrate(text, cfg, report_path="fixtures/report_good.txt")
    golden = json.loads((ROOT / "fixtures" / "golden_good.json").read_text(encoding="utf-8"))
    g_meta = dict(golden.pop("meta")); out_meta = dict(out.pop("meta"))
    assert out == golden
    assert out_meta["mode"] == g_meta["mode"] == "dry-run"


def test_orchestrate_mid_is_pass_with_remarks_bad_is_fail():
    cfg = _cfg()
    mid = (ROOT / "fixtures" / "report_mid.txt").read_text(encoding="utf-8")
    bad = (ROOT / "fixtures" / "report_bad.txt").read_text(encoding="utf-8")
    assert orchestrate(mid, cfg)["status"] == "pass_with_remarks"
    assert orchestrate(bad, cfg)["status"] == "fail"
