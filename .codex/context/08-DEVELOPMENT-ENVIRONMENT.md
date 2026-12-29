# Development environment

## Canonical configuration

| Surface | Owner |
| --- | --- |
| Python supported version, dev/runtime/visual groups, Ruff, Pyright, pytest, Hatchling distribution config | [pyproject.toml](../../pyproject.toml) |
| Development interpreter | [.python-version](../../.python-version) |
| Desktop acceptance interpreters | [tests/e2e/desktop/.python-version](../../tests/e2e/desktop/.python-version), [tests/e2e/desktop/minimum/.python-version](../../tests/e2e/desktop/minimum/.python-version); each agrees with its `pyproject.toml` and `uv.lock` |
| CI uv version (checksums supplied by the pinned setup action) | [requirements.txt](../../.github/requirements.txt) |
| Resolved Python dependencies including the build group | [uv.lock](../../uv.lock) |
| Frontend scripts, dependencies, package manager, resolution and TypeScript | [package.json](../../frontend/package.json), [pnpm-lock.yaml](../../frontend/pnpm-lock.yaml), [pnpm-workspace.yaml](../../frontend/pnpm-workspace.yaml), [tsconfig.json](../../frontend/tsconfig.json) |
| Vite build and resource path | [vite.config.ts](../../frontend/vite.config.ts) |
| Dependency update policy | [renovate.json](../../renovate.json), [dependency update guide](../../docs/dependency-updates.md) |
| Runner setup, commands and installed-package checks | [CI](../../.github/workflows/ci.yml) |
| Python navigation | [.serena/project.yml](../../.serena/project.yml) |
| Version | [_version.py](../../src/anki_toolkit/_version.py) |

Use the current files for exact versions rather than a private machine snapshot. The project requires Python 3.13 or newer (the authoritative minimum is `requires-python` in [pyproject.toml](../../pyproject.toml), and this architectural summary must be updated with it); the development interpreter is declared separately; Renovate proposes runtime updates without changing the compatibility minimum. Runtime dependency resolution is distinct from dev and optional visual tools; Node and pnpm are build-time tools, not installed-Anki runtime requirements. The frontend build emits resources before Hatchling builds distributions. The wheel packages the Python package and generated configuration and card resources; the sdist uses an explicit include list in pyproject.toml. Agent context, local materials and Serena are outside that declared distribution scope. Do not change packaging simply because a tracked agent document is added.

