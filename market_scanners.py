"""Market report scanners for market.dota2.net & market.csgo.com.

Implements:
- /weather  (Dota 2 Weather effects)
- /arcana   (Dota 2 Arcana variants, >3% net profit)
- /immortal (Dota 2 Immortal items $0.80-$300, >7% net profit + sales history filter)
- /csgo     (CS2 skins on market.csgo.com $0.50-$1000, >=5% net profit + sales history filter)
- /sold     (30-day Fractal Horns of Inner Abysm sales history)
"""

from __future__ import annotations

from datetime import datetime, timezone
import html
import re
import statistics
import time
from typing import Any

import market_api
from output_logger import record_output

FEE_FACTOR = market_api.NET_PAYOUT_FACTOR  # 0.95 (5% market fee)

WEATHER_ITEMS: tuple[str, ...] = (
    "Genuine Weather Rain",
    "Genuine Weather Ash",
    "Genuine Weather Moonbeam",
    "Genuine Weather Spring",
    "Genuine Weather Harvest",
    "Genuine Weather Sirocco",
    "Genuine Weather Pestilence",
    "Genuine Weather Aurora",
    "Genuine Weather Snow",
)

ARCANA_ITEMS: tuple[str, ...] = (
    "Fractal Horns of Inner Abysm",
    "Demon Eater",
    "Blades of Voth Domosh",
    "Swine of the Sunken Galley",
    "Tempest Helm of the Thundergod",
    "Frost Avalanche",
    "Manifold Paradox",
    "Great Sage's Reckoning",
    "Bladeform Legacy",
    "Fiery Soul of the Slayer",
    "The Magus Cypher",
    "Feast of Abscession",
    "Flockheart's Gamble",
    "Compass of the Rising Gale",
    "One True King",
    "Claszian Apostasy",
    "Crown of the Fall",
)

ARCANA_SET = {name.casefold() for name in ARCANA_ITEMS}
QUALITY_PREFIXES: tuple[str, ...] = ("Inscribed", "Autographed", "Exalted")

DOTA_BAD_QUALITY_RE = re.compile(
    r"^(Corrupted|Unusual|Heroic|Genuine|Auspicious|Frozen|Cursed|Infused|Elder|Legacy|Self-Made|Ascendant|Favor)\b",
    re.IGNORECASE,
)
DOTA_BAD_KEYWORDS_RE = re.compile(
    r"\b(Treasure|Bundle|Courier|Chest|Crate|Cache|Sticker|Autograph|Loading Screen|"
    r"Taunt|Ward|Music Pack|Announcer|Weather|Cursor|Effigy|Gem|Rune|Pack|Ticket|"
    r"Emoticon|HUD|Pennant|Tool|Charm|Trove|Carafe|Lockless|Trust of the Benefactor|"
    r"Player Card|Voice Line|Spray|Foil|Holo|Glitter|Gold)\b",
    re.IGNORECASE,
)

CSGO_BAD_KEYWORDS_RE = re.compile(
    r"\b(Souvenir|Sticker|Sealed Graffiti|Graffiti|Patch|Music Kit|Pin|Pass|"
    r"Capsule|Package|Case|Key|Name Tag|Storage Unit|StatTrak™ Swap Tool|Charm)\b",
    re.IGNORECASE,
)


def _calc_profit(buy_order: float, listing: float) -> tuple[float, float, float]:
    net_payout = listing * FEE_FACTOR
    profit = net_payout - buy_order
    profit_pct = (profit / buy_order * 100.0) if buy_order > 0 else 0.0
    return net_payout, profit, profit_pct


def _split_dota_quality(hash_name: str) -> tuple[str, str]:
    for prefix in QUALITY_PREFIXES:
        if hash_name.startswith(prefix + " "):
            return prefix, hash_name[len(prefix) + 1 :].strip()
    return "Standard", hash_name


