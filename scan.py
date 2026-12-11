import os
import re
import time
import requests
from urllib.parse import quote
from playwright.sync_api import sync_playwright

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
CHAT_ID = os.environ.get("CHAT_ID", "").strip()
CHAT_ID_2 = os.environ.get("CHAT_ID_2", "").strip()
MARKET_API_KEY = os.environ.get("MARKET_API_KEY", "").strip()

MAX_PRICE = 5000.0  # سقف قیمت به دلار (قابل تغییر)
MAX_RUNTIME_SEC = 840  # سقف ایمن ۱۴ دقیقه
TABS_COUNT = 5  # تعداد تب در یک مرورگر واحد برای سرعت بالا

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
                timeout=10,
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

    selected.sort(key=lambda x: x["price"])
    return selected


def scan_market():
    start_time = time.time()

    api_listings = fetch_api_listings()
    raw_candidates = []
    checked_count = 0

    targets = build_targets(api_listings)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-blink-features=AutomationControlled",
                ],
            )
            context = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
                viewport={"width": 1280, "height": 800},
                locale="en-US",
            )

            def block_heavy_resources(route):
                if route.request.resource_type in ("image", "media", "font"):
                    route.abort()
                else:
                    route.continue_()

            context.route("**/*", block_heavy_resources)

            pages = [context.new_page() for _ in range(max(1, TABS_COUNT))]
            for pg in pages:
                pg.set_default_timeout(6500)

            for i in range(0, len(targets), len(pages)):
                if time.time() - start_time > MAX_RUNTIME_SEC:
                    break

                batch = targets[i : i + len(pages)]
                for pg, item in zip(pages, batch):
                    if time.time() - start_time > MAX_RUNTIME_SEC:
                        break
                    try:
                        pg.goto(item["url"], wait_until="domcontentloaded", timeout=5500)
                    except Exception:
                        pass

                for pg, item in zip(pages, batch):
                    if time.time() - start_time > MAX_RUNTIME_SEC:
                        break
                    try:
                        pg.wait_for_timeout(250)
                        checked_count += 1
                        body_text = pg.inner_text("body")
                        gems = extract_all_prismatic_gems(body_text)
                        for g in gems:
                            raw_candidates.append((item["price"], item["variant"], g, item["url"]))
                    except Exception:
                        continue

            browser.close()
    except Exception as e:
        print(f"Playwright error: {e}")

    cheapest_by_gem = {}
    for price_val, variant, gem_name, item_url in raw_candidates:
        key = gem_name.lower()
        if key not in cheapest_by_gem or price_val < cheapest_by_gem[key][0]:
            cheapest_by_gem[key] = (price_val, variant, gem_name, item_url)

    found = sorted(cheapest_by_gem.values(), key=lambda x: x[0])
    elapsed = int(time.time() - start_time)
    api_status = "فعال" if MARKET_API_KEY else "غیرفعال"

    if not found:
        send_telegram(
            f"ℹ️ اسکن انجام شد (<b>{checked_count}/{len(targets)}</b> آگهی زیر ${int(MAX_PRICE)} در {elapsed} ثانیه | API: {api_status})، "
            f"اما جمی پیدا نشد."
        )
        return

    lines = [
        f"💎 <b>ارزان‌ترین جم‌های پیدا‌شده ({len(found)} مورد | بررسی {checked_count}/{len(targets)} زیر ${int(MAX_PRICE)}):</b>\n"
    ]
    for idx, (price, variant, gem, link) in enumerate(found, 1):
        p_str = f"${price}" if price < 999999.0 else "نامشخص"
        badge = "⭐ " if any(p in gem.lower() for p in PRIORITY_GEMS) else ""
        lines.append(
            f"{idx}. {badge}<b>{gem}</b> [{variant}] — قیمت: <code>{p_str}</code>\n"
            f"🔗 <a href='{link}'>خرید سریع</a>\n"
        )

    send_telegram("\n".join(lines))


if __name__ == "__main__":
    scan_market()
