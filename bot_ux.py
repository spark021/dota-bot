"""Interactive UX helpers: /status, /help, pause/resume control, wizards, and quick-target buttons."""

from __future__ import annotations

import hashlib
import html
from pathlib import Path
import time
from typing import Any

import buy_manager
import gem_alerts
import market_api
import sell_manager
import target_manager

BASE_DIR = Path(__file__).resolve().parent
UX_STATE_FILE = BASE_DIR / "bot_ux_state.json"
CONTROL_STATE_FILE = BASE_DIR / "bot_control.json"
WIZARD_TTL_SEC = 1800
MAX_CACHED_QUICK_TARGETS = 300


def load_control_state() -> dict[str, Any]:
    raw = market_api.load_json(CONTROL_STATE_FILE, {})
    if not isinstance(raw, dict):
        raw = {}
    return {
        "paused": bool(raw.get("paused", False)),
        "started_at": int(raw.get("started_at") or 0),
        "last_cycles": dict(raw.get("last_cycles") or {}) if isinstance(raw.get("last_cycles"), dict) else {},
    }


def save_control_state(state: dict[str, Any]) -> None:
    market_api.atomic_save_json(state, CONTROL_STATE_FILE)


def mark_runner_started() -> None:
    st = load_control_state()
    st["started_at"] = int(time.time())
    save_control_state(st)


def record_cycle(name: str) -> None:
    st = load_control_state()
    st["last_cycles"][name] = int(time.time())
    save_control_state(st)


def is_automation_paused() -> bool:
    return bool(load_control_state().get("paused", False))


def toggle_automation_pause() -> bool:
    st = load_control_state()
    st["paused"] = not bool(st.get("paused", False))
    save_control_state(st)
    return st["paused"]


def load_ux_state() -> dict[str, Any]:
    raw = market_api.load_json(UX_STATE_FILE, {})
    if not isinstance(raw, dict):
        return {"wizards": {}, "quick_targets": {}}
    return {
        "wizards": dict(raw.get("wizards") or {}) if isinstance(raw.get("wizards"), dict) else {},
        "quick_targets": dict(raw.get("quick_targets") or {}) if isinstance(raw.get("quick_targets"), dict) else {},
    }


def save_ux_state(state: dict[str, Any]) -> None:
    qts = state.get("quick_targets")
    if isinstance(qts, dict) and len(qts) > MAX_CACHED_QUICK_TARGETS:
        keys = list(qts.keys())[-MAX_CACHED_QUICK_TARGETS:]
        state["quick_targets"] = {k: qts[k] for k in keys}
    market_api.atomic_save_json(state, UX_STATE_FILE)


def set_wizard(chat_id: str | int, kind: str, data: dict[str, Any] | None = None) -> None:
    st = load_ux_state()
    st["wizards"][str(chat_id)] = {
        "kind": kind,
        "data": dict(data or {}),
        "ts": int(time.time()),
    }
    save_ux_state(st)


def get_wizard(chat_id: str | int) -> dict[str, Any] | None:
    st = load_ux_state()
    w = st["wizards"].get(str(chat_id))
    if not isinstance(w, dict):
        return None
    if (int(time.time()) - int(w.get("ts") or 0)) > WIZARD_TTL_SEC:
        st["wizards"].pop(str(chat_id), None)
        save_ux_state(st)
        return None
    return w


def clear_wizard(chat_id: str | int) -> None:
    st = load_ux_state()
    if str(chat_id) in st["wizards"]:
        st["wizards"].pop(str(chat_id), None)
        save_ux_state(st)


