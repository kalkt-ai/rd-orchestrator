# rd-orchestrator: мультиагентная проверка студенческих работ

Проверка отчёта по **нормативу оформления (РД КнАГУ 013-2016)** и по **логике**
двумя специализированными агентами под управлением оркестратора. Оркестратор
сводит два вердикта в один результат (`pass` / `pass_with_remarks` / `fail`) по
правилу D4 и формирует отчёт (PDF/JSON/HTML) с якорями в тексте и ссылками на
правила РД.

Статус: **v1.1 готова** (18.12): ядро + фикстуры + калибровка + веб-интерфейс
с загрузкой PDF/DOCX/TXT, провайдерами (Cloud.ru Foundation Models / GigaChat /
OpenAI), очередью задач, анимированным конвейером агентов, отчётом «якорь +
правило РД», кэшем ответов модели, перепроверкой замечаний и презентацией
(PPTX/PDF). Тесты: **98 passed**
без ключей и сети.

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
- **cloudru / cloud_ai / gigachat / openai**: агенты вызывают модель
  (Cloud.ru Foundation Models, GigaChat или OpenAI-совместимый API). При сбое
  модели — оффлайн-фолбэк с замечанием `CLOUD_FALLBACK`: результат не теряется.
- **Якоря и правила РД** (`scripts/rd_rules.py`): каждое замечание РД получает
  пункт РД из чек-листа (`rule`), место в тексте (`anchor`: строка, колонка,
  смещения, раздел, цитата; `missing` для отсутствующих элементов; `not_found`
  для выдуманной цитаты), «как исправить» (`recommendation`) и `verified`.
- **Кэш ответов модели** (`scripts/cache.py`): in-memory TTL/LRU; одинаковый
  текст + модель + ключ повторно не отправляются в сеть.
- **Перепроверка** (`recheck`): второй проход модели подтверждает/отклоняет
  замечания и пересчитывает балл; в dry-run — детерминированная проверка
  цитат-якорей.

## Веб-интерфейс (основной сценарий)

```bash
python -m pip install -r requirements.txt
python scripts/gui.py                 # http://127.0.0.1:8080
```

1. Перетащите файл работы (PDF, DOCX или TXT) либо выберите пример
   `good` / `mid` / `bad`, либо вставьте текст вручную.
2. При необходимости выберите провайдера (`dry-run` / Cloud.ru / GigaChat /
   OpenAI), модель и вставьте ключ API. Ключ уходит только локальному серверу, в память
   задачи, на диск не пишется; можно не вводить — тогда используется
   `CLOUD_AI_API_KEY` из `.env` или dry-run.
3. Нажмите **«Проверить работу»**: конвейер агентов анимируется в реальном
   времени (оркестратор → агент РД и агент логики → агрегация D4 → отчёт):
   у каждого узла статус (ожидает / работает / готово / кэш / фолбэк / ошибка),
   балл, число замечаний, длительность; внизу — журнал событий агентов.
   Затем вердикт, баллы `rd/logic/total` и карточки замечаний: код и тяжесть,
   **пункт и требование РД**, **где в работе** (строка, раздел, цитата, бейдж
   «цитата подтверждена»), **как исправить**.
4. Опции проверки: галочка **«Перепроверка замечаний моделью»** (второй проход
   confirm/reject, пересчёт балла) и **«Кэшировать ответы модели»** (счётчик и
   кнопка «Очистить кэш»).
5. Скачайте **PDF**, **JSON** или **HTML для печати** — во всех форматах есть
   правило РД, якорь, требование и рекомендация.

Интерфейс адаптивный (телефон/планшет/десктоп), поддерживает светлую и тёмную
тему. Очередь задач последовательная, лимита проверок нет.

## CLI (для куратора и автоматизации)

```bash
python scripts/run.py --report fixtures/report_good.txt            # → pass 1.0/1.0
python scripts/run.py --report fixtures/report_mid.txt             # → pass_with_remarks
python scripts/run.py --report fixtures/report_bad.txt             # → fail
python scripts/run.py --report work.docx --provider cloudru --api-key <ключ> --pdf out.pdf
python scripts/run.py --report work.txt --provider cloudru --api-key <ключ> --recheck   # перепроверка моделью
python scripts/run.py --report work.txt --provider cloudru --api-key <ключ> --no-cache  # без кэша
python scripts/run.py --help
```

