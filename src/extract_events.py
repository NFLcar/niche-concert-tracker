"""Gemini-powered concert & flyer extractor (text + vision)."""

import json
import os
import re
import time
from typing import Optional
import requests

try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None
    types = None

DEFAULT_MODEL = "gemini-3.5-flash-lite"
FALLBACK_MODELS = ("gemini-3.1-flash-lite", "gemini-3.6-flash")

SYSTEM_PROMPT = """You extract live concert/show announcements in Israel for a specific artist.
Return ONLY valid JSON with these exact keys:
{
  "is_israel_concert": boolean,
  "title": string,
  "date": "YYYY-MM-DD" or "",
  "time": "HH:MM" or "",
  "city": string,
  "venue": string,
  "country": string ("Israel" for Israeli events; otherwise the country name),
  "ticket_url": string,
  "confidence": float (0.0 to 1.0)
}
Rules:
- Set is_israel_concert=true ONLY if this announces an upcoming or current live performance, kumzits, festival set, or concert in Israel by the target artist (or featuring the target artist).
- Reject wedding gigs (private events), studio teasers, music video releases, or shows outside Israel.
- Reject events whose date is before Today's date.
- Reject pages that are only a generic category, venue page, or an event for a different artist.
- Read any Hebrew or English text inside flyer images carefully for date, city, and venue.
- Set "country" to Israel for Israeli events; for events elsewhere use the country named in the source. Leave it empty only when the location is genuinely unknown.
- Prefer structured event data and page text when present; the search snippet alone may be incomplete.
- For "ticket_url", copy an exact URL that appears in the source text or Source URL. Never invent, transliterate, or guess a URL or Hebrew slug. If no usable link is present, return an empty string.
- Use the target artist's English name for "title" only if no official show title is available.
"""


class ExtractError(RuntimeError):
    """Raised when Gemini is configured but the extraction request fails."""


def extractor_enabled() -> bool:
    """Return True when Gemini is configured and the SDK is importable."""
    return bool(os.getenv("GEMINI_API_KEY", "").strip()) and genai is not None and types is not None


def _is_transient_error(exc: Exception) -> bool:
    message = str(exc).lower()
    return any(
        token in message
        for token in ("503", "429", "unavailable", "resource_exhausted", "quota", "high demand")
    )


def _parse_json_block(raw: str) -> Optional[dict]:
    text = (raw or "").strip()
    if not text:
        return None

    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL | re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()

    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            parsed, _ = decoder.raw_decode(text[match.start():])
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _clean_text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _normalize_parsed(parsed: dict) -> Optional[dict]:
    if not parsed.get("is_israel_concert"):
        return None
    try:
        confidence = float(parsed.get("confidence", 0) or 0)
    except (TypeError, ValueError):
        confidence = 0.0
    if confidence < 0.65:
        return None

    date = _clean_text(parsed.get("date"))
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        date = ""
    time = _clean_text(parsed.get("time"))
    time_match = re.fullmatch(r"(\d{1,2}):(\d{2})", time)
    time = f"{int(time_match.group(1)):02d}:{time_match.group(2)}" if time_match else ""

    return {
        "is_israel_concert": True,
        "title": _clean_text(parsed.get("title")),
        "date": date,
        "time": time,
        "city": _clean_text(parsed.get("city")),
        "venue": _clean_text(parsed.get("venue")),
        "country": _clean_text(parsed.get("country")),
        "ticket_url": _clean_text(parsed.get("ticket_url")),
        "confidence": confidence,
    }


def extract_concert_from_content(
    artist_name: str,
    text: str,
    source_url: str,
    image_url: Optional[str] = None,
    today_iso: str = "",
) -> Optional[dict]:
    if not extractor_enabled():
        return None

    client = genai.Client(api_key=os.getenv("GEMINI_API_KEY", "").strip())
    prompt = (
        f"Today's date: {today_iso}\n"
        f"Target artist: {artist_name}\n"
        f"Source URL: {source_url}\n"
        f"Post/Listing text:\n{text[:6000]}"
    )

    contents = [prompt]
    if image_url:
        try:
            img_resp = requests.get(image_url, timeout=15)
            if img_resp.ok and img_resp.headers.get("content-type", "").startswith("image/"):
                mime = img_resp.headers["content-type"].split(";")[0]
                contents.append(types.Part.from_bytes(data=img_resp.content, mime_type=mime))
        except requests.RequestException:
            pass

    configured = os.getenv("GEMINI_MODEL", "").strip() or DEFAULT_MODEL
    models = [configured] + [m for m in FALLBACK_MODELS if m != configured]
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_PROMPT,
        temperature=0.1,
        response_mime_type="application/json",
    )
    last_error: Optional[Exception] = None
    for index, model in enumerate(models):
        try:
            resp = client.models.generate_content(
                model=model, contents=contents, config=config
            )
        except Exception as exc:
            last_error = exc
            if _is_transient_error(exc) and index + 1 < len(models):
                time.sleep(1)
                continue
            raise ExtractError(str(exc)) from exc
        parsed = _parse_json_block(resp.text or "")
        if not parsed:
            return None
        return _normalize_parsed(parsed)
    raise ExtractError(str(last_error) if last_error else "No extraction model available")
