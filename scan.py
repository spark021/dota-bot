import os
import re
import time
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import quote
from playwright.sync_api import sync_playwright

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
CHAT_ID = os.environ.get("CHAT_ID", "").strip()
CHAT_ID_2 = os.environ.get("CHAT_ID_2", "").strip()
MARKET_API_KEY = os.environ.get("MARKET_API_KEY", "").strip()

MAX_PRICE = 5000.0  # سقف قیمت به دلار (قابل تغییر)
MAX_RUNTIME_SEC = 840  # ۱۴ دقیقه
WORKERS = 4  # تعداد تب/صفحه هم‌زمان برای افزایش سرعت بررسی

PRIORITY_GEMS = {
    "creator's light",
    "rubiline",
    "plushy shag",
    "cursed black",
    "explosive burst",
    "legacy",
}

VARIANTS = [
    ("Autographed", re.compile(r"autographed\s+fractal\s+horns\s+of\s+inner\s+abysm", re.IGNORECASE)),
    ("Inscribed", re.compile(r"inscribed\s+fractal\s+horns\s+of\s+inner\s+abysm", re.IGNORECASE)),
    ("Exalted", re.compile(r"exalted\s+fractal\s+horns\s+of\s+inner\s+abysm", re.IGNORECASE)),
    ("Standard", re.compile(r"fractal\s+horns\s+of\s+inner\s+abysm", re.IGNORECASE)),
]

HASH_NAMES = [
    "Fractal Horns of Inner Abysm",
    "Inscribed Fractal Horns of Inner Abysm",
    "Exalted Fractal Horns of Inner Abysm",
    "Autographed Fractal Horns of Inner Abysm",
]


def send_telegram(text):
    if not BOT_TOKEN:
        return
    chat_ids = [cid for cid in (CHAT_ID, CHAT_ID_2) if cid]
    if not chat_ids:
        return

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    clean_text = text if (text and text.strip()) else "ℹ️ اسکن تمام شد."

    chunks = []
    current = ""
    for line in clean_text.splitlines(keepends=True):
        if len(current) + len(line) > 3800 and current:
            chunks.append(current)
            current = line
        else:
            current += line
    if current:
        chunks.append(current)

    for cid in chat_ids:
        for chunk in chunks:
            try:
                resp = requests.post(
                    url,
                    data={
                        "chat_id": cid,
                        "text": chunk,
                        "parse_mode": "HTML",
                        "disable_web_page_preview": True,
                    },
                    timeout=15,
                )
                if resp.status_code != 200:
                    requests.post(
                        url,
                        data={
                            "chat_id": cid,
                            "text": chunk,
                            "disable_web_page_preview": True,
                        },
                        timeout=15,
                    )
            except Exception:
                pass


def detect_variant_strict(text):
    for label, pattern in VARIANTS:
        if pattern.search(text):
            return label
    return "Standard"


def normalize_api_price(raw_price, currency="USD"):
    try:
        val = float(raw_price)
        if val <= 0:
            return 999999.0
        cur = str(currency).upper()
        if cur in ("USD", "EUR"):
            return round(val / 1000.0, 3)
        if cur == "RUB":
            return round(val / 100.0, 3)
        if val > 5000:
            return round(val / 1000.0, 3)
        return round(val, 3)
    except Exception:
        return 999999.0


def build_item_url(row, hash_name):
    cls = row.get("class")
    inst = row.get("instance")
    if cls and inst:
        return f"https://market.dota2.net/en/item/{cls}-{inst}-{quote(hash_name)}/"
    return f"https://market.dota2.net/en/?search={quote(hash_name)}&sd=asc"


def fetch_api_listings():
    listings = []
    if not MARKET_API_KEY:
        return listings

    headers = {"X-API-KEY": MARKET_API_KEY}
    for h_name in HASH_NAMES:
        variant = detect_variant_strict(h_name)
        try:
            resp = requests.get(
                "https://market.dota2.net/api/v2/search-item-by-hash-name-specific",
                params={"key": MARKET_API_KEY, "hash_name": h_name},
                headers=headers,
                timeout=12,
            )
            if resp.status_code == 200:
                payload = resp.json()
                cur = payload.get("currency", "USD") if isinstance(payload, dict) else "USD"
                rows = payload.get("data", []) if isinstance(payload, dict) else []
                if isinstance(rows, list):
                    valid_rows = [r for r in rows if isinstance(r, dict)]
                    valid_rows.sort(key=lambda r: normalize_api_price(r.get("price"), cur))
                    for row in valid_rows:
                        price_val = normalize_api_price(row.get("price"), cur)
                        if price_val >= 999999.0 or price_val > MAX_PRICE:
                            continue
                        url = build_item_url(row, h_name)
                        listings.append({
                            "price": price_val,
                            "variant": variant,
                            "url": url,
                        })
        except Exception:
            continue

    listings.sort(key=lambda x: x["price"])
    return listings


def extract_all_prismatic_gems(full_body_text):
    if not full_body_text:
        return []

    marker = "requests to autopurchase"
    idx = full_body_text.lower().find(marker)
    item_section = full_body_text[:idx] if idx > 50 else full_body_text

    gems_found = []
    for ln in item_section.splitlines():
        clean_ln = " ".join(ln.split()).strip()
        if "prismatic gem" not in clean_ln.lower():
            continue

        m = re.search(r"([A-Za-z0-9'().,\- ]+?)\s*Prismatic\s*Gem", clean_ln, re.IGNORECASE)
        if m:
            gem_name = " ".join(m.group(1).split()).strip(" :-|•")
            if 2 <= len(gem_name) <= 45 and gem_name not in gems_found:
                gems_found.append(gem_name)

    return gems_found


def build_targets(api_listings):
    selected = []
    seen_urls = set()
    for it in api_listings:
        if it["url"] not in seen_urls:
            seen_urls.add(it["url"])
            selected.append(it)

    selected.sort(key
