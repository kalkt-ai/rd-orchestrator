#!/usr/bin/env python3
"""Веб-интерфейс rd-orchestrator (v1.0, 2026): загрузка работы → проверка → отчёт.

Запуск:
    python scripts/gui.py                 # http://127.0.0.1:8080
    python scripts/gui.py --port 9090

Сценарий: пользователь выбирает PDF/DOCX/TXT (или вставляет текст), при желании
указывает провайдера/модель/ключ API (GigaChat/Cloud AI), нажимает «Проверить».
Сервер извлекает текст, запускает оркестратор (РД + логика → агрегация D4),
показывает прогресс и результат; отчёт скачивается в PDF или JSON.

Ключ API принимается только этим локальным сервером, в память задачи, на диск не
пишется. Режим dry-run работает без ключей (детерминированные агенты).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

from extract_text import extract_text
from jobs import JobQueue
from orchestrate import orchestrate
from providers import CLOUDRU_BASE_URL, check_key, looks_like_cloudru_key, models_for, provider_choices
from report_pdf import build_pdf, report_html, report_json

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.yaml"
PORT_DEFAULT = 8080

PRESETS = {
    "good": "fixtures/report_good.txt",
    "mid": "fixtures/report_mid.txt",
    "bad": "fixtures/report_bad.txt",
}

QUEUE = JobQueue(max_jobs=50)


def load_config() -> dict:
    with CONFIG_PATH.open(encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


# --- HTML (SPA) ---------------------------------------------------------------

PAGE = """<!DOCTYPE html>
<html lang="ru"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>rd-orchestrator · проверка работы</title>
<style>
:root{
  --bg:#f4f6fb; --card:#ffffff; --ink:#101828; --muted:#667085; --line:#e4e8f0;
  --brand:#3b5bdb; --brand2:#7048e8; --ok:#0f7b3f; --warn:#9a6700; --bad:#b3261e;
  --shadow:0 10px 30px rgba(16,24,40,.08); --radius:16px;
}
@media (prefers-color-scheme: dark){
  :root{ --bg:#0b1020; --card:#141a2e; --ink:#e6e9f2; --muted:#98a2b3; --line:#243049;
         --shadow:0 10px 30px rgba(0,0,0,.35); }
}
*{box-sizing:border-box}
body{margin:0;font-family:'Segoe UI',system-ui,-apple-system,Arial,sans-serif;background:
  radial-gradient(1200px 600px at 10% -10%, rgba(59,91,219,.10), transparent 60%),
  radial-gradient(900px 500px at 110% 10%, rgba(112,72,232,.10), transparent 60%), var(--bg);
  color:var(--ink);min-height:100vh;}
.top{display:flex;align-items:center;justify-content:space-between;padding:18px 28px;max-width:1180px;margin:0 auto;}
.brand{display:flex;align-items:center;gap:10px;font-weight:700;font-size:17px;letter-spacing:.2px}
.logo{width:28px;height:28px;border-radius:9px;background:linear-gradient(135deg,var(--brand),var(--brand2));
  box-shadow:0 6px 16px rgba(59,91,219,.35)}
.tag{font-size:11px;font-weight:600;color:var(--muted);border:1px solid var(--line);border-radius:999px;padding:2px 8px}
.pill{font-size:12px;color:var(--muted);border:1px solid var(--line);background:var(--card);padding:6px 12px;border-radius:999px}
.layout{max-width:1180px;margin:0 auto;padding:6px 28px 48px;display:grid;grid-template-columns:1.05fr .95fr;gap:20px;align-items:start;}
@media (max-width:920px){ .layout{grid-template-columns:1fr;padding:6px 16px 40px} .top{padding:16px} }
.col{display:flex;flex-direction:column;gap:16px;min-width:0}
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);padding:20px;box-shadow:var(--shadow);}
h2{font-size:14px;margin:0 0 14px;color:var(--muted);text-transform:uppercase;letter-spacing:.08em;font-weight:700}
.drop{border:2px dashed var(--line);border-radius:14px;padding:26px 18px;text-align:center;transition:.18s;background:
  linear-gradient(180deg, rgba(59,91,219,.03), transparent)}
