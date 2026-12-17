#!/usr/bin/env python3
"""Генератор калибровочного корпуса (Этап 6, v1.0).

20 синтетических отчётов (fixtures/corpus/report_XX.txt) с ЗАСЕЯННЫМИ дефектами:
список кодов известен генератору (ground truth), а не агенту — поэтому покрытие
измеримо независимо от эвристик агента: TP = засеянный и обнаруженный код,
FN = засеянный, но не обнаруженный (detectable-код), FP = обнаруженный код,
которого не сеяли. detectable = множество кодов, которые агент v1.0 вообще
умеет выдавать (эвристики text-scope); RD-18 (аббревиатура в заголовке) и
LOG-05 (расхождение чисел) сеялись как слепые зоны — они не detectable и НЕ
входят ни в числитель, ни в знаменатель recall (документируются в EVALUATION.md).

deterministic (никакого random): повторный запуск даёт побайтово те же файлы.
Запуск: python scripts/gen_corpus.py --all
  - corpus + manifest + manual_labels.csv
  - golden-корпус (реальный прогон scripts/run.py на каждом файле)
  - docs/EVALUATION.md (метрики: таблица, precision/recall/F1, blind spots)
Одина команда — воспроизводимость (то, что куратор запустит на чистой копии).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "fixtures" / "corpus"
MANIFEST = ROOT / "docs" / "corpus_manifest.json"
CSV = ROOT / "docs" / "manual_labels.csv"
GOLDEN = CORPUS / "golden_corpus.json"
EVALUATION = ROOT / "docs" / "EVALUATION.md"

DETECTABLE = {"RD-08", "RD-16", "RD-20", "RD-27", "RD-30",
              "LOG-01", "LOG-04", "LOG-08", "LOG-09"}
BLIND = {"RD-18", "LOG-05"}  # сеялись, но агент v1.0 их не выдаёт (документируется)

HEADER = ("ОТЧЁТ\nпо лабораторной работе № N «Тема работы»\n"
          "Студент группы 9МС1б (синтетический пример, данные вымышлены) И.О. Примерный\n"
          "Преподаватель И.О. Проверяющий\n")

BIB = ("Список использованных источников\n"
       "1 Пескова, С. А. Сети и телекоммуникации : учеб. пособие для вузов /\n"
       "С. А. Пескова, А. В. Кузин, А. Н. Волков. – Москва : Академия, 2009. – 350 с.\n")
BIB_PLAIN = ("Список использованных источников\n"
             "Пескова, С. А. Сети и телекоммуникации : учеб. пособие для вузов /\n"
             "С. А. Пескова, А. В. Кузин, А. Н. Волков. Москва : Академия, 2009.\n")


def build_report(title: str, flags: dict, sections: list[tuple[str, list[str]]]) -> str:
    parts = [HEADER, f"Введение\n{flags['intro']}\n"] if flags.get("vvedenie") else [HEADER]
    for heading, lines in sections:
        parts.append(f"{heading}\n")
        parts.extend(f"{ln}\n" for ln in lines)
        parts.append("\n")
    if flags.get("spisok"):
        parts.append(BIB if flags.get("numbered_sections") else BIB_PLAIN)
    if flags.get("zaklyuchenie"):
        parts.append("Заключение\n")
        parts.append(flags.get("conclusion_text", "Таким образом, цель работы достигнута.\n"))
    if flags.get("appendix"):
        parts.append("ПРИЛОЖЕНИЕ А\n(справочное)\nБазовый пример оформления\n")
    return "".join(parts)


def numbered(n: str) -> str:
    return n  # заголовки в стилях профиля ниже уже содержат номер или нет


PROFILES: list[dict] = [
    # 01 — чистый (всё на месте) → pass 1.0/1.0
    {"name": "clean baseline", "seeds": [], "flags": {"vvedenie": True, "spisok": True, "zaklyuchenie": True,
      "numbered_sections": True, "intro": "Цель работы — показать корректно оформленный отчёт.",
      "conclusion_text": "Таким образом, цель работы достигнута.\n"},
     "sections": [("1 Структура отчёта", ["Отчёт содержит введение, заключение и список источников."]),
                  ("1.1 Оформление примера", ["Расчёт выполняется по формуле", "L = a + b,       (1.1)",
                                               "где a - первое слагаемое, ед.;", "b - второе слагаемое, ед."]),
                  ("2 Итог", ["Текст отчёта не содержит сомнительных утверждений."])]},
    # 02 — чистый вариант формулировок → pass
    {"name": "clean variant", "seeds": [], "flags": {"vvedenie": True, "spisok": True, "zaklyuchenie": True,
      "numbered_sections": True, "intro": "Цель работы — разобрать структуру отчёта по нормативу.",
      "conclusion_text": "Выводы следуют из содержания разделов 1 и 2.\n"},
     "sections": [("1 Постановка", ["Работа состоит из двух разделов."]),
                  ("1.1 Детали", ["Формула приведена с расшифровкой.", "L = a + b,       (2.1)",
                                  "где a - первое слагаемое, ед.;", "b - второе слагаемое, ед."]),
                  ("2 Вывод", ["Результат согласуется с целью работы."])]},
    # 03 — RD-08 (нет Введения) critical → rd fail
    {"name": "no vvedenie", "seeds": ["RD-08"], "critical_rd": True,
     "flags": {"vvedenie": False, "spisok": True, "zaklyuchenie": True, "numbered_sections": True,
       "intro": "", "conclusion_text": "Таким образом, цель достигнута.\n"},
     "sections": [("1 Структура", ["Раздел без введения выше."]),
                  ("1.1 Формула", ["L = a + b,       (3.1)", "где a - слагаемое, ед.;", "b - слагаемое, ед."]),
                  ("2 Итог", ["Содержание согласовано."])]},
    # 04 — RD-08 (нет Списка) critical → rd fail
    {"name": "no spisok", "seeds": ["RD-08"], "critical_rd": True,
     "flags": {"vvedenie": True, "spisok": False, "zaklyuchenie": True, "numbered_sections": True,
       "intro": "Цель работы — показать отчёт без списка источников.",
       "conclusion_text": "Таким образом, задачи выполнены.\n"},
     "sections": [("1 Структура", ["Введение есть, заключения есть, списка нет."]),
                  ("2 Итог", ["Текст однороден и без дефектов кроме отмеченных."])]},
    # 05 — RD-16 точка в заголовке → score defect, status pass
    {"name": "dot in heading", "seeds": ["RD-16"],
     "flags": {"vvedenie": True, "spisok": True, "zaklyuchenie": True, "numbered_sections": True,
       "intro": "Цель работы — показать отчёт с точкой в заголовке.",
       "conclusion_text": "Таким образом, цель достигнута.\n"},
     "sections": [("1 Структура отчёта", ["Все обязательные элементы на месте."]),
                  ("1.1 Обязательные элементы.", ["Точка в конце этого заголовка — засеянный дефект."]),
                  ("2 Итог", ["Формула с расшифровкой: L = a + b,       (5.1)",
                              "где a - слагаемое, ед.;", "b - слагаемое, ед."])]},
    # 06 — RD-20 нумерации нет (заголовки словами) → score defect
    {"name": "no numbering", "seeds": ["RD-20"],
     "flags": {"vvedenie": True, "spisok": True, "zaklyuchenie": True, "numbered_sections": False,
       "intro": "Цель работы — показать отчёт без нумерованных разделов.",
       "conclusion_text": "Таким образом, цель достигнута.\n"},
     "sections": [("Структура отчёта", ["Заголовки словами, без номеров."]),
                  ("Оформление", ["Формула: L = a + b,       (6.1)", "где a - слагаемое, ед.;", "b - слагаемое, ед."]),
                  ("Итог", ["Текст без нумерации разделов."])]},
    # 07 — RD-27 нет расшифровки «где» → score defect
    {"name": "no where-decode", "seeds": ["RD-27"],
     "flags": {"vvedenie": True, "spisok": True, "zaklyuchenie": True, "numbered_sections": True,
       "intro": "Цель работы — показать отчёт с формулой без расшифровки.",
       "conclusion_text": "Таким образом, цель достигнута.\n"},
     "sections": [("1 Структура", ["Формула без расшифровки символов."]),
                  ("1.1 Расчёт", ["L = a + b,       (7.1)"]),
                  ("2 Итог", ["Текст без «где»."])]},
    # 08 — RD-30 пробел/единица: 100кВт, 40°С, 50% → score defect
    {"name": "unit no-space", "seeds": ["RD-30"],
     "flags": {"vvedenie": True, "spisok": True, "zaklyuchenie": True, "numbered_sections": True,
       "intro": "Цель работы — показать отчёт со слитным написанием единиц.",
       "conclusion_text": "Таким образом, цель достигнута.\n"},
     "sections": [("1 Структура", ["Мощность установки 100кВт при 40°С, режим 50%."]),
                  ("1.1 Формула", ["L = a + b,       (8.1)", "где a - слагаемое, ед.;", "b - слагаемое, ед."]),
                  ("2 Итог", ["Текст без других дефектов."])]},
    # 09 — RD-18 abbr в заголовке (слепая зона v1.0) → не detectable
    {"name": "heading abbr (blind)", "seeds": ["RD-18"], "blind_spots": ["RD-18"],
     "flags": {"vvedenie": True, "spisok": True, "zaklyuchenie": True, "numbered_sections": True,
       "intro": "Цель работы — показать отчёт с аббревиатурой в заголовке.",
       "conclusion_text": "Таким образом, цель достигнута.\n"},
     "sections": [("1 Структура", ["Все обязательные элементы на месте."]),
                  ("2 Оформление примера (РД)", ["Заголовок содержит аббревиатуру норматива."]),
                  ("2.1 Формула", ["L = a + b,       (9.1)", "где a - слагаемое, ед.;", "b - слагаемое, ед."])]},
    # 10 — LOG-01 нет «цель» (major-прокси)
    {"name": "no goal word", "seeds": ["LOG-01"],
     "flags": {"vvedenie": True, "spisok": True, "zaklyuchenie": True, "numbered_sections": True,
       "intro": "Задача работы — разбор оформления без слова цель.",
       "conclusion_text": "Таким образом, задача выполнена.\n"},
     "sections": [("1 Структура", ["Разбор структуры отчёта."]),
                  ("1.1 Формула", ["L = a + b,       (10.1)", "где a - слагаемое, ед.;", "b - слагаемое, ед."]),
                  ("2 Итог", ["Содержание согласовано."])]},
    # 11 — LOG-09 пустое заключение critical → logic fail
    {"name": "empty conclusion", "seeds": ["LOG-09"], "critical_logic": True,
     "flags": {"vvedenie": True, "spisok": True, "zaklyuchenie": True, "numbered_sections": True,
       "intro": "Цель работы — показать отчёт с пустым заключением.",
       "conclusion_text": "\n"} and {"conclusion_text": "\n"} or {"conclusion_text": "\n"},
     "sections": [("1 Структура", ["Введение, разделы, список источников на месте."]),
                  ("1.1 Формула", ["L = a + b,       (11.1)", "где a - слагаемое, ед.;", "b - слагаемое, ед."])]},
    # 12 — LOG-04 бездоказательный маркер в заключении → major
    {"name": "baseless marker", "seeds": ["LOG-04"],
     "flags": {"vvedenie": True, "spisok": True, "zaklyuchenie": True, "numbered_sections": True,
       "intro": "Цель работы — показать маркер «очевидно» в заключении.",
       "conclusion_text": "Результаты очевидно стабильны, задача выполнена.\n"},
     "sections": [("1 Структура", ["Все элементы на месте."]),
                  ("1.1 Формула", ["L = a + b,       (12.1)", "где a - слагаемое, ед.;", "b - слагаемое, ед."]),
                  ("2 Итог", ["Содержание без противоречий."])]},
    # 13 — LOG-08 нет нумерованных разделов → major
    {"name": "logic: no numbered sections", "seeds": ["LOG-08"],
     "flags": {"vvedenie": True, "spisok": True, "zaklyuchenie": True, "numbered_sections": False,
       "intro": "Цель работы — показать отчёт без нумерации в аргументации.",
       "conclusion_text": "Таким образом, цель достигнута.\n"},
     "sections": [("Структура", ["Разделы словами, без номеров."]),
                  ("Оформление", ["Формула с расшифровкой.", "L = a + b,       (13.1)",
                                  "где a - слагаемое, ед.;", "b - слагаемое, ед."]),
                  ("Итог", ["Текст завершён."])]},
    # 14 — RD-08 + LOG-09 (критичные оба) → fail
    {"name": "both criticals", "seeds": ["RD-08", "LOG-09"], "critical_rd": True, "critical_logic": True,
     "flags": {"vvedenie": False, "spisok": True, "zaklyuchenie": True, "numbered_sections": True,
       "intro": "", "conclusion_text": "\n"},
     "sections": [("1 Структура", ["Введения нет, заключение пустое."]),
                  ("1.1 Формула", ["L = a + b,       (14.1)"])]},
    # 15 — RD-08 (нет Списка) + RD-30 unit → rd fail + lower score
    {"name": "rd critical plus unit", "seeds": ["RD-08", "RD-30"], "critical_rd": True,
     "flags": {"vvedenie": True, "spisok": False, "zaklyuchenie": True, "numbered_sections": True,
       "intro": "Цель работы — показать отчёт без списка и со слитными единицами.",
       "conclusion_text": "Таким образом, цель достигнута.\n"},
     "sections": [("1 Структура", ["Списка источников нет."]), ("1.1 Режим", ["Мощность 100кВт, режим 50%."]),
                  ("2 Итог", ["Текст однороден."])]},
    # 16 — clean с формулой и spaced units → pass
    {"name": "clean with units", "seeds": [],
     "flags": {"vvedenie": True, "spisok": True, "zaklyuchenie": True, "numbered_sections": True,
       "intro": "Цель работы — показать отчёт с корректными единицами (пробелы).",
       "conclusion_text": "Таким образом, цель достигнута.\n"},
     "sections": [("1 Структура", ["Длина 3 м, мощность 100 кВт, температура 40 °С."]),
                  ("1.1 Формула", ["L = a + b,       (16.1)", "где a - слагаемое, ед.;", "b - слагаемое, ед."]),
                  ("2 Итог", ["Всё оформлено корректно."])]},
    # 17 — LOG-01 + LOG-04 (2 major в логике) → score низкий, статус pass
    {"name": "logic: no goal and baseless", "seeds": ["LOG-01", "LOG-04"],
     "flags": {"vvedenie": True, "spisok": True, "zaklyuchenie": True, "numbered_sections": True,
       "intro": "Задача работы без слова цель.",
       "conclusion_text": "Результаты, безусловно, стабильны.\n"},
     "sections": [("1 Структура", ["Разбор структуры."]),
                  ("1.1 Формула", ["L = a + b,       (17.1)", "где a - слагаемое, ед.;", "b - слагаемое, ед."]),
                  ("2 Итог", ["Содержание завершено."])]},
    # 18 — RD-16 + RD-27 + RD-30 (три major у РД) → score 0.55, итог pass_with_remarks при логике 0.75
    {"name": "rd three majors", "seeds": ["RD-16", "RD-27", "RD-30"],
     "flags": {"vvedenie": True, "spisok": True, "zaklyuchenie": True, "numbered_sections": True,
       "intro": "Цель работы — показать три замечания по оформлению.",
       "conclusion_text": "Результаты очевидно стабильны.\n"},
     "sections": [("1 Структура", ["Все обязательные элементы на месте."]),
                  ("1.1 Элементы.", ["Точка в заголовке."]),
                  ("2 Расчёт", ["L = a + b,       (18.1)", "Без расшифровки «где».", "Мощность 100кВт."])]},
    # 19 — RD-08 (нет Введения) + LOG-09 critical оба → fail
    {"name": "both criticals v2", "seeds": ["RD-08", "LOG-09"], "critical_rd": True, "critical_logic": True,
     "flags": {"vvedenie": False, "spisok": True, "zaklyuchenie": True, "numbered_sections": True,
       "intro": "", "conclusion_text": "\n"},
     "sections": [("1 Структура", ["Введения нет."]), ("1.1 Формула", ["L = a + b,       (19.1)"])]},
    # 20 — чистый длинный (усечение на ~35 тыс. символов, где-строка в конце) → pass
    {"name": "clean long (truncation)", "seeds": [],
     "flags": {"vvedenie": True, "spisok": True, "zaklyuchenie": True, "numbered_sections": True,
       "intro": "Цель работы — длинный отчёт без дефектов (проверка усечения).",
       "conclusion_text": "Таким образом, цель достигнута: текст длинный, но целостный.\n",
       "appendix": True},
     "sections": [("1 Структура", ["Заполнитель. " * 60 + " Текст однороден." for _ in range(1)]),
                  ("1.1 Формула", ["L = a + b,       (20.1)", "где a - слагаемое, ед.;", "b - слагаемое, ед."]),
                  ("2 Итог", ["Заполнитель. " * 60 + " Завершение в конце (сохраняется при усечении)."])]},
]

# профиль 11 исправляем: режим «только пустое заключение» без текста после него
PROFILES[10]["flags"]["conclusion_text"] = "\n"


def expected_from_profile(p: dict) -> dict:
    seeds = set(p["seeds"])
    return {
        "seeds": sorted(p["seeds"]),
        "blind_spots": sorted(p.get("blind_spots", [])),
        "critical_rd": p.get("critical_rd", "RD-08" in seeds),
        "critical_logic": p.get("critical_logic", "LOG-09" in seeds),
        "expected_rd_status": "fail" if (p.get("critical_rd") or "RD-08" in seeds) else "pass",
        "expected_logic_status": "fail" if (p.get("critical_logic") or "LOG-09" in seeds) else "pass",
    }


def main(argv: list[str]) -> int:
    all_mode = "--all" in argv
    CORPUS.mkdir(exist_ok=True)

    manifest = {"generator": "scripts/gen_corpus.py v1.0", "count": len(PROFILES), "detectable_codes": sorted(DETECTABLE),
                "blind_spot_codes": sorted(BLIND), "reports": []}
    csv_lines = ["file,seeded_codes,critical_rd,critical_logic,expected_rd_status,expected_logic_status"]

    for i, prof in enumerate(PROFILES, start=1):
        fname = f"report_{i:02d}.txt"
        text = build_report(prof["name"], prof["flags"], prof["sections"])
        (CORPUS / fname).write_text(text, encoding="utf-8")
        exp = expected_from_profile(prof)
        if exp["expected_logic_status"] == "fail" and not any(
                s.startswith("LOG") for s in exp["seeds"]) and "LOG-09" not in exp["seeds"]:
            pass
        manifest["reports"].append({"file": f"corpus/{fname}", "name": prof["name"], **exp})
        csv_lines.append(f'{fname},{" ".join(exp["seeds"]) or ""},{int(exp["critical_rd"])},{int(exp["critical_logic"])},{exp["expected_rd_status"]},{exp["expected_logic_status"]}')

    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    CSV.write_text("\n".join(csv_lines) + "\n", encoding="utf-8")

    if not all_mode:
        print(f"corpus: {len(PROFILES)} reports -> fixtures/corpus, manifest -> docs/corpus_manifest.json, csv -> docs/manual_labels.csv (dry-run: без golden/EVALUATION)")
        return 0

    # golden-корпус: реальный прогон scripts/run.py (детерминированный конвейер)
    entries = []
    for i in range(1, len(PROFILES) + 1):
        fname = f"report_{i:02d}.txt"
        proc = subprocess.run([sys.executable, "scripts/run.py", "--report", f"fixtures/corpus/{fname}",
                               "--config", "config.yaml"], capture_output=True, text=True, cwd=str(ROOT))
        if proc.returncode != 0:
            print(f"FAIL run.py on {fname}: {proc.stderr[-800:]}", file=sys.stderr)
            return 1
        entries.append({"file": f"corpus/{fname}", **json.loads(proc.stdout)})
    GOLDEN.write_text(json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # метрики: сравнить с манифестом (независимый ground truth — засеянные коды)
    metrics = evaluate(entries, manifest)
    EVALUATION.write_text(render_evaluation(manifest, metrics), encoding="utf-8")
    print(json.dumps(metrics, ensure_ascii=False))
    return 0


# --- оценка (независима от генератора: только коды находок vs семена) ----------

def evaluate(entries: list[dict], manifest: dict) -> dict:
    tp = fp = fn = 0
    critical_rd_ok = critical_logic_ok = 0
    critical_rd_total = critical_logic_total = 0
    blind_seen = []
    rows = []
    for ent, prof in zip(entries, manifest["reports"]):
        seeds = set(prof["seeds"])
        detectable_seeds = seeds & DETECTABLE
        flagged = {f["code"] for f in ent.get("findings", []) if f.get("code") != "AGENT_UNAVAILABLE"}
        det_flagged = flagged & DETECTABLE
        tp_i = len(detectable_seeds & det_flagged)
        fn_i = len(detectable_seeds - det_flagged)
        fp_i = len(det_flagged - detectable_seeds)
        tp += tp_i; fn += fn_i; fp += fp_i
        if prof["critical_rd"]:
            critical_rd_total += 1
            critical_rd_ok += int(ent["scores"]["rd"] < 0.5 or ent["status"] == "fail")
            # критичный RD-08 → rd статус fail в golden (проверяем отдельно)
        if prof["critical_logic"]:
            critical_logic_total += 1
            critical_logic_ok += int(ent["status"] == "fail")
        blind_seen.extend(sorted(seeds & BLIND))
        rows.append({"file": prof["file"], "status": ent["status"],
                     "rd": ent["scores"]["rd"], "logic": ent["scores"]["logic"],
                     "total": ent["scores"]["total"], "tp": tp_i, "fn": fn_i, "fp": fp_i})

    recall = tp / (tp + fn) if (tp + fn) else 1.0
    precision = tp / (tp + fp) if (tp + fp) else 1.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return {"rows": rows,
            "tp": tp, "fn": fn, "fp": fp,
            "precision": round(precision, 3), "recall": round(recall, 3), "f1": round(f1, 3),
            "critical_rd_detected": f"{critical_rd_ok}/{critical_rd_total}",
            "critical_logic_detected": f"{critical_logic_ok}/{critical_logic_total}",
            "blind_spots_seeded_not_detectable": sorted(set(blind_seen))}


def render_evaluation(manifest: dict, metrics: dict) -> str:
    rows_md = "\n".join(f"| {r['file']} | {r['status']} | {r['rd']} | {r['logic']} | {r['total']} "
                        f"| {r['tp']} | {r['fn']} | {r['fp']} |" for r in metrics["rows"])
    return f"""# Оценка качества (Этап 6, 17.12) — сгенерировано `scripts/gen_corpus.py --all`

