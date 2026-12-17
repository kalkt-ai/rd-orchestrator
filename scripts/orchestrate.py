"""Оркестратор (Этап 3): усечение текста, вызов агентов с таймаутом/ретраем,
агрегация по D4 и частичный результат при отказе агента.

v1.0 (dry-run, Этап 6): агенты возвращают по пунктам (items с кодами чек-листа
RD-xx / критериев LOG-xx, severity, цитатой ≤200 симв.) — это даёт калибровку:
покрытие засеянных дефектов корпуса, FP/FN (см. scripts/gen_corpus.py,
scripts/evaluate_corpus.py, docs/EVALUATION.md).

Режим dry_run: `config.dry_run.force_unavailable: [имена]` — детерминированная
эмуляция отказа агента (тесты Этапа 3). Дедлайн — поток + join(timeout).
"""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path

import providers
from aggregate import aggregate_verdict

VALID_AGENT_NAMES = ("rd", "logic")
CLOUD_PROVIDERS = ("cloud_ai", "cloud", "gigachat", "openai", "compatible", "cloudru", "cloud_ru", "cloud.ru", "foundation")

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
_RE_UNIT_NOSPACE = re.compile(r"\d(?:[\u00a0 ])?[кМВт°%]{2,}|\d%")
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


def _lines(text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.strip()]


def _is_heading(line: str) -> bool:
    return bool(_RE_HEADING.match(line))


def _quote(line: str) -> str:
    return line.strip()[:200]


def agent_rd(text: str, config: dict) -> dict:
    """Проверяющий по РД: text-scope пункты checklist_rd.md v1.1 (таблицы A–P,
    колонка text). items несут коды RD-xx для калибровки (Этап 6)."""
    if "rd" in config.get("dry_run", {}).get("force_unavailable", []):
        raise AgentUnavailable("dry-run force: rd")

    lines = _lines(text)
    struct_ok = any(re.search(r"\b(Введение|Заключение|Список использованных источников)\b", ln) for ln in lines)
    heading_lines = [ln for ln in lines if _is_heading(ln)]
    heading_lines = [ln for ln in heading_lines if " : " not in ln and " – " not in ln]  # не библиография
    dot_ok = not any(ln.rstrip().endswith(".") for ln in heading_lines)
    numbering_ok = any(re.match(r"^\s*\d+\s+", ln) for ln in lines)
    where_ok = any(re.match(r"^\s*где\s", ln, re.IGNORECASE) for ln in lines)
    unit_ok = not any(_RE_UNIT_NOSPACE.search(ln) for ln in lines)

    results = {"struct": struct_ok, "dot_heading": dot_ok, "numbering": numbering_ok,
               "where_decode": where_ok, "unit_space": unit_ok}
    ok_weight = sum(w for k, w in WEIGHTS_RD.items() if results[k])
    total_weight = sum(WEIGHTS_RD.values())
    score = round(ok_weight / total_weight, 3) if total_weight else 1.0
    # статус fail только на critical (RD-08): балл ниже порога даёт не fail, а
    # pass_with_remarks на уровне агрегации (D4) — так сохраняется трёхуровневый
    # вердикт v1.0: pass / pass_with_remarks / fail.
    status = "fail" if not struct_ok else "pass"

    items = []
    for key, ok in results.items():
        code, severity = SEVERITY[key]
        items.append({
            "agent": "rd", "code": code, "status": "ok" if ok else "defect",
            "severity": severity, "weight": WEIGHTS_RD[key],
            "message": {
                "struct": "обязательные структурные элементы (Введение/Заключение/Список источников) на месте"
                            if ok else "отсутствует обязательный структурный элемент (Введение/Заключение/Список использованных источников)",
                "dot_heading": "заголовки без точки в конце" if ok else "заголовок с точкой в конце",
                "numbering": "нумерация разделов арабскими цифрами присутствует" if ok else "нет нумерованных разделов",
                "where_decode": "расшифровка «где» после формулы есть" if ok else "нет расшифровки «где» после формулы",
                "unit_space": "пробел между числом и единицей соблюдается" if ok else "нет пробела между числом и единицей (100кВт, 40°С, 50%)",
            }[key],
            "quote": "" if ok else _quote(next(ln for ln in (heading_lines if key == "dot_heading" else lines)
                                              if (ln.rstrip().endswith(".") if key == "dot_heading"
                                                  else (_RE_UNIT_NOSPACE.search(ln) if key == "unit_space" else False))) if key in ("dot_heading", "unit_space") else (lines[0] if lines else "")),
            "confidence": 1.0 if ok else 0.5,
        })
    return {"agent": "rd", "status": status, "score": score, "items": items, "unavailable": False,
            "meta": {"checklist_version": "v1.1", "mode": "dry-run"}}


