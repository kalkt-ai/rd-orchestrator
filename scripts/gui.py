#!/usr/bin/env python3
"""GUI для проверки работы системы (v1.0, stdlib only — без новых зависимостей).

Запуск (локально, одна команда):
    python scripts/gui.py            # → http://127.0.0.1:8080 (или порт из --port)
    python scripts/gui.py --port 9090

Что даёт (проверка системы человеком, не кураторский тест):
  - поле «Текст отчёта» (вставить) ИЛИ «Загрузить .txt» (выбрать файл);
  - кнопки «Проверить» (прогон scripts/run.py конвейера: усечение -> агенты ->
    агрегация D4 -> JSON по docs/schema.json), «Сбросить», три пресета:
    good / mid / bad (fixtures/report_*.txt) — быстрая проверка трёх уровней;
  - результат: статус (pass / pass_with_remarks / fail), баллы rd/logic/total,
    флаг partial (отказ агента), список замечаний (код, тяжесть, агент, цитата);
  - сырой JSON под таблицей (для копирования/проверки схемы).

Не входит в scripts/test.sh (куратор гоняет CLI + pytest, GUI ему не нужен).
Не требует сети и LLM-ключей: dry-run конвейер v1.0. Не добавляет зависимостей
(используется только http.server + json + pathlib + subprocess; шаблоны — f-строки).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT_DEFAULT = 8080

PRESETS = {
    "good": "fixtures/report_good.txt",
    "mid": "fixtures/report_mid.txt",
    "bad": "fixtures/report_bad.txt",
}


def run_pipeline(text: str, config: Path = ROOT / "config.yaml") -> dict:
    """Прогнать конвейер через scripts/run.py (та же точка входа, что у куратора).

    Текст передаётся как файл stdin-temp (run.py принимает путь --report);
    возвращаем parsed JSON или {'error': ...} без падения GUI.
    """
    import tempfile

    if not config.exists():
        return {"error": f"config not found: {config}"}
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".txt", encoding="utf-8", delete=False) as tmp:
            tmp.write(text)
            tmp_path = tmp.name
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "run.py"), "--report", tmp_path, "--config", str(config)],
            capture_output=True, text=True, cwd=str(ROOT), timeout=60,
        )
        Path(tmp_path).unlink(missing_ok=True)
        if proc.returncode != 0:
            return {"error": f"run.py exit {proc.returncode}: {proc.stderr[-600:]}"}
        return json.loads(proc.stdout)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"pipeline failed: {exc}"}


def html_page(text: str, result: dict | None, preset: str = "") -> str:
    """Одна страница: форма + пресеты + результат (таблица/JSON). Без внешних CSS/JS."""
    esc_text = (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                .replace('"', "&quot;"))
    preset_opts = "".join(
        f'<option value="{k}" {"selected" if k == preset else ""}>{k}</option>' for k in PRESETS
    )
    r = result or {}
    status = r.get("status", "")
    scores = r.get("scores", {}) or {}
    findings = r.get("findings", []) or []
    partial = r.get("partial", False)
    partial_badge = '<span class="bad">PARTIAL (агент недоступен)</span>' if partial else ""

    rows = ""
    if findings:
        rows = "".join(
            f'<tr><td>{f.get("agent","")}</td><td>{f.get("code","")}</td>'
            f'<td>{f.get("severity","")}</td><td>{f.get("message","")}</td>'
            f'<td class="quote">{(f.get("quote","") or "")[:160]}</td></tr>'
            for f in findings
        )
    else:
        rows = '<tr><td colspan="5">замечаний нет</td></tr>'

    json_block = ""
    if r:
        try:
            json_block = json.dumps(r, ensure_ascii=False, indent=2)
        except Exception:  # noqa: BLE001
            json_block = str(r)
    json_esc = json_block.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    return f"""<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">
