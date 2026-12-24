# Changelog

User-visible and maintainer-facing changes are recorded here from this audit onward. For earlier work see the [commit history](https://github.com/sahanmaiti/DevSignal/commits/main/).

## Unreleased

### Added

- Contributor and conduct guidance, private reporting instructions, issue forms, PR checklist, roadmap and a source release procedure.
- Local setup, private hosting, architecture diagrams, API reference and a repository adoption audit.
- Python and unsigned iOS CI, dependency review, scheduled audits, Dependabot and OpenSSF Scorecard artifact generation.
- Save jobs to a shortlist on the iPhone. It survives a relaunch and works offline.
- PostgreSQL-backed API checks for credentials, revocation, listing pagination, outreach and the known application write failure.

### Removed

- Telegram delivery, the `notifications` package, and the `--notify` and `--no-notify` flags. The pipeline command is now `python -m pipeline run`. Revision `d2b6_drop_outbox` drops the `notification_outbox` table. Delete `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` from existing `.env` files.

### Changed

- The welcome screen describes the two job boards, six score factors and reviewable drafts that actually exist.
- The app labels outreach text as a draft, shows a dash for unscored jobs, and opens only web links from listings.
- Job cards and the job header stay readable at large text sizes.
- The staging guide adds the missing GitHub sign-in steps, corrects the deploy role, and names a database the migration commands accept.
- Documented SQL bootstrap and clarified the missing license file. Owner confirmation is pending.
- Declared the bcrypt backend already required by Passlib and updated eight Python security pins. The Soup Sieve 4.1.4 upgrade addresses the selector vulnerabilities flagged by dependency review. Advisory triage is tracked in the [audit](docs/OPEN_SOURCE_AUDIT.md).
- CI runs the iOS tests on a simulator instead of only building the app.
- Updated Pydantic, PyJWT, python-dotenv, Deprecated and the typing packages. Dependabot now proposes Pydantic and its core together.
- Compose now publishes PostgreSQL, Redis and n8n on loopback. Review remote access before upgrading. Set `POSTGRES_PASSWORD` consistently with the database role and connection URL. Existing volumes retain their credentials.

### Fixed

- Applied jobs stay marked as applied after a refresh. The API now returns `application_status` for the caller, so applying again no longer resets a later stage.
- A failed tracker move puts the card back and shows an error. Unsaved notes are saved before the sheet closes or the stage changes.
- "Last checked" on Home counts runs of the current pipeline command, not only the older one.
- The standby `run_scorer.py` scores jobs again. It called a scorer method that no longer exists.
- Outreach generation uses the configured minimum score by default and no longer adds an ellipsis to messages that fit the 300-character limit.

### Security

- Updated Mako to 1.4.2 for GHSA-5639-2j2p-m4mx, a path traversal that affects Windows.
- Removed the retired tracked secrets file from the proposed tree, replaced the n8n header literal with a placeholder and removed database URL previews from startup and migration output. Rotate historical credentials separately. Configure private n8n credentials before importing the workflow into service.
- The legacy pipeline server now requires the same `PIPELINE_API_KEY` as the main service. For the optional YC search fallback, supply an authorized `YC_ALGOLIA_API_KEY`. The primary YC request runs without it.
