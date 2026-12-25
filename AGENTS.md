# Karak 1 — Instructions for all assistants

These instructions apply to every assistant or automation acting in this repository, regardless of provider. The human Project and Technical Owner is Sziller (`@sziller`).

## Start here, every fresh session

1. Confirm this is `sziller-eu/_game_karak-1`, not Karak 2 or a historical checkout. Inspect current branch, HEAD, status, relevant remote refs and existing drafts without destroying or modifying them. Do not assume the live checkout matches a previous conversation.
2. Read [GOVERNANCE.md](GOVERNANCE.md), [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md), and [docs/index.adoc](docs/index.adoc). Use the [development methodology](DEVELOPMENT_METHODOLOGY.adoc) and the [AI workflow](docs/AI_DEVELOPMENT_WORKFLOW.md).
3. Identify the assigned role, issue, objective, required evidence and authorized stopping point. Read the relevant technical docs, source and tests; for continuation start with [as-built](docs/70-state/as-built.adoc) and [continuation](docs/70-state/continuation.adoc). Do not repeat an entire audit without a material reason.
4. If the assignment, authority, branch, requirements or accepted decision is unclear, stop at a read-only report and ask the owner. Do not infer permission from a tool's access.

## Role and authority

- **ARCHITECT:** supervised planning, requirement and issue preparation, architectural assessment, remote/read-only repository inspection and evidence review. No application implementation or local test execution in this role. Governance/issue/PR edits only with an explicit assignment.
- **IMPLEMENTER:** investigate, propose, implement and test the approved work in a local issue branch; update relevant docs and prepare evidence. Do not invent features or silently resolve deferred product/architecture decisions.
- The owner selects the role; no role is conferred by the assistant's name or runtime. If no role is specified, investigate only.
- An instruction to investigate is not permission to implement. Implementation authorization is not permission to commit, push, merge, deploy, publish, grant access or use credentials. Obtain explicit authority for each such step (may be granted together with the task).
- No assistant is an independent maintainer or release authority. Never assert a test passed, issue accepted or deployment occurred without evidence.

## Implementation discipline

- Reuse the existing architecture and contracts; trace actual call paths and relevant tests first. Make the smallest coherent change and keep the diff issue-scoped.
- Protect unrelated local files and changes. Do not reset, rebase shared history, use force push, clean the worktree destructively, delete branches, resolve conflicting work by discarding it or commit untracked material indiscriminately.
- No incidental dependency, formatting, refactoring, media, schema, game-rule or infrastructure changes. Scope expansion, authentication/authorization, public exposure, deployment topology, data migrations, architectural changes and gameplay semantic changes require explicit owner approval before implementation.
- Keep game state and gameplay authority server-side. Do not move authorization or rule validation to the UI, bypass revision/seat checks, add a separate hotseat or LAN rules engine, or change the process-local runtime's single-worker assumption as collateral work.
- Keep the package environment-agnostic: no hard-coded real hosts, domains, paths, credentials, account names, mount prefixes, service names or ports as deployment assumptions. Config defaults/examples must be safe and documented; secrets remain outside Git. Do not weaken existing authentication to make a test pass.
- Maintain existing integration contracts between application, runtime, browser and SHMC. Treat the current code as implementation evidence, not permission to change a documented requirement. If documents disagree, report the discrepancy rather than silently choose.
- Work only with materials the project is authorized to use. Do not add or reconstruct unlicensed third-party music, art, text, branded assets or game content. Keep large source artwork, editor backups and unrelated media out of commits.

## Verification and closeout

Use the commands and scope in [CONTRIBUTING.md](CONTRIBUTING.md). Use isolated local/test data and loopback configuration unless LAN testing is explicitly authorized. Check regression coverage, applicable browser behavior, negative authorization cases and packaging as appropriate.

Before requesting a commit: inspect the diff and status; list exact changed paths; run applicable checks; reconcile the relevant documentation; report actual results or explain why checks were not run. Obtain human diff review. Commit only when authorized, using the required signature policy and meaningful AI attribution. Push only the assigned branch if authorized. PRs target `development`, use `Implements #N`, and await owner/maintainer acceptance. Never self-merge or close the issue without authority.

At handoff give the issue, branch, baseline and resulting SHA (if committed), staged/unstaged status, scope, decisions, changed files, exact checks and results, limitations, remaining work and one recommended next step. Preserve relevant facts in GitHub Issues/PRs and maintained docs rather than relying on chat memory.

## Secrets and safety

Read [SECURITY.md](SECURITY.md). Never ask for, inspect, print or commit actual credentials, private keys, live tokens, real JWT signing secrets, personal data or production configuration. Use disposable synthetic values and explicit untracked configuration. If sensitive data is encountered, stop, do not reproduce it in output, and notify the owner privately. Tool permissions are not policy authorization.
