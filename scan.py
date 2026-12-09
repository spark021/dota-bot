import os
import requests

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
        try:
            requests.post(
                url,
                data={
                    "chat_id": CHAT_ID,
                    "text": text[i:i+4000],
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                },
                timeout=15,
            )
        except Exception:
            pass

def test_api():
    if not MARKET_API_KEY:
        send_telegram("⚠️ کلید <code>MARKET_API_KEY</code> در Secrets تنظیم نشده است.")
        return

    endpoints = [
        "https://market.dota2.net/api/v2/search-item-by-hash-name-specific",
        "https://market.dota2.net/api/v2/search-item-by-hash-name",
    ]
    headers = {"X-API-KEY": MARKET_API_KEY, "User-Agent": "Mozilla/5.0"}

    report = ["🔎 <b>گزارش تست API v2.0:</b>\n"]
    for h_name in HASH_NAMES[:2]:
        for ep in endpoints:
            short_ep = ep.split("/")[-1]
            try:
                resp = requests.get(
                    ep,
                    params={"key": MARKET_API_KEY, "hash_name": h_name},
                    headers=headers,
                    timeout=12,
                )
                snippet = resp.text[:250].replace("<", "&lt;").replace(">", "&gt;")
                report.append(
                    f"• <b>{short_ep}</b> [{h_name[:18]}...]: HTTP <code>{resp.status_code}</code>\n"
                    f"<code>{snippet}</code>\n"
                )
            except Exception as e:
                report.append(
                    f"• <b>{short_ep}</b> [{h_name[:18]}...]: خطا <code>{str(e)[:120]}</code>\n"
                )

    send_telegram("\n".join(report))

if __name__ == "__main__":
    test_api()
