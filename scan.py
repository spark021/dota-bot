import os
import re
import time
import requests
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
CHAT_ID = os.environ.get("CHAT_ID", "").strip()

REAL_GEMS = [
    "Explosive Burst", "Cursed Black", "Deep Green", "Dungeon Doom",
    "Brusque Britches Beige", "Unhallowed Ground", "Ships in the Night",
    "Miasmatic Grey", "Plague Grey", "Crystalline Blue", "Rubiline",
    "Plushy Shag", "Earth Green", "Tnim S'nnam", "Creator's Light",
    "Verdant Green", "Sea Green", "Summer Warmth", "Champion's Green",
    "Blossom Red", "Creator's Red", "Creator's Blue", "Creator's Gold",
    "Creator's Purple", "Creator's Orange", "Creator's Pink", "Dredge Earth"
]

VARIANTS = [
    ("Autographed", re.compile(r"autographed\s+fractal\s+horns\s+of\s+inner\s+abysm", re.IGNORECASE)),
    ("Inscribed", re.compile(r"inscribed\s+fractal\s+horns\s+of\s+inner\s+abysm", re.IGNORECASE)),
    ("Exalted", re.compile(r"exalted\s+fractal\s+horns\s+of\s+inner\s+abysm", re.IGNORECASE)),
    ("Standard", re.compile(r"fractal\s+horns\s+of\s+inner\s+abysm", re.IGNORECASE)),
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

def detect_variant_strict(url_or_title):
    for label, pattern in VARIANTS:
        if pattern.search(url_or_title):
            return label
    return None

def extract_item_price_and_gems(full_body_text):
    # برش متن قبل از بخش آیتم‌های پیشنهادی/مشابه تا جم‌های آیتم‌های کناری قاطی نشوند
    cut_markers = ["Similar items", "Recommended", "Other items", "Похожие", "Рекомендуемые", "Другие лоты"]
    top_section = full_body_text
    for marker in cut_markers:
        idx = top_section.lower().find(marker.lower())
        if idx > 100:
            top_section = top_section[:idx]

    # محدود کردن به ۲۵۰۰ کاراکتر اول صفحه که مشخصات خود آیتم و قیمت آن قرار دارد
    focused_text = top_section[:2500]

    # استخراج قیمت اصلی آیتم
    price_val = 999999.0
    for m in re.finditer(r'(?:^|[^\d.])(\d{1,4}(?:[.,]\d{1,3})?)(?:[^\d.]|$)', focused_text):
        try:
            val = float(m.group(1).replace(",", "."))
            if 10.0 <= val <= 5000.0:
                price_val = val
                break
        except ValueError:
            continue

    matched = []
    for g in REAL_GEMS:
        if re.search(re.escape(g), focused_text, re.IGNORECASE):
            if g not in matched:
                matched.append(g)

    return price_val, matched

def scan_market():
    start_time = time.time()
    max_runtime_sec = 85

    raw_found = []
    seen_links = set()
    scanned_pages = 0
    deep_checked_items = 0
    empty_pages_streak = 0
    max_pages = 30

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

            for p_num in range(1, max_pages + 1):
                if time.time() - start_time > max_runtime_sec:
                    break

                try:
                    url = f"https://market.dota2.net/en/?p={p_num}&search=Fractal%20Horns%20of%20Inner%20Abysm&sd=asc"
                    page.goto(url, wait_until="domcontentloaded", timeout=15000)
                    page.wait_for_timeout(1200)

                    html = page.content()
                    soup = BeautifulSoup(html, "html.parser")

                    page_items = []
                    for a in soup.find_all("a", href=True):
                        href = a["href"].strip()
                        a_text = a.get_text(" ", strip=True)
                        full_url = href if href.startswith("http") else f"https://market.dota2.net{href}"
                        var_from_link = detect_variant_strict(f"{full_url} {a_text}")
                        if "/item/" in href and var_from_link:
                            if full_url not in seen_links:
                                seen_links.add(full_url)
                                page_items.append((full_url, a, var_from_link))

                    if not page_items:
                        empty_pages_streak += 1
                        if empty_pages_streak >= 2 and p_num > 1:
                            break
                        continue

                    empty_pages_streak = 0
                    scanned_pages += 1

                    for item_url, a_tag, var_from_link in page_items[:30]:
                        if time.time() - start_time > max_runtime_sec:
                            break

                        variant = var_from_link or "Standard"
                        card_text = a_tag.get_text(" ", strip=True)
                        hint_in_card = bool(re.search(r"prismatic|gem|socket|paint", card_text, re.IGNORECASE))

                        if p_num <= 2 or hint_in_card:
                            try:
                                page.goto(item_url, wait_until="domcontentloaded", timeout=7000)
                                page.wait_for_timeout(450)
                                deep_checked_items += 1
                                item_text = page.inner_text("body")
                                price_val, matched = extract_item_price_and_gems(item_text)
                                if matched:
                                    raw_found.append((price_val, variant, matched, item_url, p_num))
                            except Exception:
                                pass

                except Exception:
                    continue

            browser.close()
    except Exception:
        pass

    # حذف جم‌های نویز ثابت که در بیش از ۴۰٪ آیتم‌های بررسی‌شده تکرار شده‌اند (مثل آیتم‌های تبلیغاتی ثابت سایت)
    gem_freq = {}
    for _, _, gems_list, _, _ in raw_found:
        for g in gems_list:
            gem_freq[g] = gem_freq.get(g, 0) + 1

    noise_gems = set()
    if len(raw_found) >= 5:
        for g, cnt in gem_freq.items():
            if cnt / len(raw_found) > 0.45:
                noise_gems.add(g)

    found = []
    for price_val, variant, gems_list, item_url, p_num in raw_found:
        clean_gems = [g for g in gems_list if g not in noise_gems]
        gem_str = ", ".join(clean_gems)
        if clean_gems and "Reflection's Shade" not in gem_str:
            found.append((price_val, variant, gem_str, item_url, p_num))

    elapsed = int(time.time() - start_time)

    if not found:
        send_telegram(
            f"ℹ️ اسکن انجام شد (<b>{scanned_pages}</b> صفحه و <b>{deep_checked_items}</b> آیتم در {elapsed} ثانیه چک شد)، "
            f"اما جم غیرپیش‌فرض پیدا نشد."
        )
        return

    found.sort(key=lambda x: x[0])
    lines = [f"🔥 <b>جم‌های واقعی پیدا شده — مرتب از ارزان‌ترین ({len(found)} مورد):</b>\n"]
    for idx, (price, variant, gem, link, p_num) in enumerate(found, 1):
        p_str = f"{price}" if price < 999999.0 else "نامشخص"
        lines.append(
            f"{idx}. <b>{gem}</b> [{variant}] (صفحه {p_num}) — قیمت: <code>{p_str}</code>\n"
            f"🔗 <a href='{link}'>خرید سریع</a>\n"
        )

    send_telegram("\n".join(lines))

if __name__ == "__main__":
    scan_market()
