#!/usr/bin/env python3
"""rd-orchestrator: единственная точка входа (Этап 1 — правило агрегации D4).

v1.0 (dry-run): парсит аргументы, читает config.yaml, сводит вердикты двух
агентов (РД, логика) по чистому правилу aggregate_verdict (D4) и печатает
сводный вердикт по docs/schema.json (детерминированно, без LLM).
Маршрутизация на реальных агентов, таймауты/ретраи, частичный результат —
Этап 3 (scripts/orchestrate.py).

Запуск:  python scripts/run.py --report fixtures/report_good.txt [--config config.yaml]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover — requirements.txt содержит pyyaml
    yaml = None  # type: ignore

from aggregate import aggregate_verdict


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config.yaml"


def load_config(path: Path) -> dict:
    if not path.exists():
        print(f"error: config not found: {path}", file=sys.stderr)
        sys.exit(2)
    if yaml is None:  # pragma: no cover
        print("error: pyyaml not installed; run: pip install -r requirements.txt", file=sys.stderr)
        sys.exit(2)
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def build_result(config: dict, report: str | None, report_path: str) -> dict:
    w = config["weights"]
    dr = config["dry_run"]

    verdict = aggregate_verdict(
        dr["rd_status"], float(dr["rd_score"]),
        dr["logic_status"], float(dr["logic_score"]),
        weights=w, threshold=config["threshold"],
    )

    return {
        "status": verdict["status"],
        "scores": {"rd": float(dr["rd_score"]), "logic": float(dr["logic_score"]),
                   "total": verdict["total"]},
        "findings": [],
        "partial": False,
        "meta": {
            "version": "v1.0",
            "mode": config["mode"],
            "threshold_used": config["threshold"],
            "weights_used": {"rd": w["rd"], "logic": w["logic"]},
            "report": report_path,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="rd-orchestrator",
        description="Мультиагентный оркестратор проверки отчётов (РД + логика). v1.0 dry-run.",
    )
    parser.add_argument("--report", required=True, help="путь к отчёту (.txt)")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG), help="путь к config.yaml")
    args = parser.parse_args()

    config = load_config(Path(args.config))
    report_text = None
    if args.report:
        rp = Path(args.report)
        if rp.exists():
            report_text = rp.read_text(encoding="utf-8")
        else:
            # Этап 5: фикстуры на месте; до 22.12 отсутствие файла не ломает
            # smoke-тест на чистой копии.
            print(f"note: report file not found (will exist at Stage 5): {rp}", file=sys.stderr)

    result = build_result(config, report_text, args.report)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
