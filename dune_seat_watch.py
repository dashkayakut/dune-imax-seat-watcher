#!/usr/bin/env python3
"""One-shot best-effort Cinema City Dune IMAX seat availability check."""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout

SITE_ID = "10101"
CINEMA_ID = "1052"  # Existing repo value; must be verified against live Cinema City data.
BASE = f"https://www.cinemacity.cz/cz/data-api-service/v1/quickbook/{SITE_ID}"
FILM_URL = "https://www.cinemacity.cz/films/duna-cast-treti/8105s2r"
BOOKING_BASE = "https://tickets.cinemacity.cz/order/"
TZ = ZoneInfo("Europe/Prague")
ROWS = set(range(9, 13))
SEATS = set(range(6, 17))  # Both seats in a pair must be within 6..16.
BEFORE_HOUR = 21
HORIZON_DAYS = int(os.getenv("HORIZON_DAYS", "60"))
STATE_FILE = Path(os.getenv("STATE_FILE", "dune_watch_state.json"))
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
}

def api(path: str):
    response = requests.get(f"{BASE}{path}", headers=HEADERS, timeout=30)
    response.raise_for_status()
    payload = response.json()
    return payload.get("body", payload)

def get_events():
    end = (date.today() + timedelta(days=HORIZON_DAYS)).isoformat()
    payload = api(f"/dates/in-cinema/{CINEMA_ID}/until/{end}?attr=&lang=cs_CZ")
    days = payload.get("dates", []) if isinstance(payload, dict) else []
    results = []
    for day in days:
        body = api(f"/film-events/in-cinema/{CINEMA_ID}/at-date/{day}?attr=&lang=cs_CZ")
        films = {str(f.get("id")): f for f in body.get("films", [])}
        for event in body.get("events", []):
            film = films.get(str(event.get("filmId")), {})
            if "duna" not in str(film.get("name", "")).lower():
                continue
            if "imax" not in str(event.get("auditorium", "")).lower():
                continue
            raw_dt = event.get("eventDateTime")
            if not raw_dt:
                continue
            dt = datetime.fromisoformat(raw_dt.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=TZ)
            dt = dt.astimezone(TZ)
            if dt <= datetime.now(TZ) or dt.hour >= BEFORE_HOUR:
                continue
            event_id = str(event.get("presentationCode") or event.get("id") or "")
            if not event_id:
                continue
            launch_link = (event.get("bookingRouterLaunchLink")
                           or event.get("bookingLink")
                           or event.get("bookingUrl"))
            results.append({
                "id": event_id,
                "datetime": dt.isoformat(),
                "auditorium": event.get("auditoriumTinyName") or event.get("auditorium") or "IMAX",
                "booking": launch_link or (BOOKING_BASE + event_id),
                "booking_link_source": "API" if launch_link else "fallback",
                "availability_ratio": event.get("availabilityRatio"),
                "api_fields": sorted(event.keys()),
                "film": film.get("name", "Duna: část třetí"),
            })
    return sorted(results, key=lambda x: x["datetime"])

def parse_numbers(attrs):
    joined = " ".join(str(v) for v in attrs.values() if v is not None)
    patterns = {
        "row": r"(?:row|rada|r)[\s_:#-]*(\d+)",
        "seat": r"(?:seat|place|number|chair|sedadlo|s)[\s_:#-]*(\d+)",
    }
    found = {}
    for key, pattern in patterns.items():
        match = re.search(pattern, joined, re.I)
        if match:
            found[key] = int(match.group(1))
    for key in ("row", "seat"):
        for name, value in attrs.items():
            if key in name.lower() and str(value).isdigit():
                found[key] = int(value)
                break
    return found

