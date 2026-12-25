"""On-demand Prismatic Gem /list scanner + /alert price-drop alert manager.

Replaces /block and /unblock from the DMarket bot with gem price-drop alerts:
- /list runs the full Playwright Fractal Horns Prismatic Gem scan on demand.
- /alert manages target prices per gem (with inline buttons & direct commands).
- Background check runs silently and ONLY sends a Telegram alert when a gem
  is found at or below its configured target price (never sends the full list
  automatically and never sends "new arcana posted" spam).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import html
import math
import os
from pathlib import Path
import threading
import time
from typing import Any

import market_api
from output_logger import record_output
import scan

BASE_DIR = Path(__file__).resolve().parent
ALERTS_FILE = BASE_DIR / "alerts.json"
ALERT_DEDUP_FILE = BASE_DIR / "gem_alert_sent.json"
ALERT_COOLDOWN_SEC = 6 * 3600  # Do not re-spam identical (gem, url, price) within 6h

_SCAN_LOCK = threading.Lock()

POPULAR_GEMS: tuple[str, ...] = (
    "plushy shag",
    "rubiline",
    "creator's light",
    "cursed black",
    "earth green",
    "miasmatic grey",
    "dungeon doom",
    "ships in the night",
)


def _gem_key_hash(gem_name: str) -> str:
    return hashlib.sha1(gem_name.casefold().encode("utf-8")).hexdigest()[:8]


def load_alerts_state() -> dict[str, Any]:
    raw = market_api.load_json(ALERTS_FILE, None)
    if not isinstance(raw, dict):
        state = {
            "alerts": {},
            "display_max": float(scan.MAX_DISPLAY_PRICE),
            "last_update_id": 0,
            "processed_command_messages": [],
        }
        market_api.atomic_save_json(state, ALERTS_FILE)
        return state
    alerts_raw = raw.get("alerts") if isinstance(raw.get("alerts"), dict) else {}
    alerts: dict[str, float] = {}
    for k, v in alerts_raw.items():
        name = str(k).strip().casefold()
        try:
            price = float(v)
        except (TypeError, ValueError):
            continue
        if name and math.isfinite(price) and price > 0:
            alerts[name] = round(price, 3)
    try:
        display_max = float(raw.get("display_max", scan.MAX_DISPLAY_PRICE))
        if not math.isfinite(display_max) or display_max <= 0:
            display_max = float(scan.MAX_DISPLAY_PRICE)
    except (TypeError, ValueError):
        display_max = float(scan.MAX_DISPLAY_PRICE)
    return {
        "alerts": alerts,
        "display_max": display_max,
        "last_update_id": int(raw.get("last_update_id") or 0),
        "processed_command_messages": list(raw.get("processed_command_messages") or []),
    }


def save_alerts_state(state: dict[str, Any]) -> None:
    market_api.atomic_save_json(state, ALERTS_FILE)


def resolve_gem_name(raw_name: str) -> str:
    cleaned = " ".join(str(raw_name or "").strip().split()).casefold()
    slug = cleaned.replace(" ", "_").replace("'", "")
    if slug in scan.GEM_SLUG_TO_NAME:
        return scan.GEM_SLUG_TO_NAME[slug]
    compact = slug.replace("_", "")
    if compact in scan.GEM_SLUG_TO_NAME:
        return scan.GEM_SLUG_TO_NAME[compact]
    return cleaned


def set_gem_alert(raw_gem: str, price: float) -> tuple[bool, str]:
    gem_name = resolve_gem_name(raw_gem)
    if not gem_name or not math.isfinite(price) or price <= 0:
        return False, "❌ نام جم یا قیمت معتبر نیست.\nمثال: <code>/alert plushy shag 150</code>"
    state = load_alerts_state()
    state["alerts"][gem_name] = round(float(price), 2)
    save_alerts_state(state)
    return True, f"✅ هشدار قیمت <b>{html.escape(gem_name.title())}</b> روی <b>${price:g}</b> تنظیم شد.\nهر وقت زیر این قیمت بیاید، فوری پیام می‌دهم."


def delete_gem_alert(raw_gem: str) -> tuple[bool, str]:
    gem_name = resolve_gem_name(raw_gem)
    if not gem_name:
        return False, "❌ نام جم را وارد کنید.\nمثال: <code>/alert del plushy shag</code>"
    state = load_alerts_state()
    if state["alerts"].pop(gem_name, None) is None:
        return False, f"ℹ️ هشداری برای <b>{html.escape(gem_name)}</b> ثبت نشده بود."
    save_alerts_state(state)
    return True, f"🗑 هشدار قیمت <b>{html.escape(gem_name.title())}</b> حذف شد."


def delete_gem_alert_by_hash(gem_hash: str) -> tuple[bool, str]:
    state = load_alerts_state()
    for gem_name in list(state["alerts"].keys()):
        if _gem_key_hash(gem_name) == gem_hash:
            state["alerts"].pop(gem_name, None)
            save_alerts_state(state)
            return True, f"🗑 هشدار <b>{html.escape(gem_name.title())}</b> حذف شد."
    return False, "ℹ️ این هشدار دیگر وجود ندارد."


def get_gem_by_hash(gem_hash: str) -> str | None:
    state = load_alerts_state()
    for gem_name in state["alerts"].keys():
        if _gem_key_hash(gem_name) == gem_hash:
            return gem_name
    for gem_name in POPULAR_GEMS:
        if _gem_key_hash(gem_name) == gem_hash:
            return gem_name
    return None


def set_display_max(price: float) -> tuple[bool, str]:
    if not math.isfinite(price) or price <= 0:
        return False, "❌ قیمت باید یک عدد مثبت باشد. مثال: <code>/alert max 800</code>"
    state = load_alerts_state()
    state["display_max"] = round(float(price), 2)
    save_alerts_state(state)
    return True, f"✅ سقف نمایش در دستور <code>/list</code> روی <b>${price:g}</b> تنظیم شد."


def build_alerts_dashboard() -> tuple[str, dict[str, Any]]:
    state = load_alerts_state()
    alerts = state["alerts"]
    display_max = state["display_max"]

    lines = [
        "🔔 <b>مدیریت هشدار قیمت جم‌های Prismatic</b>",
        f"سقف نمایش گزارش <code>/list</code>: <b>${display_max:g}</b>",
        "",
    ]
    keyboard: list[list[dict[str, str]]] = []
    if not alerts:
        lines.append("هیچ هشدار قیمتی فعال نیست.")
    else:
        for idx, (gem_name, target_price) in enumerate(sorted(alerts.items()), start=1):
            lines.append(f"{idx}. 💎 <b>{html.escape(gem_name.title())}</b> — زیر <b>${target_price:g}</b>")
            gh = _gem_key_hash(gem_name)
            keyboard.append([
                {"text": f"✏️ {gem_name.title()} (${target_price:g})", "callback_data": f"al:edit:{gh}"},
                {"text": "🗑 حذف", "callback_data": f"al:del:{gh}"},
            ])

    lines.append("")
    lines.append("دستور سریع: <code>/alert plushy shag 150</code> | <code>/alert del plushy shag</code> | <code>/alert max 800</code>")

    keyboard.append([
        {"text": "➕ افزودن هشدار جم", "callback_data": "al:add"},
        {"text": "⚙️ تغییر سقف /list", "callback_data": "al:max"},
    ])
    keyboard.append([
        {"text": "🔄 اسکن فوری /list", "callback_data": "al:scan_now"},
    ])
    return "\n".join(lines), {"inline_keyboard": keyboard}


def build_popular_gems_picker() -> tuple[str, dict[str, Any]]:
    text = (
        "➕ <b>افزودن هشدار قیمت جم</b>\n\n"
        "یکی از جم‌های پرکاربرد زیر را انتخاب کنید، یا نام جم و سقف قیمت را مستقیم بفرستید:\n"
        "مثال: <code>plushy shag 150</code>"
    )
    rows: list[list[dict[str, str]]] = []
    row: list[dict[str, str]] = []
    for gem in POPULAR_GEMS:
        row.append({"text": f"💎 {gem.title()}", "callback_data": f"al:pick:{_gem_key_hash(gem)}"})
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([{"text": "⬅️ بازگشت", "callback_data": "al:home"}])
    return text, {"inline_keyboard": rows}


def _execute_playwright_scan() -> dict[str, Any]:
    """Run the Playwright scan on market.dota2.net using scan.py's engine."""
    # Ensure scan.MARKET_API_KEY reflects current environment
    scan.MARKET_API_KEY = market_api.get_scanner_key(market_api.GAME_DOTA)
    scan.WORKERS = max(1, int(os.environ.get("SCAN_WORKERS", "2")))

    start_time = time.monotonic()
    api_listings = scan.fetch_api_listings()
    targets = scan.build_targets(api_listings)
    raw_candidates: list[tuple[float, str, str, str]] = []
    checked_count = 0
    scan_statuses = {
        "gems": 0,
        "genuinely_empty": 0,
        "timeout": 0,
        "challenge": 0,
        "error": 0,
    }

    if targets:
        workers = min(scan.WORKERS, len(targets))
        chunks = [targets[i::workers] for i in range(workers) if targets[i::workers]]
        with ThreadPoolExecutor(max_workers=len(chunks)) as pool:
            futures = [
                pool.submit(scan.scan_chunk, ch, start_time, worker_id)
                for worker_id, ch in enumerate(chunks, start=1)
            ]
            for fut in as_completed(futures):
                try:
                    c_cnt, c_items, c_statuses = fut.result()
                except Exception as exc:
                    c_cnt, c_items, c_statuses = 0, [], {
                        "gems": 0,
                        "genuinely_empty": 0,
                        "timeout": 0,
                        "challenge": 0,
                        "error": 1,
                    }
                    record_output("gem-scan", f"Worker error: {exc}")
                checked_count += c_cnt
                raw_candidates.extend(c_items)
                for status_name, count in c_statuses.items():
                    scan_statuses[status_name] += count

    all_cheapest_by_gem: dict[str, tuple[float, str, str, str]] = {}
    for price_val, variant, gem_name, item_url in raw_candidates:
        key = gem_name.casefold()
        if key not in all_cheapest_by_gem or price_val < all_cheapest_by_gem[key][0]:
            all_cheapest_by_gem[key] = (price_val, variant, gem_name, item_url)

    elapsed = int(time.monotonic() - start_time)
    return {
        "all_cheapest_by_gem": all_cheapest_by_gem,
        "checked_count": checked_count,
        "total_targets": len(targets),
        "statuses": scan_statuses,
        "elapsed": elapsed,
        "api_active": bool(scan.MARKET_API_KEY),
    }


