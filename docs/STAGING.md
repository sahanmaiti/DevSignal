# Staging

The runtime owner is unset. No cloud project, region, or database has been selected, and nothing here has run on a real Google Cloud or Supabase project.

What has run is a local rehearsal of the same path: the packaged image, Supabase's pooler 2.10.6 in session mode with a verified certificate, and Supabase's PostgreSQL 17.12 image. It covered the migration, the two restricted roles, moving existing data, and carrying newer tracker edits back to the old database. `scripts/pilot_smoke.sh` repeats the packaged part in CI on PostgreSQL 16.

## Database connection

Use Supavisor session mode on the provider's IPv4 pooler host. Copy the string from the project's Connect dialog. The host looks like `aws-INDEX-REGION.pooler.supabase.com:5432`, and every user name carries the project reference, so the API signs in as `api_runtime.PROJECT_REF`. Set `sslmode=verify-full` and `sslrootcert=/secrets/db/ca.crt`. Mount the provider CA as the `database-ca` secret at that path.

Do not use the direct database host. Cloud Run does not have a dependable path to it without IPv6 or a paid connector. Do not use the transaction pooler. The pilot keeps session state on its connections. Do not add Cloud NAT.

The pooler drops the `statement_timeout` and `lock_timeout` that the app asks for when it connects. [deploy/sql/roles.sql](../deploy/sql/roles.sql) sets them on the two roles instead. Apply that file again after changing either default.

A production process refuses to start when `sslmode` is missing or is not `verify-full`. The refusal does not include the URL. Local Compose stays on `APP_ENV=development` inside the Docker network, which has no TLS. The smoke script turns both on.

The API and the job use different database roles from that file. `api_runtime` reads jobs and pipeline status and writes applications, users, and API keys. `job_runtime` writes jobs and pipeline rows. It cannot write `api_keys`. Apply the file only on an isolated database. A hosted password is set by the owner, outside this repository.

## Identities

| Identity | What it can do |
| --- | --- |
| `api-runtime` | Run the API service. Read `api-database-url`, `jwt-secret`, `pipeline-api-key`, and `database-ca`. |
| `job-runtime` | Run the one pipeline job. Read `job-database-url` and `database-ca`. It does not read the API signing secret, the operator key, or the API database URL. |
| `scheduler-invoker` | Invoke `devsignal-pipeline` only. No data and no secret access. |
| `github-deploy` | Push to the `devsignal` Artifact Registry repository, deploy the service and job, set the API invoker binding, and act as the two runtime accounts. No secret accessor. `roles/run.developer` cannot set the invoker policy, so this account needs `roles/run.admin` plus `roles/artifactregistry.writer` on that repository, or an equivalent pair of custom roles. |

Groq stays unset. The staged job command is `pipeline run --mode scheduled`. Source `live` flags stay false, so a run records `empty` and `live_disabled` and does not open a source socket.

## What is already defined

[deploy/cloudrun](../deploy/cloudrun) holds the service, the job, and a paused scheduler. The scheduler cron is `0 0,12 * * *` in `Etc/UTC`, the attempt deadline is 30 seconds, and retries are off. [.github/workflows/deploy-staging.yml](../.github/workflows/deploy-staging.yml) is manual. It runs only when the `staging` environment variable `STAGING_APPROVED` is `true`. It builds one image, deploys that digest to the service and the job, and lets anonymous callers reach the API so the app can return 401. It does not create the scheduler, run Alembic, or print secret values. Authentication is Workload Identity Federation. There is no JSON key.

The service is 1 vCPU and 512 MiB, scales from 0 to 2, concurrency 8, request timeout 15 seconds, and request-based CPU. The startup probe is `GET /health`. `GET /ready` stays the operator database check. The job is one task, parallelism 1, 300 seconds, and zero platform retries.

## Owner bootstrap

Do these once, in order, in `bash`. Set `PILOT_PROJECT`, `PROJECT_NUMBER` and `PILOT_REGION` first, and replace `OWNER/REPO` and `PROJECT_REF`. Keep secret values out of the shell history.

### 1. Project and secrets

