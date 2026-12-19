"""Score the jobs this run inserted or updated. No provider call without a configured model."""

from __future__ import annotations

from datetime import datetime

from ai.draft import build_draft, listing_url
from ai.scorer import OpportunityScorer, rank_jobs
from storage.pipeline_store import LeaseLost


def build_scorer() -> OpportunityScorer:
    from config.settings import GROQ_API_KEY, GROQ_MODEL

    return OpportunityScorer(api_key=GROQ_API_KEY, model=GROQ_MODEL)


def empty_score_counts() -> dict:
    return {
        "heuristic": 0,
        "invalid_output": 0,
        "model": 0,
        "provider_error": 0,
        "replayed": 0,
        "requests": 0,
    }


def listing_from_job(job: dict, score: int) -> dict:
    return {
        "company": job.get("company") or "",
        "id": int(job["id"]),
        "role": job.get("role") or "",
        "score": int(score or 0),
        "source": job.get("job_source") or "",
        "url": listing_url(job),
    }


def score_claimed_jobs(
    store,
    run_id: str,
    token: int,
    *,
    scorer: OpportunityScorer,
    clock,
    deadline: datetime,
    ttl_seconds: int,
    sleeper,
) -> tuple[dict, list[dict]]:
    checkpoint = store.read_checkpoint(run_id)
    ids = []
    for value in checkpoint.get("job_ids") or []:
        try:
            ids.append(int(value))
        except (TypeError, ValueError):
            continue
    jobs = store.db.get_jobs_by_ids(ids) if ids else []
    by_id = {int(job["id"]): job for job in jobs}
    ordered = [by_id[job_id] for job_id in ids if job_id in by_id]

    def beat():
        if not store.heartbeat(run_id, token, clock(), ttl_seconds):
            raise LeaseLost("fencing token lost")

    decisions = rank_jobs(
        scorer,
        ordered,
        clock=clock,
        deadline=deadline,
        sleeper=sleeper,
        before_request=beat,
    )
    counts = empty_score_counts()
    rows = []
    listings = []
    for job, decision in zip(ordered, decisions):
        listings.append(listing_from_job(job, decision.score))
        if decision.replayed:
            counts["replayed"] += 1
            continue
        counts[decision.method] += 1
        counts["requests"] += decision.requests
        draft_text, draft_status = build_draft(job)
        rows.append(
            {
                "breakdown": decision.breakdown,
                "draft_status": draft_status,
                "draft_text": draft_text,
                "explanation": decision.explanation,
                "input_hash": decision.input_hash,
                "job_id": int(job["id"]),
                "method": decision.method,
                "model": decision.model,
                "rules_version": decision.rules_version,
                "score": decision.score,
            }
        )
    if rows:
        store.save_scores(run_id, token, rows, clock(), ttl_seconds)
    return counts, listings
