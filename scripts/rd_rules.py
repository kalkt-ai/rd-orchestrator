"""Каталог правил РД КнАГУ 013-2016 и привязка замечаний к тексту.

Источник правил — `skills/checklist_rd.md` (единый чек-лист, коды RD-01..RD-59).
Модуль:
  * парсит таблицы чек-листа в словарь правил (пункт РД, требование, тяжесть, вес, scope);
  * ищет цитату замечания в исходном тексте и возвращает якорь: номер строки,
    колонку, смещения, ближайший заголовок раздела и сам фрагмент;
  * обогащает finding (агент «rd») полями `rule`, `anchor`, `recommendation`,
    `verified` — так отчёт показывает, ГДЕ в работе нарушение и КАКОЕ правило РД.

Всё детерминировано, без сети и модели; используется и в dry-run, и для
нормализации ответа облачной модели (оркестратор вызывает `enrich_finding`).
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
CHECKLIST_PATH = ROOT / "skills" / "checklist_rd.md"

# Строка таблицы чек-листа:
# | RD-08 | требование | 4 | critical | 0.14 | text |
_ROW_RE = re.compile(
    r"^\|\s*(RD-\d{2})\s*\|\s*(.*?)\s*\|\s*([^|]+?)\s*\|\s*"
    r"(critical|major|minor)\s*\|\s*([0-9.]+)\s*\|\s*(text|layout)\s*\|"
)

# Как исправить — короткие практические рекомендации по ключевым пунктам.
RECOMMENDATIONS: Dict[str, str] = {
    "RD-08": "Добавьте отсутствующие обязательные элементы (Введение, Заключение, "
             "Список использованных источников) — каждый с нового листа.",
    "RD-14": "Оформите заголовок строчными буквами, кроме первой прописной; "
             "структурные элементы («Введение», «Заключение» и т. п.) — по центру текста.",
    "RD-16": "Уберите точку в конце заголовка: заголовок заканчивается без точки.",
    "RD-20": "Пронумеруйте разделы арабскими цифрами без точки после номера "
             "(например: «1 Структура отчёта»).",
    "RD-21": "Нумеруйте подразделы «2.1», пункты «2.1.1» — без точки в конце номера.",
    "RD-27": "После формулы приведите расшифровку с новой строки со слова «где» "
             "(без двоеточия); единицы отделяйте запятой от символа величины.",
    "RD-30": "Поставьте пробел между числом и единицей измерения: «100 кВт», «40 °С»; "
             "знак градуса — без пробела перед ним («20°»).",
    "RD-36": "В тексте пишите словами: «минус», «диаметр»; знаки ≤, ≥, =, №, % "
             "допустимы только с числовыми значениями.",
    "RD-41": "Название таблицы — над таблицей слева без абзацного отступа через тире, "
             "с прописной буквы, без точки в конце.",
    "RD-48": "Не используйте «и т. д.», «и т. п.» в середине фразы; сокращения — "
             "по ГОСТ Р 7.0.12 / ГОСТ 2.316.",
    "RD-49": "В обозначениях единиц измерения точка как знак сокращения не ставится "
             "(кВт, с, мин, ч, мм).",
    "RD-52": "Оформляйте ссылки на разделы/формулы/рисунки/таблицы по образцу: "
             "«в разделе 2», «по формуле (1.7)», «на рисунке 2.3», «в таблице 3.1».",
    "RD-53": "Ссылки на источники — порядковым номером по списку в квадратных "
             "скобках: [6], [10, с. 81].",
    "RD-55": "Оформите список источников по ГОСТ Р 7.0.100: нумерация арабскими "
             "цифрами без точки, с абзацного отступа; заголовок — симметрично.",
    "RD-56": "Приложение — с новой страницы: «ПРИЛОЖЕНИЕ А» заглавными, под ним тип "
             "в скобках, затем заголовок с прописной.",
}


def _parse_rules(text: str) -> Dict[str, Dict[str, Any]]:
    rules: Dict[str, Dict[str, Any]] = {}
    for line in text.splitlines():
        m = _ROW_RE.match(line.strip())
        if not m:
            continue
        code, requirement, clause, severity, weight, scope = m.groups()
        rules[code] = {
            "code": code,
            "requirement": requirement.strip(),
            "clause": clause.strip(),
            "severity": severity,
            "weight": float(weight),
            "scope": scope,
        }
    return rules


@lru_cache(maxsize=4)
def _load_rules_cached(path_str: str, mtime: float) -> Dict[str, Dict[str, Any]]:
    path = Path(path_str)
    if not path.exists():
        return {}
    return _parse_rules(path.read_text(encoding="utf-8"))


def load_rules(path: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """Все правила из чек-листа: {code: {code, requirement, clause, severity, weight, scope}}."""
    p = Path(path) if path else CHECKLIST_PATH
    try:
        mtime = p.stat().st_mtime
    except OSError:
        return {}
    return _load_rules_cached(str(p), mtime)


def rule_info(code: str, path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Метаданные одного пункта РД (или None, если код не из чек-листа)."""
    code = str(code or "").strip().upper()
    info = load_rules(path).get(code)
    return dict(info) if info else None


def recommendation(code: str, rule: Optional[Dict[str, Any]] = None) -> str:
    code = str(code or "").strip().upper()
    if code in RECOMMENDATIONS:
        return RECOMMENDATIONS[code]
    info = rule or rule_info(code)
    if not info:
        return "Приведите фрагмент в соответствие с чек-листом РД."
    req = info["requirement"]
    if len(req) > 180:
        req = req[:177].rstrip() + "…"
    return f"Приведите фрагмент в соответствие с п. {info['clause']} РД: {req}"


