"""Replay and expiry for one source batch. Uses a disposable database."""

import time
from pathlib import Path

import pytest

from processors.source_batch import load_source_fetches
from scrapers.outcome import SourceFetch
from scrapers.remoteok_scraper import RemoteOKScraper
from tests.test_migrations import _drop, _psql, _recreate, _require_test_database
from tests.test_scrapers import FIXTURES, FakeResponse

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def source_db():
    _require_test_database()
    name = "devsignal_mig_day4"
    url = _recreate(name)
    _psql(url, ROOT / "storage" / "schema.sql")
    from storage.db_client import DBClient

    client = DBClient(dsn=url, min_connections=1, max_connections=1)
    try:
        yield client
    finally:
        client.close()
        _drop(name)


def _remoteok_fetch(name="remoteok_ok.json"):
    body = (FIXTURES / name).read_bytes()
    return RemoteOKScraper(transport=lambda url, timeout: FakeResponse(200, body)).collect(
        live=True
    )


def _raw(source_id, url, **overrides):
    job = {
        "source_job_id": source_id,
        "company": "Acme",
        "role": "iOS Engineer",
        "url": url,
        "description": "Build iOS apps with Swift and SwiftUI.",
        "tags": "swift",
        "remote": "Yes",
        "visa": "Unknown",
        "location": "Remote",
        "posted_at": "2026-12-17T12:00:00Z",
    }
    job.update(overrides)
    return job


def _one(db, source, status, jobs, error_code=""):
    return load_source_fetches(
        db,
        [
            SourceFetch(
                source=source,
                status=status,
                jobs=jobs,
                requests=1,
                bytes_read=10,
                limit_requests=1,
                limit_bytes=1000,
                error_code=error_code,
            )
        ],
    )


def _row(db, source_job_id):
    with db.get_conn() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, job_hash, listing_status, opportunity_score, description_raw,
                       recruiter_name, email, source_url, last_seen_at
                FROM jobs
                WHERE source_job_id = %s
                """,
                (source_job_id,),
            )
            return cursor.fetchone()


def _count(db):
    with db.get_conn() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM jobs")
            return cursor.fetchone()[0]


def test_replay_preserves_identity(source_db):
    first = load_source_fetches(source_db, [_remoteok_fetch()])
    assert first.sources[0].status == "ok"
    assert len(first.sources[0].inserted) == 1
    assert first.sources[0].limit_requests == 1
    assert first.sources[0].limit_bytes == 1_000_000
    job_id = first.sources[0].inserted[0]
    with source_db.get_conn() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE jobs
                SET opportunity_score = 70, description_raw = 'keep'
                WHERE id = %s
                """,
                (job_id,),
            )
            cursor.execute(
                """
                INSERT INTO applications (job_id, stage, notes)
                VALUES (%s, 'applied', 'tracker note')
                RETURNING id::text
                """,
                (job_id,),
            )
            application_id = cursor.fetchone()[0]
    seen_before = _row(source_db, "rok-42")[8]
    time.sleep(0.05)

    second = load_source_fetches(source_db, [_remoteok_fetch()])
    assert second.sources[0].inserted == []
    assert second.sources[0].updated == [job_id]
    assert second.sources[0].conflicts == []
    assert second.sources[0].expired == 0
    assert _count(source_db) == 1
    row = _row(source_db, "rok-42")
    assert row[0] == job_id
    assert row[2] == "active"
    assert row[3] == 70
    assert row[4] == "keep"
    assert row[5] == ""
    assert row[6] == ""
    assert row[7] == "https://remoteok.com/remote-jobs/42"
    assert row[8] > seen_before
    with source_db.get_conn() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT id::text, notes FROM applications WHERE job_id = %s",
                (job_id,),
            )
            assert cursor.fetchone() == (application_id, "tracker note")


def test_a_messy_feed_normalizes_the_same_way_every_time(source_db):
    first = load_source_fetches(source_db, [_remoteok_fetch("remoteok_messy.json")]).sources[0]
    assert first.status == "ok"
    assert first.aliased == 1
    assert [job["source_job_id"] for job in first.jobs] == ["7001", "7003"]
    full, sparse = first.jobs
    assert full["apply_link"] == "https://example.com/jobs/7001"
    assert full["visa_sponsorship"] == "Yes"
    # Missing fields stay blank or Unknown. Nothing is guessed.
    assert sparse["company"] == sparse["location"] == sparse["description_raw"] == ""
    assert sparse["visa_sponsorship"] == "Unknown"
    assert sparse["posted_at"] is None

    again = load_source_fetches(source_db, [_remoteok_fetch("remoteok_messy.json")]).sources[0]
    assert (again.inserted, again.updated) == ([], first.inserted)
    assert [job["job_hash"] for job in again.jobs] == [job["job_hash"] for job in first.jobs]
    assert _count(source_db) == 2


def test_failed_empty_and_foreign_expiry_stay_inside_one_source(source_db):
    board = _one(
        source_db,
        "FixtureBoard",
        "ok",
        [
            _raw("keep", "https://example.test/jobs/keep"),
            _raw("drop", "https://example.test/jobs/drop"),
        ],
    )
    assert len(board.sources[0].inserted) == 2
    remote = load_source_fetches(source_db, [_remoteok_fetch()])
    assert len(remote.sources[0].inserted) == 1
    kept_id = board.sources[0].inserted[0]
    with source_db.get_conn() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO applications (job_id, stage, notes)
                VALUES (%s, 'applied', 'tracker note')
                """,
                (kept_id,),
            )
    original_count = _count(source_db)

    ignored = load_source_fetches(
        source_db,
        [
            SourceFetch(
                source="RemoteOK",
                status="timeout",
                jobs=[_raw("new-remote", "https://example.test/jobs/new-remote")],
                error_code="timeout",
            )
        ],
    )
    assert ignored.sources[0].status == "timeout"
    assert ignored.sources[0].inserted == []
    assert ignored.sources[0].expired == 0
    assert _row(source_db, "new-remote") is None
    assert _row(source_db, "rok-42")[2] == "active"
    assert _row(source_db, "keep")[2] == "active"
    assert _row(source_db, "drop")[2] == "active"

    filtered = _one(
        source_db,
        "FixtureBoard",
        "ok",
        [_raw("senior", "https://example.test/jobs/senior", role="Senior iOS Engineer")],
    )
    assert filtered.sources[0].status == "empty"
    assert filtered.sources[0].expired == 0
    assert _row(source_db, "drop")[2] == "active"

    for status in ("empty", "truncated"):
        paused = _one(source_db, "FixtureBoard", status, [], error_code=status)
        assert paused.sources[0].status == status
        assert paused.sources[0].expired == 0
        assert _row(source_db, "drop")[2] == "active"
        assert _row(source_db, "rok-42")[2] == "active"

    expired = _one(
        source_db,
        "FixtureBoard",
        "ok",
        [_raw("keep", "https://example.test/jobs/keep")],
    )
    assert expired.sources[0].expired == 1
    assert _count(source_db) == original_count
    assert _row(source_db, "keep")[2] == "active"
    assert _row(source_db, "drop")[2] == "expired"
    assert _row(source_db, "rok-42")[2] == "active"
    with source_db.get_conn() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT notes FROM applications WHERE job_id = %s",
                (kept_id,),
            )
            assert cursor.fetchone()[0] == "tracker note"


def test_batch_loader_does_not_use_legacy_insert():
    text = (ROOT / "processors" / "source_batch.py").read_text()
    assert "insert_jobs" not in text
    assert "import requests" not in text
