import os
import requests
from playwright.sync_api import sync_playwright

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]

def send_telegram(text):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    requests.post(url, data={
        "chat_id": CHAT_ID,
        "text": text[:4000],
        "parse_mode": "HTML",
        "disable_web_page_preview": True
    })

def diagnose():
    test_url = "https://market.dota2.net/en/?search=Fractal%20Horns%20of%20Inner%20Abysm&sd=asc"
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
        resp = page.goto(test_url, wait_until="domcontentloaded", timeout=35000)
        page.wait_for_timeout(6000)

        status = resp.status if resp else "None"
        title = page.title()
        links_count = page.locator("a").count()
        body = page.inner_text("body").strip()
        snippet = body[:800] if body else "[متن خالی است]"

        browser.close()

    msg = (
        f"🔍 <b>گزارش تشخیصی:</b>\n"
        f"• Status: <code>{status}</code>\n"
        f"• Title: <code>{title}</code>\n"
        f"• Total links on page: <code>{links_count}</code>\n\n"
        f"<b>بخشی از متن صفحه:</b>\n<pre>{snippet}</pre>"
    )
    send_telegram(msg)

if __name__ == "__main__":
    diagnose()
