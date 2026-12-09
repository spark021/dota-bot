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

PER_VARIANT_LIMIT = {
    "Standard": 80,
    "Inscribed": 80,
    "Autographed": 60,
    "Exalted": 60,
}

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

def find_valuable_gems_in_text(text):
    matched = []
    for g in sorted(VALUABLE_GEMS, key=len, reverse=True):
        if g.lower() == "reflection's shade":
            continue
        pattern = r"(?<!\w)" + re.escape(g) + r"(?!\w)"
        if re.search(pattern, text, re.IGNORECASE):
            if g not in matched:
                matched.append(g)
    return matched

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
                    for row in rows[:80]:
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

def extract_gems_from_socket_zone(full_body_text):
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

    lines = [ln.strip() for ln in zone.splitlines() if ln.strip()]
    socket_lines = []
    for i, ln in enumerate(lines):
        if re.search(r"prismatic\s*gem|empty\s*socket|socket|gem", ln, re.IGNORECASE):
            start = max(0, i - 1)
            end = min(len(lines), i + 2)
            socket_lines.extend(lines[start:end])

    target_text = "\n".join(socket_lines) if socket_lines else "\n".join(lines[-30:])
    return find_valuable_gems_in_text(target_text)

def scan_market():
    start_time = time.time()
    max_runtime_sec = 300

    api_listings = fetch_api_listings()
    raw_candidates = []
    checked_count = 0
    checked_by_variant = {}

    floor_by_variant = {}
    for item in api_listings:
        v = item["variant"]
        if item["price"] < 999999.0:
            if v not in floor_by_variant or item["price"] < floor_by_variant[v]:
                floor_by_variant[v] = item["price"]

    targets = []
    per_variant_count = {}
    for item in api_listings:
        v = item["variant"]
        limit = PER_VARIANT_LIMIT.get(v, 60)
        per_variant_count[v] = per_variant_count.get(v, 0) + 1
        if per_variant_count[v] <= limit:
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
            page.set_default_timeout(9000)

            for item in targets:
                if time.time() - start_time > max_runtime_sec:
                    break
                try:
                    page.goto(item["url"], wait_until="domcontentloaded", timeout=7000)
                    page.wait_for_timeout(200)
                    checked_count += 1
                    v = item["variant"]
                    checked_by_variant[v] = checked_by_variant.get(v, 0) + 1
                    body_text = page.inner_text("body")
                    gems = extract_gems_from_socket_zone(body_text)
                    for g in gems:
                        raw_candidates.append((item["price"], v, g, item["url"]))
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

    def sort_key(item):
        price_val, _, gem_str, _ = item
        is_top = 0 if gem_str.lower() in PRIORITY_GEMS else 1
        return (is_top, price_val)

    found = sorted(cheapest_by_key.values(), key=sort_key)
    elapsed = int(time.time() - start_time)
    api_status = "فعال" if MARKET_API_KEY else "غیرفعال"

    if not found:
        floor_lines = "\n".join([
            f"• {v}: <code>${p}</code> ({checked_by_variant.get(v, 0)} بررسی)"
            for v, p in sorted(floor_by_variant.items())
        ])
        msg = (
            f"ℹ️ اسکن انجام شد (<b>{len(api_listings)}</b> آگهی از API، <b>{checked_count}</b> آیتم بررسی‌شده در {elapsed} ثانیه | API: {api_status})، "
            f"اما جم باارزشی در محدوده بررسی‌شده پیدا نشد."
        )
        if floor_lines:
            msg += f"\n\n📉 <b>ارزان‌ترین قیمت و تعداد بررسی هر مدل:</b>\n{floor_lines}"
        send_telegram(msg)
        return

    lines = [f"💎 <b>ارزان‌ترین جم‌های باارزش ({len(found)} مورد | API: {api_status}):</b>\n"]
    for idx, (price, variant, gem, link) in enumerate(found, 1):
        p_str = f"${price}" if price < 999999.0 else "نامشخص"
        badge = "⭐ " if gem.lower() in PRIORITY_GEMS else ""
        lines.append(
            f"{idx}. {badge}<b>{gem}</b> [{variant}] — قیمت: <code>{p_str}</code>\n"
            f"🔗 <a href='{link}'>خرید سریع</a>\n"
        )

    send_telegram("\n".join(lines))

if __name__ == "__main__":
    scan_market()
