#!/usr/bin/env python3
"""rd-orchestrator: единая точка входа (CLI).

v1.0: читает отчёт и config.yaml, гоняет конвейер `orchestrate.orchestrate`
(усечение -> агенты РД/логика -> агрегация D4) и печатает вердикт по
docs/schema.json. Провайдер моделей выбирается флагом --provider (dry-run по
умолчанию) или секцией config.yaml; ключ — флагом --api-key или CLOUD_AI_API_KEY.

Запуск:
  python scripts/run.py --report fixtures/report_good.txt
  python scripts/run.py --report work.pdf --provider cloudru --api-key <ключ>
  python scripts/run.py --report work.pdf --provider gigachat --api-key <ключ>
  python scripts/run.py --report work.docx --provider gigachat --pdf out.pdf

Веб-интерфейс: python scripts/gui.py (http://127.0.0.1:8080)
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

from extract_text import extract_text
import logic_rules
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


def read_report(path: Path) -> tuple[str, str]:
    """Прочитать отчёт: txt — напрямую, pdf/docx — через экстрактор."""
    if path.suffix.lower() in (".pdf", ".docx", ".doc"):
        extracted = extract_text(path)
        if "error" in extracted:
            print(f"error: {extracted['error']}", file=sys.stderr)
            sys.exit(2)
        return extracted.get("text", ""), str(path)
    return path.read_text(encoding="utf-8"), str(path)


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="rd-orchestrator",
        description="Мультиагентный оркестратор проверки отчётов (РД + логика). v1.0.",
    )
    parser.add_argument("--report", required=True, help="путь к отчёту (.txt/.pdf/.docx)")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG), help="путь к config.yaml")
    parser.add_argument("--provider", default=None,
                        choices=["dry-run", "cloudru", "gigachat", "cloud_ai", "openai"],
                        help="провайдер моделей (по умолчанию из config.yaml)")
    parser.add_argument("--model", default=None, help="модель провайдера")
    parser.add_argument("--api-key", default=None, help="ключ API (или CLOUD_AI_API_KEY)")
    parser.add_argument("--recheck", action="store_true",
                        help="перепроверка замечаний моделью (второй проход, медленнее)")
    parser.add_argument("--no-cache", action="store_true",
                        help="не использовать кэш ответов модели")
    parser.add_argument("--logic-rules", default=None, metavar="FILE",
                        help="файл правил для агента логики (.md/.txt, UTF-8; "
                             "формат таблицы как в skills/criteria_logic.md)")
    parser.add_argument("--pdf", default=None, help="сохранить PDF-отчёт по указанному пути")
    args = parser.parse_args()

    config = load_config(Path(args.config))
    if args.provider:
        config["provider"] = args.provider
    if args.model:
        config.setdefault("cloud_ai", {})["model"] = args.model
    if args.provider == "cloudru":
        config.setdefault("cloud_ai", {})["provider"] = "cloudru"
        config["provider"] = "cloudru"
    if args.recheck:
        config["recheck"] = True
    if args.no_cache:
        cfg_cache = config.get("cache") if isinstance(config.get("cache"), dict) else {}
        cfg_cache["enabled"] = False
        config["cache"] = cfg_cache
    if args.logic_rules:
        try:
            config["logic_rules"] = logic_rules.load_rules_file(args.logic_rules)
        except logic_rules.RulesError as exc:
            print(f"error: файл правил логики: {exc}", file=sys.stderr)
            return 2

    report_path = Path(args.report)
    if report_path.exists():
        report_text, report_name = read_report(report_path)
    else:
        print(f"note: report file not found: {report_path}", file=sys.stderr)
        report_text, report_name = "", args.report

    result = orchestrate(report_text, config, report_path=report_name, api_key=args.api_key)
    print(json.dumps(result, ensure_ascii=False, indent=2))

    if args.pdf:
        from report_pdf import build_pdf
        provider = str(config.get("provider") or "dry-run")
        model = str((config.get("cloud_ai") or {}).get("model", ""))
        out = build_pdf(result, args.pdf, report_name, provider, model)
        print(f"PDF: {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
