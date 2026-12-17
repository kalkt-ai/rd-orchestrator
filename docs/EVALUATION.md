# Оценка качества (Этап 6, 17.12) — сгенерировано `scripts/gen_corpus.py --all`

Методика (DECISIONS D8): 20 синтетических отчётов с засеянными кодами дефектов
(`docs/corpus_manifest.json` — ground truth известен генератору, **не** агенту).
Агент v1.0 детерминирован и возвращает коды text-scope пунктов
(`skills/checklist_rd.md` v1.1, `skills/criteria_logic.md` v1.0).
detectable = множество кодов, которые агент умеет выдавать; RD-18/LOG-05 сеялись
как слепые зоны и не входят в recall (документируются, не штрафуются).

## 1. Сводка по корпусу

| Файл | Статус | rd | logic | total | TP | FN | FP |
|---|---|---|---|---|---|---|---|
| corpus/report_01.txt | pass | 1.0 | 1.0 | 1.0 | 0 | 0 | 0 |
| corpus/report_02.txt | pass | 1.0 | 1.0 | 1.0 | 0 | 0 | 0 |
| corpus/report_03.txt | pass | 0.85 | 1.0 | 0.925 | 0 | 1 | 1 |
| corpus/report_04.txt | pass | 0.7 | 1.0 | 0.85 | 0 | 1 | 2 |
| corpus/report_05.txt | pass | 0.85 | 1.0 | 0.925 | 1 | 0 | 0 |
| corpus/report_06.txt | pass | 0.85 | 0.75 | 0.8 | 1 | 0 | 1 |
| corpus/report_07.txt | pass | 0.85 | 1.0 | 0.925 | 1 | 0 | 0 |
| corpus/report_08.txt | pass | 0.85 | 1.0 | 0.925 | 1 | 0 | 0 |
| corpus/report_09.txt | pass | 1.0 | 1.0 | 1.0 | 0 | 0 | 0 |
| corpus/report_10.txt | pass | 0.85 | 1.0 | 0.925 | 0 | 1 | 1 |
| corpus/report_11.txt | fail | 0.85 | 0.5 | 0.675 | 1 | 0 | 2 |
| corpus/report_12.txt | pass | 0.85 | 0.75 | 0.8 | 1 | 0 | 1 |
| corpus/report_13.txt | pass | 0.85 | 0.75 | 0.8 | 1 | 0 | 1 |
| corpus/report_14.txt | fail | 0.85 | 0.5 | 0.675 | 1 | 1 | 2 |
| corpus/report_15.txt | pass | 0.7 | 1.0 | 0.85 | 1 | 1 | 1 |
| corpus/report_16.txt | pass | 0.85 | 1.0 | 0.925 | 0 | 0 | 1 |
| corpus/report_17.txt | pass | 0.85 | 0.75 | 0.8 | 1 | 1 | 1 |
| corpus/report_18.txt | pass_with_remarks | 0.55 | 0.75 | 0.65 | 3 | 0 | 1 |
| corpus/report_19.txt | fail | 0.85 | 0.5 | 0.675 | 1 | 1 | 2 |
| corpus/report_20.txt | pass | 1.0 | 1.0 | 1.0 | 0 | 0 | 0 |

## 2. Метрики (покрытие засеянных detectable-кодов)

- TP=14, FN=7, FP=17
- precision=0.452, recall=0.667, F1=0.538
- Критичные (RD-08 → rd fail; LOG-09 → логика fail): "
  RD-08 2/5, LOG-09 3/3 (должно быть N/N)
- Слепые зоны v1.0 (засеяны, не detectable): RD-18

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
