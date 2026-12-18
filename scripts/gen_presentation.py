#!/usr/bin/env python3
"""Генератор презентации rd-orchestrator (v1.1).

Создаёт из одного набора текстов:
  docs/presentation.pptx — 16:9, редактируемый PowerPoint (python-pptx);
  docs/presentation.pdf  — та же презентация для просмотра/печати (reportlab).

Запуск:  python scripts/gen_presentation.py
Нужны:   python-pptx, reportlab; шрифты Segoe UI (Windows) или DejaVu Sans.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
OUT_PPTX = DOCS / "presentation.pptx"
OUT_PDF = DOCS / "presentation.pdf"

TOTAL = 13

# ---------------------------------------------------------------------------
# палитра и общие тексты
# ---------------------------------------------------------------------------
INK = "0E1B33"
MUTED = "5A6B87"
ACCENT = "2F6BFF"
ACCENT_SOFT = "E9EFFF"
TEAL = "0EA5A4"
GREEN = "10B981"
AMBER = "F59E0B"
RED = "EF4444"
VIOLET = "7C3AED"
BG = "F5F7FB"
CARD = "FFFFFF"
BORDER = "E2E8F2"
NAVY = "0B1730"
NAVY_2 = "12264A"
SOFT = "F1F5FC"

REPO = "github.com/kalkt-ai/rd-orchestrator"

TITLE = "Мультиагентный оркестратор\nпроверки студенческих отчётов"
SUBTITLE = ("Нормоконтроль по РД КнАГУ 013-2016 и проверка логики изложения.\n"
            "Один сводный вердикт, отчёт с правилами и якорями в тексте.")
KICKER = "УЧЕБНЫЙ ПРОЕКТ  ·  v1.1  ·  ДЕКАБРЬ 2026"
CHIPS = ["Python 3  ·  stdlib HTTP", "Cloud.ru  ·  GigaChat  ·  OpenAI", "PDF  ·  DOCX  ·  TXT"]

S2_LEFT = [
    "40–60 минут на одну работу вручную",
    "нормоконтроль и логика проверяются порознь",
    "замечания без точного места: «где-то в разделе 2»",
    "пункты РД легко пропустить: 5.1, 5.4, 5.6",
]
S2_RIGHT = [
    "два независимых агента: оформление + логика",
    "один вердикт по формальному правилу D4",
    "каждое замечание: пункт РД, строка, раздел, цитата",
    "веб-очередь, прогресс, PDF / JSON / HTML",
]
S2_STATS = [("132", "теста без сети"), ("59", "правил РД"), ("20", "отчётов в корпусе"), ("0", "ключей для dry-run")]
S2_NOTE_L = "Итог: долго, субъективно, замечания без привязки к тексту."
S2_NOTE_R = "Итог: воспроизводимо, быстро, каждое замечание — с адресом в работе."

S3_STEPS = [
    ("1", "Вход", "PDF · DOCX · TXT\nили вставка текста"),
    ("2", "Извлечение", "текст + структура\nзаголовков"),
    ("3", "Оркестратор", "бюджет токенов · маршрутизация\nсобытия конвейера"),
]
S3_AGENTS = [
    ("Агент РД", "оформление · 59 пунктов чек-листа", "RD-08 critical · RD-16/20/27/30 major", ACCENT),
    ("Агент логики", "содержание · 4 критерия", "LOG-01 · LOG-04 · LOG-08 · LOG-09", TEAL),
]
S3_TAIL = [
    ("4", "Агрегация D4", "fail любого → fail\nиначе балл ≥ 0.7 → pass"),
    ("5", "Отчёт", "PDF · JSON · HTML\nправила и якоря"),
]

S4_CARDS = [
    ("Агент РД", "оформление", [
        "59 пунктов чек-листа, веса 1.00",
        "critical: RD-08 — структура работы",
        "major: RD-16/20/27/30 — заголовки, формулы, единицы",
        "fail только при critical, иначе балл",
    ], ACCENT),
    ("Агент логики", "содержание", [
        "LOG-01 — цель работы",
        "LOG-04 — доказательность выводов",
        "LOG-08 — нумерация и структура",
        "LOG-09 — заключение (critical)",
    ], TEAL),
]
S4_FORMULA = [
    ("fail любого агента", "→ fail", RED),
    ("0.5 · РД + 0.5 · логика ≥ 0.7", "→ pass", GREEN),
    ("иначе", "→ pass_with_remarks", AMBER),
]
S4_FIXTURES = [
    ("good", "1.00 / 1.00  →  pass", GREEN),
    ("mid", "0.55 / 0.75 = 0.65  →  pass_with_remarks", AMBER),
    ("bad", "0.30 / 0.50 = 0.40  →  fail", RED),
]

S5_BULLETS = [
    "Точная строка, колонка и смещение в исходном тексте",
    "Ближайший раздел и дословная цитата",
    "missing — элемент отсутствует; not_found — цитаты нет",
    "verified и recheck_verdict видны в отчёте",
    "Единый формат в PDF, HTML и JSON",
]

S6_BULLETS = [
    "Загрузка PDF / DOCX / TXT, примеры good / mid / bad или вставка текста",
    "Очередь задач, прогресс, статусы; лимита проверок нет",
    "Анимированный конвейер: кто работает, у кого ошибка, что из кэша",
    "Журнал событий; история загрузок в SQLite — переживает перезапуск",
    "Свои правила логики: файл .md / .txt (GUI · API · --logic-rules)",
    "Результат: вердикт, баллы, карточки замечаний, PDF / JSON / HTML",
    "Адаптивно: телефон, планшет, десктоп; светлая и тёмная тема",
]

S7_PROVIDERS = [
    ("dry-run", "режим по умолчанию", "Детерминированные эвристики. Без ключей и сети — так идут тесты.", GREEN),
    ("Cloud.ru Foundation Models", "рекомендуется", "GigaChat-4-708B-A41 и другие модели; OpenAI-совместимый API.", ACCENT),
    ("GigaChat API", "OAuth", "Автоподбор scope, модели GigaChat / Pro / Max.", TEAL),
    ("OpenAI-совместимый API", "свой эндпоинт", "Свой base_url и модель: gpt-4o, DeepSeek, Qwen и т.п.", VIOLET),
]

S8_METRICS = [("132", "теста, без ключей и сети", GREEN), ("0", "ключей нужно для dry-run", ACCENT),
              ("20", "отчётов в синтетическом корпусе", TEAL), ("0.667", "F1 на засеянных дефектах", AMBER)]
S8_GOLDEN = "good 1.00 / 1.00 → pass\nmid 0.65 → pass_with_remarks  ·  bad 0.40 → fail"
S8_BULLETS = [
    "bash scripts/test.sh на чистой копии — зелёный без ключей и сети",
    "golden good / mid / bad записаны реальным прогоном, не константы",
    "20 синтетических отчётов с засеянными кодами дефектов",
    "precision 0.528 · recall 0.905 · F1 0.667",
    "critical: RD-08 — 5/5, LOG-09 — 3/3",
    "метрика — покрытие засеянных дефектов, не оценка преподавателя",
]

S9_EXAMPLE = "Пример: report_bad.txt — 21.6 с → повтор 0.5 с (cache_hits = 2) → перепроверка 11.9 с, подтверждено 5/5."
S9_LEFT = [
    "TTL / LRU · 64 записи · 3600 с, в памяти",
    "ключ: провайдер + модель + base_url + sha256(ключа) + версия промпта + сообщения",
    "повторный прогон: 0.5 с, cache_hits = 2",
    "управление: галочка в GUI, --no-cache, /api/cache",
]
S9_RIGHT = [
    "второй проход модели: confirm / reject",
    "отклонённые снимаются, балл и статус пересчитываются",
    "dry-run: детерминированная проверка цитат-якорей",
    "ошибка перепроверки не теряет основной результат",
    "живой прогон Cloud.ru: подтверждено 5/5",
]

S10_CARDS = [
    ("Синтетические данные", "Фикстуры и корпус без реальных ФИО, групп и работ. Реальные отчёты студентов в репозиторий не попадают.", GREEN),
    ("Ключи не в репозитории", ".env и secrets/ — в .gitignore. В GUI ключ живёт только в памяти задачи, в кэше — лишь его sha256.", ACCENT),
    ("Локальный сервер", "Слушает 127.0.0.1 по умолчанию. Текст уходит только выбранному провайдеру модели — и только по вашему действию.", TEAL),
    ("Чистая история", "Проверено по всей git-истории: ключей нет. Старый коммит с ключом переписан и вычищен.", VIOLET),
]

S11_CARDS = [
    ("01", "Эвристики text-scope", "RD-18 и LOG-05 не детектятся — слепые зоны задокументированы.", AMBER),
    ("02", "Layout не проверяется", "Поля, шрифт, интервалы, рамки — not_applicable без парсера разметки.", ACCENT),
    ("03", "Облачный промпт — ключевые пункты", "5 пунктов РД и 4 критерия логики, не все 59.", TEAL),
    ("04", "Состояние в памяти", "Очередь и кэш живут до перезапуска (история загрузок — в SQLite); PDF-сканы без текста требуют OCR.", VIOLET),
]

S12_CARDS = [
    ("01", "Layout-парсер", "Поля, шрифт, интервалы, рамки, нумерация страниц.", ACCENT),
    ("02", "Приватность", "Маскирование персональных данных до отправки в модель.", GREEN),
    ("03", "Третий агент", "Агент «Книга», пакетный режим, CI на GitHub Actions.", TEAL),
    ("04", "Масштаб", "Все text-scope пункты в облаке, SQLite/Redis для кэша и очереди.", VIOLET),
]

S13_COMMANDS = [
    "git clone https://github.com/kalkt-ai/rd-orchestrator",
    "python -m pip install -r requirements.txt",
    "python scripts/gui.py      # http://127.0.0.1:8080",
    "bash scripts/test.sh       # 132 passed",
]


# ===========================================================================
#  PPTX
# ===========================================================================
def build_pptx() -> None:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
    from pptx.util import Inches, Pt

    FONT = "Segoe UI"
    MONO = "Consolas"

    def rgb(h):
        return RGBColor.from_string(h.upper())

    def rect(slide, x, y, w, h, fill, line=None, radius=None):
        shape_type = MSO_SHAPE.ROUNDED_RECTANGLE if radius is not None else MSO_SHAPE.RECTANGLE
        sh = slide.shapes.add_shape(shape_type, Inches(x), Inches(y), Inches(w), Inches(h))
        sh.fill.solid()
        sh.fill.fore_color.rgb = rgb(fill)
        if line:
            sh.line.color.rgb = rgb(line)
            sh.line.width = Pt(1)
        else:
            sh.line.fill.background()
        sh.shadow.inherit = False
        if radius is not None:
            try:
                sh.adjustments[0] = radius
            except Exception:
                pass
        return sh

    def oval(slide, x, y, w, h, fill):
        sh = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(x), Inches(y), Inches(w), Inches(h))
        sh.fill.solid()
        sh.fill.fore_color.rgb = rgb(fill)
        sh.line.fill.background()
        sh.shadow.inherit = False
        return sh

    def text(slide, x, y, w, h, value, size=14, color=INK, bold=False, font=FONT,
             align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP, leading=1.0, after=0, italic=False):
        box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        tf = box.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = 0
        tf.margin_top = tf.margin_bottom = 0
        tf.vertical_anchor = anchor
        for i, line in enumerate(str(value).split("\n")):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.text = line
            p.alignment = align
            p.line_spacing = leading
            p.space_after = Pt(after)
            for run in p.runs:
                run.font.size = Pt(size)
                run.font.bold = bold
                run.font.italic = italic
                run.font.name = font
                run.font.color.rgb = rgb(color)
        return box

    def bullets(slide, x, y, w, h, items, size=12.8, color=INK, gap=5, leading=1.1,
                bullet_color=ACCENT, font=FONT):
        box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        tf = box.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = 0
        tf.margin_top = tf.margin_bottom = 0
        for i, item in enumerate(items):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.line_spacing = leading
            p.space_after = Pt(gap)
            pPr = p._p.get_or_add_pPr()
            pPr.set("marL", str(int(Inches(0.19))))
            pPr.set("indent", str(-int(Inches(0.19))))
            r = p.add_run()
            r.text = "•  "
            r.font.size = Pt(size)
            r.font.name = font
            r.font.color.rgb = rgb(bullet_color)
            r.font.bold = True
            r2 = p.add_run()
            r2.text = item
            r2.font.size = Pt(size)
            r2.font.name = font
            r2.font.color.rgb = rgb(color)
        return box

    def chip(slide, x, y, w, h, value, fill, color, size=9.5, bold=True, border=None):
        sh = rect(slide, x, y, w, h, fill, border, radius=0.5)
        tf = sh.text_frame
        tf.word_wrap = False
        tf.margin_left = tf.margin_right = Inches(0.08)
        tf.margin_top = tf.margin_bottom = 0
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        p = tf.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER
        r = p.add_run()
        r.text = value
        r.font.size = Pt(size)
        r.font.bold = bold
        r.font.name = FONT
        r.font.color.rgb = rgb(color)
        return sh

    def card(slide, x, y, w, h, title=None, lines=None, accent=ACCENT, tag=None,
             title_size=15, body_size=12.8, bullet=True):
        rect(slide, x, y, w, h, CARD, BORDER, radius=0.05)
        rect(slide, x, y + 0.12, 0.055, h - 0.24, accent)
        if title:
            text(slide, x + 0.28, y + 0.22, w - 1.4, 0.34, title, title_size, INK, bold=True)
        if tag:
            tw = max(0.8, 0.115 * len(tag) + 0.24)
            chip(slide, x + w - tw - 0.22, y + 0.23, tw, 0.28, tag, SOFT, MUTED, 8.8)
        if lines:
            if bullet:
                bullets(slide, x + 0.28, y + 0.72, w - 0.55, h - 0.85, lines,
                        size=body_size, gap=4.5, leading=1.08)
            else:
                text(slide, x + 0.28, y + 0.7, w - 0.55, h - 0.8, "\n".join(lines),
                     body_size, MUTED, leading=1.25)

    def header(slide, kicker, title, idx):
        oval(slide, 11.1, -1.75, 3.8, 3.8, "EDF2FD")
        text(slide, 0.7, 0.42, 10.8, 0.3, kicker, 9.5, ACCENT, bold=True)
        text(slide, 0.7, 0.72, 11.9, 0.8, title, 26.5, INK, bold=True, leading=1.02)
        rect(slide, 0.7, 1.55, 1.0, 0.045, ACCENT)
        rect(slide, 0.7, 7.02, 11.93, 0.01, BORDER)
        text(slide, 0.7, 7.12, 8.0, 0.22, "rd-orchestrator  ·  проверка студенческих отчётов", 8.5, MUTED)
        text(slide, 11.2, 7.12, 1.43, 0.22, f"{idx:02d} / {TOTAL}", 8.5, MUTED, align=PP_ALIGN.RIGHT)

    def arrow_right(slide, x, y, w=0.42, h=0.26, color=ACCENT):
        sh = slide.shapes.add_shape(MSO_SHAPE.RIGHT_ARROW, Inches(x), Inches(y), Inches(w), Inches(h))
        sh.fill.solid()
        sh.fill.fore_color.rgb = rgb(color)
        sh.line.fill.background()
        sh.shadow.inherit = False

    def arrow_down(slide, x, y, w=0.24, h=0.28, color=ACCENT):
        sh = slide.shapes.add_shape(MSO_SHAPE.DOWN_ARROW, Inches(x), Inches(y), Inches(w), Inches(h))
        sh.fill.solid()
        sh.fill.fore_color.rgb = rgb(color)
        sh.line.fill.background()
        sh.shadow.inherit = False

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    prs.core_properties.title = "rd-orchestrator — презентация v1.1"
    prs.core_properties.author = "kalkt-ai"
    prs.core_properties.subject = "Мультиагентная проверка студенческих отчётов"
    prs.core_properties.comments = "github.com/kalkt-ai/rd-orchestrator"

    def new_slide(dark=False):
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = rgb(NAVY if dark else BG)
        return slide

    # ---------------- 1. title ----------------
    s = new_slide(dark=True)
    oval(s, 9.7, -2.3, 6.6, 6.6, NAVY_2)
    oval(s, -2.2, 4.9, 5.0, 5.0, "0F2142")
    chip(s, 0.85, 0.95, 4.9, 0.36, KICKER, "14294D", "9DB7E8", 9.2, border="26406E")
    text(s, 0.85, 1.72, 11.7, 2.35, TITLE, 43, "FFFFFF", bold=True, leading=1.02)
    rect(s, 0.85, 4.22, 1.6, 0.06, ACCENT)
    text(s, 0.85, 4.46, 10.9, 0.95, SUBTITLE, 17.5, "B9C6DE", leading=1.24)
    widths = [3.25, 4.35, 3.15]
    cx = 0.85
    for label, w in zip(CHIPS, widths):
        chip(s, cx, 5.72, w, 0.4, label, "132A52", "C9D6F0", 10.5, border="26406E")
        cx += w + 0.18
    rect(s, 0.85, 6.42, 11.65, 0.01, "1C3358")
    text(s, 0.85, 6.58, 7.4, 0.3, REPO, 12.5, "7FA8FF", bold=True)
    text(s, 8.6, 6.6, 3.9, 0.3, "132 теста  ·  без ключей и сети", 10.5, "8FA3C4", align=PP_ALIGN.RIGHT)

    # ---------------- 2. problem ----------------
    s = new_slide()
    header(s, "01  ·  ПРОБЛЕМА", "Проверка отчёта — это два разных взгляда", 2)
    card(s, 0.7, 1.88, 5.8, 3.9, "Как сегодня", S2_LEFT, AMBER, "вручную", body_size=13.2)
    card(s, 6.83, 1.88, 5.8, 3.9, "Что делает система", S2_RIGHT, GREEN, "автоматически", body_size=13.2)
    for cx, note in ((0.7, S2_NOTE_L), (6.83, S2_NOTE_R)):
        rect(s, cx + 0.28, 5.02, 5.24, 0.01, BORDER)
        text(s, cx + 0.28, 5.15, 5.24, 0.5, note, 10.4, MUTED, leading=1.12)
    x = 0.7
    for value, label in S2_STATS:
        rect(s, x, 6.0, 2.86, 0.82, CARD, BORDER, radius=0.12)
        text(s, x + 0.2, 6.12, 0.95, 0.5, value, 20, ACCENT, bold=True)
        text(s, x + 1.12, 6.16, 1.62, 0.5, label, 10.2, MUTED, leading=1.05)
        x += 2.86 + 0.17

    # ---------------- 3. pipeline ----------------
    s = new_slide()
    header(s, "02  ·  АРХИТЕКТУРА", "Конвейер: от файла до вердикта", 3)
    xs = [0.7, 4.89, 9.08]
    for i, (num, name, sub) in enumerate(S3_STEPS):
        x = xs[i]
        rect(s, x, 1.88, 3.55, 1.12, CARD, BORDER, radius=0.07)
        rect(s, x, 1.88, 3.55, 0.055, ACCENT)
        chip(s, x + 0.2, 2.03, 0.32, 0.3, num, ACCENT_SOFT, ACCENT, 11)
        text(s, x + 0.62, 2.02, 2.75, 0.3, name, 14.5, INK, bold=True)
        text(s, x + 0.62, 2.38, 2.75, 0.5, sub, 10.8, MUTED, leading=1.1)
        if i < 2:
            arrow_right(s, x + 3.62, 2.31, 0.55, 0.28, "B9CBFA")
    arrow_down(s, 10.73, 3.08, 0.26, 0.32, "B9CBFA")
    text(s, 4.0, 3.28, 6.2, 0.22, "один и тот же текст  ·  параллельные вызовы  ·  таймаут и ретрай", 9.5, MUTED)
    for i, (name, sub, line, accent) in enumerate(S3_AGENTS):
        x = 1.55 + i * 5.25
        rect(s, x, 3.56, 4.95, 1.52, CARD, BORDER, radius=0.07)
        rect(s, x, 3.56, 0.055, 1.52, accent)
        text(s, x + 0.28, 3.74, 4.35, 0.32, name, 15.5, INK, bold=True)
        text(s, x + 0.28, 4.1, 4.35, 0.28, sub, 11, MUTED)
        text(s, x + 0.28, 4.48, 4.35, 0.4, line, 10.5, accent, bold=True)
    for x in (3.9, 9.15):
        arrow_down(s, x, 5.12, 0.24, 0.26, "B9CBFA")
    for i, (num, name, sub) in enumerate(S3_TAIL):
        x = 1.55 + i * 5.7
        rect(s, x, 5.42, 5.1, 1.05, CARD, BORDER, radius=0.07)
        chip(s, x + 0.2, 5.57, 0.32, 0.3, num, ACCENT_SOFT, ACCENT, 11)
        text(s, x + 0.62, 5.56, 4.3, 0.3, name, 14, INK, bold=True)
        text(s, x + 0.62, 5.9, 4.3, 0.45, sub, 10.6, MUTED, leading=1.1)
        if i == 0:
            arrow_right(s, x + 5.17, 5.78, 0.4, 0.26, "B9CBFA")
    text(s, 0.7, 6.65, 11.9, 0.3,
         "dry-run — офлайн и детерминированно; облако — те же роли через LLM; сбой модели → офлайн-фолбэк, результат не теряется.",
         9.5, MUTED)

    # ---------------- 4. D4 ----------------
    s = new_slide()
    header(s, "03  ·  ЛОГИКА", "Два независимых взгляда и правило D4", 4)
    for i, (name, sub, lines, accent) in enumerate(S4_CARDS):
        x = 0.7 + i * 6.13
        card(s, x, 1.88, 5.8, 2.45, name, lines, accent, sub, body_size=12.6)
    rect(s, 0.7, 4.55, 11.93, 0.95, CARD, BORDER, radius=0.09)
    seg = [3.55, 4.75, 3.63]
    cx = 0.7
    for i, (cond, res, color) in enumerate(S4_FORMULA):
        if i:
            rect(s, cx, 4.68, 0.012, 0.68, BORDER)
        text(s, cx + 0.18, 4.69, seg[i] - 0.3, 0.3, cond, 11.2, INK, bold=True)
        text(s, cx + 0.18, 5.03, seg[i] - 0.3, 0.3, res, 12.5, color, bold=True)
        cx += seg[i]
    fx = 0.7
    for name, line, color in S4_FIXTURES:
        rect(s, fx, 5.72, 3.85, 0.66, CARD, BORDER, radius=0.12)
        text(s, fx + 0.18, 5.84, 0.7, 0.35, name, 11.5, color, bold=True)
        text(s, fx + 0.85, 5.84, 2.85, 0.35, line, 10.2, MUTED)
        fx += 3.85 + 0.19
    text(s, 0.7, 6.62, 11.9, 0.3,
         "Итог: fail — только за критичный пункт; остальное решает взвешенный балл и замечания.", 9.5, MUTED)

    # ---------------- 5. anchor report ----------------
    s = new_slide()
    header(s, "04  ·  ОТЧЁТ", "Отчёт, по которому можно исправлять", 5)
    rect(s, 0.7, 1.88, 6.7, 4.55, CARD, BORDER, radius=0.045)
    rect(s, 0.7, 2.0, 0.055, 4.31, AMBER)
    chip(s, 0.98, 2.12, 1.55, 0.3, "RD-27  ·  major", "FEF3C7", "B45309", 9.2)
    text(s, 0.98, 2.56, 6.05, 0.35, "Формулы: нумерация и ссылки", 16, INK, bold=True)
    text(s, 0.98, 2.94, 6.1, 0.28, "Пункт РД 5.4  ·  требование из чек-листа", 10.5, MUTED)
    text(s, 0.98, 3.3, 5.9, 0.24, "ГДЕ В РАБОТЕ", 8.8, MUTED, bold=True)
    text(s, 0.98, 3.52, 6.05, 0.28, "строка 26  ·  колонка 1  ·  раздел «2.1 Расчётный пример»", 11, INK)
    rect(s, 0.98, 3.88, 6.05, 0.62, SOFT, radius=0.08)
    text(s, 1.16, 4.05, 5.7, 0.32, "Lпр = Мпр Куд Кпр,       (2.1)", 11.5, "243B63", font=MONO)
    text(s, 0.98, 4.68, 5.9, 0.24, "КАК ИСПРАВИТЬ", 8.8, MUTED, bold=True)
    text(s, 0.98, 4.9, 6.0, 0.55, "Нумеровать формулы в пределах раздела и ссылаться на номер в тексте.", 11, INK, leading=1.15)
    chip(s, 0.98, 5.62, 2.15, 0.32, "цитата подтверждена", "DCFCE7", "047857", 9.2)
    chip(s, 3.26, 5.62, 2.2, 0.32, "перепроверка: confirm", "DBEAFE", "1D4ED8", 9.2)
    text(s, 7.72, 1.95, 4.9, 0.3, "Что это даёт", 16, INK, bold=True)
    bullets(s, 7.72, 2.45, 4.9, 3.7, S5_BULLETS, size=12.8, gap=7, leading=1.12)
    rect(s, 7.72, 4.62, 4.9, 1.82, CARD, BORDER, radius=0.07)
    rect(s, 7.72, 4.74, 0.055, 1.58, ACCENT)
    text(s, 7.98, 4.74, 4.4, 0.28, "Типы якорей", 12.5, INK, bold=True)
    for j, (lab, desc, clr) in enumerate((
            ("quote", "цитата найдена: строка, колонка, раздел", GREEN),
            ("missing", "элемента нет: «отсутствует: …»", AMBER),
            ("not_found", "цитаты нет в тексте → verified: false", RED))):
        yy = 5.12 + j * 0.4
        text(s, 7.98, yy, 1.05, 0.26, lab, 9.2, clr, bold=True, font=MONO)
        text(s, 9.08, yy + 0.01, 3.4, 0.3, desc, 9.4, MUTED)
    text(s, 0.7, 6.62, 11.9, 0.3,
         "Пример dry-run для report_mid.txt: RD-16 — строка 13, RD-27 — 26, RD-30 — 28, LOG-04 — 33.",
         9.5, MUTED)

    # ---------------- 6. GUI ----------------
    s = new_slide()
    header(s, "05  ·  ИНТЕРФЕЙС", "Веб-интерфейс: от загрузки до скачивания", 6)
    card(s, 0.7, 1.88, 5.9, 4.55, "Что умеет", S6_BULLETS, ACCENT, "127.0.0.1:8080", body_size=12.2)
    rect(s, 6.9, 1.88, 5.75, 4.55, CARD, BORDER, radius=0.04)
    rect(s, 6.9, 1.88, 5.75, 0.42, "EEF2F8", radius=0.04)
    for i, col in enumerate(("F87171", "FBBF24", "34D399")):
        oval(s, 7.12 + i * 0.18, 2.04, 0.1, 0.1, col)
    rect(s, 7.7, 1.99, 3.7, 0.2, CARD, BORDER, radius=0.5)
    text(s, 7.82, 2.02, 3.5, 0.18, "127.0.0.1:8080", 7.5, MUTED, font=MONO)
    rows = [
        ("Оркестратор", "готово", GREEN),
        ("Агент РД", "3 замечания · 0.55", ACCENT),
        ("Агент логики", "1 замечание · 0.75", TEAL),
        ("Агрегация D4", "pass_with_remarks · 0.65", AMBER),
        ("Отчёт", "PDF · JSON · HTML", VIOLET),
    ]
    for i, (name, status, color) in enumerate(rows):
        y = 2.55 + i * 0.5
        oval(s, 7.15, y + 0.12, 0.14, 0.14, color)
        text(s, 7.4, y + 0.05, 2.0, 0.28, name, 10.5, INK, bold=True)
        text(s, 9.3, y + 0.07, 3.1, 0.26, status, 9.2, color, align=PP_ALIGN.RIGHT)
        if i < 4:
            rect(s, 7.2, y + 0.34, 5.05, 0.008, BORDER)
    chip(s, 7.15, 5.2, 3.15, 0.36, "pass_with_remarks · 0.65", "FEF3C7", "B45309", 10)
    for i, label in enumerate(("PDF", "JSON", "HTML")):
        chip(s, 10.45 + i * 0.62, 5.2, 0.55, 0.36, label, SOFT, MUTED, 8.5)
    text(s, 7.15, 5.75, 5.1, 0.45, "История загрузок: SQLite logs/history.db, переживает перезапуск; ключи и тексты не пишутся.", 9.2, MUTED, leading=1.15)
    text(s, 0.7, 6.62, 11.9, 0.3, "Запуск: python scripts/gui.py  →  http://127.0.0.1:8080", 9.5, MUTED, font=MONO)

    # ---------------- 7. providers ----------------
    s = new_slide()
    header(s, "06  ·  МОДЕЛИ", "Облако, офлайн и честный фолбэк", 7)
    for i, (name, tag, desc, color) in enumerate(S7_PROVIDERS):
        x = 0.7 + (i % 2) * 6.13
        y = 1.88 + (i // 2) * 1.62
        rect(s, x, y, 5.8, 1.45, CARD, BORDER, radius=0.06)
        rect(s, x, y, 0.055, 1.45, color)
        text(s, x + 0.28, y + 0.18, 3.9, 0.3, name, 14.5, INK, bold=True)
        chip(s, x + 4.05, y + 0.2, 1.5, 0.27, tag, SOFT, MUTED, 8.3)
        text(s, x + 0.28, y + 0.62, 5.2, 0.7, desc, 11, MUTED, leading=1.18)
    rect(s, 0.7, 5.28, 11.93, 1.05, CARD, BORDER, radius=0.08)
    text(s, 0.95, 5.43, 11.5, 0.28, "Ключ — в GUI или CLOUD_AI_API_KEY; на диск не пишется.", 11.2, INK, bold=True)
    text(s, 0.95, 5.78, 11.5, 0.4,
         "Сбой модели → CLOUD_FALLBACK + офлайн-результат   ·   отказ агента → partial + AGENT_UNAVAILABLE",
         10.5, MUTED)
    text(s, 0.7, 6.55, 11.9, 0.3,
         "Живой прогон Cloud.ru: report_bad.txt — 21.6 с; повтор с кэшем — 0.5 с; перепроверка — 11.9 с, подтверждено 5/5.",
         9.5, MUTED)

    # ---------------- 8. quality ----------------
    s = new_slide()
    header(s, "07  ·  КАЧЕСТВО", "Тесты, golden и калибровка", 8)
    for i, (value, label, color) in enumerate(S8_METRICS):
        x = 0.7 + (i % 2) * 2.95
        y = 1.88 + (i // 2) * 1.55
        rect(s, x, y, 2.8, 1.38, CARD, BORDER, radius=0.09)
        text(s, x + 0.2, y + 0.18, 2.4, 0.55, value, 27, color, bold=True)
        text(s, x + 0.2, y + 0.82, 2.4, 0.45, label, 9.8, MUTED, leading=1.1)
    rect(s, 0.7, 4.95, 5.75, 1.28, CARD, BORDER, radius=0.09)
    rect(s, 0.7, 5.07, 0.055, 1.04, ACCENT)
    text(s, 0.98, 5.06, 4.0, 0.28, "golden-фикстуры", 11.5, INK, bold=True)
    text(s, 0.98, 5.4, 5.2, 0.65, S8_GOLDEN, 10, MUTED, leading=1.32)
    card(s, 7.0, 1.88, 5.63, 4.35, "Как проверяем", S8_BULLETS, GREEN, "CI-ready", body_size=11.6)
    text(s, 0.7, 6.45, 11.9, 0.3,
         "Слепые зоны RD-18 и LOG-05 задокументированы и не входят в recall — docs/EVALUATION.md.",
         9.5, MUTED)

    # ---------------- 9. cache / recheck ----------------
    s = new_slide()
    header(s, "08  ·  ИНЖЕНЕРИЯ", "Кэш и перепроверка: быстрее и точнее", 9)
    card(s, 0.7, 1.88, 5.8, 3.35, "Кэш ответов модели", S9_LEFT, ACCENT, "TTL / LRU", body_size=12.3)
    card(s, 6.83, 1.88, 5.8, 3.35, "Перепроверка замечаний", S9_RIGHT, GREEN, "confirm / reject", body_size=12.3)
    rect(s, 0.7, 5.45, 11.93, 0.62, CARD, BORDER, radius=0.12)
    text(s, 0.95, 5.6, 11.4, 0.3, "Экономия токенов и времени — без потери результата.", 11.5, INK, bold=True)
    text(s, 0.7, 6.42, 11.9, 0.3, S9_EXAMPLE, 9.5, MUTED)

    # ---------------- 10. security ----------------
    s = new_slide()
    header(s, "09  ·  БЕЗОПАСНОСТЬ", "Приватность и гигиена секретов", 10)
    for i, (name, desc, color) in enumerate(S10_CARDS):
        x = 0.7 + (i % 2) * 6.13
        y = 1.88 + (i // 2) * 1.95
        rect(s, x, y, 5.8, 1.8, CARD, BORDER, radius=0.06)
        rect(s, x, y, 0.055, 1.8, color)
        text(s, x + 0.28, y + 0.22, 5.2, 0.32, name, 14.5, INK, bold=True)
        text(s, x + 0.28, y + 0.7, 5.2, 0.85, desc, 11.5, MUTED, leading=1.2)
    text(s, 0.7, 6.55, 11.9, 0.3,
         "Публичный репозиторий: github.com/kalkt-ai/rd-orchestrator  ·  лицензия MIT", 9.5, MUTED)

    # ---------------- 11. limitations ----------------
    s = new_slide()
    header(s, "10  ·  ОГРАНИЧЕНИЯ", "Что v1.1 пока не умеет — честно", 11)
    for i, (num, name, desc, color) in enumerate(S11_CARDS):
        x = 0.7 + (i % 2) * 6.13
        y = 1.88 + (i // 2) * 1.95
        rect(s, x, y, 5.8, 1.8, CARD, BORDER, radius=0.06)
        text(s, x + 0.28, y + 0.18, 0.7, 0.4, num, 18, color, bold=True)
        text(s, x + 1.0, y + 0.24, 4.5, 0.3, name, 13.5, INK, bold=True)
        text(s, x + 1.0, y + 0.68, 4.55, 0.85, desc, 11, MUTED, leading=1.2)
    text(s, 0.7, 6.55, 11.9, 0.3,
         "Все ограничения и метрики — в docs/EVALUATION.md; решения — в docs/DECISIONS.md.", 9.5, MUTED)

    # ---------------- 12. roadmap ----------------
    s = new_slide()
    header(s, "11  ·  РАЗВИТИЕ", "Что дальше", 12)
    for i, (num, name, desc, color) in enumerate(S12_CARDS):
        x = 0.7 + i * 3.03
        rect(s, x, 1.88, 2.85, 3.35, CARD, BORDER, radius=0.06)
        rect(s, x, 1.88, 2.85, 0.055, color)
        text(s, x + 0.24, 2.1, 2.3, 0.45, num, 20, color, bold=True)
        text(s, x + 0.24, 2.72, 2.35, 0.65, name, 14, INK, bold=True, leading=1.08)
        text(s, x + 0.24, 3.45, 2.35, 1.6, desc, 11, MUTED, leading=1.25)
    rect(s, 0.7, 5.5, 11.93, 0.75, CARD, BORDER, radius=0.1)
    rect(s, 0.7, 5.6, 0.055, 0.55, ACCENT)
    text(s, 0.98, 5.7, 11.4, 0.32, "Порядок работ: layout-парсер → маскирование ПДн → третий агент и пакетный режим → масштабирование.", 11.2, INK, bold=True)
    text(s, 0.7, 6.55, 11.9, 0.3,
         "Плюс A/B промптов и калибровка на реальной разметке.", 9.5, MUTED)

    # ---------------- 13. final ----------------
    s = new_slide(dark=True)
    oval(s, 9.9, -2.4, 6.4, 6.4, NAVY_2)
    oval(s, -2.4, 5.0, 4.6, 4.6, "0F2142")
    chip(s, 0.85, 0.95, 2.0, 0.36, "ИТОГ", "14294D", "9DB7E8", 9.2, border="26406E")
    text(s, 0.85, 1.55, 11.5, 0.9, "Готово к проверке", 38, "FFFFFF", bold=True)
    text(s, 0.85, 2.55, 11.5, 0.5, "132 теста  ·  0 ключей  ·  1 команда запуска", 20, "9DB7E8", bold=True)
    rect(s, 0.85, 3.3, 8.4, 1.78, "0F2244", "26406E", radius=0.05)
    text(s, 1.1, 3.5, 7.9, 1.5, "\n".join(S13_COMMANDS), 10.5, "D7E4FF", font=MONO, leading=1.7)
    cx = 0.85
    for label, w in (("PDF · DOCX · TXT", 2.1), ("dry-run по умолчанию", 2.7), ("132 теста", 1.45), ("MIT", 0.9)):
        chip(s, cx, 5.35, w, 0.36, label, "14294D", "C9D6F0", 9.5, border="26406E")
        cx += w + 0.16
    text(s, 9.55, 3.42, 3.0, 0.3, "ССЫЛКИ", 9, "8FA3C4", bold=True)
    links = ["GitHub", "docs/DECISIONS.md", "docs/EVALUATION.md", "docs/schema.json", "README.md"]
    text(s, 9.55, 3.72, 3.0, 1.9, "\n".join(links), 10.2, "9DB7E8", leading=1.55)
    rect(s, 0.85, 6.12, 11.65, 0.01, "1C3358")
    text(s, 0.85, 6.3, 7.0, 0.35, REPO, 13, "7FA8FF", bold=True)
    text(s, 8.6, 6.32, 3.9, 0.35, "Спасибо! Вопросы?", 12, "C9D6F0", align=PP_ALIGN.RIGHT)

    OUT_PPTX.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(OUT_PPTX))
    print(f"pptx: {OUT_PPTX} ({OUT_PPTX.stat().st_size // 1024} KB, {len(prs.slides)} slides)")


# ===========================================================================
#  PDF
# ===========================================================================
def build_pdf() -> None:
    from reportlab.lib.colors import HexColor
    from reportlab.lib.utils import simpleSplit
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas

    PAGE_W, PAGE_H = 13.333 * 72, 7.5 * 72

    def pt(v):
        return v * 72.0

    def col(h):
        return HexColor("#" + h)

    def register(name, paths):
        for path in paths:
            if Path(path).exists():
                pdfmetrics.registerFont(TTFont(name, path))
                return True
        return False

    win = Path(r"C:\Windows\Fonts")
    seg = register("SegoeUI", [win / "segoeui.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"])
    register("SegoeUI-Bold", [win / "segoeuib.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"])
    register("SegoeUI-Light", [win / "segoeuil.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"])
    mono = register("Consolas", [win / "consola.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"])
    if not seg:
        raise SystemExit("Не найден шрифт с кириллицей (Segoe UI / DejaVu Sans)")

    FONT, BOLD, LIGHT = "SegoeUI", "SegoeUI-Bold", "SegoeUI-Light"
    MONO = "Consolas" if mono else FONT

    c = canvas.Canvas(str(OUT_PDF), pagesize=(PAGE_W, PAGE_H))
    c.setTitle("rd-orchestrator — презентация v1.1")
    c.setAuthor("kalkt-ai")
    c.setSubject("Мультиагентная проверка студенческих отчётов")

    def bg(dark=False):
        c.setFillColor(col(NAVY if dark else BG))
        c.rect(0, 0, PAGE_W, PAGE_H, stroke=0, fill=1)

    def rrect(x, y, w, h, fill, stroke=None, r=0.06):
        c.setFillColor(col(fill))
        if stroke:
            c.setStrokeColor(col(stroke))
            c.setLineWidth(1)
        else:
            c.setStrokeColor(col(fill))
            c.setLineWidth(0)
        c.roundRect(pt(x), PAGE_H - pt(y + h), pt(w), pt(h), pt(min(r, h * 0.45)), stroke=1 if stroke else 0, fill=1)

    def rect(x, y, w, h, fill):
        c.setFillColor(col(fill))
        c.rect(pt(x), PAGE_H - pt(y + h), pt(w), pt(h), stroke=0, fill=1)

    def circle(x, y, d, fill):
        c.setFillColor(col(fill))
        c.circle(pt(x + d / 2), PAGE_H - pt(y + d / 2), pt(d / 2), stroke=0, fill=1)

    def line(x1, y1, x2, y2, color=BORDER, width=0.75):
        c.setStrokeColor(col(color))
        c.setLineWidth(width)
        c.line(pt(x1), PAGE_H - pt(y1), pt(x2), PAGE_H - pt(y2))

    def draw(x, y, value, size=12, color=INK, font=FONT, align="left", leading=None):
        c.setFont(font, size)
        c.setFillColor(col(color))
        baseline = PAGE_H - pt(y) - size * 0.78
        for ln in str(value).split("\n"):
            if align == "center":
                c.drawCentredString(pt(x), baseline, ln)
            elif align == "right":
                c.drawRightString(pt(x), baseline, ln)
            else:
                c.drawString(pt(x), baseline, ln)
            baseline -= (leading or size * 1.18)

    def wrap(value, font, size, width_in):
        width_pt = pt(width_in)
        out = []
        for paragraph in str(value).split("\n"):
            words = paragraph.split()
            if not words:
                out.append("")
                continue
            current = words[0]
            for word in words[1:]:
                trial = current + " " + word
                if pdfmetrics.stringWidth(trial, font, size) <= width_pt:
                    current = trial
                else:
                    out.append(current)
                    current = word
            out.append(current)
        return out

    def para(x, y, w, value, size=12, color=INK, font=FONT, leading=1.22, align="left"):
        step = size * leading / 72.0
        for ln in wrap(value, font, size, w):
            draw(x, y, ln, size, color, font, align)
            y += step
        return y

    def bullets(x, y, w, items, size=12.5, color=INK, gap=4, leading=1.1, bullet_color=ACCENT):
        step = size * leading / 72.0
        for item in items:
            lines = wrap(item, FONT, size, w - 0.22)
            draw(x, y + 0.01, "•", size, bullet_color, BOLD)
            yy = y
            for ln in lines:
                draw(x + 0.22, yy, ln, size, color, FONT)
                yy += step
            y = yy + gap / 72.0
        return y

    def chip(x, y, w, h, value, fill, color, size=9.5, border=None, font=FONT):
        rrect(x, y, w, h, fill, border, r=h / 2)
        draw(x + w / 2, y + h / 2 - size * 0.012, value, size, color, font, align="center")

    def card(x, y, w, h, title=None, lines=None, accent=ACCENT, tag=None,
             title_size=15, body_size=12.5, bullet=True):
        rrect(x, y, w, h, CARD, BORDER, r=0.05)
        rect(x, y + 0.12, 0.055, h - 0.24, accent)
        if title:
            draw(x + 0.28, y + 0.22, title, title_size, INK, BOLD)
        if tag:
            tw = max(0.8, 0.1 * len(tag) + 0.26)
            chip(x + w - tw - 0.22, y + 0.23, tw, 0.28, tag, SOFT, MUTED, 8.6)
        if lines:
            if bullet:
                bullets(x + 0.28, y + 0.72, w - 0.55, lines, body_size, INK, 4.5, 1.08)
            else:
                para(x + 0.28, y + 0.7, w - 0.55, "\n".join(lines), body_size, MUTED, leading=1.22)

    def header(kicker, title, idx):
        circle(11.1, -1.75, 3.8, "EDF2FD")
        draw(0.7, 0.42, kicker, 9.5, ACCENT, BOLD)
        draw(0.7, 0.72, title, 26.5, INK, BOLD)
        rect(0.7, 1.55, 1.0, 0.045, ACCENT)
        line(0.7, 7.02, 12.63, 7.02, BORDER)
        draw(0.7, 7.12, "rd-orchestrator  ·  проверка студенческих отчётов", 8.5, MUTED)
        draw(12.63, 7.12, f"{idx:02d} / {TOTAL}", 8.5, MUTED, align="right")

    def arrow_right(x, y, w=0.42, h=0.26, color=ACCENT):
        c.setFillColor(col(color))
        c.setStrokeColor(col(color))
        body = w * 0.62
        c.rect(pt(x), PAGE_H - pt(y + h / 2 + h * 0.22), pt(body), pt(h * 0.44), stroke=0, fill=1)
        p = c.beginPath()
        p.moveTo(pt(x + body), PAGE_H - pt(y))
        p.lineTo(pt(x + w), PAGE_H - pt(y + h / 2))
        p.lineTo(pt(x + body), PAGE_H - pt(y + h))
        p.close()
        c.drawPath(p, stroke=0, fill=1)

    def arrow_down(x, y, w=0.24, h=0.28, color=ACCENT):
        c.setFillColor(col(color))
        c.setStrokeColor(col(color))
        body = h * 0.62
        c.rect(pt(x + w / 2 - w * 0.22), PAGE_H - pt(y + body), pt(w * 0.44), pt(body), stroke=0, fill=1)
        p = c.beginPath()
        p.moveTo(pt(x), PAGE_H - pt(y + body))
        p.lineTo(pt(x + w / 2), PAGE_H - pt(y + h))
        p.lineTo(pt(x + w), PAGE_H - pt(y + body))
        p.close()
        c.drawPath(p, stroke=0, fill=1)

    # ---------------- 1. title ----------------
    bg(True)
    circle(9.7, -2.3, 6.6, NAVY_2)
    circle(-2.2, 4.9, 5.0, "0F2142")
    chip(0.85, 0.95, 4.9, 0.36, KICKER, "14294D", "9DB7E8", 9.2, "26406E")
    draw(0.85, 1.72, TITLE, 43, "FFFFFF", BOLD, leading=46)
    rect(0.85, 4.22, 1.6, 0.06, ACCENT)
    para(0.85, 4.46, 10.9, SUBTITLE, 17.5, "B9C6DE", leading=1.24)
    widths = [3.25, 4.35, 3.15]
    cx = 0.85
    for label, w in zip(CHIPS, widths):
        chip(cx, 5.72, w, 0.4, label, "132A52", "C9D6F0", 10.5, "26406E")
        cx += w + 0.18
    line(0.85, 6.42, 12.5, 6.42, "1C3358")
    draw(0.85, 6.58, REPO, 12.5, "7FA8FF", BOLD)
    draw(12.5, 6.6, "132 теста  ·  без ключей и сети", 10.5, "8FA3C4", align="right")
    c.showPage()

    # ---------------- 2. problem ----------------
    bg()
    header("01  ·  ПРОБЛЕМА", "Проверка отчёта — это два разных взгляда", 2)
    card(0.7, 1.88, 5.8, 3.9, "Как сегодня", S2_LEFT, AMBER, "вручную", body_size=13.2)
    card(6.83, 1.88, 5.8, 3.9, "Что делает система", S2_RIGHT, GREEN, "автоматически", body_size=13.2)
    for cx, note in ((0.7, S2_NOTE_L), (6.83, S2_NOTE_R)):
        line(cx + 0.28, 5.02, cx + 5.52, 5.02, BORDER)
        para(cx + 0.28, 5.15, 5.24, note, 10.4, MUTED, leading=1.12)
    x = 0.7
    for value, label in S2_STATS:
        rrect(x, 6.0, 2.86, 0.82, CARD, BORDER, r=0.12)
        draw(x + 0.2, 6.12, value, 20, ACCENT, BOLD)
        para(x + 1.12, 6.16, 1.62, label, 10.2, MUTED, leading=1.05)
        x += 2.86 + 0.17
    c.showPage()

    # ---------------- 3. pipeline ----------------
    bg()
    header("02  ·  АРХИТЕКТУРА", "Конвейер: от файла до вердикта", 3)
    xs = [0.7, 4.89, 9.08]
    for i, (num, name, sub) in enumerate(S3_STEPS):
        x = xs[i]
        rrect(x, 1.88, 3.55, 1.12, CARD, BORDER, r=0.07)
        rect(x, 1.88, 3.55, 0.055, ACCENT)
        chip(x + 0.2, 2.03, 0.32, 0.3, num, ACCENT_SOFT, ACCENT, 11)
        draw(x + 0.62, 2.02, name, 14.5, INK, BOLD)
        para(x + 0.62, 2.38, 2.75, sub, 10.8, MUTED, leading=1.1)
        if i < 2:
            arrow_right(x + 3.62, 2.31, 0.55, 0.28, "B9CBFA")
    arrow_down(10.73, 3.08, 0.26, 0.32, "B9CBFA")
    draw(4.0, 3.28, "один и тот же текст  ·  параллельные вызовы  ·  таймаут и ретрай", 9.5, MUTED)
    for i, (name, sub, ln, accent) in enumerate(S3_AGENTS):
        x = 1.55 + i * 5.25
        rrect(x, 3.56, 4.95, 1.52, CARD, BORDER, r=0.07)
        rect(x, 3.56, 0.055, 1.52, accent)
        draw(x + 0.28, 3.74, name, 15.5, INK, BOLD)
        draw(x + 0.28, 4.1, sub, 11, MUTED)
        draw(x + 0.28, 4.48, ln, 10.5, accent, BOLD)
    for x in (3.9, 9.15):
        arrow_down(x, 5.12, 0.24, 0.26, "B9CBFA")
    for i, (num, name, sub) in enumerate(S3_TAIL):
        x = 1.55 + i * 5.7
        rrect(x, 5.42, 5.1, 1.05, CARD, BORDER, r=0.07)
        chip(x + 0.2, 5.57, 0.32, 0.3, num, ACCENT_SOFT, ACCENT, 11)
        draw(x + 0.62, 5.56, name, 14, INK, BOLD)
        para(x + 0.62, 5.9, 4.3, sub, 10.6, MUTED, leading=1.1)
        if i == 0:
            arrow_right(x + 5.17, 5.78, 0.4, 0.26, "B9CBFA")
    para(0.7, 6.65, 11.9,
         "dry-run — офлайн и детерминированно; облако — те же роли через LLM; сбой модели → офлайн-фолбэк, результат не теряется.",
         9.5, MUTED)
    c.showPage()

    # ---------------- 4. D4 ----------------
    bg()
    header("03  ·  ЛОГИКА", "Два независимых взгляда и правило D4", 4)
    for i, (name, sub, lines, accent) in enumerate(S4_CARDS):
        card(0.7 + i * 6.13, 1.88, 5.8, 2.45, name, lines, accent, sub, body_size=12.6)
    rrect(0.7, 4.55, 11.93, 0.95, CARD, BORDER, r=0.09)
    seg = [3.55, 4.75, 3.63]
    cx = 0.7
    for i, (cond, res, color) in enumerate(S4_FORMULA):
        if i:
            rect(cx, 4.68, 0.012, 0.68, BORDER)
        draw(cx + 0.18, 4.69, cond, 11.2, INK, BOLD)
        draw(cx + 0.18, 5.03, res, 12.5, color, BOLD)
        cx += seg[i]
    fx = 0.7
    for name, ln, color in S4_FIXTURES:
        rrect(fx, 5.72, 3.85, 0.66, CARD, BORDER, r=0.12)
        draw(fx + 0.18, 5.84, name, 11.5, color, BOLD)
        draw(fx + 0.85, 5.84, ln, 10.2, MUTED)
        fx += 3.85 + 0.19
    para(0.7, 6.62, 11.9, "Итог: fail — только за критичный пункт; остальное решает взвешенный балл и замечания.", 9.5, MUTED)
    c.showPage()

    # ---------------- 5. anchor report ----------------
    bg()
    header("04  ·  ОТЧЁТ", "Отчёт, по которому можно исправлять", 5)
    rrect(0.7, 1.88, 6.7, 4.55, CARD, BORDER, r=0.045)
    rect(0.7, 2.0, 0.055, 4.31, AMBER)
    chip(0.98, 2.12, 1.55, 0.3, "RD-27  ·  major", "FEF3C7", "B45309", 9.2)
    draw(0.98, 2.56, "Формулы: нумерация и ссылки", 16, INK, BOLD)
    draw(0.98, 2.94, "Пункт РД 5.4  ·  требование из чек-листа", 10.5, MUTED)
    draw(0.98, 3.3, "ГДЕ В РАБОТЕ", 8.8, MUTED, BOLD)
    draw(0.98, 3.52, "строка 26  ·  колонка 1  ·  раздел «2.1 Расчётный пример»", 11, INK)
    rrect(0.98, 3.88, 6.05, 0.62, SOFT, r=0.08)
    draw(1.16, 4.05, "Lпр = Мпр Куд Кпр,       (2.1)", 11.5, "243B63", MONO)
    draw(0.98, 4.68, "КАК ИСПРАВИТЬ", 8.8, MUTED, BOLD)
    para(0.98, 4.9, 6.0, "Нумеровать формулы в пределах раздела и ссылаться на номер в тексте.", 11, INK, leading=1.15)
    chip(0.98, 5.62, 2.15, 0.32, "цитата подтверждена", "DCFCE7", "047857", 9.2)
    chip(3.26, 5.62, 2.2, 0.32, "перепроверка: confirm", "DBEAFE", "1D4ED8", 9.2)
    draw(7.72, 1.95, "Что это даёт", 16, INK, BOLD)
    bullets(7.72, 2.45, 4.9, S5_BULLETS, 12.8, INK, 7, 1.12)
    rrect(7.72, 4.62, 4.9, 1.82, CARD, BORDER, r=0.07)
    rect(7.72, 4.74, 0.055, 1.58, ACCENT)
    draw(7.98, 4.74, "Типы якорей", 12.5, INK, BOLD)
    for j, (lab, desc, clr) in enumerate((
            ("quote", "цитата найдена: строка, колонка, раздел", GREEN),
            ("missing", "элемента нет: «отсутствует: …»", AMBER),
            ("not_found", "цитаты нет в тексте → verified: false", RED))):
        yy = 5.12 + j * 0.4
        draw(7.98, yy, lab, 9.2, clr, MONO)
        draw(9.08, yy, desc, 9.4, MUTED)
    para(0.7, 6.62, 11.9,
         "Пример dry-run для report_mid.txt: RD-16 — строка 13, RD-27 — 26, RD-30 — 28, LOG-04 — 33.",
         9.5, MUTED)
    c.showPage()

    # ---------------- 6. GUI ----------------
    bg()
    header("05  ·  ИНТЕРФЕЙС", "Веб-интерфейс: от загрузки до скачивания", 6)
    card(0.7, 1.88, 5.9, 4.55, "Что умеет", S6_BULLETS, ACCENT, "127.0.0.1:8080", body_size=12.2)
    rrect(6.9, 1.88, 5.75, 4.55, CARD, BORDER, r=0.04)
    rrect(6.9, 1.88, 5.75, 0.42, "EEF2F8", r=0.04)
    for i, cl in enumerate(("F87171", "FBBF24", "34D399")):
        circle(7.12 + i * 0.18, 2.04, 0.1, cl)
    rrect(7.7, 1.99, 3.7, 0.2, CARD, BORDER, r=0.5)
    draw(7.82, 2.02, "127.0.0.1:8080", 7.5, MUTED, MONO)
    rows = [
        ("Оркестратор", "готово", GREEN),
        ("Агент РД", "3 замечания · 0.55", ACCENT),
        ("Агент логики", "1 замечание · 0.75", TEAL),
        ("Агрегация D4", "pass_with_remarks · 0.65", AMBER),
        ("Отчёт", "PDF · JSON · HTML", VIOLET),
    ]
    for i, (name, status, color) in enumerate(rows):
        y = 2.55 + i * 0.5
        circle(7.15, y + 0.12, 0.14, color)
        draw(7.4, y + 0.05, name, 10.5, INK, BOLD)
        draw(12.35, y + 0.07, status, 9.2, color, align="right")
        if i < 4:
            line(7.2, y + 0.34, 12.4, y + 0.34, BORDER)
    chip(7.15, 5.2, 3.15, 0.36, "pass_with_remarks · 0.65", "FEF3C7", "B45309", 10)
    for i, label in enumerate(("PDF", "JSON", "HTML")):
        chip(10.45 + i * 0.62, 5.2, 0.55, 0.36, label, SOFT, MUTED, 8.5)
    para(7.15, 5.75, 5.1, "История загрузок: SQLite logs/history.db, переживает перезапуск; ключи и тексты не пишутся.", 9.2, MUTED, leading=1.15)
    draw(0.7, 6.62, "Запуск: python scripts/gui.py  →  http://127.0.0.1:8080", 9.5, MUTED, MONO)
    c.showPage()

    # ---------------- 7. providers ----------------
    bg()
    header("06  ·  МОДЕЛИ", "Облако, офлайн и честный фолбэк", 7)
    for i, (name, tag, desc, color) in enumerate(S7_PROVIDERS):
        x = 0.7 + (i % 2) * 6.13
        y = 1.88 + (i // 2) * 1.62
        rrect(x, y, 5.8, 1.45, CARD, BORDER, r=0.06)
        rect(x, y, 0.055, 1.45, color)
        draw(x + 0.28, y + 0.18, name, 14.5, INK, BOLD)
        chip(x + 4.05, y + 0.2, 1.5, 0.27, tag, SOFT, MUTED, 8.3)
        para(x + 0.28, y + 0.62, 5.2, desc, 11, MUTED, leading=1.18)
    rrect(0.7, 5.28, 11.93, 1.05, CARD, BORDER, r=0.08)
    draw(0.95, 5.43, "Ключ — в GUI или CLOUD_AI_API_KEY; на диск не пишется.", 11.2, INK, BOLD)
    draw(0.95, 5.78, "Сбой модели → CLOUD_FALLBACK + офлайн-результат   ·   отказ агента → partial + AGENT_UNAVAILABLE",
         10.5, MUTED)
    para(0.7, 6.55, 11.9,
         "Живой прогон Cloud.ru: report_bad.txt — 21.6 с; повтор с кэшем — 0.5 с; перепроверка — 11.9 с, подтверждено 5/5.",
         9.5, MUTED)
    c.showPage()

    # ---------------- 8. quality ----------------
    bg()
    header("07  ·  КАЧЕСТВО", "Тесты, golden и калибровка", 8)
    for i, (value, label, color) in enumerate(S8_METRICS):
        x = 0.7 + (i % 2) * 2.95
        y = 1.88 + (i // 2) * 1.55
        rrect(x, y, 2.8, 1.38, CARD, BORDER, r=0.09)
        draw(x + 0.2, y + 0.18, value, 27, color, BOLD)
        para(x + 0.2, y + 0.82, 2.4, label, 9.8, MUTED, leading=1.1)
    rrect(0.7, 4.95, 5.75, 1.28, CARD, BORDER, r=0.09)
    rect(0.7, 5.07, 0.055, 1.04, ACCENT)
    draw(0.98, 5.06, "golden-фикстуры", 11.5, INK, BOLD)
    para(0.98, 5.4, 5.2, S8_GOLDEN, 10, MUTED, leading=1.32)
    card(7.0, 1.88, 5.63, 4.35, "Как проверяем", S8_BULLETS, GREEN, "CI-ready", body_size=11.6)
    para(0.7, 6.45, 11.9,
         "Слепые зоны RD-18 и LOG-05 задокументированы и не входят в recall — docs/EVALUATION.md.",
         9.5, MUTED)
    c.showPage()

    # ---------------- 9. cache / recheck ----------------
    bg()
    header("08  ·  ИНЖЕНЕРИЯ", "Кэш и перепроверка: быстрее и точнее", 9)
    card(0.7, 1.88, 5.8, 3.35, "Кэш ответов модели", S9_LEFT, ACCENT, "TTL / LRU", body_size=12.3)
    card(6.83, 1.88, 5.8, 3.35, "Перепроверка замечаний", S9_RIGHT, GREEN, "confirm / reject", body_size=12.3)
    rrect(0.7, 5.45, 11.93, 0.62, CARD, BORDER, r=0.12)
    draw(0.95, 5.6, "Экономия токенов и времени — без потери результата.", 11.5, INK, BOLD)
    para(0.7, 6.42, 11.9, S9_EXAMPLE, 9.5, MUTED)
    c.showPage()

    # ---------------- 10. security ----------------
    bg()
    header("09  ·  БЕЗОПАСНОСТЬ", "Приватность и гигиена секретов", 10)
    for i, (name, desc, color) in enumerate(S10_CARDS):
        x = 0.7 + (i % 2) * 6.13
        y = 1.88 + (i // 2) * 1.95
        rrect(x, y, 5.8, 1.8, CARD, BORDER, r=0.06)
        rect(x, y, 0.055, 1.8, color)
        draw(x + 0.28, y + 0.22, name, 14.5, INK, BOLD)
        para(x + 0.28, y + 0.7, 5.2, desc, 11.5, MUTED, leading=1.2)
    para(0.7, 6.55, 11.9,
         "Публичный репозиторий: github.com/kalkt-ai/rd-orchestrator  ·  лицензия MIT", 9.5, MUTED)
    c.showPage()

    # ---------------- 11. limitations ----------------
    bg()
    header("10  ·  ОГРАНИЧЕНИЯ", "Что v1.1 пока не умеет — честно", 11)
    for i, (num, name, desc, color) in enumerate(S11_CARDS):
        x = 0.7 + (i % 2) * 6.13
        y = 1.88 + (i // 2) * 1.95
        rrect(x, y, 5.8, 1.8, CARD, BORDER, r=0.06)
        draw(x + 0.28, y + 0.18, num, 18, color, BOLD)
        draw(x + 1.0, y + 0.24, name, 13.5, INK, BOLD)
        para(x + 1.0, y + 0.68, 4.55, desc, 11, MUTED, leading=1.2)
    para(0.7, 6.55, 11.9,
         "Все ограничения и метрики — в docs/EVALUATION.md; решения — в docs/DECISIONS.md.", 9.5, MUTED)
    c.showPage()

    # ---------------- 12. roadmap ----------------
    bg()
    header("11  ·  РАЗВИТИЕ", "Что дальше", 12)
    for i, (num, name, desc, color) in enumerate(S12_CARDS):
        x = 0.7 + i * 3.03
        rrect(x, 1.88, 2.85, 3.35, CARD, BORDER, r=0.06)
        rect(x, 1.88, 2.85, 0.055, color)
        draw(x + 0.24, 2.1, num, 20, color, BOLD)
        para(x + 0.24, 2.72, 2.35, name, 14, INK, BOLD, leading=1.08)
        para(x + 0.24, 3.45, 2.35, desc, 11, MUTED, leading=1.25)
    rrect(0.7, 5.5, 11.93, 0.75, CARD, BORDER, r=0.1)
    rect(0.7, 5.6, 0.055, 0.55, ACCENT)
    draw(0.98, 5.7, "Порядок работ: layout-парсер → маскирование ПДн → третий агент и пакетный режим → масштабирование.", 11.2, INK, BOLD)
    para(0.7, 6.55, 11.9, "Плюс A/B промптов и калибровка на реальной разметке.", 9.5, MUTED)
    c.showPage()

    # ---------------- 13. final ----------------
    bg(True)
    circle(9.9, -2.4, 6.4, NAVY_2)
    circle(-2.4, 5.0, 4.6, "0F2142")
    chip(0.85, 0.95, 2.0, 0.36, "ИТОГ", "14294D", "9DB7E8", 9.2, "26406E")
    draw(0.85, 1.55, "Готово к проверке", 38, "FFFFFF", BOLD)
    draw(0.85, 2.55, "132 теста  ·  0 ключей  ·  1 команда запуска", 20, "9DB7E8", BOLD)
    rrect(0.85, 3.3, 8.4, 1.78, "0F2244", "26406E", r=0.05)
    draw(1.1, 3.5, "\n".join(S13_COMMANDS), 10.5, "D7E4FF", MONO, leading=17.5)
    cx = 0.85
    for label, w in (("PDF · DOCX · TXT", 2.1), ("dry-run по умолчанию", 2.7), ("132 теста", 1.45), ("MIT", 0.9)):
        chip(cx, 5.35, w, 0.36, label, "14294D", "C9D6F0", 9.5, "26406E")
        cx += w + 0.16
    draw(9.55, 3.42, "ССЫЛКИ", 9, "8FA3C4", BOLD)
    draw(9.55, 3.72, "GitHub\ndocs/DECISIONS.md\ndocs/EVALUATION.md\ndocs/schema.json\nREADME.md",
         10.2, "9DB7E8", leading=15.5)
    line(0.85, 6.12, 12.5, 6.12, "1C3358")
    draw(0.85, 6.3, REPO, 13, "7FA8FF", BOLD)
    draw(12.5, 6.32, "Спасибо! Вопросы?", 12, "C9D6F0", align="right")
    c.showPage()
    c.save()
    print(f"pdf:  {OUT_PDF} ({OUT_PDF.stat().st_size // 1024} KB, {TOTAL} slides)")


if __name__ == "__main__":
    build_pptx()
    build_pdf()
