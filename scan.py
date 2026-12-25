import os
import re
import time
import html
import json
import math
import requests
from requests.adapters import HTTPAdapter
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import quote
from playwright.sync_api import sync_playwright
from urllib3.util.retry import Retry

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
CHAT_ID = os.environ.get("CHAT_ID", "").strip()
CHAT_ID_2 = os.environ.get("CHAT_ID_2", "").strip()
ALERT_CHAT_ID = os.environ.get("ALERT_CHAT_ID", "").strip()
MARKET_API_KEY = os.environ.get("MARKET_API_KEY", "").strip()

MAX_PRICE = 5000.0  # سقف قیمت به دلار (قابل تغییر)
MAX_DISPLAY_PRICE = 800.0  # سقف آیتم‌های نمایش داده‌شده در گزارش تلگرام
MAX_TELEGRAM_MESSAGE_LENGTH = 4050
MAX_RUNTIME_SEC = 840  # ۱۴ دقیقه
WORKERS = max(1, int(os.environ.get("SCAN_WORKERS", "4")))  # تعداد مرورگرهای هم‌زمان (پیش‌فرض ۴)
PAGE_TIMEOUT_MS = 6000
PAGE_RETRY_TIMEOUT_MS = 3500
PAGE_CONTENT_TIMEOUT_MS = 2500
PAGE_RETRY_WAIT_MS = 250
ALERTS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "alerts.json")
RUN_TIMINGS = {}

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

