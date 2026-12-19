"""Reviewable draft from the listing itself. Contacts are never copied."""

from __future__ import annotations

def safe_http_url(value: str) -> str:
    text = (value or "").strip()
    if not text or len(text) > 500:
        return ""
    lowered = text.lower()
    if not (lowered.startswith("https://") or lowered.startswith("http://")):
        return ""
    if any(char in text for char in " \t\r\n\"'<>"):
        return ""
    return text


def listing_url(job: dict) -> str:
    for key in ("source_url", "apply_link", "url"):
        cleaned = safe_http_url(str(job.get(key) or ""))
        if cleaned:
            return cleaned
    return ""


def _clean(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def build_draft(job: dict) -> tuple[str, str]:
    company = _clean(job.get("company"), 200)
    role = _clean(job.get("role"), 300)
    url = listing_url(job)
    if not company or not role or not url:
        return "", "absent"
    text = f"Review before sending.\n\n{role} at {company}\nListing: {url}"
    return text, "reviewable"