def _analyze_history(info: dict[str, Any] | None, days: int = 30) -> dict[str, Any]:
    """Analyze sales history from get-list-items-info."""
    if not isinstance(info, dict):
        return {"count": 0, "avg": 0.0, "median": 0.0, "recent_avg": 0.0, "downtrend_pct": 0.0}
    raw_hist = info.get("history") or []
    cutoff = time.time() - days * 86400
    prices: list[tuple[int, float]] = []
    for row in raw_hist:
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            continue
        try:
            ts = int(row[0])
            pr = float(row[1])
        except (TypeError, ValueError):
            continue
        if pr > 0 and ts >= cutoff:
            prices.append((ts, pr))
    if not prices:
        avg_fallback = float(info.get("average") or 0.0)
        return {"count": 0, "avg": avg_fallback, "median": avg_fallback, "recent_avg": avg_fallback, "downtrend_pct": 0.0}

    prices.sort(key=lambda x: x[0])
    vals = [p for _, p in prices]
    avg = sum(vals) / len(vals)
    med = statistics.median(vals)
    recent_slice = vals[-min(5, len(vals)) :]
    recent_avg = sum(recent_slice) / len(recent_slice)
    downtrend_pct = ((med - recent_avg) / med * 100.0) if med > 0 else 0.0
    return {
        "count": len(vals),
        "avg": avg,
        "median": med,
        "recent_avg": recent_avg,
        "downtrend_pct": downtrend_pct,
    }


def _fmt_price(val: float) -> str:
    return f"${val:.2f}"


# ---------------------------------------------------------------------------
# /weather
# ---------------------------------------------------------------------------

def build_weather_report() -> tuple[str, list[dict[str, Any]]]:
    prices = market_api.get_prices_map(market_api.GAME_DOTA)
    orders = market_api.get_buy_orders_map(market_api.GAME_DOTA)
    if not prices:
        return "⚠️ دریافت لیست قیمت‌ها از market.dota2.net ناموفق بود.", []

    rows = []
    for name in WEATHER_ITEMS:
        p_info = prices.get(name)
        o_info = orders.get(name)
        listing = p_info["price"] if p_info else 0.0
        buy_order = o_info["price"] if o_info else 0.0
        vol = int(p_info["volume"]) if p_info else 0
        net_payout, profit, profit_pct = _calc_profit(buy_order, listing) if (buy_order > 0 and listing > 0) else (0.0, 0.0, -999.0)
        rows.append({
            "name": name,
            "listing": listing,
            "buy_order": buy_order,
            "volume": vol,
            "profit": profit,
            "profit_pct": profit_pct,
            "url": market_api.item_search_url(market_api.GAME_DOTA, name),
        })

    rows.sort(key=lambda r: r["profit_pct"], reverse=True)

    lines = ["🌦 <b>گزارش Weather (market.dota2.net)</b>", ""]
    quick_items: list[dict[str, Any]] = []
    for idx, r in enumerate(rows, start=1):
        link = f"<a href='{html.escape(r['url'], quote=True)}'>{html.escape(r['name'])}</a>"
        if r["listing"] > 0 and r["buy_order"] > 0:
            sign = "+" if r["profit_pct"] >= 0 else ""
            badge = "🟢" if r["profit_pct"] >= 5.0 else ("🟡" if r["profit_pct"] > 0 else "⚪️")
            lines.append(
                f"{idx}. {badge} {link}\n"
                f"   تارگت: <b>{_fmt_price(r['buy_order'])}</b> | فروش: <b>{_fmt_price(r['listing'])}</b> (موجودی: {r['volume']})\n"
                f"   سود خالص (بعد از ۵٪): <b>{sign}{r['profit_pct']:.1f}%</b> ({sign}${r['profit']:.2f})"
            )
            quick_items.append({
                "game": market_api.GAME_DOTA,
                "name": r["name"],
                "target": r["buy_order"],
                "listing": r["listing"],
            })
        elif r["listing"] > 0:
            lines.append(f"{idx}. ⚪️ {link} — فروش: <b>{_fmt_price(r['listing'])}</b> (بدون تارگت)")
        else:
            lines.append(f"{idx}. ⚪️ {link} — موجود نیست")

    record_output("weather", f"Generated weather report ({len(rows)} items)")
    return "\n".join(lines), quick_items[:10]


# ---------------------------------------------------------------------------
# /arcana
# ---------------------------------------------------------------------------

