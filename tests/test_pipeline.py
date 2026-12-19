"""Lease, checkpoint, and offline command tests on a disposable database."""

import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier

import pytest
import requests

from notifications.delivery import CONFIGURED_DESTINATION, SendResult, deliver
from pipeline.cli import main
from pipeline.fixtures import fixture_fetcher
from pipeline.runner import (
    FIXTURE_SLOT,
    Runner,
    classify,
    current_slot,
    install_stop_handler,
    live_pilot_fetch,
)
from scrapers.outcome import SourceFetch
from storage.db_client import DBClient
from storage.pipeline_store import LeaseLost, PipelineStore, outbox_sendable
from tests.test_migrations import ROOT, _drop, _psql, _recreate, _require_test_database

UTC = timezone.utc


class Clock:
    def __init__(self, moment):
        self.moment = moment

    def __call__(self):
        return self.moment

    def advance(self, seconds):
        self.moment += timedelta(seconds=seconds)


@pytest.fixture(scope="module")
def day5_url():
    _require_test_database()
    name = "devsignal_mig_day5"
    url = _recreate(name)
    _psql(url, ROOT / "storage" / "schema.sql")
    yield url
    _drop(name)


@pytest.fixture
def store(day5_url):
    client = DBClient(dsn=day5_url, min_connections=1, max_connections=2, connect=False)
    try:
        with client.get_conn() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    TRUNCATE TABLE
                        pipeline_source_status,
                        notification_outbox,
                        pipeline_runs,
                        applications,
                        jobs
                    RESTART IDENTITY CASCADE
                    """
                )
        yield PipelineStore(client)
    finally:
        client.close()


def _count(store, table):
    with store.db.get_conn() as connection:
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT COUNT(*) FROM {table}")
            return cursor.fetchone()[0]


def _job_ids(store):
    with store.db.get_conn() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT id, job_source, source_job_id FROM jobs ORDER BY id")
            return cursor.fetchall()


def _last_json(text):
    found = None
    for line in text.splitlines():
        if line.startswith("{"):
            found = json.loads(line)
    assert found is not None
    return found


def _raw(source_id, url):
    return {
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


def _fetch(name):
    return SourceFetch(
        source=name,
        status="ok",
        jobs=[_raw(name, f"https://example.com/{name}")],
        requests=1,
        bytes_read=20,
        limit_requests=1,
        limit_bytes=1000,
    )


def test_result_classes_and_half_day_slots():
    assert classify(["ok", "empty"]) == "succeeded"
    assert classify(["ok", "timeout"]) == "partial"
    assert classify(["timeout", "failed"]) == "failed"
    assert classify(["empty", "unavailable"]) == "empty"
    assert classify([]) == "failed"
    noon = datetime(2026, 6, 1, 12, tzinfo=UTC)
    morning = datetime(2026, 6, 1, 11, 59, tzinfo=UTC)
    assert current_slot(morning) == datetime(2026, 6, 1, tzinfo=UTC)
    assert current_slot(noon) == noon
    assert outbox_sendable("suppressed") is False
    assert outbox_sendable("held") is True


def test_sigterm_handler_only_sets_the_flag():
    stop = threading.Event()
    previous = signal.getsignal(signal.SIGTERM)
    handler = install_stop_handler(stop)
    try:
        handler(signal.SIGTERM, None)
        assert stop.is_set()
    finally:
        signal.signal(signal.SIGTERM, previous)


def test_same_slot_has_one_leader_and_other_slots_overlap(store):
    now = datetime(2026, 5, 1, 1, tzinfo=UTC)
    slot = datetime(2026, 5, 1, tzinfo=UTC)
    barrier = Barrier(2)

    def claim(owner):
        barrier.wait()
        return store.claim(
            pipeline="pilot",
            slot=slot,
            mode="manual",
            owner=owner,
            now=now,
            ttl_seconds=120,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = sorted(item.outcome for item in pool.map(claim, ["a", "b"]))
    assert outcomes == ["acquired", "busy"]

    later = datetime(2026, 5, 1, 12, tzinfo=UTC)
    other = store.claim(
        pipeline="pilot",
        slot=later,
        mode="scheduled",
        owner="c",
        now=now,
        ttl_seconds=120,
    )
    assert other.outcome == "acquired"
    with store.db.get_conn() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM pipeline_runs WHERE status = 'running'")
            assert cursor.fetchone()[0] == 2


def test_manual_and_scheduled_share_one_slot(store):
    now = datetime(2026, 5, 2, 3, tzinfo=UTC)
    slot = current_slot(now)
    first = store.claim(
        pipeline="pilot", slot=slot, mode="scheduled", owner="sched", now=now, ttl_seconds=120
    )
    second = store.claim(
        pipeline="pilot", slot=slot, mode="manual", owner="hand", now=now, ttl_seconds=120
    )
    assert first.outcome == "acquired"
    assert second.outcome == "busy"


def test_lost_token_cannot_commit(store):
    now = datetime(2026, 5, 3, tzinfo=UTC)
    claim = store.claim(
        pipeline="pilot",
        slot=now,
        mode="fixture",
        owner="leader",
        now=now,
        ttl_seconds=120,
    )
    with store.db.get_conn() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE pipeline_runs
                SET fencing_token = fencing_token + 1
                WHERE id = %s::uuid
                """,
                (claim.run_id,),
            )
    fetch = SourceFetch(source="RemoteOK", status="ok", jobs=[_raw("lost", "https://example.com/lost")])
    with pytest.raises(LeaseLost):
        store.commit_fetch(claim.run_id, claim.token, fetch, now, 120)
    assert _count(store, "jobs") == 0
    assert _count(store, "pipeline_source_status") == 0


