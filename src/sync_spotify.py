"""Sync followed artists (or a playlist) from Spotify into data/artists.json."""

import base64
import json
import os
import re
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
ARTISTS_PATH = DATA_DIR / "artists.json"
DOCS_ARTISTS_PATH = ROOT / "docs" / "data" / "artists.json"


def get_spotify_access_token() -> str:
    client_id = os.getenv("SPOTIFY_CLIENT_ID", "").strip()
    client_secret = os.getenv("SPOTIFY_CLIENT_SECRET", "").strip()
    refresh_token = os.getenv("SPOTIFY_REFRESH_TOKEN", "").strip()

    if not (client_id and client_secret):
        raise RuntimeError("Missing SPOTIFY_CLIENT_ID or SPOTIFY_CLIENT_SECRET")

    auth = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    headers = {"Authorization": f"Basic {auth}"}

    if refresh_token:
        resp = requests.post(
            "https://accounts.spotify.com/api/token",
            headers=headers,
            data={"grant_type": "refresh_token", "refresh_token": refresh_token},
            timeout=20,
        )
    else:
        resp = requests.post(
            "https://accounts.spotify.com/api/token",
            headers=headers,
            data={"grant_type": "client_credentials"},
            timeout=20,
        )
    resp.raise_for_status()
    return resp.json()["access_token"]


def fetch_followed_artists(token: str) -> list[dict]:
    artists = []
    url = "https://api.spotify.com/v1/me/following?type=artist&limit=50"
    headers = {"Authorization": f"Bearer {token}"}
    while url:
        resp = requests.get(url, headers=headers, timeout=20)
        resp.raise_for_status()
        payload = resp.json()["artists"]
        artists.extend(payload.get("items", []))
        url = payload.get("next")
    return artists


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "artist"


def sync() -> None:
    if not os.getenv("SPOTIFY_REFRESH_TOKEN", "").strip():
        print("[Spotify] No SPOTIFY_REFRESH_TOKEN set; skipping followed-artists sync.")
        return

    artists = json.loads(ARTISTS_PATH.read_text(encoding="utf-8"))
    by_spotify_id = {a["spotify_id"]: a for a in artists if a.get("spotify_id")}
    by_name = {a["name_en"].lower(): a for a in artists}

    token = get_spotify_access_token()
    followed = fetch_followed_artists(token)
    added = 0
    for item in followed:
        sid = item["id"]
        name = item["name"]
        if sid in by_spotify_id:
            continue
        if name.lower() in by_name:
            by_name[name.lower()]["spotify_id"] = sid
            continue
        artists.append(
            {
                "id": slugify(name),
                "name_en": name,
                "name_he": "",
                "aliases": [name],
                "spotify_id": sid,
                "ig_handle": "",
                "alert_mode": "instant",
                "needs_mapping": True,
                "notes": "Auto-imported from Spotify; add ig_handle & name_he",
            }
        )
        added += 1

    payload = json.dumps(artists, indent=2, ensure_ascii=False) + "\n"
    for path in (ARTISTS_PATH, DOCS_ARTISTS_PATH):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload, encoding="utf-8", newline="\n")
    print(f"[Spotify] Sync complete. Added {added} new artists.")


if __name__ == "__main__":
    sync()
