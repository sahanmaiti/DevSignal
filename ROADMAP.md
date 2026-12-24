# Roadmap

These are proposed priorities with completion criteria. See the [audit](docs/OPEN_SOURCE_AUDIT.md) for rationale and [contribution guide](CONTRIBUTING.md) for review expectations.

## Before promoting a public release

- **Credentials and privacy.** Revoke historical database and pipeline credentials, inspect SQL exports and remaining refs privately, verify cleanup and document retention. Test confidential security and conduct contacts from outside the maintainer account.
- **Rights.** Resolve the previous MIT wording, obtain approval, add the agreed text and verify notices for code and assets.
- **Application tracking.** Each client reads and writes only its own applications. Rows from before accounts existed stay hidden until an owner is assigned.
- **Dependency risk.** Review outstanding advisories against reachable code, exercise parser changes against representative fixtures and document residual risk. Validate hosted CI, reporting, rulesets and Scorecard.
- **Hosted backend.** Deploy the API and the pipeline job to Cloud Run with a Supabase database, following [staging](docs/STAGING.md). Pass the open hosted checks, then rehearse a rollback and a restore. Keep access private.

## Reliability and first contributions

- Add a synthetic feed fixture for one active scraper, including a missing field and duplicate URL. Verify stable normalization without network calls.
- Add a failing fixture for boolean visa filtering against text values, then agree on unknown handling across API and Swift.
- Unify model and fallback score breakdowns. Decode historical shapes in Swift and test both paths.
- Exercise Redis outage, enqueue deduplication, status polling and scheduler overlap. Verify what users see when a subprocess fails.
- Extend the XCTest target to cover empty results and expired credentials.
- Rehearse fresh and upgraded schemas, document supported starting versions and test restoration. Consolidate legacy entry points only after checking deployments.

## Later proposals

Evaluate push notifications and App Store readiness after privacy, signing and client configuration work. Revisit hosted multi-user support separately. Evaluate [parser, identity and concurrency packages](docs/OPEN_SOURCE_AUDIT.md#reusable-components-in-order) when a second consumer can validate the interface.
