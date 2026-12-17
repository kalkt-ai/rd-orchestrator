"""Генерация итогового отчёта: PDF (reportlab) и печатный HTML (fallback).

PDF — самодостаточный файл с кириллицей (шрифт Arial/DejaVu), статусом,
баллами, таблицей замечаний и метаданными проверки.
"""

from __future__ import annotations

import html
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

try:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import (KeepTogether, Paragraph, SimpleDocTemplate,
                                    Spacer, Table, TableStyle)
    REPORTLAB_OK = True
except Exception:  # pragma: no cover
    REPORTLAB_OK = False

STATUS_RU = {
    "pass": "Соответствует",
    "pass_with_remarks": "Соответствует с замечаниями",
    "fail": "Не соответствует",
}
STATUS_COLORS = {
    "pass": "#117a2c",
    "pass_with_remarks": "#9a6700",
    "fail": "#b3261e",
}
SEVERITY_RU = {"critical": "критично", "major": "существенно", "minor": "незначительно", "info": "инфо"}


# --- общие данные -------------------------------------------------------------

def _collect(result: Dict[str, Any], file_name: str, provider: str, model: str) -> Dict[str, Any]:
    meta = result.get("meta") or {}
    findings: List[Dict[str, Any]] = result.get("findings") or []
    return {
        "file": file_name or meta.get("report") or "—",
        "generated": datetime.now().strftime("%d.%m.%Y %H:%M"),
        "status": result.get("status", "—"),
        "scores": result.get("scores") or {},
        "findings": findings,
        "partial": bool(result.get("partial")),
        "provider": provider or meta.get("provider") or meta.get("mode") or "dry-run",
        "model": model or meta.get("model") or "—",
        "threshold": meta.get("threshold_used", "—"),
        "weights": meta.get("weights_used") or {},
        "version": meta.get("version", "v1.0"),
    }


# --- HTML ---------------------------------------------------------------------

def report_html(result: Dict[str, Any], file_name: str = "", provider: str = "",
                model: str = "") -> str:
    d = _collect(result, file_name, provider, model)
    status = d["status"]
    color = STATUS_COLORS.get(status, "#444")
    rows = "".join(
        f"<tr><td class='mono'>{html.escape(str(f.get('code', '')))}</td>"
        f"<td>{html.escape(str(f.get('agent', '')))}</td>"
        f"<td>{html.escape(SEVERITY_RU.get(f.get('severity', ''), str(f.get('severity', ''))))}</td>"
        f"<td>{html.escape(str(f.get('message', '')))}</td>"
        f"<td class='quote'>{html.escape(str(f.get('quote', ''))[:200])}</td></tr>"
        for f in d["findings"]
    ) or "<tr><td colspan='5'>Замечаний нет</td></tr>"

    return f"""<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">
<title>Отчёт о проверке — {html.escape(d['file'])}</title>
<style>
@page {{ size: A4; margin: 18mm; }}
body {{ font-family: 'Segoe UI', Arial, sans-serif; color:#1a1a1a; margin:0; padding:24px; }}
h1 {{ font-size:22px; margin:0 0 4px; }}
.sub {{ color:#555; font-size:12px; margin-bottom:18px; }}
.status {{ display:inline-block; color:#fff; background:{color}; padding:6px 14px; border-radius:20px; font-weight:600; }}
table {{ border-collapse:collapse; width:100%; margin-top:14px; font-size:12px; }}
th, td {{ border:1px solid #d8dde3; padding:6px 8px; text-align:left; vertical-align:top; }}
th {{ background:#eef2f6; }}
.mono {{ font-family:Consolas,monospace; white-space:nowrap; }}
.quote {{ font-family:Consolas,monospace; color:#555; font-size:11px; }}
.scores td {{ width:33%; text-align:center; font-size:13px; }}
.scores b {{ font-size:18px; display:block; }}
.meta {{ margin-top:16px; font-size:11px; color:#666; }}
.partial {{ color:#b3261e; font-weight:600; }}
@media print {{ body {{ padding:0; }} .noprint {{ display:none; }} }}
</style></head><body>
<h1>Отчёт о проверке студенческой работы</h1>
<div class="sub">Файл: <b>{html.escape(str(d['file']))}</b> · сформирован {d['generated']} · версия {d['version']}</div>
<div class="status">{html.escape(STATUS_RU.get(status, status))}</div>
{' <span class="partial">· частичный результат</span>' if d['partial'] else ''}
<table class="scores"><tr>
<td>Нормоконтроль (РД)<b>{d['scores'].get('rd', '—')}</b></td>
<td>Логика<b>{d['scores'].get('logic', '—')}</b></td>
<td>Итоговый балл<b>{d['scores'].get('total', '—')}</b></td>
</tr></table>
<table>
<tr><th>Код</th><th>Агент</th><th>Тяжесть</th><th>Замечание</th><th>Цитата</th></tr>
{rows}
</table>
<div class="meta">Провайдер: {html.escape(str(d['provider']))} · модель: {html.escape(str(d['model']))}
· порог: {d['threshold']} · веса: rd {d['weights'].get('rd', '—')} / logic {d['weights'].get('logic', '—')}
<br>Документ сформирован автоматически мультиагентным оркестратором (РД КнАГУ 013-2016 + логика).</div>
</body></html>"""


# --- PDF ----------------------------------------------------------------------

_FONT_CANDIDATES = [
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/segoeuib.ttf"),
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
]


