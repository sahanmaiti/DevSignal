# Database setup and upgrades

PostgreSQL 16 is the supported major. The same revisions also run on Supabase's PostgreSQL 17. `pgcrypto` must be allowed. Migration commands refuse any database whose name is not `devsignal_test` or `devsignal_mig_*`, so the Compose database `devsignal` is not an Alembic target. Copy data into a rehearsal database before upgrading it. Hosted cutover stays blocked: the legacy path below is a synthetic fixture, not a production clone.

`storage/schema.sql` is the fresh-install head (file SHA-256 `f4640878aa60e7372f77025085b9a8452c02a53c6daa4b219c93162a629e7121`). Compose mounts it into the initialization directory, and PostgreSQL runs it once on an empty data volume. A database built from that file is already at head. Do not run `alembic upgrade head` against it.

```sh
psql -X "$DATABASE_URL" -v ON_ERROR_STOP=1 -f storage/schema.sql
psql -X "$DATABASE_URL" -c '\dt'
```

`python storage/migrations.py` applies the same file. Expect `jobs`, `companies_watchlist`, `scrape_runs`, `users`, `device_tokens`, `applications`, `api_keys`, `pipeline_runs`, `pipeline_source_status`, and the view `application_ownership_quarantine`.

## Supported upgrades

Alembic is pinned (`alembic==1.20.1`, `Mako==1.4.3`). Revisions are raw SQL. There is one head, `d2b6_drop_outbox`. Set `ALEMBIC_DATABASE_URL` to the rehearsal database. The historical rename script lives in `alembic/history/` and is not on this head.

| Start | What to run |
|---|---|
| Empty public schema | `python -m alembic upgrade head` |
| Day 1 snapshot [`tests/fixtures/schema_day1.sql`](../tests/fixtures/schema_day1.sql) (file SHA-256 `7102e25dcbed5de4a0baa10543ccca1d7bbb15eeec24dfb4b4fdae0f8a97a8a4`, catalog `f21a054fa784e91d3e48454b8452778512b335cba2e414d90b6161363042620b`) | `python -m storage.adopt`, which stamps `d2b1_day1_baseline` only, then `python -m alembic upgrade head` |
| Synthetic legacy fixture [`tests/fixtures/legacy_opportunities.sql`](../tests/fixtures/legacy_opportunities.sql) (catalog `f4cff2e8a72f8ef777f74ac4838465dd454062e4d965811a357125a530a03693`) | `python -m storage.adopt`, then `python -m alembic upgrade head` |

`adopt` stamps nothing and changes nothing when the catalog digest is not one of those two. An empty database is not stamped; use `upgrade head`. Catalog digests are in [`storage/schema_fingerprints.json`](../storage/schema_fingerprints.json). They ignore `alembic_version`, owners, OIDs, and tablespaces.

The legacy fixture keeps job id 42 and application `11111111-1111-1111-1111-111111111111`. It does not describe a live Supabase database. Do not infer owners for `applications.user_id IS NULL`. Those rows stay in `application_ownership_quarantine` until `storage.ownership.apply_owner_map` is given an explicit id map. Personal rows still mirror `jobs.applied`. Rows with a `user_id` do not.

`jobs.listing_status` is `active` or `expired`. Expiry does not delete jobs, so application history stays. `insert_jobs` still uses `ON CONFLICT (job_hash) DO NOTHING`. Source replay uses `upsert_source_batch` and `expire_absent`. `pipeline_runs` is one row per pipeline and UTC slot. `jobs.score_method` is `heuristic`, `model`, `invalid_output`, or `provider_error`. `draft_status` is `absent` or `reviewable`.

## Existing data

Back up and [test a restore](SELF_HOSTING.md#operate-and-recover) first. `pg_dump -Fc` and `pg_restore --exit-on-error --no-owner --no-privileges` into a second empty database is the rollback. Use client tools at least as new as the server, because `pg_dump` 16 refuses a version 17 server. Downgrade of the baseline revision refuses while application tables have rows. `d2b6_drop_outbox` deletes the Telegram delivery log, and its downgrade recreates that table empty. The v2/v3 scripts are historical and are not an upgrade path.

For schema PRs, add a revision on top of `d2b6_drop_outbox`, keep `storage/schema.sql` matched to `upgrade head` from empty, and compare both catalogs on disposable PostgreSQL 16. Track outstanding work in the [roadmap](../ROADMAP.md).
