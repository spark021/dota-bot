"""Continuous 24/7 VPS runner for Dota 2 Market Scanner (spark021/dota-bot).

Polls Telegram commands every 3s and runs the full market scan every 15m.
"""

import os
from pathlib import Path
import signal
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


# Load .env BEFORE importing scan so BOT_TOKEN / CHAT_IDs / MARKET_API_KEY are picked up.
_BASE_DIR = Path(__file__).resolve().parent
load_dotenv(_BASE_DIR / ".env")

import scan  # noqa: E402

TELEGRAM_INTERVAL_SEC = max(1, int(os.getenv("VPS_TELEGRAM_INTERVAL_SEC", "3")))
SCAN_INTERVAL_SEC = max(60, int(os.getenv("VPS_SCAN_INTERVAL_SEC", "900")))

_STOP = False


def _handle_signal(_signum, _frame) -> None:
    global _STOP
    _STOP = True


def _run_safe(name: str, fn) -> None:
    try:
        fn()
    except Exception:
        print(f"[vps-runner] error in {name}:", flush=True)
        traceback.print_exc()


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

    print(
        f"[vps-runner] started (tg={TELEGRAM_INTERVAL_SEC}s, scan={SCAN_INTERVAL_SEC}s)",
        flush=True,
    )

    last_tg = 0.0
    last_scan = 0.0

    while not _STOP:
        now = time.monotonic()

        if now - last_tg >= TELEGRAM_INTERVAL_SEC:
            _run_safe("process_telegram_commands", scan.process_telegram_commands)
            last_tg = time.monotonic()

        if not _STOP and (now - last_scan >= SCAN_INTERVAL_SEC):
            _run_safe("scan_market", scan.scan_market)
            last_scan = time.monotonic()

        time.sleep(1.0)

    print("[vps-runner] shutting down cleanly.", flush=True)


if __name__ == "__main__":
    main()
