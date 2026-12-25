# Security policy

## Reporting privately

Do not publish suspected vulnerabilities, exploit steps or sensitive evidence in an issue, pull request or discussion.

Use GitHub's [Security page](https://github.com/sziller-eu/_game_karak-1/security) and its private vulnerability reporting option if enabled. If unavailable, contact the Project Owner (`@sziller`) through an established private channel. If no such channel is known, open an issue requesting a private contact route **without** any issue details, affected endpoints, credentials or sensitive evidence. Do not assume a security email or response-time commitment.

Include the affected revision/version, environment, concise reproduction with synthetic data, likely impact and any mitigation. Never include a real token, password, key, signing secret, private server information or personal data.

## Boundaries

Relevant scope includes Karak's local and mounted web/API surfaces, session and participant credentials, seat/command authorization, revision handling, input validation, dependency integration, deployment configuration and logging. Report vulnerabilities wholly in an external project to its maintainer.

- Do not use trusted-LAN or loopback development as a justification for disabling authentication or exposing a service publicly.
- Test only in explicitly authorized, isolated environments using disposable identities and secrets. Never test a live deployment or contact other devices without operator permission.
- Real environment files, private keys, tokens and sensitive logs remain outside Git, issue bodies, PRs, AI contexts and screenshots. Redact sensitive details before sharing diagnostic evidence.
- The owner must approve any change to auth/security contracts, public exposure, transport, credential handling and external infrastructure. Treat discovered secrets as incidents: stop, report privately, arrange revocation/rotation with their owner, and do not rewrite shared history on your own.

The applicable technical references are listed in [docs/index.adoc](docs/index.adoc). The [governance policy](GOVERNANCE.md) sets authorization limits.

## Supported versions

Karak 1 is still under active development. No guaranteed security-support window or formal release SLA has been adopted. Provide the affected branch and revision in every report. Maintainers assess severity and remediation priority.
