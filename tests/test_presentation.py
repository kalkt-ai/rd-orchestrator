"""Проверка артефактов презентации (docs/presentation.{pptx,pdf,md})."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"


def test_presentation_artifacts_consistent():
    pptx = DOCS / "presentation.pptx"
    pdf = DOCS / "presentation.pdf"
    md = DOCS / "presentation.md"
    for path in (pptx, pdf, md):
        assert path.exists() and path.stat().st_size > 10_000, path

    # PDF: ровно 13 страниц и кириллический текст (шрифты встроены)
    from pypdf import PdfReader

    reader = PdfReader(str(pdf))
    assert len(reader.pages) == 13
    assert "Мультиагентный оркестратор" in reader.pages[0].extract_text()
    assert "Готово к проверке" in reader.pages[12].extract_text()

    # PPTX: 16:9, 13 слайдов, ключевые тезисы на месте
    pptx_mod = pytest.importorskip("pptx")
    from pptx import Presentation

    prs = Presentation(str(pptx))
    assert len(prs.slides) == 13
    ratio = prs.slide_width / prs.slide_height
    assert abs(ratio - 16 / 9) < 0.01, ratio
    texts = []
    for slide in prs.slides:
        for shape in slide.shapes:
            if shape.has_text_frame:
                texts.append(shape.text_frame.text)
    all_text = "\n".join(texts)
    for needle in (
        "Мультиагентный оркестратор",
        "Агент РД",
        "Агент логики",
        "правило D4",
        "RD-27",
        "pass_with_remarks",
        "110 тестов",
        "github.com/kalkt-ai/rd-orchestrator",
    ):
        assert needle in all_text, needle
    for n in range(2, 13):
        assert f"{n:02d} / 13" in all_text, n
    assert "Готово к проверке" in all_text

    # Markdown: речь по всем 13 слайдам
    script = md.read_text(encoding="utf-8")
    for n in range(1, 14):
        assert f"## Слайд {n} " in script, n
    assert "Возможные вопросы" in script
    assert "python scripts/gen_presentation.py" in script
