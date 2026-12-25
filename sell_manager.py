"""Inventory (/inv) and automated competitive auto-sell (/sells) manager for market.dota2.net & market.csgo.com."""

from __future__ import annotations

import html
import math
from pathlib import Path
import time
from typing import Any

import market_api
from output_logger import record_output

BASE_DIR = Path(__file__).resolve().parent
SELLS_FILE = BASE_DIR / "managed_sells.json"
REPRICE_COOLDOWN_SEC = 15 * 60
STALE_DAYS = 3


def load_sells() -> dict[str, dict[str, Any]]:
    data = market_api.load_json(SELLS_FILE, {})
    return data if isinstance(data, dict) else {}


def save_sells(data: dict[str, dict[str, Any]]) -> None:
    market_api.atomic_save_json(data, SELLS_FILE)


def build_inv_picker() -> tuple[str, dict[str, Any]]:
    text = "🎒 <b>انتخاب انبار برای فروش خودکار (/inv)</b>\nکدام بازی را می‌خواهید ببینید؟"
    kb = {
        "inline_keyboard": [
            [
                {"text": "⚔️ انبار Dota 2 (market.dota2.net)", "callback_data": f"inv:game:{market_api.GAME_DOTA}"},
                {"text": "🔫 انبار CS2 (market.csgo.com)", "callback_data": f"inv:game:{market_api.GAME_CSGO}"},
            ],
            [
                {"text": "🔄 رفرش انبار Dota 2", "callback_data": f"inv:refresh:{market_api.GAME_DOTA}"},
                {"text": "🔄 رفرش انبار CS2", "callback_data": f"inv:refresh:{market_api.GAME_CSGO}"},
            ],
        ]
    }
    return text, kb


