# Maintainer and release guide

## Configure GitHub

These settings require repository administration. Verify each in GitHub after merging.

- Verify private vulnerability reports, secret scanning and push protection stay enabled. Publish a monitored confidential conduct contact and an independent escalation route. Test reporting from a contributor account. Verify the dependency graph and enable Dependabot alerts and security updates.
- Use read-only default Actions tokens. Review first-time fork runs. Protect main against force pushes and deletion, require PRs, resolve review conversations and require the Python, iOS and dependency checks after observing their exact names on a PR. Require independent review when staffing allows it. Restrict release tag creation and updates.
- Dependabot proposes weekly Python, Compose and Actions updates. Verify upstream commits, compatibility and transitive changes. Dependency review checks new PR risk at high severity or above and requires GitHub dependency graph support. Reassess existing pins separately. Review container tags and digests, including n8n, before deployment.
- Run OpenSSF Scorecard manually on the default branch after merge. It also runs weekly. Inspect the `openssf-scorecard` JSON artifact within 14 days. Track regressions and unknown checks, especially rules visibility. The action uses a version-tagged container internally. External result publication and badges require a separate decision. [Scorecard action documentation](https://github.com/ossf/scorecard-action).
- Run the dependency audit workflow after merge and review its weekly results. It scans resolved Python packages and fails on advisories. Triage reachability, affected deployments, fixed versions and compensating controls. Record an owner and review date for outstanding risks. Keep the full scan independent of PR delta checks.

## Cut a source release

1. Resolve [release blockers](../ROADMAP.md), verify rights and scan the proposed tree and history privately. Decide which API, schema and client versions work together. Treat the API metadata version and Xcode build number separately from repository tags.
2. Propose a `vMAJOR.MINOR.PATCH` tag. Increment major for incompatible public contracts, minor for compatible features and patch for fixes. Use a prerelease suffix for candidates. Move reviewed Unreleased entries under the actual version and date. Include migration, rollback, security, acknowledgments from merged work and known limitations. Start a new empty Unreleased section.
3. Merge through review. Verify the exact commit on clean Python and PostgreSQL, exercise authenticated reads, application writes, worker completion and recovery with disposable data, and smoke-test the simulator. Rehearse upgrades and backup restoration. Review the latest dependency audit and Scorecard. Stop if a required check fails.
4. On the reviewed commit create a signed annotated tag with `git tag -s vX.Y.Z COMMIT -m "DevSignal vX.Y.Z"` after substituting the real values. Verify with `git tag -v vX.Y.Z` and push only that tag. Wait for tag CI. Draft a GitHub Release from the tag, check generated source archives for secrets and required files, compare notes to the changelog, then explicitly approve publication.
5. Verify the published archive from a fresh directory. Record regressions and issue a new patch tag for corrections. Keep published tags immutable. For operational rollback stop scheduling and writes, restore the prior compatible code and configuration, and switch to a verified backup if schema compatibility requires it. Reconcile intervening writes first.

CI validates code on PRs, main and version tags. Distribution, production deployment, database changes, App Store signing and public security disclosures each require an explicit maintainer decision.
