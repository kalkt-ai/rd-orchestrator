"""Генерация итогового отчёта: PDF (reportlab) и печатный HTML (fallback).

Отчёт v1.1 показывает каждое замечание как «якорь + правило»:
  * код и тяжесть замечания;
  * пункт РД КнАГУ 013-2016 (или критерий логики);
  * где в работе нарушение: строка, раздел, дословная цитата (якорь);
  * формулировку требования из чек-листа и как исправить;
  * таблицу проверенных пунктов (ok/defect) и метаданные проверки
    (провайдер, модель, кэш, перепроверка).
"""

from __future__ import annotations

import html
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

import rd_rules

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
SEVERITY_COLORS = {
    "critical": "#b3261e", "major": "#9a6700", "minor": "#3b5bdb", "info": "#667085",
}
CHECK_STATUS_RU = {
    "ok": "выполнено", "defect": "нарушение", "not_applicable": "не применимо",
    "pass": "выполнено", "fail": "нарушение",
}


# --- общие данные -------------------------------------------------------------

def _collect(result: Dict[str, Any], file_name: str, provider: str, model: str) -> Dict[str, Any]:
    meta = result.get("meta") or {}
    findings: List[Dict[str, Any]] = result.get("findings") or []
    checks = meta.get("checks") if isinstance(meta.get("checks"), dict) else {}
    return {
        "file": file_name or meta.get("report") or "—",
        "generated": datetime.now().strftime("%d.%m.%Y %H:%M"),
        "status": result.get("status", "—"),
        "scores": result.get("scores") or {},
        "findings": findings,
        "checks": checks,
        "partial": bool(result.get("partial")),
        "provider": provider or meta.get("provider") or meta.get("mode") or "dry-run",
        "model": model or meta.get("model") or "—",
        "threshold": meta.get("threshold_used", "—"),
        "weights": meta.get("weights_used") or {},
        "version": meta.get("version", "v1.0"),
        "cache_hits": int(meta.get("cache_hits") or 0),
        "recheck_used": bool(meta.get("recheck_used")),
    }


def _rule_clause(f: Dict[str, Any]) -> str:
    rule = f.get("rule") if isinstance(f.get("rule"), dict) else {}
    if rule.get("clause"):
        return f"п. {rule['clause']} РД КнАГУ 013-2016"
    if f.get("agent") == "logic":
        return "критерии логики"
    return "—"


def _rule_requirement(f: Dict[str, Any]) -> str:
    rule = f.get("rule") if isinstance(f.get("rule"), dict) else {}
    return str(rule.get("requirement") or "")


def _anchor_text(f: Dict[str, Any]) -> str:
    anchor = f.get("anchor")
    if not isinstance(anchor, dict):
        return "—"
    return rd_rules.anchor_label(anchor)


def _verified_text(f: Dict[str, Any]) -> str:
    if "verified" not in f:
        return ""
    return "цитата подтверждена в тексте" if f.get("verified") else "цитата не найдена в тексте"


def _iter_checks(d: Dict[str, Any]):
    for agent in ("rd", "logic"):
        for item in (d.get("checks") or {}).get(agent, []) or []:
            yield agent, item


# --- HTML ---------------------------------------------------------------------

