"""Unit-тест правила агрегации D4 (scripts/aggregate.py, чистый код, без LLM).

Покрытие: все комбинации статусов, граница порога (ровно 0.7 => pass),
веса из config и из аргументов, некорректные статусы/веса => ValueError.
"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from aggregate import aggregate_verdict

DEFAULT_CFG = {"weights": {"rd": 0.5, "logic": 0.5}, "threshold": 0.7}


# --- D4: fail любого агента -> итог fail (баллы не спасают) -------------------

@pytest.mark.parametrize("rd,logic", [("fail", "pass"), ("pass", "fail"), ("fail", "fail")])
def test_fail_from_any_agent_forces_fail(rd, logic):
    out = aggregate_verdict(rd, 1.0, logic, 1.0, config=DEFAULT_CFG)
    assert out["status"] == "fail"


def test_fail_even_with_perfect_scores():
    out = aggregate_verdict("fail", 1.0, "fail", 1.0, config=DEFAULT_CFG)
    assert out["status"] == "fail"
    assert out["total"] == 1.0  # баллы считаются всегда, статус — отдельно


# --- pass/pass: порог решает --------------------------------------------------

def test_pass_when_total_at_threshold_boundary():
    # ровно порог => pass (D4: ">= порога")
    out = aggregate_verdict("pass", 0.7, "pass", 0.7, weights={"rd": 1.0, "logic": 0.0}, threshold=0.7)
    assert out["status"] == "pass"
    assert out["total"] == pytest.approx(0.7)


def test_pass_with_remarks_when_below_threshold():
    out = aggregate_verdict("pass", 0.4, "pass", 0.4, weights={"rd": 0.5, "logic": 0.5}, threshold=0.7)
    assert out["status"] == "pass_with_remarks"
    assert out["total"] == pytest.approx(0.4)


def test_pass_when_total_above_threshold():
    out = aggregate_verdict("pass", 0.9, "pass", 0.5, weights={"rd": 0.5, "logic": 0.5}, threshold=0.7)
    assert out["status"] == "pass"
    assert out["total"] == pytest.approx(0.7)


# --- веса: из config и из аргументов -------------------------------------------

def test_weights_from_config():
    cfg = {"weights": {"rd": 0.2, "logic": 0.8}, "threshold": 0.7}
    out = aggregate_verdict("pass", 0.0, "pass", 1.0, config=cfg)
    assert out["total"] == pytest.approx(0.8)


def test_weights_arg_overrides_config():
    out = aggregate_verdict("pass", 1.0, "pass", 0.0, config=DEFAULT_CFG, weights={"rd": 0.9, "logic": 0.1})
    assert out["total"] == pytest.approx(0.9)


def test_default_threshold_when_config_missing():
    out = aggregate_verdict("pass", 1.0, "pass", 1.0)
    assert out["status"] == "pass"
    assert out["total"] == pytest.approx(1.0)


# --- валидация ------------------------------------------------------------------

@pytest.mark.parametrize("bad", ["PASS", "failed", "", None])
def test_invalid_agent_status_raises(bad):
    with pytest.raises(ValueError):
        aggregate_verdict(bad, 1.0, "pass", 1.0, config=DEFAULT_CFG)


def test_invalid_weights_keys_raise():
    with pytest.raises(ValueError):
        aggregate_verdict("pass", 1.0, "pass", 1.0, weights={"rd": 0.5, "lo": 0.5})


def test_weights_out_of_range_raise():
    with pytest.raises(ValueError):
        aggregate_verdict("pass", 1.0, "pass", 1.0, weights={"rd": 1.5, "logic": -0.5})