Методика (DECISIONS D8): 20 синтетических отчётов с засеянными кодами дефектов
(`docs/corpus_manifest.json` — ground truth известен генератору, **не** агенту).
Агент v1.0 детерминирован и возвращает коды text-scope пунктов
(`skills/checklist_rd.md` v1.1, `skills/criteria_logic.md` v1.0).
detectable = множество кодов, которые агент умеет выдавать; RD-18/LOG-05 сеялись
как слепые зоны и не входят в recall (документируются, не штрафуются).

## 1. Сводка по корпусу

| Файл | Статус | rd | logic | total | TP | FN | FP |
|---|---|---|---|---|---|---|---|
{rows_md}

## 2. Метрики (покрытие засеянных detectable-кодов)

- TP={metrics['tp']}, FN={metrics['fn']}, FP={metrics['fp']}
- precision={metrics['precision']}, recall={metrics['recall']}, F1={metrics['f1']}
- Критичные (RD-08 → rd fail; LOG-09 → логика fail): "
  RD-08 {metrics['critical_rd_detected']}, LOG-09 {metrics['critical_logic_detected']} (должно быть N/N)
- Слепые зоны v1.0 (засеяны, не detectable): {", ".join(metrics['blind_spots_seeded_not_detectable']) or "нет"}

## 3. Статусы (3 уровня, D4)

pass / pass_with_remarks / fail — распределение: см. колонку «Статус» таблицы.

## 4. Ограничения v1.0 (честно, на защиту)

1. Агенты — эвристики text-scope (пункты чек-листа с колонкой text), не NLU:
   RD-18 (аббревиатура в заголовке) и LOG-05 (расхождение чисел) не детектятся —
   это засеянные слепые зоны, их нет в recall-знаменателе.
2. Layout-пункты (поля/шрифт/интервалы/рамки/нумерация страниц) в v1.0
   `not_applicable` (вход `.txt` без разметки) — парсер PDF/DOCX: вариант B1.
3. Корпус синтетический; метрики = покрытие засеянных дефектов, НЕ точность
   против человеческой разметки реальных работ (D6: реальные данные запрещены).
4. `manual_labels.csv` (docs/) — это labels по семенам генератора (воспроизводимый
   суррогат ручной разметки для CI), не разметка преподавателем.

Повтор: `bash scripts/test.sh` (или `python scripts/gen_corpus.py --all`) —
детерминированно, золотая копия: 20 файлов корпуса и golden-корпус.
"""


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
