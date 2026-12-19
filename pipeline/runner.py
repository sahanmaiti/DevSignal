"""One pilot run: claim a slot, load each source, then record the outcome."""

from __future__ import annotations

import os
import signal
import threading
import time
from datetime import datetime, timedelta, timezone

from scrapers.outcome import SourceFetch
from scrapers.roster import pilot_specs, spec_for
from storage.pipeline_store import LeaseLost

FIXTURE_SLOT = datetime(2026, 1, 1, tzinfo=timezone.utc)
SOURCE_BUDGET_SECONDS = 90
RUN_BUDGET_SECONDS = 300
NEUTRAL_STATUSES = {"ok", "empty", "unavailable"}


def current_slot(now: datetime) -> datetime:
    """UTC midnight or noon containing now. Manual and scheduled runs share it."""
    moment = now.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    hour = 0 if moment.hour < 12 else 12
    return moment.replace(hour=hour)


def format_slot(moment: datetime) -> str:
    moment = moment.astimezone(timezone.utc).replace(microsecond=0)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_slot(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def classify(statuses: list[str]) -> str:
    if not statuses:
        return "failed"
    failed = [status for status in statuses if status not in NEUTRAL_STATUSES]
    succeeded = [status for status in statuses if status == "ok"]
    if failed and succeeded:
        return "partial"
    if failed:
        return "failed"
    if not succeeded:
        return "empty"
    return "succeeded"


def run_error_code(result: str, sources: list[dict]) -> str:
    if result == "succeeded":
        return ""
    codes = []
    for source in sources:
        code = source.get("error_code") or ""
        if code and code not in codes:
            codes.append(code)
    return ",".join(codes)


def install_stop_handler(stop: threading.Event):
    """SIGTERM only sets the flag. The current source transaction is left alone."""

    def handler(signum, frame):
        stop.set()

    signal.signal(signal.SIGTERM, handler)
    return handler


def live_pilot_fetch(name: str) -> SourceFetch:
    spec = spec_for(name)
    if spec.adapter is None or not spec.pilot:
        raise KeyError(name)
    return spec.adapter().collect()


def _call_bounded(fn, budget: float):
    if budget <= 0:
        return None
    box: dict = {}

    def target():
        try:
            box["value"] = fn()
        except BaseException as exc:
            box["error"] = exc

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(budget)
    if thread.is_alive():
        return None
    if "error" in box:
        raise box["error"]
    return box.get("value")


class Runner:
    def __init__(
        self,
        store,
        fetcher,
        *,
        clock=None,
        owner: str | None = None,
        ttl_seconds: int = 120,
        source_budget: float = SOURCE_BUDGET_SECONDS,
        run_budget: float = RUN_BUDGET_SECONDS,
        stop: threading.Event | None = None,
        after_source=None,
        notify: bool = False,
        scorer=None,
        sender=None,
        notify_ready=None,
        sleeper=None,
    ):
        self.store = store
        self.fetcher = fetcher
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.owner = owner or str(os.getpid())
        self.ttl_seconds = ttl_seconds
        self.source_budget = source_budget
        self.run_budget = run_budget
        self.stop = stop or threading.Event()
        self.after_source = after_source
        self.notify = notify
        self.scorer = scorer
        self.sender = sender
        self.notify_ready = notify_ready or (lambda: False)
        self.sleeper = sleeper or time.sleep

    def execute(
        self,
        *,
        pipeline: str,
        slot: datetime,
        mode: str,
        resume: bool,
    ) -> tuple[int, dict]:
        claim = self.store.claim(
            pipeline=pipeline,
            slot=slot,
            mode=mode,
            owner=self.owner,
            now=self.clock(),
            ttl_seconds=self.ttl_seconds,
            resume=resume,
        )
        if claim.outcome == "skipped":
            stored = claim.summary or _shell(pipeline, slot, mode, claim.status or "skipped", "skipped")
            return 0, _present(stored, "skipped")
        if claim.outcome in {"busy", "needs_resume", "attempt_budget"}:
            result = {
                "busy": "running",
                "needs_resume": "interrupted",
                "attempt_budget": claim.status or "running",
            }[claim.outcome]
            return 1, _shell(pipeline, slot, mode, result, claim.outcome)

        done = ((claim.checkpoint or {}).get("sources")) or {}
        saved = {}
        if any(state == "loaded" for state in done.values()):
            saved = self.store.source_statuses(claim.run_id)
        records = []
        deadline = self.clock() + timedelta(seconds=self.run_budget)
        stopped = False
        for spec in pilot_specs():
            if self.stop.is_set():
                stopped = True
                break
            if done.get(spec.name) == "loaded" and spec.name in saved:
                records.append(saved[spec.name])
                continue
            if self.clock() >= deadline:
                fetch = SourceFetch(source=spec.name, status="timeout", error_code="run_budget")
            else:
                fetch = self._fetch(spec.name)
            try:
                record = self.store.commit_fetch(
                    claim.run_id,
                    claim.token,
                    fetch,
                    self.clock(),
                    self.ttl_seconds,
                )
            except LeaseLost:
                return 1, _shell(pipeline, slot, mode, "running", "lost")
            records.append(record)
            if self.after_source is not None:
                self.after_source(spec.name, self.stop)
        if stopped:
            summary = _summary(pipeline, slot, mode, "interrupted", "stopped", records, False)
            held = self.store.mark_interrupted(
                claim.run_id, claim.token, summary, self.clock()
            )
            if not held:
                return 1, _shell(pipeline, slot, mode, "running", "lost")
            return 0, _present(summary, "acquired")

        try:
            counts, listings = self._score(claim.run_id, claim.token, deadline)
            delivery, payload = self._deliver(pipeline, slot, claim, listings, deadline)
        except LeaseLost:
            return 1, _shell(pipeline, slot, mode, "running", "lost")
        result = classify([record["status"] for record in records])
        error_code = run_error_code(result, records)
        summary = _summary(
            pipeline,
            slot,
            mode,
            result,
            error_code,
            records,
            True,
            notify=self.notify,
            scores=counts,
            delivery=delivery,
        )
        try:
            self.store.finish(
                claim.run_id,
                claim.token,
                pipeline=pipeline,
                slot=slot,
                status=result,
                summary=summary,
                error_code=error_code,
                now=self.clock(),
                outbox_state=delivery["state"],
                outbox_destination=delivery["destination"],
                outbox_payload=payload,
            )
        except LeaseLost:
            return 1, _shell(pipeline, slot, mode, "running", "lost")
        return 0, _present(summary, "acquired")

    def _score(self, run_id: str, token: int, deadline):
        from ai.scorer import OpportunityScorer
        from pipeline.scoring import score_claimed_jobs

        scorer = self.scorer if self.scorer is not None else OpportunityScorer()
        return score_claimed_jobs(
            self.store,
            run_id,
            token,
            scorer=scorer,
            clock=self.clock,
            deadline=deadline,
            ttl_seconds=self.ttl_seconds,
            sleeper=self.sleeper,
        )

    def _deliver(self, pipeline, slot, claim, listings, deadline):
        from notifications.delivery import CONFIGURED_DESTINATION, deliver
        from notifications.digest import format_pilot_digest

        listing_ids = [row["id"] for row in listings]
        if not self.notify:
            return (
                {"destination": "none", "reason": "", "state": "suppressed"},
                {"listings": listing_ids, "reason": ""},
            )
        if not self.notify_ready():
            return (
                {"destination": "none", "reason": "not_configured", "state": "suppressed"},
                {"listings": listing_ids, "reason": "not_configured"},
            )
        text = format_pilot_digest(listings)
        payload = {"listings": listing_ids, "reason": ""}
        self.store.stage_outbox(
            claim.run_id,
            claim.token,
            pipeline=pipeline,
            slot=slot,
            destination=CONFIGURED_DESTINATION,
            state="held",
            payload=payload,
            now=self.clock(),
            ttl_seconds=self.ttl_seconds,
        )
        outcome = deliver(
            self.store,
            pipeline=pipeline,
            slot=slot,
            destination=CONFIGURED_DESTINATION,
            text=text,
            transport=self.sender,
            clock=self.clock,
            sleeper=self.sleeper,
            deadline=deadline,
        )
        stored = dict(payload)
        stored["reason"] = outcome["reason"]
        return outcome, stored

    def _fetch(self, name: str) -> SourceFetch:
        started = self.clock()
        try:
            value = _call_bounded(lambda: self.fetcher(name), self.source_budget)
        except Exception:
            return SourceFetch(source=name, status="failed", error_code="source_error")
        elapsed = self.clock() - started
        if value is None or elapsed > timedelta(seconds=self.source_budget):
            return SourceFetch(source=name, status="timeout", error_code="source_budget")
        if not isinstance(value, SourceFetch):
            return SourceFetch(source=name, status="failed", error_code="source_error")
        return value


def _summary(
    pipeline,
    slot,
    mode,
    result,
    error_code,
    records,
    include_outbox: bool,
    *,
    notify: bool = False,
    scores: dict | None = None,
    delivery: dict | None = None,
) -> dict:
    body = {
        "error_code": error_code,
        "mode": mode,
        "notify": notify,
        "pipeline": pipeline,
        "result": result,
        "slot": format_slot(slot),
        "sources": [_public_source(record) for record in records],
    }
    if include_outbox:
        current = delivery or {
            "destination": "none",
            "reason": "",
            "state": "suppressed",
        }
        body["delivery"] = {"reason": current.get("reason") or "", "state": current["state"]}
        body["outbox"] = {
            "channel": "telegram",
            "destination": current["destination"],
            "kind": "digest",
            "state": current["state"],
        }
        body["scores"] = scores or {
            "heuristic": 0,
            "invalid_output": 0,
            "model": 0,
            "provider_error": 0,
            "replayed": 0,
            "requests": 0,
        }
    return body


def _public_source(record: dict) -> dict:
    return {
        "aliased": record["aliased"],
        "bytes_read": record["bytes_read"],
        "conflicts": record["conflicts"],
        "error_code": record["error_code"],
        "expired": record["expired"],
        "inserted": record["inserted"],
        "kept": record["kept"],
        "requests": record["requests"],
        "source": record["source"],
        "status": record["status"],
        "updated": record["updated"],
    }


def _present(summary: dict, claim: str) -> dict:
    body = dict(summary)
    body["claim"] = claim
    return body


def _shell(pipeline: str, slot: datetime, mode: str, result: str, claim: str) -> dict:
    return {
        "claim": claim,
        "mode": mode,
        "notify": False,
        "pipeline": pipeline,
        "result": result,
        "slot": format_slot(slot),
    }
