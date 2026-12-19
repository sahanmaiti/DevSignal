"""Standby switch for the old shell, scheduler, worker, and scraper."""

from __future__ import annotations

import os
import sys

LEGACY_ENV = "DEVSIGNAL_LEGACY_PIPELINE"
LEGACY_MESSAGE = (
    "Legacy pipeline is standby. Set DEVSIGNAL_LEGACY_PIPELINE=1 to run it."
)


def legacy_enabled() -> bool:
    return os.environ.get(LEGACY_ENV) == "1"


def refuse_legacy(name: str) -> None:
    if legacy_enabled():
        return
    print(f"{name}: {LEGACY_MESSAGE}", file=sys.stderr)
    raise SystemExit(64)


def standby_result() -> dict | None:
    if legacy_enabled():
        return None
    return {"status": "standby"}
