"""Exercise HTTP authentication and database queries without starting a live worker."""

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, nullcontext
from datetime import datetime, timezone
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import psycopg2
import pytest
import jwt
from fastapi import HTTPException
from fastapi.testclient import TestClient

from api.auth import (
    create_access_token,
    decode_access_token,
    hash_password,
    provision_client,
    verify_password,
)
from api.main import app, limiter, outreach_payload, serialize_job
from config.settings import JWT_ALGORITHM, PIPELINE_API_KEY, enforce_production_secrets
from storage.db_client import DBClient, PoolTimeout, db_client

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def database(monkeypatch):
    # Keep requests in one transaction, including calls through asyncio.to_thread.
    with db_client.get_conn() as connection:
        monkeypatch.setattr(db_client, "get_conn", lambda: nullcontext(connection))
        try:
            yield connection
        finally:
            connection.rollback()


def test_ready_log_omits_the_database_url(monkeypatch, caplog):
    def boom():
        raise RuntimeError("postgresql://radar:secret-pass@db/devsignal_mig_probe")

    monkeypatch.setattr("api.main.db_client.ping", boom)
    client = TestClient(app)
    with caplog.at_level(logging.WARNING):
        response = client.get("/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
    assert "secret-pass" not in caplog.text
    assert "postgresql://" not in caplog.text


def test_public_health_and_protected_routes():
    client = TestClient(app)
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert client.get("/ready").status_code == 200
    assert client.get("/jobs").status_code == 401
    assert client.post("/auth/register", json={"email": "a@example.invalid", "password": "x"}).status_code == 404
    assert client.post("/devices", json={"device_token": "token"}).status_code == 404
    headers = {"X-API-Key": PIPELINE_API_KEY}
    assert client.get("/auth/me", headers=headers).status_code == 401
    assert client.get("/jobs?per_page=51", headers=headers).status_code == 422
    assert client.post("/devices", headers=headers, json={"device_token": "token"}).status_code == 404


def test_access_token_rejects_unconfigured_algorithm(monkeypatch):
    secret = "x" * 64
    monkeypatch.setattr("api.auth.JWT_SECRET", secret)

    token = create_access_token("user-123", "user@example.invalid")
    assert jwt.get_unverified_header(token)["alg"] == JWT_ALGORITHM
    assert decode_access_token(token)["sub"] == "user-123"

    alternate_token = jwt.encode(
        {"sub": "user-123"},
        secret,
        algorithm="HS384",
    )
    with pytest.raises(HTTPException) as exc_info:
        decode_access_token(alternate_token)
    assert exc_info.value.status_code == 401


def test_production_rejects_fixture_secrets():
    with pytest.raises(RuntimeError):
        enforce_production_secrets("production", {"JWT_SECRET": "ci-only"})
    with pytest.raises(RuntimeError):
        enforce_production_secrets(
            "production",
            {"PIPELINE_API_KEY": "disposable-ci-signing-key-for-tests-only"},
        )
    with pytest.raises(RuntimeError):
        enforce_production_secrets("production", {"JWT_SECRET": "x" * 16})
    enforce_production_secrets("production", {
        "PIPELINE_API_KEY": "a" * 32,
        "JWT_SECRET": "b" * 32,
    })
    enforce_production_secrets("development", {"JWT_SECRET": "ci-only"})


def test_user_credentials_and_revocation(database):
    client = TestClient(app)
    account = {"email": f"{uuid4()}@example.invalid", "password": "synthetic-password"}
    provision_client(account["email"], account["password"])
    assert client.post("/auth/register", json=account).status_code == 404
    login = client.post("/auth/login", json=account)
    assert login.status_code == 200
    bearer = {"Authorization": "Bearer " + login.json()["access_token"]}
    assert client.get("/auth/me", headers=bearer).json()["email"] == account["email"]
    conflicting = {**bearer, "X-API-Key": "invalid"}
    assert client.get("/auth/me", headers=conflicting).status_code == 401

    created = client.post("/auth/api-keys", headers=bearer, json={"name": "test"})
    assert created.status_code == 201
    key = {"X-API-Key": created.json()["api_key"]}
    assert client.get("/auth/me", headers=key).status_code == 200
    metadata = next(
        item for item in client.get("/auth/api-keys", headers=bearer).json()
        if item["name"] == "test"
    )
    assert "api_key" not in metadata
    assert client.delete(f"/auth/api-keys/{metadata['id']}", headers=bearer).status_code == 200
    assert client.get("/auth/me", headers=key).status_code == 401
    assert client.get("/applications", headers=key).status_code == 401
    assert client.delete("/auth/api-keys/not-a-uuid", headers=bearer).status_code == 422


def test_hashes_made_by_passlib_still_verify():
    # Made with passlib 1.7.4, which stored every password before this release.
    short = "$2b$12$IxFsL3jgUeWQQi7N.uhW7OxMvjRYuPrwA0XA5OP1qO6On6jp27Q9u"
    over_72_bytes = "$2b$12$RoxGs3NkrNTzbX5xCpEWNeHwPBuYYu.SwZ4ONf1HT4jC1svcj2.D2"
    assert verify_password("correct horse battery staple", short)
    assert not verify_password("Correct horse battery staple", short)
    assert verify_password("é" * 40 + "tail", over_72_bytes)

    long_password = "é" * 40 + "tail"
    assert verify_password(long_password, hash_password(long_password))
    assert hash_password("same") != hash_password("same")


def test_scored_pagination_and_batch_outreach(database):
    source = uuid4().hex
    with database.cursor() as cursor:
        for score in (90, 60, None):
            cursor.execute(
                """INSERT INTO jobs (
                       job_hash, job_source, opportunity_score,
                       draft_text, draft_status
                   )
                   VALUES (%s, %s, %s, 'Example draft', 'reviewable')""",
                (uuid4().hex, source, score),
            )

    client = TestClient(app, headers={"X-API-Key": PIPELINE_API_KEY})
    response = client.get("/jobs", params={"source": source, "per_page": 1})
    assert response.status_code == 200
    page = response.json()
    assert page["total"] == 2
    assert page["has_more"] is True
    [job] = page["jobs"]
    assert job["score"] == 90
    batch = client.get("/jobs/outreach", params={"ids": job["id"]})
    assert batch.json()[str(job["id"])]["message"] == "Example draft"


def test_apply_on_fresh_schema(database):
    with database.cursor() as cursor:
        cursor.execute("INSERT INTO jobs (job_hash) VALUES (%s) RETURNING id", (uuid4().hex,))
        job_id = cursor.fetchone()[0]

    email = f"{uuid4()}@example.invalid"
    key = provision_client(email, "synthetic-password")
    client = TestClient(app, headers={"X-API-Key": key})
    path = f"/jobs/{job_id}/apply"
    denied = client.post(path, headers={"X-API-Key": PIPELINE_API_KEY}, json={"stage": "applied"})
    assert denied.status_code == 403
    first = client.post(path, json={"stage": "applied"})
    assert first.status_code == 200
    second = client.post(path, json={"stage": "waiting"})
    assert second.status_code == 200
    assert second.json()["stage"] == "waiting"
    assert second.json()["application_id"] == first.json()["application_id"]
    assert second.json()["updated_at"].endswith("Z")
    assert "." not in second.json()["updated_at"]

    with database.cursor() as cursor:
        cursor.execute("SELECT id::text FROM users WHERE email = %s", (email,))
        owner = cursor.fetchone()[0]
        cursor.execute(
            "SELECT user_id::text FROM applications WHERE job_id = %s",
            (job_id,),
        )
        rows = cursor.fetchall()
        cursor.execute("SELECT applied FROM jobs WHERE id = %s", (job_id,))
        applied = cursor.fetchone()[0]
    assert rows == [(owner,)]
    assert applied is False

    application_id = second.json()["application_id"]
    patched = client.patch(
        f"/applications/{application_id}",
        json={"stage": "interview", "notes": "synthetic note"},
    )
    assert patched.status_code == 200
    assert patched.json()["application_id"] == application_id
    assert patched.json()["stage"] == "interview"
    assert patched.json()["notes"] == "synthetic note"
    with database.cursor() as cursor:
        cursor.execute(
            "SELECT notes FROM applications WHERE id = %s::uuid",
            (application_id,),
        )
        stored_notes = cursor.fetchone()[0]
    assert stored_notes == "synthetic note"
    assert client.post(path, json={"stage": "nope"}).status_code == 422
    assert client.patch(
        f"/applications/{application_id}",
        json={"notes": "n" * 4001},
    ).status_code == 422


def test_concurrent_personal_apply_keeps_one_row():
    # Commits on the real pool. The shared fixture would serialize both writes.
    job_id = None
    try:
        with db_client.get_conn() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO jobs (job_hash) VALUES (%s) RETURNING id",
                    (uuid4().hex,),
                )
                job_id = cursor.fetchone()[0]

        start = Barrier(2, timeout=5)

        def submit(stage):
            start.wait()
            return db_client.upsert_application(job_id, stage)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(submit, ("applied", "waiting")))

        assert results[0]["id"] == results[1]["id"]
        with db_client.get_conn() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT COUNT(*) FROM applications WHERE job_id = %s",
                    (job_id,),
                )
                count = cursor.fetchone()[0]
        assert count == 1
    finally:
        if job_id is not None:
            with db_client.get_conn() as connection:
                with connection.cursor() as cursor:
                    cursor.execute("DELETE FROM jobs WHERE id = %s", (job_id,))


