---
name: test-db
description: Run DevSignal's Python tests against a throwaway PostgreSQL 16 container. Use whenever backend tests need to run, instead of calling pytest directly, because pytest on its own loads .env and can reach a real database.
argument-hint: "[pytest args]"
---

Run from the repository root:

```sh
.claude/skills/test-db/run.sh $ARGUMENTS
```

- No arguments runs the full suite. Any pytest arguments work, such as `tests/test_api.py -k pool`.
- Needs Docker running, `psql` on the PATH and `venv/` installed from `requirements.txt`.
- Each run has its own container and port, so test files can run in parallel. The container is removed on exit.
- Report the real pass and fail counts. Never weaken a test to get a pass.
