# Source roster

Pilot discovery uses two public feeds. Both stay disabled until the operator records that their terms allow this use. Gate 3 stays open. Hosted cutover stays blocked.

## Enabled for fixtures

| Source | Requests | Timeout | Body cap | Posting time | Expiry | Attribution |
|---|---:|---:|---:|---|---|---|
| RemoteOK | 1 JSON request, no paging, no retry | 15 s | 1 MB | `date` | Off. The payload is a window, not a proven full active set. | Keep the posting URL on the row. |
| We Work Remotely | 2 programming RSS feeds, no retry | 15 s each | 1 MB each | `published` | Off, for the same reason. | Keep the item link on the row. |

`remote` is Yes because each board is remote-only. `visa_sponsorship` stays Unknown unless the text contains an explicit yes or no phrase. A missing location, salary, or posting time stays blank or unknown. Descriptions are capped at 1000 characters. Recruiter name, email, and LinkedIn are not inferred.

RemoteOK's first JSON element is metadata and is skipped. A listing without an id is skipped. A feed that fails, is truncated, or is malformed does not count as a complete roster. An empty but well-formed payload is `empty`, not a failure, and it does not expire stored rows.

The honest request header is `DevSignalPilot/0.1 (job discovery; local operator)`.

## Parked

Remotive is unsuitable for this pilot as currently designed. Arbeitnow and Himalayas need a complete, documented result set before absence can mean closed. Hacker News is unstructured comment text. Keyed APIs, HTML scrapers, and the browser adapter are not constructed.

`FixtureBoard` is a test double with expiry turned on. It is not a publisher and it is not part of the pilot runner.

## Live fetch

`live` is false on every entry in [scrapers/roster.py](../scrapers/roster.py). `collect()` returns `unavailable` and does not open a socket. Record approval here first, including the terms URL and the date, and only then set that source's `live` flag. A live probe is a separate step after both of those exist.
