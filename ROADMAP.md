# Roadmap

These are proposed priorities with completion criteria. See the [audit](docs/OPEN_SOURCE_AUDIT.md) for rationale and [contribution guide](CONTRIBUTING.md) for review expectations.

## Before promoting a public release

- **Credentials and privacy.** Revoke historical database and pipeline credentials, inspect SQL exports and remaining refs privately, verify cleanup and document retention. Test confidential security and conduct contacts from outside the maintainer account.
- **Rights.** Resolve the previous MIT wording, obtain approval, add the agreed text and verify notices for code and assets.
- **Application tracking.** Each client reads and writes only its own applications. Rows from before accounts existed stay hidden until an owner is assigned.
- **Dependency risk.** On 2026-12-29 the pinned packages had no known advisories. Repeat that check before a release, protect `main` with a ruleset, turn on Dependabot security updates and review the Scorecard result.
- **Hosted backend.** The database move, the API checks and the way back are rehearsed locally against Supabase's PostgreSQL and pooler. Next, create the real projects, deploy by following [staging](docs/STAGING.md), pass its open checks and watch two scheduled runs over at least 48 hours. Keep access private.

## Reliability and first contributions

The first list is finished. The [changelog](CHANGELOG.md) covers what it changed. Next:

- Store the date a listing was posted. Both sources provide it, but only the date DevSignal found the job is kept, so the app can show and filter by that date alone.
- Remove the [standby entry points](docs/SELF_HOSTING.md#packaged-pilot) and the n8n export once the hosted pilot has been observed.
- Go through every screen with VoiceOver and the largest text sizes, and record what fails.

## Later proposals

Evaluate push notifications and App Store readiness after privacy, signing and client configuration work. Revisit hosted multi-user support separately. Evaluate [parser, identity and concurrency packages](docs/OPEN_SOURCE_AUDIT.md#reusable-components-in-order) when a second consumer can validate the interface.