def inspect_seat_map(page, event):
    requests_seen = []
    def record_request(request):
        url = request.url
        if any(word in url.lower() for word in ("seat", "booking", "event", "map", "plan", "allocation", "api")):
            requests_seen.append({"method": request.method, "url": url[:500]})
    page.on("request", record_request)
    page.goto(event["booking"], wait_until="domcontentloaded", timeout=60000)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except PlaywrightTimeout:
        pass
    page.wait_for_timeout(10000)
    if os.getenv("DIAGNOSTIC", "0") == "1":
        Path("diagnostic").mkdir(exist_ok=True)
        page.screenshot(path="diagnostic/booking-page.png", full_page=True)
        Path("diagnostic/booking-page.html").write_text(page.content(), encoding="utf-8")
        details = page.evaluate("""() => ({
          url: location.href, title: document.title,
          body: (document.body?.innerText || '').slice(0, 2500),
          iframes: [...document.querySelectorAll('iframe')].map(x => ({src:x.src, title:x.title})),
          counts: {
            seatClass: document.querySelectorAll('[class*="seat" i]').length,
            seatId: document.querySelectorAll('[id*="seat" i]').length,
            svg: document.querySelectorAll('svg').length,
            canvas: document.querySelectorAll('canvas').length,
            buttons: document.querySelectorAll('button').length
          }
        })""")
        print("VISUAL_DIAGNOSTIC:", json.dumps({
          "page": details,
          "frames": [frame.url for frame in page.frames],
          "requests": requests_seen[:100]
        }, ensure_ascii=False))
    data = page.evaluate("""() => {
      const nodes = [...document.querySelectorAll(
        '[class*="seat"], [id*="seat"], [data-seat], [aria-label*="seat" i], [title*="seat" i], [class*="place"]'
      )];
      return nodes.slice(0, 1500).map(el => {
        const attrs = {};
        for (const a of [...el.attributes]) attrs[a.name] = a.value;
        return {attrs, text:(el.innerText || el.textContent || '').trim().slice(0,80),
          cls:String(el.className || ''), aria:el.getAttribute('aria-label') || '',
          title:el.getAttribute('title') || ''};
      });
    }""")
    available, samples = set(), []
    for item in data:
        attrs = dict(item.get("attrs") or {})
        attrs.update({"class": item.get("cls", ""), "aria-label": item.get("aria", ""),
                      "title": item.get("title", ""), "text": item.get("text", "")})
        parsed = parse_numbers(attrs)
        if not {"row", "seat"} <= parsed.keys():
            if len(samples) < 10:
                samples.append({k: attrs.get(k) for k in ("class", "aria-label", "title", "data-row", "data-seat", "id")})
            continue
        row, seat = parsed["row"], parsed["seat"]
        if row not in ROWS or seat not in SEATS:
            continue
        status = " ".join((item.get("cls", ""), item.get("aria", ""),
                           item.get("title", ""), item.get("text", ""))).lower()
        unavailable = ("occupied", "unavailable", "reserved", "sold", "blocked",
                       "obsazen", "rezerv", "nedostup")
        available_words = ("available", "free", "voln", "available-seat")
        if any(word in status for word in unavailable):
            continue
        if any(word in status for word in available_words):
            available.add((row, seat))
    pairs = []
    for row in sorted(ROWS):
        for seat in sorted(SEATS):
            if (row, seat) in available and (row, seat + 1) in available:
                pairs.append((row, seat, seat + 1))
    return pairs, len(data), samples

def send_telegram(message):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    response = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": message, "disable_web_page_preview": False},
        timeout=20,
    )
    response.raise_for_status()

def load_state():
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return set(state.get("currently_alerted", []))
    except (FileNotFoundError, json.JSONDecodeError, AttributeError):
        return set()

def save_state(keys):
    STATE_FILE.write_text(json.dumps({"currently_alerted": sorted(keys)}, indent=2), encoding="utf-8")

def main():
    print("Dune IMAX watcher — one check")
    print("Flora | rows 9–12 | adjacent seats 6–16 | starts before 21:00 Prague time")
    previous = load_state()
    currently_matching = set()
    any_inconclusive = False

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(locale="cs-CZ", timezone_id="Europe/Prague")
        page = context.new_page()
        try:
            events = get_events()
            print(f"Found {len(events)} matching future IMAX screenings.")
            if events:
                print("Example event diagnostics:", json.dumps({
                    "api_fields": events[0]["api_fields"],
                    "booking_link_source": events[0]["booking_link_source"],
                    "booking": events[0]["booking"],
                    "availability_ratio": events[0]["availability_ratio"],
                    "auditorium": events[0]["auditorium"],
                }, ensure_ascii=False))
            if os.getenv("DIAGNOSTIC", "0") == "1":
                events = events[:1]
                print("DIAGNOSTIC MODE: inspecting only the first screening; no Telegram alerts.")
            for event in events:
                try:
                    pairs, count, samples = inspect_seat_map(page, event)
                except Exception as exc:
                    any_inconclusive = True
                    print(f'{event["datetime"]}: seat-map check failed: {exc}')
                    continue
                print(f'{event["datetime"]}: booking source={event["booking_link_source"]}; URL={event["booking"]}; auditorium={event["auditorium"]}; availabilityRatio={event["availability_ratio"]}; examined {count} seat elements; {len(pairs)} matching pairs.')
                if count == 0:
                    any_inconclusive = True
                    print("  No seat elements detected; the site layout/API may have changed.")
                if count and not pairs and samples:
                    print("  Diagnostic samples:", json.dumps(samples[:3], ensure_ascii=False))
                if not pairs or os.getenv("DIAGNOSTIC", "0") == "1":
                    continue
                key = event["id"]
                currently_matching.add(key)
                pair_text = ", ".join(f"row {r}, seats {a}-{b}" for r, a, b in pairs)
                message = (
                    "🎬 DUNE: PART THREE — IMAX FLORA\n"
                    f'Screening: {event["datetime"]} (Prague time)\n'
                    f"Matching adjacent seats: {pair_text}\n"
                    f'Book now: {event["booking"]}\n\n'
                    "Availability can change quickly. Confirm the seats on Cinema City's page."
                )
                if key not in previous:
                    send_telegram(message)
                    print("Telegram alert sent.")
                else:
                    print("Matching pair remains available; no duplicate alert.")
        finally:
            context.close()
            browser.close()

    # Retain previous alert state if the scan was inconclusive; otherwise a temporary
    # page/API failure could cause repeated alerts on the next successful run.
    if not any_inconclusive and os.getenv("DIAGNOSTIC", "0") != "1":
        save_state(currently_matching)
    print("Check finished.")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        raise
