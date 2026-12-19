# Pipeline command

The pilot command is the only path that should load sources. It does not score, enrich, or send. Gate 3 stays open. Hosted cutover stays blocked.

```sh
python -m pipeline run --fixture --no-notify
```

`--no-notify` is required. Without it the command exits 2 and does not claim a slot. `--fixture` reads the checked-in RemoteOK and We Work Remotely fixtures through an injected transport. It does not open a socket. `--fixture-case` selects `ok` (the default), `empty`, `partial`, or `failed`.

Omit `--fixture` and the command calls the pilot roster. Both `live` flags are false, so the result is `empty` with `live_disabled` and no request is made.

## Slot and lease

Manual and scheduled runs share the current UTC midnight or noon slot. A second claim of a live lease is `busy`. A finished slot returns the stored summary with `claim` `skipped` and does not write again. `--slot` is the only way to address an older slot. `--fixture` uses `2026-01-01T00:00:00Z` unless `--slot` is set.

The lease is a row in `pipeline_runs`. Each claim or takeover increments a fencing token. Job writes for a source commit in the same transaction as that token check. A stale `running` lease can be taken over. An `interrupted` row waits for `--resume`. Takeover stops after three attempts, so the next claim is rejected.

The heartbeat is the lease renewal on each source commit. The default lifetime is 120 seconds. Each source has a 90-second budget and the run has a 300-second budget. A budget miss is recorded as `timeout` and does not expire stored jobs.

SIGTERM sets a stop flag. The source transaction already in progress finishes or rolls back. The run is then `interrupted`, the outbox is not written, and `--resume` continues from sources already marked loaded.

## Results

`succeeded` means at least one source was `ok` and none failed. `partial` means both a success and a failure. `failed` means every attempted source failed. `empty` means every source was `empty` or `unavailable`. The JSON summary is the last stdout line. It has no timestamps and no listing text.

Exit 0 means the outcome was recorded, including a failed or empty roster. Exit 1 means this process did not hold the lease. Exit 2 means the command was refused.

A terminal run inserts one `notification_outbox` row for pipeline, slot, channel `telegram`, destination `none`, and kind `digest`. Its state is `suppressed`. That state is not sendable. Day 6 owns delivery.

## Standby

Do not run these beside the pilot command, and do not activate the n8n workflow:

- `run_pipeline.sh`
- `scheduler.py`
- `api/worker.py`
- `api/pipeline_server.py`
- `run_scraper.py`

Each exits unless `DEVSIGNAL_LEGACY_PIPELINE=1`. That switch is the private rollback path. It is not set on the API. `POST /run-pipeline` returns 410 for an operator and 403 for a client. It does not enqueue Redis work and it does not start a subprocess. Redis remains the API statistics cache. `GET /pipeline/status/{job_id}` reads `pipeline_runs` and returns the status plus the result class.

`scrape_runs` is the legacy log. The new command does not write it, and `/stats` still reads that table for `pipeline_last_run`.
