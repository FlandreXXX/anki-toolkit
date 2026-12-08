# Development environment

The local and CI environment: Python and uv, Node and pnpm, tool configuration, the
build and packaging contract, the version policy, Serena and the Python LSP, and the
boundaries of the local environment. The commands for the visual stand are in
[`docs/visual-testing.md`](../../docs/visual-testing.md); the live Anki run is in
[`docs/pitch-accent-testing.md`](../../docs/pitch-accent-testing.md).

Nothing here is a snapshot of one machine. Every statement is tied to a tracked
file — `pyproject.toml`, `.python-version`, the lock files, `frontend/package.json`,
`.serena/project.yml`, `ci.yml` — and that file wins when they disagree.

## Python

| Fact | Owner |
| --- | --- |
| Supported interpreter: `requires-python = ">=3.13"`; development and CI pin 3.13 in `.python-version` | `pyproject.toml`, `.python-version` |
| Runtime dependency: `jsonschema` with a version range; the exact resolution is in `uv.lock` | `pyproject.toml`, `uv.lock` |
| Development group: `ruff`, `pyright`, `pytest`, `pytest-benchmark`, exact pins | `[dependency-groups].dev` |
| Visual group: Pillow and Playwright | `[dependency-groups].visual` |
| Build backend: `hatchling`, pinned exactly in `[build-system].requires` | `pyproject.toml` |
| Test entry point: `pytest` with `testpaths = ["tests"]` and `addopts = "-q"` | `[tool.pytest.ini_options]` |

The `visual` group is not only for captures: the default suite imports it too. `tests/test_visual_images.py` starts with `pytest.importorskip("PIL")`, so without Pillow the whole image-comparison suite is skipped silently, and `tests/test_visual_browser.py` skips on a missing `playwright` package and again on `ANKI_TOOLKIT_BROWSER_CHECK != "1"`. That is why CI installs the group (`uv sync --locked --group visual`) and runs every later Python step as `uv run --group visual ...`; a plain `uv sync --locked` produces a run in which those suites report as skipped rather than passing. Installing the group is still not the same evidence as the visual coverage: the Chromium scenarios need a browser binary (`playwright install --with-deps chromium`) and a separate CI step, and the native loop needs the container image. Read [`07`](07-VERIFICATION.md) for which of these proves what.

`uv` is the standard manager: `uv lock` and `uv sync --locked` are the supported
operations, and `uv lock --check` is the first CI step for exactly this reason.
Adding a dependency means editing the declaration, refreshing the lock and
explaining the choice; hand-editing `uv.lock` is not an option.

The core keeps a standard-library-only dependency set. That is a design constraint,
not an accident: `core` is imported by the Anki add-on inside Anki's own interpreter
and by the CLI, so a dependency added there is paid twice.

## Node and pnpm

| Fact | Owner |
| --- | --- |
| Node 24 | `ci.yml` (`actions/setup-node`) |
| The pnpm version, installed globally in CI | `ci.yml`, `frontend/package.json` `packageManager` |
| Lockfile-based install: `pnpm --dir frontend install --frozen-lockfile` | `frontend/pnpm-lock.yaml` |
| Type check: `pnpm --dir frontend check` (`svelte-check`) | `frontend/package.json`, `frontend/tsconfig.json` |
| Build: `pnpm --dir frontend build` (Vite) | `frontend/package.json`, `frontend/vite.config.ts` |
| Release-age exception for the pinned Svelte | `frontend/pnpm-workspace.yaml` |

The frontend must be built **before** the Python distribution, because the wheel
packages the built bundle as an artefact. A distribution built from a clean
checkout without the frontend build contains no window resources; the CI ordering
and the packaging steps exist to make that visible.

## Tool configuration