def _register_font() -> tuple[str, str]:
    for regular, bold in _FONT_CANDIDATES:
        if Path(regular).exists() and Path(bold).exists():
            pdfmetrics.registerFont(TTFont("AppFont", regular))
            pdfmetrics.registerFont(TTFont("AppFont-Bold", bold))
            return "AppFont", "AppFont-Bold"
    return "Helvetica", "Helvetica-Bold"


def _esc(text: Any) -> str:
    return html.escape(str(text if text is not None else ""))


def build_pdf(result: Dict[str, Any], out_path: str | Path, file_name: str = "",
              provider: str = "", model: str = "") -> Path:
    """Сформировать PDF-отчёт. Требует reportlab (requirements.txt)."""
    if not REPORTLAB_OK:  # pragma: no cover
        raise RuntimeError("reportlab не установлен; pip install reportlab")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    d = _collect(result, file_name, provider, model)
    status = d["status"]
    font, font_bold = _register_font()

    styles = {
        "h1": ParagraphStyle("h1", fontName=font_bold, fontSize=17, leading=22, spaceAfter=2),
        "sub": ParagraphStyle("sub", fontName=font, fontSize=9, leading=12, textColor=colors.HexColor("#555555")),
        "status": ParagraphStyle("status", fontName=font_bold, fontSize=12, leading=16,
                                 textColor=colors.HexColor(STATUS_COLORS.get(status, "#444444"))),
        "cell": ParagraphStyle("cell", fontName=font, fontSize=8.5, leading=11),
        "cell_b": ParagraphStyle("cell_b", fontName=font_bold, fontSize=8.5, leading=11),
        "quote": ParagraphStyle("quote", fontName=font, fontSize=7.8, leading=10,
                                textColor=colors.HexColor("#555555")),
        "score": ParagraphStyle("score", fontName=font_bold, fontSize=15, leading=18, alignment=1),
        "score_lbl": ParagraphStyle("score_lbl", fontName=font, fontSize=8, leading=10, alignment=1,
                                    textColor=colors.HexColor("#666666")),
        "meta": ParagraphStyle("meta", fontName=font, fontSize=8, leading=11,
                               textColor=colors.HexColor("#666666")),
    }

    story: List[Any] = [
        Paragraph("Отчёт о проверке студенческой работы", styles["h1"]),
        Paragraph(f"Файл: <b>{_esc(d['file'])}</b> · сформирован {d['generated']} · версия {_esc(d['version'])}",
                  styles["sub"]),
        Spacer(1, 8),
        Paragraph(f"Вердикт: {_esc(STATUS_RU.get(status, status))}"
                  + (" · частичный результат" if d["partial"] else ""), styles["status"]),
        Spacer(1, 10),
    ]

    scores = d["scores"]
    score_tbl = Table([
        [Paragraph(str(scores.get("rd", "—")), styles["score"]),
         Paragraph(str(scores.get("logic", "—")), styles["score"]),
         Paragraph(str(scores.get("total", "—")), styles["score"])],
        [Paragraph("Нормоконтроль (РД)", styles["score_lbl"]),
         Paragraph("Логика", styles["score_lbl"]),
         Paragraph("Итоговый балл", styles["score_lbl"])],
    ], colWidths=[56 * mm, 56 * mm, 56 * mm])
    score_tbl.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#d8dde3")),
        ("INNERGRID", (0, 0), (-1, -1), 0.6, colors.HexColor("#d8dde3")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f7f9fb")),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    story += [score_tbl, Spacer(1, 12)]

    head = [Paragraph(f"<b>{h}</b>", styles["cell_b"]) for h in
            ("Код", "Агент", "Тяжесть", "Замечание", "Цитата")]
    rows = [head]
    for f in d["findings"]:
        rows.append([
            Paragraph(_esc(f.get("code", "")), styles["cell"]),
            Paragraph(_esc(f.get("agent", "")), styles["cell"]),
            Paragraph(_esc(SEVERITY_RU.get(f.get("severity", ""), f.get("severity", ""))), styles["cell"]),
            Paragraph(_esc(f.get("message", "")), styles["cell"]),
            Paragraph(_esc(str(f.get("quote", ""))[:200]), styles["quote"]),
        ])
    if len(rows) == 1:
        rows.append([Paragraph("Замечаний нет", styles["cell"]), "", "", "", ""])

    findings_tbl = Table(rows, colWidths=[17 * mm, 15 * mm, 20 * mm, 68 * mm, 48 * mm], repeatRows=1)
    findings_tbl.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#d8dde3")),
        ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e3e6ea")),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2f6")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story += [KeepTogether([Paragraph("<b>Замечания</b>", styles["cell_b"]), Spacer(1, 4), findings_tbl]),
              Spacer(1, 10)]

    weights = d["weights"]
    story.append(Paragraph(
        f"Провайдер: {_esc(d['provider'])} · модель: {_esc(d['model'])} · порог: {_esc(d['threshold'])} "
        f"· веса: rd {weights.get('rd', '—')} / logic {weights.get('logic', '—')}<br/>"
        "Документ сформирован автоматически мультиагентным оркестратором "
        "(РД КнАГУ 013-2016 + логика).", styles["meta"]))

    doc = SimpleDocTemplate(str(out_path), pagesize=A4,
                            leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=16 * mm, bottomMargin=16 * mm,
                            title="Отчёт о проверке", author="rd-orchestrator")
    doc.build(story)
    return out_path


def report_json(result: Dict[str, Any], file_name: str = "", provider: str = "",
                model: str = "") -> str:
    payload = {
        "report": file_name,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "provider": provider or (result.get("meta") or {}).get("provider", "dry-run"),
        "model": model or (result.get("meta") or {}).get("model", ""),
        "result": result,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)