# --- поиск якоря в тексте ------------------------------------------------------

_SECTION_RE = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*\s+[А-ЯЁA-Z][^;,]{0,90}"
    r"|Введение|Заключение|Список использованных источников|Аннотация|Содержание"
    r"|ПРИЛОЖЕНИЕ\s+[А-ЯЁ](?:\s+[А-ЯЁ]+)?)\s*$"
)


def _normalize_ws(text: str) -> tuple[str, List[int]]:
    """Свернуть пробельные серии в один пробел, сохранив карту индексов."""
    chars: List[str] = []
    index_map: List[int] = []
    prev_space = False
    for i, ch in enumerate(text):
        if ch.isspace():
            if prev_space:
                continue
            chars.append(" ")
            index_map.append(i)
            prev_space = True
        else:
            chars.append(ch)
            index_map.append(i)
            prev_space = False
    return "".join(chars), index_map


def _find_span(text: str, needle: str) -> tuple[int, int, bool]:
    """Найти needle в text: точно, затем по нормализованным пробелам, затем по строкам.

    Возвращает (start, end, partial).
    """
    if not needle:
        return -1, -1, False
    idx = text.find(needle)
    if idx >= 0:
        return idx, idx + len(needle), False
    norm_text, index_map = _normalize_ws(text)
    norm_needle, _ = _normalize_ws(needle)
    norm_needle = norm_needle.strip()
    if norm_needle:
        pos = norm_text.find(norm_needle)
        if pos >= 0:
            start = index_map[pos]
            end = index_map[pos + len(norm_needle) - 1] + 1
            return start, end, False
    # цитата могла быть обрезана/склеена моделью — ищем самую длинную её строку
    parts = [ln.strip(" .;:—-") for ln in needle.splitlines() if len(ln.strip()) >= 8]
    for part in sorted(parts, key=len, reverse=True):
        norm_part, _ = _normalize_ws(part)
        norm_part = norm_part.strip()
        if len(norm_part) < 8:
            continue
        pos = norm_text.find(norm_part)
        if pos >= 0:
            start = index_map[pos]
            end = index_map[pos + len(norm_part) - 1] + 1
            return start, end, True
    return -1, -1, False


def _section_for_line(lines: List[str], line_no: int) -> str:
    """Ближайший заголовок раздела выше строки line_no (1-based)."""
    for ln in reversed(lines[:max(0, line_no)]):
        if len(ln) > 120:
            continue
        if _SECTION_RE.match(ln):
            return ln.strip().rstrip(".").strip()
    return ""


def find_anchor(text: str, quote: str) -> Dict[str, Any]:
    """Якорь цитаты в тексте: строка, колонка, смещения, раздел, фрагмент.

    kind: quote (точное/по пробелам), partial (найдена часть цитаты),
          not_found (цитаты в тексте нет).
    """
    text = text or ""
    quote = (quote or "").strip()
    empty = {
        "found": False, "kind": "not_found", "line": None, "column": None,
        "start": None, "end": None, "section": "", "fragment": quote[:200],
        "partial": False,
    }
    if not quote or not text:
        return empty
    start, end, partial = _find_span(text, quote)
    if start < 0:
        return empty
    line = text.count("\n", 0, start) + 1
    line_start = text.rfind("\n", 0, start) + 1
    column = start - line_start + 1
    lines = text.splitlines()
    fragment = text[start:end].strip()[:200]
    return {
        "found": True,
        "kind": "partial" if partial else "quote",
        "line": line,
        "column": column,
        "start": start,
        "end": end,
        "section": _section_for_line(lines, line),
        "fragment": fragment,
        "partial": bool(partial),
    }


def enrich_finding(finding: Dict[str, Any], text: str) -> Dict[str, Any]:
    """Добавить к замечанию правило РД (для rd), якорь и рекомендацию (in-place).

    Для logic правило не добавляется (свои критерии), но якорь в тексте ищется
    так же — отчёт показывает место нарушения для обоих агентов.
    """
    if not isinstance(finding, dict) or finding.get("agent") not in ("rd", "logic"):
        return finding
    code = str(finding.get("code") or "").strip().upper()
    quote = str(finding.get("quote") or "").strip()
    if finding.get("agent") == "rd":
        info = rule_info(code)
        if info:
            finding["rule"] = {
                "code": info["code"],
                "clause": info["clause"],
                "requirement": info["requirement"],
                "severity": info["severity"],
                "scope": info["scope"],
            }
            finding["recommendation"] = recommendation(code, info)
    anchor = find_anchor(text, quote)
    if not anchor["found"] and quote.lower().startswith("отсутствует"):
        # отсутствие структурного элемента/цели — якорь «missing» (искать нечего)
        anchor["kind"] = "missing"
        anchor["section"] = "структура документа"
        anchor["fragment"] = quote[:200] or str(finding.get("message") or "")[:200]
    finding["anchor"] = anchor
    finding["verified"] = bool(anchor["found"]) or anchor["kind"] == "missing"
    return finding


def anchor_label(anchor: Optional[Dict[str, Any]]) -> str:
    """Человекочитаемое описание якоря для отчётов и интерфейса."""
    if not isinstance(anchor, dict):
        return "—"
    kind = anchor.get("kind")
    if kind == "missing" or (not anchor.get("found") and kind != "not_found"):
        return "отсутствует в работе"
    if not anchor.get("found"):
        return "цитата не найдена в тексте"
    parts = [f"строка {anchor.get('line')}"]
    if anchor.get("section"):
        parts.append(f"раздел «{anchor['section']}»")
    if anchor.get("partial"):
        parts.append("частичное совпадение")
    return ", ".join(parts)
