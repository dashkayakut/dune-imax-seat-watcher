# Cinema City — Dune IMAX seat watcher

Monitors **Cinema City Praha Flora / IMAX** for *Dune: Part Three* and looks for:
- two adjacent seats in the same row
- rows 9, 10, 11 or 12
- seat numbers 6–16 (so a valid pair is e.g. 8–9 or 15–16)
- screening start before 21:00, Prague local time

It checks every 10 minutes by default. It does **not** buy tickets or reserve seats.

## Important limitation

Cinema City's public showtime API is documented in the script. The seat map itself is a dynamic web app and its exact HTML/availability labels can change. This script uses Playwright and common seat-map labels, but its first run must be validated against the live booking page. If it reports that no seat-map elements or no recognizable available seats were found, the site has changed its markup and the seat parser needs a small adjustment. It deliberately does not treat unknown seats as free.

## Install

Requires Python 3.10+.

```bash
python -m venv .venv
# macOS / Linux:
source .venv/bin/activate
# Windows PowerShell:
# .venv\Scripts\Activate.ps1

pip install -r requirements.txt
playwright install chromium
```

## Run

```bash
python dune_seat_watch.py
```

Default polling interval is 10 minutes. To use a different interval:

```bash
POLL_SECONDS=300 python dune_seat_watch.py
```

On Windows PowerShell:

```powershell
$env:POLL_SECONDS="300"
python .\dune_seat_watch.py
```

Keep the terminal open while monitoring. The script stores event IDs already alerted about in `dune_watch_state.json`.

## Telegram alerts (optional)

1. Create a Telegram bot with **@BotFather** and copy its token.
2. Send the bot a message, then obtain your chat ID (for example via `https://api.telegram.org/bot<TOKEN>/getUpdates`).
3. Set environment variables before starting the script:

macOS / Linux:
```bash
export TELEGRAM_BOT_TOKEN="your-bot-token"
export TELEGRAM_CHAT_ID="your-chat-id"
python dune_seat_watch.py
```

Windows PowerShell:
```powershell
$env:TELEGRAM_BOT_TOKEN="your-bot-token"
$env:TELEGRAM_CHAT_ID="your-chat-id"
python .\dune_seat_watch.py
```

Without Telegram settings, it prints alerts in the terminal and uses macOS desktop notifications where available.

## Notes

- Cinema City may rate-limit automated requests; the default interval is intentionally conservative.
- A match is an alert, not a held reservation. Open the booking link immediately and verify the seats before payment.
- If the seat parser does not recognize the current seat map, run with `HEADLESS=0` to see the browser:

macOS / Linux:
```bash
HEADLESS=0 python dune_seat_watch.py
```

Windows PowerShell:
```powershell
$env:HEADLESS="0"
python .\dune_seat_watch.py
```
