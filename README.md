# Niche Concert & Release Tracker

Cloud-native tracker for niche artists in Israel—runs 100% on **GitHub Actions** + **GitHub Pages** (no local computer needed) with **ntfy.sh push notifications**.

## Features
- **Spotify Sync & New Releases:** Imports followed artists via Spotify API and checks daily for new singles/albums. Releases from the last 90 days are kept for the dashboard; only the last 14 days trigger push alerts. The window can be changed with `RELEASE_CATALOGUE_DAYS`.
- **Instagram Search + Flyer Vision OCR:** Searches public Instagram posts via Serper/Brave (`site:instagram.com`) and sends post text/images to **Gemini 3.5 Flash Lite** to extract date, city, venue, and ticket links.
- **Israeli Ticketing Net:** Searches `tickchak.co.il`, `eventer.co.il`, `eventbuzz.co.il`, `go-show.co.il`, `makore.co.il`, and `vibez.io` using English + Hebrew names + aliases. Fetches ticketing pages and reads their structured event data / page text before asking Gemini to extract the show. Non-ticketing redirect URLs (e.g. Google redirects) are ignored.
- **Safe Retries:** Results are only marked as "seen" after extraction succeeds, so a missing key or transient Gemini error is retried on the next run.
- **Scrollable Dashboard + `.ics` Feed:** Hosted free on GitHub Pages (`docs/index.html` + `docs/feed.ics`). Includes a Google Calendar link per show, safer HTML escaping, and a properly folded/escaped ICS feed.
- **Push Notifications:** Instant ntfy.sh pings for new shows/releases + a Thursday weekly digest, controlled per artist (`instant`, `digest`, `muted`). Digest runs respect the per-artist mode and mark items as notified after sending.

## Cloud Setup (Zero Server Needed)
1. **Create a private/public GitHub repo** and upload these files.
2. **Enable GitHub Pages:** Settings -> Pages -> Deploy from branch `main` -> `/docs` folder.
3. **Add Repository Secrets** (Settings -> Secrets and variables -> Actions):
   - `GEMINI_API_KEY` (required for concert extraction)
   - `SERPER_API_KEY` (recommended; used for Instagram post search and Israeli ticketing search; `BRAVE_API_KEY` also works for search)
   - `SPOTIFY_CLIENT_ID` & `SPOTIFY_CLIENT_SECRET` (for release checks; add `SPOTIFY_REFRESH_TOKEN` to auto-sync your followed artists).
   - `GH_SECRETS_PAT` (only for the manual **Spotify Refresh Token** workflow): a [fine-grained token](https://github.com/settings/personal-access-tokens/new) limited to this repository with **Secrets: Read and write**. It is used to save `SPOTIFY_REFRESH_TOKEN` directly from GitHub Actions.
   - To create the Spotify refresh token from your phone:
     1. Open `https://accounts.spotify.com/authorize?client_id=<SPOTIFY_CLIENT_ID>&response_type=code&redirect_uri=https%3A%2F%2Fnflcar.github.io%2Fcallback&scope=user-follow-read` in your browser, approve, and copy the `code` value from the `https://nflcar.github.io/callback?code=...` redirect URL.
     2. In GitHub, open **Actions → Spotify Refresh Token → Run workflow**, paste the code, and run it. The workflow exchanges the code and writes `SPOTIFY_REFRESH_TOKEN` into repository secrets; no token is printed. Run it promptly because the code is single-use and expires quickly.
     3. You can revoke `GH_SECRETS_PAT` after setup, or keep it with an expiry to repeat later. Locally, `python src/get_spotify_refresh.py` still works and writes the token to a git-ignored file.
   - `NTFY_TOPIC` (required for push notifications; use the ntfy.sh topic name or full `https://ntfy.sh/<topic>` URL. Pick a long random topic name because public ntfy.sh topics are readable by anyone who knows the name. If omitted, the poller logs dry-run output.)
   - Optional repo variable: `GEMINI_MODEL` (defaults to `gemini-3.5-flash-lite`)
4. **Map your artists:** On the dashboard, open **Artists** and use **Edit** on a row or **+ Add artist**. You can paste an Instagram handle/profile URL and a Spotify artist ID/link; the site validates them and commits both `data/artists.json` and `docs/data/artists.json` to `main` in one commit.
   - The first time you save from the site, create a [fine-grained GitHub token](https://github.com/settings/personal-access-tokens/new) limited to this repository with **Contents: Read and write**, paste it into the collapsible **GitHub token settings** in the editor, and the dashboard remembers it in that browser's local storage. Use **Forget saved token** on a shared computer.
   - To remove an artist, open **Edit** and use **Remove artist** → **Yes, delete**. It commits the removal to the artist JSON files and also removes that artist's shows and releases from the data files.
   - Spotify IDs must be 22-character artist IDs; Spotify links like `https://open.spotify.com/artist/...` are accepted and converted automatically.
   - `needs_mapping` is cleared automatically once an Instagram handle or Spotify ID is present.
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
- Extracted shows must have a real date; undated announcements are skipped until a date is known. URL shortener ticket links fall back to the discovered source link. Skipped extractions are logged rather than added to the dashboard.
- Shows carry a `country` value (Israel by default, or inferred as Global from city/venue text). They appear under the Home Israel/Global filter, but instant and digest push alerts are sent for Israel shows only.
- The dashboard has two views: **Home** (next show, Israel/Global region filter, search) and **Artists** (A–Z list with search and a Needs mapping filter). The light/dark toggle saves your choice in that browser; without a saved choice, the site follows your system theme.
- `data/state.json` stores extraction progress and is updated only by the poll workflow.
- The daily poll runs at 08:00 Israel time; the digest runs Thursday at 09:00 Israel time.
- To receive push notifications on your phone, install the ntfy app and subscribe to the same topic from `NTFY_TOPIC` (or use `https://ntfy.sh/<topic>` in a browser).
