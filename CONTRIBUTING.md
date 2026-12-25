# Contributing to Karak 1

Thank you for helping improve this project. Read [GOVERNANCE.md](GOVERNANCE.md) for role and merge authority, and [SECURITY.md](SECURITY.md) for private vulnerability reporting.

## Getting started

Public contributors fork the repository and submit PRs from their fork. Authorized contributors may work on normal branches in the official repository. Maintainers alone may merge, under the owner-approved rules.

1. Find or open an issue; obtain agreement on non-trivial scope and approval for any security-sensitive, architectural, game-rule, dependency or deployment changes.
2. Check for local changes before switching or fetching. Start from the current official `development` branch. In a fork, use the official repository as upstream.
3. Create `issue/<N>-<short-name>` from the official development baseline.
4. Inspect the relevant contracts and tests. Implement one coherent change and update applicable documentation in the same contribution.

## Local development and verification

Python 3.10+ is declared in [pyproject.toml](pyproject.toml); check the actual interpreter and installed dependencies. Use a disposable virtual environment. From the repository root:

```bash
python3 --version
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[test,build]'
.venv/bin/python -m pytest
```

For a packaging-related change, run `.venv/bin/python -m build` and verify the resulting wheel installs in an isolated environment, includes intended runtime resources only, and starts from outside the source checkout. Do not commit build output. The optional SHMC integration depends on the separately distributed `shmc-auth-client`; use the documented integration setup only for work that needs it.

For a browser check, read [portable deployment](docs/portable_deployment_configuration.adoc). Copy the loopback example `config/profiles/local-pc.example.env` to an untracked instance file under `config/instances/` and set a disposable local-only signing secret privately. Do not use the example placeholder as a real secret or print it. Use a free loopback port and one worker:

```bash
.venv/bin/karak-server --config config/instances/local-play.env --check-config
.venv/bin/karak-server --config config/instances/local-play.env
```

Open the matching loopback URL in a browser. Exercise only the relevant flows first; for lifecycle/runtime changes include create/join as applicable, lobby, active play, results, refresh, multiple clients and denied/out-of-date operations. For LAN work, use the [trusted-LAN guide](docs/trusted_lan_hosting.adoc) and explicit operator approval. Do not test against production. The commands above are a source-derived baseline, not a guarantee of current test success.

Record the revision, commands, environment, counts/results and limitations. Add focused regression tests for changed behavior; do not mask failures or weaken tests to pass. Document known unrelated failures rather than silently repairing them in the same issue.

## Documentation and content

Write maintained human-oriented docs in native AsciiDoc under `docs/`. Use the [documentation index](docs/index.adoc) and [conventions](docs/00-front/conventions.adoc). Platform-facing files retain their native formats. One topic has one authoritative document; link instead of duplicating requirements. Do not replace historical evidence to match a new decision.

Only contribute material you have the right to submit under the [MIT License](LICENSE) or that is separately and clearly licensed for its intended use. The project does not claim ownership of other parties' intellectual property. Identify provenance and licensing for contributed assets before they are accepted. Do not redistribute proprietary scans, artwork, text, recordings, or other unverified material. Do not commit large source art, backups, build artifacts, secrets or machine-specific configuration.

## Pull requests and Git

- Use the PR template and `Implements #N`. Do not use GitHub auto-closing keywords; the maintainer closes issues explicitly after acceptance.
- Provide issue scope, rationale, files/areas affected, verification including omissions, security/compatibility impact and dependencies. Keep changes small; no unrelated cleanup.
- Run `git diff --check`, inspect staged/unstaged changes and report the resulting status. Stage specific approved files.
- Commit messages: `type: short summary (#N)`, e.g. `docs: document runtime configuration (#12)`. Maintainer-authored commits should be signed using the maintainer's configured signing identity; never fake a signature or borrow keys. Public contributors are encouraged to sign; any stronger requirement must be announced and enforced by the owner. Attribute substantive AI assistance accurately (including a supported `Co-Authored-By` trailer where appropriate), and describe it in the PR.
- AI-assisted work follows the same scope, verification and review requirements as human-authored changes. You remain responsible for understanding and validating it. Follow [AGENTS.md](AGENTS.md) when using assistants.
- The owner/authorized maintainer reviews and accepts the PR; ordinary PRs do not authorize releases. See the [branch model](GOVERNANCE.md#3-git-branch-and-promotion-model).

Be respectful and constructive. Maintainers may moderate irrelevant, abusive, unsafe or spam contributions.
