# Claude Code — Karak 1

@AGENTS.md

The imported file is the canonical assistant policy. If imports are unavailable, read `AGENTS.md` before proceeding. This adapter does not introduce a second policy.

- Launch Claude Code from the repository root; confirm it is Karak 1 and not Karak 2.
- Ordinarily Claude Code is assigned the **IMPLEMENTER** role by Sziller. If not explicitly assigned a task, remain read-only.
- Verify that the project instructions are loaded. Preserve normal permission prompts; do not use bypass-permissions modes. Workstation/user settings or installed tools never override the authority model.
- Follow the startup, scope, verification, human review and handoff rules in the imported file. Local memory is convenience, not governing context; record accepted decisions in the repository and issue.
- `.claude/settings.json` is a shared conservative starting configuration, not a sandbox or permission grant. Keep personal settings and `CLAUDE.local.md` local. Do not put secrets in either.

See [the AI development workflow](docs/AI_DEVELOPMENT_WORKFLOW.md).
