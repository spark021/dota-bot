"""Centralized Telegram command & callback dispatcher for market.dota2.net & market.csgo.com."""

from __future__ import annotations

import html
import re
import threading
import time
from typing import Any

import bot_ux
import buy_manager
from execution_lock import execution_lock
import gem_alerts
import market_api
import market_scanners
from output_logger import record_output
import pnl_manager
import sell_manager
import target_manager

BOT_MENU_COMMANDS: tuple[dict[str, str], ...] = (
    {"command": "list", "description": "اسکن فوری جم‌های Prismatic"},
    {"command": "alert", "description": "هشدار قیمت جم‌های Prismatic"},
    {"command": "sold", "description": "فروش‌های ۳۰ روزه Fractal Horns"},
    {"command": "arcana", "description": "فرصت‌های سود Arcana"},
    {"command": "immortal", "description": "فرصت‌های سود Immortal"},
    {"command": "csgo", "description": "فرصت‌های سود CS2 / CS:GO"},
    {"command": "weather", "description": "لیست قیمت و لینک Weather"},
    {"command": "target", "description": "تارگت‌های خودکار (لیست و ثبت)"},
    {"command": "buy", "description": "خرید فوری خودکار (لیست و ثبت)"},
    {"command": "inv", "description": "انبار Dota 2 / CS2 و فروش خودکار"},
    {"command": "sells", "description": "لیست و مدیریت فروش‌های خودکار"},
    {"command": "balance", "description": "موجودی حساب Dota 2 و CS2"},
    {"command": "pnl", "description": "گزارش سود و زیان واقعی"},
    {"command": "status", "description": "وضعیت سرور و توقف/ادامه ربات"},
    {"command": "help", "description": "راهنمای کامل تمام دستورات"},
)

_ACTIVE_BG_TASKS: set[str] = set()
_BG_LOCK = threading.Lock()


def sync_bot_menu() -> bool:
    if not market_api.get_bot_token():
        return False
    res = market_api.tg_call("setMyCommands", {"commands": list(BOT_MENU_COMMANDS)})
    if res.get("ok"):
        record_output("tg-menu", f"Synced {len(BOT_MENU_COMMANDS)} bot menu commands")
        return True
    record_output("tg-menu", f"Failed to sync bot menu: {res}")
    return False


def _run_async_report(chat_id: str, task_key: str, progress_text: str, worker_fn) -> None:
    full_key = f"{chat_id}:{task_key}"
    with _BG_LOCK:
        if full_key in _ACTIVE_BG_TASKS:
            market_api.send_telegram("⏳ این دستور همین الان در حال اجراست، لطفاً کمی صبر کنید.", chat_id=chat_id)
            return
        _ACTIVE_BG_TASKS.add(full_key)

    progress_id = market_api.send_telegram(progress_text, chat_id=chat_id, disable_notification=True)

    def _runner() -> None:
        try:
            result = worker_fn()
            market_api.delete_telegram(chat_id, progress_id)
            if isinstance(result, tuple):
                report_text, quick_items = result
                kb = bot_ux.register_quick_targets(quick_items) if quick_items else None
                market_api.send_telegram(report_text, chat_id=chat_id, reply_markup=kb)
            else:
                market_api.send_telegram(str(result), chat_id=chat_id)
        except Exception as exc:
            market_api.delete_telegram(chat_id, progress_id)
            market_api.send_telegram(f"❌ خطا در اجرای دستور: <code>{html.escape(str(exc))}</code>", chat_id=chat_id)
            record_output("tg-worker", f"Error in {task_key}: {exc}")
        finally:
            with _BG_LOCK:
                _ACTIVE_BG_TASKS.discard(full_key)

    threading.Thread(target=_runner, daemon=True).start()


