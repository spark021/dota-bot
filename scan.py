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
    seen_urls = set()
    scanned_pages = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 900}
        )
        page_obj = context.new_page()

        for page in range(1, 16):
            try:
                search_url = f"https://market.dota2.net/en/?p={page}&search=Fractal%20Horns%20of%20Inner%20Abysm&sd=asc"
                page_obj.goto(search_url, wait_until="networkidle", timeout=35000)
                page_obj.wait_for_timeout(3000)

                body_text = page_obj.inner_text("body")
                html = page_obj.content()
                soup = BeautifulSoup(html, "html.parser")

                links = []
                for a in soup.find_all("a", href=True):
                    href = a["href"].strip()
                    if any(k in href.lower() for k in ["item", "fractal", "abysm"]):
                        if href.startswith("http") and "market.dota2.net" not in href:
                            continue
                        full = href if href.startswith("http") else f"https://market.dota2.net{href}"
                        if full not in seen_urls and full != search_url:
                            seen_urls.add(full)
                            links.append(full)

                # اگر لینک مستقیم پیدا نشد، جم‌های احتمالی را در خود صفحه جستجو کن
                matched_here = []
                for g in KNOWN_GEMS:
                    if re.search(r"\b" + re.escape(g) + r"\b", body_text, re.IGNORECASE):
                        if g not in matched_here:
                            matched_here.append(g)

                if matched_here:
                    prices = re.findall(r'\$\s*(\d+(?:[.,]\d+)?)', body_text)
                    sample_price = prices[0] if prices else "?"
                    found.append((float(sample_price.replace(",", ".")) if prices else 9999.0, ", ".join(matched_here), search_url))

                if not links and not matched_here and page > 1:
                    break

                scanned_pages += 1

                for item_url in links[:20]:
                    try:
                        page_obj.goto(item_url, wait_until="domcontentloaded", timeout=25000)
                        page_obj.wait_for_timeout(1500)
                        item_text = page_obj.inner_text("body")

                        matched_gems = []
                        for g in KNOWN_GEMS:
                            if re.search(r"\b" + re.escape(g) + r"\b", item_text, re.IGNORECASE):
                                if g not in matched_gems:
                                    matched_gems.append(g)

                        if matched_gems:
                            p_match = re.search(r'\$\s*(\d+(?:[.,]\d+)?)', item_text)
                            price = float(p_match.group(1).replace(",", ".")) if p_match else 9999.0
                            found.append((price, ", ".join(matched_gems), item_url))
                    except Exception:
                        continue
            except Exception:
                continue

        browser.close()

    if not found:
        send_telegram(
            f"⚠️ اسکن انجام شد ({scanned_pages} صفحه بررسی شد، {len(seen_urls)} لینک پیدا شد)، "
            f"اما نام هیچ‌کدام از جم‌های لیست در متن صفحات دیده نشد."
        )
        return

    # حذف موارد تکراری
    unique_found = []
    seen_keys = set()
    for item in found:
        key = (item[1], item[2])
        if key not in seen_keys:
            seen_keys.add(key)
            unique_found.append(item)

    unique_found.sort(key=lambda x: x[0])
    out = [f"✅ <b>موارد پیدا شده ({len(unique_found)} مورد):</b>\n"]
    for idx, (price, gem, link) in enumerate(unique_found, 1):
        price_str = f"${price}" if price < 9999 else "نامشخص"
        out.append(f"{idx}. <b>{gem}</b> — <code>{price_str}</code>\n🔗 <a href='{link}'>مشاهده در مارکت</a>\n")

    send_telegram("\n".join(out))

if __name__ == "__main__":
    scan_market()