def agent_logic(text: str, config: dict) -> dict:
    """Проверяющий по логике: text-scope подмножество criteria_logic.md v1.0
    (LOG: цель, непустое заключение, нумерованные разделы, отсутствие
    бездоказательных маркеров в заключении). items несут коды LOG-xx (Этап 6)."""
    if "logic" in config.get("dry_run", {}).get("force_unavailable", []):
        raise AgentUnavailable("dry-run force: logic")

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

    results = {"goal": goal_ok, "conclusion_nonempty": conclusion_ok,
               "numbered_sections": numbered_ok, "no_baseless": no_baseless_ok}
    ok_weight = sum(w for k, w in WEIGHTS_LOGIC.items() if results[k])
    total_weight = sum(WEIGHTS_LOGIC.values())
    score = round(ok_weight / total_weight, 3) if total_weight else 1.0
    status = "fail" if not conclusion_ok else "pass"

    items = []
    for key, ok in results.items():
        code, severity = SEVERITY[key]
        items.append({
            "agent": "logic", "code": code, "status": "ok" if ok else "defect",
            "severity": severity, "weight": WEIGHTS_LOGIC[key],
            "message": {
                "goal": "цель работы сформулирована" if ok else "цель работы не сформулирована",
                "conclusion_nonempty": "заключение присутствует и не пустое" if ok else "заключение отсутствует или пустое",
                "numbered_sections": "нумерованные разделы есть (аргументация структурирована)" if ok else "нет нумерованных разделов (аргументация не структурирована)",
                "no_baseless": "в заключении нет бездоказательных маркеров (очевидно/всем известно...)" if ok
                               else "в заключении бездоказательный маркер (очевидно/всем известно/...)",
            }[key],
            "quote": "" if ok else _quote(conclusion_text.splitlines()[0] if conclusion_text else lines[0] if lines else ""),
            "confidence": 1.0 if ok else 0.5,
        })
    return {"agent": "logic", "status": status, "score": score, "items": items, "unavailable": False,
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
        if attempt == attempts - 1:
            return {"agent": name, "status": "fail", "score": 0.0, "items": [],
                    "unavailable": True,
                    "meta": {"reason": f"agent {name} unavailable: {error}"}}
    return {"agent": name, "status": "fail", "score": 0.0, "items": [],
            "unavailable": True, "meta": {"reason": f"agent {name} unavailable"}}


# --- облачные агенты (GigaChat / OpenAI-совместимые) ---------------------------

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

SYSTEM_PROMPTS = {
    "rd": (
        "Ты — нормоконтролёр студенческих работ по РД ФГБОУ ВО «КнАГУ» 013-2016 "
        "«Текстовые студенческие работы. Правила оформления».\n"
        "Проверь текст отчёта по пунктам (код — вес, тяжесть):\n"
        "- RD-08 — 0.40, critical: наличие обязательных структурных элементов "
        "(Введение, Заключение, Список использованных источников).\n"
        "- RD-16 — 0.15, major: заголовки без точки в конце.\n"
        "- RD-20 — 0.15, major: нумерация разделов арабскими цифрами.\n"
        "- RD-27 — 0.15, major: после формулы есть расшифровка символов со слова «где».\n"
        "- RD-30 — 0.15, major: пробел между числом и единицей измерения (100 кВт, 40 °С).\n"
        "Верни ТОЛЬКО JSON без пояснений и markdown:\n"
        '{"status":"pass|fail","score":0.0,"items":[{"code":"RD-08","status":"ok|defect",'
        '"severity":"critical|major|minor","message":"кратко","quote":"цитата до 200 символов",'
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


def normalize_cloud_verdict(agent: str, raw: str) -> dict:
    """Привести JSON модели к внутреннему формату вердикта агента."""
    data = providers.parse_json_object(raw)
    items_in = data.get("items")
    if not isinstance(items_in, list):
        items_in = []

    items = []
    for it in items_in:
        if not isinstance(it, dict):
            continue
        code = str(it.get("code") or "").strip().upper()
        known = CODE_META.get(code)
        st = str(it.get("status") or "").strip().lower()
        ok = st in ("ok", "pass", "compliant", "yes", "true")
        severity = str(it.get("severity") or (known[2] if known else "major")).strip().lower()
        if severity not in ("critical", "major", "minor", "info"):
            severity = "major"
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

    known_items = [it for it in items if it["code"] in CODE_META]
    total_w = sum(CODE_META[it["code"]][1] for it in known_items)
    ok_w = sum(CODE_META[it["code"]][1] for it in known_items if it["status"] == "ok")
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


def _cloud_agent(name: str, text: str, cloud_cfg: dict) -> dict:
    if not cloud_cfg.get("api_key"):
        raise RuntimeError("не указан ключ API (введите ключ в настройках или задайте CLOUD_AI_API_KEY)")
    messages = [
        {"role": "system", "content": SYSTEM_PROMPTS[name]},
        {"role": "user", "content": f"Текст отчёта:\n\n{text}"},
    ]
    raw = providers.chat(messages, cloud_cfg)
    verdict = normalize_cloud_verdict(name, raw)
    verdict["meta"] = {
        "mode": "cloud_ai",
        "provider": cloud_cfg.get("provider"),
        "model": cloud_cfg.get("model"),
    }
    return verdict


def _orchestrate_cloud(report_text: str, config: dict, report_path: str,
                       on_stage=None, api_key: str | None = None) -> dict:
    truncated = truncate(report_text, int(config.get("max_tokens_budget", 8000)))
    cloud_cfg = cloud_config(config, api_key)

    errors: list[str] = []

    def call(name: str, pct_from: int, pct_to: int) -> dict:
        if on_stage:
            on_stage(("Агент нормоконтроля (РД)" if name == "rd" else "Агент логики"), pct_from)
        try:
            verdict = _cloud_agent(name, truncated, cloud_cfg)
        except Exception as exc:  # noqa: BLE001 — модель/сеть/ключ: оффлайн-фолбэк
            errors.append(f"{name}: {exc}")
            verdict = (agent_rd if name == "rd" else agent_logic)(truncated, config)
            verdict.setdefault("meta", {})["fallback"] = True
        if on_stage:
            on_stage(("РД проверен" if name == "rd" else "Логика проверена"), pct_to)
        return verdict

    rd = call("rd", 10, 40)
    logic = call("logic", 45, 70)

    if on_stage:
        on_stage("Агрегация вердиктов (D4)", 80)

    verdict = aggregate_verdict(
        rd["status"], float(rd["score"]), logic["status"], float(logic["score"]),
        weights=config["weights"], threshold=config["threshold"],
    )

    findings = [it for ag in (rd, logic) for it in ag.get("items", []) if it["status"] == "defect"]
    for name in ("rd", "logic"):
        if any(e.startswith(f"{name}:") for e in errors):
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

    return {
        "status": verdict["status"],
        "scores": {"rd": float(rd["score"]), "logic": float(logic["score"]),
                   "total": verdict["total"]},
        "findings": findings,
        "partial": bool(rd.get("unavailable") or logic.get("unavailable")),
        "meta": {
            "version": "v1.0",
            "mode": "cloud_ai",
            "provider": cloud_cfg.get("provider"),
            "model": cloud_cfg.get("model"),
            "threshold_used": config["threshold"],
            "weights_used": {"rd": config["weights"]["rd"], "logic": config["weights"]["logic"]},
            "report": report_path,
            "cloud_errors": errors,
        },
    }


def orchestrate(report_text: str, config: dict, report_path: str = "",
                on_stage=None, api_key: str | None = None) -> dict:
    """Полный конвейер: усечение -> два агента -> агрегация D4 -> вердикт по схеме.

    provider=dry-run: детерминированные оффлайн-агенты (ключи не нужны).
    provider=cloud_ai/gigachat/openai: агенты вызывают модель; при сбое модели —
    оффлайн-фолбэк с замечанием CLOUD_FALLBACK (результат не теряется).
    """
    provider = str(config.get("provider") or "dry-run").strip().lower()
    if provider in CLOUD_PROVIDERS:
        return _orchestrate_cloud(report_text, config, report_path, on_stage, api_key)

    truncated = truncate(report_text, int(config.get("max_tokens_budget", 8000)))

    if on_stage:
        on_stage("Агент нормоконтроля (РД)", 10)
    rd = run_agent(agent_rd, "rd", truncated, config)
    if on_stage:
        on_stage("Агент логики", 45)
    logic = run_agent(agent_logic, "logic", truncated, config)
    if on_stage:
        on_stage("Агрегация вердиктов (D4)", 80)

    verdict = aggregate_verdict(
        rd["status"], float(rd["score"]), logic["status"], float(logic["score"]),
        weights=config["weights"], threshold=config["threshold"],
    )

    findings = [it for ag in (rd, logic) for it in ag.get("items", []) if it["status"] == "defect"]
    for ag in (rd, logic):
        if ag.get("unavailable"):
            findings.append({"agent": ag["agent"], "severity": "info",
                             "code": "AGENT_UNAVAILABLE", "message": ag["meta"]["reason"],
                             "quote": "", "confidence": 0.0})

    if on_stage:
        on_stage("Формирование вердикта", 90)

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
