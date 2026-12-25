"""Automated competitive buy-order (/target) manager for market.dota2.net & market.csgo.com."""

from __future__ import annotations

import hashlib
import html
import math
from pathlib import Path
import time
from typing import Any

import market_api
from output_logger import record_output

BASE_DIR = Path(__file__).resolve().parent
TARGETS_FILE = BASE_DIR / "managed_targets.json"
REPRICE_COOLDOWN_SEC = 15 * 60


def _rule_id(owner_chat_id: str, game: str, item_name: str) -> str:
    raw = f"{owner_chat_id}:{game}:{item_name.casefold()}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]


def load_targets() -> dict[str, dict[str, Any]]:
    data = market_api.load_json(TARGETS_FILE, {})
    return data if isinstance(data, dict) else {}


def save_targets(data: dict[str, dict[str, Any]]) -> None:
    market_api.atomic_save_json(data, TARGETS_FILE)


def resolve_item_and_game(query: str, preferred_game: str | None = None) -> tuple[str | None, str | None, str]:
    """Resolve user query to exact (market_hash_name, game) using public price feeds."""
    q = " ".join(str(query or "").strip().split())
    if not q:
        return None, None, "نام آیتم خالی است."
    q_low = q.casefold()

    games = [preferred_game] if preferred_game in (market_api.GAME_DOTA, market_api.GAME_CSGO) else [market_api.GAME_DOTA, market_api.GAME_CSGO]
    partial_matches: list[tuple[str, str]] = []

    for g in games:
        prices = market_api.get_prices_map(g)
        orders = market_api.get_buy_orders_map(g)
        all_names = set(prices.keys()) | set(orders.keys())
        for name in all_names:
            if name.casefold() == q_low:
                return name, g, ""
        for name in all_names:
            if q_low in name.casefold():
                partial_matches.append((name, g))

    if len(partial_matches) == 1:
        return partial_matches[0][0], partial_matches[0][1], ""
    if len(partial_matches) > 1:
        # Prefer shortest match
        partial_matches.sort(key=lambda x: len(x[0]))
        samples = "\n".join(f"• <code>{html.escape(n)}</code> ({market_api.GAME_LABELS[g]})" for n, g in partial_matches[:6])
        return None, None, f"چند آیتم مشابه پیدا شد؛ لطفاً نام دقیق‌تر وارد کنید:\n{samples}"
    return None, None, f"آیتمی با نام «{html.escape(q)}» در مارکت پیدا نشد."


def add_or_update_target(
    chat_id: str | int,
    item_query: str,
    min_price: float,
    max_price: float,
    amount: int,
    preferred_game: str | None = None,
) -> tuple[bool, str]:
    cid = str(chat_id).strip()
    if not (math.isfinite(min_price) and math.isfinite(max_price) and min_price > 0 and max_price >= min_price and amount >= 1):
        return False, "❌ مقادیر معتبر نیستند. مثال:\n<code>/target Genuine Weather Rain 8 8.5 2</code>"

    item_name, game, err = resolve_item_and_game(item_query, preferred_game=preferred_game)
    if not item_name or not game:
        return False, f"❌ {err}"

    api_key = market_api.get_trading_key_for_chat(cid, game)
    if not api_key:
        return False, f"⚠️ کلید API ترید {market_api.GAME_LABELS[game]} برای اکانت شما تنظیم نشده است."

    orders_map = market_api.get_buy_orders_map(game)
    rival_top = orders_map.get(item_name, {}).get("price", 0.0)
    desired = _compute_bid_price(min_price, max_price, rival_top)

    res = market_api.set_order(game, item_name, amount, desired, api_key)
    if not res.get("success"):
        return False, f"❌ ثبت اردر در {market_api.GAME_LABELS[game]} ناموفق بود: <code>{html.escape(str(res.get('error') or res))}</code>"

    targets = load_targets()
    rid = _rule_id(cid, game, item_name)
    targets[rid] = {
        "id": rid,
        "owner_chat_id": cid,
        "game": game,
        "item_name": item_name,
        "min_price": round(float(min_price), 3),
        "max_price": round(float(max_price), 3),
        "amount": int(amount),
        "current_price": desired,
        "active": True,
        "created_at": int(time.time()),
        "last_checked_at": int(time.time()),
        "last_note": "ok",
    }
    save_targets(targets)
    record_output("target", f"User {cid} set target {item_name} ({game}) ${min_price}-${max_price} x{amount} -> ${desired}")

    url = market_api.item_search_url(game, item_name)
    return True, (
        f"✅ <b>تارگت ثبت شد</b> ({market_api.GAME_LABELS[game]})\n"
        f"آیتم: <a href='{html.escape(url, quote=True)}'>{html.escape(item_name)}</a>\n"
        f"بازه: <b>${min_price:g}</b> تا <b>${max_price:g}</b> | تعداد: <b>{amount}</b>\n"
        f"قیمت فعلی اردر شما: <b>${desired:.2f}</b> (رقیب #1: ${rival_top:.2f})"
    )


