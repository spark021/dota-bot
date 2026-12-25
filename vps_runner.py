"""Continuous 24/7 VPS runner for market.dota2.net & market.csgo.com Telegram bot.

- Polls Telegram commands & inline buttons every 3s (non-blocking)
- Runs instant-buy sniping (/buy) every 15s (when not paused)
- Runs competitive target (/target) & auto-sell (/sells) repricing every 60s (15m internal cadence)
- Runs silent Prismatic Gem price-drop alert checks every 15m ONLY if alerts are configured
  (NEVER sends automatic /list reports or "new arcana posted" alerts)
"""

from __future__ import annotations

import os
from pathlib import Path
import signal
import threading
import time
import traceback


def load_dotenv(path: Path) -> None:
    """Load KEY=VALUE pairs from a local .env file without overwriting existing env vars."""
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if not key:
            continue
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key not in os.environ and val != "":
            os.environ[key] = val


# Load .env BEFORE importing bot modules so BOT_TOKEN / CHAT_IDs / API keys are picked up.
_BASE_DIR = Path(__file__).resolve().parent
load_dotenv(_BASE_DIR / ".env")

import bot_ux  # noqa: E402
import buy_manager  # noqa: E402
import gem_alerts  # noqa: E402
import sell_manager  # noqa: E402
import target_manager  # noqa: E402
import telegram_dispatcher  # noqa: E402

TELEGRAM_INTERVAL_SEC = max(1, int(os.getenv("VPS_TELEGRAM_INTERVAL_SEC", "3")))
BUY_INTERVAL_SEC = max(10, int(os.getenv("VPS_BUY_INTERVAL_SEC", "15")))
MANAGE_INTERVAL_SEC = max(30, int(os.getenv("VPS_MANAGE_INTERVAL_SEC", "60")))
ALERT_SCAN_INTERVAL_SEC = max(300, int(os.getenv("VPS_ALERT_SCAN_INTERVAL_SEC", "900")))

_STOP = False
_ALERT_THREAD_LOCK = threading.Lock()
_ALERT_THREAD_RUNNING = False


def _handle_signal(_signum, _frame) -> None:
    global _STOP
    _STOP = True


def _run_safe(name: str, fn) -> None:
    try:
        fn()
    except Exception:
        print(f"[vps-runner] error in {name}:", flush=True)
        traceback.print_exc()


def _launch_silent_gem_alert_thread() -> None:
    global _ALERT_THREAD_RUNNING
    with _ALERT_THREAD_LOCK:
        if _ALERT_THREAD_RUNNING:
            return
        _ALERT_THREAD_RUNNING = True

    def _worker() -> None:
        global _ALERT_THREAD_RUNNING
        try:
            gem_alerts.run_silent_alert_cycle()
            bot_ux.record_cycle("gem_alerts")
        except Exception:
            print("[vps-runner] error in gem_alerts:", flush=True)
            traceback.print_exc()
        finally:
            with _ALERT_THREAD_LOCK:
                _ALERT_THREAD_RUNNING = False

    threading.Thread(target=_worker, daemon=True).start()


def main() -> None:
    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    if not os.getenv("BOT_TOKEN", "").strip():
        print(
            "[vps-runner] BOT_TOKEN is not set in .env yet. "
            "Fill /opt/dota-bot-scanner/.env and run: systemctl restart dota-bot-scanner",
            flush=True,
        )
        while not _STOP:
            time.sleep(15)
        return

    bot_ux.mark_runner_started()
    _run_safe("sync_bot_menu", telegram_dispatcher.sync_bot_menu)

    print(
        f"[vps-runner] started (tg={TELEGRAM_INTERVAL_SEC}s, buy={BUY_INTERVAL_SEC}s, "
        f"manage={MANAGE_INTERVAL_SEC}s, gem_alert_scan={ALERT_SCAN_INTERVAL_SEC}s)",
        flush=True,
    )

    last_tg = 0.0
    last_buy = 0.0
    last_manage = 0.0
    # Start first silent gem alert check 60s after boot so startup is instant
    last_alert_scan = time.monotonic() - ALERT_SCAN_INTERVAL_SEC + 60.0

    while not _STOP:
        now = time.monotonic()

        if now - last_tg >= TELEGRAM_INTERVAL_SEC:
            _run_safe("telegram_dispatcher", telegram_dispatcher.poll_once)
            last_tg = time.monotonic()

        if not _STOP and not bot_ux.is_automation_paused():
            if now - last_buy >= BUY_INTERVAL_SEC:
                _run_safe("buy_manager", buy_manager.run_buy_cycle)
                bot_ux.record_cycle("buy")
                last_buy = time.monotonic()

            if not _STOP and (now - last_manage >= MANAGE_INTERVAL_SEC):
                _run_safe("target_manager", target_manager.run_reprice_cycle)
                _run_safe("sell_manager", sell_manager.run_sell_cycle)
                bot_ux.record_cycle("manage")
                last_manage = time.monotonic()

            if not _STOP and (now - last_alert_scan >= ALERT_SCAN_INTERVAL_SEC):
                _launch_silent_gem_alert_thread()
                last_alert_scan = time.monotonic()

        time.sleep(1.0)

    print("[vps-runner] shutting down cleanly.", flush=True)


if __name__ == "__main__":
    main()
