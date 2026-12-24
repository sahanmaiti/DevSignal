# DevSignal

Python 3.12 pipeline and FastAPI service on PostgreSQL 16, with a SwiftUI client in `iOS/DevSignal`. Data flow is in `docs/ARCHITECTURE.md`.

## Commands

- Backend tests: `.claude/skills/test-db/run.sh [pytest args]`. Do not run bare `pytest`: `config/settings.py` loads `.env`, so tests could reach a real database.
- iOS build: `xcodebuild -project iOS/DevSignal/DevSignal.xcodeproj -scheme DevSignal -destination 'generic/platform=iOS Simulator' CODE_SIGNING_ALLOWED=NO build`
- iOS tests: the same project and scheme with `-destination 'platform=iOS Simulator,name=<installed iPhone>' test`. Leave signing on: `CODE_SIGNING_ALLOWED=NO` makes the Keychain tests fail with `-34018`. CI only builds the app, so run these locally.
- Use `venv/bin/python`. The system Python does not have the project's packages.

## Rules

- `storage/schema.sql` must equal `alembic upgrade head` from an empty database. Schema changes follow `docs/MIGRATIONS.md` and `/new-migration`.
- Keep `job_hash` semantics, API field names and nullability stable. The Swift models decode them, so change both sides together.
- Dependencies are pinned. A package the deployed image needs goes in both `requirements.txt` and `requirements-runtime.txt`.
- Tests use synthetic listings and contacts and mocked providers. Never commit real listings, personal data or credentials.
- User-visible changes get a line under Unreleased in `CHANGELOG.md`.
- Most files are not Ruff-formatted. Do not reformat code you are not changing.