def delete_target(chat_id: str | int, rule_id: str) -> tuple[bool, str]:
    cid = str(chat_id).strip()
    targets = load_targets()
    rule = targets.get(rule_id)
    if not rule or str(rule.get("owner_chat_id")) != cid:
        return False, "ℹ️ این تارگت پیدا نشد."

    game = rule["game"]
    item_name = rule["item_name"]
    api_key = market_api.get_trading_key_for_chat(cid, game)
    if api_key:
        market_api.set_order(game, item_name, 0, 0.0, api_key)

    targets.pop(rule_id, None)
    save_targets(targets)
    record_output("target", f"User {cid} deleted target {item_name} ({game})")
    return True, f"🗑 تارگت <b>{html.escape(item_name)}</b> حذف و اردر آن لغو شد."


def _compute_bid_price(min_price: float, max_price: float, rival_top: float) -> float:
    if rival_top <= 0:
        return round(min_price, 2)
    candidate = round(rival_top + 0.01, 2)
    if candidate < min_price:
        return round(min_price, 2)
    if candidate > max_price:
        return round(max_price, 2)
    return candidate


def build_targets_dashboard(chat_id: str | int) -> tuple[str, dict[str, Any]]:
    cid = str(chat_id).strip()
    targets = load_targets()
    mine = [r for r in targets.values() if str(r.get("owner_chat_id")) == cid]

    lines = ["🎯 <b>مدیریت تارگت‌های خودکار (/target)</b>", ""]
    keyboard: list[list[dict[str, str]]] = []
    if not mine:
        lines.append("هیچ تارگت فعالی برای اکانت شما ثبت نشده است.")
    else:
        for idx, r in enumerate(mine, start=1):
            g_lbl = market_api.GAME_LABELS.get(r["game"], r["game"])
            url = market_api.item_search_url(r["game"], r["item_name"])
            cur_p = float(r.get("current_price") or r["min_price"])
            lines.append(
                f"{idx}. [{g_lbl}] <a href='{html.escape(url, quote=True)}'>{html.escape(r['item_name'])}</a>\n"
                f"   بازه: ${r['min_price']:g}–${r['max_price']:g} | تعداد: {r['amount']} | اردر فعلی: <b>${cur_p:.2f}</b>"
            )
            rid = r["id"]
            keyboard.append([
                {"text": f"✏️ {r['item_name'][:22]}", "callback_data": f"tg:edit:{rid}"},
                {"text": "🗑 حذف", "callback_data": f"tg:del:{rid}"},
            ])

    lines.append("")
    lines.append("دستور سریع: <code>/target Genuine Weather Rain 8 8.5 2</code>")
    keyboard.append([{"text": "➕ افزودن تارگت جدید", "callback_data": "tg:add"}])
    return "\n".join(lines), {"inline_keyboard": keyboard}


def run_reprice_cycle(force: bool = False) -> int:
    """Every 15 minutes, outbid rival #1 by +$0.01 up to max_price."""
    targets = load_targets()
    if not targets:
        return 0
    now = int(time.time())
    updated = 0
    changed_state = False

    orders_cache: dict[str, dict[str, dict[str, float]]] = {}

    for rid, rule in list(targets.items()):
        if not rule.get("active", True):
            continue
        last_chk = int(rule.get("last_checked_at") or 0)
        if not force and (now - last_chk) < REPRICE_COOLDOWN_SEC:
            continue

        cid = str(rule["owner_chat_id"])
        game = rule["game"]
        item_name = rule["item_name"]
        min_p = float(rule["min_price"])
        max_p = float(rule["max_price"])
        amount = int(rule["amount"])
        cur_p = float(rule.get("current_price") or 0.0)

        api_key = market_api.get_trading_key_for_chat(cid, game)
        if not api_key:
            continue

        if game not in orders_cache:
            orders_cache[game] = market_api.get_buy_orders_map(game)
        rival_top = float(orders_cache[game].get(item_name, {}).get("price") or 0.0)

        rule["last_checked_at"] = now
        changed_state = True

        # If rival_top equals our current price, we are already #1
        if cur_p > 0 and abs(rival_top - cur_p) < 0.005:
            continue

        if rival_top > max_p:
            if rule.get("last_note") != "above_max":
                rule["last_note"] = "above_max"
                market_api.send_telegram(
                    f"⚠️ <b>رقیب از سقف تارگت شما بالاتر رفت</b>\n"
                    f"آیتم: <b>{html.escape(item_name)}</b> ({market_api.GAME_LABELS[game]})\n"
                    f"رقیب #1: <b>${rival_top:.2f}</b> | سقف شما: <b>${max_p:.2f}</b>",
                    chat_id=cid,
                )
            desired = round(max_p, 2)
        else:
            rule["last_note"] = "ok"
            desired = _compute_bid_price(min_p, max_p, rival_top)

        if abs(desired - cur_p) >= 0.005:
            res = market_api.set_order(game, item_name, amount, desired, api_key)
            if res.get("success"):
                rule["current_price"] = desired
                updated += 1
                record_output("target-reprice", f"Updated {item_name} ({game}) for {cid}: ${cur_p:.2f} -> ${desired:.2f}")

    if changed_state:
        save_targets(targets)
    return updated
