# How DevSignal processes a listing

DevSignal is an iPhone app and a hosted backend. The backend is one container image that runs as an API service and as a scheduled pipeline job. Both use PostgreSQL.

```mermaid
flowchart LR
    Sources[RemoteOK and We Work Remotely] --> Job[python -m pipeline run]
    Scheduler[Scheduler, noon and midnight UTC] --> Job
    Job <-.-> Groq[Groq, optional]
    Job --> DB[(PostgreSQL)]
    App[iPhone app] <--> API[FastAPI]
    App <--> Local[(SwiftData cache and saved jobs)]
    API <--> DB
    API <-.-> Redis[(Redis stats cache, optional)]
```

- [The pipeline](../pipeline/runner.py) claims a time slot in `pipeline_runs`, loads each source, removes duplicates, and scores the new rows. One run holds the slot at a time. Preserve listing hash semantics: PostgreSQL uses the hash to enforce uniqueness across runs. See [the pipeline command](PIPELINE.md).
- [Scoring](../pipeline/scoring.py) stores a heuristic score, or a model score when Groq is configured, together with an explanation and a draft to review. Nothing is sent to anyone.
- [Storage](../storage/db_client.py) opens a connection pool at import. [Async wrappers](../storage/async_db.py) move blocking calls to threads. Listings are shared. Each client reads and writes only its own applications.
- [The iOS project](../iOS/DevSignal) groups screens under Features, transport and caching under Core, and response models under Models. Follow a backend field through serialization, Codable decoding, the cache and the view model when changing its type or nullability.

The hosted layout is Cloud Run and Supabase. See [staging](STAGING.md). It is defined but not deployed.

## Standby code

`run_scraper.py`, `run_scorer.py`, `run_enricher.py`, `scheduler.py`, the ARQ worker and the n8n workflow are the older pipeline. Most of these refuse to start unless `DEVSIGNAL_LEGACY_PIPELINE=1`. The hosted backend does not use them. `POST /run-pipeline` returns 410 and does not start work. See [operations](SELF_HOSTING.md) and the [HTTP contract](API.md).