def register_quick_targets(items: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Cache quick-target items and build inline glass buttons for 1-tap target creation."""
    if not items:
        return None
    st = load_ux_state()
    rows: list[list[dict[str, str]]] = []
    for item in items[:10]:
        name = str(item.get("name") or "").strip()
        game = str(item.get("game") or market_api.GAME_DOTA)
        if not name:
            continue
        qid = hashlib.sha1(f"{game}:{name.casefold()}".encode("utf-8")).hexdigest()[:8]
        st["quick_targets"][qid] = {
            "game": game,
            "name": name,
            "target": float(item.get("target") or 0.0),
            "listing": float(item.get("listing") or 0.0),
        }
        rows.append([
            {"text": f"🎯 تارگت سریع: {name[:28]}", "callback_data": f"qt:start:{qid}"}
        ])
    save_ux_state(st)
    return {"inline_keyboard": rows} if rows else None


def get_quick_target(qid: str) -> dict[str, Any] | None:
    st = load_ux_state()
    val = st["quick_targets"].get(qid)
    return val if isinstance(val, dict) else None


def build_status_dashboard() -> tuple[str, dict[str, Any]]:
    ctrl = load_control_state()
    paused = bool(ctrl.get("paused", False))
    started = int(ctrl.get("started_at") or 0)
    now = int(time.time())
    uptime_min = max(0, (now - started) // 60) if started else 0
    hrs, mins = divmod(uptime_min, 60)

    alerts_count = len(gem_alerts.load_alerts_state()["alerts"])
    targets_count = len(target_manager.load_targets())
    buys_count = sum(1 for b in buy_manager.load_buys().values() if b.get("active", True))
    sells_count = len(sell_manager.load_sells())

    status_badge = "⏸ <b>متوقف (Paused)</b>" if paused else "🟢 <b>فعال و ۲۴/۷</b>"
    lines = [
        "🖥 <b>وضعیت سرور و ربات (market.dota2.net &amp; market.csgo.com)</b>",
        "",
        f"وضعیت اتوماسیون: {status_badge}",
        f"آپتایم: <b>{hrs} ساعت و {mins} دقیقه</b>",
        f"هشدارهای قیمت جم فعال: <b>{alerts_count}</b>",
        f"تارگت‌های خودکار: <b>{targets_count}</b>",
        f"خریدهای فوری فعال: <b>{buys_count}</b>",
        f"فروش‌های خودکار: <b>{sells_count}</b>",
    ]
    btn_txt = "▶️ ادامه اتوماسیون" if paused else "⏸ توقف اضطراری اتوماسیون"
    kb = {
        "inline_keyboard": [
            [{"text": btn_txt, "callback_data": "ux:toggle_pause"}],
            [{"text": "🔄 بروزرسانی وضعیت", "callback_data": "ux:status_refresh"}],
        ]
    }
    return "\n".join(lines), kb


def build_help_text() -> str:
    return (
        "📘 <b>راهنمای کامل دستورات ربات (market.dota2.net &amp; market.csgo.com)</b>\n\n"
        "💎 <b>اسکن و هشدار جم‌های Prismatic:</b>\n"
        "• <code>/list</code> — اسکن فوری جم‌های Prismatic (Fractal Horns)\n"
        "• <code>/alert</code> — مدیریت هشدار قیمت جم‌ها (مثال: <code>/alert plushy shag 150</code>)\n"
        "• <code>/sold</code> — تاریخچه فروش ۳۰ روزه Fractal Horns\n\n"
        "📊 <b>گزارش‌های سودآوری:</b>\n"
        "• <code>/weather</code> — قیمت، تارگت و سود آیتم‌های Weather\n"
        "• <code>/arcana</code> — فرصت‌های سود Arcana (بالای ۳٪)\n"
        "• <code>/immortal</code> — فرصت‌های سود Dota 2 / Immortal (بالای ۷٪)\n"
        "• <code>/csgo</code> (یا <code>/cs2</code>) — فرصت‌های سود CS2 در market.csgo.com (≥ ۵٪)\n\n"
        "🤖 <b>ترید خودکار (اکانت اختصاصی هر کاربر):</b>\n"
        "• <code>/target</code> — مدیریت و ثبت تارگت رقابتی (مثال: <code>/target Genuine Weather Rain 8 8.5 2</code>)\n"
        "• <code>/buy</code> — خرید فوری خودکار (مثال: <code>/buy Genuine Weather Rain 8.2 3</code>)\n"
        "• <code>/inv</code> — مشاهده انبار Dota 2 / CS2 و لیست فروش خودکار\n"
        "• <code>/sells</code> — مدیریت و تغییر کف قیمت فروش‌های خودکار\n"
        "• <code>/balance</code> — موجودی حساب Dota 2 و CS2\n"
        "• <code>/pnl</code> — گزارش سود و زیان واقعی (FIFO)\n\n"
        "⚙️ <b>کنترل سیستم:</b>\n"
        "• <code>/status</code> — وضعیت سرور و دکمه توقف/ادامه اتوماسیون\n"
        "• <code>/help</code> — نمایش همین راهنما"
    )
