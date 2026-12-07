# How DevSignal processes a listing

```mermaid
flowchart LR
    Sources[Job feeds and boards] --> Collect[run_scraper.py]
    Collect --> Parse[Parse, filter and deduplicate]
    Parse --> DB[(PostgreSQL)]
    Collect --> TG[Optional Telegram]
    DB --> Score[run_scorer.py]
    Score <--> Groq
    Score --> DB
    DB --> Enrich[run_enricher.py]
    Enrich <--> Providers[Contact and search providers]
    Enrich --> DB
    App[SwiftUI client] <--> API[FastAPI]
    App <--> Local[(SwiftData cache)]
    API <--> DB
    API <--> Redis[(Redis queue and stats)]
    Redis --> Worker[ARQ worker]
```

- [run_scraper.py](../run_scraper.py) selects active adapters. Adding a file under `scrapers/` alone cannot enable it. Start with [BaseScraper](../scrapers/base_scraper.py) and a synthetic payload. Preserve listing hash semantics. The processor removes duplicates within a batch and PostgreSQL enforces uniqueness across runs.
- [Scoring](../ai/scorer.py) uses the configured model and fallback heuristics. The runner writes a score, breakdown and summary into the outreach field. [Enrichment](../processors/enricher.py) adds contacts and may cache results on disk. Treat inferred fields as suggestions.
- [Storage](../storage/db_client.py) opens a connection pool at import. [Async wrappers](../storage/async_db.py) move blocking calls to threads. The schema contains users, API keys, devices, listings, applications, scrape runs and a watchlist. A trigger mirrors application changes onto job fields. Partial indexes distinguish personal and user-associated rows. Current HTTP handlers share application data.
- [The iOS project](../iOS/DevSignal) groups screens under Features, transport and caching under Core, and response models under Models. Follow a backend field through serialization, Codable decoding, the cache and the view model when changing its type or nullability.

## Starting a pipeline

```mermaid
sequenceDiagram
    participant C as Trusted client
    participant A as API
    participant R as Redis
    participant W as ARQ worker
    participant P as run_pipeline.sh
    C->>A: POST /run-pipeline
    alt Queue available
        A->>R: Enqueue with shared job ID
        A-->>C: queued or already_running
        R->>W: Deliver queued work
        W->>P: Run scrape, score and enrich
        W->>R: Store completion result
        C->>A: GET /pipeline/status/{job_id}
        A->>R: Read status and result
        A-->>C: Queue state
    else Queue unavailable or enqueue fails
        A->>P: Spawn directly
        A-->>C: started
    end
```

The standalone [scheduler](../scheduler.py) calls Python runners directly. Its retry behavior, enrichment threshold and overlap protection differ from the queued path. The shell runner uses `set -e`, so a failing command can stop later steps. See [operations](SELF_HOSTING.md) and the [HTTP contract](API.md).
