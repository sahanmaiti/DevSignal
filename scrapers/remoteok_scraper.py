# scrapers/remoteok_scraper.py
#
# PURPOSE:
#   Fetches iOS/Swift job listings from RemoteOK's free public JSON API.
#   This is our simplest scraper — no auth, no pagination, clean JSON response.
#
# API ENDPOINT: https://remoteok.com/api
# DOCS: https://remoteok.com/api (see the page for rate limit guidance)
# RATE LIMIT: Be respectful — max 1 request per 30 seconds in production.
#             During development/testing it's fine to call it occasionally.

import sys
import os
import re

# Add the project root to Python's module search path.
# This lets us do `from config.keywords import ...` from anywhere.
# Without this line, Python wouldn't know where "config" is.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scrapers.base_scraper import BaseScraper
from scrapers.listing import canonicalize_url, detect_visa, parse_posted_at
from scrapers.outcome import SourceFetch
from scrapers.roster import spec_for
from config.keywords import (
    IOS_ROLE_KEYWORDS,
    IOS_TECH_KEYWORDS,
    EXCLUDE_KEYWORDS,
)


class RemoteOKScraper(BaseScraper):
    """
    Scraper for RemoteOK.com — a popular remote-only job board.

    The API returns a JSON array where:
    - Index 0 is metadata about the API (we skip it)
    - Index 1+ are job listings

    Each job has these useful fields:
    - position: job title
    - company:  company name
    - tags:     list of tech tags like ["swift", "ios", "mobile"]
    - url:      link to the job post
    - date:     ISO 8601 date string
    - salary_min / salary_max: optional salary range
    - description: HTML job description
    - logo:     URL to company logo
    """

    SOURCE_NAME = "RemoteOK"

    def fetch_jobs(self) -> list[dict]:
        """Legacy list entry. Pilot code calls collect() and keeps the status."""

        result = self.collect()
        if result.status == "unavailable":
            print(f"[{self.SOURCE_NAME}] unavailable ({result.error_code})")
            return []
        if result.status in ("ok", "empty"):
            return result.jobs
        raise RuntimeError(result.error_code or result.status)

    def collect(self, *, live: bool | None = None) -> SourceFetch:
        """Return one bounded RemoteOK result. Live stays off unless the roster says otherwise."""

        spec = spec_for(self.SOURCE_NAME)
        enabled = spec.live if live is None else live
        if not enabled:
            return SourceFetch(
                source=self.SOURCE_NAME,
                status="unavailable",
                limit_requests=spec.max_requests,
                limit_bytes=spec.max_body_bytes,
                error_code="live_disabled",
            )
        self.begin_bounded(
            max_requests=spec.max_requests,
            timeout_seconds=spec.timeout_seconds,
            max_body_bytes=spec.max_body_bytes,
        )
        return self._collect_live(spec)

    def _collect_live(self, spec) -> SourceFetch:
        import json

        result = self.bounded_get(spec.urls[0])
        common = {
            "requests": self._fetch_requests,
            "bytes_read": self._fetch_bytes,
            "limit_requests": spec.max_requests,
            "limit_bytes": spec.max_body_bytes,
        }
        if result.status != "ok":
            return SourceFetch(
                source=self.SOURCE_NAME,
                status=result.status,
                error_code=result.error_code,
                **common,
            )
        try:
            payload = json.loads(result.body.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return SourceFetch(
                source=self.SOURCE_NAME,
                status="parse",
                error_code="malformed_json",
                **common,
            )
        if not isinstance(payload, list):
            return SourceFetch(
                source=self.SOURCE_NAME,
                status="parse",
                error_code="unexpected_shape",
                **common,
            )

        jobs = []
        for listing in payload[1:]:
            if not isinstance(listing, dict):
                continue
            raw = self._raw_from_listing(listing)
            if raw:
                jobs.append(raw)
        return SourceFetch(
            source=self.SOURCE_NAME,
            status="ok" if jobs else "empty",
            jobs=jobs,
            **common,
        )

    def _raw_from_listing(self, listing: dict) -> dict | None:
        source_id = listing.get("id")
        if source_id is None or str(source_id).strip() == "":
            return None
        title = listing.get("position") or ""
        tags = listing.get("tags") or []
        if isinstance(tags, str):
            tags = [part.strip() for part in tags.split(",") if part.strip()]
        tags = [str(tag) for tag in tags if str(tag).strip()]
        description = self._clean_html(listing.get("description") or "")
        searchable = (title + " " + " ".join(tags)).lower()
        if not self._is_ios_relevant(searchable):
            return None
        if self._should_exclude(title.lower()):
            return None
        canonical = canonicalize_url(listing.get("url") or "")
        if not canonical:
            return None
        return {
            "company": listing.get("company") or "",
            "role": title,
            "location": (listing.get("location") or "").strip(),
            "remote": "Yes",
            "visa": self._detect_visa(description),
            "experience": "",
            "tags": ", ".join(tags),
            "url": canonical,
            "description": description,
            "source_job_id": str(source_id).strip(),
            "posted_at": parse_posted_at(listing.get("date")),
        }

    # ─────────────────────────────────────────────────────────────────────────
    # PRIVATE HELPER METHODS
    # These are prefixed with _ by convention, meaning "internal use only"
    # ─────────────────────────────────────────────────────────────────────────

    def _is_ios_relevant(self, text: str) -> bool:
        """
        Returns True if the text contains at least one iOS keyword.
        Checks both role keywords (e.g. "ios intern") and
        tech keywords (e.g. "swiftui").
        """
        for keyword in IOS_ROLE_KEYWORDS:
            if keyword in text:
                return True

        for keyword in IOS_TECH_KEYWORDS:
            if keyword in text:
                return True

        return False

    def _should_exclude(self, title: str) -> bool:
        """
        Returns True if the job title contains a seniority keyword
        that means it's beyond our target level.
        """
        for keyword in EXCLUDE_KEYWORDS:
            if keyword in title:
                return True
        return False

    def _detect_visa(self, description: str) -> str:
        """
        Scans the description for visa sponsorship signals.
        Returns "Yes", "No", or "Unknown".
        """
        return detect_visa(description)

    def _extract_experience(self, text: str) -> str:
        """
        Tries to find an experience requirement like "1-2 years" or "0+ years".
        Returns a clean string like "1-2 years" or "" if not found.
        """
        # Pattern: look for digits followed by optional dash+digits followed by "year"
        pattern = r'(\d+\+?\s*(?:–|-|to)?\s*\d*\+?\s*years?)'
        match = re.search(pattern, text, re.IGNORECASE)
        return match.group(1).strip() if match else ""

    def _clean_html(self, html: str) -> str:
        """
        Strips HTML tags from a description to get plain text.
        RemoteOK descriptions are HTML — we want readable text for storage.

        Example:
            "<p>We need a <strong>Swift</strong> developer</p>"
            → "We need a Swift developer"
        """
        # Remove all HTML tags: <anything> → space
        clean = re.sub(r'<[^>]+>', ' ', html)
        # Collapse multiple spaces/newlines into a single space
        clean = re.sub(r'\s+', ' ', clean).strip()
        return clean[:1000]

    def _format_salary(self, listing: dict) -> str:
        """
        Formats salary_min and salary_max into a readable range.
        Returns "" if no salary data is available.
        """
        salary_min = listing.get("salary_min")
        salary_max = listing.get("salary_max")

        if salary_min and salary_max:
            return f"${int(salary_min):,} – ${int(salary_max):,}/yr"
        elif salary_min:
            return f"${int(salary_min):,}+/yr"
        elif salary_max:
            return f"Up to ${int(salary_max):,}/yr"

        return ""


# ─────────────────────────────────────────────────────────────────────────────
# SELF-TEST
# When you run `python scrapers/remoteok_scraper.py` directly,
# this block executes. When you import this file in another module, it doesn't.
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    print("Testing RemoteOK scraper directly...")
    print("=" * 55)

    scraper = RemoteOKScraper()
    jobs = scraper.run()

    if not jobs:
        print("\nNo iOS jobs found right now — try again later,")
        print("or check https://remoteok.com/remote-swift-jobs manually.")
    else:
        print(f"\nTop {min(3, len(jobs))} results:\n")
        for i, job in enumerate(jobs[:3], 1):
            print(f"  {i}. {job['company']} — {job['role']}")
            print(f"     Tags:   {job['tech_stack']}")
            print(f"     Salary: {job.get('salary', 'not listed')}")
            print(f"     Visa:   {job['visa_sponsorship']}")
            print(f"     Hash:   {job['job_hash']}")
            print(f"     Link:   {job['apply_link']}")
            print()