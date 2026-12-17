"""Smoke-тесты (Этап 0): точка входа жива, конфиг и схема на месте,
минимальное наполнение (roles/skills/scripts/README) присутствует.

Прогон: bash scripts/test.sh  (или pytest -q).
"""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import run as run_module  # noqa: E402


def test_entrypoint_help_exits_zero():
    import subprocess
    import sys
    p = subprocess.run([sys.executable, str(ROOT / "scripts" / "run.py"), "--help"],
                       capture_output=True, text=True)
    assert p.returncode == 0, p.stderr


def test_config_loads():
    cfg = run_module.load_config(ROOT / "config.yaml")
    assert cfg["provider"] == "dry-run"
    assert set(cfg["weights"]) == {"rd", "logic"}
    assert 0.0 < cfg["threshold"] <= 1.0


def test_schema_exists_and_valid_json():
    schema = json.loads((ROOT / "docs" / "schema.json").read_text(encoding="utf-8"))
    assert schema["title"] == "AggregateResult"
    required = schema["required"]
    assert {"status", "scores", "findings", "partial", "meta"} <= set(required)


def test_minimal_repo_content_present():
    # Требование куратора: инструкции/роли/скиллы/скрипты/README.
    assert (ROOT / "README.md").exists()
    assert (ROOT / "roles" / "orchestrator.md").exists()
    assert (ROOT / "roles" / "rd_agent.md").exists()
    assert (ROOT / "roles" / "logic_agent.md").exists()
    assert (ROOT / "skills" / "checklist_rd.md").exists()
    assert (ROOT / "skills" / "criteria_logic.md").exists()
    assert (ROOT / "scripts" / "run.py").exists()
    assert (ROOT / "scripts" / "test.sh").exists()


def test_decisions_log_records_rd_definition():
    # D1 зафиксировано: РД = норматив оформления работы.
    text = (ROOT / "docs" / "DECISIONS.md").read_text(encoding="utf-8")
    assert "норматив оформления" in text
