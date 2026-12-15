# Niche Concert & Release Tracker

Cloud-native tracker for niche artists in Israel—runs 100% on **GitHub Actions** + **GitHub Pages** (no local computer needed) with **WhatsApp Cloud API** alerts.

## Features
- **Spotify Sync & New Releases:** Imports followed artists via Spotify API and checks daily for new singles/albums. Back-catalogue releases are added to the dashboard without firing old alerts (only releases from the last 14 days trigger WhatsApp alerts).
- **Instagram + Flyer Vision OCR:** Checks public IG posts and sends flyer images to **Gemini 2.5 Flash** to extract date, city, venue, and ticket links.
- **Israeli Ticketing Net:** Searches `tickchak.co.il`, `eventer.co.il`, `eventbuzz.co.il`, `go-show.co.il`, and `makore.co.il` using English + Hebrew names + aliases. Fetches ticketing pages and reads their structured event data / page text before asking Gemini to extract the show. Non-ticketing redirect URLs (e.g. Google redirects) are ignored.
- **Safe Retries:** Results are only marked as "seen" after extraction succeeds, so a missing key or transient Gemini error is retried on the next run.
- **Scrollable Dashboard + `.ics` Feed:** Hosted free on GitHub Pages (`docs/index.html` + `docs/feed.ics`). Includes a Google Calendar link per show, safer HTML escaping, and a properly folded/escaped ICS feed.
- **WhatsApp Alerts:** Instant pings for new shows/releases + a Thursday weekly digest, controlled per artist (`instant`, `digest`, `muted`). Digest runs respect the per-artist mode and mark items as notified after sending.

## Cloud Setup (Zero Server Needed)
1. **Create a private/public GitHub repo** and upload these files.
2. **Enable GitHub Pages:** Settings -> Pages -> Deploy from branch `main` -> `/docs` folder.
3. **Add Repository Secrets** (Settings -> Secrets and variables -> Actions):
   - `GEMINI_API_KEY` (required for flyer OCR & concert extraction)
   - `SPOTIFY_CLIENT_ID` & `SPOTIFY_CLIENT_SECRET` (for release checks; add `SPOTIFY_REFRESH_TOKEN` to auto-sync your followed artists)
   - `SERPER_API_KEY` or `BRAVE_API_KEY` (for Israeli ticketing search)
   - `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_TO` (Meta WhatsApp Cloud API; if omitted, logs dry-run output in Actions)
   - Optional repo variable: `GEMINI_MODEL` (defaults to `gemini-2.5-flash`)
4. **Map your artists:** Edit `data/artists.json` directly in GitHub's web editor to add `ig_handle`, `name_he`, and aliases. Keep `docs/data/*.json` in sync with `data/*.json` (the poll workflow does this automatically when it runs).
5. **Run it:** Go to **Actions -> Daily Concert & Release Poll -> Run workflow** to test immediately. The workflow runs unit tests before polling.

## Local Development
```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m unittest discover -s tests -v
.\.venv\Scripts\python src\poll.py
```
With no API keys set, `poll.py` safely skips external checks and exits without modifying the "seen" state. Run `python src/poll.py --digest` to preview/test the weekly digest path.

## Notes
- `data/state.json` stores extraction progress and is updated only by the poll workflow.
- The daily poll runs at 08:00 Israel time; the digest runs Thursday at 09:00 Israel time.
