#!/usr/bin/env bash
# rd-orchestrator: одна команда тестирования (Этап 5 — golden; Этап 0 — smoke).
# Прогонять на ЧИСТОЙ checkout-копии: именно так тестирует куратор 25.12+.
set -euo pipefail

cd "$(dirname "$0")/.."

# 1) окружение без секретов (dry-run режим не требует ключей — решение D3)
python -m pip install -q -r requirements.txt

# 2) smoke: точка входа жива, конфиг читается
python scripts/run.py --help >/dev/null
python scripts/run.py --report fixtures/report_good.txt >/dev/null

# 3) тесты: D4, оркестратор, golden, якоря/кэш/перепроверка, GUI и HTTP API
python -m pytest tests/ -q
