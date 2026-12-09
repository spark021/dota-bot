import os
import re
import time
import requests
from bs4 import BeautifulSoup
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
            resp = requests.post(url, data={
                "chat_id": CHAT_ID,
                "text": clean_text[i:i+4000],
                "parse_mode": "HTML",
                "disable_web_page_preview": True
            }, timeout=15)
            if resp.status_code != 200:
                requests.post(url, data={
                    "chat_id": CHAT_ID,
                    "text": clean_text[i:i+4000],
                    "disable_web_page_preview": True
                }, timeout=15)
        except Exception:
            pass

def detect_variant_strict(text):
    for label, pattern in VARIANTS:
        if pattern.search(text):
            return label
    return None

def find_gems_in_socket_context(text):
    """فقط جم‌هایی را پیدا می‌کند که در متنِ مرتبط با Prismatic / Gem / Socket / Color آمده‌اند"""
    matched = []
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    relevant_chunks = []

    for idx, ln in enumerate(lines):
        if re.search(r"prismatic|gem|socket|ethereal|color", ln, re.IGNORECASE):
            start = max(0, idx - 1)
            end = min(len(lines), idx + 3)
            relevant_chunks.append(" ".join(lines[start:end]))

    search_pool = "\n".join(relevant_chunks) if relevant_chunks else text[:1200]

    for g in sorted(VALUABLE_GEMS, key=len, reverse=True):
        if g.lower() == "reflection's shade":
            continue
        pattern = r"(?<!\w)" + re.escape(g) + r"(?!\w)"
        if re.search(pattern, search_pool, re.IGNORECASE):
            if g not in matched:
                matched.append(g)
    return matched

def normalize_api_price(raw_price):
    try:
        val = float(raw_price)
        if val <= 0:
            return 999999.0
        if val > 5000:
            return round(val / 1000.0, 3)
        return round(val, 3)
    except Exception:
        return 999999.0

def fetch_api_offers():
    api_items = []
    if not MARKET_API_KEY:
        return api_items

    headers = {"X-API-KEY": MARKET_API_KEY}
    for h_name in HASH_NAMES:
        variant = detect_variant_strict(h_name) or "Standard"
        try:
            resp = requests.get(
                "https://market.dota2.net/api/v2/search-item-by-hash-name-specific",
                params={"key": MARKET_API_KEY, "hash_name": h_name},
                headers=headers,
                timeout=12
            )
            if resp.status_code == 200:
                data = resp.json()
                rows = data.get("data") if isinstance(data, dict) else []
                if isinstance(rows, list):
                    for row in rows[:35]:
                        p_float = normalize_api_price(row.get("price"))
                        item_id = row.get("id") or row.get("classid") or ""
                        link = f"https://market.dota2.net/en/?search={requests.utils.quote(h_name)}&sd=asc"
                        if item_id:
                            link = f"https://market.dota2.net/en/item/{item_id}-{requests.utils.quote(h_name)}/"
                        gems = find_gems_in_socket_context(str(row))
                        if gems:
                            api_items.append((p_float, variant, gems, link, 0))
        except Exception:
            continue
    return api_items

def extract_item_price_and_gems(full_body_text):
    cut_markers = ["Similar items", "Recommended", "Other items", "Похожие", "Рекомендуемые", "Другие лоты"]
    top_section = full_body_text
    for marker in cut_markers:
        idx = top_section.lower().find(marker.lower())
        if idx > 100:
            top_section = top_section[:idx]

    focused_text = top_section[:2800]

    # تلاش برای یافتن قیمت نزدیک به نمادهای ارز یا عبارت خرید
    price_val = 999999.0
    currency_match = re.search(r'(?:[$€₽]|USD|EUR|RUB)\s*(\d{1,4}(?:[.,]\d{1,3})?)|(\d{1,4}(?:[.,]\d{1,3})?)\s*(?:[$€₽]|USD|EUR|RUB)', focused_text, re.IGNORECASE)
    if currency_match:
        raw_num = currency_match.group(1) or currency_match.group(2)
        try:
            val = float(raw_num.replace(",", "."))
            if 5.0 <= val <= 5000.0:
                price_val = val
        except ValueError:
            pass

    if price_val >= 999999.0:
        for m in re.finditer(r'(?:^|[^\d.])(\d{1,4}(?:[.,]\d{1,3})?)(?:[^\d.]|$)', focused_text):
            try:
                val = float(m.group(1).replace(",", "."))
                if 15.0 <= val <= 5000.0:
                    price_val = val
                    break
            except ValueError:
                continue

    matched = find_gems_in_socket_context(focused_text)
    return price_val, matched