## Тестирование (одна команда, чистая checkout-копия)

```bash
bash scripts/test.sh        # или: python -m pytest tests/ -q   → 98 passed
```

Покрытие: правило D4 (все комбинации, граница 0.7, веса), оркестратор
(усечение/таймаут/ретрай/partial), golden на good/mid/bad, экстрактор
PDF/DOCX/TXT, нормализация ответа модели, оффлайн-фолбэк, PDF/JSON/HTML-отчёты,
очередь задач, HTTP API (health/config/check/report), каталог правил РД и поиск
якорей (строка/колонка/раздел/частичное совпадение), кэш (hit/miss/LRU/TTL,
ключ по модели и sha256 ключа), перепроверка (модель confirm/reject и
детерминированная по якорям), события конвейера и разметка GUI.

## Норматив и чек-лист

- **РД** = норматив оформления: **РД ФГБОУ ВО «КнАГУ» 013-2016 «Текстовые
  студенческие работы. Правила оформления»** (3-е изд., приказ № 82-О от
  04.03.2016, Изм. № 4 от 02.07.2020, 55 с.).
- Чек-лист: `skills/checklist_rd.md` v1.1 (коды RD-01…RD-59, веса 1.00,
  scope text/layout), критерии логики: `skills/criteria_logic.md`.
- Полный текст норматива (справочно): `docs/source_rd_extract.txt`.
- Layout-пункты (поля/шрифт/интервалы/рамки) для текстового входа
  `not_applicable` — нужен парсер разметки (следующий этап).

## Документация

- [`docs/DECISIONS.md`](docs/DECISIONS.md) — принятые решения D1–D15 и их обоснование.
- [`docs/schema.json`](docs/schema.json) — JSON-схема результата (замечания, правила, якоря, мета).
- [`docs/EVALUATION.md`](docs/EVALUATION.md) — оценка качества на синтетическом корпусе (20 отчётов).
- [`docs/presentation.pptx`](docs/presentation.pptx) · [`docs/presentation.pdf`](docs/presentation.pdf) —
  презентация к защите: 13 слайдов, 16:9 (генератор — `scripts/gen_presentation.py`);
  текст слайдов и речь — [`docs/presentation.md`](docs/presentation.md).
- [`roles/`](roles/) — роли агентов (оркестратор, РД, логика); [`skills/`](skills/) — чек-лист РД и критерии логики.

## Структура

```
roles/        роли агентов: orchestrator, rd_agent, logic_agent
skills/       checklist_rd.md (норматив), criteria_logic.md
scripts/      run.py (CLI) · gui.py (веб) · web_ui.html (SPA) · orchestrate.py
              aggregate.py · rd_rules.py (правила РД и якоря в тексте)
              cache.py (кэш ответов модели) · extract_text.py (PDF/DOCX/TXT)
              providers.py (Cloud.ru/GigaChat/OpenAI) · jobs.py (очередь + события)
              report_pdf.py (PDF/HTML/JSON с якорями) · gen_corpus.py
              gen_presentation.py (PPTX/PDF-презентация)
tests/        pytest: D4, оркестратор, golden, фичи, якоря/кэш/перепроверка, HTTP API
fixtures/     синтетические отчёты + golden (good/mid/bad, корпус 20)
docs/         DECISIONS.md, schema.json, EVALUATION.md, presentation.{pptx,pdf,md}
config.yaml   провайдер, порог, веса, таймауты, бюджет токенов
LICENSE       лицензия MIT
.env.example  шаблон окружения без секретов
```

## Подключение моделей: Cloud.ru Foundation Models · GigaChat · OpenAI

В форме настроек три облачных провайдера + оффлайн `dry-run`. Ключ вставляется
в поле «Ключ API», нажимается **«Проверить ключ»**, затем «Проверить работу».
Ключ уходит только локальному серверу и на диск не пишется.

### Cloud.ru Foundation Models (рекомендуется; модели GigaChat и др.)

- Ключ: **API-ключ Cloud.ru** (Key Secret вида `base64.hex`) из личного кабинета
  cloud.ru → AI Factory → Foundation Models → API-ключи (тип «Сервисный»).
- В форме выберите **Cloud.ru (Foundation Models)**. Если оставить выбранным
  GigaChat, система сама распознает ключ формата `base64.hex` и переключится на
  Cloud.ru.
