# Staging

The runtime owner is unset. No cloud project, region, or database has been selected. Hosted checks below have not been run. Local packaging is `scripts/pilot_smoke.sh`.

## Database connection

Use Supavisor session mode on the provider's IPv4 pooler host. Copy the provider connection string. Set `sslmode=verify-full` and `sslrootcert=/secrets/db/ca.crt`. Mount the provider CA as the `database-ca` secret at that path.

Do not use the direct database host. Cloud Run does not have a dependable path to it without IPv6 or a paid connector. Do not use the transaction pooler. The pilot keeps session state on its connections. Do not add Cloud NAT.

A production process refuses to start when `sslmode` is missing or is not `verify-full`. The refusal does not include the URL. Local Compose stays on `APP_ENV=development` inside the Docker network, which has no TLS.

The API and the job use different database roles from [deploy/sql/roles.sql](../deploy/sql/roles.sql). `api_runtime` reads jobs and pipeline status and writes applications, users, and API keys. `job_runtime` writes jobs and pipeline rows. It cannot write `api_keys`. Apply that file only on an isolated database. The local smoke enables `LOGIN` for those roles on `devsignal_mig_pilot` and does not set a password. A hosted password is set by the owner, outside this repository.

Create a separate database named `devsignal_mig_staging` in the Supabase project and use it in every URL. Migration commands refuse the default `postgres` database, and Supabase's Data API serves that default database, not this one. Turn the Data API off as well, because the app does not use it. Before going further, confirm the session pooler accepts a connection to the new database and that `CREATE EXTENSION pgcrypto` works there. Neither has been tried yet.

Hosted schema changes are not part of the deploy workflow. Set `ALEMBIC_DATABASE_URL` to that database, run `python -m alembic upgrade head` with a short-lived migrate role, then apply the role file. The workflow does not receive that URL.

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

Create these once in the chosen project. Replace the placeholders. Bind the provider to this repository, the `main` ref, and the `staging` environment. Add required reviewers on that environment. Do not put secret values in the shell history if you can avoid it.

```sh
gcloud services enable run.googleapis.com artifactregistry.googleapis.com \
  secretmanager.googleapis.com iamcredentials.googleapis.com \
  sts.googleapis.com cloudscheduler.googleapis.com

gcloud artifacts repositories create devsignal \
  --repository-format=docker \
  --location="$PILOT_REGION"

gcloud iam workload-identity-pools create github \
  --location=global
gcloud iam workload-identity-pools providers create-oidc github \
  --location=global \
  --workload-identity-pool=github \
  --issuer-uri=https://token.actions.githubusercontent.com \
  --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.ref=assertion.ref,attribute.environment=assertion.environment" \
  --attribute-condition="assertion.repository=='OWNER/REPO' && assertion.ref=='refs/heads/main' && assertion.environment=='staging'"

for name in api-database-url job-database-url jwt-secret pipeline-api-key database-ca; do
  gcloud secrets create "$name" --replication-policy=automatic
done
```

Create the four service accounts named above. Grant `github-deploy` `roles/run.admin` on the project, `roles/artifactregistry.writer` on the repository, and `roles/iam.serviceAccountUser` on the two runtime accounts. Grant each runtime account `roles/secretmanager.secretAccessor` only on the secrets in the table. Grant `scheduler-invoker` `roles/run.invoker` on the job after the job exists. Add a secret version before the first deploy. The database URLs must use `sslmode=verify-full`.

Let the workflow act as `github-deploy`. The member uses the project **number**, not the project id:

```sh
gcloud iam service-accounts add-iam-policy-binding \
  "github-deploy@$PILOT_PROJECT.iam.gserviceaccount.com" \
  --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/projects/$PROJECT_NUMBER/locations/global/workloadIdentityPools/github/attribute.repository/OWNER/REPO"
```

Then create the `staging` environment in GitHub with these variables: `GCP_PROJECT`, `GCP_REGION`, `GCP_SERVICE_ACCOUNT` (the `github-deploy` email), `GCP_WORKLOAD_IDENTITY_PROVIDER` (the provider's full resource name), and `STAGING_APPROVED`, which stays unset until the owner is ready to deploy.

Budget alerts are $5 and $10. They notify. They do not pause the service. A spend cap is a separate owner decision because it can stop the only staging service on a delayed estimate. Confirm the billing account before creating the alerts. This repository does not create them.

## Emergency and rollback

1. Pause the scheduler if it was created.
2. Cancel the running job execution.
3. Send API traffic to the previous revision:

```sh
gcloud run services update-traffic devsignal-api \
  --region "$PILOT_REGION" \
  --to-revisions "$PREVIOUS_REVISION=100"

gcloud run jobs update devsignal-pipeline \
  --region "$PILOT_REGION" \
  --image "$PREVIOUS_DIGEST"
```

Leave `pipeline_runs` in place. Do not point a restore at a database that has newer tracker writes.

## Hosted checks still open

These are not done:

- Public `GET /jobs` returns the application 401, and `GET /health` returns 200, on the staging URL.
- The API and the job reach the staging database with verified TLS.
- `api-runtime` cannot read `job-database-url`, and `job-runtime` cannot read `jwt-secret`.
- One manual `gcloud run jobs execute devsignal-pipeline --region "$PILOT_REGION" --wait`, then a second execute that reports `skipped`.
- The paused scheduler has not created an execution.
- A staging revision rollback has been rehearsed.
- The image digest, rendered manifests, and observed cost are archived privately and are not committed.

Day 8 can use the local fixture until those are done.
