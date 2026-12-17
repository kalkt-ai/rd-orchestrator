"""Провайдеры моделей: dry-run (оффлайн), GigaChat (Cloud AI), OpenAI-совместимые.

Единый интерфейс `chat(messages, cfg) -> str` (текст ответа модели).
Ключ API берётся из аргумента (ввод в GUI) или из окружения (.env),
в репозитории не хранится.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
import uuid
import warnings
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
GIGACHAT_CHAT = "https://api.giga.chat/v1/chat/completions"

PROVIDER_LABELS = {
    "dry-run": "dry-run (оффлайн, без ключа)",
    "cloudru": "Cloud.ru (Foundation Models)",
    "gigachat": "GigaChat (Cloud AI, Сбер)",
    "openai": "OpenAI-совместимый API",
}

# Cloud.ru Foundation Models: OpenAI-совместимый API, ключ вида «base64.hex»
CLOUDRU_BASE_URL = "https://foundation-models.api.cloud.ru/v1"
CLOUDRU_MODEL_DEFAULT = "GigaChat/GigaChat-4-708B-A41"
CLOUDRU_MODELS = [
    "GigaChat/GigaChat-4-708B-A41",
    "GigaChat/GigaChat-4-37B-A3",
    "GigaChat/GigaChat-3-Pro",
    "ai-sage/GigaChat3.5-432B-A28B",
    "ai-sage/GigaChat3-10B-A1.8B",
    "deepseek-ai/DeepSeek-V4.1-Flash-1214",
    "openai/gpt-oss-120b",
    "qwen/qwen3.8-flash",
]
_CLOUDRU_KEY_RE = re.compile(r"^[A-Za-z0-9+/=_-]{16,}\.[0-9a-fA-F]{16,}$")

GIGACHAT_MODELS = ["GigaChat", "GigaChat-Pro", "GigaChat-Max"]
OPENAI_MODELS = ["gpt-4o", "gpt-4o-mini", "gpt-4.1", "claude-3-5-sonnet"]


def provider_choices() -> List[Dict[str, str]]:
    return [{"id": k, "label": v} for k, v in PROVIDER_LABELS.items()]


def models_for(provider: str) -> List[str]:
    if provider == "cloudru":
        return CLOUDRU_MODELS
    if provider == "gigachat":
        return GIGACHAT_MODELS
    if provider == "openai":
        return OPENAI_MODELS
    return ["dry-run"]


def looks_like_cloudru_key(raw: str) -> bool:
    """Ключ Cloud.ru Foundation Models: <base64(client_id)>.<hex-секрет>."""
    key = "".join((raw or "").split())
    return bool(_CLOUDRU_KEY_RE.match(key))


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

GIGACHAT_CHAT_LEGACY = "https://gigachat.devices.sberbank.ru/api/v1/chat/completions"
GIGACHAT_SCOPES = ("GIGACHAT_API_PERS", "GIGACHAT_API_CORP", "GIGACHAT_API_B2B")
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

# кэш токенов: отпечаток ключа -> {token, expires_at, scope}
_token_cache: Dict[str, Dict[str, Any]] = {}


def _clean_key(raw: str) -> str:
    """Убрать пробелы/переносы/кавычки и возможные метки вида «Basic …»."""
    s = (raw or "").replace("\u200b", "").replace("\ufeff", "").strip()
    s = re.sub(r"^(?:authorization\s*key|authorization|basic)\s*:\s*", "", s, flags=re.I)
    s = re.sub(r"^(?:authorization\s*key|authorization|basic)\s+", "", s, flags=re.I)
    s = "".join(s.split()).strip("\"'`")
    return s


def _b64decode_strict(value: str):
    """Декодировать Base64 (обычный или URL-safe) строго; None при ошибке."""
    v = value.replace("-", "+").replace("_", "/")
    try:
        return base64.b64decode(v + "=" * (-len(v) % 4), validate=True)
    except Exception:
        return None


def _is_uuid(value: str) -> bool:
    return bool(_UUID_RE.match(value or ""))


def key_profile(raw: str) -> Dict[str, str]:
    """Краткое описание формы ключа (без раскрытия секрета) — для диагностики."""
    key = _clean_key(raw)
    if not key:
        return {"shape": "empty", "summary": "ключ пуст"}
    length = len(key)
    if ":" in key:
        left = key.split(":", 1)[0]
        kind = "UUID:секрет" if _is_uuid(left) else "строка:секрет"
        return {"shape": "pair", "summary": f"пара {kind} (client_id:client_secret), длина {length}"}
    if _is_uuid(key[:36]) and len(key) > 36:
        return {"shape": "pair_glued",
                "summary": f"client_id (UUID) + секрет без разделителя, длина {length}"}
    if _is_uuid(key):
        return {"shape": "uuid_only", "summary": f"только Client ID (UUID), длина {length} — нет client_secret"}
    dec = _b64decode_strict(key)
    if dec is not None:
        try:
            text = dec.decode("utf-8")
        except UnicodeDecodeError:
            text = ""
        if ":" in text and _is_uuid(text.split(":", 1)[0]):
            return {"shape": "base64_pair", "summary": f"Base64(client_id:client_secret), длина {length}"}
        if ":" in text:
            return {"shape": "base64_pair", "summary": f"Base64(строка:секрет), длина {length}"}
        return {"shape": "base64", "summary": f"Base64-строка без client_id:client_secret внутри, длина {length}"}
    if re.fullmatch(r"[0-9a-fA-F]+", key):
        return {"shape": "hex", "summary": f"hex-строка, длина {length} (не Base64)"}
    return {"shape": "plain", "summary": f"обычная строка, длина {length} (не Base64 и не client_id:client_secret)"}


def auth_key_candidates(raw: str) -> List[Dict[str, str]]:
    """Варианты заголовка Authorization key (для Basic) в порядке приоритета.

    Сервер GigaChat ждёт Base64(client_id:client_secret), но ключ из кабинета
    копируют по-разному: готовый Base64, пару «id:secret» или «id secret»,
    иногда с меткой «Basic …». Пробуем подряд, пока OAuth не примет.
    """
    key = _clean_key(raw)
    if not key:
        return []
    out: List[Dict[str, str]] = []
    seen: set[str] = set()

    def add(label: str, value: str) -> None:
        if value and value not in seen:
            seen.add(value)
            out.append({"label": label, "key": value})

    is_uuid_glued = _is_uuid(key[:36]) and len(key) > 36
    is_uuid_only = _is_uuid(key)
    dec = None if (is_uuid_glued or is_uuid_only) else _b64decode_strict(key)
    if ":" in key:
        add("client_id:client_secret", base64.b64encode(key.encode("utf-8")).decode("ascii"))
    if is_uuid_glued:
        pair = f"{key[:36]}:{key[36:]}"
        add("client_id + secret без разделителя", base64.b64encode(pair.encode("utf-8")).decode("ascii"))
    if dec is not None:
        add("готовый Base64", key)
    add("как есть", key)
    if dec is None and ":" not in key and not is_uuid_glued:
        add("Base64(строка как есть)", base64.b64encode(key.encode("utf-8")).decode("ascii"))
    return out


def prepare_auth_key(raw: str) -> str:
    """Основной кандидат ключа для Basic-заголовка (для обратной совместимости)."""
    cands = auth_key_candidates(raw)
    if not cands:
        raise ValueError("ключ API не указан")
    return cands[0]["key"]


def _response_detail(resp) -> str:
    """Достать человекочитаемое сообщение об ошибке из ответа API."""
    try:
        data = resp.json()
        if isinstance(data, dict):
            for k in ("message", "error_description", "error", "detail"):
                if data.get(k):
                    return str(data[k]).strip()[:300]
    except Exception:
        pass
    text = (getattr(resp, "text", "") or "").strip()
    if text.startswith("<"):
        return f"HTTP {resp.status_code}"
    return text[:300]


def _oauth_hint(status: int, detail: str, profile: Dict[str, str] | None = None) -> str:
    low = detail.lower()
    shape = (profile or {}).get("shape", "")
    if shape == "uuid_only":
        return ("вставлен только Client ID без Client Secret: скопируйте в личном кабинете "
                "GigaChat API готовый «Ключ авторизации» (Base64 от client_id:client_secret)")
    if shape == "base64" and "decode" in low:
        return ("ключ декодируется из Base64, но внутри нет пары client_id:client_secret — "
                "это не ключ авторизации GigaChat API")
    if "decode" in low and "authorization" in low:
        return ("ключ не распознан сервером: нужен ключ авторизации Base64 "
                "(client_id:client_secret) из личного кабинета GigaChat API")
    if status == 401 or "unauthorized" in low or "invalid_client" in low:
        return "неверный, отозванный или просроченный ключ авторизации"
    if "scope" in low:
        return "ключ не подходит под scope (физлицо/юрлицо)"
    return "проверьте ключ и доступ к GigaChat API"


def _gigachat_token(auth_key: str, timeout: float = 30,
                    force_refresh: bool = False) -> tuple[str, str]:
    """Получить access_token по Authorization key. Возвращает (токен, scope)."""
    if requests is None:  # pragma: no cover
        raise RuntimeError("requests не установлен; pip install requests")

    cands = auth_key_candidates(auth_key)
    if not cands:
        raise RuntimeError("не указан ключ API GigaChat (введите ключ в настройках или задайте CLOUD_AI_API_KEY)")
    now = time.time()
    for cand in cands:
        fp = hashlib.sha256(cand["key"].encode("ascii", "ignore")).hexdigest()[:16]
        cached = _token_cache.get(fp)
        if cached and not force_refresh and cached["expires_at"] > now + 60:
            return cached["token"], cached["scope"]

    preferred = (os.getenv("GIGACHAT_SCOPE") or "GIGACHAT_API_PERS").strip()
    scopes = [preferred] + [s for s in GIGACHAT_SCOPES if s != preferred]
    last_status, last_detail = 0, ""

    for cand in cands:
        key = cand["key"]
        fp = hashlib.sha256(key.encode("ascii", "ignore")).hexdigest()[:16]
        for scope in scopes:
            headers = {
                "Authorization": f"Basic {key}",
                "RqUID": str(uuid.uuid4()),
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            }
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")  # самоподписанный корневой сертификат Минцифры
                try:
                    resp = requests.post(GIGACHAT_OAUTH, headers=headers,
                                         data={"scope": scope}, timeout=timeout, verify=False)
                except Exception as exc:  # noqa: BLE001 — сеть/DNS/TLS
                    raise RuntimeError(
                        f"GigaChat OAuth: сеть недоступна ({type(exc).__name__}: {str(exc)[:160]})"
                    ) from exc
            if resp.status_code == 200:
                data = resp.json()
                token = data.get("access_token")
                if not token:
                    raise RuntimeError("GigaChat OAuth: в ответе нет access_token")
                raw_exp = data.get("expires_at")
                try:
                    exp = float(raw_exp)
                    if exp > 1e11:  # миллисекунды
                        exp /= 1000.0
                except (TypeError, ValueError):
                    exp = now + 1500
                _token_cache[fp] = {"token": token, "expires_at": exp, "scope": scope}
                return token, scope
            last_status, last_detail = resp.status_code, _response_detail(resp)
            if resp.status_code not in (400, 401, 403):
                break
        if last_status not in (400, 401, 403):
            break

    profile = key_profile(auth_key)
    hint = _oauth_hint(last_status, last_detail, profile)
    detail = f" — {last_detail}" if last_detail else ""
    raise RuntimeError(
        f"GigaChat OAuth: HTTP {last_status}{detail} ({hint}); формат ключа: {profile['summary']}"
    )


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


def _gigachat_post(url: str, token: str, payload: dict, timeout: float):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return requests.post(url, headers={"Authorization": f"Bearer {token}",
                                           "Content-Type": "application/json"},
                             json=payload, timeout=timeout, verify=False)


def _gigachat_chat(messages: List[Dict[str, str]], cfg: Dict[str, Any]) -> str:
    api_key = cfg.get("api_key") or os.getenv("CLOUD_AI_API_KEY", "")
    if not api_key:
        raise RuntimeError("не указан ключ API GigaChat (введите ключ в настройках или задайте CLOUD_AI_API_KEY)")
    timeout = float(cfg.get("timeout_sec") or 60)
    token, _scope = _gigachat_token(api_key, timeout=timeout)

    payload = {
        "model": _normalize_gigachat_model(cfg.get("model", "GigaChat")),
        "messages": messages,
        "temperature": 0.0,
        "max_tokens": int(cfg.get("max_tokens") or 4096),
    }
    custom = bool(cfg.get("base_url"))
    url = cfg.get("base_url") or GIGACHAT_CHAT
    try:
        resp = _gigachat_post(url, token, payload, timeout)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"GigaChat chat: сеть недоступна ({type(exc).__name__}: {str(exc)[:160]})") from exc

    if resp.status_code == 401:  # токен протух — обновить и повторить один раз
        token, _scope = _gigachat_token(api_key, timeout=timeout, force_refresh=True)
        resp = _gigachat_post(url, token, payload, timeout)

    # новый адрес api.giga.chat (с 11.2026); старый — запасной до 24.12.2026
    if not custom and resp.status_code in (404, 405, 502, 503):
        try:
            legacy = _gigachat_post(GIGACHAT_CHAT_LEGACY, token, payload, timeout)
            if legacy.status_code == 200:
                resp = legacy
        except Exception:  # noqa: BLE001
            pass

    if resp.status_code != 200:
        raise RuntimeError(f"GigaChat chat: HTTP {resp.status_code} — {_response_detail(resp)}")
    data = resp.json()
    try:
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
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


# --- Cloud.ru Foundation Models (OpenAI-совместимый API) ------------------------

def _cloudru_chat(messages: List[Dict[str, str]], cfg: Dict[str, Any]) -> str:
    api_key = "".join(str(cfg.get("api_key") or os.getenv("CLOUD_AI_API_KEY", "")).split())
    if not api_key:
        raise RuntimeError("не указан API-ключ Cloud.ru Foundation Models (введите ключ в настройках)")
    if requests is None:  # pragma: no cover
        raise RuntimeError("requests не установлен; pip install requests")
    base = str(cfg.get("base_url") or CLOUDRU_BASE_URL).rstrip("/")
    if "cloud.ru" not in base:
        base = CLOUDRU_BASE_URL  # чужой base_url (например, от GigaChat) не подходит
    url = base + "/chat/completions"
    model = str(cfg.get("model") or "").strip()
    if not model or model in ("GigaChat", "gpt-4o-mini", "gpt-4o"):
        model = CLOUDRU_MODEL_DEFAULT
    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0.0,
        "max_tokens": int(cfg.get("max_tokens") or 4096),
    }
    timeout = float(cfg.get("timeout_sec") or 60)
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Cloud.ru: сеть недоступна ({type(exc).__name__}: {str(exc)[:160]})") from exc
    if resp.status_code != 200:
        detail = _response_detail(resp)
        hint = ""
        if resp.status_code in (401, 403):
            hint = " (проверьте API-ключ Cloud.ru Foundation Models и срок его действия)"
        elif resp.status_code == 404:
            hint = f" (модель {model!r} недоступна; проверьте имя модели в каталоге Cloud.ru)"
        elif resp.status_code == 429:
            hint = " (превышен лимит запросов Cloud.ru, повторите позже)"
        raise RuntimeError(f"Cloud.ru: HTTP {resp.status_code} — {detail}{hint}")
    try:
        data = resp.json()
        msg = data["choices"][0]["message"]
        content = msg.get("content")
        if content is None:
            content = ""
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise RuntimeError(f"Cloud.ru: неожиданный ответ API ({exc})") from exc
    content = str(content).strip()
    if not content:
        raise RuntimeError("Cloud.ru: модель вернула пустой ответ (увеличьте max_tokens или выберите другую модель)")
    return content


# --- единая точка входа -------------------------------------------------------

def _openai_models_url(base: str) -> str:
    return base.rstrip("/") + "/models"


def check_key(cfg: Dict[str, Any]) -> str:
    """Быстрая проверка ключа без генерации: OAuth для GigaChat / GET models для OpenAI.

    Возвращает человекочитаемое описание успеха, при ошибке бросает RuntimeError.
    """
    provider = (cfg.get("provider") or "gigachat").strip().lower()
    api_key = cfg.get("api_key") or os.getenv("CLOUD_AI_API_KEY", "")
    timeout = float(cfg.get("timeout_sec") or 30)
    if provider in ("cloudru", "cloud_ru", "cloud.ru", "foundation", "foundation-models") or (
            provider in ("gigachat", "cloud_ai", "cloud", "sber", "sberbank")
            and looks_like_cloudru_key(api_key)):
        if not api_key:
            raise RuntimeError("не указан API-ключ Cloud.ru Foundation Models")
        if requests is None:  # pragma: no cover
            raise RuntimeError("requests не установлен")
        base = str(cfg.get("base_url") or CLOUDRU_BASE_URL).rstrip("/")
        if "cloud.ru" not in base:
            base = CLOUDRU_BASE_URL
        try:
            resp = requests.get(base + "/models",
                                headers={"Authorization": f"Bearer {''.join(api_key.split())}"},
                                timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"Cloud.ru: сеть недоступна ({type(exc).__name__}: {str(exc)[:160]})") from exc
        if resp.status_code == 200:
            try:
                count = len(resp.json().get("data", []))
            except Exception:  # noqa: BLE001
                count = 0
            return (f"ключ принят Cloud.ru Foundation Models, доступно моделей: {count} "
                    f"(GigaChat: {CLOUDRU_MODEL_DEFAULT})")
        hint = " (проверьте API-ключ и срок действия)" if resp.status_code in (401, 403) else ""
        raise RuntimeError(f"Cloud.ru: HTTP {resp.status_code} — {_response_detail(resp)}{hint}")
    if provider in ("gigachat", "cloud_ai", "cloud", "sber", "sberbank"):
        if not api_key:
            raise RuntimeError("не указан ключ API GigaChat")
        _token, scope = _gigachat_token(api_key, timeout=timeout, force_refresh=True)
        return f"ключ принят, токен получен (scope {scope})"
    if provider in ("openai", "compatible", "openai-compatible", "custom"):
        if not api_key:
            raise RuntimeError("не указан ключ API OpenAI-совместимого провайдера")
        if requests is None:  # pragma: no cover
            raise RuntimeError("requests не установлен")
        base = (cfg.get("base_url") or "https://api.openai.com/v1").rstrip("/")
        try:
            resp = requests.get(f"{base}/models", headers={"Authorization": f"Bearer {api_key}"},
                                timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"провайдер недоступен: {type(exc).__name__}") from exc
        if resp.status_code == 200:
            return "ключ принят, список моделей доступен"
        raise RuntimeError(f"HTTP {resp.status_code} — {_response_detail(resp)}")
    raise RuntimeError(f"неизвестный провайдер: {provider!r}")


def chat(messages: List[Dict[str, str]], cfg: Dict[str, Any]) -> str:
    """Вызвать модель. cfg: provider, api_key, model, base_url, timeout_sec, max_tokens."""
    provider = (cfg.get("provider") or "gigachat").strip().lower()
    api_key = cfg.get("api_key") or os.getenv("CLOUD_AI_API_KEY", "")
    if provider in ("cloudru", "cloud_ru", "cloud.ru", "foundation", "foundation-models"):
        return _cloudru_chat(messages, cfg)
    if provider in ("gigachat", "cloud_ai", "cloud", "sber", "sberbank"):
        # ключ формата Cloud.ru (base64.hex) — это Foundation Models, а не OAuth GigaChat
        if looks_like_cloudru_key(api_key):
            return _cloudru_chat(messages, cfg)
        return _gigachat_chat(messages, cfg)
    if provider in ("openai", "compatible", "openai-compatible", "custom"):
        return _openai_chat(messages, cfg)
    raise ValueError(f"неизвестный провайдер: {provider!r}")