def test_stale_lease_resumes_and_attempt_four_is_rejected(store):
    clock = Clock(datetime(2026, 5, 4, tzinfo=UTC))
    slot = datetime(2026, 5, 4, tzinfo=UTC)
    first = store.claim(
        pipeline="pilot", slot=slot, mode="manual", owner="a", now=clock(), ttl_seconds=120
    )
    clock.advance(121)
    second = store.claim(
        pipeline="pilot", slot=slot, mode="manual", owner="b", now=clock(), ttl_seconds=120
    )
    assert second.outcome == "acquired"
    assert second.token == first.token + 1
    assert second.attempt == 2
    past = clock() - timedelta(seconds=5)
    with store.db.get_conn() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE pipeline_runs
                SET attempt = 3, lease_expires_at = %s
                WHERE id = %s::uuid
                """,
                (past, second.run_id),
            )
    clock.advance(1)
    rejected = store.claim(
        pipeline="pilot",
        slot=slot,
        mode="manual",
        owner="c",
        now=clock(),
        ttl_seconds=120,
        resume=True,
    )
    assert rejected.outcome == "attempt_budget"
    assert rejected.attempt == 3
    assert rejected.token == second.token


def test_interrupted_run_requires_explicit_resume(store):
    now = datetime(2026, 5, 5, tzinfo=UTC)
    slot = datetime(2026, 5, 5, tzinfo=UTC)
    claim = store.claim(
        pipeline="pilot", slot=slot, mode="manual", owner="a", now=now, ttl_seconds=120
    )
    assert store.mark_interrupted(claim.run_id, claim.token, {"result": "interrupted"}, now)
    waiting = store.claim(
        pipeline="pilot", slot=slot, mode="manual", owner="b", now=now, ttl_seconds=120
    )
    assert waiting.outcome == "needs_resume"
    assert waiting.token == claim.token
    resumed = store.claim(
        pipeline="pilot",
        slot=slot,
        mode="manual",
        owner="b",
        now=now,
        ttl_seconds=120,
        resume=True,
    )
    assert resumed.outcome == "acquired"
    assert resumed.token == claim.token + 1


def test_terminal_resume_does_not_add_another_outbox(store):
    now = datetime(2026, 5, 6, tzinfo=UTC)
    slot = datetime(2026, 5, 6, tzinfo=UTC)
    claim = store.claim(
        pipeline="pilot", slot=slot, mode="fixture", owner="a", now=now, ttl_seconds=120
    )
    summary = {"notify": False, "result": "empty", "sources": []}
    store.finish(
        claim.run_id,
        claim.token,
        pipeline="pilot",
        slot=slot,
        status="empty",
        summary=summary,
        error_code="",
        now=now,
    )
    with pytest.raises(LeaseLost):
        store.finish(
            claim.run_id,
            claim.token,
            pipeline="pilot",
            slot=slot,
            status="empty",
            summary=summary,
            error_code="",
            now=now,
        )
    again = store.claim(
        pipeline="pilot",
        slot=slot,
        mode="fixture",
        owner="b",
        now=now,
        ttl_seconds=120,
        resume=True,
    )
    assert again.outcome == "skipped"
    assert again.token == claim.token
    assert _count(store, "notification_outbox") == 1


def test_run_budget_does_not_fetch(store):
    calls = []
    clock = Clock(datetime(2026, 5, 7, tzinfo=UTC))

    def fetcher(name):
        calls.append(name)
        return _fetch(name)

    code, summary = Runner(
        store, fetcher, clock=clock, owner="budget", run_budget=0
    ).execute(pipeline="pilot", slot=clock(), mode="manual", resume=False)
    assert code == 0
    assert summary["result"] == "failed"
    assert calls == []
    assert [source["error_code"] for source in summary["sources"]] == ["run_budget", "run_budget"]
    assert _count(store, "jobs") == 0


def test_source_budget_discards_a_late_fetch(store):
    clock = Clock(datetime(2026, 5, 8, tzinfo=UTC))

    def fetcher(name):
        clock.advance(91)
        return _fetch(name)

    code, summary = Runner(
        store, fetcher, clock=clock, owner="slow", source_budget=90
    ).execute(pipeline="pilot", slot=clock(), mode="manual", resume=False)
    assert code == 0
    assert summary["result"] == "failed"
    assert {source["error_code"] for source in summary["sources"]} == {"source_budget"}
    assert _count(store, "jobs") == 0


def test_wall_clock_budget_does_not_keep_a_blocked_fetch(store):
    release = threading.Event()

    def fetcher(name):
        release.wait(2)
        return _fetch(name)

    try:
        code, summary = Runner(
            store, fetcher, owner="wall", source_budget=0.05
        ).execute(
            pipeline="pilot",
            slot=datetime(2026, 5, 9, tzinfo=UTC),
            mode="manual",
            resume=False,
        )
    finally:
        release.set()
    assert code == 0
    assert summary["result"] == "failed"
    assert _count(store, "jobs") == 0


def test_stop_then_resume_keeps_the_first_job_and_one_outbox(store):
    calls = []

    def fetcher(name):
        calls.append(name)
        return _fetch(name)

    def stop_after_first(name, stop):
        if name == "RemoteOK":
            stop.set()

    slot = datetime(2026, 5, 10, tzinfo=UTC)
    first_runner = Runner(store, fetcher, owner="first", after_source=stop_after_first)
    code, stopped = first_runner.execute(
        pipeline="pilot", slot=slot, mode="fixture", resume=False
    )
    assert code == 0
    assert stopped["result"] == "interrupted"
    assert "outbox" not in stopped
    assert _count(store, "notification_outbox") == 0
    first_ids = _job_ids(store)
    assert len(first_ids) == 1
    assert calls == ["RemoteOK"]

    code, resumed = Runner(store, fetcher, owner="second").execute(
        pipeline="pilot", slot=slot, mode="fixture", resume=True
    )
    assert code == 0
    assert resumed["result"] == "succeeded"
    assert resumed["outbox"]["state"] == "suppressed"
    assert calls == ["RemoteOK", "WeWorkRemotely"]
    ids = _job_ids(store)
    assert ids[0] == first_ids[0]
    assert len(ids) == 2
    assert _count(store, "notification_outbox") == 1

    code, repeat = Runner(store, fetcher, owner="third").execute(
        pipeline="pilot", slot=slot, mode="fixture", resume=True
    )
    assert code == 0
    assert repeat["claim"] == "skipped"
    assert calls == ["RemoteOK", "WeWorkRemotely"]
    assert _job_ids(store) == ids
    assert _count(store, "notification_outbox") == 1
    assert outbox_sendable(resumed["outbox"]["state"]) is False


def test_fixture_cases_do_not_open_a_socket(store, monkeypatch):
    def explode(*args, **kwargs):
        raise AssertionError("network")

    monkeypatch.setattr(requests.sessions.Session, "request", explode)
    monkeypatch.setattr(socket, "create_connection", explode)
    expected = {"empty": "empty", "partial": "partial", "failed": "failed"}
    for day, case in enumerate(expected, start=1):
        code, summary = Runner(
            store, fixture_fetcher(case), owner=case
        ).execute(
            pipeline="pilot",
            slot=datetime(2026, 6, day, tzinfo=UTC),
            mode="fixture",
            resume=False,
        )
        assert code == 0
        assert summary["result"] == expected[case]
        assert summary["notify"] is False
    assert _count(store, "jobs") == 1


def test_live_roster_stays_offline(store, monkeypatch):
    def explode(*args, **kwargs):
        raise AssertionError("network")

    monkeypatch.setattr(requests.sessions.Session, "request", explode)
    monkeypatch.setattr(socket, "create_connection", explode)
    code, summary = Runner(store, live_pilot_fetch, owner="live").execute(
        pipeline="pilot",
        slot=datetime(2026, 6, 20, tzinfo=UTC),
        mode="scheduled",
        resume=False,
    )
    assert code == 0
    assert summary["result"] == "empty"
    assert summary["error_code"] == "live_disabled"
    assert [source["status"] for source in summary["sources"]] == ["unavailable", "unavailable"]
    assert _count(store, "jobs") == 0


def test_fixture_command_is_deterministic(store, capsys):
    runner = Runner(store, fixture_fetcher("ok"), owner="cli")
    code = main(["run", "--fixture", "--no-notify"], runner=runner)
    first = _last_json(capsys.readouterr().out)
    assert code == 0
    assert first["claim"] == "acquired"
    assert first["result"] == "succeeded"
    assert first["slot"] == "2026-01-01T00:00:00Z"
    assert first["notify"] is False
    assert first["outbox"]["state"] == "suppressed"
    assert first["scores"]["requests"] == 0
    ids = _job_ids(store)
    assert ids
    code = main(["run", "--fixture", "--no-notify"], runner=runner)
    second = _last_json(capsys.readouterr().out)
    assert code == 0
    assert second["claim"] == "skipped"
    assert second["result"] == first["result"]
    assert second["sources"] == first["sources"]
    assert _job_ids(store) == ids
    assert _count(store, "notification_outbox") == 1


def test_command_refuses_to_send_and_legacy_entry_points_stay_idle():
    code = main(["run"])
    assert code == 2
    assert main(["run", "--notify", "--no-notify"]) == 2
    env = os.environ.copy()
    env.pop("DEVSIGNAL_LEGACY_PIPELINE", None)
    root = Path(ROOT)
    commands = [
        [sys.executable, "-m", "pipeline", "run"],
        [sys.executable, "run_scraper.py"],
        [sys.executable, "run_scorer.py"],
        [sys.executable, "scheduler.py"],
        [sys.executable, "api/pipeline_server.py"],
        ["bash", "run_pipeline.sh"],
    ]
    expected = [2, 64, 64, 64, 64, 64]
    for command, status in zip(commands, expected):
        completed = subprocess.run(
            command,
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert completed.returncode == status, completed.stderr
        if status == 64:
            assert "Legacy pipeline is standby" in completed.stderr
        else:
            assert "no-notify" in completed.stderr
            assert completed.stdout == ""


def test_worker_does_not_spawn_a_process(monkeypatch):
    monkeypatch.delenv("DEVSIGNAL_LEGACY_PIPELINE", raising=False)

    def explode(*args, **kwargs):
        raise AssertionError("subprocess")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", explode)
    from api.worker import run_pipeline, run_scorer_only

    assert asyncio.run(run_pipeline({"job_id": "pipeline_singleton"})) == {"status": "standby"}
    assert asyncio.run(run_scorer_only({})) == {"status": "standby"}


def test_pipeline_package_does_not_import_parked_work():
    allowed = {
        "__init__.py",
        "base_scraper.py",
        "listing.py",
        "outcome.py",
        "remoteok_scraper.py",
        "roster.py",
        "weworkremotely_scraper.py",
    }
    banned = [
        path.stem
        for path in (ROOT / "scrapers").glob("*.py")
        if path.name not in allowed
    ]
    banned.extend(["telegram_bot", "run_scorer", "run_enricher"])
    for path in (ROOT / "pipeline").glob("*.py"):
        text = path.read_text()
        for name in banned:
            assert name not in text, f"{path.name} mentions {name}"


def _notify_runner(store, transport, clock, **kwargs):
    return Runner(
        store,
        fixture_fetcher("ok"),
        clock=clock,
        owner="notify",
        notify=True,
        notify_ready=lambda: True,
        sender=transport,
        sleeper=kwargs.get("sleeper") or (lambda seconds: None),
        **{key: value for key, value in kwargs.items() if key != "sleeper"},
    )


def test_notify_sends_one_digest_and_keeps_the_draft_out_of_it(store):
    calls = []

    def transport(text):
        calls.append(text)
        return SendResult("sent", message_id="42")

    slot = datetime(2026, 7, 2, tzinfo=UTC)
    runner = _notify_runner(store, transport, Clock(slot))
    code, summary = runner.execute(pipeline="pilot", slot=slot, mode="fixture", resume=False)
    assert code == 0
    assert summary["outbox"]["state"] == "sent"
    assert summary["outbox"]["destination"] == "configured"
    assert summary["delivery"]["state"] == "sent"
    assert len(calls) == 1
    assert "Review before sending" not in calls[0]
    assert "@" not in calls[0]
    with store.db.get_conn() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT draft_text, email, draft_status, outreach_message, score_explanation
                FROM jobs
                """
            )
            rows = cursor.fetchall()
    assert any(
        status == "reviewable" and "Review before sending" in (text or "")
        for text, email, status, outreach, explanation in rows
    )
    assert all(not email and not outreach for text, email, status, outreach, explanation in rows)
    assert all(
        explanation and explanation != text
        for text, email, status, outreach, explanation in rows
        if status == "reviewable"
    )
    code, again = runner.execute(pipeline="pilot", slot=slot, mode="fixture", resume=True)
    assert code == 0
    assert again["claim"] == "skipped"
    assert len(calls) == 1
    assert _count(store, "notification_outbox") == 1
    again_delivery = deliver(
        store,
        pipeline="pilot",
        slot=slot,
        destination=CONFIGURED_DESTINATION,
        text="again",
        transport=transport,
        clock=Clock(slot),
        sleeper=lambda seconds: None,
        deadline=slot + timedelta(seconds=30),
    )
    assert again_delivery["state"] == "sent"
    assert len(calls) == 1


