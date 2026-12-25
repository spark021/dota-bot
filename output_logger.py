"""Lightweight output logger for console and logs/ archive."""

from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
LOGS_DIR = BASE_DIR / "logs"


def record_output(tag: str, message: str) -> None:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] [{tag}] {message}"
    print(line, flush=True)
    try:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with open(LOGS_DIR / f"{day}.log", "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass
