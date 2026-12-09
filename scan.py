import os
import re
import requests

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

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
    seen = set()
    scanned_pages = 0

    for page in range(1, 16):
        try:
            url = f"https://market.dota2.net/en/?p={page}&search=Fractal%20Horns%20of%20Inner%20Abysm&sd=asc"
            res = requests.get(url, headers=HEADERS, timeout=20)
            if res.status_code != 200:
                continue
            scanned_pages += 1

            links = re.findall(r'(?:https://market\.dota2\.net)?/en/item/[^\s"\'<>]+', res.text)
            for l in links:
                full = l if l.startswith("http") else f"https://market.dota2.net{l}"
                if full in seen:
                    continue
                seen.add(full)

                r2 = requests.get(full, headers=HEADERS, timeout=20)
                html = r2.text

                matched_gems = []
                for g in KNOWN_GEMS:
                    if re.search(re.escape(g), html, re.IGNORECASE):
                        clean_g = g.replace("Prismatic ", "")
                        if clean_g not in matched_gems:
                            matched_gems.append(clean_g)

                if matched_gems:
                    p_match = re.search(r'(\d+(?:[.,]\d+)?)\s*(?:USD|\$)|(?:\$)\s*(\d+(?:[.,]\d+)?)', html)
                    price = float((p_match.group(1) or p_match.group(2)).replace(",", ".")) if p_match else 9999.0
                    found.append((price, ", ".join(matched_gems), full))
        except Exception:
            continue

    if not found:
        send_telegram(
            f"⚠️ اسکن انجام شد ({scanned_pages} صفحه بررسی شد، {len(seen)} لینک آیتم پیدا شد)، "
            f"اما جم شناخته‌شده‌ای غیر از Reflection's Shade پیدا نشد."
        )
        return

    found.sort(key=lambda x: x[0])
    out = [f"✅ <b>جم‌های پیدا شده ({len(found)} مورد):</b>\n"]
    for idx, (price, gem, link) in enumerate(found, 1):
        out.append(f"{idx}. <b>{gem}</b> — <code>${price}</code>\n🔗 <a href='{link}'>خرید</a>\n")

    send_telegram("\n".join(out))

if __name__ == "__main__":
    scan_market()
