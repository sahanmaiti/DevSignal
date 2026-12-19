"""Six-factor ranking. A missing model stays on the heuristic and makes no request."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

RULES_VERSION = "day6-six-factor-1"
RETIRED_MODEL = "llama-3.1-8b-instant"
MAX_REQUESTS = 10
MAX_OUTPUT_TOKENS = 150
MAX_PROMPT_CHARS = 3600
TERMINAL_METHODS = frozenset({"model", "heuristic", "invalid_output"})

SCORING_PROMPT = """You are an iOS internship opportunity scorer for a Computer Science student in India with 0 years of experience who knows Swift and SwiftUI.

Score this job 0-100 using these exact 6 criteria. Be strict — only award points for what is explicitly stated.

SCORING RULES:
- ios_relevance: 0, 15, or 30 pts
    30 = Swift AND SwiftUI explicitly mentioned AND company clearly builds a native iOS app
    15 = Swift OR iOS mentioned, or iOS product implied but not fully confirmed
    0  = no iOS/Swift signals at all

- remote: 0 or 20 pts
    20 = remote/WFH/distributed/fully remote explicitly confirmed
    0  = on-site only, hybrid, or not mentioned

- experience_match: 0, 10, or 20 pts
    20 = intern/internship/0-1 years/entry level/fresh graduate/no experience required
    10 = 1-2 years required
    0  = 3+ years required or no experience info and role sounds senior

- product_quality: 0, 8, or 15 pts
    15 = YC-backed OR Series A/B/C funded startup with a real iOS product
    8  = small startup or indie company, funding unclear, but has iOS product
    0  = large corporation, staffing agency, or no clear iOS product

- salary: 0 or 10 pts
    10 = any specific compensation/salary/stipend amount is stated (e.g. $50k, ₹8 LPA, $3000/month)
    0  = no salary or compensation amount mentioned

- visa: 0 or 5 pts
    5  = visa sponsorship explicitly mentioned as available
    0  = not mentioned, or explicitly no sponsorship

JOB DATA:
Company: {company}
Role: {role}
Location: {location}
Remote: {remote}
Visa Sponsorship: {visa}
Experience Required: {experience}
Tech Stack: {tech_stack}
Description: {description}
iOS Product Confirmed: Unknown