- API: `https://foundation-models.api.cloud.ru/v1/chat/completions`
  (OpenAI-совместимый, заголовок `Authorization: Bearer <ключ>`).
- Модели по умолчанию: `GigaChat/GigaChat-4-708B-A41` (бесплатная Preview),
  также доступны `GigaChat/GigaChat-4-37B-A3`, `GigaChat/GigaChat-3-Pro`,
  `ai-sage/GigaChat3.5-432B-A28B`, `deepseek-ai/DeepSeek-V4.1-Flash-1214`,
  `openai/gpt-oss-120b`, `qwen/qwen3.8-flash` и др. — полный список в выпадающем
  списке моделей или `GET /v1/models`.
- В `.env`: `CLOUD_AI_PROVIDER=cloudru`, `CLOUD_AI_API_KEY=<ключ>`,
  `CLOUD_AI_MODEL=GigaChat/GigaChat-4-708B-A41` (см. `.env.example`).
- CLI: `python scripts/run.py --report work.pdf --provider cloudru --api-key <ключ> --pdf out.pdf`.

### GigaChat API (OAuth, developers.sber.ru)

- Ключ: **«Ключ авторизации»** (строка Base64 от `client_id:client_secret`) из
  проекта GigaChat API; можно вставить и пару `client_id:client_secret` или
  `client_id secret`.
- OAuth: `POST https://ngw.devices.sberbank.ru:9443/api/v2/oauth`
  (scope подбирается автоматически: PERS → CORP → B2B; можно задать
  `GIGACHAT_SCOPE`), чат: `https://api.giga.chat/v1/chat/completions`
  (старый `gigachat.devices.sberbank.ru` — запасной до 24.12.2026).
- Модели: `GigaChat`, `GigaChat-Pro`, `GigaChat-Max`.

### OpenAI-совместимый API

- Провайдер **OpenAI-совместимый API**: ключ в форме, `base_url` — в
  `config.yaml` (`cloud_ai.base_url`), модели `gpt-4o`, `gpt-4o-mini` и т.п.

### Если модель недоступна

Агент откатывается на оффлайн-эвристики: проверка не падает, в результате
появляется замечание `CLOUD_FALLBACK`, а в интерфейсе и `meta.cloud_errors` —
точная причина (HTTP-код, сообщение API, подсказка). Токены GigaChat
кэшируются по ключу и обновляются при 401.

## Безопасность

- Реальные данные студентов не публикуются: фикстуры и корпус синтетические.
- Ключи API не хранятся в репозитории (`.env` в `.gitignore`); в GUI ключ живёт
  только в памяти задачи.
- Сервер по умолчанию слушает `127.0.0.1` (локально).

## Ограничения v1.1

1. Агенты — эвристики text-scope (dry-run); облачные агенты проверяют 5 пунктов
   РД (RD-08/16/20/27/30) и 4 критерия логики по промпту; RD-18 и LOG-05 не
   детектятся (слепые зоны, задокументированы в `docs/EVALUATION.md`).
2. Layout-пункты не проверяются (нет разметки страницы); PDF-сканы без
   текстового слоя требуют OCR.
3. Метрики калибровки — покрытие засеянных дефектов синтетического корпуса
   (precision 0.528, recall 0.905, F1 0.667, TP=19/FN=2/FP=17; `docs/EVALUATION.md`),
   не оценка преподавателя.
4. Очередь задач и кэш ответов модели — в памяти одного локального процесса
   (живут до перезапуска `gui.py`, на диск не пишутся).

## Развитие

- Layout-парсер (поля/шрифт/интервалы/рамки) и проверка по разметке.
- Маскирование персональных данных перед отправкой в модель.
- Агент «Книга» (третий источник), мета-оценка, пакетный режим; юнит-тесты
  для строки «Пункт РД» в отчётах и полный text-scope набор в облачном промпте.
- CI (GitHub Actions), A/B промптов, калибровка на реальной разметке.
- Расширение облачного промпта РД на все text-scope пункты чек-листа (сейчас 5
  ключевых), перенос кэша/очереди в SQLite при многопользовательском режиме.

## Лицензия

MIT — см. [`LICENSE`](LICENSE). Проект учебный; текст норматива РД КнАГУ
приведён справочно в `docs/source_rd_extract.txt`.
