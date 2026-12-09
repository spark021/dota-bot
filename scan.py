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
    "Prismatic Red", "Prismatic Blue", "Prismatic Gold", "Prismatic Purple",
    "Prismatic Orange", "Prismatic Verdant Green", "Prismatic Sea Green",
    "Prismatic Summer Warmth", "Prismatic Champion's Green", "Prismatic Blossom Red",
    "Prismatic Creator's Light", "Prismatic Miasmatic Grey", "Prismatic Rubiline"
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
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        )
        page_obj = context.new_page()

        for page in range(1, 16):
            try:
                search_url = f"https://market.dota2.net/en/?p={page}&search=Fractal%20Horns%20of%20Inner%20Abysm&sd=asc"
                page_obj.goto(search_url, wait_until="domcontentloaded", timeout=30000)
                page_obj.wait_for_timeout(3000)
                html = page_obj.content()

                soup = BeautifulSoup(html, "html.parser")
                links = []
                for a in soup.find_all("a", href=True):
                    href = a["href"]
                    if "/item/" in href:
                        full = href if href.startswith("http") else f"https://market.dota2.net{href}"
                        if full not in seen_urls:
                            seen_urls.add(full)
                            links.append(full)

                if not links and page > 1:
                    break

                scanned_pages += 1

                for item_url in links:
                    try:
                        page_obj.goto(item_url, wait_until="domcontentloaded", timeout=25000)
                        page_obj.wait_for_timeout(1500)
                        item_text = page_obj.inner_text("body")

                        matched_gems = []
                        for g in KNOWN_GEMS:
                            if re.search(re.escape(g), item_text, re.IGNORECASE):
                                clean_g = g.replace("Prismatic ", "")
                                if clean_g not in matched_gems:
                                    matched_gems.append(clean_g)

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
            f"⚠️ اسکن با مرورگر انجام شد ({scanned_pages} صفحه بررسی شد، {len(seen_urls)} لینک پیدا شد)، "
            f"اما جم غیر از Reflection's Shade در این اسکن دیده نشد."
        )
        return

    found.sort(key=lambda x: x[0])
    out = [f"✅ <b>جم‌های پیدا شده ({len(found)} مورد):</b>\n"]
    for idx, (price, gem, link) in enumerate(found, 1):
        out.append(f"{idx}. <b>{gem}</b> — <code>${price}</code>\n🔗 <a href='{link}'>لینک خرید</a>\n")

    send_telegram("\n".join(out))

if __name__ == "__main__":
    scan_market()
