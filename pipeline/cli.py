"""Pilot command. Pass --notify to send one digest, or --no-notify to keep it suppressed."""

from __future__ import annotations

import argparse
import json
import signal
import sys
from datetime import datetime, timezone

from pipeline.runner import (
    FIXTURE_SLOT,
    Runner,
    current_slot,
    install_stop_handler,
    live_pilot_fetch,
    parse_slot,
)


def main(argv=None, runner: Runner | None = None) -> int:
    args = _parse(argv)
    if args.notify and args.no_notify:
        print(
            "Refusing to run with both --notify and --no-notify.",
            file=sys.stderr,
        )
        return 2
    if not args.no_notify and not args.notify:
        print(
            "Refusing to run without --no-notify. This command does not send.",
            file=sys.stderr,
        )
        return 2
    if args.fixture_case != "ok":
        args.fixture = True
    if args.fixture and args.mode not in (None, "fixture"):
        print("A fixture run cannot use another mode.", file=sys.stderr)
        return 2
    try:
        slot = _slot(args)
    except ValueError:
        print("Slot must be an ISO-8601 UTC timestamp.", file=sys.stderr)
        return 2
    mode = "fixture" if args.fixture else (args.mode or "scheduled")
    active = runner or _runner(args)
    previous = signal.getsignal(signal.SIGTERM)
    install_stop_handler(active.stop)
    try:
        code, summary = active.execute(
            pipeline=args.pipeline,
            slot=slot,
            mode=mode,
            resume=args.resume,
        )
    finally:
        signal.signal(signal.SIGTERM, previous)
    print(json.dumps(summary, sort_keys=True), flush=True)
    return code


def _parse(argv):
    parser = argparse.ArgumentParser(prog="pipeline")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("--fixture", action="store_true")
    run.add_argument("--notify", action="store_true")
    run.add_argument(
        "--fixture-case",
        default="ok",
        choices=["ok", "empty", "partial", "failed"],
    )
    run.add_argument("--no-notify", action="store_true")
    run.add_argument("--mode", choices=["fixture", "manual", "scheduled"])
    run.add_argument("--slot", default=None)
    run.add_argument("--resume", action="store_true")
    run.add_argument("--pipeline", default="pilot")
    return parser.parse_args(argv)


def _slot(args) -> datetime:
    if args.slot:
        return parse_slot(args.slot)
    if args.fixture or args.fixture_case != "ok":
        return FIXTURE_SLOT
    return current_slot(datetime.now(timezone.utc))


def _runner(args) -> Runner:
    from storage.db_client import DBClient
    from storage.pipeline_store import PipelineStore

    store = PipelineStore(DBClient(connect=False))
    if args.fixture or args.fixture_case != "ok":
        from pipeline.fixtures import fixture_fetcher

        fetcher = fixture_fetcher(args.fixture_case)
    else:
        fetcher = live_pilot_fetch
    from notifications.delivery import build_sender, telegram_ready
    from pipeline.scoring import build_scorer

    return Runner(
        store,
        fetcher,
        notify=args.notify,
        scorer=build_scorer(),
        sender=build_sender(),
        notify_ready=telegram_ready,
    )