def build_arcana_report(min_profit_pct: float = 3.0) -> tuple[str, list[dict[str, Any]]]:
    prices = market_api.get_prices_map(market_api.GAME_DOTA)
    orders = market_api.get_buy_orders_map(market_api.GAME_DOTA)
    if not prices:
        return "⚠️ دریافت لیست قیمت‌ها از market.dota2.net ناموفق بود.", []

    all_variant_names: list[str] = []
    for base in ARCANA_ITEMS:
        all_variant_names.append(base)
        for prefix in QUALITY_PREFIXES:
            all_variant_names.append(f"{prefix} {base}")

    present_names = [n for n in all_variant_names if n in prices and n in orders]
    hist_map = market_api.get_list_items_info(market_api.GAME_DOTA, present_names)

    models = []
    for base in ARCANA_ITEMS:
        variants_data = []
        best_pct = -999.0
        for quality in ("Standard",) + QUALITY_PREFIXES:
            full_name = base if quality == "Standard" else f"{quality} {base}"
            p_info = prices.get(full_name)
            o_info = orders.get(full_name)
            if not p_info or not o_info:
                continue
            listing = p_info["price"]
            buy_order = o_info["price"]
            if listing <= 0 or buy_order <= 0:
                continue
            hist = _analyze_history(hist_map.get(full_name))
            # Reject extreme listing spikes (>2.5x recent average when history exists)
            if hist["count"] >= 3 and hist["avg"] > 0 and listing > hist["avg"] * 2.5:
                continue
            _, profit, profit_pct = _calc_profit(buy_order, listing)
            variants_data.append({
                "quality": quality,
                "full_name": full_name,
                "buy_order": buy_order,
                "listing": listing,
                "volume": int(p_info["volume"]),
                "profit": profit,
                "profit_pct": profit_pct,
                "sales_30d": hist["count"],
                "avg_30d": hist["avg"],
                "url": market_api.item_search_url(market_api.GAME_DOTA, full_name),
            })
            if profit_pct > best_pct:
                best_pct = profit_pct

        if variants_data and best_pct > min_profit_pct:
            variants_data.sort(key=lambda v: v["profit_pct"], reverse=True)
            models.append({"base": base, "best_pct": best_pct, "variants": variants_data})

    models.sort(key=lambda m: m["best_pct"], reverse=True)

    if not models:
        return f"ℹ️ در حال حاضر هیچ Arcana با سود خالص بالای {min_profit_pct:g}% در market.dota2.net پیدا نشد.", []

    lines = [f"🔥 <b>فرصت‌های Arcana (market.dota2.net | سود &gt; {min_profit_pct:g}%)</b> — {len(models)} مدل", ""]
    quick_items: list[dict[str, Any]] = []
    for idx, m in enumerate(models, start=1):
        lines.append(f"<b>{idx}. {html.escape(m['base'])}</b> (بهترین سود: <b>+{m['best_pct']:.1f}%</b>)")
        for v in m["variants"]:
            sign = "+" if v["profit_pct"] >= 0 else ""
            star = "🟢" if v["profit_pct"] > min_profit_pct else "⚪️"
            link = f"<a href='{html.escape(v['url'], quote=True)}'>{html.escape(v['quality'])}</a>"
            sales_txt = f" | فروش۳۰روز: {v['sales_30d']}" if v["sales_30d"] else ""
            lines.append(
                f"   {star} {link}: تارگت <b>{_fmt_price(v['buy_order'])}</b> → "
                f"فروش <b>{_fmt_price(v['listing'])}</b> | <b>{sign}{v['profit_pct']:.1f}%</b> ({sign}${v['profit']:.2f}){sales_txt}"
            )
        top_v = m["variants"][0]
        quick_items.append({
            "game": market_api.GAME_DOTA,
            "name": top_v["full_name"],
            "target": top_v["buy_order"],
            "listing": top_v["listing"],
        })
        lines.append("")

    record_output("arcana", f"Found {len(models)} qualifying Arcana models")
    return "\n".join(lines).strip(), quick_items[:10]


# ---------------------------------------------------------------------------
# /immortal
# ---------------------------------------------------------------------------

