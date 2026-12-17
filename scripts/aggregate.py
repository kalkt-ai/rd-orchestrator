"""Правило агрегации вердиктов двух агентов (решение D4, реализовано 17.12).

Чистая функция без LLM-вызовов: детерминирована, тестируема (tests/test_aggr.py).

Правило (D4):
    - fail от любого агента                            -> итог "fail";
    - иначе взвешенные баллы >= config.threshold       -> "pass";
    - иначе                                            -> "pass_with_remarks".

Веса и порог берутся из config.yaml (weights.rd / weights.logic / threshold).
Неизвестный статус агента -> ValueError: отказ агента обрабатывает
оркестратор (таймаут/ретрай, partial: true), а не эта функция.
"""

from __future__ import annotations

VALID_STATUSES = {"pass", "fail"}


def _norm_weights(weights):
    if weights is None:
        weights = {"rd": 0.5, "logic": 0.5}
    w = dict(weights)
    if set(w) != {"rd", "logic"}:
        raise ValueError(f"weights must have exactly rd and logic, got {sorted(w)}")
    if not (0.0 <= w["rd"] <= 1.0 and 0.0 <= w["logic"] <= 1.0):
        raise ValueError("weights must be in [0, 1]")
    return w


def aggregate_verdict(
    rd_status: str,
    rd_score: float,
    logic_status: str,
    logic_score: float,
    *,
    weights: dict | None = None,
    threshold: float | None = None,
    config: dict | None = None,
) -> dict:
    """Свести вердикты агента РД и агента логики в итог по D4.

    Возвращает {"status": ..., "total": ...} (total — взвешенный балл 0..1).
    """
    cfg = config or {}
    weights = _norm_weights(weights or cfg.get("weights"))
    threshold = 0.7 if threshold is None else threshold
    threshold = float(cfg.get("threshold", threshold))
    for name, st in (("rd", rd_status), ("logic", logic_status)):
        if st not in VALID_STATUSES:
            raise ValueError(f"agent {name} status must be pass|fail, got {st!r}")

    total = float(rd_score) * weights["rd"] + float(logic_score) * weights["logic"]
    if rd_status == "fail" or logic_status == "fail":
        status = "fail"
    elif total >= float(threshold):
        status = "pass"
    else:
        status = "pass_with_remarks"
    return {"status": status, "total": round(total, 3)}
