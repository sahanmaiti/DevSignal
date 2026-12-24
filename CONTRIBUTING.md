# Contributing to DevSignal

Start with a reproducible bug, a documentation correction or a synthetic parser fixture. The [roadmap](ROADMAP.md) lists problems with acceptance criteria. For a new scraper, package, schema change or UI redesign, open a proposal first so maintainers can discuss scope and upkeep. Follow the [code of conduct](CODE_OF_CONDUCT.md). Route security issues [privately](SECURITY.md).

The repository's [license wording needs owner confirmation](README.md#licensing). Please settle contribution and reuse terms with the owner before submitting substantial code. Identify third-party material and its permissions. Use invented listings and contact details in examples.

## Set up and test

Follow the [quick start](README.md#try-the-api-locally) through dependency installation. The dev container installs Python dependencies in `venv`. It also needs a reachable test database. Python development works independently of Xcode. From the repository root:

```sh
. venv/bin/activate
PIPELINE_API_KEY=fixture PYTHON_DOTENV_DISABLED=1 python -m pytest -q tests/test_processors.py
```

For the full suite use a disposable PostgreSQL database. The scorer opens a pool during collection. API tests insert synthetic records and roll back their transaction. Database sequences can still advance. The following example requires a free local port 55432 and Docker. Run the commands in a fresh shell.

```sh
. venv/bin/activate
docker run -d --rm --name devsignal-tests -p 127.0.0.1:55432:5432 \
  -e POSTGRES_PASSWORD=fixture -e POSTGRES_DB=devsignal_test postgres:16-alpine
until docker exec devsignal-tests pg_isready -h 127.0.0.1 -U postgres -d devsignal_test; do sleep 1; done
docker exec -i devsignal-tests psql -X -U postgres -d devsignal_test -v ON_ERROR_STOP=1 < storage/schema.sql
export DATABASE_URL=postgresql://postgres:fixture@127.0.0.1:55432/devsignal_test
export PYTHON_DOTENV_DISABLED=1 PIPELINE_API_KEY=fixture JWT_SECRET=fixture GROQ_API_KEY=fixture
python -m pip check
python -m pytest -q -rx tests
docker stop devsignal-tests
```

If startup stalls, inspect `docker logs devsignal-tests`. Exit this shell after testing to discard fixture settings. Tests exercise HTTP in process without starting a real queue or calling live providers. The fresh-schema apply test in `tests/test_api.py` must pass, including a repeated submit and a patch. Any failure needs investigation.

For the Swift client, follow [iOS setup](docs/SELF_HOSTING.md#ios-development) and run the XCTest target on an installed simulator:

```sh
xcodebuild -project iOS/DevSignal/DevSignal.xcodeproj -scheme DevSignal \
  -destination 'platform=iOS Simulator,name=iPhone 17' CODE_SIGN_IDENTITY=- test
```

Leave signing on, because the Keychain tests fail without it. The tests cover connection, caching, decoding and Discover races. For UI changes, also report the simulator, OS, screens exercised and any untested paths.

## Submit a change

1. Fork, branch from current main and keep one problem per PR. Link the issue or explain the motivating example.
2. Follow neighboring code. Preserve stored hashes, API field names and Swift decoding compatibility. Add a regression case when behavior changes. For scrapers, mock provider responses and document rate limits and terms. For schema changes follow [migration guidance](docs/MIGRATIONS.md).
3. Run relevant checks, inspect `git diff --cached` and use `git diff --check`. Remove local AppConfig edits, credentials, real listings, personal data and raw logs. Update affected guides and the [unreleased section](CHANGELOG.md).
4. Open a draft for early feedback. Include verification commands, gaps, screenshots for UI changes and any operational or compatibility impact. Explain dependency additions.

Maintainers triage by impact and reproducibility, link duplicates and explain scope decisions. Reviewers check data handling, compatibility and tests. A maintainer decides whether to merge, requests another reviewer for sensitive changes when available and records unresolved risks. Release steps are in the [maintainer guide](docs/RELEASING.md).