```sh
gcloud config set project "$PILOT_PROJECT"
gcloud services enable run.googleapis.com artifactregistry.googleapis.com \
  secretmanager.googleapis.com iam.googleapis.com iamcredentials.googleapis.com \
  sts.googleapis.com cloudresourcemanager.googleapis.com cloudscheduler.googleapis.com

gcloud artifacts repositories create devsignal \
  --repository-format=docker \
  --location="$PILOT_REGION"

for name in api-database-url job-database-url jwt-secret pipeline-api-key database-ca; do
  gcloud secrets create "$name" --replication-policy=automatic
done
```

### 2. Database

Create a separate database named `devsignal_mig_staging` in the Supabase project and use it in every URL. Migration commands refuse the default `postgres` database, and Supabase's Data API serves that default database, not this one. Turn the Data API off as well, because the app does not use it.

Work from your own machine as the project's `postgres` role, through the pooler. That role owns the tables, so later migrations need it too. Never put its password in Cloud Run or GitHub. Use PostgreSQL client tools of version 17 or newer, because version 16's `pg_dump` refuses a version 17 server.

Set `POOLER` to the pooler host and port, and `TLS` to `sslmode=verify-full&sslrootcert=` followed by the path of the CA file on your machine. Then run this line alone and paste the `postgres` password, with any special characters URL-encoded:

```sh
read -rs ADMIN_PASSWORD
```

```sh
ADMIN="postgresql://postgres.PROJECT_REF:$ADMIN_PASSWORD@$POOLER"
export HOSTED_URL="$ADMIN/devsignal_mig_staging?$TLS"
psql -X "$ADMIN/postgres?$TLS" -c "CREATE DATABASE devsignal_mig_staging"
```

