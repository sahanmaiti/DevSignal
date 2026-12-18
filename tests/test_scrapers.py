# tests/test_scrapers.py
#
# Basic unit tests for scrapers.
# Run with: python -m pytest tests/ -v
#
# PLACEMENT: tests/test_scrapers.py

import sys
import os
from pathlib import Path
from unittest.mock import patch

import pytest
import requests
from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scrapers.base_scraper import PILOT_USER_AGENT, BaseScraper
from scrapers.remoteok_scraper import RemoteOKScraper
from scrapers.hackernews_scraper import HackerNewsScraper
from scrapers.roster import pilot_specs, spec_for
from scrapers.weworkremotely_scraper import WeWorkRemotelyScraper
from scrapers.yc_scraper import YCScraper
from scrapers.wellfound_scraper import WellfoundScraper

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "sources"


def test_wellfound_selects_job_links_from_html():
    soup = BeautifulSoup(
        """
        <a href="/about">About Swift internships</a>
        <article><a href="/jobs/42"><span>Junior iOS Developer</span></a> Remote</article>
        """,
        "html.parser",
    )
    jobs = WellfoundScraper()._extract_jobs_from_soup(soup, set())
    assert [job["url"] for job in jobs] == ["https://wellfound.com/jobs/42"]


def test_yc_fallback_requires_configured_key(monkeypatch):
    scraper = YCScraper()
    with patch.object(scraper, "_fetch_via_api", return_value=[]), patch.object(
        scraper.session, "post"
    ) as post:
        monkeypatch.delenv("YC_ALGOLIA_API_KEY", raising=False)
        assert scraper.fetch_jobs() == []
        post.assert_not_called()

        monkeypatch.setenv("YC_ALGOLIA_API_KEY", "fixture")
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"results": [{"hits": []}]}
        assert scraper.fetch_jobs() == []
        assert post.call_args.kwargs["headers"]["x-algolia-api-key"] == "fixture"


class ConcreteTestScraper(BaseScraper):
    """Minimal concrete implementation for testing BaseScraper."""
    SOURCE_NAME = "Test"

    def fetch_jobs(self):
        return []


def test_hash_is_consistent():
    """Same input should always produce the same hash."""
    scraper = ConcreteTestScraper()
    job = {"company": "Apple", "role": "iOS Intern", "url": "https://apple.com/jobs/1"}
    h1 = scraper._generate_hash(job)
    h2 = scraper._generate_hash(job)
    assert h1 == h2, "Hash should be deterministic"


def test_hash_is_different_for_different_jobs():
    """Different jobs should have different hashes."""
    scraper = ConcreteTestScraper()
    job1 = {"company": "Apple", "role": "iOS Intern", "url": "https://apple.com/1"}
    job2 = {"company": "Google", "role": "iOS Intern", "url": "https://google.com/1"}
    assert scraper._generate_hash(job1) != scraper._generate_hash(job2)


def test_normalize_has_all_required_fields():
    """Normalized job should have all schema fields."""
    scraper = ConcreteTestScraper()
    raw = {"company": "TestCo", "role": "iOS Dev", "url": "https://test.com"}
    normalized = scraper.normalize(raw)

    required_fields = [
        "date_found", "job_source", "apply_link", "job_hash",
        "company", "role", "location", "remote", "visa_sponsorship",
        "experience_req", "tech_stack", "description_raw",
        "recruiter_name", "recruiter_role", "linkedin_profile", "email",
        "opportunity_score", "score_breakdown", "outreach_message",
        "applied", "response_status", "interview_stage",
    ]
    for field in required_fields:
        assert field in normalized, f"Missing field: {field}"


def test_remoteok_is_ios_relevant():
    """iOS keyword detection should work."""
    scraper = RemoteOKScraper()
    assert scraper._is_ios_relevant("ios intern swift developer") is True
    assert scraper._is_ios_relevant("python backend engineer") is False
    assert scraper._is_ios_relevant("swiftui mobile developer") is True


def test_remoteok_salary_format():
    """Salary formatting should handle various inputs."""
    scraper = RemoteOKScraper()
    assert scraper._format_salary({"salary_min": 80000, "salary_max": 120000}) == "$80,000 – $120,000/yr"
    assert scraper._format_salary({}) == ""


