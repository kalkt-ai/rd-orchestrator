#!/usr/bin/env python3
"""Извлечение текста из PDF/DOCX/TXT с разметкой структуры заголовков.

Возвращает:
  text: объединённый текст отчёта
  structure: список элементов с метками:
    {type: 'heading'|'paragraph', level: 1|2|3|None, text: str, start: int, end: int}
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

try:
    from pypdf import PdfReader
except Exception:  # pragma: no cover
    PdfReader = None

try:
    from docx import Document
except Exception:  # pragma: no cover
    Document = None


def _extract_pdf(path: Path) -> Tuple[str, List[Dict[str, Any]]]:
    if PdfReader is None:
        raise ImportError("pypdf не установлен; установите pypdf>=5.0")
    reader = PdfReader(str(path))
    text_parts: List[str] = []
    structure: List[Dict[str, Any]] = []
    pos = 0

    for page in reader.pages:
        page_text = page.extract_text() or ""
        if not page_text:
            continue
        text_parts.append(page_text)
        lines = page_text.splitlines()
        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            # Эвристика уровней заголовков по нумерации
            if re.match(r"^\d+\s+", stripped):
                level = 1
            elif re.match(r"^\d+\.\d+\s+", stripped):
                level = 2
            elif re.match(r"^\d+\.\d+\.\d+\s+", stripped):
                level = 3
            else:
                level = None
            if level is not None:
                structure.append({
                    "type": "heading",
                    "level": level,
                    "text": stripped,
                    "start": pos,
                    "end": pos + len(stripped)
                })
            pos += len(stripped) + 1
    return "\n".join(text_parts), structure


def _extract_docx(path: Path) -> Tuple[str, List[Dict[str, Any]]]:
    if Document is None:
        raise ImportError("python-docx не установлен; установите python-docx>=1.1")
    doc = Document(str(path))
    text_parts: List[str] = []
    structure: List[Dict[str, Any]] = []
    pos = 0

    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        text_parts.append(text)
        style_name = para.style.name if para.style else ""
        level = None
        if "Heading" in style_name:
            if "Heading 1" in style_name:
                level = 1
            elif "Heading 2" in style_name:
                level = 2
            elif "Heading 3" in style_name:
                level = 3
        else:
            # Эвристика по нумерации
            if re.match(r"^\d+\s+", text):
                level = 1
            elif re.match(r"^\d+\.\d+\s+", text):
                level = 2
            elif re.match(r"^\d+\.\d+\.\d+\s+", text):
                level = 3
        if level is not None:
            structure.append({
                "type": "heading",
                "level": level,
                "text": text,
                "start": pos,
                "end": pos + len(text)
            })
        pos += len(text) + 1
    return "\n".join(text_parts), structure


def extract_text(path: str | Path) -> Dict[str, Any]:
    """Извлечь текст и структуру заголовков из файла.

    Возвращает dict с ключами:
      text: str — объединённый текст
      structure: list[dict] — элементы структуры
      error: str — если возникла ошибка
    """
    path = Path(path)
    if not path.exists():
        return {"error": f"файл не найден: {path}"}

    try:
        if path.suffix.lower() == ".pdf":
            text, structure = _extract_pdf(path)
            return {"text": text, "structure": structure}
        elif path.suffix.lower() in (".docx", ".doc"):
            text, structure = _extract_docx(path)
            return {"text": text, "structure": structure}
        else:
            # .txt
            text = path.read_text(encoding="utf-8")
            structure = []
            pos = 0
            lines = text.splitlines()
            for line in lines:
                stripped = line.strip()
                if not stripped:
                    continue
                if re.match(r"^\d+\s+", stripped):
                    level = 1
                elif re.match(r"^\d+\.\d+\s+", stripped):
                    level = 2
                elif re.match(r"^\d+\.\d+\.\d+\s+", stripped):
                    level = 3
                else:
                    level = None
                if level is not None:
                    structure.append({
                        "type": "heading",
                        "level": level,
                        "text": stripped,
                        "start": pos,
                        "end": pos + len(stripped)
                    })
                pos += len(stripped) + 1
            return {"text": text, "structure": structure}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"ошибка извлечения: {exc}"}


if __name__ == "__main__":
    import json
    import sys

    if len(sys.argv) != 2:
        print("usage: python scripts/extract_text.py <path-to-pdf/docx/txt>")
        raise SystemExit(2)
    result = extract_text(sys.argv[1])
    if "error" in result:
        print(f"error: {result['error']}", file=sys.stderr)
        raise SystemExit(1)
    print(json.dumps(result, ensure_ascii=False, indent=2))
