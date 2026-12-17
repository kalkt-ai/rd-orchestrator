#!/usr/bin/env python3
"""rd-orchestrator: единственная точка входа (Этап 0 — каркас).

v1.0 (dry-run): парсит аргументы, читает config.yaml, печатает сводный
вердикт по docs/schema.json в режиме dry-run (детерминированно, без LLM).
Полная маршрутизация на агентов — Этап 3 (scripts/orchestrate.py).

Запуск:  python scripts/run.py --report fixtures/report_good.txt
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
    weights = {"rd": w["rd"], "logic": w["logic"]}
    threshold = config["threshold"]
    dr = config["dry_run"]

    # Этап 3+ заменит это вызовом агентов; v1.0 — детерминированная заготовка.
    rd_status, logic_status = dr["rd_status"], dr["logic_status"]
    rd_score = float(dr["rd_score"])
    logic_score = float(dr["logic_score"])

    if rd_status == "fail" or logic_status == "fail":
        status = "fail"
    else:
        total = rd_score * w["rd"] + logic_score * w["logic"]
        status = "pass" if total >= threshold else "pass_with_remarks"

    return {
        "status": status,
        "scores": {"rd": rd_score, "logic": logic_score,
                   "total": round(rd_score * w["rd"] + logic_score * w["logic"], 3)},
        "findings": [],
        "partial": False,
        "meta": {
            "version": "v1.0",
            "mode": config["mode"],
            "threshold_used": threshold,
            "weights_used": weights,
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
            # Этап 5: фикстуры появятся; на Этапе 0 отсутствие файла не ломает
            # smoke-тест (запуск без фикстур на чистой копии до 22.12).
            print(f"note: report file not found (will exist at Stage 5): {rp}", file=sys.stderr)

    result = build_result(config, report_text, args.report)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
