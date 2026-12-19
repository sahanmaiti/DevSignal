# Running a private instance

Start with the [local setup](../README.md#try-the-api-locally). The API runs on the host. Pipeline work uses `python -m pipeline run`. Compose supplies PostgreSQL 16 and Redis 7. Its optional n8n service has access to the repository mount and environment and stays inactive. Start only the named services you need.

## Configure the instance

Use a dedicated account and protect the working directory, backups and logs. Keep secrets in a mode-600 local `.env` or inject them into each process. The quick start generates and enables both mandatory local secrets. When copying the template manually, uncomment and populate both lines. Existing process environment takes precedence. Restart the API after changes.

| Setting | Use |
| --- | --- |
| `DATABASE_URL`, `POSTGRES_PASSWORD` | Local Compose defaults are disposable. For a persistent installation choose a random password **before first initialization**, update both settings and URL-encode the password in the URL. Changing Compose variables alone cannot rotate an existing database role. Compose and CI stay on PostgreSQL 16 with `/var/lib/postgresql/data`; a newer major needs a new data directory and a rehearsed dump/restore, not an image swap on this volume. |
| `REDIS_URL` | Private Redis for the API statistics cache. The pilot pipeline command does not use the queue. Keep the default database 0 for the local example. |
| `PIPELINE_API_KEY`, `JWT_SECRET` | Generate two independent secrets. Both are mandatory before the API serves. The pipeline command does not read them. Production refuses either secret when it is shorter than 32 characters or is a known fixture, including the Compose pilot defaults. The pipeline key is the operator credential. Create a phone client with `python -m api.provision`. Rotate any key that appeared in source or logs and restart every process. |
| `APP_ENV`, `ALLOWED_ORIGINS`, `JWT_EXPIRE_MINUTES` | Use production mode on a persistent host. List exact browser origins separated by commas when needed. Access tokens default to 60 minutes. CORS only controls browsers. |
| `GROQ_API_KEY`, `GROQ_MODEL` | Optional. Both are required before a model call. With either missing, the pilot run keeps the heuristic and makes no Groq request. `llama-3.1-8b-instant` is refused. |
| `SERPER_API_KEY`, `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` | Enable additional search sources. Configure both Adzuna fields together. |
| `YC_ALGOLIA_API_KEY` | Optional authorized search key for the YC Algolia index. Without it the adapter uses only its primary API. Check the provider's terms and key scope. |
| `HUNTER_API_KEY`, `SERPER_API_KEY` | Optional contact discovery and search. Review contact handling and retention first. |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Optional. `--notify` sends one digest when both are set. Otherwise the outbox stays suppressed. Use a private chat. |

## Run work deliberately

From the repository root, activate `venv`. The pilot command is:

```sh
python -m pipeline run --fixture --no-notify
```

It loads the checked-in fixtures, ranks them with the heuristic, records one run, and does not call Groq or Telegram. Pass `--notify` only when a private bot token and chat id are set. Without `--fixture`, the roster stays offline until a source `live` flag is turned on in [the source notes](SOURCE_ROSTER.md). See [the pipeline command](PIPELINE.md) for slots, resume, scoring, and delivery.

## Packaged pilot

The image runs the API and the pipeline as uid 10001. It does not include Playwright. The `pilot` Compose profile uses a new volume and the database `devsignal_mig_pilot`. Alembic is the only schema path for that database. The profile does not attach to the `devsignal` database or `postgres_data`.

```sh
docker compose --profile pilot run --rm pipeline --fixture --no-notify
```

That migrates the empty pilot database and runs the checked-in fixtures with notifications off. Run it again and the same outbox row stays. `docker compose --profile pilot up -d api` listens on `127.0.0.1:8000`. `GET /health` is public. `GET /jobs` without a credential is 401. Groq, Telegram, and Redis are unset. `scripts/pilot_smoke.sh` repeats this on a throwaway Compose project. Hosted staging is [STAGING.md](STAGING.md). The host `uvicorn` command in `api/start.sh` remains the local development server.

`run_scraper.py`, `run_scorer.py`, `scheduler.py`, `run_pipeline.sh`, the ARQ worker, and `api/pipeline_server.py` are standby. They exit unless `DEVSIGNAL_LEGACY_PIPELINE=1`. Do not run them beside the pilot command, and do not activate the n8n workflow. Redis remains for the statistics cache. `POST /run-pipeline` does not start work.

The optional [n8n export](../n8n/workflows/main_pipeline.json) stays inactive. Review every node before any future activation. A private rollback can set `DEVSIGNAL_LEGACY_PIPELINE=1` on one host that is not serving the API.

## iOS development

Open `iOS/DevSignal/DevSignal.xcodeproj` in Xcode 26 with a current simulator runtime. Select DevSignal and an iPhone simulator. The app target declares iOS 17.6. Validate older runtimes separately.

The current app opens its tabs directly. For a **local simulator build only**, set `productionURL` to `http://127.0.0.1:8000` and `apiKey` to the disposable pipeline key in [AppConfig.swift.swift](../iOS/DevSignal/Core/AppConfig.swift.swift). Keep these local edits out of commits. Review the staged diff. A physical device needs a reachable private HTTPS endpoint and your signing team. A bundled key is recoverable. Restrict these builds to trusted testers with disposable data.

## Operate and recover

- Keep data ports on loopback. Place remote access behind a private network and an authenticated TLS gateway covering **all** paths, including registration, device registration and health. Restrict inbound traffic to trusted operators. Public registration can grant access to shared records. Protect logs and limit their retention.
- Check `docker compose ps` and an authenticated jobs read. Health checks only establish API liveness. Redis is the statistics cache. Restart the API after restoring an unavailable Redis connection. Pipeline runs are not queued there.
- Before upgrades pause scheduling, drain the worker and stop writes. With the default Compose role and database, run `docker compose exec -T postgres pg_dump -U radar -Fc devsignal > /protected/path/devsignal.dump` using an existing private directory. Encrypt and retain backups outside the checkout. Back up configuration and any n8n state separately.
- Rehearse restoration into a **new empty database** on an isolated host with `pg_restore --exit-on-error --no-owner -d devsignal_restore /protected/path/devsignal.dump` using local PostgreSQL credentials. Verify counts, login and a jobs read against the restored copy before switching traffic. Keep workers and notifications off during rehearsal.
- For a missing table, check which database the URL selects and whether the volume predates the schema. Follow [migration guidance](MIGRATIONS.md). Preserve existing volumes. For import-time connection errors check port 5433, credentials and database readiness.
