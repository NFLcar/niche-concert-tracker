"""Daily multi-source poller: Spotify releases, public IG posts+flyers, Israeli ticketing."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests

from extract_events import ExtractError, extract_concert_from_content, extractor_enabled
from notify_push import (
    format_concert_alert,
    format_release_alert,
    is_push_configured,
    send_push_notification,
)
from page_metadata import extract_page_hints, is_instagram_url, is_ticketing_url
from sync_spotify import get_spotify_access_token

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DOCS_DATA_DIR = ROOT / "docs" / "data"
ICS_PATH = ROOT / "docs" / "feed.ics"

TICKETING_SITES = (
    "site:tickchak.co.il OR site:eventer.co.il OR site:eventbuzz.co.il "
    "OR site:go-show.co.il OR site:makore.co.il OR site:vibez.io"
)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
URL_SHORTENERS = (
    "t.co", "bit.ly", "tinyurl.com", "goo.gl", "ow.ly", "lnk.to",
    "vt.tiktok.com", "vm.tiktok.com",
)
GLOBAL_LOCATION_MARKERS = (
    "usa", "united states", "new york", "brooklyn", "los angeles", "miami",
    "boston", "chicago", "toronto", "london", "paris", "berlin", "europe",
    "uk", "canada", "australia",
)

DEFAULT_NEW_RELEASE_DAYS = 14
DEFAULT_DIGEST_RELEASE_DAYS = 30
DEFAULT_RELEASE_CATALOGUE_DAYS = 90
MAX_PAGES_PER_ARTIST = 4
MAX_DIGEST_EVENTS = 15
MAX_DIGEST_RELEASES = 10


def env_int(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, "").strip())
    except ValueError:
        return default
    return value if value >= 0 else default


def israel_today() -> str:
    """Current date in Israel (falls back to UTC if tzdata is unavailable)."""
    try:
        tz = ZoneInfo("Asia/Jerusalem")
    except ZoneInfoNotFoundError:
        tz = timezone.utc
    return datetime.now(tz).date().isoformat()


def load_json(path: Path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def prune_orphaned_data(
    artists: list[dict],
    events: list[dict],
    releases: list[dict],
) -> tuple[list[dict], list[dict], int, int]:
    """Drop shows and releases whose artist is no longer on the roster."""
    artist_ids = {a.get("id") for a in artists if a.get("id")}
    events_kept = [e for e in events if e.get("artist_id") in artist_ids]
    releases_kept = [r for r in releases if r.get("artist_id") in artist_ids]
    removed_events = len(events) - len(events_kept)
    removed_releases = len(releases) - len(releases_kept)
    return events_kept, releases_kept, removed_events, removed_releases


def stable_id(*parts: str) -> str:
    raw = "|".join(p.strip().lower() for p in parts if p)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _parse_iso_date(value: str) -> Optional[date]:
    text = (value or "").strip()
    if len(text) < 10:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def is_recent_release(release_date: str, today_iso: str, max_age_days: Optional[int] = None) -> bool:
    """True when a release date is within the alert window (future dates count as new)."""
    if max_age_days is None:
        max_age_days = env_int("NEW_RELEASE_ALERT_DAYS", DEFAULT_NEW_RELEASE_DAYS)
    released = _parse_iso_date(release_date)
    today = _parse_iso_date(today_iso)
    if not released or not today:
        return False
    return (today - released).days <= max_age_days


def release_catalogue_days() -> int:
    """How far back Spotify releases are kept for the dashboard shelf."""
    return env_int("RELEASE_CATALOGUE_DAYS", DEFAULT_RELEASE_CATALOGUE_DAYS)


def event_country(country: str = "", city: str = "", venue: str = "") -> str:
    """Classify an event as Israel or Global; explicit country values win."""
    value = str(country or "").strip()
    if value:
        return value
    text = f"{city or ''} {venue or ''}".lower()
    for marker in GLOBAL_LOCATION_MARKERS:
        if " " in marker:
            if marker in text:
                return "Global"
        elif re.search(r"\b" + re.escape(marker) + r"\b", text):
            return "Global"
    return "Israel"


def poll_spotify_releases(artists: list[dict], releases: list[dict], today_iso: str) -> list[dict]:
    if not (os.getenv("SPOTIFY_CLIENT_ID") and os.getenv("SPOTIFY_CLIENT_SECRET")):
        print("[Spotify] Credentials not set; skipping release check.")
        return []

    try:
        token = get_spotify_access_token()
    except Exception as exc:
        print(f"[Spotify ERROR] Could not get access token: {exc}")
        return []

    headers = {"Authorization": f"Bearer {token}"}
    seen_ids = {r["id"] for r in releases}
    new_releases = []
    catalogue_days = release_catalogue_days()

    for artist in artists:
        sid = artist.get("spotify_id", "").strip()
        if not sid:
            continue
        url = (
            f"https://api.spotify.com/v1/artists/{sid}/albums"
            "?include_groups=single,album&market=IL&limit=10"
        )
        try:
            resp = requests.get(url, headers=headers, timeout=20)
        except requests.RequestException as exc:
            print(f"[Spotify WARN] {artist.get('name_en', sid)}: {exc}")
            continue
        if not resp.ok:
            print(f"[Spotify WARN] {artist.get('name_en', sid)}: HTTP {resp.status_code}")
            continue
        for album in resp.json().get("items", []):
            rid = f"sp-{album['id']}"
            if rid in seen_ids:
                continue
            release_date = album.get("release_date", "") or ""
            # Keep the shelf recent: old catalogue items are not stored or alerted.
            if not is_recent_release(release_date, today_iso, catalogue_days):
                continue
            recent = is_recent_release(release_date, today_iso)
            item = {
                "id": rid,
                "artist_id": artist["id"],
                "artist_name": artist["name_en"],
                "title": album["name"],
                "release_type": album.get("album_type", "single"),
                "release_date": release_date,
                "url": album.get("external_urls", {}).get("spotify", ""),
                "image_url": (album.get("images") or [{}])[0].get("url", "") if album.get("images") else "",
                "discovered_at": datetime.now(timezone.utc).isoformat(),
                # Back-catalogue albums are stored for the dashboard without sending old alerts.
                "notified": not recent,
            }
            releases.append(item)
            seen_ids.add(rid)
            if recent:
                new_releases.append(item)
    return new_releases


def spotify_album_id_from_url(url: str) -> str:
    """Extract the Spotify album id from an open.spotify.com/album/<id> URL."""
    match = re.search(r"open\.spotify\.com/album/([A-Za-z0-9]+)", url or "")
    return match.group(1) if match else ""


def backfill_release_images(releases: list[dict]) -> None:
    """Fill in image_url for existing Spotify releases that lack one."""
    if not (os.getenv("SPOTIFY_CLIENT_ID") and os.getenv("SPOTIFY_CLIENT_SECRET")):
        return
    try:
        token = get_spotify_access_token()
    except Exception:
        return
    headers = {"Authorization": f"Bearer {token}"}
    for rel in releases:
        if rel.get("image_url"):
            continue
        album_id = spotify_album_id_from_url(rel.get("url", ""))
        if not album_id:
            continue
        try:
            resp = requests.get(
                f"https://api.spotify.com/v1/albums/{album_id}",
                headers=headers,
                timeout=20,
            )
        except requests.RequestException:
            continue
        if not resp.ok:
            continue
        images = resp.json().get("images") or []
        if images and images[0].get("url"):
            rel["image_url"] = images[0]["url"]


def poll_instagram(artists: list[dict], state: dict, today_iso: str) -> list[tuple]:
    """Search public Instagram posts through Serper/Brave (no Instagram login needed)."""
    if not (os.getenv("SERPER_API_KEY") or os.getenv("BRAVE_API_KEY")):
        print("[IG] No SERPER_API_KEY or BRAVE_API_KEY set; skipping Instagram search.")
        return []
    if not extractor_enabled():
        print("[IG] GEMINI_API_KEY not set; skipping Instagram extraction.")
        return []

    seen_urls = {u for u in state.get("seen_instagram_urls", []) if is_instagram_url(u)}
    found_events = []

    for artist in artists:
        handle = artist.get("ig_handle", "").lstrip("@").strip()
        target = handle or artist.get("name_en", "")
        if not target:
            continue
        query = (
            f'site:instagram.com "{target}" '
            "(הופעה OR כרטיסים OR concert OR tickets OR live)"
        )
        for hit in search_web(query):
            url = (hit.get("url") or "").strip()
            if not url or url in seen_urls or not is_instagram_url(url):
                continue
            text = "\n".join(
                [
                    f"Search result title: {hit.get('title', '')}",
                    f"Search result snippet: {hit.get('snippet', '')}",
                ]
            )
            image_url = (hit.get("image") or "").strip()
            try:
                extracted = extract_concert_from_content(
                    artist_name=artist["name_en"],
                    text=text,
                    source_url=url,
                    image_url=image_url,
                    today_iso=today_iso,
                )
            except ExtractError as exc:
                # Leave unseen so a transient Gemini failure is retried next run.
                print(f"[IG WARN] extraction failed for {url}: {exc}")
                continue
            seen_urls.add(url)
            if not extracted or (extracted.get("date") and extracted["date"] < today_iso):
                continue
            reason = event_quality_issue(extracted, artist["name_en"], "instagram", url, today_iso)
            if reason:
                print(f"[IG SKIP] {url}: {reason}")
                continue
            found_events.append((artist, extracted, "instagram", url))
        time.sleep(0.5)

    state["seen_instagram_urls"] = sorted(seen_urls)[-2000:]
    return found_events


def search_web(query: str) -> list[dict]:
    brave_key = os.getenv("BRAVE_API_KEY", "").strip()
    serper_key = os.getenv("SERPER_API_KEY", "").strip()

    if serper_key:
        try:
            resp = requests.post(
                "https://google.serper.dev/search",
                headers={"X-API-KEY": serper_key, "Content-Type": "application/json"},
                json={"q": query, "gl": "il", "num": 10},
                timeout=20,
            )
        except requests.RequestException as exc:
            print(f"[Search WARN] Serper request failed: {exc}")
            return []
        if resp.ok:
            return [
                {
                    "title": r.get("title", ""),
                    "snippet": r.get("snippet", ""),
                    "url": r.get("link", ""),
                    "image": r.get("image", "") or "",
                }
                for r in resp.json().get("organic", [])
            ]
        print(f"[Search WARN] Serper HTTP {resp.status_code}")

    if brave_key:
        try:
            resp = requests.get(
                "https://api.search.brave.com/res/v1/web/search",
                headers={"X-Subscription-Token": brave_key, "Accept": "application/json"},
                params={"q": query, "country": "il", "count": 10},
                timeout=20,
            )
        except requests.RequestException as exc:
            print(f"[Search WARN] Brave request failed: {exc}")
            return []
        if resp.ok:
            return [
                {
                    "title": r.get("title", ""),
                    "snippet": r.get("description", ""),
                    "url": r.get("url", ""),
                    "image": r.get("thumbnail", "") or "",
                }
                for r in resp.json().get("web", {}).get("results", [])
            ]
        print(f"[Search WARN] Brave HTTP {resp.status_code}")

    return []


def usable_ticket_url(candidate: str, fallback: str = "") -> str:
    """Return a ticket link that loads, or fall back to the discovered source URL."""
    url = (candidate or "").strip()
    fallback = (fallback or "").strip()
    if not url or url == fallback:
        return fallback or url
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return fallback
        host = (parsed.hostname or "").lower().rstrip(".")
        if any(host == name or host.endswith("." + name) for name in URL_SHORTENERS):
            return fallback
        resp = requests.get(
            url,
            headers={"User-Agent": USER_AGENT},
            timeout=12,
            stream=True,
            allow_redirects=True,
        )
        status = resp.status_code
        resp.close()
        if status in (404, 410):
            return fallback
    except requests.RequestException:
        return fallback
    return url


def event_quality_issue(ext: dict, artist_name: str, source_type: str, source_url: str, today_iso: str) -> str:
    """Return a rejection reason for vague/off-topic extractions, or '' when usable."""
    date = str(ext.get("date") or "").strip()
    if source_type == "instagram" and not is_instagram_url(source_url):
        return "instagram source mismatch"
    # Undated posts are almost always old announcements; wait for a real date.
    if not date:
        return "missing event date"
    released = _parse_iso_date(date)
    today = _parse_iso_date(today_iso)
    if released and today and (released - today).days > 365:
        return "date too far in the future"
    return ""


PAGE_DATES_RE = re.compile(r"Dates on page: ([^\n]+)")


def align_event_year(extracted: dict, hints: str) -> dict:
    """Trust explicit page dates when the extractor guessed a different year."""
    date = str((extracted or {}).get("date") or "").strip()
    if len(date) != 10:
        return extracted
    match = PAGE_DATES_RE.search(hints or "")
    if not match:
        return extracted
    for candidate in (part.strip() for part in match.group(1).split(",")):
        if len(candidate) >= 10 and candidate[5:10] == date[5:10] and candidate[:4] != date[:4]:
            corrected = dict(extracted)
            corrected["date"] = candidate[:10]
            return corrected
    return extracted


def fetch_page_hints(url: str) -> str:
    """Fetch a ticketing page and return compact metadata/visible text for Gemini."""
    try:
        resp = requests.get(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept-Language": "he-IL,he;q=0.9,en;q=0.8",
                "Accept": "text/html,application/xhtml+xml",
            },
            timeout=15,
        )
    except requests.RequestException as exc:
        print(f"[Page WARN] {url}: {exc}")
        return ""
    if not resp.ok:
        print(f"[Page WARN] {url}: HTTP {resp.status_code}")
        return ""
    content_type = resp.headers.get("content-type", "").lower()
    if content_type and "html" not in content_type and "text" not in content_type:
        return ""
    if not resp.encoding or resp.encoding.lower() in ("iso-8859-1", "ascii"):
        resp.encoding = resp.apparent_encoding or "utf-8"
    html = resp.text[:400_000]
    return extract_page_hints(html, url=url)


def poll_ticketing(artists: list[dict], state: dict, today_iso: str) -> list[tuple]:
    if not (os.getenv("SERPER_API_KEY") or os.getenv("BRAVE_API_KEY")):
        print("[Search] No SERPER_API_KEY or BRAVE_API_KEY set; skipping ticketing net.")
        return []
    if not extractor_enabled():
        print("[Search] GEMINI_API_KEY not set; skipping ticketing extraction.")
        return []

    # Drop non-ticketing URLs (e.g. Google redirects) that older versions stored in state.
    seen_urls = {u for u in state.get("seen_urls", []) if is_ticketing_url(u)}
    found_events = []

    for artist in artists:
        raw_names = [
            artist.get("name_en", ""),
            artist.get("name_he", ""),
            *(artist.get("aliases") or []),
        ]
        names: list[str] = []
        for name in raw_names:
            cleaned = (name or "").strip()
            if cleaned and cleaned not in names:
                names.append(cleaned)
        if not names:
            continue
        query_names = " OR ".join(f'"{name}"' for name in names[:3])
        query = f"({query_names}) ({TICKETING_SITES})"

        pages_fetched = 0
        for hit in search_web(query):
            url = (hit.get("url") or "").strip()
            if not url or url in seen_urls or not is_ticketing_url(url):
                continue

            hints = ""
            if pages_fetched < MAX_PAGES_PER_ARTIST:
                hints = fetch_page_hints(url)
                pages_fetched += 1
                if hints:
                    time.sleep(0.2)

            text_parts = [
                f"Search result title: {hit.get('title', '')}",
                f"Search result snippet: {hit.get('snippet', '')}",
            ]
            if hints:
                text_parts.append(hints)

            try:
                extracted = extract_concert_from_content(
                    artist_name=artist["name_en"],
                    text="\n".join(text_parts),
                    source_url=url,
                    today_iso=today_iso,
                )
            except ExtractError as exc:
                # Leave the URL unseen so it can be retried on the next run.
                print(f"[Search WARN] extraction failed for {url}: {exc}")
                continue

            seen_urls.add(url)
            if not extracted:
                continue
            extracted = align_event_year(extracted, hints)
            if extracted.get("date") and extracted["date"] < today_iso:
                continue
            reason = event_quality_issue(extracted, artist["name_en"], "ticketing", url, today_iso)
            if reason:
                print(f"[Search SKIP] {url}: {reason}")
                continue
            found_events.append((artist, extracted, "ticketing", url))
        time.sleep(0.5)

    state["seen_urls"] = sorted(seen_urls)[-2000:]
    return found_events


def _ics_escape(value) -> str:
    text = "" if value is None else str(value)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return text.replace("\n", "\\n")


def fold_ics_line(line: str, limit: int = 75) -> list[str]:
    """Fold an iCalendar content line to at most `limit` UTF-8 octets per line."""
    if len(line.encode("utf-8")) <= limit:
        return [line]
    result: list[str] = []
    current = ""
    for ch in line:
        if current and len((current + ch).encode("utf-8")) > limit:
            result.append(current)
            current = " " + ch
        else:
            current += ch
    if current:
        result.append(current)
    return result


def _ics_timestamp(value: str, fallback: str) -> str:
    raw = (value or "").strip()
    if raw:
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        except ValueError:
            pass
    return fallback


def build_ics(events: list[dict], path: Optional[Path] = None) -> None:
    target = Path(path) if path else ICS_PATH
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Niche Concert Tracker//IL//EN",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:Niche Concerts (Israel)",
        "X-WR-TIMEZONE:Asia/Jerusalem",
    ]
    for ev in sorted(events, key=lambda e: (e.get("date") or "9999-99-99", e.get("artist_name") or "")):
        date_str = (ev.get("date") or "").replace("-", "")
        if len(date_str) != 8 or not date_str.isdigit():
            continue
        loc = ", ".join(p for p in [ev.get("venue"), ev.get("city")] if p)
        link = (ev.get("ticket_url") or ev.get("source_url") or "").strip()
        summary = f"{ev.get('artist_name', '')}: {ev.get('title', '')}"
        desc_parts = []
        if ev.get("time"):
            desc_parts.append(f"Time: {ev['time']}")
        if link:
            desc_parts.append(link)
        event_lines = [
            "BEGIN:VEVENT",
            f"UID:{ev.get('id', '')}@niche-concert-tracker",
            f"DTSTAMP:{_ics_timestamp(ev.get('discovered_at', ''), now)}",
            f"DTSTART;VALUE=DATE:{date_str}",
            f"SUMMARY:{_ics_escape(summary)}",
            f"LOCATION:{_ics_escape(loc)}",
        ]
        if link and "\n" not in link and "\r" not in link:
            event_lines.append(f"URL:{link}")
        event_lines.append(f"DESCRIPTION:{_ics_escape(' — '.join(desc_parts))}")
        event_lines.append("END:VEVENT")
        lines.extend(event_lines)
    lines.append("END:VCALENDAR")

    folded: list[str] = []
    for line in lines:
        folded.extend(fold_ics_line(line))
    target.parent.mkdir(parents=True, exist_ok=True)
    # newline="" prevents Windows from turning CRLF into CRCRLF.
    with target.open("w", encoding="utf-8", newline="") as handle:
        handle.write("\r\n".join(folded) + "\r\n")


def _alert_mode(artists_by_id: dict, artist_id: str) -> str:
    return (artists_by_id.get(artist_id) or {}).get("alert_mode", "instant")


def deliver_instant_notifications(
    events: list[dict],
    releases: list[dict],
    artists_by_id: dict,
    today_iso: str,
) -> None:
    """Send push alerts for unnotified instant-mode items; keep failures retryable."""
    configured = is_push_configured()
    window_days = env_int("NEW_RELEASE_ALERT_DAYS", DEFAULT_NEW_RELEASE_DAYS)

    for ev in events:
        if ev.get("notified"):
            continue
        if event_country(ev.get("country", ""), ev.get("city", ""), ev.get("venue", "")) != "Israel":
            ev["notified"] = True  # global events surface on the dashboard only
            continue
        mode = _alert_mode(artists_by_id, ev.get("artist_id", ""))
        if mode == "muted":
            continue
        ev_date = ev.get("date") or ""
        if ev_date and ev_date < today_iso:
            ev["notified"] = True  # expired; never alert on an old show
            continue
        if mode != "instant":
            continue
        sent = send_push_notification(format_concert_alert(ev))
        if sent or not configured:
            ev["notified"] = True

    for rel in releases:
        if rel.get("notified"):
            continue
        mode = _alert_mode(artists_by_id, rel.get("artist_id", ""))
        if mode == "muted" or mode != "instant":
            continue
        if not is_recent_release(rel.get("release_date", ""), today_iso, window_days):
            rel["notified"] = True  # back-catalogue release; show on dashboard only
            continue
        sent = send_push_notification(format_release_alert(rel))
        if sent or not configured:
            rel["notified"] = True


def build_digest_message(events: list[dict], releases: list[dict]) -> str:
    if not events and not releases:
        return ""
    lines = ["🗓️ Weekly Concert & Release Digest (Israel)"]
    if events:
        lines.extend(["", "Upcoming shows:"])
        for ev in events:
            line = (
                f"• {ev.get('date', '')} — {ev.get('artist_name', '')}: "
                f"{ev.get('title', '')}"
            )
            venue = ", ".join(p for p in [ev.get("venue"), ev.get("city")] if p)
            if venue:
                line += f"\n  📍 {venue}"
            link = ev.get("ticket_url") or ev.get("source_url")
            if link:
                line += f"\n  🎟️ {link}"
            lines.append(line)
    if releases:
        lines.extend(["", "New releases:"])
        for rel in releases:
            line = (
                f"• {rel.get('artist_name', '')} — {rel.get('title', '')} "
                f"({rel.get('release_type', '')}, {rel.get('release_date', '')})"
            )
            if rel.get("url"):
                line += f"\n  🔗 {rel['url']}"
            lines.append(line)
    return "\n".join(lines)


def run_digest() -> None:
    today_iso = israel_today()
    artists = load_json(DATA_DIR / "artists.json", [])
    events = load_json(DATA_DIR / "events.json", [])
    releases = load_json(DATA_DIR / "releases.json", [])
    events, releases, removed_events, removed_releases = prune_orphaned_data(artists, events, releases)
    if removed_events or removed_releases:
        print(f"[Poll] Pruned {removed_events} shows and {removed_releases} releases for removed artists.")
    artists_by_id = {a["id"]: a for a in artists}
    release_window = env_int("DIGEST_RELEASE_DAYS", DEFAULT_DIGEST_RELEASE_DAYS)

    upcoming = []
    for ev in events:
        if ev.get("notified"):
            continue
        if event_country(ev.get("country", ""), ev.get("city", ""), ev.get("venue", "")) != "Israel":
            ev["notified"] = True  # global events surface on the dashboard only
            continue
        if _alert_mode(artists_by_id, ev.get("artist_id", "")) != "digest":
            continue
        ev_date = ev.get("date") or ""
        if ev_date and ev_date < today_iso:
            ev["notified"] = True  # expired
            continue
        upcoming.append(ev)
    upcoming.sort(key=lambda x: x.get("date") or "9999-99-99")

    digest_releases = []
    for rel in releases:
        if rel.get("notified"):
            continue
        if _alert_mode(artists_by_id, rel.get("artist_id", "")) != "digest":
            continue
        if not is_recent_release(rel.get("release_date", ""), today_iso, release_window):
            rel["notified"] = True
            continue
        digest_releases.append(rel)
    digest_releases.sort(key=lambda x: x.get("release_date") or "", reverse=True)

    events_to_send = upcoming[:MAX_DIGEST_EVENTS]
    releases_to_send = digest_releases[:MAX_DIGEST_RELEASES]
    message = build_digest_message(events_to_send, releases_to_send)
    if not message:
        print("[Digest] No upcoming digest-mode concerts or releases.")
        return

    sent = send_push_notification(message)
    if not (sent or not is_push_configured()):
        print("[Digest] Push send failed; will retry next run.")
        return

    for ev in events_to_send:
        ev["notified"] = True
    for rel in releases_to_send:
        rel["notified"] = True
    for folder in (DATA_DIR, DOCS_DATA_DIR):
        save_json(folder / "events.json", events)
        save_json(folder / "releases.json", releases)
    build_ics(events)
    print(
        f"[Digest] Sent {len(events_to_send)} shows and "
        f"{len(releases_to_send)} releases."
    )


def run_poll(digest_only: bool = False) -> None:
    if digest_only:
        run_digest()
        return

    today_iso = israel_today()
    artists = load_json(DATA_DIR / "artists.json", [])
    events = load_json(DATA_DIR / "events.json", [])
    releases = load_json(DATA_DIR / "releases.json", [])
    events, releases, removed_events, removed_releases = prune_orphaned_data(artists, events, releases)
    if removed_events or removed_releases:
        print(f"[Poll] Pruned {removed_events} shows and {removed_releases} releases for removed artists.")
    backfill_release_images(releases)
    state = load_json(
        DATA_DIR / "state.json",
        {"seen_urls": [], "seen_instagram_urls": []},
    )
    state.pop("seen_ig_shortcodes", None)
    state["seen_urls"] = [u for u in state.get("seen_urls", []) if is_ticketing_url(u)]
    state["seen_instagram_urls"] = [
        u for u in state.get("seen_instagram_urls", []) if is_instagram_url(u)
    ]

    new_releases = poll_spotify_releases(artists, releases, today_iso)
    raw_concerts = poll_instagram(artists, state, today_iso) + poll_ticketing(
        artists, state, today_iso
    )

    existing_keys = {
        stable_id(e["artist_id"], e.get("date", ""), e.get("city", "")) for e in events
    }
    artists_by_id = {a["id"]: a for a in artists}

    new_events = []
    for artist, ext, src_type, src_url in raw_concerts:
        ext_date = (ext.get("date") or "").strip()
        if ext_date and ext_date < today_iso:
            continue
        city = (ext.get("city") or "Israel").strip()
        venue = (ext.get("venue") or "").strip()
        dedupe_key = stable_id(artist["id"], ext_date, city)
        if dedupe_key in existing_keys:
            continue
        existing_keys.add(dedupe_key)
        ev = {
            "id": dedupe_key,
            "artist_id": artist["id"],
            "artist_name": artist["name_en"],
            "title": (ext.get("title") or f"{artist['name_en']} Live").strip(),
            "date": ext_date,
            "time": (ext.get("time") or "").strip(),
            "city": city,
            "venue": venue,
            "country": event_country(ext.get("country", ""), city, venue),
            "ticket_url": usable_ticket_url(ext.get("ticket_url", ""), src_url),
            "source_type": src_type,
            "source_url": src_url,
            "confidence": ext.get("confidence", 0.8),
            "discovered_at": datetime.now(timezone.utc).isoformat(),
            "notified": False,
        }
        events.append(ev)
        new_events.append(ev)

    deliver_instant_notifications(events, releases, artists_by_id, today_iso)

    events.sort(key=lambda x: x.get("date") or "9999-99-99")
    releases.sort(key=lambda x: x.get("release_date") or "", reverse=True)

    for folder in (DATA_DIR, DOCS_DATA_DIR):
        save_json(folder / "artists.json", artists)
        save_json(folder / "events.json", events)
        save_json(folder / "releases.json", releases)
    save_json(DATA_DIR / "state.json", state)
    build_ics(events)
    print(f"[Poll DONE] +{len(new_events)} concerts, +{len(new_releases)} releases.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--digest", action="store_true")
    args = parser.parse_args()
    run_poll(digest_only=args.digest)
