"""Unified TM-Market API v2 client (market.dota2.net & market.csgo.com) + Telegram helpers.

Enforces strict per-host rate limiting (<= 3 req/sec) to protect API keys from
TM-Market's 5 req/sec ban threshold, and strict per-user trading key isolation.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from typing import Any
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BASE_DIR = Path(__file__).resolve().parent

GAME_DOTA = "dota"
GAME_CSGO = "csgo"

HOSTS: dict[str, str] = {
    GAME_DOTA: "https://market.dota2.net",
    GAME_CSGO: "https://market.csgo.com",
}

GAME_LABELS: dict[str, str] = {
    GAME_DOTA: "Dota 2",
    GAME_CSGO: "CS2",
}

SELL_FEE_RATE = 0.05  # 5% market commission (verified via operation-history)
NET_PAYOUT_FACTOR = 1.0 - SELL_FEE_RATE  # 0.95
USD_UNIT = 1000  # 1 USD = 1000 integer units in TM-Market API v2
MAX_TELEGRAM_LEN = 4000

# Rate limit: max ~2.85 req/sec per host (well below TM-Market's 5 req/sec ban limit)
_MIN_REQ_INTERVAL_SEC = 0.35
_RATE_LOCKS: dict[str, threading.Lock] = {
    GAME_DOTA: threading.Lock(),
    GAME_CSGO: threading.Lock(),
}
_LAST_REQ_TS: dict[str, float] = {
    GAME_DOTA: 0.0,
    GAME_CSGO: 0.0,
}

# In-memory TTL cache for public price/order feeds
_FEED_CACHE_LOCK = threading.Lock()
_FEED_CACHE: dict[str, tuple[float, Any]] = {}
FEED_CACHE_TTL_SEC = 60.0

_HTTP_SESSION = requests.Session()
_HTTP_RETRY = Retry(
    total=2,
    connect=2,
    read=1,
    status=2,
    status_forcelist=(429, 500, 502, 503, 504),
    allowed_methods=frozenset(("GET", "POST")),
    backoff_factor=0.4,
    respect_retry_after_header=False,
    raise_on_status=False,
)
_HTTP_ADAPTER = HTTPAdapter(pool_connections=8, pool_maxsize=8, max_retries=_HTTP_RETRY)
_HTTP_SESSION.mount("http://", _HTTP_ADAPTER)
_HTTP_SESSION.mount("https://", _HTTP_ADAPTER)


def atomic_save_json(data: Any, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    temp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temp_file:
            temp_file.write(serialized)
            temp_path = temp_file.name
        os.replace(temp_path, path)
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.unlink(temp_path)
            except OSError:
                pass


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def get_bot_token() -> str:
    return os.environ.get("BOT_TOKEN", "").strip()


def configured_chat_ids() -> list[str]:
    """Return ordered list of authorized chat IDs (slot 1, slot 2, ...)."""
    ids: list[str] = []
    raw_csv = os.environ.get("CHAT_IDS", "").strip()
    if raw_csv:
        for part in raw_csv.split(","):
            cid = part.strip()
            if cid and cid not in ids:
                ids.append(cid)
    for env_name in ("CHAT_ID", "CHAT_ID_2"):
        cid = os.environ.get(env_name, "").strip()
        if cid and cid not in ids:
            ids.append(cid)
    return ids


def get_alert_chat_id() -> str:
    return os.environ.get("ALERT_CHAT_ID", "").strip()


def chat_account_slot(chat_id: str | int) -> int | None:
    cid = str(chat_id).strip()
    cids = configured_chat_ids()
    if cid in cids:
        return cids.index(cid) + 1
    return None


def get_scanner_key(game: str = GAME_DOTA) -> str:
    if game == GAME_CSGO:
        return (
            os.environ.get("CSGO_MARKET_API_KEY", "").strip()
            or os.environ.get("CSGO_MARKET_API_KEY_1", "").strip()
            or os.environ.get("CSGO_MARKET_API_KEY_2", "").strip()
        )
    return (
        os.environ.get("MARKET_API_KEY", "").strip()
        or os.environ.get("MARKET_API_KEY_1", "").strip()
        or os.environ.get("MARKET_API_KEY_2", "").strip()
    )


def get_trading_key_for_chat(chat_id: str | int, game: str = GAME_DOTA) -> str:
    """Strictly isolated per-user API key for trading and account operations."""
    slot = chat_account_slot(chat_id)
    if slot is None:
        return ""
    if game == GAME_CSGO:
        key = os.environ.get(f"CSGO_MARKET_API_KEY_{slot}", "").strip()
        if key:
            return key
        if slot == 1:
            return os.environ.get("CSGO_MARKET_API_KEY", "").strip()
        return ""
    key = os.environ.get(f"MARKET_API_KEY_{slot}", "").strip()
    if key:
        return key
    if slot == 1:
        return os.environ.get("MARKET_API_KEY", "").strip()
    return ""


def usd_to_units(price_usd: float) -> int:
    return max(0, int(round(float(price_usd) * USD_UNIT)))


def units_to_usd(raw_val: Any, currency: str = "USD") -> float:
    try:
        val = float(raw_val)
    except (TypeError, ValueError):
        return 0.0
    if val <= 0:
        return 0.0
    cur = str(currency or "USD").upper()
    if cur == "RUB":
        return round(val / 100.0, 3)
    # v2 integer units are thousandths of USD (e.g. 8236 -> $8.236)
    return round(val / USD_UNIT, 3)


def normalize_price_value(raw_val: Any) -> float:
    """Normalize either decimal USD string/float (from prices/USD.json) or integer units."""
    try:
        val = float(raw_val)
    except (TypeError, ValueError):
        return 0.0
    if val <= 0:
        return 0.0
    return round(val, 4)


def item_search_url(game: str, market_hash_name: str) -> str:
    host = HOSTS[game]
    return f"{host}/en/?search={quote(market_hash_name)}&sd=asc"


def item_direct_url(game: str, classid: Any, instanceid: Any, market_hash_name: str) -> str:
    host = HOSTS[game]
    if classid and instanceid is not None and str(instanceid) != "":
        return f"{host}/en/item/{classid}-{instanceid}-{quote(market_hash_name)}/"
    return item_search_url(game, market_hash_name)


def _throttle(game: str) -> None:
    lock = _RATE_LOCKS[game]
    with lock:
        now = time.monotonic()
        wait = _MIN_REQ_INTERVAL_SEC - (now - _LAST_REQ_TS[game])
        if wait > 0:
            time.sleep(wait)
        _LAST_REQ_TS[game] = time.monotonic()


def api_get(
    game: str,
    path: str,
    params: dict[str, Any] | None = None,
    api_key: str | None = None,
    timeout: tuple[float, float] = (5.0, 15.0),
) -> dict[str, Any]:
    host = HOSTS[game]
    url = f"{host}{path}"
    req_params = dict(params or {})
    headers: dict[str, str] = {}
    if api_key:
        req_params["key"] = api_key
        headers["X-API-KEY"] = api_key

    _throttle(game)
    try:
        resp = _HTTP_SESSION.get(url, params=req_params, headers=headers, timeout=timeout)
        if resp.status_code != 200:
            return {"success": False, "error": f"HTTP {resp.status_code}", "status_code": resp.status_code}
        payload = resp.json()
        if isinstance(payload, dict):
            return payload
        return {"success": True, "data": payload}
    except Exception as exc:
        return {"success": False, "error": f"{exc.__class__.__name__}: {exc}"}


def _get_cached_public_feed(game: str, path: str) -> dict[str, Any]:
    cache_key = f"{game}:{path}"
    now = time.monotonic()
    with _FEED_CACHE_LOCK:
        cached = _FEED_CACHE.get(cache_key)
        if cached and (now - cached[0]) < FEED_CACHE_TTL_SEC:
            return cached[1]
    data = api_get(game, path, timeout=(8.0, 25.0))
    if data.get("success") is not False and data.get("items") is not None:
        with _FEED_CACHE_LOCK:
            _FEED_CACHE[cache_key] = (time.monotonic(), data)
    return data


def get_prices_map(game: str = GAME_DOTA) -> dict[str, dict[str, float]]:
    """Return {market_hash_name: {'price': float, 'volume': int}} from /api/v2/prices/USD.json."""
    payload = _get_cached_public_feed(game, "/api/v2/prices/USD.json")
    result: dict[str, dict[str, float]] = {}
    for row in payload.get("items") or []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("market_hash_name") or "").strip()
        price = normalize_price_value(row.get("price"))
        vol = int(row.get("volume") or 0)
        if name and price > 0:
            result[name] = {"price": price, "volume": vol}
    return result


def get_buy_orders_map(game: str = GAME_DOTA) -> dict[str, dict[str, float]]:
    """Return {market_hash_name: {'price': float, 'volume': int}} from /api/v2/prices/orders/USD.json."""
    payload = _get_cached_public_feed(game, "/api/v2/prices/orders/USD.json")
    result: dict[str, dict[str, float]] = {}
    for row in payload.get("items") or []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("market_hash_name") or "").strip()
        price = normalize_price_value(row.get("price"))
        vol = int(row.get("volume") or 0)
        if name and price > 0:
            result[name] = {"price": price, "volume": vol}
    return result


def search_item_offers(game: str, market_hash_name: str, api_key: str | None = None) -> list[dict[str, Any]]:
    """Return sorted active listings for a single market_hash_name (prices normalized to USD)."""
    key = api_key or get_scanner_key(game)
    if not key:
        return []
    payload = api_get(
        game,
        "/api/v2/search-item-by-hash-name",
        params={"hash_name": market_hash_name},
        api_key=key,
    )
    if not payload.get("success"):
        return []
    currency = str(payload.get("currency") or "USD")
    rows = payload.get("data") or []
    offers: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        price = units_to_usd(row.get("price"), currency)
        if price <= 0:
            continue
        offers.append({
            "market_hash_name": str(row.get("market_hash_name") or market_hash_name),
            "price": price,
            "class": row.get("class"),
            "instance": row.get("instance"),
            "count": int(row.get("count") or 1),
            "source": str(row.get("source") or ""),
        })
    offers.sort(key=lambda x: x["price"])
    return offers


def get_list_items_info(
    game: str,
    hash_names: list[str],
    api_key: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Fetch min/max/average + recent sales history for up to 50 items per call."""
    key = api_key or get_scanner_key(game)
    if not key or not hash_names:
        return {}
    out: dict[str, dict[str, Any]] = {}
    unique_names = list(dict.fromkeys(hash_names))
    batch_size = 50
    for idx in range(0, len(unique_names), batch_size):
        batch = unique_names[idx : idx + batch_size]
        payload = api_get(
            game,
            "/api/v2/get-list-items-info",
            params={"list_hash_name[]": batch},
            api_key=key,
            timeout=(6.0, 20.0),
        )
        if not payload.get("success"):
            continue
        data = payload.get("data") or {}
        if isinstance(data, dict):
            for name, info in data.items():
                if isinstance(info, dict):
                    out[name] = info
    return out