| Tool | Configuration | Notes |
| --- | --- | --- |
| `ruff` | `[tool.ruff]` and `[tool.ruff.lint]`: line length, target version, sources, rule selection and the per-file ignores for Russian text all live in `pyproject.toml` | format check and lint are separate CI steps; read the current values from the configuration |
| `pyright` | `[tool.pyright]`: mode, include and exclude paths | no separate configuration file |
| `pytest` | `[tool.pytest.ini_options]`, `tests/benchmarks/conftest.py` for the benchmark options | the default run must stay free of external network access and of a live Anki instance; the local prerequisites (Node.js, a loopback socket stack) are listed in [`07`](07-VERIFICATION.md) |
| Vite | `frontend/vite.config.ts` | output directory, fixed asset names and the browser build target |
| CodeRabbit | `.coderabbit.yaml` | manual review only, path filters, per-area code guidelines |

`# noqa` and `# type: ignore` are permitted locally, with the specific rule
identifier. Weakening a rule to obtain a passing check run, or changing an analyzer
configuration, is not a way to pass a check.

## Build and packaging

`[tool.hatch.build.targets.wheel]` packages `src/anki_toolkit` and includes
the configuration bundle under the package `resources` directory as artefacts — that is how the built
window reaches the wheel. `[tool.hatch.build.targets.sdist]` uses an explicit
`only-include` list: `src/anki_toolkit`, `frontend`, `tests`, `docs`, `README.md`,
`LICENSE`, `pyproject.toml`, `uv.lock`. The agent context and `.serena/` are
deliberately not part of the sdist; `docs/` is, because the README links into it.

The consequence for agent infrastructure: adding or moving files under
`.codex/context/` or `.agents/` never changes the distribution contents, and there is
no reason to touch the packaging lists for it. Changing what ships is a separate
contract with its own review.

`uv build` produces the wheel and the sdist; CI then proves the wheel installs with
`--no-deps` into a clean environment whose runtime dependencies were installed from
a hashed export, and that the installed package serves its resources and schemas.

## Version policy

This section is the delegated owner of the SemVer policy: the obligation and the ban on substituting a lower bump are stated in `AGENTS.md`, section "Versioning", and the concrete rules a version decision follows are stated here. A version decision is easy to get wrong and it is not a matter of taste.

- **The single source is `src/anki_toolkit/_version.py`.** The build reads it,
  the package re-exports it, the CLI prints it. A second editable source is
  forbidden; `pyproject.toml` declares the version dynamic and `uv.lock` stores no
  project version, so there is nothing else to keep in step. CI compares the source,
  the installed module, the distribution metadata and both entry points.
