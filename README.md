# Dune: Part Three — IMAX seat watcher

Checks Cinema City Praha Flora for future IMAX screenings of Dune: Part Three and looks for two adjacent seats in rows 9–12, with both seat numbers between 6 and 16, for screenings starting before 21:00 Prague time.

## Important limitations — read before relying on alerts

- This is a best-effort watcher, not an official Cinema City integration.
- The API identifiers (`SITE_ID` and `CINEMA_ID`) and seat-map parser were inherited from the earlier draft and have **not yet been verified against a live screening**.
- Cinema City may change its API, booking links, or seat-map markup. A successful workflow run does not by itself prove the seat parser is correctly interpreting availability.
- Do not buy based only on the notification. Open the booking link and confirm the seats are still available.
- The workflow checks once per run. GitHub Actions schedule times are approximate and can be delayed.
- The first run may take several minutes because it installs Chromium.

## GitHub setup

1. Keep the repository public if you want to avoid consuming the standard GitHub Actions minutes allowance for a private repository. Public source code is visible to everyone. The Telegram bot token remains stored as an encrypted GitHub Actions secret and must never be committed to the repository.
2. In **Settings → Secrets and variables → Actions**, add:
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
3. In **Actions**, enable workflows if GitHub asks.
4. Run **Dune IMAX seat watcher → Run workflow** once manually.
5. Open that run and inspect the log output. The script prints the number of detected seat elements and diagnostic samples when it cannot identify seats. Do not rely on automated notifications until a real screening has been checked and the parser's interpretation has been independently confirmed.
6. **The uploaded workflow is manual-only on purpose.** Once the live seat-map parser is verified, add the 30-minute schedule (`schedule: - cron: "*/30 * * * *"`) under `on:`. This avoids starting unverified automated checks.

## Files

- `dune_seat_watch.py` — performs one check and exits.
- `.github/workflows/dune-seat-watch.yml` — manual and 30-minute scheduled workflow.
- `requirements.txt` — Python dependencies.

## Security

Never put the Telegram token in source code, README, screenshots, or chat messages. If a token is ever exposed, revoke it with BotFather and replace the GitHub secret.