def report_html(result: Dict[str, Any], file_name: str = "", provider: str = "",
                model: str = "") -> str:
    d = _collect(result, file_name, provider, model)
    status = d["status"]
    color = STATUS_COLORS.get(status, "#444")

    blocks = []
    for f in d["findings"]:
        sev = str(f.get("severity") or "info")
        sev_color = SEVERITY_COLORS.get(sev, "#667085")
        rule = f.get("rule") if isinstance(f.get("rule"), dict) else {}
        requirement = _rule_requirement(f)
        fix = str(f.get("recommendation") or "")
        quote = str(f.get("quote") or "")
        anchor = f.get("anchor") if isinstance(f.get("anchor"), dict) else {}
        verified = _verified_text(f)
        verified_cls = "ok" if f.get("verified") else "warn"
        parts = [
            f"<div class='finding' style='border-left-color:{sev_color}'>",
            "<div class='f-head'>"
            f"<span class='code'>{html.escape(str(f.get('code', '')))}</span>"
            f"<span class='sev' style='background:{sev_color}'>{html.escape(SEVERITY_RU.get(sev, sev))}</span>"
            f"<span class='rule'>{html.escape(_rule_clause(f))}</span>"
            f"<span class='agent'>{html.escape(str(f.get('agent', '')))}</span>"
            + (f"<span class='verified {verified_cls}'>{html.escape(verified)}</span>" if verified else "")
            + "</div>",
            f"<div class='f-msg'>{html.escape(str(f.get('message', '')))}</div>",
        ]
        if quote:
            parts.append(f"<div class='f-quote'>Цитата: «{html.escape(quote[:300])}»</div>")
        parts.append(f"<div class='f-anchor'><b>Где в работе:</b> {html.escape(_anchor_text(f))}"
                     + (f" · колонка {anchor.get('column')}" if anchor.get("found") else "")
                     + "</div>")
        if requirement:
            parts.append(f"<div class='f-req'><b>Требование РД ({html.escape(_rule_clause(f))}):</b> "
                         f"{html.escape(requirement)}</div>")
        if fix:
            parts.append(f"<div class='f-fix'><b>Как исправить:</b> {html.escape(fix)}</div>")
        parts.append("</div>")
        blocks.append("".join(parts))
    if not blocks:
        blocks.append("<div class='nofind'>Замечаний нет</div>")

    check_rows = []
    for agent, item in _iter_checks(d):
        st = str(item.get("status") or "")
        rule = item.get("rule") if isinstance(item.get("rule"), dict) else {}
        clause = f"п. {rule.get('clause')}" if rule.get("clause") else "—"
        check_rows.append(
            "<tr>"
            f"<td class='mono'>{html.escape(str(item.get('code', '')))}</td>"
            f"<td>{html.escape(agent)}</td>"
            f"<td class='st-{html.escape(st)}'>{html.escape(CHECK_STATUS_RU.get(st, st))}</td>"
            f"<td>{html.escape(clause)}</td>"
            f"<td>{html.escape(str(item.get('message', '')))}</td>"
            "</tr>"
        )
    checks_html = ""
    if check_rows:
        checks_html = (
            "<h2>Проверенные пункты</h2><table><tr><th>Код</th><th>Агент</th>"
            "<th>Статус</th><th>Пункт РД</th><th>Результат</th></tr>"
            + "".join(check_rows) + "</table>"
        )

    extra_meta = []
    if d["cache_hits"]:
        extra_meta.append(f"ответов из кэша: {d['cache_hits']}")
    if d["recheck_used"]:
        extra_meta.append("перепроверка замечаний включена")
    extra = (" · " + " · ".join(extra_meta)) if extra_meta else ""

    return f"""<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">
<title>Отчёт о проверке — {html.escape(d['file'])}</title>
<style>
@page {{ size: A4; margin: 18mm; }}
body {{ font-family: 'Segoe UI', Arial, sans-serif; color:#1a1a1a; margin:0; padding:24px; }}
h1 {{ font-size:22px; margin:0 0 4px; }}
h2 {{ font-size:15px; margin:22px 0 8px; }}
.sub {{ color:#555; font-size:12px; margin-bottom:18px; }}
.status {{ display:inline-block; color:#fff; background:{color}; padding:6px 14px; border-radius:20px; font-weight:600; }}
table {{ border-collapse:collapse; width:100%; margin-top:8px; font-size:12px; }}
th, td {{ border:1px solid #d8dde3; padding:6px 8px; text-align:left; vertical-align:top; }}
th {{ background:#eef2f6; }}
.mono {{ font-family:Consolas,monospace; white-space:nowrap; }}
.scores td {{ width:33%; text-align:center; font-size:13px; }}
.scores b {{ font-size:18px; display:block; }}
.finding {{ border:1px solid #d8dde3; border-left:5px solid #667085; border-radius:8px; padding:10px 12px; margin:10px 0; page-break-inside:avoid; }}
.f-head {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-bottom:6px; font-size:11px; }}
.code {{ font-family:Consolas,monospace; font-weight:700; font-size:13px; }}
.sev {{ color:#fff; border-radius:999px; padding:1px 8px; font-size:10px; font-weight:700; }}
.rule {{ font-weight:600; }}
.agent {{ color:#667085; }}
.verified {{ border-radius:999px; padding:1px 8px; font-size:10px; }}
.verified.ok {{ background:#e7f5ec; color:#117a2c; }}
.verified.warn {{ background:#fdeeee; color:#b3261e; }}
.f-msg {{ font-weight:600; margin-bottom:4px; }}
.f-quote {{ font-family:Consolas,monospace; color:#444; font-size:11px; background:#f6f8fa; border-radius:6px; padding:4px 6px; margin:4px 0; }}
.f-anchor {{ font-size:11.5px; margin-top:3px; }}
.f-req {{ font-size:11px; color:#555; margin-top:3px; }}
.f-fix {{ font-size:11.5px; color:#117a2c; margin-top:3px; }}
.nofind {{ color:#117a2c; font-weight:600; padding:8px 0; }}
.st-ok, .st-pass {{ color:#117a2c; font-weight:600; }} .st-defect, .st-fail {{ color:#b3261e; font-weight:600; }}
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
<h2>Замечания</h2>
{''.join(blocks)}
{checks_html}
<div class="meta">Провайдер: {html.escape(str(d['provider']))} · модель: {html.escape(str(d['model']))}
· порог: {d['threshold']} · веса: rd {d['weights'].get('rd', '—')} / logic {d['weights'].get('logic', '—')}{extra}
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


def _finding_card(f: Dict[str, Any], styles: Dict[str, Any], width_mm: float) -> Table:
    sev = str(f.get("severity") or "info")
    sev_color = SEVERITY_COLORS.get(sev, "#667085")
    left = [
        Paragraph(f"<b>{_esc(f.get('code', ''))}</b>", styles["finding_code"]),
        Paragraph(f"<font color='{sev_color}'><b>{_esc(SEVERITY_RU.get(sev, sev))}</b></font>", styles["small"]),
        Paragraph(_esc(_rule_clause(f)), styles["small"]),
    ]
    right = [
        Paragraph(f"<b>{_esc(f.get('message', ''))}</b>", styles["finding_msg"]),
    ]
    quote = str(f.get("quote") or "")
    if quote:
        right.append(Paragraph(f"«{_esc(quote[:300])}»", styles["quote"]))
    anchor_line = f"<b>Где в работе:</b> {_esc(_anchor_text(f))}"
    anchor = f.get("anchor") if isinstance(f.get("anchor"), dict) else {}
    if anchor.get("found"):
        anchor_line += f" · колонка {anchor.get('column')}"
    if "verified" in f:
        anchor_line += (" · цитата подтверждена" if f.get("verified") else " · цитата не найдена")
    right.append(Paragraph(anchor_line, styles["small"]))
    requirement = _rule_requirement(f)
    if requirement:
        right.append(Paragraph(f"<b>Требование РД ({_esc(_rule_clause(f))}):</b> {_esc(requirement)}",
                               styles["requirement"]))
    fix = str(f.get("recommendation") or "")
    if fix:
        right.append(Paragraph(f"<b>Как исправить:</b> {_esc(fix)}", styles["fix"]))
    left_w = 38 * mm
    tbl = Table([[left, right]], colWidths=[left_w, width_mm * mm - left_w])
    tbl.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#d8dde3")),
        ("LINEBEFORE", (0, 0), (0, 0), 2.5, colors.HexColor(sev_color)),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (0, 0), colors.HexColor("#f7f9fb")),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]))
    return tbl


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
    content_w_mm = 174.0  # A4 (210) - 2*18

    styles = {
        "h1": ParagraphStyle("h1", fontName=font_bold, fontSize=17, leading=22, spaceAfter=2),
        "h2": ParagraphStyle("h2", fontName=font_bold, fontSize=12, leading=15, spaceBefore=8, spaceAfter=4),
        "sub": ParagraphStyle("sub", fontName=font, fontSize=9, leading=12, textColor=colors.HexColor("#555555")),
        "status": ParagraphStyle("status", fontName=font_bold, fontSize=12, leading=16,
                                 textColor=colors.HexColor(STATUS_COLORS.get(status, "#444444"))),
        "cell": ParagraphStyle("cell", fontName=font, fontSize=8.5, leading=11),
        "cell_b": ParagraphStyle("cell_b", fontName=font_bold, fontSize=8.5, leading=11),
        "finding_code": ParagraphStyle("finding_code", fontName=font_bold, fontSize=10.5, leading=13),
        "finding_msg": ParagraphStyle("finding_msg", fontName=font_bold, fontSize=9, leading=12),
        "small": ParagraphStyle("small", fontName=font, fontSize=8, leading=10.5,
                                textColor=colors.HexColor("#333333")),
        "requirement": ParagraphStyle("requirement", fontName=font, fontSize=7.8, leading=10,
                                      textColor=colors.HexColor("#555555")),
        "fix": ParagraphStyle("fix", fontName=font, fontSize=8.2, leading=10.5,
                              textColor=colors.HexColor("#117a2c")),
        "quote": ParagraphStyle("quote", fontName=font, fontSize=8, leading=10.5,
                                textColor=colors.HexColor("#444444"), backColor=colors.HexColor("#f4f6f8")),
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
    story += [score_tbl, Paragraph("Замечания", styles["h2"])]

    if d["findings"]:
        cards = []
        for f in d["findings"]:
            cards.append(KeepTogether([_finding_card(f, styles, content_w_mm), Spacer(1, 5)]))
        story.extend(cards)
    else:
        story.append(Paragraph("Замечаний нет.", styles["cell"]))

    check_rows_data = list(_iter_checks(d))
    if check_rows_data:
        story.append(Paragraph("Проверенные пункты", styles["h2"]))
        rows = [[Paragraph(f"<b>{h}</b>", styles["cell_b"]) for h in
                 ("Код", "Агент", "Статус", "Пункт РД", "Результат")]]
        for agent, item in check_rows_data:
            st = str(item.get("status") or "")
            rule = item.get("rule") if isinstance(item.get("rule"), dict) else {}
            clause = f"п. {rule.get('clause')}" if rule.get("clause") else "—"
            rows.append([
                Paragraph(_esc(item.get("code", "")), styles["cell"]),
                Paragraph(_esc(agent), styles["cell"]),
                Paragraph(_esc(CHECK_STATUS_RU.get(st, st)), styles["cell"]),
                Paragraph(_esc(clause), styles["cell"]),
                Paragraph(_esc(str(item.get("message", ""))[:240]), styles["cell"]),
            ])
        checks_tbl = Table(rows, colWidths=[18 * mm, 14 * mm, 22 * mm, 22 * mm, 98 * mm], repeatRows=1)
        checks_tbl.setStyle(TableStyle([
            ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#d8dde3")),
            ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#e3e6ea")),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2f6")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))
        story += [checks_tbl, Spacer(1, 8)]

    weights = d["weights"]
    extra_meta = []
    if d["cache_hits"]:
        extra_meta.append(f"ответов из кэша: {d['cache_hits']}")
    if d["recheck_used"]:
        extra_meta.append("перепроверка замечаний включена")
    extra = (" · " + " · ".join(extra_meta)) if extra_meta else ""
    story.append(Paragraph(
        f"Провайдер: {_esc(d['provider'])} · модель: {_esc(d['model'])} · порог: {_esc(d['threshold'])} "
        f"· веса: rd {weights.get('rd', '—')} / logic {weights.get('logic', '—')}{_esc(extra)}<br/>"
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
