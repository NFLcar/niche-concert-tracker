"""Gemini-powered concert & flyer extractor (text + vision)."""

import json
import os
import re
from typing import Optional
import requests

try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None
    types = None


SYSTEM_PROMPT = """You extract live concert/show announcements in Israel for a specific artist.
Return ONLY valid JSON with these exact keys:
{
  "is_israel_concert": boolean,
  "title": string,
  "date": "YYYY-MM-DD" or "",
  "time": "HH:MM" or "",
  "city": string,
  "venue": string,
  "ticket_url": string,
  "confidence": float (0.0 to 1.0)
}
Rules:
- Set is_israel_concert=true ONLY if this announces an upcoming or current live performance, kumzits, festival set, or concert in Israel.
- Reject wedding gigs (private events), studio teasers, music video releases, or shows outside Israel.
- Read any Hebrew or English text inside flyer images carefully for date, city, and venue.
"""


def _parse_json_block(raw: str) -> Optional[dict]:
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        return None


def extract_concert_from_content(
    artist_name: str,
    text: str,
    source_url: str,
    image_url: Optional[str] = None,
    today_iso: str = "",
) -> Optional[dict]:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or genai is None:
        return None

    client = genai.Client(api_key=api_key)
    prompt = (
        f"Today's date: {today_iso}\n"
        f"Target artist: {artist_name}\n"
        f"Source URL: {source_url}\n"
        f"Post/Listing text:\n{text[:3000]}"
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

    try:
        resp = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                temperature=0.1,
            ),
        )
        parsed = _parse_json_block(resp.text or "")
        if not parsed or not parsed.get("is_israel_concert"):
            return None
        if float(parsed.get("confidence", 0)) < 0.65:
            return None
        return parsed
    except Exception as exc:
        print(f"[Gemini ERROR] {exc}")
        return None
