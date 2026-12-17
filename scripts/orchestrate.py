#!/usr/bin/env python3
"""Оркестратор: маршрутизация на агентов, таймауты/ретраи, агрегация (D4).

Этап 0: файл-заглушка с сигнатурой. Реализация — Этап 3 (PLAN.md).
Контракт: `orchestrate(report_text: str, config: dict) -> dict` возвращает
AggregateResult по docs/schema.json (в v3.0 — со findings и partial).
"""

from __future__ import annotations

from pathlib import Path

# TODO(Этап 3): вызвать агента РД и агента логики на одном усечённом тексте,
# TODO(Этап 3): таймаут config["timeout_sec"], один ретрай config["retries"],
# TODO(Этап 3): при отказе — partial: true + finding AGENT_UNAVAILABLE.
# Заглушка v1.0: run.py собирает результат сам; здесь — точка интеграции.


def orchestrate(report_text: str, config: dict) -> dict:
    """Вернуть сводный вердикт. В v1.0 делегирует детерминированную заготовку."""
    # Этап 3 заменит тело реальным вызовом агентов.
    return {"status": "pass", "scores": {"rd": 1.0, "logic": 1.0, "total": 1.0},
            "findings": [], "partial": False,
            "meta": {"version": "v1.0", "mode": config.get("mode", "dry-run"),
                     "threshold_used": config.get("threshold"), "weights_used": config.get("weights")}}