- **The basis is [SemVer 2.0.0](https://semver.org/).** Public contracts are the
  documented CLI, the configuration document, the Anki template integration, the
  supported data formats and other established interfaces.
- **The unit of work for versioning purposes is an independent assignment** with its
  own outcome and completion boundary — not a PR, a commit, a stage or an iteration.
  After the publication and the final report of a task, the next assignment, including
  fixing your own defects found in review, is a new task. Until the fix and its checks
  are delivered, such work is an iteration and does not bump the version again for a
  result already accounted for. A shared draft pull request, branch, directory or PR
  number does not prove that a task is a continuation.
- **Classify the assignment independently.** Respect the owner's classification, but do not reclassify an independent task as an iteration retroactively; establish it from the assignment, the history and whether the previous result was delivered. If a doubt remains and there is no explicit owner decision, treat the work as an independent task (at least `PATCH` when the change has a semantic impact) and record the reasoning. Do not ask only because of the doubt. Consent is required only for a major version. **If the required bump goes beyond the permitted boundaries, do not replace it with a lower one in order to publish.**
- **Choose the level from the cumulative result** relative to the state before this
  task, not relative to the branch point or the first commit. Weigh behaviour,
  contracts and compatibility; take the highest justified bump and never sum levels.
  In parallel work one coordinator decides after integration.
- For a stable version, an incompatibility is `MAJOR`, a compatible extension is
  `MINOR`, a compatible fix is `PATCH`; deprecating an API and substantial internal
  improvements count. `MAJOR` resets `MINOR` and `PATCH`; `MINOR` resets `PATCH`. For
  `0.x.y` the contracts are unstable: choose `MINOR` or `PATCH` by the nature of the
  change without mechanically applying the stable rules. Moving to `1.0.0` or another
  major requires the owner's explicit consent.
- **Keeping the version is allowed** when there are no sufficient semantic grounds; a
  common PR, the absence of a merge, tag or release is not a ground. Bump before the
  final publication. In an iteration consider the initial version, the bump already
  made and the whole result; restore a missed bump before the final publication
  without rewriting history and without artificial intermediate commits, tags or
  releases. Never reuse a released number for different contents.
- **Report** the previous and the new version with the reasoning; when the version is
  kept, state why.
- **Do not introduce** automatic level selection from Conventional Commits, task
  type or branch; a bump after every commit or iteration; Semantic Release, Release
  Please and the like; a mandatory binding to tags or releases; a separate versioning
  skill; or a CI validator that demands a version change on any code edit. Format and
  consistency checks of the version representations are allowed.

A documentation-and-agent-infrastructure change normally has no semantic grounds for
a bump: it changes neither behaviour nor a public contract. That conclusion is a
decision under this policy, not an exemption from it, and it is reported as such.

## Serena, MCP Manager and the Python LSP

This section is the delegated owner of the Serena procedure: `AGENTS.md`, section "Code navigation", states the obligation and the fallback, and the concrete connection procedure, the REPL discipline and the configuration boundary are stated here. Semantic questions about Python — definitions, references, implementations, calls, symbol or type information, a symbol overview — go to Serena through MCP Manager, before any text search. `rg`/`grep`/`glob` and targeted reads remain the route for text, literals, strings, configuration, non-Python files and for a fallback when the language server is unavailable.

- Discover and call the server only through the MCP Manager interface the session actually exposes: `ws_mcp_list` lists servers and tools, `ws_mcp_detail` reads one tool's exact parameter schema, and `ws_mcp_call` invokes it by the full server name and the bare tool name. In a session whose tools are named differently, use its equivalent documented interface — never a short-circuit through a prefixed tool name that bypasses the manager, and never a direct call that skips discovery and the schema check.
- Read the server's usage instructions with `initial_instructions` before the first Serena call of a session, and activate the repository with `activate_project` so the index covers the current working copy. Discovery, the schema check and activation are prerequisites, not optional courtesies.
- Serena exposes a REPL with the object `s`. Ask `s.info("<facade>")` before using an unfamiliar facade and `s.info("<facade>.<method>")` before a rare operation. Do not invent methods, arguments or results from memory, and do not treat the REPL as a sandbox that lifts a permission the session does not have.
- Serena starts `pyright-langserver` itself through `uvx`. Do not start a second language server and do not change `.serena/project.yml` without a direct assignment; the project file is configuration, not a per-task knob.
- When Serena is unavailable, fails or is still indexing: use text search, state the limitation explicitly, and remember that an empty LSP answer never proves the absence of a symbol or an error. All required checks still apply.

The LSP does not replace checks. After significant Python changes, run the repository's own lint, format check, type check and `pytest` on the affected tests; related Anki behaviour is covered by the contract tests described in [`07`](07-VERIFICATION.md).

## Local environment boundaries

- Install what the project declares, through its own managers, into an isolated
  project environment. A project virtual environment is not a sandbox: installing or
  building a dependency may execute third-party code with the process's rights, so
  install declared dependencies from declared and pinned sources and do not hand
  credentials or external access to an installer.
- Do not change the global environment, system packages, user data or external
  systems beyond the granted powers. Temporary verification tools in isolation and a
  per-run `PATH` are acceptable when they are necessary, safe and permitted.
- Do not change linter, type checker or `requires-python` configuration without a
  direct assignment.
- `.codex/local/` is the local task area and is ignored by Git; permanent rules live
  in `AGENTS.md` and `.agents/`, technical context in `.codex/context/`. Details of
  the task directory layout are in [`01`](01-PROJECT-MAP.md) and
  [`pr-lifecycle.md`](../../.agents/skills/git-workflow/references/pr-lifecycle.md),
  § 2.

## Serena configuration summary

`.serena/project.yml` selects the `python` language server, UTF-8, the repository
root as workspace, honours `.gitignore`, and does not enable read-only mode. It
carries no per-task state. If a check depends on Serena's behaviour, that dependency
belongs to the diagnosis, not to the verification contract.