def get_money(game: str, api_key: str) -> dict[str, Any]:
    if not api_key:
        return {"success": False, "error": "API key not configured"}
    return api_get(game, "/api/v2/get-money", api_key=api_key)


def my_inventory(game: str, api_key: str) -> dict[str, Any]:
    if not api_key:
        return {"success": False, "error": "API key not configured"}
    return api_get(game, "/api/v2/my-inventory", api_key=api_key)


def update_inventory(game: str, api_key: str) -> dict[str, Any]:
    if not api_key:
        return {"success": False, "error": "API key not configured"}
    return api_get(game, "/api/v2/update-inventory", api_key=api_key)


def get_my_items_on_sale(game: str, api_key: str) -> dict[str, Any]:
    if not api_key:
        return {"success": False, "error": "API key not configured"}
    return api_get(game, "/api/v2/items", api_key=api_key)


def add_to_sale(game: str, asset_id: str, price_usd: float, api_key: str, currency: str = "USD") -> dict[str, Any]:
    if not api_key:
        return {"success": False, "error": "API key not configured"}
    return api_get(
        game,
        "/api/v2/add-to-sale",
        params={"id": str(asset_id), "price": usd_to_units(price_usd), "cur": currency},
        api_key=api_key,
    )


def set_price(game: str, item_id: str, price_usd: float, api_key: str, currency: str = "USD") -> dict[str, Any]:
    if not api_key:
        return {"success": False, "error": "API key not configured"}
    units = 0 if price_usd <= 0 else usd_to_units(price_usd)
    return api_get(
        game,
        "/api/v2/set-price",
        params={"item_id": str(item_id), "price": units, "cur": currency},
        api_key=api_key,
    )


