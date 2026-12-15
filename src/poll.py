"""Daily multi-source poller: Spotify releases, public IG posts+flyers, Israeli ticketing."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import time
import requests

from extract_events import extract_concert_from_content
from notify_whatsapp import (
    format_concert_alert,
    format_release_alert,
    send_whatsapp_message,
)
from sync_spotify import get_spotify_access_token

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DOCS_DATA_DIR = ROOT / "docs" / "data"
ICS_PATH = ROOT / "docs" / "feed.ics"

TICKETING_SITES = (
    "site:tickchak.co.il OR site:eventer.co.il OR site:eventbuzz.co.il "
    "OR site:go-show.co.il OR site:makore.co.il"
)


def load_json(path: Path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def stable_id(*parts: str) -> str:
    raw = "|".join(p.strip().lower() for p in parts if p)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def poll_spotify_releases(artists: list[dict], releases: list[dict]) -> list[dict]:
    if not (os.getenv("SPOTIFY_CLIENT_ID") and os.getenv("SPOTIFY_CLIENT_SECRET")):
        print("[Spotify] Credentials not set; skipping release check.")
        return []

    token = get_spotify_access_token()
    headers = {"Authorization": f"Bearer {token}"}
    seen_ids = {r["id"] for r in releases}
    new_releases = []

    for artist in artists:
        sid = artist.get("spotify_id", "").strip()
        if not sid:
            continue
        url = f"https://api.spotify.com/v1/artists/{sid}/albums?include_groups=single,album&market=IL&limit=5"
        resp = requests.get(url, headers=headers, timeout=20)
        if not resp.ok:
            continue
        for album in resp.json().get("items", []):
            rid = f"sp-{album['id']}"
            if rid in seen_ids:
                continue
            item = {
                "id": rid,
                "artist_id": artist["id"],
                "artist_name": artist["name_en"],
                "title": album["name"],
                "release_type": album.get("album_type", "single"),
                "release_date": album.get("release_date", ""),
                "url": album.get("external_urls", {}).get("spotify", ""),
                "discovered_at": datetime.now(timezone.utc).isoformat(),
                "notified": False,
            }
            releases.append(item)
            new_releases.append(item)
            seen_ids.add(rid)
    return new_releases


def poll_instagram(artists: list[dict], state: dict, today_iso: str) -> list[dict]:
    try:
        import instaloader
    except ImportError:
        print("[IG] instaloader not installed; skipping.")
        return []

    loader = instaloader.Instaloader(
        download_pictures=False,
        download_videos=False,
        download_video_thumbnails=False,
        save_metadata=False,
        quiet=True,
    )
    seen = set(state.get("seen_ig_shortcodes", []))
    found_events = []

    for artist in artists:
        handle = artist.get("ig_handle", "").lstrip("@").strip()
        if not handle:
            continue
        try:
            profile = instaloader.Profile.from_username(loader.context, handle)
            for idx, post in enumerate(profile.get_posts()):
                if idx >= 5:
                    break
                if post.shortcode in seen:
                    continue
                seen.add(post.shortcode)
                post_url = f"https://www.instagram.com/p/{post.shortcode}/"
                extracted = extract_concert_from_content(
                    artist_name=artist["name_en"],
                    text=post.caption or "",
                    source_url=post_url,
                    image_url=post.url,
                    today_iso=today_iso,
                )
                if extracted:
                    found_events.append((artist, extracted, "instagram", post_url))
            time.sleep(2)
        except Exception as exc:
            print(f"[IG WARN] @{handle}: {exc}")
            time.sleep(3)

    state["seen_ig_shortcodes"] = list(seen)[-1000:]
    return found_events


def search_web(query: str) -> list[dict]:
    brave_key = os.getenv("BRAVE_API_KEY", "").strip()
    serper_key = os.getenv("SERPER_API_KEY", "").strip()

    if serper_key:
        resp = requests.post(
            "https://google.serper.dev/search",
            headers={"X-API-KEY": serper_key, "Content-Type": "application/json"},
            json={"q": query, "gl": "il", "num": 5},
            timeout=20,
        )
        if resp.ok:
            return [
                {
                    "title": r.get("title", ""),
                    "snippet": r.get("snippet", ""),
                    "url": r.get("link", ""),
                }
                for r in resp.json().get("organic", [])
            ]

    if brave_key:
        resp = requests.get(
            "https://api.search.brave.com/res/v1/web/search",
            headers={"X-Subscription-Token": brave_key, "Accept": "application/json"},
            params={"q": query, "country": "il", "count": 5},
            timeout=20,
        )
        if resp.ok:
            return [
                {
                    "title": r.get("title", ""),
                    "snippet": r.get("description", ""),
                    "url": r.get("url", ""),
                }
                for r in resp.json().get("web", {}).get("results", [])
            ]

    return []


def poll_ticketing(artists: list[dict], state: dict, today_iso: str) -> list[dict]:
    if not (os.getenv("SERPER_API_KEY") or os.getenv("BRAVE_API_KEY")):
        print("[Search] No SERPER_API_KEY or BRAVE_API_KEY set; skipping ticketing net.")
        return []

    seen_urls = set(state.get("seen_urls", []))
    found_events = []

    for artist in artists:
        names = [f'"{artist["name_en"]}"']
        if artist.get("name_he"):
            names.append(f'"{artist["name_he"]}"')
        query = f"({' OR '.join(names)}) ({TICKETING_SITES})"
        for hit in search_web(query):
            url = hit.get("url", "")
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            text = f"{hit.get('title', '')}\n{hit.get('snippet', '')}"
            extracted = extract_concert_from_content(
                artist_name=artist["name_en"],
                text=text,
                source_url=url,
                today_iso=today_iso,
            )
            if extracted:
                found_events.append((artist, extracted, "ticketing", url))
        time.sleep(0.5)

    state["seen_urls"] = list(seen_urls)[-2000:]
    return found_events


def build_ics(events: list[dict]) -> None:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Niche Concert Tracker//IL//EN",
        "X-WR-CALNAME:Niche Concerts (Israel)",
    ]
    for ev in events:
        date_str = (ev.get("date") or "").replace("-", "")
        if len(date_str) != 8 or not date_str.isdigit():
            continue
        loc = ", ".join(p for p in [ev.get("venue"), ev.get("city")] if p)
        link = ev.get("ticket_url") or ev.get("source_url") or ""
        lines.extend([
            "BEGIN:VEVENT",
            f"UID:{ev['id']}@niche-concert-tracker",
            f"DTSTART;VALUE=DATE:{date_str}",
            f"SUMMARY:{ev['artist_name']}: {ev['title']}",
            f"LOCATION:{loc}",
            f"DESCRIPTION:{link}",
            "END:VEVENT",
        ])
    lines.append("END:VCALENDAR")
    ICS_PATH.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")


def run_poll(digest_only: bool = False) -> None:
    today_iso = datetime.now(timezone.utc).date().isoformat()
    artists = load_json(DATA_DIR / "artists.json", [])
    events = load_json(DATA_DIR / "events.json", [])
    releases = load_json(DATA_DIR / "releases.json", [])
    state = load_json(DATA_DIR / "state.json", {"seen_ig_shortcodes": [], "seen_urls": []})

    if digest_only:
        upcoming = [e for e in events if e.get("date", "") >= today_iso]
        if not upcoming:
            print("[Digest] No upcoming concerts.")
            return
        lines = ["🗓️ *Weekly Concert Digest (Israel)*"]
        for e in sorted(upcoming, key=lambda x: x["date"])[:15]:
            lines.append(
                f"• {e['date']} — *{e['artist_name']}* ({e.get('city', 'Israel')}) {e.get('ticket_url') or e.get('source_url', '')}"
            )
        send_whatsapp_message("\n".join(lines))
        return

    new_releases = poll_spotify_releases(artists, releases)
    raw_concerts = poll_instagram(artists, state, today_iso) + poll_ticketing(
        artists, state, today_iso
    )

    existing_keys = {
        stable_id(e["artist_id"], e.get("date", ""), e.get("city", "")) for e in events
    }
    artists_by_id = {a["id"]: a for a in artists}

    new_events = []
    for artist, ext, src_type, src_url in raw_concerts:
        dedupe_key = stable_id(artist["id"], ext.get("date", ""), ext.get("city", ""))
        if dedupe_key in existing_keys:
            continue
        existing_keys.add(dedupe_key)
        ev = {
            "id": dedupe_key,
            "artist_id": artist["id"],
            "artist_name": artist["name_en"],
            "title": ext.get("title") or f"{artist['name_en']} Live",
            "date": ext.get("date", ""),
            "time": ext.get("time", ""),
            "city": ext.get("city", "Israel"),
            "venue": ext.get("venue", ""),
            "ticket_url": ext.get("ticket_url") or src_url,
            "source_type": src_type,
            "source_url": src_url,
            "confidence": ext.get("confidence", 0.8),
            "discovered_at": datetime.now(timezone.utc).isoformat(),
            "notified": False,
        }
        events.append(ev)
        new_events.append(ev)

    for ev in new_events:
        mode = artists_by_id.get(ev["artist_id"], {}).get("alert_mode", "instant")
        if mode == "instant":
            send_whatsapp_message(format_concert_alert(ev))
            ev["notified"] = True

    for rel in new_releases:
        mode = artists_by_id.get(rel["artist_id"], {}).get("alert_mode", "instant")
        if mode == "instant":
            send_whatsapp_message(format_release_alert(rel))
            rel["notified"] = True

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
