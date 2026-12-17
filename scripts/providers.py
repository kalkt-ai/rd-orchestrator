"""Провайдеры моделей: dry-run (оффлайн), GigaChat (Cloud AI), OpenAI-совместимые.

Единый интерфейс `chat(messages, cfg) -> str` (текст ответа модели).
Ключ API берётся из аргумента (ввод в GUI) или из окружения (.env),
в репозитории не хранится.
"""

from __future__ import annotations

import base64
import json
import os
import time
import uuid
from typing import Any, Dict, List

try:
    import requests
except Exception:  # pragma: no cover
    requests = None

# --- .env (локальные ключи, в git не попадает) --------------------------------

def load_env_file(path=None) -> Dict[str, str]:
    """Прочитать простой KEY=VALUE файл .env и положить в os.environ.

    Уже заданные переменные окружения не перезаписываются. Возвращает
    прочитанные пары. Файла нет — тихо возвращает {}.
    """
    from pathlib import Path

    env_path = Path(path) if path else Path(__file__).resolve().parent.parent / ".env"
    loaded: Dict[str, str] = {}
    if not env_path.exists():
        return loaded
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except OSError:  # pragma: no cover
        return loaded
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.lower().startswith("export "):
            line = line[7:].strip()
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value
            loaded[key] = value
    return loaded


load_env_file()

# --- константы провайдеров ----------------------------------------------------

GIGACHAT_OAUTH = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
GIGACHAT_CHAT = "https://gigachat.devices.sberbank.ru/api/v1/chat/completions"

PROVIDER_LABELS = {
    "dry-run": "dry-run (оффлайн, без ключа)",
    "gigachat": "GigaChat (Cloud AI, Сбер)",
    "openai": "OpenAI-совместимый API",
}

GIGACHAT_MODELS = ["GigaChat", "GigaChat-Pro", "GigaChat-Max"]
OPENAI_MODELS = ["gpt-4o", "gpt-4o-mini", "gpt-4.1", "claude-3-5-sonnet"]

_token_cache: Dict[str, Any] = {"token": None, "expires_at": 0.0}


def provider_choices() -> List[Dict[str, str]]:
    return [{"id": k, "label": v} for k, v in PROVIDER_LABELS.items()]


def models_for(provider: str) -> List[str]:
    if provider == "gigachat":
        return GIGACHAT_MODELS
    if provider == "openai":
        return OPENAI_MODELS
    return ["dry-run"]


# --- разбор JSON-ответа модели ------------------------------------------------

def parse_json_object(text: str) -> Dict[str, Any]:
    """Достать JSON-объект из ответа модели (в т.ч. из ```json ... ```)."""
    if not text:
        raise ValueError("пустой ответ модели")
    s = text.strip()
    if s.startswith("```"):
        s = s.split("```", 2)[1] if s.count("```") >= 2 else s.strip("`")
        if s.lstrip().lower().startswith("json"):
            s = s.lstrip()[4:]
    start, end = s.find("{"), s.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("в ответе модели нет JSON-объекта")
    return json.loads(s[start:end + 1])


# --- GigaChat (OAuth + chat) --------------------------------------------------

def _gigachat_token(auth_key: str, timeout: float = 30) -> str:
    now = time.time()
    if _token_cache["token"] and _token_cache["expires_at"] > now + 60:
        return _token_cache["token"]

    if requests is None:  # pragma: no cover
        raise RuntimeError("requests не установлен; pip install requests")

    # Authorization key может быть уже base64 или в виде client_id:client_secret
    if ":" in auth_key:
        basic = base64.b64encode(auth_key.encode("utf-8")).decode("ascii")
    else:
        basic = auth_key

    headers = {
        "Authorization": f"Basic {basic}",
        "RqUID": str(uuid.uuid4()),
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
    }
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # самоподписанный корневой сертификат Минцифры
        resp = requests.post(GIGACHAT_OAUTH, headers=headers,
                             data={"scope": os.getenv("GIGACHAT_SCOPE", "GIGACHAT_API_PERS")},
                             timeout=timeout, verify=False)
    resp.raise_for_status()
    data = resp.json()
    token = data.get("access_token")
    if not token:
        raise RuntimeError("GigaChat: не получен access_token")
    _token_cache["token"] = token
    _token_cache["expires_at"] = float(data.get("expires_at", now + 1500)) / (
        1000.0 if float(data.get("expires_at", 0)) > 1e11 else 1.0)
    return token


