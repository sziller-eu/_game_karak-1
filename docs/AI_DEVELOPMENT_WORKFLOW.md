# AI-assisted development workflow

[AGENTS.md](../AGENTS.md) defines project instructions for all assistants.
[GOVERNANCE.md](../GOVERNANCE.md) defines authority. This page describes how to operate the workflow, using the [development methodology](../DEVELOPMENT_METHODOLOGY.adoc) adapted from the Cadena Signer approach.

## Keep the four levels separate

| Level | Location | Responsibility |
|---|---|---|
| Workstation | System/Python/IDE/assistant installations, outside the project | Human/workstation operator |
| User and authentication | User-level assistant settings, SSH/GitHub identity, interactive login | Account owner |
| Project | Committed policies, requirements, code, test and configuration examples | Governed repository workflow |
| Secrets and actual deployment | Untracked operator-controlled environment and secret storage | Authorized operator only |

Do not put user accounts, credentials or machine-specific settings into shared project instructions. User-level tools or an assistant connector granting write access do not grant project authority. The project Claude settings request the standard permission mode and specify no blanket allows; review actual tool permissions locally. Do not launch in a bypass-permissions mode.

## Typical work cycle

1. The owner selects the issue and the desired outcome. The architect reads the relevant persistent context, reconciles conflicting evidence, proposes a scoped increment and states which decisions are needed.
2. The owner authorizes that increment, role and stopping point. The local implementer inspects the branch and worktree before modifying anything. It implements and verifies only the authorized changes.
3. The implementer returns an evidence report (below). The architect critically reviews it, distinguishing reported results from direct observations, and recommends acceptance or targeted corrections.
4. The owner reviews the diff and authorizes any commit/push. The human/authorized workflow opens a PR to development. The owner or delegated maintainer reviews and merges under the configured rules. Issue closure is explicit; release work has a separate authorization.
5. Update the issue and relevant current-state documents. End the stage at the agreed boundary. No automatic escalation to a later stage.

One person may perform several human roles. Small changes may combine steps when authority is explicit. Do not create a needless second approval step or rely on two accounts as independent review.

## New session initialization

Open the correct repository root. Read the assistant and governance entry points. Establish the exact revision, current branch and uncommitted changes. Find the task in its issue and the relevant persistent documents. Read only the technical paths needed for the work, unless the task is a deliberate wider review. Explain missing access or conflicting context before changing anything.

## Evidence report

- Issue and objective; role and authorized stopping condition.
- Baseline SHA, branch, actual worktree/index state, and final SHA if committed.
- Scope implemented, paths changed, decisions, excluded work.
- Exact verification commands, environment, results including counts/failures, tests not run and why.
- Relevant diff review and security/compatibility impact.
- Documentation, outstanding decisions, blockers, and next recommended step.
- Clearly label directly verified facts, reported facts, inference and unknowns.

An assistant summary is not the authoritative record. The issue, accepted decision, source, tests and documented evidence must be sufficient for a replacement human or assistant to continue.

## Tool setup and safety

Claude Code uses the thin [CLAUDE.md](../CLAUDE.md) adapter and [shared settings](../.claude/settings.json). Other assistants start with AGENTS.md. Keep personal overrides out of Git; check the instructions actually loaded. Install/authenticate tools under the user's normal workstation procedures. Never embed credentials or grant blanket permission as an initialization task. No AI tool may log sensitive data or mine local secrets. See [SECURITY.md](../SECURITY.md).
