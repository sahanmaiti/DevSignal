"""Exercise HTTP authentication and database queries without starting a live worker."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from threading import Barrier
from uuid import uuid4

import pytest
import jwt
from fastapi import HTTPException
from fastapi.testclient import TestClient

from api.auth import create_access_token, decode_access_token
from api.main import app
from config.settings import JWT_ALGORITHM, PIPELINE_API_KEY
from storage.db_client import db_client


@pytest.fixture
def database(monkeypatch):
    # Keep requests in one transaction, including calls through asyncio.to_thread.
    with db_client.get_conn() as connection:
        monkeypatch.setattr(db_client, "get_conn", lambda: nullcontext(connection))
        try:
            yield connection
        finally:
            connection.rollback()


def test_public_health_and_protected_routes():
    client = TestClient(app)
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/jobs").status_code == 401
    headers = {"X-API-Key": PIPELINE_API_KEY}
    assert client.get("/auth/me", headers=headers).status_code == 401
    assert client.get("/jobs?per_page=51", headers=headers).status_code == 422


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


def test_user_credentials_and_revocation(database):
    client = TestClient(app)
    account = {"email": f"{uuid4()}@example.invalid", "password": "synthetic-password"}
    assert client.post("/auth/register", json=account).status_code == 201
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
    [metadata] = client.get("/auth/api-keys", headers=bearer).json()
    assert "api_key" not in metadata
    assert client.delete(f"/auth/api-keys/{metadata['id']}", headers=bearer).status_code == 200
    assert client.get("/auth/me", headers=key).status_code == 401


def test_scored_pagination_and_batch_outreach(database):
    source = uuid4().hex
    with database.cursor() as cursor:
        for score in (90, 60, None):
            cursor.execute(
                """INSERT INTO jobs (job_hash, job_source, opportunity_score, outreach_message)
                   VALUES (%s, %s, %s, 'Example draft')""",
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

    client = TestClient(app, headers={"X-API-Key": PIPELINE_API_KEY})
    path = f"/jobs/{job_id}/apply"
    first = client.post(path, json={"stage": "applied"})
    assert first.status_code == 200
    second = client.post(path, json={"stage": "waiting"})
    assert second.status_code == 200
    assert second.json()["stage"] == "waiting"
    assert second.json()["application_id"] == first.json()["application_id"]

    with database.cursor() as cursor:
        cursor.execute(
            "SELECT user_id FROM applications WHERE job_id = %s",
            (job_id,),
        )
        rows = cursor.fetchall()
        cursor.execute("SELECT applied FROM jobs WHERE id = %s", (job_id,))
        applied = cursor.fetchone()[0]
    assert rows == [(None,)]
    assert applied is True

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
