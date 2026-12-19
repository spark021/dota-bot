import os
import re
import time
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import quote
from playwright.sync_api import sync_playwright

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
CHAT_ID = os.environ.get("CHAT_ID", "").strip()
CHAT_ID_2 = os.environ.get("CHAT_ID_2", "").strip()
MARKET_API_KEY = os.environ.get("MARKET_API_KEY", "").strip()

MAX_PRICE = 5000.0  # سقف قیمت به دلار (قابل تغییر)
MAX_DISPLAY_PRICE = 800.0  # سقف آیتم‌های نمایش داده‌شده در گزارش تلگرام
MAX_TELEGRAM_MESSAGE_LENGTH = 4050
MAX_RUNTIME_SEC = 840  # ۱۴ دقیقه
WORKERS = 4  # ۴ مرورگر هم‌زمان مثل قبل
PAGE_RETRY_WAIT_MS = 1200

PRIORITY_GEMS = {
    "creator's light",
    "rubiline",
    "plushy shag",
    "cursed black",
    "legacy",
    "ships in the night",
    "miasmatic grey",
    "dungeon doom",
    "earth green",
}

VARIANTS = [
    ("Autographed", re.compile(r"autographed\s+fractal\s+horns\s+of\s+inner\s+abysm", re.IGNORECASE)),
    ("Inscribed", re.compile(r"inscribed\s+fractal\s+horns\s+of\s+inner\s+abysm", re.IGNORECASE)),
    ("Exalted", re.compile(r"exalted\s+fractal\s+horns\s+of\s+inner\s+abysm", re.IGNORECASE)),
    ("Standard", re.compile(r"fractal\s+horns\s+of\s+inner\s+abysm", re.IGNORECASE)),
]

HASH_NAMES = [
    "Fractal Horns of Inner Abysm",
    "Inscribed Fractal Horns of Inner Abysm",
    "Exalted Fractal Horns of Inner Abysm",
    "Autographed Fractal Horns of Inner Abysm",
]


def send_telegram(text):
    if not BOT_TOKEN:
        return
    chat_ids = [cid for cid in (CHAT_ID, CHAT_ID_2) if cid]
    if not chat_ids:
        return

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    clean_text = text if (text and text.strip()) else "ℹ️ اسکن تمام شد."

    chunks = []
    current = ""
    for line in clean_text.splitlines(keepends=True):
        visible_text = re.sub(r"<[^>]*>", "", current + line)
        if len(visible_text) > MAX_TELEGRAM_MESSAGE_LENGTH and current:
            chunks.append(current)
            current = line
        else:
            current += line
    if current:
        chunks.append(current)

    for cid in chat_ids:
        for chunk in chunks:
            try:
                resp = requests.post(
                    url,
                    data={
                        "chat_id": cid,
                        "text": chunk,
                        "parse_mode": "HTML",
                        "disable_web_page_preview": True,
                    },
                    timeout=15,
                )
                if resp.status_code != 200:
                    requests.post(
                        url,
                        data={
                            "chat_id": cid,
                            "text": chunk,
                            "disable_web_page_preview": True,
                        },
                        timeout=15,
                    )
            except Exception:
                pass


def detect_variant_strict(text):
    for label, pattern in VARIANTS:
        if pattern.search(text):
            return label
    return "Standard"


def normalize_api_price(raw_price, currency="USD"):
    try:
        val = float(raw_price)
        if val <= 0:
            return 999999.0
        cur = str(currency).upper()
        if cur in ("USD", "EUR"):
            # API payloads may contain cents or a decimal dollar/euro value.
            if val >= 10000:
                val /= 1000.0
            return round(val, 3)
        if cur == "RUB":
            return round(val / 100.0, 3)
        if val >= 10000:
            return round(val / 1000.0, 3)
        return round(val, 3)
    except Exception:
        return 999999.0


def build_item_url(row, hash_name):
    cls = row.get("class")
    inst = row.get("instance")
    if cls and inst:
        return f"https://market.dota2.net/en/item/{cls}-{inst}-{quote(hash_name)}/"
    return f"https://market.dota2.net/en/?search={quote(hash_name)}&sd=asc"


def fetch_api_listings():
    listings = []
    if not MARKET_API_KEY:
        return listings

    headers = {"X-API-KEY": MARKET_API_KEY}
    for h_name in HASH_NAMES:
        variant = detect_variant_strict(h_name)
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
                if isinstance(rows, list):
                    valid_rows = [r for r in rows if isinstance(r, dict)]
                    valid_rows.sort(key=lambda r: normalize_api_price(r.get("price"), cur))
                    for row in valid_rows:
                        price_val = normalize_api_price(row.get("price"), cur)
                        if price_val >= 999999.0 or price_val > MAX_PRICE:
                            continue
                        url = build_item_url(row, h_name)
                        listings.append({
                            "price": price_val,
                            "variant": variant,
                            "url": url,
                        })
            else:
                print(
                    f"API classification: http={resp.status_code} "
                    f"hash_name={h_name!r}"
                )
        except Exception as exc:
            print(
                f"API classification: request-error "
                f"hash_name={h_name!r} error={exc.__class__.__name__}: {exc}"
            )
            continue

    listings.sort(key=lambda x: x["price"])
    return listings


