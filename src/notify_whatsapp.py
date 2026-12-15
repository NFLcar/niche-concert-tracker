"""Backwards-compatible shim for the old WhatsApp notifier.

New code should import from ``notify_push`` instead. The old function names are
kept as aliases so any external callers keep working after the ntfy migration.
"""

from notify_push import (  # noqa: F401
    format_concert_alert,
    format_release_alert,
    is_push_configured,
    send_push_notification,
)

is_whatsapp_configured = is_push_configured


def send_whatsapp_message(text: str) -> bool:
    return send_push_notification(text)
