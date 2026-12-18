"""Fetch results for the pilot source roster.

Statuses stay distinct so a timeout, refusal, or empty board cannot be stored
as a successful refresh.
"""

from dataclasses import dataclass, field


@dataclass
class BoundedResponse:
    """One capped HTTP response. A non-ok status has no parseable body."""

    status: str
    body: bytes = b""
    bytes_read: int = 0
    error_code: str = ""


@dataclass
class SourceFetch:
    """One source's transport result, before database writes."""

    source: str
    status: str
    jobs: list = field(default_factory=list)
    requests: int = 0
    bytes_read: int = 0
    limit_requests: int = 0
    limit_bytes: int = 0
    error_code: str = ""