def _normalize_gigachat_model(model: str) -> str:
    m = (model or "GigaChat").strip()
    low = m.lower()
    if low in ("gigachat", "gigachat-base"):
        return "GigaChat"
    if low == "gigachat-pro":
        return "GigaChat-Pro"
    if low == "gigachat-max":
        return "GigaChat-Max"
    return m


def _gigachat_chat(messages: List[Dict[str, str]], cfg: Dict[str, Any]) -> str:
    api_key = cfg.get("api_key") or os.getenv("CLOUD_AI_API_KEY", "")
    if not api_key:
        raise RuntimeError("не указан ключ API GigaChat")
    timeout = float(cfg.get("timeout_sec") or 60)
    token = _gigachat_token(api_key, timeout=timeout)

    payload = {
        "model": _normalize_gigachat_model(cfg.get("model", "GigaChat")),
        "messages": messages,
        "temperature": 0.0,
        "max_tokens": int(cfg.get("max_tokens") or 4096),
    }
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        resp = requests.post(cfg.get("base_url") or GIGACHAT_CHAT, headers=headers,
                             json=payload, timeout=timeout, verify=False)
    if resp.status_code == 401:  # токен протух — сбросить кэш и повторить один раз
        _token_cache["token"] = None
        token = _gigachat_token(api_key, timeout=timeout)
        headers["Authorization"] = f"Bearer {token}"
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            resp = requests.post(cfg.get("base_url") or GIGACHAT_CHAT, headers=headers,
                                 json=payload, timeout=timeout, verify=False)
    resp.raise_for_status()
    data = resp.json()
    try:
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError) as exc:
        raise RuntimeError(f"GigaChat: неожиданный ответ API ({exc})") from exc


# --- OpenAI-совместимый API ---------------------------------------------------

def _openai_chat(messages: List[Dict[str, str]], cfg: Dict[str, Any]) -> str:
    api_key = cfg.get("api_key") or os.getenv("CLOUD_AI_API_KEY", "") or os.getenv("OPENAI_API_KEY", "")
    if not api_key:
        raise RuntimeError("не указан ключ API OpenAI-совместимого провайдера")
    base = (cfg.get("base_url") or "https://api.openai.com/v1").rstrip("/")
    url = base + "/chat/completions"
    payload = {
        "model": cfg.get("model") or "gpt-4o-mini",
        "messages": messages,
        "temperature": 0.0,
        "max_tokens": int(cfg.get("max_tokens") or 4096),
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    resp = requests.post(url, headers=headers, json=payload,
                         timeout=float(cfg.get("timeout_sec") or 60))
    resp.raise_for_status()
    data = resp.json()
    return data["choices"][0]["message"]["content"]


# --- единая точка входа -------------------------------------------------------

def chat(messages: List[Dict[str, str]], cfg: Dict[str, Any]) -> str:
    """Вызвать модель. cfg: provider, api_key, model, base_url, timeout_sec, max_tokens."""
    provider = (cfg.get("provider") or "gigachat").strip().lower()
    if provider in ("gigachat", "cloud_ai", "cloud", "sber", "sberbank"):
        return _gigachat_chat(messages, cfg)
    if provider in ("openai", "compatible", "openai-compatible", "custom"):
        return _openai_chat(messages, cfg)
    raise ValueError(f"неизвестный провайдер: {provider!r}")