def _client_key(email: str | None = None) -> str:
    return provision_client(email or f"{uuid4()}@example.invalid", "synthetic-password")


def test_two_clients_cannot_see_each_others_tracker(database, monkeypatch):
    stored: list[str] = []

    async def cache_miss(key):
        return None

    async def remember(key, value, ttl=300):
        stored.append(key)

    monkeypatch.setattr("api.main.cache.get", cache_miss)
    monkeypatch.setattr("api.main.cache.set", remember)

    source = uuid4().hex
    email_a = f"{uuid4()}@example.invalid"
    email_b = f"{uuid4()}@example.invalid"
    key_a = _client_key(email_a)
    key_b = _client_key(email_b)
    with database.cursor() as cursor:
        cursor.execute(
            """INSERT INTO jobs (job_hash, job_source, opportunity_score)
               VALUES (%s, %s, 70) RETURNING id""",
            (uuid4().hex, source),
        )
        shared_job = cursor.fetchone()[0]
        cursor.execute(
            """INSERT INTO jobs (job_hash, job_source, opportunity_score)
               VALUES (%s, %s, 70) RETURNING id""",
            (uuid4().hex, source),
        )
        only_a = cursor.fetchone()[0]
        cursor.execute(
            """INSERT INTO applications (job_id, stage, notes)
               VALUES (%s, 'applied', 'quarantined note') RETURNING id""",
            (shared_job,),
        )
        quarantined = str(cursor.fetchone()[0])

    client = TestClient(app)
    headers_a = {"X-API-Key": key_a}
    headers_b = {"X-API-Key": key_b}
    operator = {"X-API-Key": PIPELINE_API_KEY}
    first = client.post(f"/jobs/{shared_job}/apply", headers=headers_a, json={"stage": "applied"})
    second = client.post(f"/jobs/{shared_job}/apply", headers=headers_b, json={"stage": "interview"})
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["application_id"] != second.json()["application_id"]
    owned = client.post(f"/jobs/{only_a}/apply", headers=headers_a, json={"stage": "replied"})
    assert owned.status_code == 200

    with database.cursor() as cursor:
        # The quarantined NULL-owner row mirrors jobs.applied. An owned-only
        # apply must not.
        cursor.execute("SELECT applied FROM jobs WHERE id = %s", (shared_job,))
        assert cursor.fetchone()[0] is True
        cursor.execute("SELECT applied FROM jobs WHERE id = %s", (only_a,))
        assert cursor.fetchone()[0] is False

    listed = client.get("/applications", headers=headers_a)
    assert listed.status_code == 200
    ids = {row["application_id"] for row in listed.json()}
    assert first.json()["application_id"] in ids
    assert second.json()["application_id"] not in ids
    assert quarantined not in ids
    assert "quarantined note" not in listed.text
    assert client.get("/applications", headers=headers_b).json()[0]["application_id"] == (
        second.json()["application_id"]
    )

    stolen = client.patch(
        f"/applications/{second.json()['application_id']}",
        headers=headers_a,
        json={"notes": "stolen"},
    )
    assert stolen.status_code == 404
    hidden = client.patch(
        f"/applications/{quarantined}",
        headers=headers_a,
        json={"notes": "nope"},
    )
    assert hidden.status_code == 404
    with database.cursor() as cursor:
        cursor.execute(
            "SELECT notes FROM applications WHERE id = %s::uuid",
            (quarantined,),
        )
        assert cursor.fetchone()[0] == "quarantined note"

    with database.cursor() as cursor:
        cursor.execute(
            """INSERT INTO pipeline_runs
                   (pipeline, slot, mode, status, fencing_token, lease_expires_at, owner, attempt, finished_at)
               VALUES ('stats-probe', NOW(), 'manual', 'succeeded', 1, NOW(), 'probe', 1, '2099-01-01T00:00:00Z')
               RETURNING id"""
        )
        cursor.execute(
            "INSERT INTO pipeline_source_status (run_id, source, status) VALUES (%s, 'RemoteOK', 'ok')",
            cursor.fetchone(),
        )
    stats_a = client.get("/stats", headers=headers_a)
    stats_b = client.get("/stats", headers=headers_b)
    assert stats_a.status_code == 200
    assert stats_a.json()["applied_count"] == 2
    assert stats_a.json()["pipeline_last_run"] == "2099-01-01T00:00:00Z"
    assert stats_b.json()["applied_count"] == 1
    assert stats_b.json()["interview_count"] == 1
    # An interview is still a reply. B's only application has moved past "replied".
    assert stats_a.json()["reply_rate"] == 0.5
    assert stats_b.json()["reply_rate"] == 1.0
    assert stats_a.json()["interview_count"] == 0
    assert stored == [f"stats:user:{_user_id(database, email_a)}", f"stats:user:{_user_id(database, email_b)}"]

    assert client.get("/stats", headers=operator).status_code == 403
    assert client.get("/applications", headers=operator).status_code == 403
    assert client.post("/run-pipeline", headers=headers_a).status_code == 403
    assert client.get("/pipeline/status/pipeline_singleton", headers=headers_a).status_code == 403

    applied = client.get("/jobs", headers=headers_a, params={"source": source, "applied": True})
    assert {job["id"] for job in applied.json()["jobs"]} == {shared_job, only_a}
    # The app disables Apply from this field, and only the caller's stage counts.
    stage_a = client.get(f"/jobs/{only_a}", headers=headers_a).json()["application_status"]
    assert stage_a and {job["id"]: job["application_status"] for job in applied.json()["jobs"]}[only_a] == stage_a
    assert client.get(f"/jobs/{only_a}", headers=headers_b).json()["application_status"] is None
    assert client.get(f"/jobs/{only_a}", headers=operator).json()["application_status"] is None
    others = client.get("/jobs", headers=headers_b, params={"source": source, "applied": False})
    assert [job["id"] for job in others.json()["jobs"]] == [only_a]
    operator_applied = client.get(
        "/jobs", headers=operator, params={"source": source, "applied": True}
    )
    assert operator_applied.json()["jobs"] == []
    assert operator_applied.json()["total"] == 0