def _check_and_notify_alerts(all_cheapest_by_gem: dict[str, tuple[float, str, str, str]], alerts: dict[str, float]) -> int:
    if not alerts:
        return 0

    now = int(time.time())
    sent_cache = market_api.load_json(ALERT_DEDUP_FILE, {})
    if not isinstance(sent_cache, dict):
        sent_cache = {}

    # Prune old entries
    sent_cache = {
        k: v for k, v in sent_cache.items()
        if isinstance(v, dict) and (now - int(v.get("ts") or 0)) < ALERT_COOLDOWN_SEC
    }

    hits = []
    for gem_key, (price, variant, gem_label, link) in sorted(all_cheapest_by_gem.items(), key=lambda kv: kv[1][0]):
        target_price = alerts.get(gem_key)
        if target_price is None or price > target_price:
            continue
        prev = sent_cache.get(gem_key)
        if isinstance(prev, dict) and prev.get("url") == link and float(prev.get("price", 999999)) <= price:
            continue
        hits.append((gem_key, price, variant, gem_label, link, target_price))
        sent_cache[gem_key] = {"url": link, "price": price, "ts": now}

    if not hits:
        return 0

    market_api.atomic_save_json(sent_cache, ALERT_DEDUP_FILE)

    alert_lines = ["🔴 <b>هشدار قیمت جم Prismatic (market.dota2.net)</b>:"]
    for _gem_key, price, variant, gem_label, link, target_price in hits:
        alert_lines.append(
            f"🔴 <a href='{html.escape(link, quote=True)}'>{html.escape(gem_label)}</a> "
            f"[{html.escape(variant)}] — <b>${price:.2f}</b> (هدف: ≤ ${target_price:g})"
        )
    msg = "\n".join(alert_lines)

    recipients: list[str] = []
    alert_cid = market_api.get_alert_chat_id()
    if alert_cid:
        recipients.append(alert_cid)
    for cid in market_api.configured_chat_ids():
        if cid not in recipients:
            recipients.append(cid)

    for cid in recipients:
        market_api.send_telegram(msg, chat_id=cid, disable_notification=False)

    record_output("gem-alert", f"Triggered {len(hits)} gem alert(s) to {len(recipients)} chat(s)")
    return len(hits)