def scan_market():
    start_time = time.time()
    max_runtime_sec = 145

    raw_candidates = fetch_api_offers()
    seen_links = set()
    scanned_pages = 0
    deep_checked_items = 0
    empty_pages_streak = 0
    max_pages = 40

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
            page.set_default_timeout(18000)

            for p_num in range(1, max_pages + 1):
                if time.time() - start_time > max_runtime_sec:
                    break

                try:
                    url = f"https://market.dota2.net/en/?p={p_num}&search=Fractal%20Horns%20of%20Inner%20Abysm&sd=asc"
                    page.goto(url, wait_until="domcontentloaded", timeout=20000)
                    page.wait_for_timeout(1600)

                    html = page.content()
                    soup = BeautifulSoup(html, "html.parser")

                    page_items = []
                    for a in soup.find_all("a", href=True):
                        href = a["href"].strip()
                        a_text = a.get_text(" ", strip=True)
                        full_url = href if href.startswith("http") else f"https://market.dota2.net{href}"
                        var_from_link = detect_variant_strict(f"{full_url} {a_text}")
                        if "/item/" in href and (var_from_link or "fractal" in href.lower()):
                            if full_url not in seen_links:
                                seen_links.add(full_url)
                                page_items.append((full_url, a, var_from_link or "Standard"))

                    if not page_items:
                        empty_pages_streak += 1
                        if empty_pages_streak >= 2 and p_num > 1:
                            break
                        continue

                    empty_pages_streak = 0
                    scanned_pages += 1

                    check_limit = 35 if p_num <= 5 else 20
                    for item_url, a_tag, var_from_link in page_items[:check_limit]:
                        if time.time() - start_time > max_runtime_sec:
                            break

                        variant = var_from_link or "Standard"
                        card_text = a_tag.get_text(" ", strip=True)
                        hint_in_card = bool(re.search(r"prismatic|gem|socket|paint", card_text, re.IGNORECASE))

                        if p_num <= 5 or hint_in_card:
                            try:
                                page.goto(item_url, wait_until="domcontentloaded", timeout=9000)
                                page.wait_for_timeout(450)
                                deep_checked_items += 1
                                item_text = page.inner_text("body")
                                price_val, matched = extract_item_price_and_gems(item_text)
                                if matched:
                                    raw_candidates.append((price_val, variant, matched, item_url, p_num))
                            except Exception:
                                pass

                except Exception:
                    continue

            browser.close()
    except Exception:
        pass

    # حذف جم‌هایی که در بیش از ۴۰٪ آیتم‌ها تکرار شده‌اند (حذف نویزِ ثابت صفحه)
    gem_freq = {}
    for _, _, gems_list, _, _ in raw_candidates:
        for g in gems_list:
            gem_freq[g] = gem_freq.get(g, 0) + 1

    noise_gems = set()
    if len(raw_candidates) >= 5:
        for g, cnt in gem_freq.items():
            if (cnt / len(raw_candidates)) > 0.40:
                noise_gems.add(g)

    cheapest_by_key = {}
    for price_val, variant, gems_list, item_url, p_num in raw_candidates:
        clean_gems = [g for g in gems_list if g not in noise_gems]
        if not clean_gems:
            continue
        gem_str = ", ".join(clean_gems)
        key = (gem_str.lower(), variant.lower())
        if key not in cheapest_by_key or price_val < cheapest_by_key[key][0]:
            cheapest_by_key[key] = (price_val, variant, gem_str, item_url, p_num)

    def sort_key(item):
        price_val, _, gem_str, _, _ = item
        is_top = 0 if any(pg in gem_str.lower() for pg in PRIORITY_GEMS) else 1
        return (is_top, price_val)

    found = sorted(cheapest_by_key.values(), key=sort_key)
    elapsed = int(time.time() - start_time)
    api_status = "فعال" if MARKET_API_KEY else "غیرفعال"

    if not found:
        send_telegram(
            f"ℹ️ اسکن انجام شد (<b>{scanned_pages}</b> صفحه، <b>{deep_checked_items}</b> آیتم در {elapsed} ثانیه | API: {api_status})، "
            f"اما جم باارزشی پیدا نشد."
        )
        return

    lines = [f"💎 <b>ارزان‌ترین جم‌های باارزش ({len(found)} مورد | API: {api_status}):</b>\n"]
    for idx, (price, variant, gem, link, p_num) in enumerate(found, 1):
        p_str = f"{price}" if price < 999999.0 else "نامشخص"
        page_label = f"صفحه {p_num}" if p_num > 0 else "API"
        badge = "⭐ " if any(pg in gem.lower() for pg in PRIORITY_GEMS) else ""
        lines.append(
            f"{idx}. {badge}<b>{gem}</b> [{variant}] ({page_label}) — قیمت: <code>{p_str}</code>\n"
            f"🔗 <a href='{link}'>خرید سریع</a>\n"
        )

    send_telegram("\n".join(lines))

if __name__ == "__main__":
    scan_market()
