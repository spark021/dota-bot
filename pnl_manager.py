"""Per-user /balance and realized FIFO /pnl reports for market.dota2.net & market.csgo.com."""

from __future__ import annotations

from collections import deque
import html
import time
from typing import Any

import market_api
from output_logger import record_output


def build_balance_report(chat_id: str | int) -> str:
    cid = str(chat_id).strip()
    slot = market_api.chat_account_slot(cid)
    lines = [f"💰 <b>موجودی حساب شما</b> (اکانت #{slot or '?'})", ""]
    any_key = False

    for game in (market_api.GAME_DOTA, market_api.GAME_CSGO):
        g_lbl = market_api.GAME_LABELS[game]
        key = market_api.get_trading_key_for_chat(cid, game)
        if not key:
            lines.append(f"• <b>{g_lbl}</b>: <i>کلید API تنظیم نشده</i>")
            continue
        any_key = True
        res = market_api.get_money(game, key)
        if res.get("success"):
            money = float(res.get("money") or 0.0)
            settlement = float(res.get("money_settlement") or 0.0)
            cur = str(res.get("currency") or "USD")
            settle_txt = f" (در انتظار تسویه: {settlement:.2f} {cur})" if settlement > 0 else ""
            lines.append(f"• <b>{g_lbl}</b>: <b>${money:.2f}</b> {cur}{settle_txt}")
        else:
            err = html.escape(str(res.get("error") or "خطا"))
            lines.append(f"• <b>{g_lbl}</b>: ❌ {err}")

    if not any_key:
        lines.append("\n⚠️ هیچ کلید API تریدی برای این چت در `.env` تعریف نشده است.")

    return "\n".join(lines)


def _fifo_pnl_from_ops(ops: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute realized FIFO profit/loss from TM-Market operation-history rows."""
    # Sort chronologically oldest -> newest
    cleaned = []
    for row in ops:
        if not isinstance(row, dict):
            continue
        ev = str(row.get("event") or "").lower()
        if ev not in ("buy", "sell"):
            continue
        # Only completed trades (stage == 5 or 2)
        stage = str(row.get("stage") or "")
        if stage and stage not in ("5", "2"):
            continue
        name = str(row.get("market_hash_name") or "").strip()
        if not name:
            continue
        ts = int(row.get("time") or 0)
        cur = str(row.get("currency") or "USD")
        price_raw = row.get("paid") if ev == "buy" else row.get("received")
        if price_raw is None:
            price_raw = row.get("price")
        amount_usd = market_api.units_to_usd(price_raw, cur)
        if amount_usd <= 0:
            continue
        cleaned.append((ts, ev, name, amount_usd))

    cleaned.sort(key=lambda x: x[0])

    inventory: dict[str, deque[float]] = {}
    matched_trades = 0
    total_cost = 0.0
    total_revenue = 0.0
    total_buys = 0
    total_sells = 0

    for _ts, ev, name, amt in cleaned:
        if ev == "buy":
            total_buys += 1
            inventory.setdefault(name, deque()).append(amt)
        elif ev == "sell":
            total_sells += 1
            q = inventory.get(name)
            if q:
                buy_cost = q.popleft()
                matched_trades += 1
                total_cost += buy_cost
                total_revenue += amt

    realized_profit = total_revenue - total_cost
    roi_pct = (realized_profit / total_cost * 100.0) if total_cost > 0 else 0.0
    return {
        "total_buys": total_buys,
        "total_sells": total_sells,
        "matched_trades": matched_trades,
        "total_cost": total_cost,
        "total_revenue": total_revenue,
        "realized_profit": realized_profit,
        "roi_pct": roi_pct,
    }


def build_pnl_report(chat_id: str | int, days: int = 30) -> str:
    cid = str(chat_id).strip()
    now = int(time.time())
    date_from = now - days * 86400

    lines = [f"📈 <b>گزارش سود و زیان واقعی FIFO ({days} روز گذشته)</b>", ""]
    grand_profit = 0.0
    grand_cost = 0.0
    any_data = False

    for game in (market_api.GAME_DOTA, market_api.GAME_CSGO):
        g_lbl = market_api.GAME_LABELS[game]
        key = market_api.get_trading_key_for_chat(cid, game)
        if not key:
            lines.append(f"• <b>{g_lbl}</b>: <i>کلید API تنظیم نشده</i>")
            continue
        res = market_api.operation_history(game, key, date_from, now)
        if not res.get("success"):
            lines.append(f"• <b>{g_lbl}</b>: ❌ {html.escape(str(res.get('error') or 'خطا'))}")
            continue
        ops = res.get("data") or []
        stats = _fifo_pnl_from_ops(ops)
        any_data = True
        grand_profit += stats["realized_profit"]
        grand_cost += stats["total_cost"]
        sign = "+" if stats["realized_profit"] >= 0 else ""
        icon = "🟢" if stats["realized_profit"] >= 0 else "🔴"
        lines.append(
            f"{icon} <b>{g_lbl}</b>:\n"
            f"   خرید: {stats['total_buys']} | فروش: {stats['total_sells']} | معاملات تکمیل‌شده (FIFO): {stats['matched_trades']}\n"
            f"   هزینه: ${stats['total_cost']:.2f} | دریافتی خالص: ${stats['total_revenue']:.2f}\n"
            f"   سود/زیان خالص: <b>{sign}${stats['realized_profit']:.2f}</b> ({sign}{stats['roi_pct']:.1f}%)"
        )

    if any_data and grand_cost > 0:
        g_roi = grand_profit / grand_cost * 100.0
        sign = "+" if grand_profit >= 0 else ""
        lines.append("")
        lines.append(f"🏆 <b>مجموع کل:</b> <b>{sign}${grand_profit:.2f}</b> ({sign}{g_roi:.1f}%)")

    record_output("pnl", f"Generated PnL report for {cid}")
    return "\n".join(lines)
