# HTTP API

Run `api.main:app` at `http://127.0.0.1:8000` using the [quick start](../README.md#try-the-api-locally). Development exposes [Swagger UI](http://127.0.0.1:8000/docs), [ReDoc](http://127.0.0.1:8000/redoc) and [OpenAPI JSON](http://127.0.0.1:8000/openapi.json). Production disables these routes. The schema describes request fields. Middleware also enforces headers, and several responses are plain dictionaries. Check [handlers](../api/main.py) and [authentication](../api/middleware.py) when changing clients.

Send JSON bodies with `Content-Type: application/json`. Use one credential per request. A supplied `X-API-Key` takes precedence over Bearer authentication, including when invalid.

| Access | Credential |
| --- | --- |
| Public | None |
| User | `Authorization: Bearer <access_token>` or `X-API-Key: ds_…` for an active user |
| Shared | A user credential or `X-API-Key: <PIPELINE_API_KEY>`. The static key alone has no user identity. |

## Routes

| Method and path | Access | Request and response |
| --- | --- | --- |
| GET `/health` | Public | Service, version, timestamp and status |
| GET `/n8n-ping` | Public | Reachability and service name |
| POST `/auth/register` | Public | Email and password. Returns user and Bearer token (201) |
| POST `/auth/login` | Public | Same fields. Returns user and Bearer token |
| POST `/devices` | Public | `device_token` and optional `platform` (ios by default). Stores a token |
| GET `/auth/me` | User | ID, email and plan |
| POST `/auth/api-keys` | User | Send `{"name":"local"}`. Save the returned `api_key` once (201) |
| GET `/auth/api-keys` | User | Active key metadata, including IDs |
| DELETE `/auth/api-keys/{key_id}` | User | Revoke an owned key by UUID |
| GET `/jobs` | Shared | Filtered page of scored listings |
| GET `/jobs/{job_id}` | Shared | One listing by integer ID |
| GET `/jobs/outreach` | Shared | `ids=1,2`, up to 50 integers. Object keyed by ID. Missing or empty results can be omitted |
| GET `/jobs/{job_id}/outreach` | Shared | Draft and recruiter fields |
| POST `/jobs/{job_id}/apply` | Shared | Send `{"stage":"applied"}`. Intended to upsert and return an application ID. See the [fresh-schema failure](../ROADMAP.md) |
| GET `/applications` | Shared | Application list with job details |
| PATCH `/applications/{application_id}` | Shared | UUID path. Supply `stage`, `notes` or both |
| GET `/stats` | Shared | Aggregate statistics, cached when Redis is available |
| POST `/run-pipeline` | Shared | No body. Starts external work. Check the response status field |
| GET `/pipeline/status/{job_id}` | Shared | ARQ state and available result. Use the queue ID returned by the trigger |

Application stages are `applied`, `waiting`, `replied`, `interview`, `offer` and `rejected`. Treat outreach, application notes and pipeline output as sensitive. Accounts share the installation's records.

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

Increment `page` while `has_more` is true. Defaults are page 1, 25 per page (maximum 50), `min_score=0` (0–100) and `days_fresh=30` (1–365). Optional filters include `source`, `remote`, `visa` and `applied`. Currently `applied=false` excludes applied rows and true allows both. The visa parameter is boolean while storage uses text. Verify this filter against your schema before relying on it.

## Handle errors and background work

- Inspect the HTTP status and JSON `detail` where present. Expect 400 for invalid stages or batches, 401 for missing or rejected credentials, 403 for inactive accounts on identity routes, 404 for missing resources, 409 for duplicate registration and 422 for request validation. Rate-limited routes may return 429. Back off before retrying.
- `queued` and `already_running` refer to a shared queue ID reused across runs. Poll with a bounded timeout. Inspect the worker result for success or failure. A missing result can mean expiration. A tracking error can appear as `unknown` in a successful HTTP response.
- If enqueueing fails, `started` indicates a direct subprocess. Check server logs privately. Status polling needs Redis and may return 503. Avoid blindly retrying a trigger because fallback runs can overlap. Redact server errors before sharing them.
