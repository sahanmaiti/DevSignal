#!/usr/bin/env python3
"""Check a running DevSignal API from the outside. Needs only the standard library.

    DEVSIGNAL_API_KEY=ds_... python3 scripts/check_api.py https://HOST

--write  also adds a tracker entry, edits it, and makes and revokes a second key.
         The API cannot delete a tracker entry, so use a test account.
--load   also sends 100 reads, 8 at a time. Fails when the 95th percentile is over
         1 second or more than 1% are server errors. Wait a minute between runs,
         because each account has a rate limit.
"""

import argparse
import json
import math
import os
import secrets
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlsplit

READS = ("/jobs?per_page=25", "/stats", "/applications", "/auth/me")


class RefuseRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the key to another address."""

    def redirect_request(self, *args, **kwargs):
        return None


opener = urllib.request.build_opener(RefuseRedirect)


class Api:
    def __init__(self, base: str, key: str):
        self.base = base.rstrip("/")
        self.key = key

    def call(self, path, method="GET", body=None, key=None) -> tuple[int, Any, float]:
        """Return the status, the decoded body and the seconds taken."""
        headers = {"X-API-Key": self.key if key is None else key}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        request = urllib.request.Request(self.base + path, data, headers, method=method)
        started = time.monotonic()
        try:
            with opener.open(request, timeout=20) as reply:
                status, raw = reply.status, reply.read()
        except urllib.error.HTTPError as error:
            status, raw = error.code, error.read()
        except OSError as error:
            status, raw = 0, json.dumps(str(error)).encode()
        seconds = time.monotonic() - started
        try:
            return status, json.loads(raw), seconds
        except ValueError:
            return status, None, seconds

    def expect(self, wanted, path, **options) -> Any:
        status, body, _ = self.call(path, **options)
        label = f"{options.get('method', 'GET')} {path.split('?')[0]}"
        if status != wanted:
            sys.exit(f"FAIL {label}: expected {wanted}, got {status or body}")
        print(f"ok   {label} {status}")
        return body


def check_reads(api: Api) -> list:
    api.expect(200, "/health")
    api.expect(200, "/ready")
    api.expect(401, "/jobs", key="")
    api.expect(200, "/auth/me")
    page = api.expect(200, "/jobs?per_page=25")
    api.expect(200, "/stats")
    api.expect(200, "/applications")
    print(f"     {page['total']} jobs in the feed")
    return page["jobs"]


def check_writes(api: Api, jobs: list) -> None:
    if not jobs:
        sys.exit("FAIL --write needs at least one job in the feed")
    label = f"check-{secrets.token_hex(4)}"
    entry = api.expect(200, f"/jobs/{jobs[0]['id']}/apply", method="POST", body={"stage": "applied"})
    path = f"/applications/{entry['application_id']}"
    api.expect(200, path, method="PATCH", body={"stage": "interview", "notes": label})
    stored = [
        (row["stage"], row["notes"])
        for row in api.expect(200, "/applications")
        if row["application_id"] == entry["application_id"]
    ]
    if stored != [("interview", label)]:
        sys.exit(f"FAIL the tracker stored {stored}")

    second = api.expect(201, "/auth/api-keys", method="POST", body={"name": label})["api_key"]
    api.expect(200, "/auth/me", key=second)
    key_id = next(row["id"] for row in api.expect(200, "/auth/api-keys") if row["name"] == label)
    api.expect(200, f"/auth/api-keys/{key_id}", method="DELETE")
    api.expect(401, "/auth/me", key=second)


def check_load(api: Api) -> None:
    paths = [READS[n % len(READS)] for n in range(100)]
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(api.call, paths))
    times = sorted(seconds for _, _, seconds in results)
    p95 = times[math.ceil(len(times) * 0.95) - 1]
    errors = sum(status == 0 or status >= 500 for status, _, _ in results)
    refused = sum(status not in (0, 200) and status < 500 for status, _, _ in results)
    print(
        f"     100 reads: median {times[50] * 1000:.0f} ms, p95 {p95 * 1000:.0f} ms, "
        f"slowest {times[-1] * 1000:.0f} ms, {errors} server errors, {refused} refused"
    )
    if refused:
        sys.exit("FAIL some reads were refused. Wait a minute and run it again.")
    if p95 > 1 or errors > 1:
        sys.exit("FAIL over the limit of 1 second at p95 or 1% server errors")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url")
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--load", action="store_true")
    options = parser.parse_args()

    address = urlsplit(options.url)
    if address.scheme != "https" and address.hostname not in {"127.0.0.1", "localhost"}:
        sys.exit("Use https. Plain http would expose the key.")
    key = os.environ.get("DEVSIGNAL_API_KEY", "").strip()
    if not key:
        sys.exit("Set DEVSIGNAL_API_KEY to a client key.")

    api = Api(options.url, key)
    jobs = check_reads(api)
    if options.write:
        check_writes(api, jobs)
    if options.load:
        check_load(api)
    print("api check passed")


if __name__ == "__main__":
    main()
