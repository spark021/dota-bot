import os
import re
import requests
from urllib.parse import quote
from playwright.sync_api import sync_playwright

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
CHAT_ID = os.environ.get("CHAT_ID", "").strip()
MARKET_API_KEY = os.environ.get("MARKET_API_KEY", "").strip()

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
    for i in range(0, len(text), 4000):
        requests.post(
            url,
            data={
                "chat_id": CHAT_ID,
                "text": text[i:i + 4000],
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=15,
        )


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
    return ""


def get_first_items():
    items = []
    headers = {"X-API-KEY": MARKET_API_KEY} if MARKET_API_KEY else {}
    for h_name in HASH_NAMES:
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
                valid = [r for r in rows if isinstance(r, dict)]
                valid.sort(key=lambda r: normalize_api_price(r.get("price"), cur))
                for r in valid[:2]:
                    u = build_item_url(r, h_name)
                    if u:
                        items.append({
                            "hash_name": h_name,
                            "price": normalize_api_price(r.get("price"), cur),
                            "url": u,
                        })
        except Exception:
            continue
    return items


def run_diag():
    samples = get_first_items()
    out = ["🧪 <b>تست تشخیص جم روی آگهی‌های ابتدایی:</b>\n"]

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-blink-features=AutomationControlled"],
        )
        page = browser.new_page(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
            viewport={"width": 1366, "height": 900},
            locale="en-US",
        )
        page.set_default_timeout(12000)

        for idx, it in enumerate(samples, 1):
            try:
                page.goto(it["url"], wait_until="domcontentloaded", timeout=10000)
                page.wait_for_timeout(1200)
                body = page.inner_text("body")
                lines = [" ".join(ln.split()).strip() for ln in body.splitlines() if ln.strip()]
                gem_lines = [ln for ln in lines if re.search(r"gem|socket|autopurchase", ln, re.IGNORECASE)]
                snippet = " | ".join(gem_lines[:6]) if gem_lines else "هیچ خط مرتبط با gem/socket/autopurchase پیدا نشد"
                out.append(
                    f"{idx}. <b>{it['hash_name']}</b> — <code>${it['price']}</code>\n"
                    f"🔗 <a href='{it['url']}'>لینک</a>\n"
                    f"📝 <code>{snippet[:350]}</code>\n"
                )
            except Exception as e:
                out.append(f"{idx}. خطا در باز کردن: {e}\n")

        browser.close()

    send_telegram("\n".join(out))


if __name__ == "__main__":
    run_diag()