Respond ONLY with this exact JSON, no other text:
{{
"score": <integer 0-100, must equal sum of breakdown values>,
"breakdown": {{
    "ios_relevance": <0, 15, or 30>,
    "remote": <0 or 20>,
    "experience_match": <0, 10, or 20>,
    "product_quality": <0, 8, or 15>,
    "salary": <0 or 10>,
    "visa": <0 or 5>
}},
"summary": "<one sentence explaining the top factors>"
}}"""

VALID_VALUES = {
    "ios_relevance": {0, 15, 30},
    "remote": {0, 20},
    "experience_match": {0, 10, 20},
    "product_quality": {0, 8, 15},
    "salary": {0, 10},
    "visa": {0, 5},
}
EXPECTED_KEYS = list(VALID_VALUES.keys())
_FACTOR_LABELS = {
    "ios_relevance": "iOS relevance",
    "remote": "remote",
    "experience_match": "experience",
    "product_quality": "funding",
    "salary": "salary",
    "visa": "visa",
}
_AMOUNT = re.compile(
    r"(\$|usd|eur|inr|£|₹)\s?\d|\d[\d,]*\s?(k\b|lpa|/month|/yr|per month)",
    re.IGNORECASE,
)
_FUNDING = re.compile(r"\byc\b|y combinator|series\s+[abc]\b", re.IGNORECASE)


class ScoringError(Exception):
    """A model call failed. The message is a reason code, not a provider body."""

    def __init__(self, reason: str, retry_after: float = 0):
        super().__init__(reason)
        self.reason = reason
        self.retry_after = retry_after


@dataclass(frozen=True)
class ScoreDecision:
    job_id: int
    score: int
    breakdown: dict
    explanation: str
    method: str
    model: str
    rules_version: str
    input_hash: str
    reason: str
    requests: int
    replayed: bool


def _plain(value, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text.replace("{", "(").replace("}", ")")[:limit]


def scoring_view(job: dict) -> dict:
    """Fields the prompt and the replay hash share."""
    view = {
        "company": _plain(job.get("company"), 80),
        "role": _plain(job.get("role"), 80),
        "location": _plain(job.get("location"), 60),
        "remote": _plain(job.get("remote") or "Unknown", 10),
        "visa": _plain(job.get("visa_sponsorship") or "Unknown", 10),
        "experience": _plain(job.get("experience_req"), 100),
        "tech_stack": _plain(job.get("tech_stack"), 100),
        "description": _plain(job.get("description_raw"), 500),
    }
    while True:
        prompt = SCORING_PROMPT.format(**view)
        extra = len(prompt) - MAX_PROMPT_CHARS
        if extra <= 0 or not view["description"]:
            return view
        view["description"] = view["description"][:-extra]


def prompt_for(view: dict) -> str:
    return SCORING_PROMPT.format(**view)


def _experience(text: str) -> int:
    lowered = text.lower()
    if (
        re.search(r"\bintern", lowered)
        or "entry" in lowered
        or "fresh graduate" in lowered
        or "no experience" in lowered
        or re.search(r"\b0\s*[-–to]+\s*1\b", lowered)
    ):
        return 20
    if re.search(r"\b1\s*[-–to]+\s*2\b", lowered):
        return 10
    return 0


def _ios_relevance(job: dict) -> int:
    blob = f"{job.get('tech_stack') or ''} {job.get('description_raw') or ''}".lower()
    swiftui = re.search(r"\bswiftui\b", blob) is not None
    swift = re.search(r"\bswift\b", blob) is not None
    ios = re.search(r"\bios\b", blob) is not None
    if swiftui:
        return 30
    if swift or ios:
        return 15
    return 0


def heuristic_breakdown(job: dict) -> dict:
    description = job.get("description_raw") or ""
    return {
        "ios_relevance": _ios_relevance(job),
        "remote": 20 if job.get("remote") == "Yes" else 0,
        "experience_match": _experience(job.get("experience_req") or ""),
        "product_quality": 15 if _FUNDING.search(description) else 0,
        "salary": 10 if _AMOUNT.search(description) else 0,
        "visa": 5 if job.get("visa_sponsorship") == "Yes" else 0,
    }


def explain(breakdown: dict, prefix: str) -> str:
    active = [_FACTOR_LABELS[key] for key in EXPECTED_KEYS if breakdown.get(key)]
    if active:
        body = "explicit " + ", ".join(active)
    else:
        body = "no explicit remote, visa, iOS, experience, salary, or funding signals"
    return f"{prefix} {body}."[:300]


def _clean_summary(text: str) -> str:
    line = " ".join((text or "").split())
    lowered = line.lower()
    if not line or "@" in line or "http://" in lowered or "https://" in lowered:
        return ""
    return line[:240]


def parse_model_payload(raw: str) -> dict | None:
    """Accept a six-factor object. The stored score is the sum of those factors."""
    data = _load_object(raw)
    if data is None:
        return None
    breakdown = data.get("breakdown")
    if not isinstance(breakdown, dict):
        return None
    cleaned = {}
    for key in EXPECTED_KEYS:
        if key not in breakdown or not _allowed(key, breakdown[key]):
            return None
        cleaned[key] = breakdown[key]
    summary = _clean_summary(str(data.get("summary") or ""))
    return {
        "score": sum(cleaned.values()),
        "breakdown": cleaned,
        "explanation": summary or explain(cleaned, "Model score from"),
    }


def _allowed(key: str, value) -> bool:
    return type(value) is int and value in VALID_VALUES[key]


def _load_object(raw: str) -> dict | None:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            data = json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            return None
    if not isinstance(data, dict):
        return None
    return data


def _fingerprint(view: dict, model_key: str) -> str:
    payload = {"model": model_key, "rules": RULES_VERSION, **view}
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


class OpportunityScorer:
    """Rank one job. The Groq client is built only when a call is about to start."""

    def __init__(self, api_key: str = "", model: str = "", transport=None):
        self.api_key = (api_key or "").strip()
        self.model = (model or "").strip()
        self.transport = transport

    def configured(self) -> bool:
        return bool(self.api_key and self.model and self.model != RETIRED_MODEL)

    def _model_key(self) -> str:
        return self.model if self.configured() else "heuristic"

    def score_one(
        self,
        job: dict,
        *,
        clock,
        deadline: datetime,
        requests_used: int,
        sleeper,
        before_request=None,
        max_requests: int = MAX_REQUESTS,
    ) -> ScoreDecision:
        view = scoring_view(job)
        if self._replay(job, view):
            return self._replayed(job, view)
        if not self.configured():
            reason = self._skip_reason()
            return self._heuristic(job, view, "heuristic", reason, "", 0)
        if requests_used >= max_requests or clock() >= deadline:
            reason = "request_cap" if requests_used >= max_requests else "run_budget"
            return self._heuristic(job, view, "heuristic", reason, "", 0)
        return self._call_model(
            job,
            view,
            clock=clock,
            deadline=deadline,
            requests_used=requests_used,
            sleeper=sleeper,
            before_request=before_request,
            max_requests=max_requests,
        )

    def _skip_reason(self) -> str:
        if self.model == RETIRED_MODEL:
            return "invalid_model"
        if not self.api_key:
            return "missing_key"
        return "missing_model"

    def _replay(self, job: dict, view: dict) -> bool:
        if job.get("opportunity_score") is None:
            return False
        method = job.get("score_method")
        if method not in TERMINAL_METHODS:
            return False
        if job.get("score_rules_version") != RULES_VERSION:
            return False
        return job.get("score_input_hash") == _fingerprint(view, self._model_key())

    def _replayed(self, job: dict, view: dict) -> ScoreDecision:
        method = job.get("score_method") or "heuristic"
        breakdown = job.get("score_breakdown") if isinstance(job.get("score_breakdown"), dict) else {}
        return ScoreDecision(
            job_id=int(job.get("id") or 0),
            score=int(job.get("opportunity_score") or 0),
            breakdown=breakdown,
            explanation=str(job.get("score_explanation") or ""),
            method=method,
            model=str(job.get("score_model") or ""),
            rules_version=RULES_VERSION,
            input_hash=str(job.get("score_input_hash") or ""),
            reason="",
            requests=0,
            replayed=True,
        )

    def _heuristic(
        self,
        job: dict,
        view: dict,
        method: str,
        reason: str,
        model: str,
        requests: int,
    ) -> ScoreDecision:
        model_key = model if method in {"invalid_output", "provider_error"} and model else "heuristic"
        breakdown = heuristic_breakdown(job)
        return ScoreDecision(
            job_id=int(job.get("id") or 0),
            score=sum(breakdown.values()),
            breakdown=breakdown,
            explanation=explain(breakdown, "Heuristic score from"),
            method=method,
            model=model,
            rules_version=RULES_VERSION,
            input_hash=_fingerprint(view, model_key),
            reason=reason,
            requests=requests,
            replayed=False,
        )

    def _call_model(
        self,
        job,
        view,
        *,
        clock,
        deadline,
        requests_used,
        sleeper,
        before_request,
        max_requests,
    ) -> ScoreDecision:
        attempts = 0
        last_reason = "provider"
        while attempts < 2:
            if requests_used + attempts >= max_requests or clock() >= deadline:
                reason = "request_cap" if requests_used + attempts >= max_requests else "run_budget"
                return self._heuristic(job, view, "heuristic", reason, "", attempts)
            if before_request is not None:
                before_request()
            attempts += 1
            try:
                raw = self._transport()(prompt_for(view))
            except ScoringError as exc:
                last_reason = exc.reason
                if exc.reason == "rate_limited" and attempts == 1:
                    wait = exc.retry_after
                    if (
                        wait >= 0
                        and requests_used + attempts < max_requests
                        and clock() + timedelta(seconds=wait) <= deadline
                    ):
                        sleeper(wait)
                        continue
                break
            except Exception:
                last_reason = "timeout"
                break
            parsed = parse_model_payload(raw if isinstance(raw, str) else "")
            if parsed is None:
                decision = self._heuristic(
                    job, view, "invalid_output", "invalid_output", self.model, attempts
                )
                return decision
            return ScoreDecision(
                job_id=int(job.get("id") or 0),
                score=parsed["score"],
                breakdown=parsed["breakdown"],
                explanation=parsed["explanation"],
                method="model",
                model=self.model,
                rules_version=RULES_VERSION,
                input_hash=_fingerprint(view, self.model),
                reason="",
                requests=attempts,
                replayed=False,
            )
        method = "provider_error"
        if last_reason == "invalid_output":
            method = "invalid_output"
        return self._heuristic(job, view, method, last_reason, self.model, attempts)

    def _transport(self):
        if self.transport is not None:
            return self.transport
        return self._groq


    def _groq(self, prompt: str) -> str:
        from groq import APIConnectionError, APIStatusError, APITimeoutError, Groq

        client = Groq(api_key=self.api_key, timeout=15.0)
        try:
            response = client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0,
                max_tokens=MAX_OUTPUT_TOKENS,
            )
        except APITimeoutError:
            raise ScoringError("timeout")
        except APIConnectionError:
            raise ScoringError("timeout")
        except APIStatusError as exc:
            status = getattr(exc, "status_code", 0)
            if status == 429:
                raise ScoringError("rate_limited", retry_after=_retry_after(exc))
            if status in {400, 404, 422}:
                raise ScoringError("invalid_model")
            raise ScoringError("provider")
        except Exception:
            raise ScoringError("provider")
        choice = response.choices[0].message.content if response.choices else ""
        return choice or ""


def _retry_after(exc) -> float:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) or {}
    raw = headers.get("retry-after") or headers.get("Retry-After") or 0
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return 0.0


def rank_jobs(
    scorer: OpportunityScorer,
    jobs: list[dict],
    *,
    clock,
    deadline: datetime,
    sleeper,
    before_request=None,
    max_requests: int = MAX_REQUESTS,
) -> list[ScoreDecision]:
    used = 0
    decisions = []
    for job in jobs:
        decision = scorer.score_one(
            job,
            clock=clock,
            deadline=deadline,
            requests_used=used,
            sleeper=sleeper,
            before_request=before_request,
            max_requests=max_requests,
        )
        used += decision.requests
        decisions.append(decision)
    return decisions