.drop.drag{border-color:var(--brand);background:rgba(59,91,219,.08);transform:scale(1.01)}
.drop-icon{font-size:26px;color:var(--brand);margin-bottom:6px}
.hint{font-size:12px;color:var(--muted)}
.link{background:none;border:none;color:var(--brand);cursor:pointer;font:inherit;text-decoration:underline;padding:0}
.file-name{margin-top:8px;font-size:13px;font-weight:600;color:var(--brand);word-break:break-all}
.presets{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:14px}
.chip{font-size:12px;border:1px solid var(--line);background:transparent;color:var(--ink);border-radius:999px;padding:6px 12px;cursor:pointer}
.chip:hover{border-color:var(--brand);color:var(--brand)}
.paste{margin-top:14px} .paste summary{cursor:pointer;font-size:13px;color:var(--muted)}
textarea{width:100%;min-height:120px;margin-top:10px;padding:12px;border:1px solid var(--line);border-radius:12px;
  font-family:Consolas,monospace;font-size:13px;background:var(--bg);color:var(--ink);resize:vertical}
.seg{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px}
.seg button{flex:1 1 30%;min-width:120px;padding:10px 8px;border-radius:12px;border:1px solid var(--line);
  background:transparent;color:var(--ink);cursor:pointer;font-size:12px;font-weight:600}
.seg button.on{background:linear-gradient(135deg,var(--brand),var(--brand2));color:#fff;border-color:transparent;
  box-shadow:0 8px 20px rgba(59,91,219,.30)}
.field{display:block;margin-top:12px}
.field span{display:block;font-size:12px;color:var(--muted);margin-bottom:6px}
.field input{width:100%;padding:11px 12px;border:1px solid var(--line);border-radius:12px;background:var(--bg);
  color:var(--ink);font-size:14px;outline:none}
.field input:focus{border-color:var(--brand);box-shadow:0 0 0 4px rgba(59,91,219,.12)}
.keyrow{display:flex;gap:8px;align-items:stretch} .keyrow input{flex:1;min-width:0}
.keyrow .chip{white-space:nowrap}
.keyres{font-size:12px;margin-top:6px;min-height:16px;line-height:1.45;word-break:break-word}
.keyres.ok{color:var(--ok)} .keyres.bad{color:var(--bad)}
.cta{width:100%;padding:16px;border:none;border-radius:14px;font-size:15px;font-weight:700;color:#fff;cursor:pointer;
  background:linear-gradient(135deg,var(--brand),var(--brand2));box-shadow:0 12px 26px rgba(59,91,219,.35);transition:.18s}
.cta:hover{transform:translateY(-1px)} .cta:disabled{opacity:.55;cursor:not-allowed;transform:none}
.progress{height:10px;border-radius:999px;background:var(--line);overflow:hidden}
.progress > div{height:100%;width:0;border-radius:999px;background:linear-gradient(90deg,var(--brand),var(--brand2));transition:width .35s ease}
.stepper{display:flex;gap:6px;margin:14px 0 8px;flex-wrap:wrap}
.step{flex:1 1 0;min-width:64px;text-align:center;font-size:10.5px;color:var(--muted);padding-top:10px;position:relative}
.step:before{content:'';position:absolute;top:0;left:50%;transform:translateX(-50%);width:10px;height:10px;border-radius:50%;
  background:var(--line);transition:.2s}
