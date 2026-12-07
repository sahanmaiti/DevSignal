# DevSignal adoption audit and implementation plan

Baseline on 7 December 2026 was upstream main at `8b68e9f`. The review covered the 119 tracked files, local Git history, setup and runtime entry points, API handlers, SQL, Swift project, tests, automation and available GitHub settings. Track subsequent work in the [roadmap](../ROADMAP.md).

## Priorities in implementation order

| Priority | Evidence at baseline | Action and completion criterion |
| --- | --- | --- |
| P0 · exposure | A retired integration tracked a password-bearing database URL. Historical filenames include SQL exports. Compose publishes data services broadly with development defaults. | Remove the retired file from the proposed tree, ignore local secrets, limit default port exposure and redact connection logging. Owner must revoke exposed values, inspect access, scan all refs and exports privately, assess personal data, coordinate any history remediation and verify the result before promotion. |
| P0 · rights | README names MIT twice but the tree has no license text. | Describe the discrepancy, preserve the prior statement as history and request a rights-holder decision. Require approved terms before inviting redistribution or publishing packages. |
| P0 · trust boundary | Registration and device submission are public. Application reads/writes and pipeline execution are shared. The Swift client embeds one key. | Document private, trusted use. Gate public hosting and distributed clients on authorization, isolation and credential redesign. |
| P1 · onboarding | README prescribes Alembic. Compose initializes SQL directly. The sole revision expects an older table. The env template suggests a blank signing key. Passlib selects bcrypt without declaring its backend. | Supply one fresh-install path, independent secrets, an explicit compatible backend and a request that works without paid services. Verify in a clean environment. |
| P1 · correctness | Five Python test modules, no API regression suite, no XCTest target. Importing the scorer opens a database pool. | Run the suite against disposable PostgreSQL, exercise middleware and schema through HTTP, compile Swift in CI and report remaining defects. |
| P1 · participation | No contributor, conduct, private reporting, issue or PR guidance. | Add scoped templates, triage and reporting instructions. Owner must test confidential channels from a non-maintainer account. |
| P1 · maintenance | No tracked Actions workflows, dependency update policy, release log or release procedure. | Add read-only PR checks, scheduled dependency review and Scorecard, version notes and a human release gate. Verify hosted checks before requiring them. |
| P2 · reuse | Parser, normalization and Swift concurrency utilities have separable logic but project-specific assumptions. | Validate a second consumer and compatibility fixtures before splitting ownership or publishing anything. |

## Repository structure

Keep the Python modules and root runners together. Imports, working directories, worker subprocesses and the Xcode project rely on current paths. Use the README as an entry point and task-specific guides under `docs/`. The old phase report records historical evidence. The retired dashboard, legacy pipeline server, alternate schedulers and one-off migration scripts need a caller inventory before removal. Avoid maintaining duplicate deployment instructions.

## Verified baseline and implementation results

| Check | Evidence and remaining work |
| --- | --- |
| GitHub | Public repository, issues and private vulnerability reporting enabled. Secret scanning and push protection enabled. Read-only default workflow tokens. Main unprotected, zero repository rulesets, Dependabot alerts and security updates disabled. GitHub returned no tags, releases or detected license. These are point-in-time observations. Apply the [hosting checklist](RELEASING.md) after review. |
| Python | Original suite passed 65 tests against disposable PostgreSQL 18. A clean Python 3.12 install of the revised pins passed dependency consistency checks and 69 tests. One targeted expected failure reproduces the application upsert defect. Warnings concern Passlib, FastAPI query examples and the Starlette test client. |
| Runtime | Applied the tracked SQL to an empty database. Started Uvicorn, Redis and ARQ locally. Verified worker heartbeat, health, development docs, credential rejection, an authenticated empty page and a missing queue item. Matched all 19 HTTP operations to live OpenAPI. Live scraping, provider billing, notifications and production systems were outside this test. |
| iOS | Unsigned generic simulator build succeeded. Device behavior, signing, distribution and UI flows need separate validation. |
| Automation | Compose configuration and actionlint 1.7.12 passed locally. Docker daemon was unavailable, so the Compose stack and CI PostgreSQL 16 image still need a hosted run. No hosted workflow result or Scorecard score is claimed. |
| Credentials | Gitleaks 8.30.1 flagged nine matches in local history, including token patterns in an old SQL export. Matches need private triage and may duplicate earlier values. The revised working tree returned zero matches. Manual review also found a password-bearing URL missed by the scanner. Revoke exposed credentials, notify appropriate owners and assess retained copies before promotion. |

