"""Shared listing fields for the pilot feeds.

Hash inputs stay in BaseScraper. Callers canonicalize the URL first, then
pass that string through the existing hash function.
"""

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit, urlunsplit

from config.keywords import VISA_POSITIVE_PHRASES


def canonicalize_url(url: str) -> str:
    """Lowercase the scheme and host, drop the query and fragment, strip one slash."""

    raw = (url or "").strip()
    if not raw:
        return ""
    parts = urlsplit(raw)
    if not parts.netloc:
        base = raw.split("#", 1)[0].split("?", 1)[0]
        if base.endswith("/"):
            base = base[:-1]
        return base
    path = parts.path or ""
    if path.endswith("/"):
        path = path[:-1]
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, "", ""))


def parse_posted_at(value) -> str | None:
    """Return a UTC timestamp from a provider field, or None when it is missing."""

    if value is None or value == "" or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            parsed = datetime.fromtimestamp(int(value), timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
        return parsed.strftime("%Y-%m-%dT%H:%M:%SZ")
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        return parse_posted_at(int(text))
    try:
        parsed = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError, OverflowError):
        parsed = None
    if parsed is None:
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def detect_visa(description: str) -> str:
    """Yes or No only for an explicit phrase. Otherwise Unknown."""

    text = (description or "").lower()
    for phrase in VISA_POSITIVE_PHRASES:
        if phrase in text:
            return "Yes"
    if "no visa" in text or "not able to sponsor" in text or "citizens only" in text:
        return "No"
    return "Unknown"