def build_immortal_report(
    min_price: float = 0.80,
    max_price: float = 300.0,
    min_profit_pct: float = 7.0,
    max_results: int = 35,
) -> tuple[str, list[dict[str, Any]]]:
    prices = market_api.get_prices_map(market_api.GAME_DOTA)
    orders = market_api.get_buy_orders_map(market_api.GAME_DOTA)
    if not prices or not orders:
        return "⚠️ دریافت لیست قیمت‌ها از market.dota2.net ناموفق بود.", []

    # Step 1: fast local pre-filter across all ~23k Dota 2 items
    raw_candidates: list[dict[str, Any]] = []
    for name, p_info in prices.items():
        if DOTA_BAD_QUALITY_RE.search(name) or DOTA_BAD_KEYWORDS_RE.search(name):
            continue
        quality, base = _split_dota_quality(name)
        if base.casefold() in ARCANA_SET:
            continue
        o_info = orders.get(name)
        if not o_info:
            continue
        buy_order = o_info["price"]
        listing = p_info["price"]
        volume = int(p_info["volume"])
        if buy_order < min_price or buy_order > max_price:
            continue
        if volume < 2 or listing <= buy_order:
            continue
        _, profit, profit_pct = _calc_profit(buy_order, listing)
        if profit_pct <= min_profit_pct or profit_pct > 250.0:
            continue
        raw_candidates.append({
            "name": name,
            "base": base,
            "quality": quality,
            "buy_order": buy_order,
            "listing": listing,
            "volume": volume,
            "profit": profit,
            "profit_pct": profit_pct,
        })

    if not raw_candidates:
        return f"ℹ️ در حال حاضر آیتم دوتا ۲ سودآور (بالای {min_profit_pct:g}% در بازه ${min_price:g}–${max_price:g}) پیدا نشد.", []

    # Step 2: check real sales history for top 100 candidates (2 fast batched API calls)
    raw_candidates.sort(key=lambda c: c["profit_pct"], reverse=True)
    top_to_verify = raw_candidates[:100]
    hist_map = market_api.get_list_items_info(
        market_api.GAME_DOTA, [c["name"] for c in top_to_verify]
    )

    verified: list[dict[str, Any]] = []
    for c in top_to_verify:
        hist = _analyze_history(hist_map.get(c["name"]))
        # Liquidity & anti-spike & anti-downtrend checks
        min_sales = 3 if c["buy_order"] < 20.0 else (2 if c["buy_order"] < 80.0 else 1)
        if hist["count"] < min_sales:
            continue
        if hist["median"] > 0 and c["listing"] > hist["median"] * 2.2:
            continue
        if hist["downtrend_pct"] > 12.0:
            continue
        # Evaluate conservative sell price capped by historical median/recent average
        conservative_sell = min(c["listing"], max(hist["median"], hist["recent_avg"]) * 1.05) if hist["median"] > 0 else c["listing"]
        _, real_profit, real_pct = _calc_profit(c["buy_order"], conservative_sell)
        if real_pct <= min_profit_pct:
            continue
        c["sales_30d"] = hist["count"]
        c["median_30d"] = hist["median"]
        c["real_profit"] = real_profit
        c["real_pct"] = real_pct
        c["url"] = market_api.item_search_url(market_api.GAME_DOTA, c["name"])
        verified.append(c)

    verified.sort(key=lambda c: c["real_pct"], reverse=True)
    verified = verified[:max_results]

    if not verified:
        return (
            f"ℹ️ از بین {len(raw_candidates)} کاندید اولیه، موردی با تاریخچه فروش و نقدشوندگی معتبر "
            f"(سود خالص &gt; {min_profit_pct:g}%) پیدا نشد."
        ), []

    lines = [
        f"💎 <b>فرصت‌های سود Dota 2 / Immortal (market.dota2.net)</b>",
        f"بازه: ${min_price:g}–${max_price:g} | سود خالص &gt; {min_profit_pct:g}% | تاییدشده با فروش واقعی: <b>{len(verified)}</b>",
        "",
    ]
    quick_items: list[dict[str, Any]] = []
    for idx, c in enumerate(verified, start=1):
        link = f"<a href='{html.escape(c['url'], quote=True)}'>{html.escape(c['name'])}</a>"
        lines.append(
            f"{idx}. 🟢 {link}\n"
            f"   تارگت: <b>{_fmt_price(c['buy_order'])}</b> → فروش: <b>{_fmt_price(c['listing'])}</b> "
            f"(میانه۳۰روز: {_fmt_price(c['median_30d'])} | فروش: {c['sales_30d']} | موجودی: {c['volume']})\n"
            f"   سود محافظه‌کارانه: <b>+{c['real_pct']:.1f}%</b> (+${c['real_profit']:.2f})"
        )
        quick_items.append({
            "game": market_api.GAME_DOTA,
            "name": c["name"],
            "target": c["buy_order"],
            "listing": c["listing"],
        })

    record_output("immortal", f"Found {len(verified)} verified Dota 2 opportunities")
    return "\n".join(lines), quick_items[:10]