def _parse_alert_args(args: str) -> tuple[str, Any]:
    s = args.strip()
    if not s:
        return "dashboard", None
    low = s.casefold()
    if low.startswith("del ") or low.startswith("delete ") or low.startswith("rm "):
        return "del", s.split(None, 1)[1].strip()
    if low.startswith("max "):
        try:
            return "max", float(s.split(None, 1)[1].strip())
        except ValueError:
            return "error", "❌ فرمت صحیح: <code>/alert max 800</code>"
    parts = s.rsplit(None, 1)
    if len(parts) == 2:
        try:
            return "set", (parts[0].strip(), float(parts[1].strip()))
        except ValueError:
            pass
    return "error", "❌ فرمت صحیح:\n<code>/alert plushy shag 150</code>\n<code>/alert del plushy shag</code>\n<code>/alert max 800</code>"


def _handle_wizard_input(chat_id: str, text: str, wizard: dict[str, Any]) -> bool:
    kind = wizard.get("kind", "")
    data = wizard.get("data") or {}
    cleaned = text.strip()
    if cleaned.lower() in ("cancel", "/cancel", "لغو"):
        bot_ux.clear_wizard(chat_id)
        market_api.send_telegram("✅ عملیات لغو شد.", chat_id=chat_id)
        return True

    if kind == "alert_add":
        parts = cleaned.rsplit(None, 1)
        if len(parts) != 2:
            market_api.send_telegram("❌ لطفاً نام جم و قیمت را بفرستید (مثال: <code>plushy shag 150</code>) یا <code>لغو</code> بنویسید.", chat_id=chat_id)
            return True
        try:
            price = float(parts[1])
        except ValueError:
            market_api.send_telegram("❌ قیمت معتبر نیست. مثال: <code>plushy shag 150</code>", chat_id=chat_id)
            return True
        bot_ux.clear_wizard(chat_id)
        _, msg = gem_alerts.set_gem_alert(parts[0], price)
        market_api.send_telegram(msg, chat_id=chat_id)
        return True

    if kind == "alert_set_price":
        gem_name = str(data.get("gem_name") or "")
        try:
            price = float(cleaned)
        except ValueError:
            market_api.send_telegram("❌ لطفاً فقط یک عدد مثبت بفرستید (مثال: <code>145</code>).", chat_id=chat_id)
            return True
        bot_ux.clear_wizard(chat_id)
        _, msg = gem_alerts.set_gem_alert(gem_name, price)
        market_api.send_telegram(msg, chat_id=chat_id)
        return True

    if kind == "alert_max":
        try:
            price = float(cleaned)
        except ValueError:
            market_api.send_telegram("❌ لطفاً فقط یک عدد مثبت بفرستید (مثال: <code>800</code>).", chat_id=chat_id)
            return True
        bot_ux.clear_wizard(chat_id)
        _, msg = gem_alerts.set_display_max(price)
        market_api.send_telegram(msg, chat_id=chat_id)
        return True

    if kind == "target_add":
        # Format: <item> <min> <max> <amount>  OR if item prefilled: <min> <max> <amount>
        prefill_name = str(data.get("item_name") or "")
        prefill_game = data.get("game")
        tokens = cleaned.split()
        if prefill_name and len(tokens) == 3:
            try:
                mn, mx, amt = float(tokens[0]), float(tokens[1]), int(tokens[2])
            except ValueError:
                market_api.send_telegram("❌ فرمت صحیح: <code>حداقل حداکثر تعداد</code> (مثال: <code>8 8.5 2</code>)", chat_id=chat_id)
                return True
            bot_ux.clear_wizard(chat_id)
            _, msg = target_manager.add_or_update_target(chat_id, prefill_name, mn, mx, amt, preferred_game=prefill_game)
            market_api.send_telegram(msg, chat_id=chat_id)
            return True
        if len(tokens) >= 4:
            try:
                mn, mx, amt = float(tokens[-3]), float(tokens[-2]), int(tokens[-1])
                item_q = " ".join(tokens[:-3])
            except ValueError:
                market_api.send_telegram("❌ فرمت صحیح: <code>نام_آیتم حداقل حداکثر تعداد</code>", chat_id=chat_id)
                return True
            bot_ux.clear_wizard(chat_id)
            _, msg = target_manager.add_or_update_target(chat_id, item_q, mn, mx, amt, preferred_game=prefill_game)
            market_api.send_telegram(msg, chat_id=chat_id)
            return True
        market_api.send_telegram("❌ فرمت صحیح: <code>نام_آیتم حداقل حداکثر تعداد</code> (یا <code>لغو</code>)", chat_id=chat_id)
        return True

    if kind == "buy_add":
        prefill_name = str(data.get("item_name") or "")
        prefill_game = data.get("game")
        tokens = cleaned.split()
        if prefill_name and len(tokens) == 2:
            try:
                mx, amt = float(tokens[0]), int(tokens[1])
            except ValueError:
                market_api.send_telegram("❌ فرمت صحیح: <code>سقف_قیمت تعداد</code> (مثال: <code>8.2 3</code>)", chat_id=chat_id)
                return True
            bot_ux.clear_wizard(chat_id)
            _, msg = buy_manager.add_or_update_buy(chat_id, prefill_name, mx, amt, preferred_game=prefill_game)
            market_api.send_telegram(msg, chat_id=chat_id)
            return True
        if len(tokens) >= 3:
            try:
                mx, amt = float(tokens[-2]), int(tokens[-1])
                item_q = " ".join(tokens[:-2])
            except ValueError:
                market_api.send_telegram("❌ فرمت صحیح: <code>نام_آیتم سقف_قیمت تعداد</code>", chat_id=chat_id)
                return True
            bot_ux.clear_wizard(chat_id)
            _, msg = buy_manager.add_or_update_buy(chat_id, item_q, mx, amt, preferred_game=prefill_game)
            market_api.send_telegram(msg, chat_id=chat_id)
            return True
        market_api.send_telegram("❌ فرمت صحیح: <code>نام_آیتم سقف_قیمت تعداد</code> (یا <code>لغو</code>)", chat_id=chat_id)
        return True

    if kind == "inv_sell_floor":
        try:
            floor_p = float(cleaned)
        except ValueError:
            market_api.send_telegram("❌ لطفاً کف قیمت را به عدد بفرستید (مثال: <code>9.5</code>) یا <code>لغو</code> بنویسید.", chat_id=chat_id)
            return True
        bot_ux.clear_wizard(chat_id)
        _, msg = sell_manager.list_item_for_auto_sell(chat_id, str(data.get("game")), str(data.get("asset_id")), floor_p)
        market_api.send_telegram(msg, chat_id=chat_id)
        return True

    if kind == "sell_edit_floor":
        try:
            floor_p = float(cleaned)
        except ValueError:
            market_api.send_telegram("❌ لطفاً کف قیمت جدید را به عدد بفرستید (مثال: <code>9.5</code>).", chat_id=chat_id)
            return True
        bot_ux.clear_wizard(chat_id)
        _, msg = sell_manager.update_sell_floor(chat_id, str(data.get("item_id")), floor_p)
        market_api.send_telegram(msg, chat_id=chat_id)
        return True

    return False