def extract_all_prismatic_gems(full_body_text):
    if not full_body_text:
        return []

    marker = "requests to autopurchase"
    idx = full_body_text.lower().find(marker)
    item_section = full_body_text[:idx] if idx > 50 else full_body_text

    gems_found = []
    for ln in item_section.splitlines():
        clean_ln = " ".join(ln.split()).strip()
        if "prismatic gem" not in clean_ln.lower():
            continue

        m = re.search(r"([A-Za-z0-9'().,\- ]+?)\s*Prismatic\s*Gem", clean_ln, re.IGNORECASE)
        if m:
            gem_name = " ".join(m.group(1).split()).strip(" :-|•")
            if 2 <= len(gem_name) <= 45 and gem_name not in gems_found:
                gems_found.append(gem_name)

    return gems_found


def build_targets(api_listings):
    selected = []
    seen_urls = set()
    for it in api_listings:
        if it["url"] not in seen_urls:
            seen_urls.add(it["url"])
            selected.append(it)

    selected.sort(key=lambda x: x["price"])
    return selected


def scan_chunk(chunk_items, start_time):
    local_candidates = []
    local_checked = 0
    local_statuses = {
        "gems": 0,
        "genuinely_empty": 0,
        "timeout": 0,
        "challenge": 0,
        "error": 0,
    }

    def classify_page(status_code, body_text):
        lower_text = (body_text or "").lower()
        challenge_markers = (
            "captcha",
            "challenge",
            "cloudflare",
            "just a moment",
            "rate limit",
            "too many requests",
            "доступ ограничен",
        )
        if status_code in (403, 429) or any(marker in lower_text for marker in challenge_markers):
            return "challenge"
        return None

    def read_page(page, item):
        status_code = None
        body_text = ""
        try:
            response = page.goto(item["url"], wait_until="domcontentloaded", timeout=8000)
            status_code = response.status if response else None
            page.wait_for_timeout(450)
            body_text = page.inner_text("body")
            return status_code, body_text, None
        except Exception as exc:
            exc_name = exc.__class__.__name__.lower()
            if "timeout" in exc_name:
                return status_code, body_text, "timeout"
            return status_code, body_text, "error"

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-blink-features=AutomationControlled"],
            )
            context = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
                viewport={"width": 1366, "height": 900},
                locale="en-US",
            )
            page = context.new_page()
            page.set_default_timeout(10000)

            for item in chunk_items:
                if time.time() - start_time > MAX_RUNTIME_SEC:
                    break
                local_checked += 1
                status_code, body_text, read_error = read_page(page, item)
                if read_error:
                    page.wait_for_timeout(PAGE_RETRY_WAIT_MS)
                    retry_status, retry_body, retry_error = read_page(page, item)
                    if retry_error:
                        local_statuses[retry_error] += 1
                        print(
                            f"Page classification: {retry_error} after retry "
                            f"url={item['url']} status={retry_status}"
                        )
                        continue
                    status_code = retry_status
                    body_text = retry_body
                    read_error = None

                classification = classify_page(status_code, body_text)
                gems = extract_all_prismatic_gems(body_text)

                if classification:
                    page.wait_for_timeout(PAGE_RETRY_WAIT_MS)
                    retry_status, retry_body, retry_error = read_page(page, item)
                    if retry_error:
                        local_statuses[retry_error] += 1
                        print(
                            f"Page classification: {retry_error} after challenge retry "
                            f"url={item['url']} status={retry_status}"
                        )
                    else:
                        retry_classification = classify_page(retry_status, retry_body)
                        retry_gems = extract_all_prismatic_gems(retry_body)
                        if retry_classification:
                            local_statuses["challenge"] += 1
                            print(
                                f"Page classification: challenge/rate-limit after retry "
                                f"url={item['url']} status={retry_status}"
                            )
                        elif retry_gems:
                            local_statuses["gems"] += 1
                            for g in retry_gems:
                                local_candidates.append((item["price"], item["variant"], g, item["url"]))
                        else:
                            local_statuses["genuinely_empty"] += 1
                elif gems:
                    local_statuses["gems"] += 1
                    for g in gems:
                        local_candidates.append((item["price"], item["variant"], g, item["url"]))
                else:
                    page.wait_for_timeout(PAGE_RETRY_WAIT_MS)
                    retry_status, retry_body, retry_error = read_page(page, item)
                    if retry_error:
                        local_statuses[retry_error] += 1
                        print(
                            f"Page classification: {retry_error} after retry "
                            f"url={item['url']} status={retry_status}"
                        )
                        continue

                    retry_classification = classify_page(retry_status, retry_body)
                    retry_gems = extract_all_prismatic_gems(retry_body)
                    if retry_classification:
                        local_statuses["challenge"] += 1
                        print(
                            f"Page classification: challenge/rate-limit after retry "
                            f"url={item['url']} status={retry_status}"
                        )
                    elif retry_gems:
                        local_statuses["gems"] += 1
                        for g in retry_gems:
                            local_candidates.append((item["price"], item["variant"], g, item["url"]))
                    else:
                        local_statuses["genuinely_empty"] += 1

            browser.close()
    except Exception as exc:
        local_statuses["error"] += 1
        print(f"Browser classification: browser-error {exc.__class__.__name__}: {exc}")

    return local_checked, local_candidates, local_statuses