[Contributing](../../CONTRIBUTING.md) owns development setup/build commands; [installation](../../docs/installation.md) owns user setup and [visual testing](../../docs/visual-testing.md) owns additional visual test commands. Follow [CI](../../.github/workflows/ci.yml) for exact commands and their order: verify the Python lockfile, synchronize the locked development, visual and build groups from wheels without restoring external uv caches, use the locked backend for editable installation and offline distribution builds, install frontend dependencies from the lockfile, check types and build frontend resources, perform Python and applicable browser checks, then build distributions and verify the installed wheel in an isolated environment. Use the actual workflow and frontend package scripts rather than copying their commands or version pins into this context. Work in an isolated project environment as required by [AGENTS.md](../../AGENTS.md#assignment-scope-and-outcome); do not change global tooling, system configuration or user data to make a task pass. The local workspace is described in [01](01-PROJECT-MAP.md). Verification scope is in [07](07-VERIFICATION.md).

## Versioning

The following is the mandatory versioning policy delegated by [AGENTS.md](../../AGENTS.md#versioning).

- The single source of the version is `src/anki_toolkit/_version.py`, used by the build, the package and the CLI. A second editable source is forbidden.
- The basis is [SemVer 2.0.0](https://semver.org/). Public contracts are the documented CLI, configuration, Anki template integration, supported data formats and other established interfaces.
- The unit of versioning is an independent assignment with its own outcome and completion boundary, **not a PR, commit, stage or iteration**. After publication and delivery of the final report, the next assignment (including fixing defects of your own after review) is a new task. Until the fix and its checks are delivered, such work is an iteration without bumping the version again for a result already accounted for. A common Draft, branch, directory and PR number do not prove continuation of the task.
- Respect the owner's classification; do not reclassify an independent task — including a separate fix — as an iteration retroactively. Establish the classification yourself from the assignment, the available history and the fact that the previous result was delivered. If a doubt remains specifically about the classification and there is no explicit owner decision, treat the work as an independent task (raising at least `PATCH` when there are semantic grounds); record the reasoning. Do not ask about the classification or the level only because of a doubt; separate consent for a major version still applies. If the required bump goes beyond the permitted boundaries, do not replace it with a lower one in order to publish.
- The development agent chooses the level from the cumulative actual result relative to the state **before this task**, not relative to the base, the PR start or the first commit. Consider behavior, contracts and compatibility; choose the highest justified bump and do not sum levels. In parallel work the decision is made by one coordinator after integration.
- For a stable version, incompatibility is `MAJOR`, a compatible extension is `MINOR`, a compatible fix is `PATCH`; take into account deprecating an API and substantial internal improvements. `MAJOR` resets `MINOR` and `PATCH`, `MINOR` resets `PATCH`. For `0.x.y` the contracts are unstable: choose `MINOR`/`PATCH` by the nature of the changes without mechanically applying the stable API rules. Moving to `1.0.0` or another major version requires the owner's explicit consent.
- Keeping the version is allowed when there are no sufficient semantic grounds; a common PR, the absence of a merge, tag or release is not a ground. Bump before the final publication. In iterations consider the initial version, the bump already made and the whole result; restore a missed bump before the final publication without rewriting history and without artificial intermediate commits, tags or releases. Do not substitute the contents of a released version under the same number.
- In the final report, state the previous and the new version and the reasoning; when the version is kept, state the reason.
- Do not introduce automatic level selection by Conventional Commits, task type or branch; a bump after every commit/iteration; Semantic Release, Release Please and the like; deriving versions from tags or releases; a separate versioning skill or a CI validator that mandates a version change on any code edit. Format and consistency checks of the version representations are permitted.

## Code navigation

The following rules apply before Python semantic navigation, including read-only review. They are delegated by [AGENTS.md](../../AGENTS.md#code-navigation).

- For semantic navigation over Python (definitions, references, implementations, calls, symbol and type information, symbol overview) prefer Serena via its directly configured MCP server (`mcp__serena__*`). `rg`/`grep`/`glob` and targeted reading are for text, strings, configuration, non-Python files and a fallback when Serena is unavailable.
- Call `mcp__serena__initial_instructions` if its instructions and session ID are not already in the conversation, `mcp__serena__activate_project` with the absolute repository path, and `mcp__serena__serena_repl` for semantic operations and symbol-level edits.
- Serena is a REPL with the object `s`: request `s.info("<facade>")` before using an unfamiliar facade and `s.info("<facade>.<method>")` before using a rare method or processing its return value. Never assume method names, parameters or return types.
- When Serena is unavailable, fails or its LSP is still indexing, use text search and state the limitation explicitly. An empty LSP response does not prove that symbols or errors are absent.

## Python: LSP and checks

The following rules apply to the corresponding Python actions; they are delegated by [AGENTS.md](../../AGENTS.md#python-lsp-and-checks).

- For Python only: solve semantic questions first through Serena as described in the [Code navigation](#code-navigation) above. It starts `pyright-langserver` through `uvx` itself; do not start a separate LSP and do not change the Serena configuration without a direct assignment.
- LSP does not replace checks. After significant Python changes run the project's standard lint, format check, configured type checker and `pytest` on the affected tests. Use `ruff` for lint/format if the project defines it, and the configured `pyright`/`basedpyright`/`mypy`; take the exact commands from the actual configuration and CI. Determine the other applicable checks from the contract and the risks.
- Do not disable rules to get a green run; `# noqa` and `# type: ignore` are allowed pointwise with the rule code. Do not change the configuration of linters, type checkers or `requires-python` without a direct assignment.
- When the assignment is to change the project, choose and add a new Python dependency yourself if it is justifiably necessary for the assigned result, is compatible with the given stack and contracts and does not require a separate permission (for example, a paid service, a new system requirement or a change to the agreed architecture). Update the related declarations and the dependency lock file, verify compatibility and explain the choice. Do not add dependencies for convenience, unrelated improvements or to bypass checks. The general permissions to install tools and change the environment are in the [Assignment, scope and outcome](../../AGENTS.md#assignment-scope-and-outcome) section of AGENTS.md.
- Code practices are owned by `python-best-practices`; external instructions may supplement them but do not remove the project requirements and do not replace the checks.

Use [python-best-practices](../../.agents/skills/python-best-practices/SKILL.md) for the applicable practices and [verification](07-VERIFICATION.md) for evidence; neither replaces the rules above.

## Distribution

Release tags are derived from the canonical project version. Tags and published releases must never determine the project version. Collect meaningful changes without a bump under Unreleased in [CHANGELOG.md](../../CHANGELOG.md). When the version increases, add a unique section in descending version order. Record user-facing changes once. Release notes combine all sections since the last public release. Preserve published sections and avoid speculative dates. Routine dependency PRs need no entry. The CI publication jobs use the accepted wheel-derived archive and the Russian [operations guide](../../docs/release.md).