def buy_item(
    game: str,
    market_hash_name: str,
    max_price_usd: float,
    api_key: str,
    custom_id: str = "",
) -> dict[str, Any]:
    if not api_key:
        return {"success": False, "error": "API key not configured"}
    params: dict[str, Any] = {
        "hash_name": market_hash_name,
        "price": usd_to_units(max_price_usd),
    }
    if custom_id:
        params["custom_id"] = custom_id[:50]
    return api_get(game, "/api/v2/buy", params=params, api_key=api_key)


def get_orders(game: str, api_key: str) -> dict[str, Any]:
    if not api_key:
        return {"success": False, "error": "API key not configured"}
    return api_get(game, "/api/v2/get-orders", api_key=api_key)


def set_order(
    game: str,
    market_hash_name: str,
    count: int,
    price_usd: float,
    api_key: str,
) -> dict[str, Any]:
    if not api_key:
        return {"success": False, "error": "API key not configured"}
    units = 0 if price_usd <= 0 or count <= 0 else usd_to_units(price_usd)
    return api_get(
        game,
        "/api/v2/set-order",
        params={
            "market_hash_name": market_hash_name,
            "count": max(0, int(count)),
            "price": units,
        },
        api_key=api_key,
    )


def get_orders_log(game: str, api_key: str) -> dict[str, Any]:
    if not api_key:
        return {"success": False, "error": "API key not configured"}
    return api_get(game, "/api/v2/get-orders-log", api_key=api_key)


