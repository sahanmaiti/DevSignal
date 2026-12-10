# Roadmap

These are proposed priorities with completion criteria. See the [audit](docs/OPEN_SOURCE_AUDIT.md) for rationale and [contribution guide](CONTRIBUTING.md) for review expectations.

## Before promoting a public release

- **Credentials and privacy.** Revoke historical database and pipeline credentials, inspect SQL exports and remaining refs privately, verify cleanup and document retention. Test confidential security and conduct contacts from outside the maintainer account.
- **Rights.** Resolve the previous MIT wording, obtain approval, add the agreed text and verify notices for code and assets.
- **Application tracking.** Fresh-schema apply now targets `ON CONFLICT (job_id) WHERE user_id IS NULL`, so a repeated submit keeps one personal application row and the stage trigger still mirrors `jobs.applied`. Account isolation is still open: authenticated identity is ignored on apply, list, and patch, so shared use remains unsafe.
- **Dependency risk.** Review outstanding advisories against reachable code, exercise parser changes against representative fixtures and document residual risk. Validate hosted CI, reporting, rulesets and Scorecard.
- **Deployment boundary.** Keep access private. Before offering a shared service, restrict registration, authorize costly operations, isolate records and caches, remove bundled privileged credentials and test cross-account denial. Validate signing secrets at startup.

## Reliability and first contributions

- Add a synthetic feed fixture for one active scraper, including a missing field and duplicate URL. Verify stable normalization without network calls.
- Add a failing fixture for boolean visa filtering against text values, then agree on unknown handling across API and Swift.
- Unify model and fallback score breakdowns. Decode historical shapes in Swift and test both paths.
- Exercise Redis outage, enqueue deduplication, status polling and scheduler overlap. Verify what users see when a subprocess fails.
- Add an XCTest target using the mock client. Cover empty results, expired credentials, cached data and tracker rollback.
- Rehearse fresh and upgraded schemas, document supported starting versions and test restoration. Consolidate legacy entry points only after checking deployments.

## Later proposals

Evaluate notification delivery and App Store readiness after privacy, signing and client configuration work. Revisit hosted multi-user support separately. Evaluate [parser, identity and concurrency packages](docs/OPEN_SOURCE_AUDIT.md#reusable-components-in-order) when a second consumer can validate the interface.