GEM_SLUG_TO_NAME = {
    "creatorslight": "creator's light",
    "creators_light": "creator's light",
    "rubiline": "rubiline",
    "plushyshag": "plushy shag",
    "plushy_shag": "plushy shag",
    "cursedblack": "cursed black",
    "cursed_black": "cursed black",
    "legacy": "legacy",
    "shipsinthenight": "ships in the night",
    "ships_in_the_night": "ships in the night",
    "miasmaticgrey": "miasmatic grey",
    "miasmatic_grey": "miasmatic grey",
    "dungeondoom": "dungeon doom",
    "dungeon_doom": "dungeon doom",
    "earthgreen": "earth green",
    "earth_green": "earth green",
    "reflectionsshade": "reflection's shade",
    "reflections_shade": "reflection's shade",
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

HTTP_SESSION = requests.Session()
HTTP_RETRY = Retry(
    total=1,
    connect=1,
    read=0,
    status=1,
    status_forcelist=(429, 500, 502, 503, 504),
    allowed_methods=frozenset(("GET",)),
    backoff_factor=0.2,
    respect_retry_after_header=False,
    raise_on_status=False,
)
HTTP_ADAPTER = HTTPAdapter(
    pool_connections=WORKERS,
    pool_maxsize=WORKERS,
    max_retries=HTTP_RETRY,
    pool_block=True,
)
HTTP_SESSION.mount("http://", HTTP_ADAPTER)
HTTP_SESSION.mount("https://", HTTP_ADAPTER)


def add_run_timing(name, elapsed):
    RUN_TIMINGS[name] = RUN_TIMINGS.get(name, 0.0) + elapsed


def send_telegram(text, chat_ids=None, disable_notification=False):
    stage_start = time.monotonic()
    try:
        if not BOT_TOKEN:
            return
        recipients = chat_ids if chat_ids is not None else (CHAT_ID, CHAT_ID_2)
        recipients = [str(cid) for cid in recipients if str(cid).strip()]
        if not recipients:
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

        for cid in recipients:
            for chunk in chunks:
                try:
                    resp = HTTP_SESSION.post(
                        url,
                        data={
                            "chat_id": cid,
                            "text": chunk,
                            "parse_mode": "HTML",
                            "disable_web_page_preview": True,
                            "disable_notification": disable_notification,
                        },
                        timeout=(3, 7),
                    )
                    if resp.status_code != 200:
                        fallback = HTTP_SESSION.post(
                            url,
                            data={
                                "chat_id": cid,
                                "text": chunk,
                                "disable_web_page_preview": True,
                                "disable_notification": disable_notification,
                            },
                            timeout=(3, 7),
                        )
                        if fallback.status_code != 200:
                            print(f"Telegram send failed: chat_id={cid} http={fallback.status_code}")
                except requests.RequestException as exc:
                    print(f"Telegram send failed: chat_id={cid} error={exc}")
    finally:
        add_run_timing("telegram_send", time.monotonic() - stage_start)


def save_alert_state(state):
    stage_start = time.monotonic()
    try:
        temp_path = ALERTS_FILE + ".tmp"
        with open(temp_path, "w", encoding="utf-8") as state_file:
            json.dump(state, state_file, ensure_ascii=False, indent=2)
            state_file.write("\n")
        os.replace(temp_path, ALERTS_FILE)
    finally:
        add_run_timing("state_save", time.monotonic() - stage_start)


def load_alert_state():
    if not os.path.exists(ALERTS_FILE):
        state = {
            "alerts": {"plushy shag": 140.0},
            "display_max": MAX_DISPLAY_PRICE,
            "last_update_id": 0,
            "processed_command_messages": [],
        }
        save_alert_state(state)
        return state

    with open(ALERTS_FILE, "r", encoding="utf-8") as state_file:
        state = json.load(state_file)
    if not isinstance(state, dict) or not isinstance(state.get("alerts"), dict):
        raise ValueError(f"Invalid alert state structure in {ALERTS_FILE}")
    try:
        display_max = float(state["display_max"])
        last_update_id = int(state["last_update_id"])
        processed_command_messages = state.get("processed_command_messages", [])
        alerts = {
            str(name).strip().casefold(): float(price)
            for name, price in state["alerts"].items()
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Invalid alert state values in {ALERTS_FILE}") from exc
    if not math.isfinite(display_max) or display_max <= 0 or last_update_id < 0:
        raise ValueError(f"Invalid display_max or last_update_id in {ALERTS_FILE}")
    if not isinstance(processed_command_messages, list) or any(
        not isinstance(message_key, str) for message_key in processed_command_messages
    ):
        raise ValueError(f"Invalid processed_command_messages in {ALERTS_FILE}")
    if any(not name or not math.isfinite(price) or price <= 0 for name, price in alerts.items()):
        raise ValueError(f"Invalid alert name or price in {ALERTS_FILE}")
    return {
        "alerts": alerts,
        "display_max": display_max,
        "last_update_id": last_update_id,
        "processed_command_messages": processed_command_messages,
    }


ALERT_STATE = load_alert_state()


def process_telegram_commands():
    if not BOT_TOKEN:
        return
    allowed_chat_ids = {str(cid) for cid in (CHAT_ID, CHAT_ID_2) if cid}
    if not allowed_chat_ids:
        return

    offset = ALERT_STATE["last_update_id"] + 1
    get_updates_start = time.monotonic()
    try:
        response = HTTP_SESSION.get(
            f"https://api.telegram.org/bot{BOT_TOKEN}/getUpdates",
            params={"offset": offset, "timeout": 0},
            timeout=(3, 8),
        )
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        print(f"Telegram getUpdates failed: {exc}")
        return
    finally:
        add_run_timing("getUpdates", time.monotonic() - get_updates_start)
    print(f"Telegram getUpdates requested: offset={offset}")
    if not isinstance(payload, dict) or not payload.get("ok"):
        print("Telegram getUpdates returned an invalid response")
        return

    updates = payload.get("result", [])
    if not isinstance(updates, list):
        print("Telegram getUpdates result is not a list")
        return

    previous_update_id = ALERT_STATE["last_update_id"]
    new_updates = []
    seen_update_ids = set()
    duplicate_count = 0
    for update in updates:
        if not isinstance(update, dict):
            continue
        update_id = update.get("update_id")
        if (
            type(update_id) is not int
            or update_id <= previous_update_id
            or update_id in seen_update_ids
        ):
            duplicate_count += 1
            continue
        seen_update_ids.add(update_id)
        new_updates.append(update)

    if not new_updates:
        if duplicate_count:
            print(f"Telegram update dedup: skipped {duplicate_count} already-processed updates")
        return

    max_update_id = max(seen_update_ids)
    new_updates.sort(key=lambda update: update["update_id"])
    pending_replies = []
    processed_command_messages = ALERT_STATE["processed_command_messages"]
    processed_message_keys = set(processed_command_messages)
    new_processed_message_keys = []
    duplicate_command_count = 0
    for update in new_updates:
        message = update.get("message") or update.get("edited_message")
        if not isinstance(message, dict):
            continue
        chat = message.get("chat")
        if not isinstance(chat, dict):
            continue
        chat_id = str(chat.get("id", ""))
        if chat_id not in allowed_chat_ids:
            continue
        text = message.get("text", "")
        if not isinstance(text, str) or not text.startswith("/"):
            continue
        message_id = message.get("message_id")
        message_key = (
            f"{chat_id}:{message_id}"
            if type(message_id) is int
            else f"{chat_id}:update:{update['update_id']}"
        )
        if message_key in processed_message_keys:
            duplicate_command_count += 1
            continue

        match = re.match(
            r"^/([A-Za-z]+)(?:_([A-Za-z0-9_]+))?(?:@[A-Za-z0-9_]+)?(?:\s+(.*))?$",
            text.strip(),
            re.DOTALL,
        )
        if not match:
            continue
        command = match.group(1).lower()
        gem_slug = (match.group(2) or "").casefold()
        arguments = (match.group(3) or "").strip()
        reply = None

        if command == "set":
            if gem_slug:
                gem_name = GEM_SLUG_TO_NAME.get(gem_slug)
                if gem_name is None:
                    reply = f"slug ناشناخته: {html.escape(gem_slug)}"
                else:
                    try:
                        price = float(arguments)
                        if not math.isfinite(price) or price <= 0:
                            raise ValueError
                    except ValueError:
                        reply = "استفاده: /set_<gem_slug> <price>"
                    else:
                        ALERT_STATE["alerts"][gem_name] = price
                        reply = f"هشدار {html.escape(gem_name)} روی ${price:g} تنظیم شد."
            else:
                parts = arguments.rsplit(None, 1)
                if len(parts) != 2:
                    reply = "استفاده: /set <gem name> <price>"
                else:
                    gem_name = parts[0].strip().casefold()
                    try:
                        price = float(parts[1])
                        if not gem_name or not math.isfinite(price) or price <= 0:
                            raise ValueError
                    except ValueError:
                        reply = "نام جم یا قیمت معتبر نیست."
                    else:
                        ALERT_STATE["alerts"][gem_name] = price
                        reply = f"هشدار {html.escape(gem_name)} روی ${price:g} تنظیم شد."
        elif command == "del":
            gem_name = GEM_SLUG_TO_NAME.get(gem_slug) if gem_slug else arguments.casefold()
            if gem_slug and gem_name is None:
                reply = f"slug ناشناخته: {html.escape(gem_slug)}"
            elif not gem_name:
                reply = "استفاده: /del <gem name>"
            elif ALERT_STATE["alerts"].pop(gem_name, None) is None:
                reply = f"هشداری برای {html.escape(gem_name)} ثبت نشده بود."
            else:
                reply = f"هشدار {html.escape(gem_name)} حذف شد."
        elif command == "list":
            alert_lines = [
                f"• {html.escape(name)} — ${price:g}"
                for name, price in sorted(ALERT_STATE["alerts"].items())
            ]
            alerts_text = "\n".join(alert_lines) if alert_lines else "بدون هشدار فعال"
            reply = f"هشدارها:\n{alerts_text}\nسقف گزارش: ${ALERT_STATE['display_max']:g}"
        elif command == "max":
            try:
                display_max = float(arguments)
                if not math.isfinite(display_max) or display_max <= 0:
                    raise ValueError
            except ValueError:
                reply = "استفاده: /max <price> (قیمت باید مثبت باشد)"
            else:
                ALERT_STATE["display_max"] = display_max
                reply = f"سقف گزارش روی ${display_max:g} تنظیم شد."

        if reply:
            pending_replies.append((chat_id, reply))
            processed_message_keys.add(message_key)
            new_processed_message_keys.append(message_key)

    ALERT_STATE["last_update_id"] = max_update_id
    ALERT_STATE["processed_command_messages"] = (
        processed_command_messages + new_processed_message_keys
    )[-256:]
    save_alert_state(ALERT_STATE)
    print(
        f"Telegram commands completed: last_update_id={max_update_id} "
        f"replies={len(pending_replies)} duplicate_commands={duplicate_command_count}"
    )
    for chat_id, reply in pending_replies:
        send_telegram(reply, chat_ids=[chat_id])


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
            resp = HTTP_SESSION.get(
                "https://market.dota2.net/api/v2/search-item-by-hash-name-specific",
                params={"key": MARKET_API_KEY, "hash_name": h_name},
                headers=headers,
                timeout=(3, 5),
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
    duplicate_count = 0
    for it in api_listings:
        if it["url"] not in seen_urls:
            seen_urls.add(it["url"])
            selected.append(it)
        else:
            duplicate_count += 1

    if duplicate_count:
        print(f"Target cache: skipped {duplicate_count} duplicate page URLs")

    selected.sort(key=lambda x: x["price"])
    return selected


def scan_chunk(chunk_items, start_time, worker_id):
    worker_start = time.monotonic()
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

    def needs_retry(status_code, body_text):
        body_length = len((body_text or "").strip())
        return (
            status_code is None
            or status_code in (408, 425)
            or status_code >= 500
            or body_length < 80
        )

    def read_page(page, item, timeout_ms):
        status_code = None
        body_text = ""
        try:
            response = page.goto(item["url"], wait_until="domcontentloaded", timeout=timeout_ms)
            status_code = response.status if response else None
            page.wait_for_timeout(250)
            body_text = page.inner_text("body", timeout=PAGE_CONTENT_TIMEOUT_MS)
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
                args=[
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-blink-features=AutomationControlled",
                ],
            )
            context = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
                viewport={"width": 1366, "height": 900},
                locale="en-US",
            )
            page = context.new_page()
            page.set_default_timeout(PAGE_CONTENT_TIMEOUT_MS)

            for item in chunk_items:
                if time.monotonic() - start_time > MAX_RUNTIME_SEC:
                    break
                local_checked += 1
                retried = False
                status_code, body_text, read_error = read_page(page, item, PAGE_TIMEOUT_MS)
                if read_error:
                    page.wait_for_timeout(PAGE_RETRY_WAIT_MS)
                    status_code, body_text, read_error = read_page(page, item, PAGE_RETRY_TIMEOUT_MS)
                    retried = True
                    if read_error:
                        local_statuses[read_error] += 1
                        print(
                            f"Page classification: {read_error} after retry "
                            f"url={item['url']} status={status_code}"
                        )
                        continue

                classification = classify_page(status_code, body_text)
                gems = extract_all_prismatic_gems(body_text)

                if (classification or (not gems and needs_retry(status_code, body_text))) and not retried:
                    page.wait_for_timeout(PAGE_RETRY_WAIT_MS)
                    status_code, body_text, read_error = read_page(
                        page,
                        item,
                        PAGE_RETRY_TIMEOUT_MS,
                    )
                    if read_error:
                        local_statuses[read_error] += 1
                        print(
                            f"Page classification: {read_error} after retry "
                            f"url={item['url']} status={status_code}"
                        )
                        continue
                    classification = classify_page(status_code, body_text)
                    gems = extract_all_prismatic_gems(body_text)

                if classification:
                    local_statuses["challenge"] += 1
                    print(
                        f"Page classification: challenge/rate-limit "
                        f"url={item['url']} status={status_code}"
                    )
                elif gems:
                    local_statuses["gems"] += 1
                    for g in gems:
                        local_candidates.append((item["price"], item["variant"], g, item["url"]))
                elif needs_retry(status_code, body_text):
                    local_statuses["error"] += 1
                    print(
                        f"Page classification: incomplete after retry "
                        f"url={item['url']} status={status_code}"
                    )
                else:
                    local_statuses["genuinely_empty"] += 1

            browser.close()
    except Exception as exc:
        local_statuses["error"] += 1
        print(f"Browser classification: browser-error {exc.__class__.__name__}: {exc}")

    worker_elapsed = time.monotonic() - worker_start
    average_per_item = worker_elapsed / local_checked if local_checked else 0.0
    print(
        f"Worker {worker_id} timing: checked={local_checked}/{len(chunk_items)} "
        f"elapsed={worker_elapsed:.1f}s "
        f"avg_per_item={average_per_item:.2f}s"
    )
    return local_checked, local_candidates, local_statuses


def log_run_timings(start_time, timings):
    elapsed = time.monotonic() - start_time
    scan_elapsed = sum(timings.get(name, 0.0) for name in ("api", "target_dedup", "scraping"))
    print(
        "Run timings: "
        f"total={elapsed:.1f}s "
        f"telegram_commands={timings.get('telegram_commands', 0.0):.1f}s "
        f"getUpdates={RUN_TIMINGS.get('getUpdates', 0.0):.1f}s "
        f"api={timings.get('api', 0.0):.1f}s "
        f"target_dedup={timings.get('target_dedup', 0.0):.1f}s "
        f"scraping={timings.get('scraping', 0.0):.1f}s "
        f"scan={scan_elapsed:.1f}s "
        f"aggregation_reporting={timings.get('aggregation_reporting', 0.0):.1f}s "
        f"telegram_send={RUN_TIMINGS.get('telegram_send', 0.0):.1f}s "
        f"state_save={RUN_TIMINGS.get('state_save', 0.0):.1f}s"
    )


def scan_market():
    start_time = time.monotonic()
    RUN_TIMINGS.clear()
    timings = {}
    stage_start = time.monotonic()
    process_telegram_commands()
    timings["telegram_commands"] = time.monotonic() - stage_start
    display_max = ALERT_STATE["display_max"]

    stage_start = time.monotonic()
    api_listings = fetch_api_listings()
    timings["api"] = time.monotonic() - stage_start
    raw_candidates = []
    checked_count = 0
    scan_statuses = {
        "gems": 0,
        "genuinely_empty": 0,
        "timeout": 0,
        "challenge": 0,
        "error": 0,
    }

    stage_start = time.monotonic()
    targets = build_targets(api_listings)
    timings["target_dedup"] = time.monotonic() - stage_start
    stage_start = time.monotonic()
    if targets:
        chunks = [targets[i::WORKERS] for i in range(WORKERS) if targets[i::WORKERS]]
        with ThreadPoolExecutor(max_workers=len(chunks)) as pool:
            futures = [
                pool.submit(scan_chunk, ch, start_time, worker_id)
                for worker_id, ch in enumerate(chunks, start=1)
            ]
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
    timings["scraping"] = time.monotonic() - stage_start

    stage_start = time.monotonic()
    cheapest_by_gem = {}
    all_cheapest_by_gem = {}
    for price_val, variant, gem_name, item_url in raw_candidates:
        key = gem_name.lower()
        if key not in all_cheapest_by_gem or price_val < all_cheapest_by_gem[key][0]:
            all_cheapest_by_gem[key] = (price_val, variant, gem_name, item_url)
        if price_val > display_max:
            continue
        if key not in cheapest_by_gem or price_val < cheapest_by_gem[key][0]:
            cheapest_by_gem[key] = (price_val, variant, gem_name, item_url)

    found = sorted(cheapest_by_gem.values(), key=lambda x: x[0])
    elapsed = int(time.monotonic() - start_time)
    api_status = "فعال" if MARKET_API_KEY else "غیرفعال"
    suspicious_count = scan_statuses["timeout"] + scan_statuses["challenge"] + scan_statuses["error"]
    complete_scan = checked_count == len(targets)
    confirmed_empty = complete_scan and suspicious_count == 0

    print(
        "Scan summary: "
        f"checked={checked_count}/{len(targets)} elapsed={elapsed}s "
        f"gems={scan_statuses['gems']} genuinely_empty={scan_statuses['genuinely_empty']} "
        f"timeout={scan_statuses['timeout']} challenge={scan_statuses['challenge']} "
        f"error={scan_statuses['error']} found_under_{display_max:g}={len(found)}"
    )

    alert_hits = [
        (name, values)
        for name, values in all_cheapest_by_gem.items()
        if name in ALERT_STATE["alerts"] and values[0] <= ALERT_STATE["alerts"][name]
    ]
    if ALERT_CHAT_ID and alert_hits:
        alert_lines = ["🔴 هشدار قیمت:"]
        for name, (price, variant, gem, link) in alert_hits:
            target_price = ALERT_STATE["alerts"][name]
            safe_gem = html.escape(gem)
            safe_link = html.escape(link, quote=True)
            alert_lines.append(
                f"🔴 <a href='{safe_link}'>{safe_gem}</a> — "
                f"${price:.2f} (هدف: ${target_price:g})"
            )
        send_telegram(
            "\n".join(alert_lines),
            chat_ids=[ALERT_CHAT_ID],
            disable_notification=False,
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
                f"ℹ️ جمی پیدا شد، اما هیچ آیتم زیر ${display_max:g} وجود ندارد "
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
        timings["aggregation_reporting"] = time.monotonic() - stage_start
        log_run_timings(start_time, timings)
        return

    lines = [
        f"💎 زیر ${display_max:g} ({len(found)} | {checked_count}/{len(targets)}):"
    ]
    for price, variant, gem, link in found:
        p_str = f"${price:.2f}".rstrip("0").rstrip(".") if price < 999999.0 else "نامشخص"
        badge = "⭐ " if any(p in gem.lower() for p in PRIORITY_GEMS) else ""
        alert_badge = "🔴 " if price <= ALERT_STATE["alerts"].get(gem.casefold(), 0) else ""
        lines.append(
            f"{alert_badge}{badge}<a href='{html.escape(link, quote=True)}'>"
            f"{html.escape(gem)}</a> [{html.escape(variant)}] — {p_str}"
        )

    send_telegram("\n".join(lines))
    timings["aggregation_reporting"] = time.monotonic() - stage_start
    log_run_timings(start_time, timings)


if __name__ == "__main__":
    scan_market()
