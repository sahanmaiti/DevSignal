# Database setup and upgrades

[storage/schema.sql](../storage/schema.sql) is the fresh PostgreSQL baseline. Compose mounts it into the initialization directory. PostgreSQL runs it once on an empty data volume. Allow creation of `pgcrypto`. With a separately provisioned **empty** database and an exported connection URL, run:

```sh
psql -X "$DATABASE_URL" -v ON_ERROR_STOP=1 -f storage/schema.sql
psql -X "$DATABASE_URL" -c '\dt'
```

Expect jobs, companies_watchlist, scrape_runs, users, device_tokens, applications and api_keys. The current baseline uses `jobs`. Older references to an `opportunities` view are historical.

## Existing data

Back up and [test a restore](SELF_HOSTING.md#operate-and-recover) first. Inventory tables, indexes, constraints and triggers. Compare a schema-only dump against a fresh database. Replaying CREATE IF NOT EXISTS skips existing objects and cannot reconcile arbitrary older installations.

The checked-in Alembic revision expects an older `opportunities` table. Avoid stamping or upgrading a fresh database with it. The v2/v3 scripts are historical. The manual migrations helper executes the baseline. There is no verified universal upgrade path.

For schema PRs supply a reviewed, versioned upgrade from an identified starting state, keep fresh SQL in sync and document backup, rollback and data-loss risks. Compare both resulting schemas on disposable instances and exercise application writes. Before adopting Alembic as the bootstrap path, establish a reproducible baseline and verify upgrades from supported snapshots. Track outstanding work in the [roadmap](../ROADMAP.md).
