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
    # اول از روی خود URL و عنوان آیتم تشخیص بده تا با بخش‌های کناری صفحه قاطی نشود
    for label, pattern in VARIANTS:
        if pattern.search(url_or_title):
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

def find_gems_in_text(text):
    matched = []
    for g in REAL_GEMS:
        if re.search(re.escape(g), text, re.IGNORECASE):
            if g not in matched:
                matched.append(g)
    return matched

def extract_item_specific_gems(page_obj):
    # سعی کن فقط بخش مربوط به مشخصات/توضیحات آیتم را بخواند نه کل صفحه را
    selectors = [
        "[class*='description']",
        "[class*='item-info']",
        "[class*='item_info']",
        "[class*='socket']",
        "[class*='gem']",
        "[class*='params']",
        "[class*='detail']",
        "main"
    ]
    collected = []
    for sel in selectors:
        try:
            loc = page_obj.locator(sel)
            count = min(loc.count(), 4)
            for i in range(count):
                txt = loc.nth(i).inner_text(timeout=1500)
                # فقط بخش‌هایی که اندازه معقولی دارند و لیست کل سایت نیستند
                if 5 < len(txt) < 2500:
                    for g in find_gems_in_text(txt):
                        if g not in collected:
                            collected.append(g)
        except Exception:
            continue
    return collected

def scan_market():
    start_time = time.time()
    max_runtime_sec = 115

    found = []
    seen_links = set()
    seen_entries = set()
    scanned_pages = 0
    deep_checked_items = 0
    empty_pages_streak = 0
    last_err = ""
    max_pages = 40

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
            page.set_default_timeout(25000)

            for p_num in range(1, max_pages + 1):
                if time.time() - start_time > max_runtime_sec:
                    break

                try:
                    url = f"https://market.dota2.net/en/?p={p_num}&search=Fractal%20Horns%20of%20Inner%20Abysm&sd=asc"
                    page.goto(url, wait_until="domcontentloaded", timeout=25000)
                    page.wait_for_timeout(2000)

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

                    for item_url, a_tag, var_from_link in page_items:
                        if time.time() - start_time > max_runtime_sec:
                            break

                        parent = a_tag.parent
                        for _ in range(2):
                            if parent and parent.parent:
                                parent = parent.parent
                        card_text = parent.get_text(" | ", strip=True) if parent else a_tag.get_text(" ", strip=True)

                        variant = var_from_link or detect_variant_strict(a_tag.get_text(" ", strip=True)) or "Standard"
                        price_val = extract_price_near(card_text)
                        matched = find_gems_in_text(card_text)

                        hint_in_card = bool(re.search(r"prismatic|gem|socket|paint", card_text, re.IGNORECASE))
                        if not matched and (p_num <= 3 or hint_in_card):
                            try:
                                page.goto(item_url, wait_until="domcontentloaded", timeout=12000)
                                page.wait_for_timeout(800)
                                deep_checked_items += 1
                                matched = extract_item_specific_gems(page)
                                if price_val >= 999999.0:
                                    price_val = extract_price_near(page.inner_text("body"))
                            except Exception:
                                pass

                        gem_str = ", ".join(matched)
                        entry_key = (item_url, gem_str, round(price_val, 3))
                        if matched and "Reflection's Shade" not in gem_str and entry_key not in seen_entries:
                            seen_entries.add(entry_key)
                            found.append((price_val, variant, gem_str, item_url, p_num))

                except Exception as e:
                    last_err = str(e)[:120]
                    continue

            browser.close()
    except Exception as e:
        last_err = str(e)[:120]

    elapsed = int(time.time() - start_time)

    if not found:
        err_note = f"\nجزئیات: <code>{last_err}</code>" if (scanned_pages == 0 and last_err) else ""
        send_telegram(
            f"ℹ️ اسکن انجام شد (<b>{scanned_pages}</b> صفحه و <b>{deep_checked_items}</b> آیتم در {elapsed} ثانیه چک شد)، "
            f"اما جم غیرپیش‌فرض پیدا نشد.{err_note}"
        )
        return

    found.sort(key=lambda x: x[0])
    lines = [f"🔥 <b>جم‌های پیدا شده — مرتب از ارزان‌ترین ({len(found)} مورد):</b>\n"]
    for idx, (price, variant, gem, link, p_num) in enumerate(found, 1):
        p_str = f"{price}" if price < 999999.0 else "نامشخص"
        lines.append(
            f"{idx}. <b>{gem}</b> [{variant}] (صفحه {p_num}) — قیمت: <code>{p_str}</code>\n"
            f"🔗 <a href='{link}'>خرید سریع</a>\n"
        )

    send_telegram("\n".join(lines))

if __name__ == "__main__":
    scan_market()
