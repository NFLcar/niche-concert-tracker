# Niche Concert & Release Tracker

Cloud-native tracker for niche artists in Israel—runs 100% on **GitHub Actions** + **GitHub Pages** (no local computer needed) with **WhatsApp Cloud API** alerts.

## Features
- **Spotify Sync & New Releases:** Imports followed artists via Spotify API and checks daily for new singles/albums.
- **Instagram + Flyer Vision OCR:** Checks public IG posts and sends flyer images to **Gemini 2.5 Flash** to extract date, city, venue, and ticket links.
- **Israeli Ticketing Net:** Searches `tickchak.co.il`, `eventer.co.il`, `eventbuzz.co.il`, `go-show.co.il`, and `makore.co.il` using English + Hebrew artist names.
- **Scrollable Dashboard + `.ics` Feed:** Hosted free on GitHub Pages (`docs/index.html` + `docs/feed.ics`).
- **WhatsApp Alerts:** Instant pings for new shows/releases + optional Thursday weekly digest, controlled per artist (`instant`, `digest`, `muted`).

## Cloud Setup (Zero Server Needed)
1. **Create a private/public GitHub repo** and upload these files.
2. **Enable GitHub Pages:** Settings -> Pages -> Deploy from branch `main` -> `/docs` folder.
3. **Add Repository Secrets** (Settings -> Secrets and variables -> Actions):
   - `GEMINI_API_KEY` (required for flyer OCR & concert extraction)
   - `SPOTIFY_CLIENT_ID` & `SPOTIFY_CLIENT_SECRET` (for release checks; add `SPOTIFY_REFRESH_TOKEN` to auto-sync your followed artists)
   - `SERPER_API_KEY` or `BRAVE_API_KEY` (for Israeli ticketing search)
   - `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_TO` (Meta WhatsApp Cloud API; if omitted, logs dry-run output in Actions)
4. **Map your artists:** Edit `data/artists.json` directly in GitHub's web editor to add `ig_handle` and `name_he`.
5. **Run it:** Go to **Actions -> Daily Concert & Release Poll -> Run workflow** to test immediately.