If there is data to keep, continue with [move existing data](#move-existing-data), which creates the tables. Otherwise create them now:

```sh
ALEMBIC_DATABASE_URL="$HOSTED_URL" python -m alembic upgrade head
psql -X "$HOSTED_URL" -v ON_ERROR_STOP=1 -f deploy/sql/roles.sql
```

Then open `psql "$HOSTED_URL"`, run `ALTER ROLE api_runtime LOGIN;` and `ALTER ROLE job_runtime LOGIN;`, and set each password with `\password api_runtime` and `\password job_runtime`. `\password` keeps the value out of the history and the server log.

Store the two runtime URLs. They use `/secrets/db/ca.crt`, the path inside the container.

| Secret | Value |
| --- | --- |
| `api-database-url` | `postgresql://api_runtime.PROJECT_REF:PASSWORD@POOLER/devsignal_mig_staging?sslmode=verify-full&sslrootcert=/secrets/db/ca.crt` |
| `job-database-url` | The same with `job_runtime.PROJECT_REF` and its own password |
| `jwt-secret`, `pipeline-api-key` | Two different values from `openssl rand -hex 32` |
| `database-ca` | The CA file from the project's Database settings |

Add each with `gcloud secrets versions add NAME --data-file=FILE`. Running instances keep the old value, so deploy again after adding a version.

### 3. Service accounts

```sh
sa() { echo "serviceAccount:$1@$PILOT_PROJECT.iam.gserviceaccount.com"; }
for name in api-runtime job-runtime scheduler-invoker github-deploy; do
  gcloud iam service-accounts create "$name"
done

for secret in api-database-url jwt-secret pipeline-api-key database-ca; do
  gcloud secrets add-iam-policy-binding "$secret" \
    --member="$(sa api-runtime)" --role=roles/secretmanager.secretAccessor
done
for secret in job-database-url database-ca; do
  gcloud secrets add-iam-policy-binding "$secret" \
    --member="$(sa job-runtime)" --role=roles/secretmanager.secretAccessor
done

gcloud projects add-iam-policy-binding "$PILOT_PROJECT" \
  --member="$(sa github-deploy)" --role=roles/run.admin
gcloud artifacts repositories add-iam-policy-binding devsignal \
  --location="$PILOT_REGION" \
  --member="$(sa github-deploy)" --role=roles/artifactregistry.writer
for name in api-runtime job-runtime; do
  gcloud iam service-accounts add-iam-policy-binding \
    "$name@$PILOT_PROJECT.iam.gserviceaccount.com" \
    --member="$(sa github-deploy)" --role=roles/iam.serviceAccountUser
done
```

### 4. GitHub sign-in

Bind the provider to this repository, the `main` ref, and the `staging` environment. The last command lets the workflow act as `github-deploy`. Its member uses the project **number**, not the project id.

```sh
gcloud iam workload-identity-pools create github \
  --location=global
gcloud iam workload-identity-pools providers create-oidc github \
  --location=global \
  --workload-identity-pool=github \
  --issuer-uri=https://token.actions.githubusercontent.com \
  --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.ref=assertion.ref,attribute.environment=assertion.environment" \
  --attribute-condition="assertion.repository=='OWNER/REPO' && assertion.ref=='refs/heads/main' && assertion.environment=='staging'"

gcloud iam service-accounts add-iam-policy-binding \
  "github-deploy@$PILOT_PROJECT.iam.gserviceaccount.com" \
  --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/projects/$PROJECT_NUMBER/locations/global/workloadIdentityPools/github/attribute.repository/OWNER/REPO"
```

Create the `staging` environment in GitHub, add required reviewers, and set these variables: `GCP_PROJECT`, `GCP_REGION`, `GCP_SERVICE_ACCOUNT` (the `github-deploy` email), `GCP_WORKLOAD_IDENTITY_PROVIDER` (the provider's full resource name), and `STAGING_APPROVED`, which stays unset until the owner is ready to deploy.

Budget alerts are $5 and $10. They notify. They do not pause the service. A spend cap is a separate owner decision because it can stop the only staging service on a delayed estimate. Confirm the billing account before creating the alerts. This repository does not create them.

### 5. Schedule

Create it after the first deploy and pause it at once. No flag creates it paused, so avoid doing this right at 00:00 or 12:00 UTC.

```sh
gcloud run jobs add-iam-policy-binding devsignal-pipeline \
  --region="$PILOT_REGION" \
  --member="$(sa scheduler-invoker)" --role=roles/run.invoker
gcloud scheduler jobs create http devsignal-pipeline \
  --location="$PILOT_REGION" \
  --schedule="0 0,12 * * *" --time-zone=Etc/UTC \
  --uri="https://run.googleapis.com/v2/projects/$PILOT_PROJECT/locations/$PILOT_REGION/jobs/devsignal-pipeline:run" \
  --http-method=post \
  --oauth-service-account-email="scheduler-invoker@$PILOT_PROJECT.iam.gserviceaccount.com" \
  --attempt-deadline=30s --max-retry-attempts=0
gcloud scheduler jobs pause devsignal-pipeline --location="$PILOT_REGION"
```

## Check a deployment

Create the phone's account from your own machine. The command needs the two API secrets to be set but does not use them. It prints the key once.

```sh
DATABASE_URL="$HOSTED_URL" PIPELINE_API_KEY=unused JWT_SECRET=unused \
  python -m api.provision --email person@example.com --password '...'
```

Then check the API with that key. The first line only reads. The second also writes, so use a separate test account, because a tracker entry cannot be deleted through the API. It ends with 100 reads and fails above 1 second at the 95th percentile or 1% server errors.

```sh
DEVSIGNAL_API_KEY=ds_... python3 scripts/check_api.py https://SERVICE_URL
DEVSIGNAL_API_KEY=ds_... python3 scripts/check_api.py https://SERVICE_URL --write --load
```

Sign-in is limited to 10 attempts a minute for all callers together, because the API sees the proxy's address and not theirs. The app uses a key and does not sign in.

## Move existing data

`OLD_URL` is the current database and `OLD_DB` its name. Writes are off from step 2 until the phone uses the new address. The rehearsal took seconds on 3,000 jobs. Existing phone keys keep working, because the copy includes them.

```sh
# 1. Turn the old schedule off. This must print 0.
psql -X "$OLD_URL" -tAc "SELECT count(*) FROM pipeline_runs WHERE status = 'running' AND lease_expires_at > now()"

# 2. Make the old database read-only and drop its open connections.
psql -X "$OLD_URL" -c "ALTER DATABASE $OLD_DB SET default_transaction_read_only = on"
psql -X "$OLD_URL" -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()"
export MOVED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

# 3. Copy it into the empty hosted database.
pg_dump "$OLD_URL" --format=custom --no-owner --no-privileges --file=final.dump
pg_restore --dbname="$HOSTED_URL" --no-owner --no-privileges --exit-on-error --single-transaction final.dump

# 4. Compare them. This must print nothing.
diff <(psql -X "$OLD_URL" -qtAf deploy/sql/reconcile.sql) <(psql -X "$HOSTED_URL" -qtAf deploy/sql/reconcile.sql)

# 5. Bring the schema to head and apply the roles.
ALEMBIC_DATABASE_URL="$HOSTED_URL" python -m alembic upgrade head
psql -X "$HOSTED_URL" -v ON_ERROR_STOP=1 -f deploy/sql/roles.sql
```

Set the role passwords as in the bootstrap, deploy, and run `check_api.py`. In the app choose Disconnect, then enter the new address and the same key. Resume the schedule last, so that only one is ever running:

```sh
gcloud scheduler jobs resume devsignal-pipeline --location="$PILOT_REGION"
```

Watch at least two scheduled slots and 48 hours before retiring anything. Pause and investigate after two missed slots, more than 1% server errors in 100 requests, or a 95th percentile above 1 second. Keep `final.dump` and the read-only old database until then.

```sh
psql -X "$HOSTED_URL" -c "SELECT slot, status, error_code, finished_at FROM pipeline_runs ORDER BY slot DESC LIMIT 6"
```

## Roll back

A phone needs an `https` address, so any API you run yourself needs the gateway described in [private hosting](SELF_HOSTING.md#operate-and-recover).

Stop new runs first:

```sh
gcloud scheduler jobs pause devsignal-pipeline --location="$PILOT_REGION"
gcloud run jobs executions list --job=devsignal-pipeline --region="$PILOT_REGION"
gcloud run jobs executions cancel "$EXECUTION" --region="$PILOT_REGION"
```

**A bad release.** Go back to the previous image. The data stays where it is.

```sh
gcloud run services update-traffic devsignal-api \
  --region="$PILOT_REGION" \
  --to-revisions="$PREVIOUS_REVISION=100"
gcloud run jobs update devsignal-pipeline \
  --region="$PILOT_REGION" \
  --image="$PREVIOUS_DIGEST"
```

**Cloud Run is down.** Run the same image on another host with the same secrets, and mount the CA file at `/secrets/db/ca.crt`. Nothing has to be copied back.

**The hosted database is unusable.** Go back to the old one, but never restore it over newer tracker edits. Stop hosted writes, carry the newer rows back, and only then allow writes on the old side.

```sh
psql -X "$HOSTED_URL" -c "REVOKE INSERT, UPDATE ON applications, users, api_keys FROM api_runtime"
psql -X "$HOSTED_URL" -v ON_ERROR_STOP=1 -v since="$MOVED_AT" -f deploy/sql/tracker_export.sql > newer.csv

# Allow writes on the old side only if the import succeeded.
psql -X "$OLD_URL" -v ON_ERROR_STOP=1 -f deploy/sql/tracker_import.sql < newer.csv &&
psql -X "$OLD_URL" -c "SET default_transaction_read_only = off" \
  -c "ALTER DATABASE $OLD_DB RESET default_transaction_read_only"
```

`newer.csv` holds private notes. Delete it afterwards. Leave `pipeline_runs` in place on both sides.

Accounts and keys created after the move are not carried back, and the import stops if a row belongs to one. For a test account, delete its rows, then export and import again:

```sh
psql -X "$HOSTED_URL" -c "DELETE FROM applications USING users WHERE user_id = users.id AND email = 'test@example.com'"
```

## Hosted checks still open

These need the real project:

- `scripts/check_api.py --write --load` passes on the staging URL. It covers the public 401, verified TLS to the database, and the load limit.
- `api-runtime` cannot read `job-database-url`, and `job-runtime` cannot read `jwt-secret`.
- One manual `gcloud run jobs execute devsignal-pipeline --region "$PILOT_REGION" --wait`, then a second execute that reports `skipped`.
- The paused scheduler has not created an execution.
- A staging revision rollback has been rehearsed.
- The image digest, rendered manifests, and observed cost are archived privately and are not committed.
