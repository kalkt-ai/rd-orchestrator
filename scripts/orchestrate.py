"""Оркестратор: усечение текста, вызов агентов с таймаутом/ретраем, кэш ответов
модели, перепроверка замечаний, агрегация по D4 и частичный результат при отказе.

v1.1 (18.12.2026):
  * findings агента РД обогащаются `rule` (пункт РД из checklist_rd.md),
    `anchor` (строка/колонка/раздел/фрагмент в исходном тексте),
    `recommendation` (как исправить) и `verified` (цитата подтверждена в тексте);
  * ответы модели кэшируются в памяти (cache.TTLCache) по ключу
    provider/model/ключ/промпт/текст; повторная проверка идёт мгновенно;
  * опциональная перепроверка замечаний моделью (`recheck: true`): второй проход
    подтверждает или отклоняет каждое замечание, отклонённые снимаются, балл
    пересчитывается;
  * события жизненного цикла (`on_event`) для анимации конвейера в GUI:
    orchestrator, agent_start, agent_done, agent_error, cache_hit, recheck_*,
    aggregate.

Режим dry_run: `config.dry_run.force_unavailable: [имена]` — детерминированная
эмуляция отказа агента (тесты). Дедлайн — поток + join(timeout).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional

import logic_rules as logic_rules_mod
import providers
import rd_rules
from aggregate import aggregate_verdict
from cache import TTLCache, make_key

VALID_AGENT_NAMES = ("rd", "logic")
CLOUD_PROVIDERS = ("cloud_ai", "cloud", "gigachat", "openai", "compatible", "cloudru", "cloud_ru", "cloud.ru", "foundation")

# In-memory кэш ответов модели (общий для всех задач GUI-процесса).
LLM_CACHE = TTLCache(max_entries=64, ttl_sec=3600.0)


def _emit(on_event: Optional[Callable[[Dict[str, Any]], None]], event_type: str, **fields: Any) -> None:
    if on_event:
        try:
            on_event({"type": event_type, **fields})
        except Exception:  # pragma: no cover — UI-события не должны ломать проверку
            pass


def _agent_label(name: str) -> str:
    return "Агент нормоконтроля (РД)" if name == "rd" else "Агент логики"


# --- усечение текста (роли/пункт 1 оркестратора) -------------------------------

def estimate_tokens(text: str) -> int:
    """Грубая оценка: ~4 символа на токен (кириллица, правило v1.0, калибровка Этап 6)."""
    return max(1, len(text) // 4)


def truncate(text: str, budget_tokens: int) -> str:
    """Середина не выкидывается: начало + конец, стык помечен маркером […]."""
    budget_chars = int(budget_tokens) * 4
    if len(text) <= budget_chars:
        return text
    half = budget_chars // 2
    return text[:half] + "\n[…]\n" + text[-half:]


# --- детерминированные агенты v1.0 (text-scope подмножество чек-листа) ---------

_RE_HEADING = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*\s+|Введение|Заключение|Список использованных источников|"
    r"Аннотация|Содержание|ПРИЛОЖЕНИЕ\s+[А-ЯЁ])"
)
_RE_UNIT_NOSPACE = re.compile(r"\d(?:[кМВт]{2,}|[°º][СC]|%)")
_RE_BASELESS = re.compile(r"\b(очевидно|конечно|безусловно|всем известно|само собой)\b", re.IGNORECASE)

SEVERITY = {
    # rd (checklist_rd.md v1.1): критично только отсутствие структуры (RD-08)
    "struct": ("RD-08", "critical"), "dot_heading": ("RD-16", "major"),
    "numbering": ("RD-20", "major"), "where_decode": ("RD-27", "major"),
    "unit_space": ("RD-30", "major"),
    # logic (criteria_logic.md v1.0): критично только пустое заключение (LOG-09);
    # остальные — major (эвристики-прокси, не полноценная NLU-оценка)
    "goal": ("LOG-01", "major"), "conclusion_nonempty": ("LOG-09", "critical"),
    "numbered_sections": ("LOG-08", "major"), "no_baseless": ("LOG-04", "major"),
}
WEIGHTS_RD = {"struct": 0.40, "dot_heading": 0.15, "numbering": 0.15,
              "where_decode": 0.15, "unit_space": 0.15}
WEIGHTS_LOGIC = {"goal": 0.25, "conclusion_nonempty": 0.25,
                 "numbered_sections": 0.25, "no_baseless": 0.25}
STRUCT_ELEMENTS = ("Введение", "Заключение", "Список использованных источников")


def _lines(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.strip()]


def _is_heading(line: str) -> bool:
    return bool(_RE_HEADING.match(line))


def _quote(line: str) -> str:
    return line.strip()[:200]


def _first_formula_line(lines: list[str]) -> str:
    for ln in lines:
        if re.search(r"=\s*.+\(\d+(?:\.\d+)*\)\s*$", ln.strip()):
            return ln
    return lines[0] if lines else ""


def agent_rd(text: str, config: dict) -> dict:
    """Проверяющий по РД: text-scope пункты checklist_rd.md v1.1 (таблицы A–P,
    колонка text). items несут коды RD-xx, точную цитату-якорь; оркестратор
    добавляет к ним правило РД, строку/раздел и рекомендацию (rd_rules)."""
    if "rd" in config.get("dry_run", {}).get("force_unavailable", []):
        raise AgentUnavailable("dry-run force: rd")

    lines = _lines(text)
    missing = [name for name in STRUCT_ELEMENTS
               if not any(re.search(rf"\b{re.escape(name)}\b", ln) for ln in lines)]
    struct_ok = not missing
    heading_lines = [ln for ln in lines if _is_heading(ln)]
    heading_lines = [ln for ln in heading_lines if " : " not in ln and " – " not in ln]  # не библиография
    bad_headings = [ln for ln in heading_lines if ln.rstrip().endswith(".")]
    dot_ok = not bad_headings
    numbering_ok = any(re.match(r"^\s*\d+\s+", ln) for ln in lines)
    where_ok = any(re.match(r"^\s*где\s", ln, re.IGNORECASE) for ln in lines)
    bad_unit_lines = [ln for ln in lines if _RE_UNIT_NOSPACE.search(ln)]
    unit_ok = not bad_unit_lines

    results = {"struct": struct_ok, "dot_heading": dot_ok, "numbering": numbering_ok,
               "where_decode": where_ok, "unit_space": unit_ok}
    ok_weight = sum(w for k, w in WEIGHTS_RD.items() if results[k])
    total_weight = sum(WEIGHTS_RD.values())
    score = round(ok_weight / total_weight, 3) if total_weight else 1.0
    # статус fail только на critical (RD-08): балл ниже порога даёт не fail, а
    # pass_with_remarks на уровне агрегации (D4) — так сохраняется
    # трёхуровневый вердикт: pass / pass_with_remarks / fail.
    status = "fail" if not struct_ok else "pass"

    quotes = {
        "struct": ("отсутствует: " + ", ".join(missing)) if missing else "",
        "dot_heading": _quote(bad_headings[0]) if bad_headings else "",
        "numbering": _quote(lines[0]) if (not numbering_ok and lines) else "",
        "where_decode": _quote(_first_formula_line(lines)) if not where_ok else "",
        "unit_space": _quote(bad_unit_lines[0]) if bad_unit_lines else "",
    }
    messages = {
        "struct": ("обязательные структурные элементы (Введение/Заключение/Список источников) на месте"
                   if struct_ok else
                   "отсутствуют обязательные структурные элементы: " + ", ".join(missing)),
        "dot_heading": "заголовки без точки в конце" if dot_ok else "заголовок с точкой в конце",
        "numbering": "нумерация разделов арабскими цифрами присутствует" if numbering_ok
                     else "нет нумерованных разделов",
        "where_decode": "расшифровка «где» после формулы есть" if where_ok
                        else "после формулы нет расшифровки «где»",
        "unit_space": "пробел между числом и единицей соблюдается" if unit_ok
                      else "нет пробела между числом и единицей (100 кВт, 40 °С, 50 %)",
    }

    items = []
    for key, ok in results.items():
        code, severity = SEVERITY[key]
        items.append({
            "agent": "rd", "code": code, "status": "ok" if ok else "defect",
            "severity": severity, "weight": WEIGHTS_RD[key],
            "message": messages[key],
            "quote": quotes[key],
            "confidence": 1.0 if ok else 0.5,
        })
    return {"agent": "rd", "status": status, "score": score, "items": items, "unavailable": False,
            "meta": {"checklist_version": "v1.1", "mode": "dry-run"}}


_LOGIC_MESSAGES = {
    "goal": ("цель работы сформулирована", "цель работы не сформулирована"),
    "conclusion_nonempty": ("заключение присутствует и не пустое",
                            "заключение отсутствует или пустое"),
    "numbered_sections": ("нумерованные разделы есть (аргументация структурирована)",
                          "нет нумерованных разделов (аргументация не структурирована)"),
    "no_baseless": (
        "в заключении нет бездоказательных маркеров (очевидно/всем известно...)",
        "в заключении бездоказательный маркер (очевидно/всем известно/...)",
    ),
}


def _logic_evidence(text: str) -> dict:
    """Детерминированные оффлайн-эвристики логики: {ключ: {ok, quote}}."""
    lines = _lines(text)
    text_low = text.lower()
    goal_ok = "цель" in text_low
    conclusion_idx = next((i for i, ln in enumerate(lines)
                           if re.match(r"^\s*Заключение\b", ln)), None)
    conclusion_ok = conclusion_idx is not None and any(
        ln.strip() for ln in lines[conclusion_idx + 1:])
    conclusion_text = "\n".join(lines[conclusion_idx + 1:]) if conclusion_idx is not None else ""
    numbered_ok = any(re.match(r"^\s*\d+\s+", ln) for ln in lines)
    no_baseless_ok = not _RE_BASELESS.search(conclusion_text)
    bad_baseless = next((ln.strip() for ln in conclusion_text.splitlines()
                         if _RE_BASELESS.search(ln)), "")
    return {
        "goal": {"ok": goal_ok,
                 "quote": "" if goal_ok else "отсутствует: цель работы"},
        "conclusion_nonempty": {
            "ok": conclusion_ok,
            "quote": "" if conclusion_ok else
            ("отсутствует: Заключение" if conclusion_idx is None else lines[conclusion_idx]),
        },
        "numbered_sections": {
            "ok": numbered_ok,
            "quote": "" if numbered_ok else _quote(lines[0] if lines else ""),
        },
        "no_baseless": {
            "ok": no_baseless_ok,
            "quote": "" if no_baseless_ok else _quote(
                bad_baseless or (conclusion_text.splitlines()[0] if conclusion_text else "")),
        },
    }


def _logic_agent_result(text: str, config: dict) -> dict:
    """Встроенные критерии логики (criteria_logic.md, text-scope подмножество):
    goal, conclusion_nonempty, numbered_sections, no_baseless."""
    evidence = _logic_evidence(text)
    results = {key: ev["ok"] for key, ev in evidence.items()}
    ok_weight = sum(w for k, w in WEIGHTS_LOGIC.items() if results[k])
    total_weight = sum(WEIGHTS_LOGIC.values())
    score = round(ok_weight / total_weight, 3) if total_weight else 1.0
    status = "fail" if not results["conclusion_nonempty"] else "pass"
    items = []
    for key, ok in results.items():
        code, severity = SEVERITY[key]
        items.append({
            "agent": "logic", "code": code, "status": "ok" if ok else "defect",
            "severity": severity, "weight": WEIGHTS_LOGIC[key],
            "message": _LOGIC_MESSAGES[key][0 if ok else 1],
            "quote": evidence[key]["quote"],
            "confidence": 1.0 if ok else 0.5,
        })
    return {"agent": "logic", "status": status, "score": score, "items": items, "unavailable": False,
            "meta": {"criteria_version": "v1.0", "mode": "dry-run"}}


def _custom_logic_rules(config: dict) -> Optional[dict]:
    """Пользовательские правила логики из config (если загружены и разобраны)."""
    custom = config.get("logic_rules") if isinstance(config, dict) else None
    if isinstance(custom, dict) and isinstance(custom.get("rules"), dict) and custom["rules"]:
        return custom
    return None


def _logic_rules_meta(custom: dict) -> dict:
    meta = logic_rules_mod.summary(custom)
    meta["codes"] = list((custom.get("rules") or {}).keys())[:logic_rules_mod.MAX_CRITERIA]
    return meta


def _agent_logic_custom(text: str, config: dict, custom: dict) -> dict:
    """Dry-run с пользовательскими правилами: известные эвристики (LOG-01/04/08/09)
    считаются по весам/тяжести из файла, остальные критерии помечаются
    not_applicable (их проверяет только модель)."""
    evidence = _logic_evidence(text)
    items = []
    evaluated = []
    skipped = []
    for code, rule in custom["rules"].items():
        key = logic_rules_mod.OFFLINE_HEURISTICS.get(code)
        weight = float(rule.get("weight") or 0.0)
        severity = str(rule.get("severity") or "major")
        if key and key in evidence:
            ok = bool(evidence[key]["ok"])
            evaluated.append((weight, ok))
            items.append({
                "agent": "logic", "code": code, "status": "ok" if ok else "defect",
                "severity": severity, "weight": weight,
                "message": _LOGIC_MESSAGES[key][0 if ok else 1],
                "quote": evidence[key]["quote"],
                "confidence": 1.0 if ok else 0.5,
            })
        else:
            skipped.append(code)
            items.append({
                "agent": "logic", "code": code, "status": "not_applicable",
                "severity": severity, "weight": 0.0,
                "message": "оффлайн-режим: критерий проверяется только моделью "
                           "(подключите провайдера в разделе «Модель»)",
                "quote": "", "confidence": 0.0,
            })
    total_w = sum(w for w, _ in evaluated)
    ok_w = sum(w for w, ok in evaluated if ok)
    score = round(ok_w / total_w, 3) if total_w > 0 else 1.0
    has_critical = any(it["status"] == "defect" and it["severity"] == "critical"
                       for it in items)
    meta = {
        "criteria_version": "custom",
        "mode": "dry-run",
        "logic_rules": {
            **_logic_rules_meta(custom),
            "evaluated": len(evaluated),
            "offline_skipped": skipped,
        },
    }
    return {"agent": "logic", "status": "fail" if has_critical else "pass",
            "score": score, "items": items, "unavailable": False, "meta": meta}


def agent_logic(text: str, config: dict) -> dict:
    """Проверяющий по логике: при загруженном файле правил (`config.logic_rules`)
    применяются его критерии/веса/тяжести, иначе — встроенный text-scope
    criteria_logic.md v1.0 (LOG-01/04/08/09)."""
    if "logic" in config.get("dry_run", {}).get("force_unavailable", []):
        raise AgentUnavailable("dry-run force: logic")
    custom = _custom_logic_rules(config)
    if custom is not None:
        return _agent_logic_custom(text, config, custom)
    return _logic_agent_result(text, config)


# --- вызов агента: таймаут + один ретрай, при отказе — unavailable --------------

class AgentUnavailable(Exception):
    pass


def run_agent(agent_fn, name: str, text: str, config: dict) -> dict:
    """Вызвать агента с дедлайном `config.timeout_sec` и `config.retries`
    повторными попытками. Форсированный отказ: `config.dry_run.force_unavailable`.
    Возвращает вердикт агента или {status: fail, score: 0, unavailable: true}.
    """
    if name not in VALID_AGENT_NAMES:
        raise ValueError(f"unknown agent {name!r}")

    timeout = float(config.get("timeout_sec", 30))
    retries = int(config.get("retries", 1))
    attempts = 1 + retries

    for attempt in range(attempts):
        result: dict | None = None
        error: Exception | None = None

        def worker():
            nonlocal result, error
            try:
                result = agent_fn(text, config)
            except Exception as exc:  # noqa: BLE001
                error = exc

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        thread.join(timeout)
        if thread.is_alive():
            error = TimeoutError(f"agent {name}: deadline {timeout}s exceeded (attempt {attempt + 1})")
        if error is None:
            return result  # type: ignore[return-value]
        if attempt == attempts - 1:
            return {"agent": name, "status": "fail", "score": 0.0, "items": [],
                    "unavailable": True,
                    "meta": {"reason": f"agent {name} unavailable: {error}"}}
    return {"agent": name, "status": "fail", "score": 0.0, "items": [],
            "unavailable": True, "meta": {"reason": f"agent {name} unavailable"}}


# --- облачные агенты (Cloud.ru / GigaChat / OpenAI-совместимые) -----------------

CODE_META = {
    "RD-08": ("rd", 0.40, "critical"),
    "RD-16": ("rd", 0.15, "major"),
    "RD-20": ("rd", 0.15, "major"),
    "RD-27": ("rd", 0.15, "major"),
    "RD-30": ("rd", 0.15, "major"),
    "LOG-01": ("logic", 0.25, "major"),
    "LOG-04": ("logic", 0.25, "major"),
    "LOG-08": ("logic", 0.25, "major"),
    "LOG-09": ("logic", 0.25, "critical"),
}

PROMPT_VERSION = {"rd": "rd-v1.2", "logic": "logic-v1.0", "recheck": "recheck-v1.0"}

SYSTEM_PROMPTS = {
    "rd": (
        "Ты — нормоконтролёр студенческих работ по РД ФГБОУ ВО «КнАГУ» 013-2016 "
        "«Текстовые студенческие работы. Правила оформления».\n"
        "Проверь текст отчёта строго по пяти пунктам чек-листа (код — вес, тяжесть):\n"
        "- RD-08 — 0.40, critical (п. 4): наличие обязательных структурных элементов "
        "(Введение, Заключение, Список использованных источников).\n"
        "- RD-16 — 0.15, major (п. 5.1): заголовки без точки в конце.\n"
        "- RD-20 — 0.15, major (п. 5.2): нумерация разделов арабскими цифрами без точки после номера.\n"
        "- RD-27 — 0.15, major (п. 5.4): после формулы есть расшифровка символов со слова «где» "
        "(с новой строки, без двоеточия).\n"
        "- RD-30 — 0.15, major (п. 5.6): пробел между числом и единицей измерения (100 кВт, 40 °С); "
        "знак градуса — без пробела перед ним.\n"
        "По каждому пункту верни отдельный элемент items (ровно 5 кодов: RD-08, RD-16, RD-20, RD-27, RD-30).\n"
        "Поле quote — ТОЧНАЯ дословная цитата из текста (до 200 символов) в месте нарушения: "
        "строка заголовка с точкой, строка формулы без «где», строка с «100кВт» и т. п. "
        "Если элемент отсутствует — напиши в quote «отсутствует: …». Не придумывай цитаты.\n"
        "Верни ТОЛЬКО JSON без пояснений и markdown:\n"
        '{"status":"pass|fail","score":0.0,"items":[{"code":"RD-08","status":"ok|defect",'
        '"severity":"critical|major|minor","message":"кратко","quote":"точная цитата до 200 символов",'
        '"confidence":0.0}]}\n'
        "Правило: status=fail только при critical-дефекте; иначе pass. "
        "score = доля выполненных весов (0..1). Проверяй только то, что видно в тексте."
    ),
    "logic": (
        "Ты — проверяющий логики студенческого отчёта (соответствие заданию и методичке).\n"
        "Проверь текст по критериям (код — вес, тяжесть):\n"
        "- LOG-01 — 0.25, major: цель работы сформулирована.\n"
        "- LOG-04 — 0.25, major: нет бездоказательных утверждений "
        "(«очевидно», «всем известно», «безусловно»).\n"
        "- LOG-08 — 0.25, major: аргументация структурирована (нумерованные разделы).\n"
        "- LOG-09 — 0.25, critical: заключение присутствует и не пустое.\n"
        "Верни ТОЛЬКО JSON без пояснений и markdown:\n"
        '{"status":"pass|fail","score":0.0,"items":[{"code":"LOG-01","status":"ok|defect",'
        '"severity":"critical|major|minor","message":"кратко","quote":"цитата до 200 символов",'
        '"confidence":0.0}]}\n'
        "Правило: status=fail только при critical-дефекте; иначе pass. "
        "score = доля выполненных весов (0..1)."
    ),
}

def _custom_logic_prompt(custom: dict) -> str:
    """Системный промпт агента логики по загруженному файлу правил."""
    rules = custom.get("rules") or {}
    name = str(custom.get("name") or "logic_rules.md")
    lines = [
        "Ты — проверяющий логики студенческого отчёта.",
        f"Проверь текст строго по критериям из загруженного файла правил «{name}» "
        f"(критериев: {len(rules)}). Код — вес, тяжесть (severity) критерия:",
    ]
    for code, rule in rules.items():
        criterion = str(rule.get("criterion") or "").strip()
        if len(criterion) > 500:
            criterion = criterion[:499].rstrip() + "…"
        weight = float(rule.get("weight") or 0.0)
        severity = str(rule.get("severity") or "major")
        lines.append(f"- {code} — {weight:g}, {severity}: {criterion}")
    lines += [
        "Проверь каждый критерий из списка и верни отдельный элемент items с тем же кодом "
        "(не добавляй коды, которых нет в списке, и не пропускай коды из списка).",
        "Поле quote — ТОЧНАЯ дословная цитата из текста (до 200 символов) в месте нарушения; "
        "если элемент отсутствует — напиши в quote «отсутствует: …». Не придумывай цитаты.",
        "Верни ТОЛЬКО JSON без пояснений и markdown:",
        '{"status":"pass|fail","score":0.0,"items":[{"code":"<код из списка>",'
        '"status":"ok|defect","severity":"critical|major|minor","message":"кратко",'
        '"quote":"цитата до 200 символов","confidence":0.0}]}',
        "Правило: status=fail только при critical-дефекте; иначе pass. "
        "score = доля выполненных весов (0..1). Учитывай тяжесть дефекта из файла правил. "
        "Проверяй только то, что видно в тексте.",
    ]
    return "\n".join(lines)


def _logic_code_meta(custom: dict) -> dict:
    """CODE_META-совместимая карта для пользовательских правил логики."""
    return {
        code: ("logic", float(rule.get("weight") or 0.0), str(rule.get("severity") or "major"))
        for code, rule in (custom.get("rules") or {}).items()
    }


RECHECK_SYSTEM_PROMPT = (
    "Ты — контролёр качества проверки студенческого отчёта. Тебе дают список замечаний "
    "(JSON) и текст отчёта. Для каждого замечания проверь, подтверждается ли оно текстом:\n"
    "- confirm — нарушение действительно есть и цитата соответствует тексту;\n"
    "- reject — замечание ошибочно, цитаты в тексте нет или правило не нарушено.\n"
    "Верни ТОЛЬКО JSON без пояснений и markdown:\n"
    '{"checks":[{"code":"RD-16","quote":"цитата из замечания","verdict":"confirm|reject",'
    '"reason":"кратко почему"}]}\n'
    "В checks должно быть ровно столько элементов, сколько замечаний во входном списке."
)


def cloud_config(config: dict, api_key: str | None = None) -> dict:
    """Собрать конфиг провайдера: ключ из аргумента -> config -> окружения."""
    cloud = dict(config.get("cloud_ai") or {})
    prov = str(config.get("provider") or "gigachat").strip().lower()
    if prov in ("cloud_ai", "cloud"):
        prov = str(cloud.get("provider") or "gigachat").strip().lower()
    cloud["api_key"] = api_key or cloud.get("api_key") or os.getenv("CLOUD_AI_API_KEY", "")
    if prov in ("cloudru", "cloud_ru", "cloud.ru", "foundation"):
        prov = "cloudru"
        model = str(cloud.get("model") or "").strip()
        if not model or model in ("GigaChat", "gpt-4o-mini", "gpt-4o"):
            cloud["model"] = providers.CLOUDRU_MODEL_DEFAULT
        base = str(cloud.get("base_url") or "").strip()
        cloud["base_url"] = base if "cloud.ru" in base else providers.CLOUDRU_BASE_URL
    elif not cloud.get("model"):
        cloud["model"] = "GigaChat" if prov.startswith("gigachat") else "gpt-4o-mini"
    cloud["provider"] = prov
    return cloud


def normalize_cloud_verdict(agent: str, raw: str, code_meta: Optional[dict] = None,
                            force_severity: bool = False) -> dict:
    """Привести JSON модели к внутреннему формату вердикта агента.

    `code_meta` подменяет CODE_META (пользовательские правила логики: свои коды,
    веса и тяжести); при `force_severity` тяжесть берётся из правил, а не из
    ответа модели.
    """
    data = providers.parse_json_object(raw)
    items_in = data.get("items")
    if not isinstance(items_in, list):
        items_in = []
    meta_map = CODE_META if code_meta is None else code_meta

    items = []
    for it in items_in:
        if not isinstance(it, dict):
            continue
        code = str(it.get("code") or "").strip().upper()
        known = meta_map.get(code)
        st = str(it.get("status") or "").strip().lower()
        ok = st in ("ok", "pass", "compliant", "yes", "true")
        if force_severity:
            # тяжесть из файла правил авторитетна; код вне файла не влияет на статус
            severity = str(known[2]) if known else "major"
        else:
            severity = str(it.get("severity") or (known[2] if known else "major")).strip().lower()
        if severity not in ("critical", "major", "minor", "info"):
            severity = str(known[2]) if (force_severity and known) else "major"
        try:
            confidence = float(it.get("confidence", 0.7))
        except (TypeError, ValueError):
            confidence = 0.7
        items.append({
            "agent": agent,
            "code": code or "MODEL-ITEM",
            "status": "ok" if ok else "defect",
            "severity": severity,
            "weight": known[1] if known else 0.0,
            "message": str(it.get("message") or ("выполнено" if ok else "замечание модели"))[:400],
            "quote": str(it.get("quote") or "")[:200],
            "confidence": round(max(0.0, min(1.0, confidence)), 2),
        })

    known_items = [it for it in items if it["code"] in meta_map]
    total_w = sum(meta_map[it["code"]][1] for it in known_items)
    ok_w = sum(meta_map[it["code"]][1] for it in known_items if it["status"] == "ok")
    score = data.get("score")
    try:
        score = float(score) if score is not None else (ok_w / total_w if total_w else 1.0)
    except (TypeError, ValueError):
        score = ok_w / total_w if total_w else 1.0
    score = round(max(0.0, min(1.0, score)), 3)

    # D7: fail агента только при critical-дефекте (сохраняет три уровня вердикта)
    has_critical = any(it["status"] == "defect" and it["severity"] == "critical" for it in items)
    status = "fail" if has_critical else "pass"

    return {
        "agent": agent,
        "status": status,
        "score": score,
        "items": items,
        "unavailable": False,
        "meta": {"mode": "cloud_ai"},
    }


# --- кэш ответов модели -------------------------------------------------------

def _chat_cache_key(prefix: str, agent: str, messages: list[dict], cloud_cfg: dict) -> str:
    """Ключ кэша: провайдер/модель/base_url + sha256(ключа) + промпт + сообщения."""
    key_hash = hashlib.sha256(str(cloud_cfg.get("api_key") or "").encode("utf-8")).hexdigest()
    # версия промпта: для перепроверки — своя (recheck-*), а не версия агента
    prompt_version = PROMPT_VERSION.get(prefix) or PROMPT_VERSION.get(agent, "v1")
    return make_key(
        prefix, agent, cloud_cfg.get("provider"), cloud_cfg.get("model"),
        cloud_cfg.get("base_url") or "", key_hash, prompt_version,
        json.dumps(messages, ensure_ascii=False, sort_keys=True),
    )


def _chat_cached(messages: list[dict], cloud_cfg: dict, *, prefix: str, agent: str,
                 cache: Optional[TTLCache], use_cache: bool) -> tuple[str, bool]:
    key = _chat_cache_key(prefix, agent, messages, cloud_cfg) if (cache and use_cache) else ""
    if key:
        cached = cache.get(key)
        if isinstance(cached, str) and cached:
            return cached, True
    raw = providers.chat(messages, cloud_cfg)
    if key and isinstance(raw, str) and raw:
        cache.set(key, raw)
    return raw, False


def _cloud_agent(name: str, text: str, cloud_cfg: dict, *,
                 cache: Optional[TTLCache] = None, use_cache: bool = True,
                 logic_rules: Optional[dict] = None) -> dict:
    if not cloud_cfg.get("api_key"):
        raise RuntimeError("не указан ключ API (введите ключ в настройках или задайте CLOUD_AI_API_KEY)")
    custom = (logic_rules if (name == "logic" and isinstance(logic_rules, dict)
                              and logic_rules.get("rules")) else None)
    system = _custom_logic_prompt(custom) if custom else SYSTEM_PROMPTS[name]
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": f"Текст отчёта:\n\n{text}"},
    ]
    raw, cache_hit = _chat_cached(messages, cloud_cfg, prefix="chat", agent=name,
                                  cache=cache, use_cache=use_cache)
    if custom:
        verdict = normalize_cloud_verdict(name, raw, code_meta=_logic_code_meta(custom),
                                          force_severity=True)
    else:
        verdict = normalize_cloud_verdict(name, raw)
    verdict["meta"] = {
        "mode": "cloud_ai",
        "provider": cloud_cfg.get("provider"),
        "model": cloud_cfg.get("model"),
        "cache_hit": cache_hit,
    }
    if custom:
        verdict["meta"]["logic_rules"] = _logic_rules_meta(custom)
    return verdict


def recheck_cloud_verdict(agent: str, verdict: dict, text: str, cloud_cfg: dict, *,
                          cache: Optional[TTLCache] = None, use_cache: bool = True,
                          code_meta: Optional[dict] = None) -> dict:
    """Второй проход (перепроверка): модель подтверждает или отклоняет замечания.

    Отклонённые замечания переводятся в `ok` (снимаются из findings), балл и
    статус агента пересчитываются по весам CODE_META. При отсутствии замечаний
    второй запрос не делается.
    """
    items = verdict.get("items") or []
    defects = [it for it in items if it.get("status") == "defect"]
    meta = verdict.setdefault("meta", {})
    if not defects:
        meta["recheck"] = {"enabled": True, "mode": "model", "confirmed": 0, "rejected": 0, "checks": []}
        return verdict

    payload = [{"code": it.get("code"), "message": it.get("message"), "quote": it.get("quote", "")}
               for it in defects]
    messages = [
        {"role": "system", "content": RECHECK_SYSTEM_PROMPT},
        {"role": "user", "content": (
            "Замечания для перепроверки (JSON):\n"
            + json.dumps(payload, ensure_ascii=False)
            + f"\n\nТекст отчёта:\n\n{text}"
        )},
    ]
    raw, _ = _chat_cached(messages, cloud_cfg, prefix="recheck", agent=agent,
                          cache=cache, use_cache=use_cache)
    data = providers.parse_json_object(raw)
    checks_in = data.get("checks")
    if not isinstance(checks_in, list) or not checks_in:
        raise ValueError("перепроверка: модель не вернула список checks")

    remaining = list(defects)
    details = []
    confirmed = rejected = 0
    for chk in checks_in:
        if not isinstance(chk, dict) or not remaining:
            continue
        code = str(chk.get("code") or "").strip().upper()
        quote = str(chk.get("quote") or "").strip()
        target = None
        for idx, it in enumerate(remaining):
            if str(it.get("code") or "").upper() == code and (
                    not quote or quote[:60] in str(it.get("quote") or "") or str(it.get("quote") or "")[:60] in quote):
                target = remaining.pop(idx)
                break
        if target is None:
            target = remaining.pop(0)
        v = str(chk.get("verdict") or "confirm").strip().lower()
        reason = str(chk.get("reason") or "")[:200]
        is_reject = v in ("reject", "rejected", "refute", "refuted", "no", "false", "отклонить", "нет")
        if is_reject:
            rejected += 1
            target["status"] = "ok"
            target["recheck_verdict"] = "reject"
            target["recheck_reason"] = reason
        else:
            confirmed += 1
            target["recheck_verdict"] = "confirm"
            if reason:
                target["recheck_reason"] = reason
        details.append({"code": target.get("code"), "quote": str(target.get("quote") or "")[:80],
                        "verdict": "reject" if is_reject else "confirm", "reason": reason})

    recheck_map = CODE_META if code_meta is None else code_meta
    known_items = [it for it in items if it.get("code") in recheck_map
                   and recheck_map[it["code"]][0] == agent]
    total_w = sum(recheck_map[it["code"]][1] for it in known_items)
    ok_w = sum(recheck_map[it["code"]][1] for it in known_items if it.get("status") == "ok")
    if total_w:
        verdict["score"] = round(ok_w / total_w, 3)
    has_critical = any(it.get("status") == "defect" and it.get("severity") == "critical" for it in items)
    verdict["status"] = "fail" if has_critical else "pass"
    meta["recheck"] = {"enabled": True, "mode": "model", "confirmed": confirmed, "rejected": rejected, "checks": details}
    return verdict


def recheck_deterministic(agent: str, verdict: dict, text: str) -> dict:
    """Детерминированная перепроверка (dry-run и офлайн-фолбэк): проверяем, что
    цитата-якорь каждого замечания действительно есть в тексте (или это
    обоснованное «отсутствует: …»). Замечания без опоры в тексте снимаются,
    балл и статус пересчитываются по весам пунктов.
    """
    items = verdict.get("items") or []
    defects = [it for it in items if isinstance(it, dict) and it.get("status") == "defect"]
    meta = verdict.setdefault("meta", {})
    if not defects:
        meta["recheck"] = {"enabled": True, "mode": "anchor", "confirmed": 0,
                           "rejected": 0, "checks": []}
        return verdict
    confirmed = rejected = 0
    checks = []
    for it in defects:
        quote = str(it.get("quote") or "").strip()
        anchor = rd_rules.find_anchor(text, quote)
        missing = quote.lower().startswith("отсутствует")
        if anchor["found"] or missing:
            confirmed += 1
            it["recheck_verdict"] = "confirm"
            checks.append({"code": it.get("code"), "quote": quote[:80],
                           "verdict": "confirm",
                           "reason": "цитата найдена в тексте" if anchor["found"]
                           else "подтверждено отсутствие элемента"})
        else:
            rejected += 1
            it["status"] = "ok"
            it["recheck_verdict"] = "reject"
            it["recheck_reason"] = "цитата не найдена в тексте"
            checks.append({"code": it.get("code"), "quote": quote[:80],
                           "verdict": "reject", "reason": "цитата не найдена в тексте"})
    own = [it for it in items if isinstance(it, dict) and it.get("agent") == agent
           and float(it.get("weight") or 0) > 0]
    total_w = sum(float(it["weight"]) for it in own)
    if total_w:
        ok_w = sum(float(it["weight"]) for it in own if it.get("status") == "ok")
        verdict["score"] = round(ok_w / total_w, 3)
    has_critical = any(it.get("status") == "defect" and it.get("severity") == "critical"
                       for it in items)
    verdict["status"] = "fail" if has_critical else "pass"
    meta["recheck"] = {"enabled": True, "mode": "anchor", "confirmed": confirmed,
                       "rejected": rejected, "checks": checks}
    return verdict


def _checks_summary(agent_verdict: dict) -> list[dict]:
    out = []
    for it in agent_verdict.get("items") or []:
        if not isinstance(it, dict):
            continue
        entry = {
            "code": it.get("code"),
            "status": it.get("status"),
            "severity": it.get("severity"),
            "message": it.get("message", ""),
            "quote": it.get("quote", ""),
        }
        if it.get("rule"):
            entry["rule"] = {k: (it["rule"].get(k)) for k in ("code", "clause", "severity", "scope")}
        if it.get("anchor") and it["anchor"].get("found") is not None:
            entry["anchor_line"] = it["anchor"].get("line")
        if it.get("recheck_verdict"):
            entry["recheck_verdict"] = it["recheck_verdict"]
        out.append(entry)
    return out


def _orchestrate_cloud(report_text: str, config: dict, report_path: str,
                       on_stage=None, api_key: str | None = None, on_event=None) -> dict:
    truncated = truncate(report_text, int(config.get("max_tokens_budget", 8000)))
    cloud_cfg = cloud_config(config, api_key)
    cache_cfg = config.get("cache") if isinstance(config.get("cache"), dict) else {}
    use_cache = bool(cache_cfg.get("enabled", True))
    cache = LLM_CACHE if use_cache else None
    if use_cache:
        # лимиты из config.yaml (осторожно: нечисловые значения игнорируются)
        try:
            if cache_cfg.get("max_entries") is not None:
                LLM_CACHE.max_entries = max(1, int(cache_cfg["max_entries"]))
            if cache_cfg.get("ttl_sec") is not None:
                LLM_CACHE.ttl_sec = float(cache_cfg["ttl_sec"])
        except (TypeError, ValueError):
            pass
    recheck_on = bool(config.get("recheck", False))
    custom_logic = _custom_logic_rules(config)
    custom_code_meta = _logic_code_meta(custom_logic) if custom_logic else None

    errors: list[str] = []
    fallback_agents: list[str] = []

    _emit(on_event, "orchestrator",
          message=("Текст усечён до бюджета токенов" if len(truncated) < len(report_text)
                   else "Текст принят без усечения"),
          chars=len(report_text), sent_chars=len(truncated),
          provider=cloud_cfg.get("provider"), model=cloud_cfg.get("model"),
          cache_enabled=use_cache, recheck=recheck_on)

    def call(name: str, pct_from: int, pct_to: int) -> dict:
        label = _agent_label(name)
        _emit(on_event, "agent_start", agent=name, label=label, mode="cloud", pct=pct_from)
        if on_stage:
            on_stage(label, pct_from)
        t0 = time.perf_counter()
        cache_hit = False
        fallback = False
        try:
            verdict = _cloud_agent(name, truncated, cloud_cfg, cache=cache, use_cache=use_cache,
                                   logic_rules=custom_logic)
            cache_hit = bool((verdict.get("meta") or {}).get("cache_hit"))
            if cache_hit:
                _emit(on_event, "cache_hit", agent=name, label=label,
                      message="ответ взят из кэша")
        except Exception as exc:  # noqa: BLE001 — модель/сеть/ключ: оффлайн-фолбэк
            errors.append(f"{name}: {exc}")
            fallback = True
            fallback_agents.append(name)
            _emit(on_event, "agent_error", agent=name, label=label,
                  message=str(exc), fallback=True)
            verdict = (agent_rd if name == "rd" else agent_logic)(truncated, config)
            verdict.setdefault("meta", {})["fallback"] = True

        if recheck_on:
            _emit(on_event, "recheck_start", agent=name, label=label)
            if fallback:
                # модель недоступна — детерминированная проверка цитат-якорей
                verdict = recheck_deterministic(name, verdict, truncated)
                rc = (verdict.get("meta") or {}).get("recheck") or {}
                _emit(on_event, "recheck_done", agent=name, label=label,
                      confirmed=int(rc.get("confirmed", 0)),
                      rejected=int(rc.get("rejected", 0)), mode="anchor")
            else:
                try:
                    verdict = recheck_cloud_verdict(name, verdict, truncated, cloud_cfg,
                                                    cache=cache, use_cache=use_cache,
                                                    code_meta=(custom_code_meta
                                                               if (name == "logic" and custom_logic)
                                                               else None))
                    rc = (verdict.get("meta") or {}).get("recheck") or {}
                    _emit(on_event, "recheck_done", agent=name, label=label,
                          confirmed=int(rc.get("confirmed", 0)),
                          rejected=int(rc.get("rejected", 0)), mode="model")
                except Exception as exc:  # noqa: BLE001 — перепроверка не должна терять результат
                    verdict.setdefault("meta", {})["recheck"] = {"enabled": True, "error": str(exc)}
                    _emit(on_event, "agent_warning", agent=name, label=label,
                          message=f"перепроверка не выполнена: {exc}")

        for it in verdict.get("items") or []:
            if isinstance(it, dict):
                rd_rules.enrich_finding(it, report_text)

        defects = [it for it in verdict.get("items") or [] if it.get("status") == "defect"]
        duration_ms = int((time.perf_counter() - t0) * 1000)
        _emit(on_event, "agent_done", agent=name, label=label,
              status=verdict.get("status"), score=verdict.get("score"),
              defects=len(defects), duration_ms=duration_ms,
              cache_hit=cache_hit, fallback=fallback, pct=pct_to)
        if on_stage:
            on_stage(f"{label}: готово" if not fallback else f"{label}: офлайн-фолбэк", pct_to)
        return verdict

    rd = call("rd", 10, 40)
    logic = call("logic", 45, 70)

    if on_stage:
        on_stage("Агрегация вердиктов (D4)", 80)

    verdict = aggregate_verdict(
        rd["status"], float(rd["score"]), logic["status"], float(logic["score"]),
        weights=config["weights"], threshold=config["threshold"],
    )
    _emit(on_event, "aggregate", status=verdict["status"], total=verdict["total"],
          rule="D4", threshold=config["threshold"])

    findings = [it for ag in (rd, logic) for it in ag.get("items", []) if it["status"] == "defect"]
    for name in ("rd", "logic"):
        if name in fallback_agents:
            findings.append({
                "agent": name, "severity": "info", "code": "CLOUD_FALLBACK",
                "message": "модель недоступна — применены оффлайн-эвристики",
                "quote": "", "confidence": 0.0,
            })
    for ag in (rd, logic):
        if ag.get("unavailable"):
            findings.append({"agent": ag["agent"], "severity": "info",
                             "code": "AGENT_UNAVAILABLE", "message": ag["meta"]["reason"],
                             "quote": "", "confidence": 0.0})

    if on_stage:
        on_stage("Формирование вердикта", 90)

    meta = {
        "version": "v1.0",
        "mode": "cloud_ai",
        "provider": cloud_cfg.get("provider"),
        "model": cloud_cfg.get("model"),
        "threshold_used": config["threshold"],
        "weights_used": {"rd": config["weights"]["rd"], "logic": config["weights"]["logic"]},
        "report": report_path,
        "cloud_errors": errors,
        "fallback_agents": fallback_agents,
        "cache_hits": sum(1 for ag in (rd, logic) if (ag.get("meta") or {}).get("cache_hit")),
        "recheck_used": recheck_on,
        "checks": {"rd": _checks_summary(rd), "logic": _checks_summary(logic)},
        "agent_meta": {"rd": rd.get("meta") or {}, "logic": logic.get("meta") or {}},
    }
    if custom_logic:
        meta["logic_rules"] = _logic_rules_meta(custom_logic)
    return {
        "status": verdict["status"],
        "scores": {"rd": float(rd["score"]), "logic": float(logic["score"]),
                   "total": verdict["total"]},
        "findings": findings,
        "partial": bool(rd.get("unavailable") or logic.get("unavailable")),
        "meta": meta,
    }


def orchestrate(report_text: str, config: dict, report_path: str = "",
                on_stage=None, api_key: str | None = None, on_event=None) -> dict:
    """Полный конвейер: усечение -> два агента -> агрегация D4 -> вердикт по схеме.

    provider=dry-run: детерминированные оффлайн-агенты (ключи не нужны).
    provider=cloudru/gigachat/openai/cloud_ai: агенты вызывают модель; при сбое
    модели — оффлайн-фолбэк с замечанием CLOUD_FALLBACK (результат не теряется).
    `on_stage(label, pct)` — прогресс; `on_event(dict)` — события для анимации.
    """
    provider = str(config.get("provider") or "dry-run").strip().lower()
    if provider in CLOUD_PROVIDERS:
        return _orchestrate_cloud(report_text, config, report_path, on_stage, api_key, on_event)

    truncated = truncate(report_text, int(config.get("max_tokens_budget", 8000)))
    cache_cfg = config.get("cache") if isinstance(config.get("cache"), dict) else {}
    recheck_on = bool(config.get("recheck", False))
    _emit(on_event, "orchestrator",
          message=("Текст усечён до бюджета токенов" if len(truncated) < len(report_text)
                   else "Текст принят без усечения (dry-run)"),
          chars=len(report_text), sent_chars=len(truncated),
          provider="dry-run", model="dry-run",
          cache_enabled=bool(cache_cfg.get("enabled", True)), recheck=recheck_on)

    def call(name: str, fn, pct_from: int, pct_to: int) -> dict:
        label = _agent_label(name)
        _emit(on_event, "agent_start", agent=name, label=label, mode="dry-run", pct=pct_from)
        if on_stage:
            on_stage(label, pct_from)
        t0 = time.perf_counter()
        ag = run_agent(fn, name, truncated, config)
        if recheck_on and not ag.get("unavailable"):
            _emit(on_event, "recheck_start", agent=name, label=label)
            ag = recheck_deterministic(name, ag, truncated)
            rc = (ag.get("meta") or {}).get("recheck") or {}
            _emit(on_event, "recheck_done", agent=name, label=label,
                  confirmed=int(rc.get("confirmed", 0)),
                  rejected=int(rc.get("rejected", 0)), mode="anchor")
        for it in ag.get("items") or []:
            if isinstance(it, dict):
                rd_rules.enrich_finding(it, report_text)
        defects = [it for it in ag.get("items") or [] if it.get("status") == "defect"]
        duration_ms = int((time.perf_counter() - t0) * 1000)
        _emit(on_event, "agent_done", agent=name, label=label,
              status=ag.get("status"), score=ag.get("score"), defects=len(defects),
              duration_ms=duration_ms, cache_hit=False, fallback=bool(ag.get("unavailable")),
              pct=pct_to)
        if on_stage:
            on_stage(f"{label}: готово" if not ag.get("unavailable") else f"{label}: агент недоступен", pct_to)
        return ag

    rd = call("rd", agent_rd, 10, 40)
    logic = call("logic", agent_logic, 45, 70)

    if on_stage:
        on_stage("Агрегация вердиктов (D4)", 80)
    verdict = aggregate_verdict(
        rd["status"], float(rd["score"]), logic["status"], float(logic["score"]),
        weights=config["weights"], threshold=config["threshold"],
    )
    _emit(on_event, "aggregate", status=verdict["status"], total=verdict["total"],
          rule="D4", threshold=config["threshold"])

    findings = [it for ag in (rd, logic) for it in ag.get("items", []) if it["status"] == "defect"]
    for ag in (rd, logic):
        if ag.get("unavailable"):
            findings.append({"agent": ag["agent"], "severity": "info",
                             "code": "AGENT_UNAVAILABLE", "message": ag["meta"]["reason"],
                             "quote": "", "confidence": 0.0})

    if on_stage:
        on_stage("Формирование вердикта", 90)

    meta = {
        "version": "v1.0",
        "mode": config.get("mode", "dry-run"),
        "threshold_used": config["threshold"],
        "weights_used": {"rd": config["weights"]["rd"], "logic": config["weights"]["logic"]},
        "report": report_path,
        "fallback_agents": [],
        "cache_hits": 0,
        "recheck_used": recheck_on,
        "checks": {"rd": _checks_summary(rd), "logic": _checks_summary(logic)},
        "agent_meta": {"rd": rd.get("meta") or {}, "logic": logic.get("meta") or {}},
    }
    custom_logic = _custom_logic_rules(config)
    if custom_logic:
        meta["logic_rules"] = _logic_rules_meta(custom_logic)
    return {
        "status": verdict["status"],
        "scores": {"rd": float(rd["score"]), "logic": float(logic["score"]),
                   "total": verdict["total"]},
        "findings": findings,
        "partial": bool(rd.get("unavailable") or logic.get("unavailable")),
        "meta": meta,
    }