def scan_market():
    start_time = time.time()

    api_listings = fetch_api_listings()
    raw_candidates = []
    checked_count = 0
    scan_statuses = {
        "gems": 0,
        "genuinely_empty": 0,
        "timeout": 0,
        "challenge": 0,
        "error": 0,
    }

    targets = build_targets(api_listings)
    if targets:
        chunks = [targets[i::WORKERS] for i in range(WORKERS) if targets[i::WORKERS]]
        with ThreadPoolExecutor(max_workers=len(chunks)) as pool:
            futures = [pool.submit(scan_chunk, ch, start_time) for ch in chunks]
            for fut in as_completed(futures):
                try:
                    c_cnt, c_items, c_statuses = fut.result()
                except Exception as exc:
                    c_cnt, c_items, c_statuses = 0, [], {
                        "gems": 0,
                        "genuinely_empty": 0,
                        "timeout": 0,
                        "challenge": 0,
                        "error": 1,
                    }
                    print(f"Worker classification: error {exc.__class__.__name__}: {exc}")
                checked_count += c_cnt
                raw_candidates.extend(c_items)
                for status_name, count in c_statuses.items():
                    scan_statuses[status_name] += count

    cheapest_by_gem = {}
    all_cheapest_by_gem = {}
    for price_val, variant, gem_name, item_url in raw_candidates:
        key = gem_name.lower()
        if key not in all_cheapest_by_gem or price_val < all_cheapest_by_gem[key][0]:
            all_cheapest_by_gem[key] = (price_val, variant, gem_name, item_url)
        if price_val > MAX_DISPLAY_PRICE:
            continue
        if key not in cheapest_by_gem or price_val < cheapest_by_gem[key][0]:
            cheapest_by_gem[key] = (price_val, variant, gem_name, item_url)

    found = sorted(cheapest_by_gem.values(), key=lambda x: x[0])
    elapsed = int(time.time() - start_time)
    api_status = "فعال" if MARKET_API_KEY else "غیرفعال"
    suspicious_count = scan_statuses["timeout"] + scan_statuses["challenge"] + scan_statuses["error"]
    complete_scan = checked_count == len(targets)
    confirmed_empty = complete_scan and suspicious_count == 0

    print(
        "Scan summary: "
        f"checked={checked_count}/{len(targets)} elapsed={elapsed}s "
        f"gems={scan_statuses['gems']} genuinely_empty={scan_statuses['genuinely_empty']} "
        f"timeout={scan_statuses['timeout']} challenge={scan_statuses['challenge']} "
        f"error={scan_statuses['error']} found_under_800={len(found)}"
    )

    if not found:
        if not targets:
            send_telegram(
                f"⚠️ <b>نتیجه اسکن نامعتبر است</b> "
                f"(هیچ آگهی قابل اسکن دریافت نشد در {elapsed} ثانیه | API: {api_status}). "
                f"عدم مشاهده جم تأیید نشده است."
            )
        elif all_cheapest_by_gem:
            send_telegram(
                f"ℹ️ جمی پیدا شد، اما هیچ آیتم زیر ${int(MAX_DISPLAY_PRICE)} وجود ندارد "
                f"(<b>{checked_count}/{len(targets)}</b> آگهی در {elapsed} ثانیه)."
            )
        elif confirmed_empty:
            send_telegram(
                f"ℹ️ اسکن تأیید شد (<b>{checked_count}/{len(targets)}</b> آگهی زیر ${int(MAX_PRICE)} "
                f"در {elapsed} ثانیه | API: {api_status})، اما جمی پیدا نشد."
            )
        else:
            send_telegram(
                f"⚠️ <b>نتیجه اسکن مشکوک است</b> "
                f"({checked_count}/{len(targets)} آگهی بررسی شد؛ "
                f"{suspicious_count} تایم‌اوت/چالش/خطا در {elapsed} ثانیه | API: {api_status}). "
                f"عدم مشاهده جم تأیید نشده است."
            )
        return

    lines = [
        f"💎 زیر ${int(MAX_DISPLAY_PRICE)} ({len(found)} | {checked_count}/{len(targets)}):"
    ]
    for price, variant, gem, link in found:
        p_str = f"${price:.2f}".rstrip("0").rstrip(".") if price < 999999.0 else "نامشخص"
        badge = "⭐ " if any(p in gem.lower() for p in PRIORITY_GEMS) else ""
        lines.append(f"{badge}<a href='{link}'>{gem}</a> [{variant}] — {p_str}")

    send_telegram("\n".join(lines))


if __name__ == "__main__":
    scan_market()