def test_notify_retries_a_rate_limit_inside_the_window(store):
    calls = []
    clock = Clock(datetime(2026, 7, 3, tzinfo=UTC))
    replies = [
        SendResult("retryable", retry_after=1, reason="rate_limited"),
        SendResult("sent", message_id="7"),
    ]

    def transport(text):
        calls.append(text)
        return replies.pop(0)

    def sleeper(seconds):
        clock.advance(seconds)

    slot = datetime(2026, 7, 3, tzinfo=UTC)
    code, summary = _notify_runner(store, transport, clock, sleeper=sleeper).execute(
        pipeline="pilot", slot=slot, mode="fixture", resume=False
    )
    assert code == 0
    assert len(calls) == 2
    assert summary["outbox"]["state"] == "sent"
    assert _count(store, "notification_outbox") == 1


def test_timeout_is_ambiguous_and_a_later_send_does_not_post(store):
    calls = []

    def transport(text):
        calls.append(text)
        return SendResult("ambiguous", reason="timeout")

    slot = datetime(2026, 7, 4, tzinfo=UTC)
    code, summary = _notify_runner(store, transport, Clock(slot)).execute(
        pipeline="pilot", slot=slot, mode="fixture", resume=False
    )
    assert code == 0
    assert summary["delivery"] == {"reason": "timeout", "state": "ambiguous"}
    assert len(calls) == 1
    second = deliver(
        store,
        pipeline="pilot",
        slot=slot,
        destination=CONFIGURED_DESTINATION,
        text="retry",
        transport=transport,
        clock=Clock(slot),
        sleeper=lambda seconds: None,
        deadline=slot + timedelta(seconds=30),
    )
    assert second["state"] == "ambiguous"
    assert len(calls) == 1


