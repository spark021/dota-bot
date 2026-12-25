"""Automated instant-buy sniping (/buy) manager for market.dota2.net & market.csgo.com."""

from __future__ import annotations

import hashlib
import html
import math
from pathlib import Path
import time
from typing import Any

import market_api
from output_logger import record_output
import target_manager

BASE_DIR = Path(__file__).resolve().parent
BUYS_FILE = BASE_DIR / "managed_buys.json"


def _rule_id(owner_chat_id: str, game: str, item_name: str) -> str:
    raw = f"{owner_chat_id}:{game}:{item_name.casefold()}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]


def load_buys() -> dict[str, dict[str, Any]]:
    data = market_api.load_json(BUYS_FILE, {})
    return data if isinstance(data, dict) else {}


def save_buys(data: dict[str, dict[str, Any]]) -> None:
    market_api.atomic_save_json(data, BUYS_FILE)


def add_or_update_buy(
    chat_id: str | int,
    item_query: str,
    max_price: float,
    amount: int,
    preferred_game: str | None = None,
) -> tuple[bool, str]:
    cid = str(chat_id).strip()
    if not (math.isfinite(max_price) and max_price > 0 and amount >= 1):
        return False, "❌ مقادیر معتبر نیستند. مثال:\n<code>/buy Genuine Weather Rain 8.2 3</code>"

    item_name, game, err = target_manager.resolve_item_and_game(item_query, preferred_game=preferred_game)
    if not item_name or not game:
        return False, f"❌ {err}"

    api_key = market_api.get_trading_key_for_chat(cid, game)
    if not api_key:
        return False, f"⚠️ کلید API ترید {market_api.GAME_LABELS[game]} برای اکانت شما تنظیم نشده است."

    buys = load_buys()
    rid = _rule_id(cid, game, item_name)
    buys[rid] = {
        "id": rid,
        "owner_chat_id": cid,
        "game": game,
        "item_name": item_name,
        "max_price": round(float(max_price), 3),
        "amount": int(amount),
        "bought": 0,
        "active": True,
        "created_at": int(time.time()),
    }
    save_buys(buys)
    record_output("buy", f"User {cid} added buy rule {item_name} ({game}) <= ${max_price} x{amount}")

    url = market_api.item_search_url(game, item_name)
    return True, (
        f"✅ <b>خرید خودکار ثبت شد</b> ({market_api.GAME_LABELS[game]})\n"
        f"آیتم: <a href='{html.escape(url, quote=True)}'>{html.escape(item_name)}</a>\n"
        f"سقف خرید: <b>${max_price:g}</b> | تعداد: <b>{amount}</b>"
    )


def delete_buy(chat_id: str | int, rule_id: str) -> tuple[bool, str]:
    cid = str(chat_id).strip()
    buys = load_buys()
    rule = buys.get(rule_id)
    if not rule or str(rule.get("owner_chat_id")) != cid:
        return False, "ℹ️ این قانون خرید پیدا نشد."
    name = rule["item_name"]
    buys.pop(rule_id, None)
    save_buys(buys)
    return True, f"🗑 خرید خودکار <b>{html.escape(name)}</b> حذف شد."


def build_buys_dashboard(chat_id: str | int) -> tuple[str, dict[str, Any]]:
    cid = str(chat_id).strip()
    buys = load_buys()
    mine = [r for r in buys.values() if str(r.get("owner_chat_id")) == cid]

    lines = ["⚡ <b>مدیریت خرید فوری خودکار (/buy)</b>", ""]
    keyboard: list[list[dict[str, str]]] = []
    if not mine:
        lines.append("هیچ قانون خرید فوری فعالی ثبت نشده است.")
    else:
        for idx, r in enumerate(mine, start=1):
            g_lbl = market_api.GAME_LABELS.get(r["game"], r["game"])
            url = market_api.item_search_url(r["game"], r["item_name"])
            lines.append(
                f"{idx}. [{g_lbl}] <a href='{html.escape(url, quote=True)}'>{html.escape(r['item_name'])}</a>\n"
                f"   سقف قیمت: <b>${r['max_price']:g}</b> | خریداری‌شده: <b>{r.get('bought', 0)}/{r['amount']}</b>"
            )
            rid = r["id"]
            keyboard.append([
                {"text": f"✏️ {r['item_name'][:22]}", "callback_data": f"by:edit:{rid}"},
                {"text": "🗑 حذف", "callback_data": f"by:del:{rid}"},
            ])

    lines.append("")
    lines.append("دستور سریع: <code>/buy Genuine Weather Rain 8.2 3</code>")
    keyboard.append([{"text": "➕ افزودن خرید فوری", "callback_data": "by:add"}])
    return "\n".join(lines), {"inline_keyboard": keyboard}


def run_buy_cycle() -> int:
    """Check active buy sniping rules against live prices and buy if <= max_price."""
    buys = load_buys()
    active_rules = [r for r in buys.values() if r.get("active", True) and int(r.get("bought", 0)) < int(r.get("amount", 1))]
    if not active_rules:
        return 0

    prices_cache: dict[str, dict[str, dict[str, float]]] = {}
    purchased_count = 0
    changed = False

    for rule in active_rules:
        rid = rule["id"]
        cid = str(rule["owner_chat_id"])
        game = rule["game"]
        item_name = rule["item_name"]
        max_price = float(rule["max_price"])

        if game not in prices_cache:
            prices_cache[game] = market_api.get_prices_map(game)
        feed_price = float(prices_cache[game].get(item_name, {}).get("price") or 0.0)
        if feed_price <= 0 or feed_price > max_price:
            continue

        api_key = market_api.get_trading_key_for_chat(cid, game)
        if not api_key:
            continue

        # Double-check live offers before buying
        offers = market_api.search_item_offers(game, item_name, api_key=api_key)
        if not offers or offers[0]["price"] > max_price:
            continue

        buy_price = offers[0]["price"]
        custom_id = f"sb_{rid}_{int(time.time())}"
        res = market_api.buy_item(game, item_name, max_price, api_key, custom_id=custom_id)
        if res.get("success"):
            rule["bought"] = int(rule.get("bought", 0)) + 1
            if rule["bought"] >= int(rule["amount"]):
                rule["active"] = False
            purchased_count += 1
            changed = True
            record_output("buy-exec", f"Bought {item_name} ({game}) for {cid} at <= ${buy_price:.2f}")

            url = market_api.item_search_url(game, item_name)
            kb = {
                "inline_keyboard": [[
                    {"text": "✅ بله، برو به انبار برای فروش", "callback_data": f"inv:game:{game}"},
                    {"text": "❌ نگه دار", "callback_data": "ux:noop"},
                ]]
            }
            market_api.send_telegram(
                f"🛒 <b>خرید خودکار انجام شد!</b> ({market_api.GAME_LABELS[game]})\n"
                f"آیتم: <a href='{html.escape(url, quote=True)}'>{html.escape(item_name)}</a>\n"
                f"قیمت: <b>${buy_price:.2f}</b> (سقف: ${max_price:g})\n"
                f"تعداد: <b>{rule['bought']}/{rule['amount']}</b>\n\n"
                f"آیا می‌خواهید از انبار برای فروش خودکار لیست کنید؟",
                chat_id=cid,
                reply_markup=kb,
            )

    if changed:
        save_buys(buys)
    return purchased_count