def test_hash_function_inputs_unchanged():
    """Query stripping stays inside the hash. Trailing slashes still differ."""

    scraper = ConcreteTestScraper()
    base = {"company": "Apple", "role": "iOS Intern"}
    with_query = scraper._generate_hash({**base, "url": "https://example.com/a?ref=1"})
    without = scraper._generate_hash({**base, "url": "https://example.com/a"})
    slashed = scraper._generate_hash({**base, "url": "https://example.com/a/"})
    assert with_query == without
    assert slashed != without


class FakeResponse:
    def __init__(self, status_code=200, body=b"", headers=None):
        self.status_code = status_code
        self._body = body if isinstance(body, bytes) else body.encode()
        self.headers = headers or {}
        self.closed = False

    def iter_content(self, chunk_size=65536):
        yield self._body

    def close(self):
        self.closed = True


class SequenceTransport:
    def __init__(self, items):
        self.items = list(items)
        self.calls = []

    def __call__(self, url, timeout):
        self.calls.append((url, timeout))
        item = self.items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def test_roster_is_offline_and_bounded():
    remote = spec_for("RemoteOK")
    board = spec_for("WeWorkRemotely")
    assert remote.live is False
    assert board.live is False
    assert remote.expires_absent is False
    assert board.expires_absent is False
    assert remote.max_requests == 1
    assert board.max_requests == 2
    assert remote.max_body_bytes == 1_000_000
    assert board.max_body_bytes == 1_000_000
    assert remote.timeout_seconds == 15
    assert spec_for("FixtureBoard").expires_absent is True
    assert spec_for("FixtureBoard").pilot is False
    assert [spec.name for spec in pilot_specs()] == ["RemoteOK", "WeWorkRemotely"]


def test_runner_does_not_construct_parked_sources():
    text = (ROOT / "run_scraper.py").read_text()
    for parked in (
        "remotive_scraper",
        "hackernews_scraper",
        "yc_scraper",
        "himalayas_scraper",
        "arbeitnow_scraper",
        "wellfound_scraper",
        "arc_scraper",
    ):
        assert parked not in text
    assert "pilot_specs" in text


def test_collect_live_disabled_does_not_touch_transport():
    def explode(url, timeout):
        raise AssertionError(url)

    for scraper in (RemoteOKScraper(transport=explode), WeWorkRemotelyScraper(transport=explode)):
        result = scraper.collect()
        assert result.status == "unavailable"
        assert result.error_code == "live_disabled"
        assert result.requests == 0
        assert result.jobs == []


def test_bounded_get_uses_pilot_agent_and_request_cap():
    scraper = RemoteOKScraper()
    spec = spec_for("RemoteOK")
    scraper.begin_bounded(
        max_requests=spec.max_requests,
        timeout_seconds=spec.timeout_seconds,
        max_body_bytes=spec.max_body_bytes,
    )
    seen = {}

    def fake_get(url, timeout, stream, headers):
        seen["calls"] = seen.get("calls", 0) + 1
        seen["timeout"] = timeout
        seen["stream"] = stream
        seen["headers"] = headers
        return FakeResponse(200, b"[]")

    scraper.session.get = fake_get
    result = scraper.bounded_get("https://remoteok.com/api")
    capped = scraper.bounded_get("https://remoteok.com/api")
    assert result.status == "ok"
    assert seen["calls"] == 1
    assert seen["timeout"] == 15
    assert seen["stream"] is True
    assert seen["headers"]["User-Agent"] == PILOT_USER_AGENT
    assert scraper.session.headers["User-Agent"].startswith("Mozilla")
    assert capped.status == "failed"
    assert capped.error_code == "request_cap"


@pytest.mark.parametrize(
    ("code", "status", "error_code"),
    [
        (401, "denied", "http_401"),
        (403, "denied", "http_403"),
        (429, "rate_limited", "http_429"),
        (404, "failed", "http_404"),
        (500, "failed", "http_500"),
    ],
)
def test_remoteok_http_status_is_not_empty(code, status, error_code):
    transport = SequenceTransport([FakeResponse(code, b"no")])
    scraper = RemoteOKScraper(transport=transport)
    result = scraper.collect(live=True)
    assert result.status == status
    assert result.error_code == error_code
    assert result.jobs == []
    assert result.requests == 1
    assert result.limit_requests == 1