def _handle_command(chat_id: str, text: str) -> None:
    match = re.match(r"^/([A-Za-z0-9]+)(?:_([A-Za-z0-9_]+))?(?:@[A-Za-z0-9_]+)?(?:\s+(.*))?$", text.strip(), re.DOTALL)
    if not match:
        return
    cmd = match.group(1).lower()
    sub_slug = (match.group(2) or "").casefold()
    args = (match.group(3) or "").strip()

    # Clear any stale wizard when starting a new slash command
    bot_ux.clear_wizard(chat_id)

    if cmd in ("start", "help"):
        market_api.send_telegram(bot_ux.build_help_text(), chat_id=chat_id)
        return

    if cmd == "status":
        txt, kb = bot_ux.build_status_dashboard()
        market_api.send_telegram(txt, chat_id=chat_id, reply_markup=kb)
        return

    if cmd == "list":
        _run_async_report(
            chat_id,
            "list",
            "⏳ در حال اسکن جم‌های Prismatic در market.dota2.net (ممکن است چند دقیقه طول بکشد)...",
            gem_alerts.run_on_demand_list_report,
        )
        return

    if cmd in ("alert", "alerts"):
        action, payload = _parse_alert_args(args)
        if action == "dashboard":
            txt, kb = gem_alerts.build_alerts_dashboard()
            market_api.send_telegram(txt, chat_id=chat_id, reply_markup=kb)
        elif action == "set":
            _, msg = gem_alerts.set_gem_alert(payload[0], payload[1])
            market_api.send_telegram(msg, chat_id=chat_id)
        elif action == "del":
            _, msg = gem_alerts.delete_gem_alert(payload)
            market_api.send_telegram(msg, chat_id=chat_id)
        elif action == "max":
            _, msg = gem_alerts.set_display_max(payload)
            market_api.send_telegram(msg, chat_id=chat_id)
        else:
            market_api.send_telegram(str(payload), chat_id=chat_id)
        return

    # Backward-compatible aliases for old /set, /del, /max
    if cmd == "set":
        if sub_slug:
            try:
                price = float(args)
            except ValueError:
                market_api.send_telegram("❌ مثال: <code>/set_rubiline 120</code>", chat_id=chat_id)
                return
            _, msg = gem_alerts.set_gem_alert(sub_slug, price)
            market_api.send_telegram(msg, chat_id=chat_id)
            return
        parts = args.rsplit(None, 1)
        if len(parts) != 2:
            market_api.send_telegram("❌ مثال: <code>/alert plushy shag 150</code>", chat_id=chat_id)
            return
        try:
            price = float(parts[1])
        except ValueError:
            market_api.send_telegram("❌ قیمت معتبر نیست.", chat_id=chat_id)
            return
        _, msg = gem_alerts.set_gem_alert(parts[0], price)
        market_api.send_telegram(msg, chat_id=chat_id)
        return

    if cmd == "del":
        target = sub_slug or args
        _, msg = gem_alerts.delete_gem_alert(target)
        market_api.send_telegram(msg, chat_id=chat_id)
        return

    if cmd == "max":
        try:
            val = float(args)
        except ValueError:
            market_api.send_telegram("❌ مثال: <code>/alert max 800</code>", chat_id=chat_id)
            return
        _, msg = gem_alerts.set_display_max(val)
        market_api.send_telegram(msg, chat_id=chat_id)
        return

    if cmd == "weather":
        _run_async_report(chat_id, "weather", "⏳ در حال دریافت قیمت‌های Weather از market.dota2.net...", market_scanners.build_weather_report)
        return

    if cmd == "arcana":
        _run_async_report(chat_id, "arcana", "⏳ در حال بررسی فرصت‌های Arcana در market.dota2.net...", market_scanners.build_arcana_report)
        return

    if cmd == "immortal":
        _run_async_report(chat_id, "immortal", "⏳ در حال اسکن فرصت‌های Immortal و تاریخچه فروش در market.dota2.net...", market_scanners.build_immortal_report)
        return

    if cmd in ("csgo", "cs2"):
        _run_async_report(chat_id, "csgo", "⏳ در حال اسکن فرصت‌های CS2 در market.csgo.com...", market_scanners.build_csgo_report)
        return

    if cmd == "sold":
        _run_async_report(chat_id, "sold", "⏳ در حال دریافت تاریخچه فروش ۳۰ روزه Fractal Horns...", market_scanners.build_sold_report)
        return

    if cmd == "balance":
        _run_async_report(chat_id, "balance", "⏳ در حال بررسی موجودی حساب‌های شما...", lambda: pnl_manager.build_balance_report(chat_id))
        return

    if cmd == "pnl":
        _run_async_report(chat_id, "pnl", "⏳ در حال محاسبه سود و زیان واقعی (FIFO)...", lambda: pnl_manager.build_pnl_report(chat_id))
        return

    if cmd in ("target", "targets"):
        if not args:
            txt, kb = target_manager.build_targets_dashboard(chat_id)
            market_api.send_telegram(txt, chat_id=chat_id, reply_markup=kb)
            return
        tokens = args.split()
        if len(tokens) < 4:
            market_api.send_telegram("❌ فرمت صحیح:\n<code>/target Genuine Weather Rain 8 8.5 2</code>", chat_id=chat_id)
            return
        try:
            mn, mx, amt = float(tokens[-3]), float(tokens[-2]), int(tokens[-1])
            item_q = " ".join(tokens[:-3])
        except ValueError:
            market_api.send_telegram("❌ فرمت صحیح:\n<code>/target Genuine Weather Rain 8 8.5 2</code>", chat_id=chat_id)
            return
        _, msg = target_manager.add_or_update_target(chat_id, item_q, mn, mx, amt)
        market_api.send_telegram(msg, chat_id=chat_id)
        return

    if cmd in ("buy", "buys"):
        if not args:
            txt, kb = buy_manager.build_buys_dashboard(chat_id)
            market_api.send_telegram(txt, chat_id=chat_id, reply_markup=kb)
            return
        tokens = args.split()
        if len(tokens) < 3:
            market_api.send_telegram("❌ فرمت صحیح:\n<code>/buy Genuine Weather Rain 8.2 3</code>", chat_id=chat_id)
            return
        try:
            mx, amt = float(tokens[-2]), int(tokens[-1])
            item_q = " ".join(tokens[:-2])
        except ValueError:
            market_api.send_telegram("❌ فرمت صحیح:\n<code>/buy Genuine Weather Rain 8.2 3</code>", chat_id=chat_id)
            return
        _, msg = buy_manager.add_or_update_buy(chat_id, item_q, mx, amt)
        market_api.send_telegram(msg, chat_id=chat_id)
        return

    if cmd == "inv":
        txt, kb = sell_manager.build_inv_picker()
        market_api.send_telegram(txt, chat_id=chat_id, reply_markup=kb)
        return

    if cmd == "sells":
        txt, kb = sell_manager.build_sells_dashboard(chat_id)
        market_api.send_telegram(txt, chat_id=chat_id, reply_markup=kb)
        return


