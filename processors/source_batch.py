"""Normalize one source fetch and write it without touching other sources.

Day 5's runner should call load_source_fetches. This module does not score,
notify, or start a subprocess.
"""

from dataclasses import dataclass, field

from processors.filter_engine import filter_jobs
from processors.job_parser import parse_job
from scrapers.base_scraper import BaseScraper
from scrapers.listing import canonicalize_url
from scrapers.outcome import SourceFetch
from scrapers.roster import ROSTER_BY_NAME


class _BatchScraper(BaseScraper):
    """Normalize helper. It does not fetch."""

    def __init__(self, source_name: str):
        super().__init__()
        self.SOURCE_NAME = source_name

    def fetch_jobs(self) -> list[dict]:
        return []


@dataclass
class PreparedBatch:
    source: str
    status: str
    jobs: list = field(default_factory=list)
    aliased: int = 0
    error_code: str = ""


@dataclass
class SourceLoad:
    source: str
    status: str
    jobs: list
    inserted: list
    updated: list
    conflicts: list
    expired: int
    aliased: int
    requests: int
    bytes_read: int
    limit_requests: int
    limit_bytes: int
    error_code: str


@dataclass
class LoadReport:
    sources: list

    @property
    def jobs(self) -> list:
        rows = []
        for source in self.sources:
            rows.extend(source.jobs)
        return rows


def prepare_source_batch(fetch: SourceFetch) -> PreparedBatch:
    """Filter and alias one fetch. Empty and failed statuses do not yield rows."""

    if fetch.status != "ok":
        return PreparedBatch(
            source=fetch.source,
            status=fetch.status,
            error_code=fetch.error_code,
        )
    scraper = _BatchScraper(fetch.source)
    normalized = []
    for raw in fetch.jobs:
        job = _normalize_raw(scraper, raw)
        if job is None:
            continue
        normalized.append(parse_job(job))
    filtered = filter_jobs(normalized)
    collapsed, aliased = _collapse_aliases(filtered)
    return PreparedBatch(
        source=fetch.source,
        status="ok" if collapsed else "empty",
        jobs=collapsed,
        aliased=aliased,
    )


def load_source_fetches(db, fetches: list[SourceFetch]) -> LoadReport:
    """Upsert only a complete ok roster. Expire only that source, and only when allowed."""

    loaded = []
    for fetch in fetches:
        prepared = prepare_source_batch(fetch)
        inserted: list = []
        updated: list = []
        conflicts: list = []
        expired = 0
        jobs: list = []
        if prepared.status == "ok":
            written = db.upsert_source_batch(prepared.jobs)
            inserted = list(written["inserted"])
            updated = list(written["updated"])
            conflicts = list(written["conflicts"])
            jobs = prepared.jobs
            if _expires_absent(fetch.source):
                expired = db.expire_absent(fetch.source, _seen_keys(prepared.jobs), True)
        loaded.append(
            SourceLoad(
                source=fetch.source,
                status=prepared.status,
                jobs=jobs,
                inserted=inserted,
                updated=updated,
                conflicts=conflicts,
                expired=expired,
                aliased=prepared.aliased,
                requests=fetch.requests,
                bytes_read=fetch.bytes_read,
                limit_requests=fetch.limit_requests,
                limit_bytes=fetch.limit_bytes,
                error_code=prepared.error_code or fetch.error_code,
            )
        )
    return LoadReport(sources=loaded)


def _normalize_raw(scraper: BaseScraper, raw: dict) -> dict | None:
    source_job_id = str(raw.get("source_job_id") or "").strip()
    if not source_job_id:
        return None
    prepared = dict(raw)
    canonical = canonicalize_url(prepared.get("url") or prepared.get("apply_link") or "")
    if not canonical:
        return None
    prepared["url"] = canonical
    job = scraper.normalize(prepared)
    job["apply_link"] = canonical
    job["source_url"] = canonical
    job["source_job_id"] = source_job_id
    job["posted_at"] = prepared.get("posted_at")
    job["recruiter_name"] = ""
    job["recruiter_role"] = ""
    job["linkedin_profile"] = ""
    job["email"] = ""
    return job


def _collapse_aliases(jobs: list) -> tuple[list, int]:
    seen_ids = set()
    seen_urls = set()
    kept = []
    aliased = 0
    for job in jobs:
        source_job_id = job.get("source_job_id")
        url = job.get("source_url") or ""
        id_key = (job.get("job_source"), source_job_id)
        if id_key in seen_ids or (url and url in seen_urls):
            aliased += 1
            continue
        seen_ids.add(id_key)
        if url:
            seen_urls.add(url)
        kept.append(job)
    return kept, aliased


def _seen_keys(jobs: list) -> list:
    keys = []
    for job in jobs:
        if job.get("source_job_id"):
            keys.append(str(job["source_job_id"]))
        if job.get("job_hash"):
            keys.append(job["job_hash"])
    return keys


def _expires_absent(source: str) -> bool:
    spec = ROSTER_BY_NAME.get(source)
    return bool(spec and spec.expires_absent)