def test_a_sending_row_is_reconciled_without_a_post(store):
    calls = []
    slot = datetime(2026, 7, 5, tzinfo=UTC)
    with store.db.get_conn() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO notification_outbox (
                    pipeline, slot, channel, destination, kind, state, payload
                )
                VALUES ('pilot', %s, 'telegram', 'configured', 'digest', 'sending', '{}')
                """,
                (slot,),
            )

    outcome = deliver(
        store,
        pipeline="pilot",
        slot=slot,
        destination=CONFIGURED_DESTINATION,
        text="late",
        transport=lambda text: calls.append(text),
        clock=Clock(slot),
        sleeper=lambda seconds: None,
        deadline=slot + timedelta(seconds=30),
    )
    assert outcome["state"] == "ambiguous"
    assert outcome["reason"] == "reconcile"
    assert calls == []


def test_notify_without_a_destination_stays_suppressed(store):
    calls = []
    slot = datetime(2026, 7, 6, tzinfo=UTC)
    runner = Runner(
        store,
        fixture_fetcher("ok"),
        clock=Clock(slot),
        owner="quiet",
        notify=True,
        notify_ready=lambda: False,
        sender=lambda text: calls.append(text),
    )
    code, summary = runner.execute(pipeline="pilot", slot=slot, mode="fixture", resume=False)
    assert code == 0
    assert calls == []
    assert summary["outbox"] == {
        "channel": "telegram",
        "destination": "none",
        "kind": "digest",
        "state": "suppressed",
    }
    assert summary["delivery"]["reason"] == "not_configured"


def test_fixture_slot_constant_is_the_repeated_command_slot():
    assert FIXTURE_SLOT == datetime(2026, 1, 1, tzinfo=UTC)