def operation_history(
    game: str,
    api_key: str,
    date_from: int,
    date_to: int,
) -> dict[str, Any]:
    if not api_key:
        return {"success": False, "error": "API key not configured"}
    return api_get(
        game,
        "/api/v2/operation-history",
        params={"date": int(date_from), "date_end": int(date_to)},
        api_key=api_key,
    )


# ---------------------------------------------------------------------------
# Telegram Bot API helpers
# ---------------------------------------------------------------------------

def split_telegram_chunks(text: str, max_len: int = MAX_TELEGRAM_LEN) -> list[str]:
    clean_text = text if (text and text.strip()) else "ℹ️ انجام شد."
    chunks: list[str] = []
    current = ""
    for line in clean_text.splitlines(keepends=True):
        visible = re.sub(r"<[^>]*>", "", current + line)
        if len(visible) > max_len and current:
            chunks.append(current)
            current = line
        else:
            current += line
    if current:
        chunks.append(current)
    return chunks


def tg_call(method: str, payload: dict[str, Any] | None = None, timeout: tuple[float, float] = (4.0, 12.0)) -> dict[str, Any]:
    token = get_bot_token()
    if not token:
        return {"ok": False, "error": "BOT_TOKEN unset"}
    url = f"https://api.telegram.org/bot{token}/{method}"
    try:
        resp = _HTTP_SESSION.post(url, json=payload or {}, timeout=timeout)
        data = resp.json()
        return data if isinstance(data, dict) else {"ok": False}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def send_telegram(
    text: str,
    chat_id: str | int,
    reply_markup: dict[str, Any] | None = None,
    disable_notification: bool = False,
) -> int | None:
    """Send message (auto-chunked) and return last message_id."""
    chunks = split_telegram_chunks(text)
    last_msg_id: int | None = None
    for idx, chunk in enumerate(chunks):
        payload: dict[str, Any] = {
            "chat_id": str(chat_id),
            "text": chunk,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "disable_notification": disable_notification,
        }
        if reply_markup and idx == len(chunks) - 1:
            payload["reply_markup"] = reply_markup
        res = tg_call("sendMessage", payload)
        if not res.get("ok"):
            # Fallback without HTML parse mode
            payload.pop("parse_mode", None)
            res = tg_call("sendMessage", payload)
        if res.get("ok") and isinstance(res.get("result"), dict):
            last_msg_id = res["result"].get("message_id")
        if idx < len(chunks) - 1:
            time.sleep(0.35)
    return last_msg_id


def edit_telegram(
    text: str,
    chat_id: str | int,
    message_id: int,
    reply_markup: dict[str, Any] | None = None,
) -> bool:
    payload: dict[str, Any] = {
        "chat_id": str(chat_id),
        "message_id": int(message_id),
        "text": text[:4096],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    res = tg_call("editMessageText", payload)
    return bool(res.get("ok"))


def delete_telegram(chat_id: str | int, message_id: int | None) -> None:
    if not message_id:
        return
    tg_call("deleteMessage", {"chat_id": str(chat_id), "message_id": int(message_id)})


def answer_callback(callback_query_id: str, text: str = "", show_alert: bool = False) -> None:
    payload: dict[str, Any] = {"callback_query_id": callback_query_id}
    if text:
        payload["text"] = text[:200]
    if show_alert:
        payload["show_alert"] = True
    tg_call("answerCallbackQuery", payload)
