# Changelog

User-visible and maintainer-facing changes are recorded here from this audit onward. For earlier work see the [commit history](https://github.com/sahanmaiti/DevSignal/commits/main/).

## Unreleased

### Added

- Contributor and conduct guidance, private reporting instructions, issue forms, PR checklist, roadmap and a source release procedure.
- Local setup, private hosting, architecture diagrams, API reference and a repository adoption audit.
- Python and unsigned iOS CI, dependency review, scheduled audits, Dependabot and OpenSSF Scorecard artifact generation.
- PostgreSQL-backed API checks for credentials, revocation, listing pagination, outreach and the known application write failure.

### Changed

- Documented SQL bootstrap and clarified the missing license file. Owner confirmation is pending.
- Declared the bcrypt backend already required by Passlib and updated eight Python security pins. The Soup Sieve 4.1.4 upgrade addresses the selector vulnerabilities flagged by dependency review. Advisory triage is tracked in the [audit](docs/OPEN_SOURCE_AUDIT.md).
- CI runs the iOS tests on a simulator instead of only building the app.
- Updated Pydantic, PyJWT, python-dotenv, Deprecated and the typing packages. Dependabot now proposes Pydantic and its core together.
- Compose now publishes PostgreSQL, Redis and n8n on loopback. Review remote access before upgrading. Set `POSTGRES_PASSWORD` consistently with the database role and connection URL. Existing volumes retain their credentials.

### Fixed

- The standby `run_scorer.py` scores jobs again. It called a scorer method that no longer exists.
- Outreach generation uses the configured minimum score by default and no longer adds an ellipsis to messages that fit the 300-character limit.

### Security

- Updated Mako to 1.4.2 for GHSA-5639-2j2p-m4mx, a path traversal that affects Windows.
- Removed the retired tracked secrets file from the proposed tree, replaced the n8n header literal with a placeholder and removed database URL previews from startup and migration output. Rotate historical credentials separately. Configure private n8n credentials before importing the workflow into service.
- The legacy pipeline server now requires the same `PIPELINE_API_KEY` as the main service. For the optional YC search fallback, supply an authorized `YC_ALGOLIA_API_KEY`. The primary YC request runs without it.