def _handle_callback(cb: dict[str, Any], allowed_chats: set[str]) -> None:
    cb_id = str(cb.get("id") or "")
    msg = cb.get("message") or {}
    chat = msg.get("chat") or {}
    chat_id = str(chat.get("id") or "")
    message_id = msg.get("message_id")
    data = str(cb.get("data") or "")

    if chat_id not in allowed_chats:
        market_api.answer_callback(cb_id, "دسترسی غیرمجاز", show_alert=True)
        return

    if data == "ux:noop":
        market_api.answer_callback(cb_id, "باشه")
        return

    if data == "ux:toggle_pause":
        paused = bot_ux.toggle_automation_pause()
        market_api.answer_callback(cb_id, "اتوماسیون متوقف شد" if paused else "اتوماسیون فعال شد")
        txt, kb = bot_ux.build_status_dashboard()
        if message_id:
            market_api.edit_telegram(txt, chat_id, message_id, kb)
        return

    if data == "ux:status_refresh":
        market_api.answer_callback(cb_id, "بروزرسانی شد")
        txt, kb = bot_ux.build_status_dashboard()
        if message_id:
            market_api.edit_telegram(txt, chat_id, message_id, kb)
        return

    # --- Gem Alert callbacks (al:*) ---
    if data == "al:home":
        market_api.answer_callback(cb_id)
        txt, kb = gem_alerts.build_alerts_dashboard()
        if message_id:
            market_api.edit_telegram(txt, chat_id, message_id, kb)
        return

    if data == "al:add":
        market_api.answer_callback(cb_id)
        bot_ux.set_wizard(chat_id, "alert_add")
        txt, kb = gem_alerts.build_popular_gems_picker()
        if message_id:
            market_api.edit_telegram(txt, chat_id, message_id, kb)
        return

    if data.startswith("al:pick:") or data.startswith("al:edit:"):
        gh = data.split(":", 2)[2]
        gem_name = gem_alerts.get_gem_by_hash(gh)
        if not gem_name:
            market_api.answer_callback(cb_id, "جم پیدا نشد", show_alert=True)
            return
        market_api.answer_callback(cb_id)
        bot_ux.set_wizard(chat_id, "alert_set_price", {"gem_name": gem_name})
        market_api.send_telegram(
            f"✏️ سقف قیمت هشدار برای <b>{html.escape(gem_name.title())}</b> را به دلار بفرستید (مثال: <code>145</code> یا <code>لغو</code>):",
            chat_id=chat_id,
        )
        return

    if data.startswith("al:del:"):
        gh = data.split(":", 2)[2]
        _, res_msg = gem_alerts.delete_gem_alert_by_hash(gh)
        market_api.answer_callback(cb_id, "حذف شد")
        txt, kb = gem_alerts.build_alerts_dashboard()
        if message_id:
            market_api.edit_telegram(txt, chat_id, message_id, kb)
        else:
            market_api.send_telegram(res_msg, chat_id=chat_id)
        return

    if data == "al:max":
        market_api.answer_callback(cb_id)
        bot_ux.set_wizard(chat_id, "alert_max")
        market_api.send_telegram("⚙️ سقف جدید نمایش قیمت برای دستور <code>/list</code> را بفرستید (مثال: <code>800</code>):", chat_id=chat_id)
        return

    if data == "al:scan_now":
        market_api.answer_callback(cb_id, "اسکن شروع شد")
        _run_async_report(chat_id, "list", "⏳ در حال اسکن جم‌های Prismatic در market.dota2.net...", gem_alerts.run_on_demand_list_report)
        return

    # --- Quick Target from reports (qt:start:<qid>) ---
    if data.startswith("qt:start:"):
        qid = data.split(":", 2)[2]
        qt = bot_ux.get_quick_target(qid)
        if not qt:
            market_api.answer_callback(cb_id, "اطلاعات این دکمه منقضی شده؛ گزارش را دوباره بگیرید.", show_alert=True)
            return
        market_api.answer_callback(cb_id)
        bot_ux.set_wizard(chat_id, "target_add", {"item_name": qt["name"], "game": qt["game"]})
        market_api.send_telegram(
            f"🎯 <b>ثبت تارگت سریع</b> ({market_api.GAME_LABELS[qt['game']]})\n"
            f"آیتم: <b>{html.escape(qt['name'])}</b>\n"
            f"تارگت فعلی مارکت: <b>${qt['target']:.2f}</b> | فروش: <b>${qt['listing']:.2f}</b>\n\n"
            f"لطفاً <code>حداقل حداکثر تعداد</code> را بفرستید (مثال: <code>{qt['target']:.2f} {qt['target']*1.03:.2f} 1</code>) یا <code>لغو</code>:",
            chat_id=chat_id,
        )
        return

    # --- Target callbacks (tg:*) ---
    if data == "tg:add":
        market_api.answer_callback(cb_id)
        bot_ux.set_wizard(chat_id, "target_add")
        market_api.send_telegram(
            "➕ نام آیتم، حداقل قیمت، حداکثر قیمت و تعداد را بفرستید:\n"
            "مثال: <code>Genuine Weather Rain 8 8.5 2</code> (یا <code>لغو</code>)",
            chat_id=chat_id,
        )
        return

    if data.startswith("tg:edit:"):
        rid = data.split(":", 2)[2]
        rule = target_manager.load_targets().get(rid)
        if not rule or str(rule.get("owner_chat_id")) != chat_id:
            market_api.answer_callback(cb_id, "پیدا نشد", show_alert=True)
            return
        market_api.answer_callback(cb_id)
        bot_ux.set_wizard(chat_id, "target_add", {"item_name": rule["item_name"], "game": rule["game"]})
        market_api.send_telegram(
            f"✏️ ویرایش تارگت <b>{html.escape(rule['item_name'])}</b>\n"
            f"لطفاً <code>حداقل حداکثر تعداد</code> جدید را بفرستید (مثال: <code>{rule['min_price']:g} {rule['max_price']:g} {rule['amount']}</code>):",
            chat_id=chat_id,
        )
        return

    if data.startswith("tg:del:"):
        rid = data.split(":", 2)[2]
        _, res_msg = target_manager.delete_target(chat_id, rid)
        market_api.answer_callback(cb_id, "حذف شد")
        txt, kb = target_manager.build_targets_dashboard(chat_id)
        if message_id:
            market_api.edit_telegram(txt, chat_id, message_id, kb)
        else:
            market_api.send_telegram(res_msg, chat_id=chat_id)
        return

    # --- Buy callbacks (by:*) ---
    if data == "by:add":
        market_api.answer_callback(cb_id)
        bot_ux.set_wizard(chat_id, "buy_add")
        market_api.send_telegram(
            "➕ نام آیتم، سقف قیمت خرید و تعداد را بفرستید:\n"
            "مثال: <code>Genuine Weather Rain 8.2 3</code> (یا <code>لغو</code>)",
            chat_id=chat_id,
        )
        return

    if data.startswith("by:edit:"):
        rid = data.split(":", 2)[2]
        rule = buy_manager.load_buys().get(rid)
        if not rule or str(rule.get("owner_chat_id")) != chat_id:
            market_api.answer_callback(cb_id, "پیدا نشد", show_alert=True)
            return
        market_api.answer_callback(cb_id)
        bot_ux.set_wizard(chat_id, "buy_add", {"item_name": rule["item_name"], "game": rule["game"]})
        market_api.send_telegram(
            f"✏️ ویرایش خرید فوری <b>{html.escape(rule['item_name'])}</b>\n"
            f"لطفاً <code>سقف_قیمت تعداد</code> جدید را بفرستید (مثال: <code>{rule['max_price']:g} {rule['amount']}</code>):",
            chat_id=chat_id,
        )
        return

    if data.startswith("by:del:"):
        rid = data.split(":", 2)[2]
        _, res_msg = buy_manager.delete_buy(chat_id, rid)
        market_api.answer_callback(cb_id, "حذف شد")
        txt, kb = buy_manager.build_buys_dashboard(chat_id)
        if message_id:
            market_api.edit_telegram(txt, chat_id, message_id, kb)
        else:
            market_api.send_telegram(res_msg, chat_id=chat_id)
        return

    # --- Inventory & Auto-sell callbacks (inv:* / sl:*) ---
    if data == "inv:home":
        market_api.answer_callback(cb_id)
        txt, kb = sell_manager.build_inv_picker()
        if message_id:
            market_api.edit_telegram(txt, chat_id, message_id, kb)
        return

    if data.startswith("inv:refresh:"):
        game = data.split(":", 2)[2]
        key = market_api.get_trading_key_for_chat(chat_id, game)
        if key:
            market_api.update_inventory(game, key)
        market_api.answer_callback(cb_id, "درخواست رفرش انبار ارسال شد")
        txt, kb = sell_manager.build_inventory_view(chat_id, game, page=0)
        if message_id:
            market_api.edit_telegram(txt, chat_id, message_id, kb)
        return

    if data.startswith("inv:game:") or data.startswith("inv:page:"):
        parts = data.split(":")
        game = parts[2]
        page = int(parts[3]) if len(parts) >= 4 else 0
        market_api.answer_callback(cb_id)
        txt, kb = sell_manager.build_inventory_view(chat_id, game, page=page)
        if message_id:
            market_api.edit_telegram(txt, chat_id, message_id, kb)
        else:
            market_api.send_telegram(txt, chat_id=chat_id, reply_markup=kb)
        return

    if data.startswith("inv:sell:"):
        _, _, game, asset_id = data.split(":", 3)
        market_api.answer_callback(cb_id)
        bot_ux.set_wizard(chat_id, "inv_sell_floor", {"game": game, "asset_id": asset_id})
        market_api.send_telegram(
            "💰 کف قیمت (Floor) فروش خودکار این آیتم را به دلار بفرستید (مثال: <code>9.5</code> یا <code>لغو</code>):",
            chat_id=chat_id,
        )
        return

    if data.startswith("sl:floor:"):
        iid = data.split(":", 2)[2]
        market_api.answer_callback(cb_id)
        bot_ux.set_wizard(chat_id, "sell_edit_floor", {"item_id": iid})
        market_api.send_telegram("✏️ کف قیمت جدید این فروش را به دلار بفرستید (مثال: <code>9.5</code>):", chat_id=chat_id)
        return

    if data.startswith("sl:tog:"):
        iid = data.split(":", 2)[2]
        _, res_msg = sell_manager.toggle_auto_reprice(chat_id, iid)
        market_api.answer_callback(cb_id, "بروزرسانی شد")
        txt, kb = sell_manager.build_sells_dashboard(chat_id)
        if message_id:
            market_api.edit_telegram(txt, chat_id, message_id, kb)
        return

    if data.startswith("sl:rm:"):
        iid = data.split(":", 2)[2]
        _, res_msg = sell_manager.remove_from_sale(chat_id, iid)
        market_api.answer_callback(cb_id, "از فروش برداشته شد")
        txt, kb = sell_manager.build_sells_dashboard(chat_id)
        if message_id:
            market_api.edit_telegram(txt, chat_id, message_id, kb)
        else:
            market_api.send_telegram(res_msg, chat_id=chat_id)
        return

    market_api.answer_callback(cb_id)


