"""Helpers for filtering ticketing search results and reading event metadata from HTML."""

from __future__ import annotations

from html.parser import HTMLParser
import json
import re
from urllib.parse import urlparse

TICKETING_DOMAINS = (
    "tickchak.co.il",
    "eventer.co.il",
    "eventbuzz.co.il",
    "go-show.co.il",
    "makore.co.il",
    "vibez.io",
)

INSTAGRAM_DOMAINS = ("instagram.com",)

_ISO_DATETIME_RE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})[T ]\d{2}:\d{2}")

_RELEVANT_META = (
    ("og:title", "OG title"),
    ("og:description", "OG description"),
    ("description", "Description"),
    ("twitter:title", "Twitter title"),
    ("twitter:description", "Twitter description"),
)


def _is_domain_url(url: str, domains: tuple[str, ...]) -> bool:
    if not url:
        return False
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def is_ticketing_url(url: str) -> bool:
    """Return True only for http(s) URLs on one of the tracked ticketing sites."""
    return _is_domain_url(url, TICKETING_DOMAINS)


def is_instagram_url(url: str) -> bool:
    """Return True only for http(s) Instagram URLs (posts, reels, profiles)."""
    return _is_domain_url(url, INSTAGRAM_DOMAINS)


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def page_iso_dates(html: str, limit: int = 5) -> list[str]:
    """Return distinct YYYY-MM-DD dates from ISO datetimes anywhere in the page."""
    dates: list[str] = []
    for match in _ISO_DATETIME_RE.finditer(html or ""):
        day = match.group(0)[:10]
        if day not in dates:
            dates.append(day)
    return dates[:limit]


class _PageHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.meta: dict[str, str] = {}
        self.json_ld: list[str] = []
        self.text_parts: list[str] = []
        self._in_title = False
        self._in_script = False
        self._script_is_ld = False
        self._script_parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            attr = {key.lower(): (value or "") for key, value in attrs}
            key = (attr.get("property") or attr.get("name") or "").lower()
            content = _normalize(attr.get("content", ""))
            if key and content and key not in self.meta:
                self.meta[key] = content
        elif tag == "script":
            attr = {key.lower(): (value or "") for key, value in attrs}
            self._in_script = True
            self._script_is_ld = (
                attr.get("type", "").lower().split(";")[0].strip() == "application/ld+json"
            )
            self._script_parts = []
        elif tag in ("style", "noscript", "svg", "template"):
            self._skip_depth += 1

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "title":
            self._in_title = False
        elif tag == "script":
            if self._script_is_ld and self._script_parts:
                self.json_ld.append("".join(self._script_parts))
            self._in_script = False
            self._script_is_ld = False
            self._script_parts = []
        elif tag in ("style", "noscript", "svg", "template"):
            self._skip_depth = max(0, self._skip_depth - 1)

    def handle_data(self, data):
        if self._in_script:
            if self._script_is_ld:
                self._script_parts.append(data)
            return
        if self._in_title:
            self.title_parts.append(data)
            return
        if self._skip_depth == 0:
            text = data.strip()
            if text:
                self.text_parts.append(text)


def _walk_json(value):
    if isinstance(value, dict):
        yield value
        for key in ("@graph", "itemListElement", "mainEntity", "subEvent", "subEvents"):
            if key in value:
                yield from _walk_json(value[key])
    elif isinstance(value, list):
        for item in value:
            yield from _walk_json(item)


def _is_event_node(node: dict) -> bool:
    raw_type = node.get("@type", "")
    types = raw_type if isinstance(raw_type, list) else [raw_type]
    for item in types:
        name = str(item).strip().lower()
        if name.endswith("event") or name == "festival":
            return True
    return False


def _names(value) -> list[str]:
    if isinstance(value, str):
        return [_normalize(value)] if _normalize(value) else []
    if isinstance(value, dict):
        name = _normalize(str(value.get("name", "")))
        return [name] if name else []
    if isinstance(value, list):
        result: list[str] = []
        for item in value:
            result.extend(_names(item))
        return result
    return []


def _location_text(value) -> str:
    parts: list[str] = []

    def visit(item):
        if isinstance(item, str):
            text = _normalize(item)
            if text:
                parts.append(text)
        elif isinstance(item, dict):
            for key in ("name", "streetAddress", "addressLocality", "addressRegion"):
                if key in item:
                    visit(item[key])
            if "address" in item:
                visit(item["address"])
        elif isinstance(item, list):
            for child in item:
                visit(child)

    visit(value)
    # Keep order while removing duplicates.
    return ", ".join(dict.fromkeys(parts))


def _offer_urls(value) -> list[str]:
    urls: list[str] = []

    def visit(item):
        if isinstance(item, dict):
            url = str(item.get("url", "")).strip()
            if url:
                urls.append(url)
            if "offers" in item:
                visit(item["offers"])
        elif isinstance(item, list):
            for child in item:
                visit(child)

    visit(value)
    return list(dict.fromkeys(urls))


def _format_event_node(node: dict) -> list[str]:
    lines: list[str] = []
    name = _normalize(str(node.get("name", "")))
    if name:
        lines.append(f"  name: {name}")
    start = _normalize(str(node.get("startDate", "")))
    if start:
        lines.append(f"  startDate: {start}")
    location = _location_text(node.get("location"))
    if location:
        lines.append(f"  location: {location}")
    performers = _names(node.get("performer"))
    if performers:
        lines.append(f"  performer: {', '.join(performers)}")
    for url in _offer_urls(node.get("offers"))[:2]:
        lines.append(f"  ticketUrl: {url}")
    description = _normalize(str(node.get("description", "")))
    if description:
        lines.append(f"  description: {description[:500]}")
    return lines


def _find_json_ld_events(blocks: list[str]) -> list[list[str]]:
    events: list[list[str]] = []
    seen: set[str] = set()
    for block in blocks:
        try:
            payload = json.loads(block)
        except (json.JSONDecodeError, TypeError):
            continue
        for node in _walk_json(payload):
            if not _is_event_node(node):
                continue
            lines = _format_event_node(node)
            if not lines:
                continue
            key = "\n".join(lines)
            if key not in seen:
                seen.add(key)
                events.append(lines)
    return events


def extract_page_hints(html: str, url: str = "", max_text: int = 2500) -> str:
    """Build a compact, Gemini-friendly description of a ticketing page."""
    parser = _PageHTMLParser()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:
        pass

    lines: list[str] = []
    if url:
        lines.append(f"Page URL: {url}")

    title = _normalize(" ".join(parser.title_parts))
    if title:
        lines.append(f"Page title: {title}")

    for key, label in _RELEVANT_META:
        value = parser.meta.get(key, "")
        if value and value != title:
            lines.append(f"{label}: {value}")

    dates = page_iso_dates(html)
    if dates:
        lines.append(f"Dates on page: {', '.join(dates)}")

    events = _find_json_ld_events(parser.json_ld)
    for event_lines in events[:3]:
        lines.append("Structured event data:")
        lines.extend(event_lines)

    # JSON-LD already carries the facts we need; otherwise fall back to visible text.
    if not events:
        text = _normalize(" ".join(parser.text_parts))
        if text:
            lines.append("Page text:")
            lines.append(text[:max_text])

    return "\n".join(lines)
