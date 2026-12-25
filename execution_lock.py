"""Process-level file lock to prevent concurrent Telegram polling or state corruption."""

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
from typing import Iterator


@contextmanager
def execution_lock(lock_name: str = "dota_bot.lock") -> Iterator[None]:
    lock_path = Path(os.path.dirname(os.path.abspath(__file__))) / lock_name
    lock_file = open(lock_path, "w", encoding="utf-8")
    try:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
        finally:
            lock_file.close()
