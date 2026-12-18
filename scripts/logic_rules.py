"""Пользовательские правила для агента проверки логики.

Файл правил — обычный текст/Markdown (`.md` или `.txt`, UTF-8) с таблицей
критериев в формате `skills/criteria_logic.md`:

    | Код | Критерий | Severity | Вес |
    |---|---|---|---|
    | LOG-01 | Цель сформулирована и достижима заявленной методикой | critical | 0.15 |

Модуль:
  * проверяет размер/кодировку/формат файла и возвращает понятные ошибки
    (`RulesError`) для HTTP 400 и CLI;
  * парсит строки таблицы в критерии `{code: {criterion, severity, weight}}`;
  * отдаёт сводку для метаданных (`summary`) — без полного текста правил:
    в историю/отчёт попадают только имя файла, sha256 и число критериев;
  * перечисляет коды, для которых есть детерминированная оффлайн-эвристика
    (dry-run): LOG-01/04/08/09. Остальные критерии проверяет только модель.

Правила не заменяют `skills/criteria_logic.md` по умолчанию: они применяются
только если пользователь явно загрузил файл (GUI/API/CLI).
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = ROOT / "skills" / "criteria_logic.md"

MAX_RULES_BYTES = 64 * 1024      # 64 КБ — с запасом для таблицы критериев
MAX_CRITERIA = 100               # больше критериев модель за один проход не проверит
ALLOWED_SUFFIXES = (".md", ".txt", ".markdown")
SEVERITIES = ("critical", "major", "minor", "info")

# Коды, которые dry-run умеет проверять детерминированно (ключи эвристик
# совпадают с ключами `_logic_evidence` в orchestrate.py).
OFFLINE_HEURISTICS = {
    "LOG-01": "goal",
    "LOG-09": "conclusion_nonempty",
    "LOG-08": "numbered_sections",
    "LOG-04": "no_baseless",
}

_CODE_RE = re.compile(r"^([A-Za-z][A-Za-z0-9]{0,15})\s*[-–—]\s*(\d{1,3})$")
_WEIGHT_RE = re.compile(r"^[+-]?\d+(?:[.,]\d+)?$")


class RulesError(ValueError):
    """Ошибка файла правил: текст пригоден для показа пользователю (HTTP 400)."""


def _normalize_code(raw: str) -> Optional[str]:
    m = _CODE_RE.match(raw.strip())
    if not m:
        return None
    return f"{m.group(1).upper()}-{m.group(2)}"


def parse_rules(text: str) -> Dict[str, Dict[str, Any]]:
    """Разобрать критерии из Markdown-таблиц (или строк вида `| код | ... |`).

    Ячейки после критерия: тяжесть (critical/major/minor/info) и вес (число).
    Если какой-то из них нет — тяжесть `major`, вес `1.0`. Порядок тяжести и
    веса не важен. Строки, не начинающиеся с кода критерия, игнорируются.
    """
    rules: Dict[str, Dict[str, Any]] = {}
    for lineno, line in enumerate((text or "").splitlines(), 1):
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 2:
            continue
        code = _normalize_code(cells[0])
        if not code:
            continue
        criterion = " ".join(cells[1].split())
        if not criterion:
            raise RulesError(f"строка {lineno}: пустой текст критерия для {code}")
        severity = "major"
        weight = 1.0
        for cell in cells[2:5]:
            low = cell.strip().lower()
            if low in SEVERITIES:
                severity = low
            elif _WEIGHT_RE.match(cell.strip()):
                try:
                    weight = float(cell.strip().replace(",", "."))
                except ValueError:
                    raise RulesError(f"строка {lineno}: некорректный вес {cell!r}") from None
        if weight < 0:
            raise RulesError(f"строка {lineno}: вес не может быть отрицательным ({weight})")
        if code in rules:
            raise RulesError(f"строка {lineno}: код {code} указан повторно")
        if len(rules) >= MAX_CRITERIA:
            raise RulesError(f"слишком много критериев (максимум {MAX_CRITERIA})")
        if len(criterion) > 600:
            criterion = criterion[:599].rstrip() + "…"
        rules[code] = {
            "code": code,
            "criterion": criterion,
            "severity": severity,
            "weight": weight,
        }
    return rules


def _safe_name(filename: str) -> str:
    """Имя файла правил без пути и без похожих на секреты фрагментов."""
    name = Path(filename or "logic_rules.md").name or "logic_rules.md"
    try:
        from history import redact
        name = redact(name)
    except Exception:  # noqa: BLE001 — маскирование не должно ломать загрузку правил
        pass
    return name


def load_rules_text(text: str, filename: str = "logic_rules.md") -> Dict[str, Any]:
    """Проверить и разобрать текст правил; вернуть структуру для оркестратора."""
    name = _safe_name(filename)
    if not isinstance(text, str) or not text.strip():
        raise RulesError("файл правил пуст")
    rules = parse_rules(text)
    if not rules:
        raise RulesError(
            "в файле правил не найдено критериев: ожидаются строки таблицы вида "
            "| Код | Критерий | Severity | Вес | (например, | LOG-01 | Цель работы | critical | 0.15 |)"
        )
    total = sum(r["weight"] for r in rules.values())
    if total <= 0:
        raise RulesError("сумма весов критериев должна быть больше нуля")
    raw = text.encode("utf-8")
    return {
        "name": name,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "rules": rules,
        "codes": list(rules.keys()),
        "count": len(rules),
        "total_weight": round(total, 6),
    }


def load_rules_bytes(data: bytes, filename: str = "logic_rules.md") -> Dict[str, Any]:
    """Проверить размер/расширение/UTF-8 и разобрать загруженный файл правил."""
    raw_name = Path(filename or "logic_rules.md").name or "logic_rules.md"
    name = _safe_name(raw_name)
    if not data:
        raise RulesError("файл правил пуст")
    if len(data) > MAX_RULES_BYTES:
        raise RulesError(
            f"файл правил слишком большой: {len(data)} Б (максимум {MAX_RULES_BYTES // 1024} КБ)"
        )
    suffix = Path(raw_name).suffix.lower()
    if suffix and suffix not in ALLOWED_SUFFIXES:
        raise RulesError(
            f"неподдерживаемый формат файла правил: {suffix} (нужен .md или .txt)"
        )
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise RulesError("файл правил должен быть в кодировке UTF-8") from None
    return load_rules_text(text, name)


def load_rules_file(path: "str | Path") -> Dict[str, Any]:
    """Прочитать и проверить файл правил с диска (CLI, настройки)."""
    p = Path(path)
    if not p.exists() or not p.is_file():
        raise RulesError(f"файл правил не найден: {p}")
    try:
        data = p.read_bytes()
    except OSError as exc:
        raise RulesError(f"не удалось прочитать файл правил {p}: {exc}") from None
    return load_rules_bytes(data, p.name)


def summary(rules: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Краткая сводка правил для метаданных (без текста правил)."""
    if not isinstance(rules, dict) or not rules.get("rules"):
        return {"name": "", "sha256": "", "criteria": 0, "mode": "default"}
    return {
        "name": str(rules.get("name") or ""),
        "sha256": str(rules.get("sha256") or ""),
        "criteria": len(rules.get("rules") or {}),
        "mode": "custom",
    }


def default_summary() -> Dict[str, Any]:
    """Сводка правил по умолчанию для `/api/config` (не роняет сервер при ошибке)."""
    try:
        rules = load_rules_file(DEFAULT_PATH)
        return {
            "file": "skills/criteria_logic.md",
            "name": DEFAULT_PATH.name,
            "criteria": rules["count"],
            "sha256": rules["sha256"],
        }
    except Exception:  # noqa: BLE001 — подсказка в GUI не должна ломать конфиг
        return {"file": "skills/criteria_logic.md", "name": DEFAULT_PATH.name,
                "criteria": 0, "sha256": ""}