# ---------------------------------------------------------------------------
# /csgo
# ---------------------------------------------------------------------------

def build_csgo_report(
    min_price: float = 0.50,
    max_price: float = 1000.0,
    min_profit_pct: float = 5.0,
    max_results: int = 35,
) -> tuple[str, list[dict[str, Any]]]:
    prices = market_api.get_prices_map(market_api.GAME_CSGO)
    orders = market_api.get_buy_orders_map(market_api.GAME_CSGO)
    if not prices or not orders:
        return "⚠️ دریافت لیست قیمت‌ها از market.csgo.com ناموفق بود.", []

    raw_candidates: list[dict[str, Any]] = []
    for name, p_info in prices.items():
        if CSGO_BAD_KEYWORDS_RE.search(name):
            continue
        o_info = orders.get(name)
        if not o_info:
            continue
        buy_order = o_info["price"]
        listing = p_info["price"]
        volume = int(p_info["volume"])
        if buy_order < min_price or buy_order > max_price:
            continue
        if volume < 2 or listing <= buy_order:
            continue
        _, profit, profit_pct = _calc_profit(buy_order, listing)
        if profit_pct < min_profit_pct or profit_pct > 200.0:
            continue
        raw_candidates.append({
            "name": name,
            "buy_order": buy_order,
            "listing": listing,
            "volume": volume,
            "profit": profit,
            "profit_pct": profit_pct,
        })

    if not raw_candidates:
        return f"ℹ️ در حال حاضر آیتم CS2 سودآور (≥ {min_profit_pct:g}% در بازه ${min_price:g}–${max_price:g}) پیدا نشد.", []

    raw_candidates.sort(key=lambda c: c["profit_pct"], reverse=True)
    top_to_verify = raw_candidates[:100]

    csgo_key = market_api.get_scanner_key(market_api.GAME_CSGO)
    hist_map = market_api.get_list_items_info(
        market_api.GAME_CSGO, [c["name"] for c in top_to_verify], api_key=csgo_key
    ) if csgo_key else {}

    verified: list[dict[str, Any]] = []
    for c in top_to_verify:
        if hist_map:
            hist = _analyze_history(hist_map.get(c["name"]))
            min_sales = 5 if c["buy_order"] < 20.0 else (2 if c["buy_order"] < 100.0 else 1)
            if hist["count"] < min_sales:
                continue
            if hist["median"] > 0 and c["listing"] > hist["median"] * 2.0:
                continue
            if hist["downtrend_pct"] > 8.0:
                continue
            conservative_sell = min(c["listing"], max(hist["median"], hist["recent_avg"]) * 1.03) if hist["median"] > 0 else c["listing"]
            _, real_profit, real_pct = _calc_profit(c["buy_order"], conservative_sell)
            if real_pct < min_profit_pct:
                continue
            c["sales_30d"] = hist["count"]
            c["median_30d"] = hist["median"]
            c["real_profit"] = real_profit
            c["real_pct"] = real_pct
        else:
            # Public-only fallback if CSGO API key is not configured yet
            if c["volume"] < 5:
                continue
            c["sales_30d"] = 0
            c["median_30d"] = 0.0
            c["real_profit"] = c["profit"]
            c["real_pct"] = c["profit_pct"]

        c["url"] = market_api.item_search_url(market_api.GAME_CSGO, c["name"])
        verified.append(c)

    verified.sort(key=lambda c: c["real_pct"], reverse=True)
    verified = verified[:max_results]

    if not verified:
        return (
            f"ℹ️ از بین {len(raw_candidates)} کاندید اولیه CS2، موردی با نقدشوندگی و سود ≥ {min_profit_pct:g}% تایید نشد."
        ), []

    note = "" if csgo_key else "\n⚠️ <i>کلید API سایت market.csgo.com هنوز تنظیم نشده؛ فیلتر تاریخچه فروش غیرفعال است.</i>"
    lines = [
        f"🔫 <b>فرصت‌های سود CS2 / CS:GO (market.csgo.com)</b>",
        f"بازه: ${min_price:g}–${max_price:g} | سود خالص ≥ {min_profit_pct:g}% | نتایج: <b>{len(verified)}</b>{note}",
        "",
    ]
    quick_items: list[dict[str, Any]] = []
    for idx, c in enumerate(verified, start=1):
        link = f"<a href='{html.escape(c['url'], quote=True)}'>{html.escape(c['name'])}</a>"
        hist_txt = f" (میانه۳۰روز: {_fmt_price(c['median_30d'])} | فروش: {c['sales_30d']})" if c["sales_30d"] else f" (موجودی: {c['volume']})"
        lines.append(
            f"{idx}. 🟢 {link}\n"
            f"   تارگت: <b>{_fmt_price(c['buy_order'])}</b> → فروش: <b>{_fmt_price(c['listing'])}</b>{hist_txt}\n"
            f"   سود خالص (بعد از ۵٪): <b>+{c['real_pct']:.1f}%</b> (+${c['real_profit']:.2f})"
        )
        quick_items.append({
            "game": market_api.GAME_CSGO,
            "name": c["name"],
            "target": c["buy_order"],
            "listing": c["listing"],
        })

    record_output("csgo", f"Found {len(verified)} CS2 opportunities (key={'yes' if csgo_key else 'no'})")
    return "\n".join(lines), quick_items[:10]


