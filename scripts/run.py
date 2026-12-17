#!/usr/bin/env python3
"""rd-orchestrator: единственная точка входа (Этап 4 — run.py как единый вход).

v1.0 (dry-run): читает отчёт и config.yaml, гоняет конвейер
`orchestrate.orchestrate` (усечение -> агенты РД/логика с таймаутом/ретраем ->
агрегация D4) и печатает сводный вердикт по docs/schema.json.

Запуск (README, «Установка и запуск»):
  pip install -r requirements.txt
  python scripts/run.py --report fixtures/report_good.txt [--config config.yaml]
  python scripts/gen_corpus.py --all        # корпус 20 отчётов + golden + EVALUATION.md
  bash scripts/test.sh                      # 34 passed (pytest) — чистая копия без ключей

Ошибка конфига/отсутствия pyyaml -> exit 2; отсутствие файла отчёта не ломает
прогон (note в stderr, exit 0) — безопасно на чистой копии до фикстур Этапа 5.
Этап 4: это и есть задокументированный единственный вход (README секция).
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

from orchestrate import orchestrate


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


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="rd-orchestrator",
        description="Мультиагентный оркестратор проверки отчётов (РД + логика). v1.0 dry-run.",
    )
    parser.add_argument("--report", required=True, help="путь к отчёту (.txt)")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG), help="путь к config.yaml")
    args = parser.parse_args()

    config = load_config(Path(args.config))
    report_text = ""
    rp = Path(args.report)
    if rp.exists():
        report_text = rp.read_text(encoding="utf-8")
    else:
        print(f"note: report file not found: {rp}", file=sys.stderr)

    result = orchestrate(report_text, config, report_path=args.report)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
