"""One pilot digest. The body is listing text and source links."""

from __future__ import annotations

from ai.draft import safe_http_url

MAX_MESSAGE_LENGTH = 4096


def escape_html(text: str) -> str:
    return (
        str(text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def format_pilot_digest(listings: list[dict]) -> str:
    ranked = sorted(
        listings,
        key=lambda row: (int(row.get("score") or 0), int(row.get("id") or 0)),
        reverse=True,
    )[:5]
    lines = ["<b>DevSignal</b>"]
    if not ranked:
        lines.extend(["", "No listings in this run."])
    else:
        for row in ranked:
            lines.append("")
            lines.append(
                f"<b>{escape_html(row.get('company') or 'Unknown')}</b> "
                f"({int(row.get('score') or 0)}/100)"
            )
            if row.get("role"):
                lines.append(escape_html(row["role"]))
            if row.get("source"):
                lines.append(escape_html(row["source"]))
            url = safe_http_url(str(row.get("url") or ""))
            if url:
                lines.append(f'<a href="{escape_html(url)}">Listing</a>')
    text = "\n".join(lines)
    if len(text) <= MAX_MESSAGE_LENGTH:
        return text
    return text[: MAX_MESSAGE_LENGTH - 3] + "..."
