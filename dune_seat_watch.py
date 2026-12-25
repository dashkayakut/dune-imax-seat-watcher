#!/usr/bin/env python3
"""
Cinema City Dune: Part Three IMAX seat watcher.

Watches future IMAX events at Praha Flora and checks for TWO ADJACENT
available seats in rows 9-12, seat numbers 6-16, for starts before 21:00.

This is a best-effort browser watcher: Cinema City's seat-map markup can change.
It never purchases tickets or selects seats for checkout.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.parse import urlparse

import requests
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout

SITE_ID = "10101"
CINEMA_ID = "1052"  # Praha Flora, OC FLORA
BASE = f"https://www.cinemacity.cz/cz/data-api-service/v1/quickbook/{SITE_ID}"
FILM_URL = "https://www.cinemacity.cz/films/duna-cast-treti/8105s2r"
BOOKING_BASE = "https://tickets.cinemacity.cz/order/"
TZ = ZoneInfo("Europe/Prague")

ROWS = set(range(9, 13))
SEATS = set(range(6, 17))
BEFORE_HOUR = 21
POLL_SECONDS = int(os.getenv("POLL_SECONDS", "600"))
HORIZON_DAYS = int(os.getenv("HORIZON_DAYS", "60"))
STATE_FILE = Path(os.getenv("STATE_FILE", "dune_watch_state.json"))
HEADLESS = os.getenv("HEADLESS", "1") != "0"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
}

def api(path: str):
    url = f"{BASE}{path}"
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    payload = r.json()
    return payload.get("body", payload)

def get_events():
    end = (date.today() + timedelta(days=HORIZON_DAYS)).isoformat()
    dates = api(f"/dates/in-cinema/{CINEMA_ID}/until/{end}?attr=&lang=cs_CZ").get("dates", [])
    results = []
    for day in dates:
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
            dt = datetime.fromisoformat(raw_dt)
            if dt.date() < datetime.now(TZ).date() or dt.hour >= BEFORE_HOUR:
                continue
            event_id = str(event.get("presentationCode") or event.get("id"))
            results.append({
                "id": event_id,
                "datetime": dt.isoformat(),
                "auditorium": event.get("auditorium", "IMAX"),
                "booking": BOOKING_BASE + event_id,
                "film": film.get("name", "Duna: část třetí"),
            })
        time.sleep(0.2)
    return sorted(results, key=lambda x: x["datetime"])

def _int_from_attrs(attrs):
    """Extract row/seat numbers from attributes without guessing from position."""
    text = " ".join(str(v) for v in attrs.values() if v is not None)
    patterns = [
        (r"(?:row|r)[\s_:#-]*(\d+)", "row"),
        (r"(?:seat|place|number|chair|s)[\s_:#-]*(\d+)", "seat"),
    ]
    found = {}
    for pattern, key in patterns:
        m = re.search(pattern, text, re.I)
        if m:
            found[key] = int(m.group(1))
    # Some seat-map elements expose separate data-row / data-seat attributes.
    for key in ("row", "seat"):
        for attr_name, value in attrs.items():
            if key in attr_name.lower() and str(value).isdigit():
                found[key] = int(value)
                break
    return found

def inspect_seat_map(page, event):
    """
    Return matching pairs, and diagnostic samples.
    Seat elements are discovered from common seat-map attributes/classes.
    Availability is inferred from common class/ARIA labels; unknown markup is
    reported as inconclusive rather than treated as available.
    """
    page.goto(event["booking"], wait_until="domcontentloaded", timeout=60000)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except PlaywrightTimeout:
        pass
    page.wait_for_timeout(2500)

    seats = page.evaluate("""() => {
      const nodes = [...document.querySelectorAll(
        '[class*="seat"], [id*="seat"], [data-seat], [aria-label*="seat" i], [title*="seat" i], [class*="place"]'
      )];
      return nodes.slice(0, 1200).map(el => {
        const a = {};
        for (const x of [...el.attributes]) a[x.name] = x.value;
        return {
          tag: el.tagName, attrs: a,
          text: (el.innerText || el.textContent || '').trim().slice(0, 80),
          cls: String(el.className || ''),
          aria: el.getAttribute('aria-label') || '',
          title: el.getAttribute('title') || ''
        };
      });
    }""")

    available = []
    diagnostic = []
    for item in seats:
        attrs = dict(item.get("attrs") or {})
        attrs["class"] = item.get("cls", "")
        attrs["aria-label"] = item.get("aria", "")
        attrs["title"] = item.get("title", "")
        attrs["text"] = item.get("text", "")
        parsed = _int_from_attrs(attrs)
        if not {"row", "seat"} <= parsed.keys():
            if len(diagnostic) < 12:
                diagnostic.append({k: attrs.get(k) for k in ("class", "aria-label", "title", "data-row", "data-seat", "id")})
            continue
        row, seat_no = parsed["row"], parsed["seat"]
        if row not in ROWS or seat_no not in SEATS:
            continue

        status = " ".join([
            item.get("cls", ""), item.get("aria", ""), item.get("title", ""), item.get("text", "")
        ]).lower()
        unavailable_words = ("occupied", "unavailable", "reserved", "sold", "blocked", "obsazen", "rezerv", "nedostup")
        available_words = ("available", "free", "voln", "available-seat")
        if any(w in status for w in unavailable_words):
            continue
        if not any(w in status for w in available_words):
            # Some sites encode availability via a status class or SVG fill.
            # Do not assume a seat is free if the state cannot be recognized.
            continue
        available.append((row, seat_no))

    available = sorted(set(available))
    pairs = []
    for row in sorted(ROWS):
        row_seats = {s for r, s in available if r == row}
        for s in sorted(row_seats):
            if s + 1 in row_seats:
                pairs.append((row, s, s + 1))
    return pairs, len(seats), diagnostic

def notify(message: str):
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if token and chat_id:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": message, "disable_web_page_preview": False},
            timeout=20,
        )
        r.raise_for_status()
        print("Telegram alert sent.")
    else:
        print("\n" + "=" * 70 + "\n" + message + "\n" + "=" * 70)
        # macOS notification, when available
        if sys.platform == "darwin":
            import subprocess
            subprocess.run(["osascript", "-e", f'display notification "Matching seats found" with title "Dune IMAX"'], check=False)

def load_state():
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {"alerted": []}

def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")

def main():
    print("Cinema City Dune IMAX seat watcher")
    print("Flora | rows 9-12 | seats 6-16 | two adjacent | before 21:00")
    print(f"Polling every {POLL_SECONDS // 60} minutes. Stop with Ctrl+C.")
    state = load_state()
    alerted = set(state.get("alerted", []))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=HEADLESS)
        context = browser.new_context(locale="cs-CZ", timezone_id="Europe/Prague")
        page = context.new_page()
        try:
            while True:
                try:
                    events = get_events()
                    print(f"\n{datetime.now(TZ):%Y-%m-%d %H:%M:%S}: {len(events)} matching future IMAX screenings")
                    for event in events:
                        key = f'{event["id"]}'
                        try:
                            pairs, node_count, diagnostic = inspect_seat_map(page, event)
                        except Exception as exc:
                            print(f'  {event["datetime"]}: seat-map check failed: {exc}')
                            continue
                        if not node_count:
                            print(f'  {event["datetime"]}: no seat-map elements detected; site markup may have changed')
                            continue
                        if not pairs:
                            print(f'  {event["datetime"]}: no confirmed matching pair (seat-map elements: {node_count})')
                            if diagnostic:
                                print("    seat-map diagnostics:", json.dumps(diagnostic[:3], ensure_ascii=False))
                            continue
                        pair_text = ", ".join(f"row {r}, seats {a}-{b}" for r, a, b in pairs)
                        message = (
                            "🎬 DUNE: PART THREE — IMAX FLORA\n"
                            f"Screening: {event['datetime']} (Prague time)\n"
                            f"Matching adjacent seats: {pair_text}\n"
                            f"Book now: {event['booking']}\n\n"
                            "Availability can change quickly; confirm the seats on Cinema City's page."
                        )
                        if key not in alerted:
                            notify(message)
                            alerted.add(key)
                            state["alerted"] = sorted(alerted)
                            save_state(state)
                        else:
                            print(f'  {event["datetime"]}: matching pair still present (already alerted)')
                except Exception as exc:
                    print(f"Cycle error: {exc}", file=sys.stderr)
                time.sleep(POLL_SECONDS)
        finally:
            context.close()
            browser.close()

if __name__ == "__main__":
    main()