### Dependency triage

The initial pip-audit 2.10.1 scan covered the original pins with bcrypt added for authentication. It flagged ten packages. Eight same-major updates reduced the resolved environment to three flagged packages. That scan returned six records representing five distinct advisory IDs across 71 installed application and test distributions. Advisory counts can overlap and change. Run the scheduled workflow again before release.

- **python-jose 3.5.0** — PYSEC-2026-4298. Review key type confusion against the current fixed HS256 configuration. Keep signing material independent of public keys and verify rejected algorithms. The scan listed no fixed version.
- **ecdsa 0.19.2** — PYSEC-2026-1325. Assess timing exposure if introducing elliptic-curve signing. The current token path uses HMAC. The scan listed no fixed version.
- **Soup Sieve 2.10** — CVE-2026-126190, CVE-2026-126191 and CVE-2026-126193. PR #1 subsequently upgraded to 4.1.4 after enabling the dependency graph exposed these findings in dependency review. A synthetic Wellfound fixture checks CSS selection through Beautiful Soup.

The full audit workflow should report outstanding advisories until remediated. Keep exceptions explicit, time-limited and reviewed. The project pins direct and many transitive packages, but lacks a hash-verified lock. Evaluate reproducibility across macOS and Linux before introducing new dependency tooling.

## License decision for the owner

The earlier README explicitly described MIT. Confirm prior permissions, ownership of contributions, assets and third-party notices before clarifying terms. Source licensing also leaves separate rights in job listings, personal data, API responses and branding to review.

| Option | Trade-off |
| --- | --- |
| [MIT](https://opensource.org/license/mit) | Closest to the existing wording. Permissive reuse with copyright and permission notices. My recommendation if broad library adoption is the goal and rights are clear. |
| [Apache-2.0](https://www.apache.org/licenses/LICENSE-2.0) | Permissive with an express patent grant, change notices and applicable NOTICE obligations. Consider for institutional reuse. |
| [MPL-2.0](https://www.mozilla.org/en-US/MPL/2.0/) | Distribution of modified covered files generally requires making their source available. Useful for file-level reciprocity. Review distribution obligations for the iOS client. |
| [AGPL-3.0](https://www.gnu.org/licenses/agpl-3.0.html) | Strong reciprocity including source offers to remote users of modified versions. Assess hosted integrations, dependency compatibility and client distribution separately. |

After approval record the exact text, holder and applicable notices, align README and contribution terms, and verify repository detection. No option has been applied by this plan.

## Reusable components, in order

1. **Job text extraction** in `processors/job_parser.py`. Start with salary, experience and remote indicators. Pass keyword policy as data. Freeze multilingual, ambiguous and missing-value examples and measure false positives with a second feed.
2. **Listing identity and normalization** in `scrapers/base_scraper.py` and `processors/deduplicator.py`. Separate HTTP and logging from pure normalization. Preserve hash compatibility with stored jobs using golden fixtures. Document collisions, ordering and missing hashes before offering a stable function.
3. **Swift concurrency limiter** in `Core/AsyncSemaphore.swift` under the iOS project. Consider Swift Package Manager only after testing cancellation, fairness, invalid limits and balanced release. Compare existing alternatives first.

Keep provider prompts, personal scoring policy and database adapters internal. For any extraction require an actual downstream use case, named maintainer, approved licensing, independent tests, version policy and a migration path that keeps DevSignal working.

## Actions review

| Baseline severity | Count |
| --- | ---: |
| Critical / high / medium / low workflow defects | 0 each |
| Informational | 1 |

There were no workflows to harden. The new checks use hosted runners, commit-pinned actions, explicit read permissions, disabled checkout credential persistence and no PR-to-shell interpolation. Scorecard runs separately on the default branch without public result submission. Review action updates against upstream tags and inspect permission changes. See the [release checklist](RELEASING.md) for hosting controls.
