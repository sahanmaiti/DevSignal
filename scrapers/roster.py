"""Allowlist for pilot discovery.

Live fetch stays off until the operator records approval in the source notes.
Parked adapters are not listed here and are not constructed by the runner.
"""

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class SourceSpec:
    name: str
    live: bool
    pilot: bool
    max_requests: int
    timeout_seconds: float
    max_body_bytes: int
    attribution: str
    posted_at_field: str
    expires_absent: bool
    urls: tuple[str, ...]
    adapter: Callable[[], object] | None


def _remoteok():
    from scrapers.remoteok_scraper import RemoteOKScraper

    return RemoteOKScraper()


def _weworkremotely():
    from scrapers.weworkremotely_scraper import WeWorkRemotelyScraper

    return WeWorkRemotelyScraper()


BODY_CAP = 1_000_000
TIMEOUT_SECONDS = 15

ROSTER: tuple[SourceSpec, ...] = (
    SourceSpec(
        name="RemoteOK",
        live=False,
        pilot=True,
        max_requests=1,
        timeout_seconds=TIMEOUT_SECONDS,
        max_body_bytes=BODY_CAP,
        attribution="Keep the RemoteOK posting URL with the listing.",
        posted_at_field="date",
        expires_absent=False,
        urls=("https://remoteok.com/api",),
        adapter=_remoteok,
    ),
    SourceSpec(
        name="WeWorkRemotely",
        live=False,
        pilot=True,
        max_requests=2,
        timeout_seconds=TIMEOUT_SECONDS,
        max_body_bytes=BODY_CAP,
        attribution="Keep the We Work Remotely item link with the listing.",
        posted_at_field="published",
        expires_absent=False,
        urls=(
            "https://weworkremotely.com/categories/remote-programming-jobs.rss",
            "https://weworkremotely.com/categories/remote-full-stack-programming-jobs.rss",
        ),
        adapter=_weworkremotely,
    ),
    SourceSpec(
        name="FixtureBoard",
        live=False,
        pilot=False,
        max_requests=1,
        timeout_seconds=TIMEOUT_SECONDS,
        max_body_bytes=BODY_CAP,
        attribution="Test double for expiry. Not a publisher feed.",
        posted_at_field="",
        expires_absent=True,
        urls=(),
        adapter=None,
    ),
)

ROSTER_BY_NAME = {spec.name: spec for spec in ROSTER}


def spec_for(name: str) -> SourceSpec:
    try:
        return ROSTER_BY_NAME[name]
    except KeyError as exc:
        raise KeyError(f"Source {name} is not on the roster") from exc


def pilot_specs() -> list[SourceSpec]:
    return [spec for spec in ROSTER if spec.pilot]