<title>rd-orchestrator — проверка отчёта (GUI v1.0)</title>
<style>
body{{font-family:system-ui,Segoe UI,Arial,sans-serif;max-width:960px;margin:24px auto;color:#1a1a1a;background:#f7f8fa;}}
h1{{font-size:20px;margin-bottom:4px;}} .sub{{color:#555;font-size:13px;margin-bottom:16px;}}
.card{{background:#fff;border:1px solid #e3e6ea;border-radius:8px;padding:16px;margin-bottom:14px;}}
textarea{{width:100%;min-height:150px;font-family:Consolas,monospace;font-size:13px;padding:8px;border:1px solid #cdd3da;border-radius:6px;box-sizing:border-box;}}
.row{{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:10px;}}
button{{font-size:13px;padding:7px 14px;border:1px solid #b9c0c9;background:#fff;border-radius:6px;cursor:pointer;}}
button.primary{{background:#1f6feb;border-color:#1f6feb;color:#fff;}} button:hover{{opacity:.85}}
select{{font-size:13px;padding:6px 8px;border:1px solid #cdd3da;border-radius:6px;}}
table{{border-collapse:collapse;width:100%;font-size:13px;}} th,td{{border:1px solid #e3e6ea;padding:6px 8px;text-align:left;vertical-align:top;}}
th{{background:#eef2f6;}} .quote{{font-family:Consolas,monospace;color:#555;font-size:12px;}}
.st-ok{{color:#117a2c;font-weight:600}} .st-remark{{color:#9a6b00;font-weight:600}} .st-fail{{color:#b3261e;font-weight:600}}
.bad{{background:#fdecea;color:#b3261e;border-radius:4px;padding:2px 8px;font-size:12px;}}
pre{{background:#111;color:#e6e6e6;padding:12px;border-radius:6px;overflow:auto;font-size:12px;}}
</style></head><body>
<h1>rd-orchestrator · проверка отчёта</h1>
<div class="sub">GUI v1.0 (dry-run, без LLM-ключей). Прогон через scripts/run.py — та же точка входа, что у куратора. Пресеты: good → pass · mid → pass_with_remarks · bad → fail.</div>

<div class="card">
<form method="post" enctype="multipart/form-data">
<label><b>Текст отчёта</b> (вставьте или выберите пресет / файл)</label><br>
<textarea name="text" placeholder="Вставьте текст отчёта (.txt)…">{esc_text}</textarea>
<div class="row">
<select name="preset"><option value="">— пресет —</option>{preset_opts}</select>
<input type="file" name="file" accept=".txt">
<button type="submit" name="action" value="check" class="primary">Проверить</button>
<button type="submit" name="action" value="reset">Сбросить</button>
</div>
</form>
</div>

{"" if not r else f'''<div class="card">
<div style="font-size:15px;margin-bottom:8px;">
Статус: <span class="{"st-ok" if status=="pass" else "st-remark" if status=="pass_with_remarks" else "st-fail"}">{status or "—"}</span> {partial_badge}
</div>
<table>
<tr><th>агент</th><th>код</th><th>тяжесть</th><th>замечание</th><th>цитата (≤160)</th></tr>
{rows}
</table>
<div style="margin-top:10px;font-size:13px;">
rd: <b>{scores.get("rd","—")}</b> · logic: <b>{scores.get("logic","—")}</b> · total: <b>{scores.get("total","—")}</b>
· порог: {r.get("meta",{}).get("threshold_used","—")} · веса rd/logic: {r.get("meta",{}).get("weights_used",{})}
</div>
</div>
<div class="card"><b>JSON (docs/schema.json)</b><pre>{json_esc}</pre></div>'''}

<div class="card" style="font-size:12px;color:#555;">
Один файл, stdlib only. Не часть scripts/test.sh. Пресеты читают fixtures/report_*.txt.
</div>
</body></html>"""


def handler_factory(args):
    from http.server import BaseHTTPRequestHandler

    class GUIHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *a):  # тихий лог
            pass

        def do_GET(self):  # noqa: N805
            body = html_page("", None).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):  # noqa: N805
            ctype = self.headers.get("content-type", "")
            length = int(self.headers.get("content-length", 0))
            raw = self.rfile.read(length)
            text, preset = "", ""
            try:
                if "multipart/form-data" in ctype:
                    import cgi
                    # boundary из заголовка; разбор вручную (stdlib, без cgi.parse на 3.11+)
                    boundary = ctype.split("boundary=", 1)[1].strip().encode() if "boundary=" in ctype else b""
                    parts = raw.split(b"--" + boundary)
                    for part in parts[1:]:
                        if b"form-data" not in part:
                            continue
                        name_b = b'name="' in part and part.split(b'name="', 1)[1].split(b'"', 1)[0] or b""
                        body_part = part.split(b"\r\n\r\n", 1)[1] if b"\r\n\r\n" in part else b""
                        body_part = body_part.rstrip(b"\r\n--")
                        if name_b == b"text":
                            text = body_part.decode("utf-8", "replace")
                        elif name_b == b"file" and body_part:
                            text = body_part.decode("utf-8", "replace")
                        elif name_b == b"preset":
                            preset = body_part.decode("utf-8", "replace")
                else:
                    qs = urllib.parse.parse_qs(raw.decode("utf-8", "replace"))
                    text = (qs.get("text", [""])[0])
                    preset = qs.get("preset", [""])[0]
            except Exception:  # noqa: BLE001
                text = text or ""

            # пресет подменяет текст (файл/вставка имеют приоритет, если непустые)
            action = ""
            if "action=reset" in raw.decode("utf-8", "replace") or b"action" in raw and b"reset" in raw:
                text, preset = "", ""
            if preset and not text:
                ppath = ROOT / PRESETS.get(preset, "")
                if ppath.exists():
                    text = ppath.read_text(encoding="utf-8")

            result = run_pipeline(text) if text else None
            body = html_page(text, result, preset).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return GUIHandler


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="gui", description="GUI проверки работы системы v1.0 (stdlib only)")
    p.add_argument("--port", type=int, default=PORT_DEFAULT)
    args = p.parse_args(argv)

    from http.server import ThreadingHTTPServer
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), handler_factory(args))
    print(f"GUI v1.0: http://127.0.0.1:{args.port}  (dry-run конвейер, без LLM-ключей; Ctrl+C — выход)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nGUI остановлен.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
