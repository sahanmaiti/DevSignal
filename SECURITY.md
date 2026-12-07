# Security policy

Use a private, trusted deployment. Shared jobs, recruiter contacts, application notes, pipeline output and provider quotas are accessible across accounts. Registration and device submission are public routes. A compiled mobile key can be recovered. Restrict access at the network or gateway boundary. See [self-hosting](docs/SELF_HOSTING.md).

## Report privately

1. [Report a vulnerability privately on GitHub](https://github.com/sahanmaiti/DevSignal/security/advisories/new). This is the preferred channel.
2. If unavailable, use a private contact published by the [owner](https://github.com/sahanmaiti). If none is available, open a neutral issue asking the owner to enable private vulnerability reporting. Withhold the affected component, evidence and identities until a confidential channel exists.
3. Privately include the revision, environment, impact, minimal synthetic reproduction and any mitigation. Remove tokens, database URLs, device identifiers and personal data. Test only on instances you control.

Maintainers should confirm receipt privately, assess impact and affected revisions, coordinate remediation and agree on disclosure timing and credit. No fixed response time or maintained backport branches are advertised. Include reports against older snapshots with the exact revision. Prioritize fixes on main and identify affected versions in advisories.

## If credentials or personal data escape

Revoke exposed credentials at their issuer immediately, replace dependent configuration and sessions, and inspect access logs. Restrict affected services. Identify affected records, recipients, caches, backups and reporting obligations. Preserve evidence privately. Removing a file from the latest tree leaves earlier copies accessible.

Scan all branches, tags, exports, CI artifacts and logs. Coordinate any history rewrite with repository owners and contributors, account for forks and caches, and verify again. Follow [GitHub's sensitive-data removal guidance](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository). Avoid running historical purge scripts against a working checkout.
