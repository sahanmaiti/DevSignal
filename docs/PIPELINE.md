# Pipeline command

The pilot command is the only path that should load sources and rank them. It does not enrich or send messages. Gate 3 stays open. Hosted cutover stays blocked.

```sh
python -m pipeline run --fixture
```

`--fixture` reads the checked-in RemoteOK and We Work Remotely fixtures through an injected transport. It does not open a socket. `--fixture-case` selects `ok` (the default), `empty`, `partial`, or `failed`.

Omit `--fixture` and the command calls the pilot roster. Both `live` flags are false, so the result is `empty` with `live_disabled` and no request is made.

## Slot and lease

Manual and scheduled runs share the current UTC midnight or noon slot. A second claim of a live lease is `busy`. A finished slot returns the stored summary with `claim` `skipped` and does not write again. `--slot` is the only way to address an older slot. `--fixture` uses `2026-01-01T00:00:00Z` unless `--slot` is set.

The lease is a row in `pipeline_runs`. Each claim or takeover increments a fencing token. Job writes for a source commit in the same transaction as that token check. A stale `running` lease can be taken over. An `interrupted` row waits for `--resume`. Takeover stops after three attempts, so the next claim is rejected.

The heartbeat is the lease renewal on each source commit and before a model call. The default lifetime is 120 seconds. Each source has a 90-second budget and the run has a 300-second budget. A budget miss is recorded as `timeout` and does not expire stored jobs.

SIGTERM sets a stop flag. The source transaction already in progress finishes or rolls back. The run is then `interrupted`, and `--resume` continues from sources already marked loaded. Scoring runs only after the source loop finishes.

## Results

`succeeded` means at least one source was `ok` and none failed. `partial` means both a success and a failure. `failed` means every attempted source failed. `empty` means every source was `empty` or `unavailable`. The JSON summary is the last stdout line. It has no timestamps and no listing text. `scores` counts `requests`, `model`, `heuristic`, `invalid_output`, `provider_error`, and `replayed`.

Exit 0 means the outcome was recorded, including a failed or empty roster. Exit 1 means this process did not hold the lease. Exit 2 means the command was refused.

## Score and draft

After the sources commit, the run ranks the job ids inserted or updated in that checkpoint. It does not scan older unscored rows. The six factors are iOS relevance, remote, experience, product quality, salary, and visa. A valid model breakdown is stored as its sum. An illegal model body is `invalid_output`. A provider failure is `provider_error`. Both still store the heuristic rank.

Groq is called only when `GROQ_API_KEY` and `GROQ_MODEL` are both set. There is no default model. `llama-3.1-8b-instant` is refused before a request. The cap is 10 requests in the run, one at a time, with 150 output tokens. A 429 is retried once when `Retry-After` still fits the run deadline. A timeout is not retried. The same input, rules version, and model key is not sent again when the stored method is `model`, `heuristic`, or `invalid_output`. `provider_error` can be retried on a later run, still under the cap.

The explanation is stored on `score_explanation`. The draft is a separate template in `draft_text`: `Review before sending.`, the role, the company, and an http(s) listing URL. `draft_status` is `reviewable` or `absent`. Recruiter name, email, and LinkedIn are not copied into it. `outreach_message` is left unchanged.

## Standby

Do not run these beside the pilot command, and do not activate the n8n workflow:

- `run_pipeline.sh`
- `scheduler.py`
- `api/worker.py`
- `api/pipeline_server.py`
- `run_scraper.py`
- `run_scorer.py`

Each exits unless `DEVSIGNAL_LEGACY_PIPELINE=1`. That switch is the private rollback path. It is not set on the API. `POST /run-pipeline` returns 410 for an operator and 403 for a client. It does not enqueue Redis work and it does not start a subprocess. Redis remains the API statistics cache. `GET /pipeline/status/{job_id}` reads `pipeline_runs` and returns the status plus the result class.

`scrape_runs` is the legacy log. The new command does not write it. `/stats` reports the later of that table and `pipeline_runs` as `pipeline_last_run`. A pipeline run counts once it has finished and read at least one board.
