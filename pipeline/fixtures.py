"""Offline pilot fixtures. Transports replace the network."""

from __future__ import annotations

from pathlib import Path

import requests

from scrapers.outcome import SourceFetch
from scrapers.remoteok_scraper import RemoteOKScraper
from scrapers.weworkremotely_scraper import WeWorkRemotelyScraper

ROOT = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "sources"
CASES = ("ok", "empty", "partial", "failed")


class _Response:
    def __init__(self, body: bytes):
        self.status_code = 200
        self._body = body
        self.headers = {}

    def iter_content(self, chunk_size=65536):
        yield self._body

    def close(self):
        return None


class _Sequence:
    def __init__(self, items):
        self.items = list(items)

    def __call__(self, url, timeout):
        item = self.items.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def _body(name: str) -> bytes:
    return (ROOT / name).read_bytes()


def fixture_fetcher(case: str):
    """Return a fetcher for one offline case. It does not open a socket."""

    if case not in CASES:
        raise ValueError(f"Unknown fixture case {case}")

    def fetch(name: str) -> SourceFetch:
        if name == "RemoteOK":
            if case == "failed":
                transport = _Sequence([requests.exceptions.Timeout()])
            elif case == "empty":
                transport = _Sequence([_Response(_body("remoteok_empty.json"))])
            else:
                transport = _Sequence([_Response(_body("remoteok_ok.json"))])
            return RemoteOKScraper(transport=transport).collect(live=True)
        if name == "WeWorkRemotely":
            if case in {"failed", "partial"}:
                transport = _Sequence(
                    [requests.exceptions.Timeout(), requests.exceptions.Timeout()]
                )
            else:
                filename = "wwr_empty.xml" if case == "empty" else "wwr_ok.xml"
                body = _body(filename)
                transport = _Sequence([_Response(body), _Response(body)])
            return WeWorkRemotelyScraper(transport=transport).collect(live=True)
        raise KeyError(name)

    return fetch
