"""Database lease, per-source checkpoint, and suppressed outbox key.

One row in pipeline_runs is the only coordination for a slot. The fencing
token is checked in the same transaction as job writes. A suppressed outbox
row is not sendable.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

import psycopg2.extras
from psycopg2.extras import Json

from processors.source_batch import load_source_fetches
from scrapers.outcome import SourceFetch

MAX_ATTEMPTS = 3
TERMINAL_STATUSES = {"succeeded", "partial", "failed", "empty", "skipped"}
OUTBOX_CHANNEL = "telegram"
OUTBOX_DESTINATION = "none"
OUTBOX_DESTINATION_CONFIGURED = "configured"
OUTBOX_KIND = "digest"
OUTBOX_STATE = "suppressed"


class LeaseLost(RuntimeError):
    """The fencing token no longer matches. The transaction rolls back."""


def outbox_sendable(state: str) -> bool:
    """Day 6 may send a held row. Suppressed, sent, and ambiguous rows stay put."""
    return state == "held"


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _load_json(value):
    if value is None or isinstance(value, dict):
        return value
    if isinstance(value, (bytes, bytearray)):
        value = value.decode()
    if isinstance(value, str):
        loaded = json.loads(value)
        return loaded if isinstance(loaded, dict) else None
    return None


@dataclass(frozen=True)
class Claim:
    outcome: str
    run_id: str | None = None
    token: int | None = None
    attempt: int | None = None
    status: str | None = None
    checkpoint: dict | None = None
    summary: dict | None = None


class _CursorBatch:
    """Give the Day 4 loader the open lease transaction."""

    def __init__(self, client, cursor):
        self.client = client
        self.cursor = cursor

    def upsert_source_batch(self, jobs):
        return self.client.upsert_source_batch_on(self.cursor, jobs)

    def expire_absent(self, source, seen_keys, refresh_ok):
        return self.client.expire_absent_on(self.cursor, source, seen_keys, refresh_ok)


def source_record(loaded) -> dict:
    return {
        "aliased": loaded.aliased,
        "bytes_read": loaded.bytes_read,
        "conflicts": len(loaded.conflicts),
        "error_code": loaded.error_code,
        "expired": loaded.expired,
        "inserted": len(loaded.inserted),
        "kept": len(loaded.jobs),
        "requests": loaded.requests,
        "source": loaded.source,
        "status": loaded.status,
        "updated": len(loaded.updated),
    }


class PipelineStore:
    def __init__(self, db):
        self.db = db

    def claim(
        self,
        *,
        pipeline: str,
        slot: datetime,
        mode: str,
        owner: str,
        now: datetime,
        ttl_seconds: int = 120,
        resume: bool = False,
    ) -> Claim:
        now = _aware(now)
        slot = _aware(slot)
        expires = now + timedelta(seconds=ttl_seconds)
        with self.db.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    """
                    INSERT INTO pipeline_runs (
                        pipeline, slot, mode, status, fencing_token,
                        lease_expires_at, owner, heartbeat_at, attempt,
                        stage, checkpoint
                    )
                    VALUES (
                        %s, %s, %s, 'running', 1,
                        %s, %s, %s, 1,
                        'claim', %s
                    )
                    ON CONFLICT (pipeline, slot) DO NOTHING
                    RETURNING id::text
                    """,
                    (
                        pipeline,
                        slot,
                        mode,
                        expires,
                        owner,
                        now,
                        Json({"sources": {}}),
                    ),
                )
                inserted = cur.fetchone()
                cur.execute(
                    """
                    SELECT id::text AS id, status, fencing_token, lease_expires_at,
                           owner, attempt, checkpoint, summary
                    FROM pipeline_runs
                    WHERE pipeline = %s AND slot = %s
                    FOR UPDATE
                    """,
                    (pipeline, slot),
                )
                row = cur.fetchone()
                if row is None:
                    raise RuntimeError("pipeline slot disappeared during claim")
                checkpoint = _load_json(row["checkpoint"]) or {"sources": {}}
                summary = _load_json(row["summary"])
                if inserted is not None:
                    return Claim(
                        outcome="acquired",
                        run_id=row["id"],
                        token=row["fencing_token"],
                        attempt=row["attempt"],
                        status="running",
                        checkpoint=checkpoint,
                        summary=summary,
                    )
                if row["status"] in TERMINAL_STATUSES:
                    return Claim(
                        outcome="skipped",
                        run_id=row["id"],
                        token=row["fencing_token"],
                        attempt=row["attempt"],
                        status=row["status"],
                        checkpoint=checkpoint,
                        summary=summary,
                    )
                if row["status"] == "interrupted" and not resume:
                    return Claim(
                        outcome="needs_resume",
                        run_id=row["id"],
                        token=row["fencing_token"],
                        attempt=row["attempt"],
                        status=row["status"],
                        checkpoint=checkpoint,
                        summary=summary,
                    )
                live = _aware(row["lease_expires_at"]) > now
                if row["status"] == "running" and live:
                    return Claim(
                        outcome="busy",
                        run_id=row["id"],
                        token=row["fencing_token"],
                        attempt=row["attempt"],
                        status=row["status"],
                        checkpoint=checkpoint,
                        summary=summary,
                    )
                if row["attempt"] >= MAX_ATTEMPTS:
                    return Claim(
                        outcome="attempt_budget",
                        run_id=row["id"],
                        token=row["fencing_token"],
                        attempt=row["attempt"],
                        status=row["status"],
                        checkpoint=checkpoint,
                        summary=summary,
                    )
                cur.execute(
                    """
                    UPDATE pipeline_runs
                    SET fencing_token = fencing_token + 1,
                        owner = %s,
                        lease_expires_at = %s,
                        heartbeat_at = %s,
                        attempt = attempt + 1,
                        status = 'running',
                        mode = %s,
                        stage = 'resume',
                        finished_at = NULL
                    WHERE id = %s::uuid
                      AND fencing_token = %s
                      AND attempt < %s
                    RETURNING fencing_token, attempt, checkpoint
                    """,
                    (
                        owner,
                        expires,
                        now,
                        mode,
                        row["id"],
                        row["fencing_token"],
                        MAX_ATTEMPTS,
                    ),
                )
                taken = cur.fetchone()
                if taken is None:
                    return Claim(
                        outcome="busy",
                        run_id=row["id"],
                        token=row["fencing_token"],
                        attempt=row["attempt"],
                        status=row["status"],
                        checkpoint=checkpoint,
                        summary=summary,
                    )
                return Claim(
                    outcome="acquired",
                    run_id=row["id"],
                    token=taken["fencing_token"],
                    attempt=taken["attempt"],
                    status="running",
                    checkpoint=_load_json(taken["checkpoint"]) or checkpoint,
                    summary=summary,
                )

    def source_statuses(self, run_id: str) -> dict[str, dict]:
        with self.db.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    """
                    SELECT source, status, kept, inserted, updated, conflicts,
                           expired, aliased, requests, bytes_read, error_code
                    FROM pipeline_source_status
                    WHERE run_id = %s::uuid
                    """,
                    (run_id,),
                )
                rows = cur.fetchall()
        return {row["source"]: dict(row) for row in rows}

    def commit_fetch(
        self,
        run_id: str,
        token: int,
        fetch: SourceFetch,
        now: datetime,
        ttl_seconds: int,
    ) -> dict:
        now = _aware(now)
        expires = now + timedelta(seconds=ttl_seconds)
        with self.db.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT status, fencing_token, checkpoint
                    FROM pipeline_runs
                    WHERE id = %s::uuid
                    FOR UPDATE
                    """,
                    (run_id,),
                )
                locked = cur.fetchone()
                if locked is None or locked[1] != token or locked[0] != "running":
                    raise LeaseLost("fencing token lost")
                report = load_source_fetches(_CursorBatch(self.db, cur), [fetch])
                loaded = report.sources[0]
                record = source_record(loaded)
                self._write_source(cur, run_id, record)
                checkpoint = _load_json(locked[2]) or {"sources": {}}
                checkpoint.setdefault("sources", {})[record["source"]] = "loaded"
                job_ids = checkpoint.setdefault("job_ids", [])
                for job_id in list(loaded.inserted) + list(loaded.updated):
                    if job_id not in job_ids:
                        job_ids.append(int(job_id))
                renewed = self._touch(
                    cur,
                    run_id,
                    token,
                    expires,
                    now,
                    record["source"],
                    checkpoint,
                )
                if not renewed:
                    raise LeaseLost("fencing token lost")
                return record

    def mark_interrupted(self, run_id: str, token: int, summary: dict, now: datetime) -> bool:
        now = _aware(now)
        with self.db.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE pipeline_runs
                    SET status = 'interrupted',
                        stage = 'interrupted',
                        summary = %s,
                        error_code = 'stopped',
                        lease_expires_at = %s,
                        heartbeat_at = %s,
                        finished_at = NULL
                    WHERE id = %s::uuid
                      AND fencing_token = %s
                      AND status = 'running'
                    """,
                    (Json(summary), now, now, run_id, token),
                )
                return cur.rowcount == 1

    def read_checkpoint(self, run_id: str) -> dict:
        with self.db.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT checkpoint FROM pipeline_runs WHERE id = %s::uuid",
                    (run_id,),
                )
                row = cur.fetchone()
        if row is None:
            return {"sources": {}}
        return _load_json(row[0]) or {"sources": {}}

    def heartbeat(self, run_id: str, token: int, now: datetime, ttl_seconds: int) -> bool:
        now = _aware(now)
        expires = now + timedelta(seconds=ttl_seconds)
        with self.db.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE pipeline_runs
                    SET lease_expires_at = %s,
                        heartbeat_at = %s,
                        stage = 'score'
                    WHERE id = %s::uuid
                      AND fencing_token = %s
                      AND status = 'running'
                    """,
                    (expires, now, run_id, token),
                )
                return cur.rowcount == 1

    def save_scores(self, run_id: str, token: int, rows: list[dict], now: datetime, ttl_seconds: int) -> None:
        now = _aware(now)
        expires = now + timedelta(seconds=ttl_seconds)
        with self.db.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT status, fencing_token, checkpoint
                    FROM pipeline_runs
                    WHERE id = %s::uuid
                    FOR UPDATE
                    """,
                    (run_id,),
                )
                locked = cur.fetchone()
                if locked is None or locked[1] != token or locked[0] != "running":
                    raise LeaseLost("fencing token lost")
                for row in rows:
                    cur.execute(
                        """
                        UPDATE jobs
                        SET opportunity_score = %s,
                            score_breakdown = %s,
                            score_method = %s,
                            score_model = %s,
                            score_rules_version = %s,
                            score_input_hash = %s,
                            score_explanation = %s,
                            draft_text = %s,
                            draft_status = %s,
                            updated_at = NOW()
                        WHERE id = %s
                        """,
                        (
                            row["score"],
                            Json(row["breakdown"]),
                            row["method"],
                            row["model"],
                            row["rules_version"],
                            row["input_hash"],
                            row["explanation"],
                            row["draft_text"],
                            row["draft_status"],
                            row["job_id"],
                        ),
                    )
                checkpoint = _load_json(locked[2]) or {"sources": {}}
                if not self._touch(cur, run_id, token, expires, now, "scored", checkpoint):
                    raise LeaseLost("fencing token lost")

    def stage_outbox(
        self,
        run_id: str,
        token: int,
        *,
        pipeline: str,
        slot: datetime,
        destination: str,
        state: str,
        payload: dict,
        now: datetime,
        ttl_seconds: int,
    ) -> None:
        now = _aware(now)
        slot = _aware(slot)
        expires = now + timedelta(seconds=ttl_seconds)
        with self.db.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT status, fencing_token, checkpoint
                    FROM pipeline_runs
                    WHERE id = %s::uuid
                    FOR UPDATE
                    """,
                    (run_id,),
                )
                locked = cur.fetchone()
                if locked is None or locked[1] != token or locked[0] != "running":
                    raise LeaseLost("fencing token lost")
                self._insert_outbox(cur, pipeline, slot, destination, state, payload)
                checkpoint = _load_json(locked[2]) or {"sources": {}}
                if not self._touch(cur, run_id, token, expires, now, "notify", checkpoint):
                    raise LeaseLost("fencing token lost")

    def read_outbox(self, pipeline: str, slot: datetime, destination: str) -> dict | None:
        slot = _aware(slot)
        with self.db.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT state, attempt, payload
                    FROM notification_outbox
                    WHERE pipeline = %s
                      AND slot = %s
                      AND channel = %s
                      AND destination = %s
                      AND kind = %s
                    """,
                    (pipeline, slot, OUTBOX_CHANNEL, destination, OUTBOX_KIND),
                )
                row = cur.fetchone()
        if row is None:
            return None
        return {
            "attempt": row[1],
            "payload": _load_json(row[2]) or {},
            "state": row[0],
        }

    def claim_outbox(self, pipeline: str, slot: datetime, destination: str) -> dict | None:
        slot = _aware(slot)
        with self.db.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE notification_outbox
                    SET state = 'sending',
                        attempt = attempt + 1
                    WHERE pipeline = %s
                      AND slot = %s
                      AND channel = %s
                      AND destination = %s
                      AND kind = %s
                      AND state = 'held'
                    RETURNING attempt, payload
                    """,
                    (pipeline, slot, OUTBOX_CHANNEL, destination, OUTBOX_KIND),
                )
                row = cur.fetchone()
        if row is None:
            return None
        return {"attempt": row[0], "payload": _load_json(row[1]) or {}}

    def record_outbox(
        self,
        pipeline: str,
        slot: datetime,
        destination: str,
        *,
        state: str,
        reason: str,
        message_id: str = "",
    ) -> bool:
        slot = _aware(slot)
        with self.db.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT payload
                    FROM notification_outbox
                    WHERE pipeline = %s
                      AND slot = %s
                      AND channel = %s
                      AND destination = %s
                      AND kind = %s
                      AND state = 'sending'
                    FOR UPDATE
                    """,
                    (pipeline, slot, OUTBOX_CHANNEL, destination, OUTBOX_KIND),
                )
                row = cur.fetchone()
                if row is None:
                    return False
                payload = _load_json(row[0]) or {}
                payload["reason"] = reason
                if message_id:
                    payload["message_id"] = str(message_id)
                cur.execute(
                    """
                    UPDATE notification_outbox
                    SET state = %s,
                        payload = %s
                    WHERE pipeline = %s
                      AND slot = %s
                      AND channel = %s
                      AND destination = %s
                      AND kind = %s
                      AND state = 'sending'
                    """,
                    (
                        state,
                        Json(payload),
                        pipeline,
                        slot,
                        OUTBOX_CHANNEL,
                        destination,
                        OUTBOX_KIND,
                    ),
                )
                return cur.rowcount == 1

    def finish(
        self,
        run_id: str,
        token: int,
        *,
        pipeline: str,
        slot: datetime,
        status: str,
        summary: dict,
        error_code: str,
        now: datetime,
        outbox_state: str = OUTBOX_STATE,
        outbox_destination: str = OUTBOX_DESTINATION,
        outbox_payload: dict | None = None,
    ) -> None:
        now = _aware(now)
        slot = _aware(slot)
        with self.db.get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE pipeline_runs
                    SET status = %s,
                        stage = 'done',
                        summary = %s,
                        error_code = %s,
                        finished_at = %s,
                        heartbeat_at = %s
                    WHERE id = %s::uuid
                      AND fencing_token = %s
                      AND status = 'running'
                    """,
                    (status, Json(summary), error_code, now, now, run_id, token),
                )
                if cur.rowcount != 1:
                    raise LeaseLost("fencing token lost")
                self._insert_outbox(
                    cur,
                    pipeline,
                    slot,
                    outbox_destination,
                    outbox_state,
                    outbox_payload if outbox_payload is not None else {"reason": ""},
                )

    def read_status(self, run_id: str) -> dict | None:
        try:
            UUID(run_id)
        except (ValueError, TypeError, AttributeError):
            return None
        with self.db.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    """
                    SELECT status, summary
                    FROM pipeline_runs
                    WHERE id = %s::uuid
                    """,
                    (run_id,),
                )
                row = cur.fetchone()
        if row is None:
            return None
        summary = _load_json(row["summary"]) or {}
        return {"status": row["status"], "result": summary.get("result")}

    def _insert_outbox(self, cur, pipeline, slot, destination, state, payload) -> None:
        cur.execute(
            """
            INSERT INTO notification_outbox (
                pipeline, slot, channel, destination, kind,
                state, payload, attempt
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, 0)
            ON CONFLICT (pipeline, slot, channel, destination, kind)
            DO NOTHING
            """,
            (
                pipeline,
                slot,
                OUTBOX_CHANNEL,
                destination,
                OUTBOX_KIND,
                state,
                Json(payload or {}),
            ),
        )

    def _write_source(self, cur, run_id: str, record: dict) -> None:
        cur.execute(
            """
            INSERT INTO pipeline_source_status (
                run_id, source, status, kept, inserted, updated, conflicts,
                expired, aliased, requests, bytes_read, error_code
            )
            VALUES (
                %s::uuid, %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s
            )
            ON CONFLICT (run_id, source) DO UPDATE SET
                status = EXCLUDED.status,
                kept = EXCLUDED.kept,
                inserted = EXCLUDED.inserted,
                updated = EXCLUDED.updated,
                conflicts = EXCLUDED.conflicts,
                expired = EXCLUDED.expired,
                aliased = EXCLUDED.aliased,
                requests = EXCLUDED.requests,
                bytes_read = EXCLUDED.bytes_read,
                error_code = EXCLUDED.error_code
            """,
            (
                run_id,
                record["source"],
                record["status"],
                record["kept"],
                record["inserted"],
                record["updated"],
                record["conflicts"],
                record["expired"],
                record["aliased"],
                record["requests"],
                record["bytes_read"],
                record["error_code"],
            ),
        )

    def _touch(self, cur, run_id, token, expires, now, stage, checkpoint) -> bool:
        cur.execute(
            """
            UPDATE pipeline_runs
            SET lease_expires_at = %s,
                heartbeat_at = %s,
                stage = %s,
                checkpoint = %s
            WHERE id = %s::uuid
              AND fencing_token = %s
              AND status = 'running'
            """,
            (expires, now, stage, Json(checkpoint), run_id, token),
        )
        return cur.rowcount == 1
