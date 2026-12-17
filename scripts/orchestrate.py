"""Оркестратор (Этап 3): усечение текста, вызов агентов с таймаутом/ретраем,
агрегация по D4 и частичный результат при отказе агента.

v1.0 (dry-run): агенты — детерминированные проверяющие по text-пунктам
`skills/checklist_rd.md` / `skills/criteria_logic.md` (layout-пункты в v1.0
возвращаются not_applicable на стороне скилла; здесь их нет в наборе).
Режим dry_run включается `config.dry_run.force_unavailable: [имена агентов]`
для детерминированной эмуляции отказа (тесты Этапа 3). Настоящий дедлайн
проверяется потоком + join(timeout) — механизм реальный, в dry-run агент
мгновенный, таймаут срабатывает только при форсированном отказе.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

from aggregate import aggregate_verdict

VALID_AGENT_NAMES = ("rd", "logic")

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
_RE_ABBR_IN_HEADING = re.compile(r"\b(?:ГОСТ|РД|ТУ|СНиП|ПЗ|КР|КП|ВКР|ДР|ДП|МД)\b")
_RE_UNIT_NOSPACE = re.compile(r"\d(?:[\u00a0 ])?[кМВт°%]{2,}|\d%")


def _lines(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.strip()]


def _is_heading(line: str) -> bool:
    return bool(_RE_HEADING.match(line))


def agent_rd(text: str, config: dict) -> dict:
    """Проверяющий по РД: text-scope пункты checklist_rd.md v1.1 (таблица A–P,
    только колонка text). score = вес ок-проверок / сумма весов применимых.
    """
    if "rd" in config.get("dry_run", {}).get("force_unavailable", []):
        raise AgentUnavailable("dry-run force: rd")
    weights = {"struct": 0.40, "dot_heading": 0.15, "numbering": 0.15,
               "where_decode": 0.15, "unit_space": 0.15}
    lines = _lines(text)
    struct_ok = any(re.search(r"\b(Введение|Заключение|Список использованных источников)\b", ln) for ln in lines)
    heading_lines = [ln for ln in lines if _is_heading(ln)]
    # библиографические строки не заголовки (содержат « : » / « – ») — эвристика v1.0
    heading_lines = [ln for ln in heading_lines if " : " not in ln and " – " not in ln]
    dot_ok = not any(ln.rstrip().endswith(".") for ln in heading_lines)
    numbering_ok = any(re.match(r"^\s*\d+\s+", ln) for ln in lines)
    where_ok = any(re.match(r"^\s*где\s", ln, re.IGNORECASE) for ln in lines)
    unit_ok = not any(_RE_UNIT_NOSPACE.search(ln) for ln in lines)

    results = {"struct": struct_ok, "dot_heading": dot_ok, "numbering": numbering_ok,
               "where_decode": where_ok, "unit_space": unit_ok}
    ok_weight = sum(w for k, w in weights.items() if results[k])
    total_weight = sum(weights.values())
    score = round(ok_weight / total_weight, 3) if total_weight else 1.0
    # critical из чек-листа: отсутствие обязательных структурных элементов (RD-08)
    status = "fail" if not struct_ok else "pass"

    return {"agent": "rd", "status": status, "score": score,
            "items": [], "unavailable": False,
            "meta": {"checklist_version": "v1.1", "mode": "dry-run"}}


_RE_BASELESS = re.compile(r"\b(очевидно|конечно|безусловно|всем известно|само собой)\b", re.IGNORECASE)


def agent_logic(text: str, config: dict) -> dict:
    """Проверяющий по логике: text-scope подмножество criteria_logic.md v1.0
    (LOG: цель, непустое заключение, нумерованные разделы, отсутствие
    утверждений без основания в заключении)."""
    if "logic" in config.get("dry_run", {}).get("force_unavailable", []):
        raise AgentUnavailable("dry-run force: logic")
    weights = {"goal": 0.25, "conclusion_nonempty": 0.25,
               "numbered_sections": 0.25, "no_baseless": 0.25}
    lines = _lines(text)
    text_low = text.lower()
    goal_ok = "цель" in text_low
    conclusion_idx = next((i for i, ln in enumerate(lines)
                           if re.match(r"^\s*Заключение\b", ln)), None)
    conclusion_ok = conclusion_idx is not None and any(
        ln.strip() for ln in lines[conclusion_idx + 1:])  # есть текст после заголовка
    numbered_ok = any(re.match(r"^\s*\d+\s+", ln) for ln in lines)
    # baseless-маркеры ищем в самом заключении (последний блок до «Список...»/конца)
    conclusion_text = "\n".join(lines[conclusion_idx + 1:]) if conclusion_idx is not None else ""
    no_baseless_ok = not _RE_BASELESS.search(conclusion_text)

    results = {"goal": goal_ok, "conclusion_nonempty": conclusion_ok,
               "numbered_sections": numbered_ok, "no_baseless": no_baseless_ok}
    ok_weight = sum(w for k, w in weights.items() if results[k])
    total_weight = sum(weights.values())
    score = round(ok_weight / total_weight, 3) if total_weight else 1.0
    # critical из критериев: отсутствие заключения (LOG-09) -> fail
    status = "fail" if not conclusion_ok else ("pass" if score >= 0.7 else "pass")
    return {"agent": "logic", "status": status, "score": score,
            "items": [], "unavailable": False,
            "meta": {"criteria_version": "v1.0", "mode": "dry-run"}}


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
        # попытка провалилась — пробуем ещё (ретрай), последний отказ -> unavailable
        if attempt == attempts - 1:
            return {"agent": name, "status": "fail", "score": 0.0, "items": [],
                    "unavailable": True,
                    "meta": {"reason": f"agent {name} unavailable: {error}"}}
    return {"agent": name, "status": "fail", "score": 0.0, "items": [],
            "unavailable": True, "meta": {"reason": f"agent {name} unavailable"}}


def orchestrate(report_text: str, config: dict, report_path: str = "") -> dict:
    """Полный конвейер (v1.0): усечение -> два агента -> агрегация D4 -> вердикт по схеме."""
    truncated = truncate(report_text, int(config.get("max_tokens_budget", 8000)))

    rd = run_agent(agent_rd, "rd", truncated, config)
    logic = run_agent(agent_logic, "logic", truncated, config)

    verdict = aggregate_verdict(
        rd["status"], float(rd["score"]), logic["status"], float(logic["score"]),
        weights=config["weights"], threshold=config["threshold"],
    )

    findings = list(rd.get("items", [])) + list(logic.get("items", []))
    for ag in (rd, logic):
        if ag.get("unavailable"):
            findings.append({"agent": ag["agent"], "severity": "info",
                             "code": "AGENT_UNAVAILABLE", "message": ag["meta"]["reason"],
                             "quote": "", "confidence": 0.0})

    return {
        "status": verdict["status"],
        "scores": {"rd": float(rd["score"]), "logic": float(logic["score"]),
                   "total": verdict["total"]},
        "findings": findings,
        "partial": bool(rd.get("unavailable") or logic.get("unavailable")),
        "meta": {
            "version": "v1.0",
            "mode": config.get("mode", "dry-run"),
            "threshold_used": config["threshold"],
            "weights_used": {"rd": config["weights"]["rd"], "logic": config["weights"]["logic"]},
            "report": report_path,
        },
    }
