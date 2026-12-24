---
name: new-migration
description: Add an Alembic schema revision to DevSignal and keep every copy of the schema head in step.
argument-hint: "<what the schema change does>"
disable-model-invocation: true
---

Schema change: $ARGUMENTS

Read `docs/MIGRATIONS.md` first. Revisions are raw SQL with one linear head. Never run a migration against anything except a disposable database.

1. Find the current head: `grep -n '^down_revision\|^revision' alembic/versions/*.py`.
2. Add `storage/sql/<revision>.sql` and `alembic/versions/<revision>.py`, following the newest existing pair. Continue the `d2bN_short_name` naming. Write a real `downgrade`. If it would lose data, say so to the user before going on.
3. Make the same change in `storage/schema.sql`. A fresh install must equal `alembic upgrade head` from empty.
4. Replace the old head name wherever it means "head": `git grep -n <old_head>`. Expect `docs/MIGRATIONS.md`, `scripts/pilot_smoke.sh` and `tests/test_migrations.py`. Leave the old revision's own files and `down_revision` links alone.
5. Update the `schema.sql` checksum in `docs/MIGRATIONS.md` from `shasum -a 256 storage/schema.sql`.
6. Leave the `day1`, `legacy` and `empty` digests in `storage/schema_fingerprints.json` alone. They describe starting points, not the head.
7. Update the queries, API fields and Swift models that use the changed columns, and add a regression test.
8. Add a line under Unreleased in `CHANGELOG.md`.
9. Run `.claude/skills/test-db/run.sh tests/test_migrations.py`, then the full suite. `test_empty_upgrade_matches_schema_sql` compares the two catalogs.
