# WeWorkRemotely — one of the biggest remote job boards
# Uses RSS feeds — no auth, always reliable
# RSS: https://weworkremotely.com/categories/remote-programming-jobs.rss

import sys, os, re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import feedparser
from scrapers.base_scraper import BaseScraper
from scrapers.listing import canonicalize_url, detect_visa, parse_posted_at
from scrapers.outcome import SourceFetch
from scrapers.roster import spec_for
from config.keywords import IOS_ROLE_KEYWORDS, IOS_TECH_KEYWORDS, EXCLUDE_KEYWORDS


class WeWorkRemotelyScraper(BaseScraper):
    SOURCE_NAME = "WeWorkRemotely"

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
        """Return one bounded RSS result. A failed feed is not a complete roster."""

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
        jobs = []
        failure_status = ""
        failure_code = ""
        for url in spec.urls:
            result = self.bounded_get(url)
            if result.status != "ok":
                if not failure_status:
                    failure_status = result.status
                    failure_code = result.error_code
                continue
            parsed = feedparser.parse(result.body)
            if getattr(parsed, "bozo", False):
                if not failure_status:
                    failure_status = "parse"
                    failure_code = "malformed_feed"
                continue
            for entry in parsed.entries:
                raw = self._raw_from_entry(entry)
                if raw:
                    jobs.append(raw)
        if failure_status:
            status = failure_status
            error_code = failure_code
        elif jobs:
            status = "ok"
            error_code = ""
        else:
            status = "empty"
            error_code = ""
        return SourceFetch(
            source=self.SOURCE_NAME,
            status=status,
            jobs=jobs,
            requests=self._fetch_requests,
            bytes_read=self._fetch_bytes,
            limit_requests=spec.max_requests,
            limit_bytes=spec.max_body_bytes,
            error_code=error_code,
        )

    def _raw_from_entry(self, entry) -> dict | None:
        title = entry.get("title") or ""
        link = entry.get("link") or ""
        summary = entry.get("summary") or entry.get("description") or ""
        description = self._clean_html(summary)
        guid = str(entry.get("id") or entry.get("guid") or "").strip()
        searchable = f"{title} {description}".lower()
        if not self._is_ios_relevant(searchable):
            return None
        if self._should_exclude(title.lower()):
            return None
        canonical = canonicalize_url(link)
        if not guid:
            guid = canonical
        if not guid or not canonical:
            return None
        company, role = self._parse_title(title)
        return {
            "company": company,
            "role": role,
            "location": "Remote",
            "remote": "Yes",
            "visa": detect_visa(description),
            "experience": "",
            "tags": self._extract_tags(searchable),
            "url": canonical,
            "description": description,
            "source_job_id": guid,
            "posted_at": parse_posted_at(entry.get("published") or entry.get("updated")),
        }

    def _parse_title(self, title: str) -> tuple:
        """'Acme Corp: iOS Developer' → ('Acme Corp', 'iOS Developer')"""
        if ": " in title:
            parts = title.split(": ", 1)
            return parts[0].strip(), parts[1].strip()
        return "", title.strip()

    def _is_ios_relevant(self, text):
        return any(kw in text for kw in IOS_ROLE_KEYWORDS + IOS_TECH_KEYWORDS)

    def _should_exclude(self, text):
        return any(kw in text for kw in EXCLUDE_KEYWORDS)

    def _extract_tags(self, text):
        found = [kw for kw in IOS_TECH_KEYWORDS if kw in text]
        return ", ".join(found[:6])

    def _clean_html(self, html):
        clean = re.sub(r'<[^>]+>', ' ', html or "")
        return re.sub(r'\s+', ' ', clean).strip()[:1000]


if __name__ == "__main__":
    jobs = WeWorkRemotelyScraper().run()
    print(f"Found {len(jobs)} iOS jobs on WeWorkRemotely")
    for j in jobs[:3]:
        print(f"  {j['company']} — {j['role']}")