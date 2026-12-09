import os
import re
import requests
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]

KNOWN_GEMS = [
    "Explosive Burst", "Cursed Black", "Deep Green", "Dungeon Doom",
    "Brusque Britches Beige", "Unhallowed Ground", "Ships in the Night",
    "Miasmatic Grey", "Plague Grey", "Crystalline Blue", "Rubiline",
    "Plushy Shag", "Earth Green", "Tnim S'nnam", "Creator's Light",
    "Legacy", "Verdant Green", "Sea Green", "Summer Warmth",
    "Champion's Green", "Blossom Red", "Creator's Red", "Creator's Blue",
    "Creator's Gold", "Creator's Purple", "Creator's Orange", "Creator's Pink",
    "Dredge Earth", "Miasmatic", "Brusque", "Unhallowed", "Ships in",
    "Plushy", "Rubiline", "Crystalline", "Explosive", "Cursed", "Dungeon"
]

def send_telegram(text):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    for i in range(0, len(text), 4000):
        requests.post(url, data={
            "chat_id": CHAT_ID,
            "text": text[i:i+4000],
            "parse_mode": "HTML",
            "disable_web_page_preview": True
        })

def scan_market():
    found = []
    seen = set()
    scanned_pages = 0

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

        for p_num in range(1, 16):
            try:
                url = f"https://market.dota2.net/en/?p={p_num}&search=Fractal%20Horns%20of%20Inner%20Abysm&sd=asc"
                page.goto(url, wait_until="domcontentloaded", timeout=35000)
                page.wait_for_timeout(4000)

                body_text = page.inner_text("body")
                html = page.content()
                soup = BeautifulSoup(html, "html.parser")
                scanned_pages += 1

                # استخراج همه لینک‌های مرتبط با آیتم در صفحه
                page_links = []
                for a in soup.find_all("a", href=True):
                    href = a["href"].strip()
                    if "/item/" in href:
                        full = href if href.startswith("http") else f"https://market.dota2.net{href}"
                        page_links.append(full)

                # بررسی متن کل صفحه و HTML برای جم‌های شناخته‌شده
                combined_text = body_text + "\n" + html
                for g in KNOWN_GEMS:
                    if re.search(re.escape(g), combined_text, re.IGNORECASE):
                        # تلاش برای پیدا کردن قیمت نزدیک به نام جم
                        idx = combined_text.lower().find(g.lower())
                        around = combined_text[max(0, idx - 250):min(len(combined_text), idx + 250)]
                        p_match = re.search(r'(\d+(?:[.,]\d+)?)', around)
                        price_val = float(p_match.group(1).replace(",", ".")) if p_match else 9999.0

                        # انتخاب بهترین لینک آیتم اگر موجود باشد، وگرنه لینک همان صفحه جستجو
                        chosen_link = page_links[0] if page_links else url
                        key = (g.lower(), round(price_val, 2), chosen_link)
                        if key not in seen:
                            seen.add(key)
                            found.append((price_val, g, chosen_link, p_num))

            except Exception:
                continue

        browser.close()

    if not found:
        send_telegram(
            f"⚠️ اسکن {scanned_pages} صفحه انجام شد اما هیچ‌کدام از جم‌های لیست در صفحات پیدا نشد."
        )
        return

    found.sort(key=lambda x: x[0])
    lines = [f"✅ <b>جم‌های پیدا شده ({len(found)} مورد در {scanned_pages} صفحه):</b>\n"]
    for i, (price, gem, link, p_num) in enumerate(found, 1):
        price_str = f"{price}" if price < 9999 else "نامشخص"
        lines.append(
            f"{i}. <b>{gem}</b> (صفحه {p_num}) — قیمت: <code>{price_str}</code>\n"
            f"🔗 <a href='{link}'>لینک مستقیم</a>\n"
        )

    send_telegram("\n".join(lines))

if __name__ == "__main__":
    scan_market()
