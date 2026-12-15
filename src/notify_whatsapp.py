"""WhatsApp Cloud API notifier with dry-run fallback."""

import os
import requests


def is_whatsapp_configured() -> bool:
    return all(
        os.getenv(name, "").strip()
        for name in ("WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_TO")
    )


def send_whatsapp_message(text: str) -> bool:
    token = os.getenv("WHATSAPP_TOKEN", "").strip()
    phone_id = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
    to_number = os.getenv("WHATSAPP_TO", "").strip()

    if not (token and phone_id and to_number):
        print("[WhatsApp DRY-RUN] Would send:\n" + text)
        return False

    url = f"https://graph.facebook.com/v21.0/{phone_id}/messages"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": to_number,
        "type": "text",
        "text": {"preview_url": True, "body": text[:4096]},
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=20)
    if resp.status_code >= 400:
        print(f"[WhatsApp ERROR] {resp.status_code}: {resp.text}")
        return False
    print(f"[WhatsApp SENT] to {to_number}")
    return True


def format_concert_alert(event: dict) -> str:
    lines = [
        f"🎤 *New Show: {event['artist_name']}*",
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
        f"🎵 *New Release: {release['artist_name']}*\n"
        f"{release['title']} ({release['release_type']}, {release['release_date']})\n"
        f"🔗 {release['url']}"
    )