def poll_once() -> int:
    """Poll Telegram getUpdates once, persist offset before replying, and route updates."""
    if not market_api.get_bot_token():
        return 0
    allowed_chats = set(market_api.configured_chat_ids())
    if not allowed_chats:
        return 0

    with execution_lock("telegram_poll.lock"):
        state = gem_alerts.load_alerts_state()
        last_id = int(state.get("last_update_id") or 0)
        res = market_api.tg_call("getUpdates", {"offset": last_id + 1, "timeout": 0}, timeout=(3.0, 8.0))
        if not res.get("ok"):
            return 0
        updates = res.get("result") or []
        if not isinstance(updates, list) or not updates:
            return 0

        new_updates = [u for u in updates if isinstance(u, dict) and isinstance(u.get("update_id"), int) and u["update_id"] > last_id]
        if not new_updates:
            return 0

        new_updates.sort(key=lambda u: u["update_id"])
        state["last_update_id"] = new_updates[-1]["update_id"]
        gem_alerts.save_alerts_state(state)

    for upd in new_updates:
        try:
            if "callback_query" in upd and isinstance(upd["callback_query"], dict):
                _handle_callback(upd["callback_query"], allowed_chats)
                continue
            msg = upd.get("message") or upd.get("edited_message")
            if not isinstance(msg, dict):
                continue
            chat = msg.get("chat") or {}
            chat_id = str(chat.get("id") or "")
            if chat_id not in allowed_chats:
                continue
            text = msg.get("text")
            if not isinstance(text, str) or not text.strip():
                continue
            if text.strip().startswith("/"):
                _handle_command(chat_id, text)
            else:
                wiz = bot_ux.get_wizard(chat_id)
                if wiz:
                    _handle_wizard_input(chat_id, text, wiz)
        except Exception as exc:
            record_output("tg-dispatch", f"Update handling error: {exc}")

    return len(new_updates)


def main() -> None:
    poll_once()


if __name__ == "__main__":
    main()