def run_on_demand_list_report() -> str:
    """Run the Playwright scan on demand for /list and return the formatted HTML report."""
    if not _SCAN_LOCK.acquire(blocking=False):
        return "⏳ یک اسکن Prismatic Gem همین الان در حال اجراست. لطفاً چند لحظه صبر کنید."
    try:
        state = load_alerts_state()
        display_max = state["display_max"]
        alerts = state["alerts"]
        res = _execute_playwright_scan()
        all_cheapest = res["all_cheapest_by_gem"]
        checked_count = res["checked_count"]
        total_targets = res["total_targets"]
        elapsed = res["elapsed"]
        statuses = res["statuses"]
        api_status = "فعال" if res["api_active"] else "غیرفعال"

        _check_and_notify_alerts(all_cheapest, alerts)

        found = sorted(
            (v for v in all_cheapest.values() if v[0] <= display_max),
            key=lambda x: x[0],
        )

        suspicious = statuses["timeout"] + statuses["challenge"] + statuses["error"]
        confirmed_empty = (checked_count == total_targets) and suspicious == 0

        record_output(
            "gem-list",
            f"checked={checked_count}/{total_targets} elapsed={elapsed}s found_under_{display_max:g}={len(found)}",
        )

        if not found:
            if not total_targets:
                return (
                    f"⚠️ <b>نتیجه اسکن نامعتبر است</b> "
                    f"(هیچ آگهی قابل اسکن دریافت نشد در {elapsed} ثانیه | API: {api_status})."
                )
            if all_cheapest:
                return (
                    f"ℹ️ جمی پیدا شد، اما هیچ آیتم زیر ${display_max:g} وجود ندارد "
                    f"(<b>{checked_count}/{total_targets}</b> آگهی در {elapsed} ثانیه)."
                )
            if confirmed_empty:
                return (
                    f"ℹ️ اسکن انجام شد (<b>{checked_count}/{total_targets}</b> آگهی در {elapsed} ثانیه)، "
                    f"اما جمی پیدا نشد."
                )
            return (
                f"⚠️ <b>نتیجه اسکن ناقص بود</b> "
                f"({checked_count}/{total_targets} بررسی شد؛ {suspicious} تایم‌اوت/خطا در {elapsed} ثانیه)."
            )

        lines = [f"💎 <b>لیست جم‌های Prismatic زیر ${display_max:g}</b> ({len(found)} | {checked_count}/{total_targets} | {elapsed}s):"]
        for price, variant, gem, link in found:
            p_str = f"${price:.2f}".rstrip("0").rstrip(".") if price < 999999.0 else "نامشخص"
            badge = "⭐ " if any(p in gem.lower() for p in scan.PRIORITY_GEMS) else ""
            alert_badge = "🔴 " if price <= alerts.get(gem.casefold(), 0) else ""
            lines.append(
                f"{alert_badge}{badge}<a href='{html.escape(link, quote=True)}'>"
                f"{html.escape(gem)}</a> [{html.escape(variant)}] — <b>{p_str}</b>"
            )
        return "\n".join(lines)
    finally:
        _SCAN_LOCK.release()


def run_silent_alert_cycle() -> int:
    """Silent background check: ONLY runs if alerts exist, ONLY notifies on price hits."""
    state = load_alerts_state()
    alerts = state["alerts"]
    if not alerts:
        return 0
    if not _SCAN_LOCK.acquire(blocking=False):
        return 0
    try:
        res = _execute_playwright_scan()
        hits = _check_and_notify_alerts(res["all_cheapest_by_gem"], alerts)
        record_output(
            "gem-alert-cycle",
            f"silent check done: checked={res['checked_count']}/{res['total_targets']} elapsed={res['elapsed']}s hits={hits}",
        )
        return hits
    finally:
        _SCAN_LOCK.release()
