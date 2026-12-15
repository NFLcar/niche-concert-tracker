"""ntfy.sh push notifier with dry-run fallback.

Set NTFY_TOPIC to the topic name (or full https://ntfy.sh/<topic> URL).
The topic acts like a password for public ntfy.sh, so keep it in GitHub Secrets
and never print it in logs.
"""

import os
import re
from urllib.parse import quote, urlparse

import requests

NTFY_BASE_URL = "https://ntfy.sh"
_TOPIC_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _normalize_topic(raw: str) -> str:
    value = (raw or "").strip()
    if not value:
        return ""
    if "://" in value:
        parsed = urlparse(value)
        path = parsed.path.strip("/")
        value = path.split("/")[-1] if path else ""
    return value if _TOPIC_RE.fullmatch(value) else ""


def is_push_configured() -> bool:
    """True when NTFY_TOPIC is set (an invalid value still counts as configured).

    This keeps poll.py from treating a typo in the secret as dry-run and marking
    items as notified; send_push_notification() reports the invalid value instead.
    """
    return bool(os.getenv("NTFY_TOPIC", "").strip())


def send_push_notification(text: str, title: str = "Niche Concert Tracker") -> bool:
    raw_topic = os.getenv("NTFY_TOPIC", "").strip()
    if not raw_topic:
        print("[Push DRY-RUN] Would send:\n" + text)
        return False

    topic = _normalize_topic(raw_topic)
    if not topic:
        print("[Push ERROR] NTFY_TOPIC is invalid; use a topic name or https://ntfy.sh/<topic> URL.")
        return False

    url = f"{NTFY_BASE_URL}/{quote(topic, safe='')}"
    headers = {
        "Title": title,
        "Priority": "default",
        "Content-Type": "text/plain; charset=utf-8",
    }
    try:
        resp = requests.post(url, data=text.encode("utf-8"), headers=headers, timeout=20)
    except requests.RequestException as exc:
        # Do not log str(exc): it can include the topic URL.
        print(f"[Push ERROR] Request failed ({type(exc).__name__})")
        return False
    if resp.status_code >= 400:
        print(f"[Push ERROR] HTTP {resp.status_code}")
        return False
    print("[Push SENT]")
    return True


def format_concert_alert(event: dict) -> str:
    lines = [
        f"🎤 New Show: {event['artist_name']}",
        f"📌 {event['title']}",
        f"📅 {event['date']}" + (f" at {event['time']}" if event.get("time") else ""),
        f"📍 {event.get('venue', 'TBA')}, {event.get('city', 'Israel')}",
    ]
    link = event.get("ticket_url") or event.get("source_url")
    if link:
        lines.append(f"🎟️ {link}")
    return "\n".join(lines)


def format_release_alert(release: dict) -> str:
    return (
        f"🎵 New Release: {release['artist_name']}\n"
        f"{release['title']} ({release['release_type']}, {release['release_date']})\n"
        f"🔗 {release['url']}"
    )
