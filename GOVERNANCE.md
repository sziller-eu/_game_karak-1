# Karak 1 — Repository governance

Karak 1 is a public software project owned by the `sziller-eu` GitHub organization. Contributions are welcome, including from developers using AI tools. Participation in an open-source project does not confer authority over its official repository, roadmap, security or releases.

This document defines the project's operating policy. GitHub permissions, rulesets and review checks are separate technical controls. The intended controls below must be configured and verified by the organization owner; their description is not a claim that they already exist.

## 1. Authority

| Role | Holder | Authority |
|---|---|---|
| Project and Technical Owner | Sziller (GitHub: `@sziller`) | Final product direction, requirements, priorities, architecture, governance, risk acceptance, appointment of maintainers and release decisions. |
| Organization administration | Authorized organization owners | Membership, teams, repository access, rulesets and security settings. Administration is not automatic authority over product decisions. |
| Authorized maintainers | People expressly appointed by the Project Owner | Review and merge eligible PRs and perform explicitly authorized promotions. |
| Authorized contributors | Members explicitly granted repository write access by an organization owner | Push ordinary work branches, propose changes, open PRs; no independent authority to update lifecycle branches or release. |
| Public contributors | Anyone | Read, fork, submit issues and PRs from forks, subject to the license and contribution rules. |
| Release operator | Human specifically authorized for a named release | Carry out the approved build, promotion, publishing or deployment procedure; not decide what to ship. |

Initially the Project Owner may also act as the sole maintainer. A role can be delegated explicitly, for a named task or on a continuing basis, and revoked. Neither an AI agent, a credential, a successful test, nor possession of repository write access grants a human decision right.

The Project Owner decides when to adopt or change this policy. No assistant, contributor or maintainer may silently grant itself additional authority, bypass review requirements, change the governance policy, or extend an approved exception.

### Organization access model

Target structure, to be configured separately at organization level:

- A `Maintainers` team with `Maintain` access to repositories for which its members have been appointed; administration remains with organization owners.
- A `Contributors` team with `Write` access to explicitly assigned repositories and ordinary work branches, subject to branch rules.
- Read-only organization base access (or no access where appropriate). Public read access is independent of organization membership.
- Prefer team-based grants over permanent individual grants, with explicit per-repository assignment and periodic review. Do not assume access to every repository.
- Until teams are assigned, the named Project Owner is the proposed default code owner. This account's administrative repository access was verified on 2026-12-25 (see [the as-built overview](docs/70-state/as-built.adoc)). Code ownership requests review; it does not grant permission or prove independent approval.

## 2. AI responsibilities

AI assistants act for the human who authorizes their work. Their operating instructions are in [AGENTS.md](AGENTS.md); the role-based process is in [DEVELOPMENT_METHODOLOGY.adoc](DEVELOPMENT_METHODOLOGY.adoc).

- **ARCHITECT / supervisory assistant:** investigates and reviews accessible repository evidence, clarifies requirements, proposes plans and scopes issues, critically evaluates implementation reports and advises the owner. It does not implement application code or execute local tests in its supervisory role. It may edit governance documents, issues or PRs only when specifically authorized to do so.
- **IMPLEMENTER / repository-aware assistant:** inspects the actual local working tree, implements the accepted assignment, tests, documents and prepares evidence. It does not decide the product, revise accepted architecture, merge, promote, deploy or release.
- The owner may explicitly assign or change roles for an identified task; a tool or platform does not determine the role. Without a clear assignment, a new assistant starts in read-only investigation mode.

All contributions, including AI-assisted changes, require an accountable human submitter. No assistant impersonates an independent human reviewer.

## 3. Git branch and promotion model

```text
issue/<N>-<short-name> (or public contributor fork)
             |
             v
        development
             |
             v
          staging
             |
             v
         production
```

| Branch | Purpose |
|---|---|
| `development` | Default integration branch and target for ordinary issue PRs. |
| `staging` | Controlled promotion branch for validation of an integrated candidate. Not a second feature-development branch. |
| `production` | Controlled accepted-release baseline. Not evidence of deployment by itself. |

Rules:

1. All ordinary changes enter through an issue-scoped PR into `development`. Branch from its current accepted history. Do not commit directly to lifecycle branches.
2. Maintain source history; use merge commits for PRs and promotions. Direct updates, force pushes, history rewrites and deletion of lifecycle branches are prohibited. No automatic merging or branch promotion by an assistant.
3. Only an authorized maintainer may merge after evidence review and after the applicable checks and approvals are satisfied. If the owner is the only maintainer, record the owner's acceptance explicitly; do not require or simulate an independent second human approval. A second account operated by the same person is not an independent reviewer.
4. Promotion `development` → `staging` → `production` requires a separate PR, an identified source commit/version, the owner's explicit authorization, and applicable validation. Never develop features separately on staging or production to manufacture a release. Urgent fixes are scoped in an issue and reconciled with integration history; exceptional release procedures require the owner to approve them first.
5. The repository's version declaration is part of the reviewed source. Release tags are immutable. Prefer building once from a verified candidate and promoting the identical checksummed package where applicable; environment-specific configuration remains external. Document the source SHA, version, artifact digest and verification evidence. A tag, successful build, PR merge or credential is not authorization to publish or deploy.
6. Existing branches and the initial state are documented in [the as-built overview](docs/70-state/as-built.adoc). Do not arbitrarily realign them or delete legacy history.

### Target GitHub enforcement

An authorized organization administrator should configure rules for the three lifecycle branches: require PRs and maintainer-controlled updates, block deletion and force push, resolve review discussions, dismiss stale approvals where appropriate, and require established, reliable CI checks. Prefer merge commits and disable unauthorized bypasses. Configure required code-owner reviews only when the actual reviewer arrangement is viable; do not lock a sole owner out or simulate independent reviews. No mandatory check may be named before the corresponding workflow exists and passes. Review permissions and rulesets separately before enabling them.

## 4. Issues, PRs and acceptance

GitHub Issues hold objectives, requirements, scope, acceptance criteria, blockers and decisions. GitHub Projects may hold status and priority; they are not a second specification. Long-term direction belongs in [goals](docs/10-product/goals.adoc), not in a parallel backlog.

- Use the existing issue whenever its scope fits. Split work only for an independent acceptance boundary, distinct responsibility or dependency.
- Use `issue/<N>-<short-name>` and the [PR template](.github/pull_request_template.md). Link with `Implements #N`, not automatic closing keywords. Promotions identify their exact source and acceptance evidence.
- Distinguish proposed, local, integrated, verified and accepted work. A PR merge is not proof of release, deployment or satisfaction of an umbrella issue.
- A maintainer closes an issue explicitly only after all of its criteria in the relevant environment are met or the owner explicitly accepts a documented limitation.
- Keep a durable decision record in the relevant issue and canonical documentation when the decision changes requirements, architecture or policy. Chat/AI memory is not a project record.

## 5. Changes to governance and technical boundaries

Changes to these policies, licensing, code ownership, access control, secrets, release/deployment architecture or security-sensitive behavior require explicit owner approval, normal PR review and separate authorization for any external setting change. Document exceptions with their scope and expiry; never generalize a one-off decision.

The repository's [MIT License](LICENSE) is preserved. It applies to material the rights holder is entitled to license; it does not grant rights to third-party names, trademarks, artwork, game content or other material whose rights have not been established. Do not add or distribute unverified third-party content as open-source material.

See [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md) and [docs/index.adoc](docs/index.adoc).