def _user_id(connection, email: str) -> str:
    with connection.cursor() as cursor:
        cursor.execute("SELECT id::text FROM users WHERE email = %s", (email,))
        return cursor.fetchone()[0]


def test_operator_pipeline_does_not_execute(database, monkeypatch):
    def explode(*args, **kwargs):
        raise AssertionError("subprocess")

    monkeypatch.setattr("subprocess.Popen", explode)
    with TestClient(app) as client:
        denied = client.post("/run-pipeline", headers={"X-API-Key": _client_key()})
        assert denied.status_code == 403
        operator = client.post("/run-pipeline", headers={"X-API-Key": PIPELINE_API_KEY})
        assert operator.status_code == 410
        assert operator.json()["detail"] == "Pipeline execution is not available on this service."
        missing = client.get(
            "/pipeline/status/pipeline_singleton",
            headers={"X-API-Key": PIPELINE_API_KEY},
        )
        assert missing.status_code == 200
        assert missing.json() == {"job_id": "pipeline_singleton", "status": "not_found"}
        with database.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO pipeline_runs (
                    pipeline, slot, mode, status, fencing_token,
                    lease_expires_at, owner, attempt, summary
                )
                VALUES (
                    'pilot', '2026-01-01T00:00:00Z', 'fixture', 'succeeded', 1,
                    NOW() + INTERVAL '2 minutes', 'test', 1, %s::jsonb
                )
                RETURNING id::text
                """,
                (json.dumps({"result": "succeeded"}),),
            )
            run_id = cursor.fetchone()[0]
        found = client.get(
            f"/pipeline/status/{run_id}",
            headers={"X-API-Key": PIPELINE_API_KEY},
        )
        assert found.status_code == 200
        body = found.json()
        assert body == {"job_id": run_id, "status": "succeeded", "result": "succeeded"}
        assert "stdout" not in body
        assert "stderr" not in body
        assert "error" not in body


def test_catalog_contract(database, monkeypatch):
    source = uuid4().hex
    found = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    with database.cursor() as cursor:
        ids = []
        for remote, visa, score, message in (
            ("No", "No", 0, None),
            ("Hybrid", "Unknown", 40, ""),
            ("Yes", "Yes", 40, "Kept draft"),
        ):
            draft_text = message if message == "Kept draft" else ""
            draft_status = "reviewable" if draft_text else None
            cursor.execute(
                """INSERT INTO jobs (
                       job_hash, job_source, opportunity_score, remote,
                       visa_sponsorship, outreach_message, draft_text,
                       draft_status, date_found
                   ) VALUES (%s, %s, %s, %s, %s, '', %s, %s, %s) RETURNING id""",
                (uuid4().hex, source, score, remote, visa, draft_text, draft_status, found),
            )
            ids.append(cursor.fetchone()[0])
        cursor.execute("SELECT COALESCE(MAX(id), 0) + 1000 FROM jobs")
        missing = cursor.fetchone()[0]

    client = TestClient(app, headers={"X-API-Key": PIPELINE_API_KEY})
    page = client.get("/jobs", params={"source": source, "per_page": 1, "min_score": 0})
    assert page.status_code == 200
    assert page.json()["total"] == 3
    assert page.json()["jobs"][0]["id"] == max(ids)
    repeat = client.get("/jobs", params={"source": source, "per_page": 1, "min_score": 0})
    assert repeat.json()["jobs"][0]["id"] == page.json()["jobs"][0]["id"]

    zero = client.get(f"/jobs/{ids[0]}")
    assert zero.status_code == 200
    body = zero.json()
    assert body["score"] == 0
    assert body["is_remote"] is False
    assert body["visa_sponsorship"] is False
    assert body["posted_at"] == "2026-12-01T12:00:00Z"
    hybrid = client.get(f"/jobs/{ids[1]}").json()
    assert hybrid["is_remote"] is None
    assert hybrid["visa_sponsorship"] is None
    assert client.get("/jobs/not-an-id").status_code == 422
    assert client.get(f"/jobs/{missing}").status_code == 404
    single = client.get(f"/jobs/{ids[2]}/outreach")
    assert single.status_code == 200
    assert single.json()["message"] == "Kept draft"
    assert single.json()["draft_status"] == "reviewable"
    assert single.json()["recruiter_email"] is None
    assert single.json()["linkedin_url"] is None

    async def fail_fanout(*args, **kwargs):
        raise AssertionError("outreach batch must not fetch one job at a time")

    monkeypatch.setattr("api.main.async_db.get_job_by_id", fail_fanout)
    batch = client.get("/jobs/outreach", params={"ids": f"{ids[2]},{ids[1]},{missing}"})
    assert batch.status_code == 200
    assert list(batch.json()) == [str(ids[2])]
    assert batch.json()[str(ids[2])]["message"] == "Kept draft"
    assert batch.json()[str(ids[2])]["recruiter_name"] is None
    assert batch.json()[str(ids[2])]["contacts"] == "absent"
    assert client.get("/jobs/outreach", params={"ids": "nope"}).status_code == 422


def test_remote_and_visa_filters_leave_out_unknown(database):
    source = uuid4().hex
    with database.cursor() as cursor:
        for remote, visa in (("Yes", "Yes"), ("No", "No"), ("Hybrid", "Unknown"), ("Unknown", "Unknown")):
            cursor.execute(
                """INSERT INTO jobs (job_hash, job_source, opportunity_score, remote, visa_sponsorship)
                   VALUES (%s, %s, 50, %s, %s)""",
                (uuid4().hex, source, remote, visa),
            )
    client = TestClient(app, headers={"X-API-Key": PIPELINE_API_KEY})

    def values(field, **params):
        page = client.get("/jobs", params={"source": source, **params}).json()
        assert page["total"] == len(page["jobs"])
        return sorted((job[field] for job in page["jobs"]), key=str)

    for param, field in (("remote", "is_remote"), ("visa", "visa_sponsorship")):
        assert values(field, **{param: "true"}) == [True]
        assert values(field, **{param: "false"}) == [False]
        assert values(field) == [False, None, None, True]


def test_each_client_has_its_own_rate_limit(database):
    # Behind Cloud Run every caller has the proxy's address, so one busy phone
    # must not use up another account's requests.
    limiter.reset()
    client = TestClient(app)
    busy, quiet = {"X-API-Key": _client_key()}, {"X-API-Key": _client_key()}
    path = "/jobs/outreach?ids=1"
    assert [client.get(path, headers=busy).status_code for _ in range(21)] == [200] * 20 + [429]
    assert client.get(path, headers=quiet).status_code == 200


def test_last_checked_ignores_runs_that_read_no_board(database):
    with database.cursor() as cursor:
        for day, result, source_status in (
            (1, "succeeded", "ok"),
            (2, "empty", "empty"),          # The board answered. Nothing matched.
            (3, "failed", "timeout"),
            (4, "empty", "unavailable"),    # Live reads are switched off.
        ):
            finished = datetime(2099, 1, day, tzinfo=timezone.utc)
            cursor.execute(
                """INSERT INTO pipeline_runs
                       (pipeline, slot, mode, status, fencing_token, lease_expires_at, owner, attempt, finished_at)
                   VALUES ('last-run-probe', %s, 'manual', %s, 1, NOW(), 'probe', 1, %s) RETURNING id""",
                (finished, result, finished),
            )
            cursor.execute(
                "INSERT INTO pipeline_source_status (run_id, source, status) VALUES (%s, 'RemoteOK', %s)",
                (cursor.fetchone()[0], source_status),
            )
    stats = db_client.get_dashboard_stats(str(uuid4()))
    assert stats["pipeline_last_run"] == datetime(2099, 1, 2, tzinfo=timezone.utc)


def test_a_tracker_write_refreshes_cached_stats(database, monkeypatch):
    stored = {}

    async def read(key):
        return stored.get(key)

    async def write(key, value, ttl=300):
        stored[key] = value

    async def forget(key):
        stored.pop(key, None)

    monkeypatch.setattr("api.main.cache.get", read)
    monkeypatch.setattr("api.main.cache.set", write)
    monkeypatch.setattr("api.main.cache.delete", forget)
    with database.cursor() as cursor:
        cursor.execute(
            "INSERT INTO jobs (job_hash, opportunity_score) VALUES (%s, 50) RETURNING id",
            (uuid4().hex,),
        )
        job_id = cursor.fetchone()[0]
    client = TestClient(app, headers={"X-API-Key": _client_key()})
    assert client.get("/stats").json()["applied_count"] == 0
    applied = client.post(f"/jobs/{job_id}/apply", json={"stage": "applied"}).json()
    assert client.get("/stats").json()["applied_count"] == 1
    client.patch(f"/applications/{applied['application_id']}", json={"stage": "interview"})
    assert client.get("/stats").json()["interview_count"] == 1


def test_job_golden_fixture():
    payload = json.loads((FIXTURES / "api_job.json").read_text())
    row = {
        "id": 1,
        "role": "iOS Engineer",
        "company": "Example",
        "job_source": "fixture",
        "apply_link": "https://example.invalid/jobs/1",
        "score": 0,
        "opportunity_score": 80,
        "is_remote": False,
        "remote": "Yes",
        "visa_sponsorship": "No",
        "date_found": datetime(2026, 12, 17, 12, 0, 0, 123456, tzinfo=timezone.utc),
    }
    assert serialize_job(row) == payload["job"]
    assert payload["fractional_timestamp_for_future_swift_decoder"] == (
        "2026-12-17T12:00:00.123456Z"
    )
    assert outreach_payload({
        "id": 4,
        "outreach_message": None,
        "recruiter_name": None,
        "email": None,
        "linkedin_url": None,
    }) is None
    fixtures = json.loads((FIXTURES / "api_outreach.json").read_text())
    assert outreach_payload(fixtures["rows"]["missing"]) is None
    assert outreach_payload(fixtures["rows"]["reviewable"]) == fixtures["reviewable"]
    assert outreach_payload(fixtures["rows"]["legacy_text"]) == fixtures["legacy_text"]
    assert outreach_payload(fixtures["rows"]["withheld_contact"]) == fixtures["withheld_contact"]


def test_route_table_matches_fixture():
    expected = json.loads((FIXTURES / "api_paths.json").read_text())
    found = []
    for route in app.routes:
        path = getattr(route, "path", None)
        methods = getattr(route, "methods", None) or set()
        if path is None:
            continue
        for method in sorted(methods - {"HEAD"}):
            found.append(f"{method} {path}")
    assert sorted(found) == expected


def test_unavailable_database_hides_details(monkeypatch):
    def explode():
        raise psycopg2.OperationalError(
            "postgresql://radar:radar_pass@db.internal/devsignal"
        )

    monkeypatch.setattr(db_client, "_connect", explode)
    client = TestClient(app, headers={"X-API-Key": PIPELINE_API_KEY})
    assert client.get("/health").status_code == 200
    ready = client.get("/ready")
    assert ready.status_code == 503
    assert ready.json() == {"status": "unavailable"}
    jobs = client.get("/jobs")
    assert jobs.status_code == 503
    assert jobs.json()["detail"] == "Database unavailable."
    leaked = ready.text + jobs.text
    assert "radar_pass" not in leaked
    assert "db.internal" not in leaked


def test_pool_checkout_times_out_and_recovers():
    from config.settings import DATABASE_URL

    client = DBClient(
        dsn=DATABASE_URL,
        min_connections=1,
        max_connections=2,
        pool_timeout=0.4,
        connect=True,
    )
    try:
        with ExitStack() as stack:
            stack.enter_context(client.get_conn())
            stack.enter_context(client.get_conn())
            started = time.monotonic()
            with pytest.raises(PoolTimeout):
                with client.get_conn():
                    pass
            assert time.monotonic() - started < 2
        with client.get_conn() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                assert cursor.fetchone()[0] == 1
    finally:
        client.close()


def test_a_dropped_connection_is_replaced():
    # A hosted database closes idle connections and restarts for maintenance.
    client = DBClient(min_connections=1, max_connections=1, connect=False)

    def backend_pid(connection):
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_backend_pid()")
            return cursor.fetchone()[0]

    def drop(pid):
        with db_client.get_conn() as admin, admin.cursor() as cursor:
            cursor.execute("SELECT pg_terminate_backend(%s, 2000)", (pid,))

    try:
        with client.get_conn() as connection:
            first = backend_pid(connection)
        drop(first)
        with client.get_conn() as connection:
            second = backend_pid(connection)
        assert second != first
        # Lost halfway through a request: still a database error the API maps to 503.
        with pytest.raises(psycopg2.OperationalError):
            with client.get_conn() as connection:
                drop(second)
                backend_pid(connection)
        client.ping()
    finally:
        client.close()


def test_connect_timeout_is_bounded():
    started = time.monotonic()
    with pytest.raises(psycopg2.OperationalError):
        DBClient(
            dsn="postgresql://radar:radar_pass@192.0.2.1:5432/devsignal",
            min_connections=1,
            max_connections=1,
            connect_timeout=1,
            connect=True,
        )
    assert time.monotonic() - started < 5
