# rd-orchestrator: мультиагентная проверка студенческих работ

Проверка отчёта по **нормативу оформления (РД КнАГУ 013-2016)** и по **логике**
двумя специализированными агентами под управлением оркестратора. Оркестратор
сводит два вердикта в один результат (`pass` / `pass_with_remarks` / `fail`) по
правилу D4 и формирует отчёт (PDF/JSON).

Статус: **v1.0 готова** (17.12): ядро + фикстуры + калибровка + веб-интерфейс
с загрузкой PDF/DOCX/TXT, реальным провайдером (GigaChat/Cloud AI), очередью
задач, прогрессом и выгрузкой отчёта. Тесты: **61 passed** без ключей и сети.

## Как это работает

```
файл (PDF/DOCX/TXT) ──► extract_text ──► текст + структура заголовков
                                             │
                                             ▼
                                 оркестратор (scripts/orchestrate.py)
                     ┌───────────────────────┴───────────────────────┐
                     ▼                                               ▼
            агент РД (checklist_rd.md v1.1)               агент логики (criteria_logic.md)
            RD-08/16/20/27/30                              LOG-01/04/08/09
                     └───────────────────────┬───────────────────────┘
                                             ▼
                            агрегация D4 (scripts/aggregate.py)
                                             ▼
                    вердикт + баллы + замечания ──► PDF / JSON / HTML
```

- **dry-run** (по умолчанию): агенты — детерминированные оффлайн-проверки,
  ключи не нужны, тесты зелёные на чистой копии.
- **cloud_ai / gigachat / openai**: агенты вызывают модель (GigaChat или
  OpenAI-совместимый API). При сбое модели — оффлайн-фолбэк с замечанием
  `CLOUD_FALLBACK`: результат не теряется.

## Веб-интерфейс (основной сценарий)

```bash
python -m pip install -r requirements.txt
python scripts/gui.py                 # http://127.0.0.1:8080
```

1. Перетащите файл работы (PDF, DOCX или TXT) либо выберите пример
   `good` / `mid` / `bad`, либо вставьте текст вручную.
2. При необходимости выберите провайдера (`dry-run` / GigaChat / OpenAI),
   модель и вставьте ключ API. Ключ уходит только локальному серверу, в память
   задачи, на диск не пишется; можно не вводить — тогда используется
   `CLOUD_AI_API_KEY` из `.env` или dry-run.
3. Нажмите **«Проверить»**: прогресс по этапам (извлечение → РД → логика →
   агрегация → отчёт), затем вердикт, баллы `rd/logic/total` и таблица замечаний
   с кодами, тяжестью и цитатами.
4. Скачайте **PDF**, **JSON** или **HTML для печати**.

Интерфейс адаптивный (телефон/планшет/десктоп), поддерживает светлую и тёмную
тему. Очередь задач последовательная, лимита проверок нет.

## CLI (для куратора и автоматизации)

```bash
python scripts/run.py --report fixtures/report_good.txt            # → pass 1.0/1.0
python scripts/run.py --report fixtures/report_mid.txt             # → pass_with_remarks
python scripts/run.py --report fixtures/report_bad.txt             # → fail
python scripts/run.py --report work.docx --provider gigachat --api-key <ключ> --pdf out.pdf
python scripts/run.py --help
```

## Тестирование (одна команда, чистая checkout-копия)

```bash
bash scripts/test.sh        # или: python -m pytest tests/ -q   → 61 passed
```

Покрытие: правило D4 (все комбинации, граница 0.7, веса), оркестратор
(усечение/таймаут/ретрай/partial), golden на good/mid/bad, экстрактор
PDF/DOCX/TXT, нормализация ответа модели, оффлайн-фолбэк, PDF/JSON-отчёты,
очередь задач, HTTP API (health/config/check/report).

## Норматив и чек-лист

- **РД** = норматив оформления: **РД ФГБОУ ВО «КнАГУ» 013-2016 «Текстовые
  студенческие работы. Правила оформления»** (3-е изд., приказ № 82-О от
  04.03.2016, Изм. № 4 от 02.07.2020, 55 с.).