def test_remoteok_timeout_truncation_and_fixtures():
    scraper = RemoteOKScraper(
        transport=SequenceTransport([requests.exceptions.Timeout("slow")])
    )
    timed_out = scraper.collect(live=True)
    assert timed_out.status == "timeout"
    assert timed_out.jobs == []
    assert timed_out.requests == 1

    oversized = RemoteOKScraper(
        transport=SequenceTransport(
            [FakeResponse(200, b"", headers={"Content-Length": "1000001"})]
        )
    ).collect(live=True)
    assert oversized.status == "truncated"
    assert oversized.error_code == "body_cap"
    assert oversized.jobs == []

    malformed = RemoteOKScraper(
        transport=SequenceTransport([FakeResponse(200, _fixture("remoteok_malformed.txt"))])
    ).collect(live=True)
    assert malformed.status == "parse"
    assert malformed.error_code == "malformed_json"

    empty = RemoteOKScraper(
        transport=SequenceTransport([FakeResponse(200, _fixture("remoteok_empty.json"))])
    ).collect(live=True)
    assert empty.status == "empty"
    assert empty.jobs == []
    assert empty.bytes_read > 0

    found = RemoteOKScraper(
        transport=SequenceTransport([FakeResponse(200, _fixture("remoteok_ok.json"))])
    ).collect(live=True)
    assert found.status == "ok"
    assert found.requests == 1
    assert len(found.jobs) == 1
    job = found.jobs[0]
    assert job["source_job_id"] == "rok-42"
    assert job["company"] == "Acme"
    assert job["role"] == "iOS Engineer"
    assert job["url"] == "https://remoteok.com/remote-jobs/42"
    assert job["remote"] == "Yes"
    assert job["visa"] == "Unknown"
    assert job["location"] == ""
    assert job["posted_at"] == "2026-12-17T12:00:00Z"
    assert "Swift" in job["description"]
    assert "<p>" not in job["description"]


def test_remoteok_unexpected_shape_is_parse():
    result = RemoteOKScraper(
        transport=SequenceTransport([FakeResponse(200, b'{"jobs": []}')])
    ).collect(live=True)
    assert result.status == "parse"
    assert result.error_code == "unexpected_shape"


def test_wwr_fixtures_and_partial_feed_failure():
    ok = _fixture("wwr_ok.xml")
    both = WeWorkRemotelyScraper(
        transport=SequenceTransport([FakeResponse(200, ok), FakeResponse(200, ok)])
    ).collect(live=True)
    assert both.status == "ok"
    assert both.requests == 2
    assert both.limit_requests == 2
    assert len(both.jobs) == 2
    assert {job["source_job_id"] for job in both.jobs} == {"wwr-42"}
    job = both.jobs[0]
    assert job["company"] == "Acme"
    assert job["role"] == "iOS Engineer"
    assert job["url"] == "https://weworkremotely.com/remote-jobs/acme-ios"
    assert job["remote"] == "Yes"
    assert job["visa"] == "Unknown"
    assert job["posted_at"] == "2026-12-17T12:00:00Z"

    empty = WeWorkRemotelyScraper(
        transport=SequenceTransport(
            [
                FakeResponse(200, _fixture("wwr_empty.xml")),
                FakeResponse(200, _fixture("wwr_empty.xml")),
            ]
        )
    ).collect(live=True)
    assert empty.status == "empty"
    assert empty.jobs == []
    assert empty.requests == 2

    partial = WeWorkRemotelyScraper(
        transport=SequenceTransport(
            [FakeResponse(200, ok), requests.exceptions.Timeout("slow")]
        )
    ).collect(live=True)
    assert partial.status == "timeout"
    assert len(partial.jobs) == 1
    assert partial.requests == 2

    malformed = WeWorkRemotelyScraper(
        transport=SequenceTransport(
            [
                FakeResponse(200, _fixture("wwr_malformed.xml")),
                FakeResponse(200, ok),
            ]
        )
    ).collect(live=True)
    assert malformed.status == "parse"
    assert malformed.error_code == "malformed_feed"
    assert len(malformed.jobs) == 1


def test_hn_first_line_parsing():
    """HN job posts should parse the pipe-separated first line."""
    scraper = HackerNewsScraper()
    hit = {"objectID": "12345", "comment_text": ""}
    text = "Acme Corp | iOS Intern | Remote | $3k/month\n\nWe're a Series A startup..."

    job = scraper._build_job_dict(hit, text)
    assert job["company"] == "Acme Corp"
    assert "iOS Intern" in job["role"]
    assert job["remote"] == "Yes"


if __name__ == "__main__":
    # Run without pytest if needed
    test_hash_is_consistent()
    test_hash_is_different_for_different_jobs()
    test_normalize_has_all_required_fields()
    test_remoteok_is_ios_relevant()
    test_remoteok_salary_format()
    test_hn_first_line_parsing()
    print("All scraper tests passed.")