# ---------------------------------------------------------------------------
# /sold (30-day Fractal Horns of Inner Abysm sales history)
# ---------------------------------------------------------------------------

def build_sold_report(days: int = 30) -> str:
    dota_key = market_api.get_scanner_key(market_api.GAME_DOTA)
    if not dota_key:
        return "⚠️ کلید API سایت market.dota2.net تنظیم نشده است."

    variants = [
        "Fractal Horns of Inner Abysm",
        "Inscribed Fractal Horns of Inner Abysm",
        "Exalted Fractal Horns of Inner Abysm",
        "Autographed Fractal Horns of Inner Abysm",
    ]
    info_map = market_api.get_list_items_info(market_api.GAME_DOTA, variants, api_key=dota_key)
    if not info_map:
        return "⚠️ دریافت تاریخچه فروش Fractal Horns از market.dota2.net ناموفق بود."

    cutoff = time.time() - days * 86400
    all_sales: list[tuple[int, str, float]] = []
    summary_lines = [f"📊 <b>تاریخچه فروش {days} روزه Fractal Horns (market.dota2.net)</b>", ""]

    for name in variants:
        info = info_map.get(name)
        if not info:
            continue
        q, _ = _split_dota_quality(name)
        rows = []
        for entry in info.get("history") or []:
            if isinstance(entry, (list, tuple)) and len(entry) >= 2:
                try:
                    ts = int(entry[0])
                    pr = float(entry[1])
                except (TypeError, ValueError):
                    continue
                if pr > 0 and ts >= cutoff:
                    rows.append((ts, pr))
                    all_sales.append((ts, q, pr))
        if rows:
            vals = [p for _, p in rows]
            summary_lines.append(
                f"• <b>{q}</b>: {len(vals)} فروش | کمینه ${_min_max(vals)[0]:.2f} | "
                f"بیشینه ${_min_max(vals)[1]:.2f} | میانگین ${sum(vals)/len(vals):.2f}"
            )

    if not all_sales:
        return f"ℹ️ در {days} روز گذشته فروشی برای Fractal Horns در API ثبت نشده است."

    # Show notable / recent sales (highest-price likely colored gems + most recent 25)
    all_sales.sort(key=lambda x: x[0], reverse=True)
    summary_lines.append("")
    summary_lines.append("🕒 <b>آخرین فروش‌های ثبت‌شده (جدیدترین ۲۰ مورد):</b>")
    for ts, q, pr in all_sales[:20]:
        dt_str = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
        star = "💎 " if pr >= 35.0 else ""
        summary_lines.append(f"{star}<code>{dt_str}</code> [{q}] — <b>${pr:.2f}</b>")

    record_output("sold", f"Generated /sold report with {len(all_sales)} sales")
    return "\n".join(summary_lines)


def _min_max(vals: list[float]) -> tuple[float, float]:
    return min(vals), max(vals)