- Чек-лист: `skills/checklist_rd.md` v1.1 (коды RD-01…RD-59, веса 1.00,
  scope text/layout), критерии логики: `skills/criteria_logic.md`.
- Полный текст норматива (справочно): `docs/source_rd_extract.txt`.
- Layout-пункты (поля/шрифт/интервалы/рамки) для текстового входа
  `not_applicable` — нужен парсер разметки (следующий этап).

## Структура

```
roles/        роли агентов: orchestrator, rd_agent, logic_agent
skills/       checklist_rd.md (норматив), criteria_logic.md
scripts/      run.py (CLI) · gui.py (веб) · orchestrate.py · aggregate.py
              extract_text.py (PDF/DOCX/TXT) · providers.py (GigaChat/OpenAI)
              jobs.py (очередь) · report_pdf.py (PDF/HTML) · gen_corpus.py
tests/        pytest: D4, оркестратор, golden, фичи, HTTP API
fixtures/     синтетические отчёты + golden (good/mid/bad, корпус 20)
docs/         DECISIONS.md, schema.json, EVALUATION.md, presentation.md
config.yaml   провайдер, порог, веса, таймауты, бюджет токенов
.env.example  шаблон окружения без секретов
```

## Подключение GigaChat (Cloud AI)

1. В личном кабинете GigaChat API (developers.sber.ru) создайте проект и нажмите
   **«Получить ключ авторизации»** — это строка **Base64** (внутри
   `client_id:client_secret`). Именно её нужно вставлять в поле «Ключ API».
   Можно вставить и саму пару `client_id:client_secret` — сервер закодирует её сам.
2. В веб-интерфейсе выберите провайдера **GigaChat**, при желании модель
   (`GigaChat`, `GigaChat-Pro`, `GigaChat-Max`), вставьте ключ и нажмите
   **«Проверить ключ»** — появится «✓ ключ принят, токен получен (scope …)»
   либо понятная причина ошибки. Затем «Проверить работу».
3. Либо задайте ключ в `.env` (см. `.env.example`):
   ```
   CLOUD_AI_API_KEY=<ключ авторизации>
   CLOUD_AI_MODEL=GigaChat
   GIGACHAT_SCOPE=GIGACHAT_API_PERS   # для юрлиц: GIGACHAT_API_CORP / GIGACHAT_API_B2B
   ```
4. Проверка из CLI: `python scripts/run.py --report fixtures/report_good.txt --provider gigachat --api-key <ключ>`.

Как это устроено: OAuth — `POST https://ngw.devices.sberbank.ru:9443/api/v2/oauth` (scope подбирается автоматически:
PERS → CORP → B2B), чат — `POST https://api.giga.chat/v1/chat/completions`
(новый адрес GigaChat; старый `gigachat.devices.sberbank.ru` остаётся запасным).
Токен кэшируется по ключу, при 401 обновляется один раз. Если модель/ключ/сеть
недоступны, агент откатывается на оффлайн-эвристики (`CLOUD_FALLBACK`), а в
интерфейсе показывается точная причина (HTTP-код и сообщение API).

## Безопасность

- Реальные данные студентов не публикуются: фикстуры и корпус синтетические.
- Ключи API не хранятся в репозитории (`.env` в `.gitignore`); в GUI ключ живёт
  только в памяти задачи.
- Сервер по умолчанию слушает `127.0.0.1` (локально).

## Ограничения v1.0

1. Агенты — эвристики text-scope; RD-18 и LOG-05 не детектятся (слепые зоны,
   задокументированы в `docs/EVALUATION.md`).
2. Layout-пункты не проверяются (нет разметки страницы); PDF-сканы без
   текстового слоя требуют OCR.
3. Метрики калибровки — покрытие засеянных дефектов синтетического корпуса
   (precision 0.452, recall 0.667, F1 0.538), не оценка преподавателя.
4. Очередь задач — в памяти одного локального процесса.

## Развитие

- Layout-парсер (поля/шрифт/интервалы/рамки) и проверка по разметке.
- Маскирование персональных данных перед отправкой в модель.
- Агент «Книга» (третий источник), мета-оценка, пакетный режим.
- CI (GitHub Actions), A/B промптов, калибровка на реальной разметке.