def build_inventory_view(chat_id: str | int, game: str, page: int = 0) -> tuple[str, dict[str, Any]]:
    cid = str(chat_id).strip()
    api_key = market_api.get_trading_key_for_chat(cid, game)
    g_lbl = market_api.GAME_LABELS[game]
    if not api_key:
        return f"⚠️ کلید API ترید {g_lbl} برای اکانت شما تنظیم نشده است.", {"inline_keyboard": []}

    res = market_api.my_inventory(game, api_key)
    if not res.get("success"):
        return f"❌ دریافت انبار {g_lbl} ناموفق بود: <code>{html.escape(str(res.get('error') or res))}</code>", {"inline_keyboard": []}

    items = [it for it in (res.get("items") or []) if isinstance(it, dict) and int(it.get("tradable") or 0) == 1]
    items.sort(key=lambda x: float(x.get("market_price") or 0.0), reverse=True)

    if not items:
        return f"🎒 انبار قابل فروش {g_lbl} شما خالی است.", {"inline_keyboard": [[{"text": "🔄 رفرش انبار", "callback_data": f"inv:refresh:{game}"}]]}

    per_page = 10
    total_pages = max(1, (len(items) + per_page - 1) // per_page)
    page = max(0, min(page, total_pages - 1))
    slice_items = items[page * per_page : (page + 1) * per_page]

    lines = [f"🎒 <b>انبار قابل فروش {g_lbl}</b> (صفحه {page + 1}/{total_pages} | کل: {len(items)})", ""]
    kb_rows: list[list[dict[str, str]]] = []
    for idx, it in enumerate(slice_items, start=page * per_page + 1):
        name = str(it.get("market_hash_name") or "Unknown")
        mp = float(it.get("market_price") or 0.0)
        asset_id = str(it.get("id") or "")
        lines.append(f"{idx}. <b>{html.escape(name)}</b> — حدود ${mp:.2f}")
        kb_rows.append([
            {"text": f"💰 فروش {name[:26]} (${mp:.2f})", "callback_data": f"inv:sell:{game}:{asset_id}"},
        ])

    nav_row: list[dict[str, str]] = []
    if page > 0:
        nav_row.append({"text": "◀️ قبلی", "callback_data": f"inv:page:{game}:{page - 1}"})
    if page < total_pages - 1:
        nav_row.append({"text": "بعدی ▶️", "callback_data": f"inv:page:{game}:{page + 1}"})
    if nav_row:
        kb_rows.append(nav_row)
    kb_rows.append([{"text": "⬅️ انتخاب بازی", "callback_data": "inv:home"}])

    return "\n".join(lines), {"inline_keyboard": kb_rows}


def _compute_undercut_price(offers: list[dict[str, Any]], floor_price: float, my_current_price: float = 0.0) -> float:
    """Undercut cheapest competitor by $0.01 with Anti-Bait (>6% gap between #1 and #2)."""
    if not offers:
        return round(floor_price, 2)
    prices = [o["price"] for o in offers if o["price"] > 0]
    if not prices:
        return round(floor_price, 2)

    target_comp = prices[0]
    # Anti-Bait: if #1 is more than 6% cheaper than #2, ignore #1 bait and undercut #2
    if len(prices) >= 2 and prices[1] > 0:
        gap_pct = (prices[1] - prices[0]) / prices[1] * 100.0
        if gap_pct > 6.0:
            target_comp = prices[1]

    # If we are already at target_comp, stay there unless there is room
    if my_current_price > 0 and abs(target_comp - my_current_price) < 0.005:
        return round(max(floor_price, my_current_price), 2)

    undercut = round(target_comp - 0.01, 2)
    return round(max(floor_price, undercut), 2)


def list_item_for_auto_sell(
    chat_id: str | int,
    game: str,
    asset_id: str,
    floor_price: float,
) -> tuple[bool, str]:
    cid = str(chat_id).strip()
    if not math.isfinite(floor_price) or floor_price <= 0:
        return False, "❌ کف قیمت معتبر نیست."

    api_key = market_api.get_trading_key_for_chat(cid, game)
    if not api_key:
        return False, f"⚠️ کلید API ترید {market_api.GAME_LABELS[game]} تنظیم نشده است."

    inv = market_api.my_inventory(game, api_key)
    item = next((it for it in (inv.get("items") or []) if str(it.get("id")) == str(asset_id)), None)
    if not item:
        return False, "❌ این آیتم در انبار شما پیدا نشد (شاید قبلاً لیست شده است)."

    item_name = str(item.get("market_hash_name") or "")
    offers = market_api.search_item_offers(game, item_name, api_key=api_key)
    list_price = _compute_undercut_price(offers, floor_price)

    res = market_api.add_to_sale(game, asset_id, list_price, api_key)
    if not res.get("success"):
        return False, f"❌ ثبت فروش ناموفق بود: <code>{html.escape(str(res.get('error') or res))}</code>"

    item_id = str(res.get("item_id") or asset_id)
    sells = load_sells()
    sells[item_id] = {
        "item_id": item_id,
        "asset_id": str(asset_id),
        "owner_chat_id": cid,
        "game": game,
        "item_name": item_name,
        "floor_price": round(float(floor_price), 3),
        "current_price": list_price,
        "auto_reprice": True,
        "listed_at": int(time.time()),
        "last_checked_at": int(time.time()),
        "stale_alerted": False,
    }
    save_sells(sells)
    record_output("sell", f"User {cid} listed {item_name} ({game}) at ${list_price:.2f} (floor=${floor_price:g})")
    return True, (
        f"✅ <b>آیتم برای فروش خودکار ثبت شد</b> ({market_api.GAME_LABELS[game]})\n"
        f"آیتم: <b>{html.escape(item_name)}</b>\n"
        f"قیمت فعلی: <b>${list_price:.2f}</b> | کف قیمت: <b>${floor_price:g}</b>"
    )


def build_sells_dashboard(chat_id: str | int) -> tuple[str, dict[str, Any]]:
    cid = str(chat_id).strip()
    sells = load_sells()
    mine = [s for s in sells.values() if str(s.get("owner_chat_id")) == cid]

    lines = ["🏷 <b>مدیریت فروش‌های خودکار (/sells)</b>", ""]
    kb_rows: list[list[dict[str, str]]] = []
    if not mine:
        lines.append("هیچ فروش خودکار فعالی ثبت نشده است. از <code>/inv</code> آیتم‌هایتان را لیست کنید.")
    else:
        for idx, s in enumerate(mine, start=1):
            g_lbl = market_api.GAME_LABELS.get(s["game"], s["game"])
            status_icon = "🟢" if s.get("auto_reprice", True) else "⏸"
            iid = s["item_id"]
            lines.append(
                f"{idx}. {status_icon} [{g_lbl}] <b>{html.escape(s['item_name'])}</b>\n"
                f"   قیمت فعلی: <b>${float(s.get('current_price') or 0):.2f}</b> | کف: <b>${float(s['floor_price']):g}</b>"
            )
            kb_rows.append([
                {"text": f"✏️ کف ({s['item_name'][:14]})", "callback_data": f"sl:floor:{iid}"},
                {"text": "⏸/▶️ خودکار", "callback_data": f"sl:tog:{iid}"},
                {"text": "🗑 حذف از فروش", "callback_data": f"sl:rm:{iid}"},
            ])

    kb_rows.append([{"text": "🎒 باز کردن انبار (/inv)", "callback_data": "inv:home"}])
    return "\n".join(lines), {"inline_keyboard": kb_rows}


def toggle_auto_reprice(chat_id: str | int, item_id: str) -> tuple[bool, str]:
    cid = str(chat_id).strip()
    sells = load_sells()
    s = sells.get(item_id)
    if not s or str(s.get("owner_chat_id")) != cid:
        return False, "ℹ️ این فروش پیدا نشد."
    s["auto_reprice"] = not bool(s.get("auto_reprice", True))
    save_sells(sells)
    state_str = "فعال" if s["auto_reprice"] else "متوقف"
    return True, f"✅ تغییر قیمت خودکار برای <b>{html.escape(s['item_name'])}</b> {state_str} شد."


def update_sell_floor(chat_id: str | int, item_id: str, new_floor: float) -> tuple[bool, str]:
    cid = str(chat_id).strip()
    if not math.isfinite(new_floor) or new_floor <= 0:
        return False, "❌ کف قیمت معتبر نیست."
    sells = load_sells()
    s = sells.get(item_id)
    if not s or str(s.get("owner_chat_id")) != cid:
        return False, "ℹ️ این فروش پیدا نشد."
    s["floor_price"] = round(float(new_floor), 3)
    save_sells(sells)
    return True, f"✅ کف قیمت <b>{html.escape(s['item_name'])}</b> روی <b>${new_floor:g}</b> تنظیم شد."


def remove_from_sale(chat_id: str | int, item_id: str) -> tuple[bool, str]:
    cid = str(chat_id).strip()
    sells = load_sells()
    s = sells.get(item_id)
    if not s or str(s.get("owner_chat_id")) != cid:
        return False, "ℹ️ این فروش پیدا نشد."
    api_key = market_api.get_trading_key_for_chat(cid, s["game"])
    if api_key:
        market_api.set_price(s["game"], item_id, 0.0, api_key)
    name = s["item_name"]
    sells.pop(item_id, None)
    save_sells(sells)
    return True, f"🗑 <b>{html.escape(name)}</b> از فروش برداشته شد."


def run_sell_cycle(force: bool = False) -> int:
    """Every 15 minutes, reprice active auto-sell items & alert on stale capital locks (>=3 days)."""
    sells = load_sells()
    if not sells:
        return 0
    now = int(time.time())
    updated = 0
    changed = False

    for iid, s in list(sells.items()):
        if not s.get("auto_reprice", True):
            continue
        last_chk = int(s.get("last_checked_at") or 0)
        if not force and (now - last_chk) < REPRICE_COOLDOWN_SEC:
            continue

        cid = str(s["owner_chat_id"])
        game = s["game"]
        item_name = s["item_name"]
        floor_p = float(s["floor_price"])
        cur_p = float(s.get("current_price") or 0.0)
        api_key = market_api.get_trading_key_for_chat(cid, game)
        if not api_key:
            continue

        s["last_checked_at"] = now
        changed = True

        # Check stale capital lock (>= 3 days)
        listed_at = int(s.get("listed_at") or now)
        if not s.get("stale_alerted") and (now - listed_at) >= STALE_DAYS * 86400:
            s["stale_alerted"] = True
            market_api.send_telegram(
                f"⏳ <b>هشدار قفل سرمایه ({STALE_DAYS}+ روز)</b>\n"
                f"آیتم <b>{html.escape(item_name)}</b> ({market_api.GAME_LABELS[game]}) بیش از {STALE_DAYS} روز است فروش نرفته.\n"
                f"قیمت فعلی: ${cur_p:.2f} | کف: ${floor_p:g}",
                chat_id=cid,
            )

        offers = market_api.search_item_offers(game, item_name, api_key=api_key)
        desired = _compute_undercut_price(offers, floor_p, my_current_price=cur_p)
        if abs(desired - cur_p) >= 0.005:
            res = market_api.set_price(game, iid, desired, api_key)
            if res.get("success"):
                s["current_price"] = desired
                updated += 1
                record_output("sell-reprice", f"Repriced {item_name} ({game}) for {cid}: ${cur_p:.2f} -> ${desired:.2f}")
            elif "not_found" in str(res.get("error", "")).lower():
                # Item was sold or manually removed
                sells.pop(iid, None)

    if changed:
        save_sells(sells)
    return updated
