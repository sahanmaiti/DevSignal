# HTTP API

Run `api.main:app` at `http://127.0.0.1:8000` using the [quick start](../README.md#try-the-api-locally). Development exposes [Swagger UI](http://127.0.0.1:8000/docs), [ReDoc](http://127.0.0.1:8000/redoc) and [OpenAPI JSON](http://127.0.0.1:8000/openapi.json). Production disables these routes. The schema describes request fields. Middleware also enforces headers, and several responses are plain dictionaries. Check [handlers](../api/main.py) and [authentication](../api/middleware.py) when changing clients.

Send JSON bodies with `Content-Type: application/json`. Use one credential per request. A supplied `X-API-Key` takes precedence over Bearer authentication, including when invalid.

| Access | Credential |
| --- | --- |
| Public | None |
| Client | `Authorization: Bearer <access_token>` or `X-API-Key: ds_…` for an active user |
| Operator | `X-API-Key: <PIPELINE_API_KEY>`. This key has no user id |
| Catalog | A client credential or the operator key |

## Routes

| Method and path | Access | Request and response |
| --- | --- | --- |
| GET `/health` | Public | Liveness only. Service, version, timestamp and status. Does not check PostgreSQL |
| GET `/ready` | Public | `{"status":"ready"}` or 503 `{"status":"unavailable"}`. No connection details |
| GET `/n8n-ping` | Public | Reachability and service name |
| POST `/auth/register` | Closed | 404. Does not create an account |
| POST `/auth/login` | Public | Email and password for a provisioned account. Returns user and Bearer token |
| POST `/devices` | Closed | 404. Does not store a token |
| GET `/auth/me` | Client | ID, email and plan. The operator key is 401 |
| POST `/auth/api-keys` | Client | Send `{"name":"local"}`. Save the returned `api_key` once (201) |
| GET `/auth/api-keys` | Client | Active key metadata, including IDs |
| DELETE `/auth/api-keys/{key_id}` | Client | Revoke an owned key by UUID |
| GET `/jobs` | Catalog | Filtered page of scored listings |
| GET `/jobs/{job_id}` | Catalog | One listing by integer ID |
| GET `/jobs/outreach` | Catalog | `ids=1,2`, 1 to 50 integers. One query. Object keyed by ID. Missing or empty results are omitted |
| GET `/jobs/{job_id}/outreach` | Catalog | Reviewable draft. Contact fields are null |
| POST `/jobs/{job_id}/apply` | Client | Send `{"stage":"applied"}`. Upserts that client's row and returns its application ID. The operator key is 403 |
| GET `/applications` | Client | That client's applications. Rows with no owner are omitted |
| PATCH `/applications/{application_id}` | Client | UUID path. Supply `stage`, `notes` or both. Another client's id is 404 |
| GET `/stats` | Client | Shared catalog aggregates plus that client's funnel. Cached per user for up to 5 minutes when Redis is available. That client's own tracker writes clear it |
| POST `/run-pipeline` | Operator | No body. A client credential is 403. An operator receives 410. This route does not start work |
| GET `/pipeline/status/{job_id}` | Operator | Run status and result class from PostgreSQL. Unknown ids, including `pipeline_singleton`, are `not_found`. A client credential is 403 |

Create the first client with `python -m api.provision --email person@example.com --password '...'`. The command prints the `ds_` key once. There is no public signup.

Application stages are `applied`, `waiting`, `replied`, `interview`, `offer` and `rejected`. Notes are limited to 4000 characters. Treat outreach, application notes and pipeline output as sensitive. Each client sees the shared catalog and only its own tracker. NULL-owner applications stay hidden. The operator key must not be placed in the phone.

`message` is `draft_text` only when `draft_status` is `reviewable`. A non-empty legacy `outreach_message`, or any stored recruiter name, email, or LinkedIn URL, returns `message` null and `draft_status` `withheld`. `contacts` is `withheld` when a contact was stored and `absent` otherwise. `recruiter_name`, `recruiter_email`, and `linkedin_url` are always null. The batch omits a row with no draft, legacy text, or contact. The single route returns `draft_status` `absent` for that row. The score explanation stays on the job payload and is not the draft.

## Read a page

With the local API running, activate the virtual environment and use HTTPX so the credential stays out of shell history and command arguments.

```python
import httpx
from config.settings import PIPELINE_API_KEY

with httpx.Client(base_url="http://127.0.0.1:8000",
                  headers={"X-API-Key": PIPELINE_API_KEY}) as api:
    response = api.get("/jobs", params={"min_score": 60, "page": 1, "per_page": 10})
    response.raise_for_status()
    print(response.json())
```

Example empty response:

```json
{"jobs": [], "total": 0, "page": 1, "per_page": 10, "has_more": false}
```

Increment `page` while `has_more` is true. Equal `date_found` and score values stay in `id` descending order across repeat reads. Defaults are page 1, 25 per page (maximum 50), `min_score=0` (0–100) and `days_fresh=30` (1–365). Optional filters include `source`, `remote`, `visa` and `applied`. `applied=true` returns listings the caller has tracked. `applied=false` excludes those. The operator key has no tracker, so `applied=true` is an empty page and `applied=false` leaves the catalog unfiltered. `remote=true` matches `Yes` and `remote=false` matches `No`. `visa` uses the same Yes/No mapping. `Hybrid` and `Unknown` match neither boolean. Score `0` and boolean `false` are returned as themselves. `application_status` is the caller's own stage for that listing, or null when it is not tracked or the operator key is used. Timestamps are UTC `YYYY-MM-DDTHH:MM:SSZ`.

## Handle errors and background work

- Inspect the HTTP status and JSON `detail` where present. Expect 401 for missing or rejected credentials, 403 for a client calling the pipeline, the operator key calling the tracker, or an inactive account, 404 for a missing resource and for registration or device enrollment, 410 when an operator calls `POST /run-pipeline`, and 422 for invalid stages, ids, notes, or query bounds. Database faults return 503 `Database unavailable.` or 500 `Request failed.` without query text. `/ready` uses 503 `{"status":"unavailable"}`. Rate-limited routes may return 429. The limit counts per account. Requests without a valid credential, sign-in included, count per network address, and behind a proxy they all share one. Back off before retrying.
- Pipeline execution is `python -m pipeline run --fixture`. The HTTP route does not enqueue work or start a subprocess. Status reads the run row and does not return command output. See [the pipeline command](PIPELINE.md).
