# Running a private instance

Start with the [local setup](../README.md#try-the-api-locally). The API, worker and scheduler run on the host. Compose supplies PostgreSQL 16 and Redis 7. Its optional n8n service has access to the repository mount and environment. Start only the named services you need.

## Configure the instance

Use a dedicated account and protect the working directory, backups and logs. Keep secrets in a mode-600 local `.env` or inject them into each process. The quick start generates and enables both mandatory local secrets. When copying the template manually, uncomment and populate both lines. Existing process environment takes precedence. Restart the API and worker after changes.

| Setting | Use |
| --- | --- |
| `DATABASE_URL`, `POSTGRES_PASSWORD` | Local Compose defaults are disposable. For a persistent installation choose a random password **before first initialization**, update both settings and URL-encode the password in the URL. Changing Compose variables alone cannot rotate an existing database role. Compose and CI stay on PostgreSQL 16 with `/var/lib/postgresql/data`; a newer major needs a new data directory and a rehearsed dump/restore, not an image swap on this volume. |
| `REDIS_URL` | Use a private Redis instance for queue state, results and statistics. Keep the default database 0 for the local example. |
| `PIPELINE_API_KEY`, `JWT_SECRET` | Generate two independent secrets. Both are mandatory at import. Production refuses either secret when it is shorter than 32 characters or is a known CI fixture. The pipeline key is the operator credential. Create a phone client with `python -m api.provision`. Rotate any key that appeared in source or logs and restart every process. |
| `APP_ENV`, `ALLOWED_ORIGINS`, `JWT_EXPIRE_MINUTES` | Use production mode on a persistent host. List exact browser origins separated by commas when needed. Access tokens default to 60 minutes. CORS only controls browsers. |
| `GROQ_API_KEY` | Required to score live listings. Verify the configured model and quota before scheduling. |
| `SERPER_API_KEY`, `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` | Enable additional search sources. Configure both Adzuna fields together. |
| `YC_ALGOLIA_API_KEY` | Optional authorized search key for the YC Algolia index. Without it the adapter uses only its primary API. Check the provider's terms and key scope. |
| `HUNTER_API_KEY`, `SERPER_API_KEY` | Optional contact discovery and search. Review contact handling and retention first. |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Optional notifications. Use a private destination and verify its membership. |

## Run work deliberately

From the repository root activate `venv` in each terminal. Check source terms, quotas and crawl restrictions before collecting listings. Job descriptions and company information may go to external providers. Review generated scores, guessed contacts and drafts manually. Keep recruiter caches, notes and provider responses private.

1. Run `python run_scraper.py` to fetch, parse, filter and store listings. Configured Telegram notifications can fire here. Some adapters use browser automation. Install Chromium with `python -m playwright install chromium` if using those adapters.
2. With Groq configured, run `python run_scorer.py`. Query [GET /jobs](API.md) again. An empty page can mean no scored jobs within the freshness window.
3. Optionally run `python run_enricher.py --min-score 70`. Review outbound data and provider charges before enabling recurring runs.
4. To accept queued requests, leave `arq api.worker.WorkerSettings` running beside the API. Verify the worker connects to the same Redis. A queued response alone does not establish completion.

For recurring work choose one scheduler. `python scheduler.py` starts immediately, then waits 12 hours after each run. It bypasses the queue and enriches from 50. The worker runs `bash run_pipeline.sh` with a threshold of 70. Avoid overlaps. A process supervisor should use the repository as its working directory, the virtual environment executables and the same secrets for each service.

The optional [n8n export](../n8n/workflows/main_pipeline.json) is a starting point. Review every node before activation. Configure a private, reachable API URL and replace the placeholder header with an n8n Header Auth credential named `X-API-Key`. Remove the inline header when using that credential. Check Telegram settings and adapt response handling to the [queued API](API.md). A container cannot generally reach a loopback-only host listener directly. Prefer the host scheduler for the local setup. If enabling n8n, pin a reviewed image, restrict editor access, configure its account and review the writable mount and environment access.

## iOS development

Open `iOS/DevSignal/DevSignal.xcodeproj` in Xcode 26 with a current simulator runtime. Select DevSignal and an iPhone simulator. The app target declares iOS 17.6. Validate older runtimes separately.

The current app opens its tabs directly. For a **local simulator build only**, set `productionURL` to `http://127.0.0.1:8000` and `apiKey` to the disposable pipeline key in [AppConfig.swift.swift](../iOS/DevSignal/Core/AppConfig.swift.swift). Keep these local edits out of commits. Review the staged diff. A physical device needs a reachable private HTTPS endpoint and your signing team. A bundled key is recoverable. Restrict these builds to trusted testers with disposable data.

## Operate and recover

- Keep data ports on loopback. Place remote access behind a private network and an authenticated TLS gateway covering **all** paths, including registration, device registration and health. Restrict inbound traffic to trusted operators. Public registration can grant access to shared records. Protect logs and limit their retention.
- Check `docker compose ps`, `docker compose exec redis redis-cli ping` and an authenticated jobs read. Health checks only establish API liveness. Inspect worker logs privately if the queue stalls. Restart the API after restoring an unavailable Redis connection.
- Before upgrades pause scheduling, drain the worker and stop writes. With the default Compose role and database, run `docker compose exec -T postgres pg_dump -U radar -Fc devsignal > /protected/path/devsignal.dump` using an existing private directory. Encrypt and retain backups outside the checkout. Back up configuration and any n8n state separately.
- Rehearse restoration into a **new empty database** on an isolated host with `pg_restore --exit-on-error --no-owner -d devsignal_restore /protected/path/devsignal.dump` using local PostgreSQL credentials. Verify counts, login and a jobs read against the restored copy before switching traffic. Keep workers and notifications off during rehearsal.
- For a missing table, check which database the URL selects and whether the volume predates the schema. Follow [migration guidance](MIGRATIONS.md). Preserve existing volumes. For import-time connection errors check port 5433, credentials and database readiness.
