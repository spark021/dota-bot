import os
import re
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
        resp = requests.post(url, data={
            "chat_id": CHAT_ID,
            "text": clean_text[i:i+4000],
            "parse_mode": "HTML",
            "disable_web_page_preview": True
        }, timeout=20)
        if resp.status_code != 200:
            requests.post(url, data={
                "chat_id": CHAT_ID,
                "text": clean_text[i:i+4000],
                "disable_web_page_preview": True
            }, timeout=20)

def detect_variant(text):
    for label, pattern in VARIANTS:
        if pattern.search(text):
            return label
    return None

def extract_price_near(text):
    m = re.search(r'(?:^|[^\d.])(\d{1,4}(?:[.,]\d{1,3})?)(?:[^\d.]|$)', text)
    if m:
        try:
            val = float(m.group(1).replace(",", "."))
            if 1.0 <= val <= 5000.0:
                return val
        except ValueError:
            pass
    return 999999.0

def scan_market():
    found = []
    seen_links = set()
    scanned_pages = 0
    max_pages = 60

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

        for p_num in range(1, max_pages + 1):
            try:
                url = f"https://market.dota2.net/en/?p={p_num}&search=Fractal%20Horns%20of%20Inner%20Abysm&sd=asc"
                page.goto(url, wait_until="domcontentloaded", timeout=35000)
                page.wait_for_timeout(3500)

                html = page.content()
                soup = BeautifulSoup(html, "html.parser")

                # پیدا کردن همه لینک‌های مربوط به هر مدل از Fractal Horns of Inner Abysm
                page_items = []
                for a in soup.find_all("a", href=True):
                    href = a["href"].strip()
                    a_text = a.get_text(" ", strip=True)
                    combined_label = f"{href} {a_text}"
                    if "/item/" in href and detect_variant(combined_label):
                        full_url = href if href.startswith("http") else f"https://market.dota2.net{href}"
                        if full_url not in seen_links:
                            seen_links.add(full_url)
                            page_items.append((full_url, a))

                # اگر در این صفحه هیچ آیتم مرتبطی نبود، یعنی به انتهای صفحات رسیده‌ایم
                if not page_items:
                    break

                scanned_pages += 1

                for item_url, a_tag in page_items:
                    parent = a_tag.parent
                    for _ in range(3):
                        if parent and parent.parent:
                            parent = parent.parent
                    card_text = parent.get_text(" | ", strip=True) if parent else a_tag.get_text(" ", strip=True)

                    variant = detect_variant(f"{item_url} {card_text}") or "Standard"
                    price_val = extract_price_near(card_text)

                    matched = []
                    for g in REAL_GEMS:
                        if re.search(re.escape(g), card_text, re.IGNORECASE):
                            if g not in matched:
                                matched.append(g)

                    # اگر در کارت نام جم دیده نشد، داخل صفحه اختصاصی خود آیتم را هم چک کن
                    if not matched:
                        try:
                            page.goto(item_url, wait_until="domcontentloaded", timeout=25000)
                            page.wait_for_timeout(1200)
                            item_body = page.inner_text("body")
                            v2 = detect_variant(item_body)
                            if v2:
                                variant = v2
                            if price_val >= 999999.0:
                                price_val = extract_price_near(item_body)
                            for g in REAL_GEMS:
                                if re.search(re.escape(g), item_body, re.IGNORECASE):
                                    if g not in matched:
                                        matched.append(g)
                        except Exception:
                            pass

                    gem_str = ", ".join(matched)
                    if matched and "Reflection's Shade" not in gem_str:
                        found.append((price_val, variant, gem_str, item_url, p_num))

            except Exception:
                break

        browser.close()

    if not found:
        send_telegram(
            f"ℹ️ اسکن پویا انجام شد (<b>{scanned_pages}</b> صفحه بررسی شد؛ همه مدل‌های "
            f"Standard / Inscribed / Exalted / Autographed چک شدند)، اما جم غیرپیش‌فرض پیدا نشد."
        )
        return

    found.sort(key=lambda x: x[0])
    lines = [f"✅ <b>جم‌های پیدا شده ({len(found)} مورد در {scanned_pages} صفحه):</b>\n"]
    for idx, (price, variant, gem, link, p_num) in enumerate(found, 1):
        p_str = f"{price}" if price < 999999.0 else "نامشخص"
        lines.append(
            f"{idx}. <b>{gem}</b> [{variant}] (صفحه {p_num}) — قیمت: <code>{p_str}</code>\n"
            f"🔗 <a href='{link}'>لینک مستقیم</a>\n"
        )

    send_telegram("\n".join(lines))

if __name__ == "__main__":
    scan_market()
