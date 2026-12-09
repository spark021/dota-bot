import os
import re
import time
import requests
from urllib.parse import quote
from playwright.sync_api import sync_playwright

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
CHAT_ID = os.environ.get("CHAT_ID", "").strip()
MARKET_API_KEY = os.environ.get("MARKET_API_KEY", "").strip()

VALUABLE_GEMS = [
    "Creator's Light",
    "Rubiline",
    "Plushy Shag",
    "Explosive Burst",
    "Cursed Black",
    "Deep Green",
    "Dungeon Doom",
    "Brusque Britches Beige",
    "Unhallowed Ground",
    "Ships in the Night",
    "Miasmatic Grey",
    "Plague Grey",
    "Crystalline Blue",
    "Earth Green",
    "Tnim S'nnam",
    "Legacy",
    "Verdant Green",
    "Sea Green",
    "Summer Warmth",
    "Champion's Green",
    "Blossom Red",
    "Creator's Red",
    "Creator's Blue",
    "Creator's Gold",
    "Creator's Purple",
    "Creator's Orange",
    "Creator's Pink",
    "Dredge Earth"
]

PRIORITY_GEMS = {"creator's light", "rubiline", "plushy shag", "cursed black", "explosive burst", "legacy"}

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
    if not BOT_TOKEN or not CHAT_ID:
        return
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    clean_text = text if (text and text.strip()) else "ℹ️ اسکن تمام شد."
    for i in range(0, len(clean_text), 4000):
        try:
            resp = requests.post(
                url,
                data={
                    "chat_id": CHAT_ID,
                    "text": clean_text[i:i+4000],
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                },
                timeout=15,
            )
            if resp.status_code != 200:
                requests.post(
                    url,
                    data={
                        "chat_id": CHAT_ID,
                        "text": clean_text[i:i+4000],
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
                    for row in rows[:40]:
                        if not isinstance(row, dict):
                            continue
                        price_val = normalize_api_price(row.get("price"), cur)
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

def extract_prismatic_lines(full_body_text):
    """تمام خطوط حاوی Prismatic Gem را قبل از بخش‌های پایین صفحه استخراج می‌کند"""
    stop_markers = [
        "requests to autopurchase",
        "other fractal horns",
        "on the marketplace",
        "purchase history",
        "similar items",
        "recommended",
        "other items",
        "chat",
    ]
    zone = full_body_text
    lower_zone = zone.lower()
    cut_idx = len(zone)
    for marker in stop_markers:
        idx = lower_zone.find(marker)
        if 50 < idx < cut_idx:
            cut_idx = idx
    zone = zone[:cut_idx]

    gems_found = []
    for ln in zone.splitlines():
        clean_ln = " ".join(ln.split()).strip()
        if "prismatic gem" in clean_ln.lower():
            gem_name = re.sub(r"\s*prismatic\s*gem\s*$", "", clean_ln, flags=re.IGNORECASE).strip()
            if gem_name and gem_name not in gems_found:
                gems_found.append(gem_name)
    return gems_found

def scan_market():
    start_time = time.time()
    max_runtime_sec = 145

    api_listings = fetch_api_listings()
    raw_candidates = []
    checked_count = 0

    targets = []
    per_variant_count = {}
    for item in api_listings:
        v = item["variant"]
        per_variant_count[v] = per_variant_count.get(v, 0) + 1
        if per_variant_count[v] <= 30:
            targets.append(item)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-blink-features=AutomationControlled"]
            )
            context = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
                viewport={"width": 1366, "height": 900},
                locale="en-US"
            )
            page = context.new_page()
            page.set_default_timeout(12000)

            for item in targets:
                if time.time() - start_time > max_runtime_sec:
                    break
                try:
                    page.goto(item["url"], wait_until="domcontentloaded", timeout=9000)
                    page.wait_for_timeout(400)
                    checked_count += 1
                    body_text = page.inner_text("body")
                    gems = extract_prismatic_lines(body_text)
                    for g in gems:
                        raw_candidates.append((item["price"], item["variant"], g, item["url"]))
                except Exception:
                    continue

            browser.close()
    except Exception:
        pass

    cheapest_by_key = {}
    for price_val, variant, gem_name, item_url in raw_candidates:
        key = (gem_name.lower(), variant.lower())
        if key not in cheapest_by_key or price_val < cheapest_by_key[key][0]:
            cheapest_by_key[key] = (price_val, variant, gem_name, item_url)

    found = sorted(cheapest_by_key.values(), key=lambda x: x[0])
    elapsed = int(time.time() - start_time)

    if not found:
        send_telegram(
            f"ℹ️ اسکن انجام شد (<b>{len(api_listings)}</b> آگهی از API، <b>{checked_count}</b> آیتم بررسی‌شده در {elapsed} ثانیه)، "
            f"اما هیچ عبارت <code>Prismatic Gem</code> در بخش آیتم پیدا نشد."
        )
        return

    lines = [f"💎 <b>جم‌های پیدا‌شده ({len(found)} ترکیب):</b>\n"]
    for idx, (price, variant, gem, link) in enumerate(found, 1):
        is_val = any(vg.lower() in gem.lower() for vg in VALUABLE_GEMS)
        badge = "⭐ " if is_val else ""
        lines.append(
            f"{idx}. {badge}<b>{gem}</b> [{variant}] — <code>${price}</code>\n"
            f"🔗 <a href='{link}'>مشاهده آیتم</a>\n"
        )

    send_telegram("\n".join(lines))

if __name__ == "__main__":
    scan_market()