.step.on{color:var(--ink);font-weight:600}
.step.on:before{background:var(--brand);box-shadow:0 0 0 4px rgba(59,91,219,.18)}
.stage{font-size:13px;color:var(--muted);margin-top:6px}
.result-head{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.verdict{font-size:19px;font-weight:800}
.v-pass{color:var(--ok)} .v-remark{color:var(--warn)} .v-fail{color:var(--bad)}
.scores{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin:16px 0}
.score{background:var(--bg);border:1px solid var(--line);border-radius:14px;padding:12px;text-align:center}
.score b{display:block;font-size:22px} .score span{font-size:11px;color:var(--muted)}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th,td{border-bottom:1px solid var(--line);padding:8px 6px;text-align:left;vertical-align:top}
th{color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.05em}
.mono{font-family:Consolas,monospace;white-space:nowrap}
.quote{font-family:Consolas,monospace;color:var(--muted);font-size:11px}
.sev{font-size:10.5px;font-weight:700;border-radius:999px;padding:2px 8px;white-space:nowrap}
.sev-critical{background:rgba(179,38,30,.12);color:var(--bad)}
.sev-major{background:rgba(154,103,0,.14);color:var(--warn)}
.sev-minor,.sev-info{background:rgba(59,91,219,.12);color:var(--brand)}
.actions{display:flex;gap:10px;flex-wrap:wrap;margin-top:16px}
.btn{display:inline-flex;align-items:center;gap:8px;padding:10px 16px;border-radius:12px;border:1px solid var(--line);
  background:var(--card);color:var(--ink);text-decoration:none;font-size:13px;font-weight:600}
.btn:hover{border-color:var(--brand);color:var(--brand)}
.btn.primary{background:linear-gradient(135deg,var(--brand),var(--brand2));color:#fff;border:none}
.meta{margin-top:14px;font-size:11.5px;color:var(--muted);line-height:1.6}
.warnbox{margin-top:12px;font-size:12px;color:var(--warn);background:rgba(154,103,0,.10);border:1px solid rgba(154,103,0,.25);
  border-radius:12px;padding:10px 12px}
.empty{text-align:center;color:var(--muted);padding:44px 20px}
.empty-art{width:56px;height:56px;margin:0 auto 14px;border-radius:50%;display:flex;align-items:center;justify-content:center;
  font-size:26px;color:var(--brand);background:rgba(59,91,219,.10)}
.err{color:var(--bad);font-size:13px;margin-top:10px}
.footer{max-width:1180px;margin:0 auto;padding:0 28px 28px;color:var(--muted);font-size:11.5px}
@media (max-width:560px){ .scores{grid-template-columns:1fr} table{display:block;overflow-x:auto;white-space:nowrap} }
</style></head><body>
<header class="top">
  <div class="brand"><span class="logo"></span> rd-orchestrator <span class="tag">v1.0</span></div>
  <div class="pill" id="health">проверка доступности…</div>
</header>
<main class="layout">
  <section class="col">
    <div class="card">
      <h2>1 · Работа</h2>
      <div class="drop" id="drop">
        <input type="file" id="file" hidden accept=".pdf,.docx,.doc,.txt">
        <div class="drop-icon">⇪</div>
        <div><b id="dropTitle">Перетащите файл сюда</b></div>
        <div class="hint">PDF, DOCX или TXT · или <button class="link" id="pick">выберите файл</button></div>
        <div class="file-name" id="fileName"></div>
      </div>
      <div class="presets">
        <span class="hint">Примеры:</span>
        <button class="chip" data-preset="good">good → pass</button>
        <button class="chip" data-preset="mid">mid → замечания</button>
        <button class="chip" data-preset="bad">bad → fail</button>
      </div>
      <details class="paste"><summary>или вставьте текст вручную</summary>
        <textarea id="text" placeholder="Вставьте текст отчёта…"></textarea>
      </details>
    </div>

    <div class="card">
      <h2>2 · Модель</h2>
      <div class="seg" id="providers"></div>
      <label class="field"><span>Модель</span>
        <input id="model" list="models" placeholder="GigaChat">
        <datalist id="models"></datalist>
      </label>
      <label class="field"><span>Ключ API</span>
        <div class="keyrow">
          <input id="key" type="password" autocomplete="off" placeholder="ключ авторизации GigaChat (Base64)">
          <button type="button" class="chip" id="testKey">Проверить ключ</button>
        </div>
        <div class="keyres" id="keyRes"></div>
      </label>
      <div class="hint" id="keyHint">Ключ передаётся только локальному серверу и не сохраняется на диск.</div>
    </div>

    <button class="cta" id="run">Проверить работу</button>
  </section>

  <section class="col">
    <div class="card" id="progressCard" hidden>
      <h2>Проверка</h2>
      <div class="progress"><div id="bar"></div></div>
      <div class="stepper" id="stepper"></div>
      <div class="stage" id="stage">Подготовка…</div>
      <div class="err" id="err" hidden></div>
    </div>

    <div class="card" id="resultCard" hidden>
      <div class="result-head">
        <div class="verdict" id="verdict">—</div>
        <div class="hint" id="partial"></div>
      </div>
      <div class="scores">
        <div class="score"><b id="sRd">—</b><span>Нормоконтроль (РД)</span></div>
        <div class="score"><b id="sLogic">—</b><span>Логика</span></div>
        <div class="score"><b id="sTotal">—</b><span>Итоговый балл</span></div>
      </div>
      <table><thead><tr><th>Код</th><th>Агент</th><th>Тяжесть</th><th>Замечание</th><th>Цитата</th></tr></thead>
        <tbody id="findings"></tbody></table>
      <div class="warnbox" id="warn" hidden></div>
      <div class="actions">
        <a class="btn primary" id="dlPdf" href="#" download>Скачать PDF</a>
        <a class="btn" id="dlJson" href="#" download>Скачать JSON</a>
        <a class="btn" id="dlHtml" href="#" download>HTML для печати</a>
      </div>
      <div class="meta" id="meta"></div>
    </div>

    <div class="card empty" id="empty">
      <div class="empty-art">✓</div>
      <div>Загрузите работу и нажмите «Проверить» — вердикт, баллы и замечания появятся здесь.</div>
    </div>
  </section>
</main>
<div class="footer">rd-orchestrator v1.0 · нормоконтроль по РД КнАГУ 013-2016 + проверка логики · отчёты формируются локально</div>
<script>
(function(){
  var state = {file:null, text:'', provider:'dry-run', models:{}, running:false, jobId:null, timer:null};
  var STAGES = [['Извлечение',14],['РД',40],['Логика',70],['Агрегация',85],['Отчёт',95]];
  var el = function(id){return document.getElementById(id)};
  function esc(s){return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;')}
  function setHealth(txt, ok){ el('health').textContent = txt; el('health').style.color = ok ? '' : 'var(--warn)'; }

  // здоровье сервера
  fetch('/api/health').then(function(r){return r.json()}).then(function(d){
    setHealth('сервер онлайн · задач: ' + d.jobs, true);
  }).catch(function(){ setHealth('сервер недоступен', false); });

  // провайдеры
  fetch('/api/config').then(function(r){return r.json()}).then(function(d){
    state.models = d.models || {};
    var wrap = el('providers'); wrap.innerHTML = '';
    (d.providers||[]).forEach(function(p){
      var b = document.createElement('button');
      b.type='button'; b.textContent = p.label; b.dataset.id = p.id;
      b.onclick = function(){ selectProvider(p.id); };
      wrap.appendChild(b);
    });
    selectProvider(localStorage.getItem('rd_provider') || d.default_provider || 'dry-run');
    if (d.server_key) el('keyHint').textContent = 'Ключ уже задан на сервере (CLOUD_AI_API_KEY). Можно оставить поле пустым.';
  });

  function selectProvider(id){
    state.provider = id;
    localStorage.setItem('rd_provider', id);
    Array.prototype.forEach.call(document.querySelectorAll('#providers button'), function(b){
      b.classList.toggle('on', b.dataset.id === id);
    });
    var list = state.models[id] || [];
    el('models').innerHTML = list.map(function(m){return '<option value="'+esc(m)+'">'}).join('');
    el('model').value = localStorage.getItem('rd_model_'+id) || (list[0]||'');
    el('key').disabled = (id === 'dry-run');
    el('testKey').disabled = (id === 'dry-run');
    el('keyRes').textContent = ''; el('keyRes').className = 'keyres';
    var hints = {
      'dry-run': 'Оффлайн-режим: ключ не нужен, проверка детерминированная.',
      'cloudru': 'API-ключ Cloud.ru Foundation Models (Key Secret вида base64.hex) из раздела Foundation Models → API-ключи. Модели GigaChat доступны как GigaChat/GigaChat-4-708B-A41 и др. На диск не сохраняется.',
      'gigachat': 'Ключ авторизации GigaChat — строка Base64 (client_id:client_secret) из личного кабинета GigaChat API. Ключ Cloud.ru (вида base64.hex) тоже подойдёт — провайдер переключится сам.',
      'openai': 'API-ключ OpenAI-совместимого провайдера (base_url задаётся в config.yaml). На диск не сохраняется.'
    };
    el('keyHint').textContent = hints[id] || hints['gigachat'];
    el('key').placeholder = (id === 'cloudru') ? 'API-ключ Cloud.ru (base64.hex)' : 'ключ авторизации GigaChat (Base64)';
  }
  function isCloudRuKey(k){
    return /^[A-Za-z0-9+/=_-]{16,}\\.[0-9a-fA-F]{16,}$/.test(String(k||'').replace(/\\s+/g,''));
  }
  el('model').addEventListener('change', function(){
    localStorage.setItem('rd_model_'+state.provider, el('model').value);
  });
  el('key').addEventListener('input', function(){
    el('keyRes').textContent=''; el('keyRes').className='keyres';
    var v = el('key').value.trim();
    if (isCloudRuKey(v) && state.provider !== 'cloudru' && state.provider !== 'dry-run'){
      selectProvider('cloudru');
      el('key').value = v;
      el('keyRes').className='keyres ok';
      el('keyRes').textContent='Ключ формата Cloud.ru — выбран провайдер Cloud.ru (Foundation Models).';
    }
  });
  el('testKey').onclick = function(){
    var res = el('keyRes');
    if (state.provider === 'dry-run'){ res.className='keyres'; res.textContent='Оффлайн-режим: ключ не требуется.'; return; }
    var key = el('key').value.trim();
    if (!key){ res.className='keyres bad'; res.textContent='Вставьте ключ API в поле выше.'; return; }
    res.className='keyres'; res.textContent='Проверяю ключ…';
    fetch('/api/test-key', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({provider: state.provider, model: el('model').value.trim(), api_key: key})})
      .then(function(r){ return r.json().then(function(d){ if(!r.ok) throw new Error(d.error||('HTTP '+r.status)); return d; }); })
      .then(function(d){ res.className='keyres ok'; res.textContent='✓ ' + d.detail; })
      .catch(function(e){ res.className='keyres bad'; res.textContent='✗ ' + e.message; });
  };

  // файл
  var drop = el('drop'), fileInput = el('file');
  el('pick').onclick = function(e){ e.preventDefault(); fileInput.click(); };
  drop.addEventListener('click', function(e){ if(e.target===drop||e.target.id==='dropTitle') fileInput.click(); });
  drop.addEventListener('dragover', function(e){ e.preventDefault(); drop.classList.add('drag'); });
  drop.addEventListener('dragleave', function(){ drop.classList.remove('drag'); });
  drop.addEventListener('drop', function(e){
    e.preventDefault(); drop.classList.remove('drag');
    if (e.dataTransfer.files && e.dataTransfer.files.length) setFile(e.dataTransfer.files[0]);
  });
  fileInput.addEventListener('change', function(){ if (fileInput.files.length) setFile(fileInput.files[0]); });
  function setFile(f){
    state.file = f; el('fileName').textContent = f.name + ' · ' + Math.round(f.size/1024) + ' КБ';
    el('text').value = ''; state.text = '';
  }

  // пресеты
  Array.prototype.forEach.call(document.querySelectorAll('[data-preset]'), function(b){
    b.onclick = function(){
      var name = b.dataset.preset;
      fetch('/api/preset/'+name).then(function(r){return r.text()}).then(function(t){
        el('text').value = t; state.text = t; state.file = null; fileInput.value='';
        el('fileName').textContent = 'пример: ' + name;
        el('text').parentElement.open = true;
      });
    };
  });

  // запуск
  el('run').onclick = function(){
    if (state.running) return;
    var text = el('text').value.trim();
    if (!state.file && !text){ showError('Выберите файл работы или вставьте текст.'); return; }
    var fd = new FormData();
    if (state.file) fd.append('file', state.file, state.file.name);
    else fd.append('text', text);
    fd.append('provider', state.provider);
    fd.append('model', el('model').value.trim());
    fd.append('api_key', el('key').value.trim());

    state.running = true;
    el('run').disabled = true; el('run').textContent = 'Проверяем…';
    el('empty').hidden = true; el('resultCard').hidden = true;
    el('progressCard').hidden = false; el('err').hidden = true;
    el('bar').style.width = '2%'; el('stage').textContent = 'Отправка…';
    renderStepper(0);

    fetch('/api/check', {method:'POST', body: fd})
      .then(function(r){ return r.json().then(function(d){ if(!r.ok) throw new Error(d.error||('HTTP '+r.status)); return d; }); })
      .then(function(d){ state.jobId = d.job_id; poll(); })
      .catch(function(e){ finishError(e.message); });
  };

  function renderStepper(progress){
    var html = '';
    STAGES.forEach(function(s){
      html += '<div class="step'+(progress >= s[1] ? ' on' : '')+'">'+s[0]+'</div>';
    });
    el('stepper').innerHTML = html;
  }

  function poll(){
    if (!state.jobId) return;
    fetch('/api/job/'+state.jobId).then(function(r){return r.json()}).then(function(j){
      var p = j.progress || 0;
      el('bar').style.width = Math.max(2,p) + '%';
      el('stage').textContent = j.stage || '…';
      renderStepper(p);
      if (j.state === 'done'){
        state.running = false; el('run').disabled = false; el('run').textContent = 'Проверить работу';
        el('progressCard').hidden = true;
        renderResult(j.result);
      } else if (j.state === 'error'){
        finishError(j.error || 'неизвестная ошибка');
      } else {
        state.timer = setTimeout(poll, 600);
      }
    }).catch(function(e){ finishError(e.message); });
  }

  function finishError(msg){
    state.running = false; el('run').disabled = false; el('run').textContent = 'Проверить работу';
    el('progressCard').hidden = false;
    el('err').hidden = false; el('err').textContent = 'Ошибка: ' + msg;
    el('stage').textContent = 'Проверка не выполнена';
  }
  function showError(msg){
    el('progressCard').hidden = false; el('err').hidden = false; el('err').textContent = msg;
    el('stage').textContent = 'Ожидание данных';
  }

  var STATUS = {pass:'Соответствует', pass_with_remarks:'Соответствует с замечаниями', fail:'Не соответствует'};
  var SEV = {critical:'критично', major:'существенно', minor:'незначительно', info:'инфо'};

  function renderResult(payload){
    var r = payload.result || {};
    var m = r.meta || {};
    var cls = r.status === 'pass' ? 'v-pass' : (r.status === 'pass_with_remarks' ? 'v-remark' : 'v-fail');
    el('verdict').className = 'verdict ' + cls;
    el('verdict').textContent = STATUS[r.status] || r.status || '—';
    el('partial').textContent = r.partial ? 'частичный результат' : '';
    var s = r.scores || {};
    el('sRd').textContent = s.rd != null ? s.rd : '—';
    el('sLogic').textContent = s.logic != null ? s.logic : '—';
    el('sTotal').textContent = s.total != null ? s.total : '—';

    var rows = '';
    (r.findings || []).forEach(function(f){
      rows += '<tr><td class="mono">'+esc(f.code)+'</td><td>'+esc(f.agent)+'</td>'+
              '<td><span class="sev sev-'+esc(f.severity||'info')+'">'+esc(SEV[f.severity]||f.severity||'')+'</span></td>'+
              '<td>'+esc(f.message)+'</td><td class="quote">'+esc((f.quote||'').slice(0,160))+'</td></tr>';
    });
    if (!rows) rows = '<tr><td colspan="5" style="color:var(--muted)">Замечаний нет</td></tr>';
    el('findings').innerHTML = rows;

    var errs = m.cloud_errors || [];
    if (errs.length){
      el('warn').hidden = false;
      el('warn').textContent = 'Модель недоступна, применены оффлайн-эвристики: ' + errs.join('; ');
    } else { el('warn').hidden = true; }

    var w = m.weights_used || {};
    el('meta').innerHTML = 'Провайдер: <b>'+esc(payload.provider||m.provider||m.mode)+'</b> · модель: <b>'+
      esc(payload.model||m.model||'—')+'</b> · порог: '+esc(m.threshold_used)+' · веса: rd '+esc(w.rd)+
      ' / logic '+esc(w.logic)+'<br>Файл: '+esc(payload.file||m.report)+' · символов: '+esc(m.text_chars)+
      ' · заголовков найдено: '+esc(m.structure_headings);

    el('dlPdf').href = '/api/job/'+state.jobId+'/report.pdf';
    el('dlJson').href = '/api/job/'+state.jobId+'/report.json';
    el('dlHtml').href = '/api/job/'+state.jobId+'/report.html';
    el('resultCard').hidden = false;
    el('resultCard').scrollIntoView({behavior:'smooth', block:'start'});
  }
})();
</script>
</body></html>
"""


# --- multipart ----------------------------------------------------------------

def parse_multipart(raw: bytes, content_type: str) -> dict:
    """Разобрать multipart/form-data в {name: (filename, bytes)}."""
    fields: dict = {}
    if "boundary=" not in content_type:
        return fields
    boundary = content_type.split("boundary=", 1)[1].strip().strip('"').encode()
    for part in raw.split(b"--" + boundary):
        if b"Content-Disposition" not in part:
            continue
        head, _, body = part.partition(b"\r\n\r\n")
        if not _:
            continue
        body = body.rstrip(b"\r\n--")
        name_m = re.search(rb'name="([^"]*)"', head)
        file_m = re.search(rb'filename="([^"]*)"', head)
        if not name_m:
            continue
        name = name_m.group(1).decode("utf-8", "replace")
        filename = file_m.group(1).decode("utf-8", "replace") if file_m else None
        fields[name] = (filename, body)
    return fields


def text_field(fields: dict, name: str, default: str = "") -> str:
    item = fields.get(name)
    if not item:
        return default
    return item[1].decode("utf-8", "replace")


# --- задача проверки ----------------------------------------------------------

def make_job(body_text: str, upload_path: str | None, file_name: str,
             provider: str, model: str, api_key: str):
    """Собрать функцию задачи: извлечение -> оркестратор -> отчёт."""

    def job(progress):
        progress("Извлечение текста", 8)
        text = body_text
        structure = []
        if upload_path:
            extracted = extract_text(Path(upload_path))
            if "error" in extracted:
                raise RuntimeError(extracted["error"])
            text = extracted.get("text", "")
            structure = extracted.get("structure", [])
        if not text.strip():
            raise RuntimeError("текст работы пуст (не удалось извлечь содержимое)")

        cfg = load_config()
        cloud = dict(cfg.get("cloud_ai") or {})
        actual_provider = provider
        if provider in ("gigachat", "cloud_ai"):
            if looks_like_cloudru_key(api_key):
                # ключ формата Cloud.ru (base64.hex): это Foundation Models, не OAuth GigaChat
                actual_provider = "cloudru"
                cloud["provider"] = "cloudru"
                cloud["base_url"] = CLOUDRU_BASE_URL
            else:
                cloud["provider"] = "gigachat"
        elif provider in ("cloudru", "cloud_ru"):
            actual_provider = "cloudru"
            cloud["provider"] = "cloudru"
            cloud["base_url"] = CLOUDRU_BASE_URL
        elif provider == "openai":
            cloud["provider"] = "openai"
        cfg["provider"] = actual_provider
        if model:
            cloud["model"] = model
        if api_key:
            cloud["api_key"] = api_key
        cfg["cloud_ai"] = cloud
        cfg["mode"] = "dry-run" if provider == "dry-run" else "cloud_ai"

        def stage(label, pct):
            progress(label, 10 + int(pct * 0.8))

        result = orchestrate(text, cfg, report_path=file_name,
                             on_stage=stage, api_key=api_key or None)
        result.setdefault("meta", {})["text_chars"] = len(text)
        result["meta"]["structure_headings"] = len(structure)
        progress("Формирование отчёта", 95)
        model_used = str((result.get("meta") or {}).get("model") or cloud.get("model", ""))
        return {"result": result, "file": file_name,
                "provider": actual_provider, "model": model_used}

    return job


# --- HTTP ---------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "rd-orchestrator/1.0"

    def log_message(self, fmt, *args):  # тихий лог
        pass

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload: dict) -> None:
        self._send(code, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def do_GET(self):  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
            self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/api/health":
            self._json(200, {"ok": True, "version": "v1.0", **QUEUE.stats()})
            return
        if path == "/api/config":
            cfg = load_config()
            default = str(cfg.get("provider") or "dry-run")
            if default not in ("dry-run", "cloudru", "gigachat", "openai"):
                default = "dry-run"
            self._json(200, {
                "providers": provider_choices(),
                "models": {p: models_for(p) for p in ("dry-run", "cloudru", "gigachat", "openai")},
                "default_provider": default,
                "server_key": bool(os.getenv("CLOUD_AI_API_KEY")),
            })
            return
        if path.startswith("/api/preset/"):
            name = path.rsplit("/", 1)[-1]
            rel = PRESETS.get(name)
            if not rel:
                self._json(404, {"error": "unknown preset"})
                return
            file = ROOT / rel
            if not file.exists():
                self._json(404, {"error": "preset file missing"})
                return
            self._send(200, file.read_bytes(), "text/plain; charset=utf-8")
            return
        if path.startswith("/api/job/"):
            parts = [p for p in path.split("/") if p]
            job_id = parts[2] if len(parts) > 2 else ""
            job = QUEUE.get(job_id)
            if not job:
                self._json(404, {"error": "job not found"})
                return
            if len(parts) == 3:
                self._json(200, job)
                return
            action = parts[3]
            if job["state"] != "done" or not job.get("result"):
                self._json(409, {"error": "job is not finished"})
                return
            payload = job["result"]
            result = payload["result"]
            fname = payload.get("file") or "report.txt"
            base = re.sub(r"[^\w\-.]+", "_", Path(fname).stem)[:60] or "report"
            if action == "report.json":
                body = report_json(result, fname, payload.get("provider", ""), payload.get("model", ""))
                self._send(200, body.encode("utf-8"), "application/json; charset=utf-8",
                           {"Content-Disposition": f"attachment; filename*=UTF-8''{base}.json"})
                return
            if action == "report.html":
                body = report_html(result, fname, payload.get("provider", ""), payload.get("model", ""))
                self._send(200, body.encode("utf-8"), "text/html; charset=utf-8")
                return
            if action == "report.pdf":
                try:
                    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                        out = Path(tmp.name)
                    build_pdf(result, out, fname, payload.get("provider", ""), payload.get("model", ""))
                    data = out.read_bytes()
                    out.unlink(missing_ok=True)
                    self._send(200, data, "application/pdf",
                               {"Content-Disposition": f"attachment; filename*=UTF-8''{base}.pdf"})
                except Exception:  # noqa: BLE001 — fallback: печатный HTML
                    body = report_html(result, fname, payload.get("provider", ""), payload.get("model", ""))
                    self._send(200, body.encode("utf-8"), "text/html; charset=utf-8")
                return
            self._json(404, {"error": "unknown report format"})
            return

        self._json(404, {"error": "not found"})

    def _test_key(self, raw: bytes, ctype: str) -> None:
        provider, model, api_key = "gigachat", "", ""
        try:
            data = json.loads(raw.decode("utf-8", "replace") or "{}")
            provider = str(data.get("provider") or "gigachat")
            model = str(data.get("model") or "")
            api_key = str(data.get("api_key") or "")
        except Exception:  # noqa: BLE001
            qs = urllib.parse.parse_qs(raw.decode("utf-8", "replace"))
            provider = qs.get("provider", ["gigachat"])[0]
            model = qs.get("model", [""])[0]
            api_key = qs.get("api_key", [""])[0]
        if provider == "dry-run":
            self._json(200, {"ok": True, "detail": "оффлайн-режим: ключ не требуется"})
            return
        if provider not in ("gigachat", "cloud_ai", "cloudru", "openai"):
            self._json(400, {"ok": False, "error": f"неизвестный провайдер: {provider}"})
            return
        cfg = load_config()
        cloud = dict(cfg.get("cloud_ai") or {})
        if provider in ("cloudru", "cloud_ru") or (
                provider in ("gigachat", "cloud_ai") and looks_like_cloudru_key(api_key)):
            cloud["provider"] = "cloudru"
            cloud["base_url"] = CLOUDRU_BASE_URL
        elif provider in ("gigachat", "cloud_ai"):
            cloud["provider"] = "gigachat"
        else:
            cloud["provider"] = "openai"
        if model:
            cloud["model"] = model
        if api_key:
            cloud["api_key"] = api_key
        try:
            detail = check_key(cloud)
            self._json(200, {"ok": True, "detail": detail})
        except Exception as exc:  # noqa: BLE001
            self._json(400, {"ok": False, "error": str(exc)})

    def do_POST(self):  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        length = int(self.headers.get("content-length", 0))
        raw = self.rfile.read(length)
        ctype = self.headers.get("content-type", "")
        if parsed.path == "/api/test-key":
            try:
                self._test_key(raw, ctype)
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"ok": False, "error": str(exc)})
            return
        if parsed.path != "/api/check":
            self._json(404, {"error": "not found"})
            return


        try:
            if "multipart/form-data" in ctype:
                fields = parse_multipart(raw, ctype)
                text = text_field(fields, "text")
                provider = text_field(fields, "provider", "dry-run") or "dry-run"
                model = text_field(fields, "model")
                api_key = text_field(fields, "api_key")
                upload = fields.get("file")
                file_name, upload_path = "", None
                if upload and upload[1]:
                    file_name = upload[0] or "upload.txt"
                    suffix = Path(file_name).suffix.lower() or ".txt"
                    if suffix not in (".pdf", ".docx", ".doc", ".txt"):
                        self._json(400, {"error": f"неподдерживаемый формат: {suffix}"})
                        return
                    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
                        tmp.write(upload[1])
                        upload_path = tmp.name
            else:
                qs = urllib.parse.parse_qs(raw.decode("utf-8", "replace"))
                text = qs.get("text", [""])[0]
                provider = qs.get("provider", ["dry-run"])[0] or "dry-run"
                model = qs.get("model", [""])[0]
                api_key = qs.get("api_key", [""])[0]
                file_name, upload_path = "", None

            if not text.strip() and not upload_path:
                self._json(400, {"error": "нужен файл или текст работы"})
                return
            if provider not in ("dry-run", "gigachat", "cloud_ai", "cloudru", "openai"):
                self._json(400, {"error": f"неизвестный провайдер: {provider}"})
                return

            job_fn = make_job(text, upload_path, file_name, provider, model, api_key)
            job_id = QUEUE.submit(job_fn, meta={"file": file_name, "provider": provider})
            self._json(200, {"job_id": job_id})
        except Exception as exc:  # noqa: BLE001
            self._json(500, {"error": str(exc)})


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="gui", description="Веб-интерфейс rd-orchestrator")
    parser.add_argument("--port", type=int, default=PORT_DEFAULT)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args(argv)

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"rd-orchestrator GUI: http://{args.host}:{args.port}  (dry-run / Cloud.ru / GigaChat / OpenAI; Ctrl+C — выход)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлено.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
