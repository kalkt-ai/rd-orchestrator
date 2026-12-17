"""Оркестратор: маршрутизация на агентов, таймауты/ретраи, агрегация (D4).

Этап 1: интеграция с чистым правилом агрегации `aggregate.aggregate_verdict`
(решение D4, реализовано). Маршрутизация на реальных агентов, таймауты/ретраи
и частичный результат — Этап 3 (PLAN.md). Заглушка `orchestrate()` уже
делегирует правилу D4 с dry-run баллами из config.yaml — это точка
интеграции для Этапа 3: здесь появятся вызовы агентов РД и логики (один
усечённый текст, таймаут config["timeout_sec"], один ретрай config["retries"],
при отказе — partial: true + finding AGENT_UNAVAILABLE).
"""

from __future__ import annotations

from pathlib import Path

from aggregate import aggregate_verdict


def orchestrate(report_text: str, config: dict) -> dict:
    """Свести вердикты агентов по D4 (v1.0 dry-run: баллы из config.dry_run).

    Этап 3 заменит источник баллов реальными вызовами агентов, правило
    агрегации не меняется.
    """
    dr = config.get("dry_run", {})
    w = config.get("weights", {"rd": 0.5, "logic": 0.5})
    verdict = aggregate_verdict(
        dr.get("rd_status", "pass"), float(dr.get("rd_score", 1.0)),
        dr.get("logic_status", "pass"), float(dr.get("logic_score", 1.0)),
        weights=w, threshold=config.get("threshold"),
    )
    return {
        "status": verdict["status"],
        "scores": {"rd": float(dr.get("rd_score", 1.0)), "logic": float(dr.get("logic_score", 1.0)),
                   "total": verdict["total"]},
        "findings": [],
        "partial": False,
        "meta": {"version": "v1.0", "mode": config.get("mode", "dry-run"),
                 "threshold_used": config.get("threshold"),
                 "weights_used": dict(w)},
    }
