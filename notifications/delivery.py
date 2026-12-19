"""Move one outbox row. A timeout is recorded and never posted again."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta

import requests

from storage.pipeline_store import OUTBOX_DESTINATION_CONFIGURED

TERMINAL_STATES = frozenset({"sent", "ambiguous", "suppressed", "failed"})


@dataclass(frozen=True)
class SendResult:
    kind: str
    message_id: str = ""
    retry_after: float = 0
    reason: str = ""


def telegram_ready() -> bool:
    return bool(
        os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        and os.getenv("TELEGRAM_CHAT_ID", "").strip()
    )


def build_sender():
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()

    def send(text: str) -> SendResult:
        return post_telegram(text, token=token, chat_id=chat_id)

    return send


def post_telegram(text: str, *, token: str, chat_id: str, post=None) -> SendResult:
    """POST sendMessage once. Exceptions become a reason code and are not logged."""
    sender = post or requests.post
    try:
        response = sender(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={
                "chat_id": chat_id,
                "disable_web_page_preview": True,
                "parse_mode": "HTML",
                "text": text,
            },
            timeout=15,
        )
    except requests.Timeout:
        return SendResult("ambiguous", reason="timeout")
    except requests.ConnectionError:
        return SendResult("ambiguous", reason="transport")
    except Exception:
        return SendResult("ambiguous", reason="transport")
    return _classify_response(response)


def _classify_response(response) -> SendResult:
    status = getattr(response, "status_code", 0) or 0
    if status == 429:
        return SendResult(
            "retryable",
            retry_after=_retry_after(response),
            reason="rate_limited",
        )
    if status == 408 or status >= 500:
        return SendResult("ambiguous", reason="provider")
    if status >= 400:
        return SendResult("rejected", reason="rejected")
    try:
        data = response.json()
    except Exception:
        return SendResult("ambiguous", reason="provider")
    if not isinstance(data, dict) or data.get("ok") is not True:
        return SendResult("rejected", reason="rejected")
    result = data.get("result") if isinstance(data.get("result"), dict) else {}
    message_id = result.get("message_id")
    if message_id is None:
        return SendResult("ambiguous", reason="provider")
    return SendResult("sent", message_id=str(message_id))


def _retry_after(response) -> float:
    try:
        data = response.json()
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    raw = (data.get("parameters") or {}).get("retry_after", 0)
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return 0.0


def deliver(
    store,
    *,
    pipeline: str,
    slot: datetime,
    destination: str,
    text: str,
    transport,
    clock,
    sleeper,
    deadline: datetime,
) -> dict:
    row = store.read_outbox(pipeline, slot, destination)
    if row is None:
        return _outcome("suppressed", destination, "missing")
    state = row["state"]
    reason = str((row.get("payload") or {}).get("reason") or "")
    if state in TERMINAL_STATES:
        return _outcome(state, destination, reason)
    if state == "sending":
        store.record_outbox(
            pipeline, slot, destination, state="ambiguous", reason="reconcile"
        )
        return _outcome("ambiguous", destination, "reconcile")
    if state != "held":
        return _outcome(state, destination, reason)
    if store.claim_outbox(pipeline, slot, destination) is None:
        current = store.read_outbox(pipeline, slot, destination)
        if current and current["state"] == "sending":
            store.record_outbox(
                pipeline, slot, destination, state="ambiguous", reason="reconcile"
            )
            return _outcome("ambiguous", destination, "reconcile")
        if current is None:
            return _outcome("suppressed", destination, "missing")
        return _outcome(
            current["state"],
            destination,
            str((current.get("payload") or {}).get("reason") or ""),
        )
    result = _invoke(transport, text)
    result = _maybe_retry(result, text, transport, clock, sleeper, deadline)
    return _record(store, pipeline, slot, destination, result)


def _invoke(transport, text: str) -> SendResult:
    try:
        result = transport(text)
    except Exception:
        return SendResult("ambiguous", reason="transport")
    if isinstance(result, SendResult):
        return result
    return SendResult("ambiguous", reason="transport")


def _maybe_retry(result, text, transport, clock, sleeper, deadline) -> SendResult:
    if result.kind != "retryable":
        return result
    wait = result.retry_after
    if wait < 0 or clock() + timedelta(seconds=wait) > deadline:
        return SendResult("rejected", reason="rate_limited")
    sleeper(wait)
    retried = _invoke(transport, text)
    if retried.kind == "retryable":
        return SendResult("rejected", reason="rate_limited")
    return retried


def _record(store, pipeline, slot, destination, result: SendResult) -> dict:
    if result.kind == "sent":
        store.record_outbox(
            pipeline,
            slot,
            destination,
            state="sent",
            reason="",
            message_id=result.message_id,
        )
        return _outcome("sent", destination, "")
    if result.kind == "ambiguous":
        reason = result.reason or "timeout"
        store.record_outbox(
            pipeline, slot, destination, state="ambiguous", reason=reason
        )
        return _outcome("ambiguous", destination, reason)
    reason = result.reason or "rejected"
    store.record_outbox(pipeline, slot, destination, state="failed", reason=reason)
    return _outcome("failed", destination, reason)


def _outcome(state: str, destination: str, reason: str) -> dict:
    return {"destination": destination, "reason": reason, "state": state}


# Imported for callers that should not hardcode the destination string twice.
CONFIGURED_DESTINATION = OUTBOX_DESTINATION_CONFIGURED
