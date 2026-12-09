import os
import re
import requests

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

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
    results = []
    seen_urls = set()

    for page in range(1, 16):
        try:
            search_url = f"https://market.dota2.net/en/?p={page}&search=Fractal%20Horns%20of%20Inner%20Abysm&sd=asc"
            res = requests.get(search_url, headers=HEADERS, timeout=15)
            links = re.findall(r'href="(/en/item/[^"]+|https://market\.dota2\.net/en/item/[^"]+)"', res.text)

            for link in links:
                full_url = link if link.startswith("http") else f"https://market.dota2.net{link}"
                if full_url in seen_urls:
                    continue
                seen_urls.add(full_url)

                item_res = requests.get(full_url, headers=HEADERS, timeout=15)
                gem_match = re.search(r'Prismatic:\s*([^<"\n]+)', item_res.text, re.IGNORECASE)
                if not gem_match:
                    continue

                gem_name = gem_match.group(1).strip()
                if "Reflection's Shade" in gem_name:
                    continue

                price_match = re.search(r'(\d+(?:[.,]\d+)?)\s*(?:₽|\$)|(?:\$)\s*(\d+(?:[.,]\d+)?)', item_res.text)
                if price_match:
                    raw_price = (price_match.group(1) or price_match.group(2)).replace(",", ".")
                    price_val = float(raw_price)
                else:
                    price_val = 999999.0

                results.append((price_val, gem_name, full_url))
        except Exception:
            continue

    if not results:
        send_telegram("❌ در این اسکن موردی با جم غیرپیش‌فرض پیدا نشد.")
        return

    results.sort(key=lambda x: x[0])

    lines = [f"✅ <b>لیست کامل جم‌های پیدا شده ({len(results)} مورد):</b>\n"]
    for idx, (price, gem, url) in enumerate(results, start=1):
        lines.append(f"{idx}. <b>{gem}</b> — قیمت: <code>{price}</code>\n🔗 <a href='{url}'>لینک خرید مستقیم</a>\n")

    send_telegram("\n".join(lines))

if __name__ == "__main__":
    scan_market()
