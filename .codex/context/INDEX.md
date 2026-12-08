# Agent context index

Entry point for the durable technical context of `anki-toolkit`. These documents
answer *where the owner of a behaviour is, which contracts a change touches and
how the result is verified*. They do not restate the public product documentation,
the skills' procedures or the normative rules.

- The normative contract for any agent is [`AGENTS.md`](../../AGENTS.md). It is
  not optional and it is not replaced by this folder.
- The public, user-facing documentation is `README.md` and `docs/`. It owns the
  product behaviour as users see it; this folder owns the *navigation* to it.
- The procedures (Git, tests, debugging, visual loop, Python practice, CodeRabbit)
  are owned by [`.agents/skills/`](../../.agents/skills/) and are never duplicated
  here.

## How to use this folder

1. Read [`AGENTS.md`](../../AGENTS.md) — the language, scope, precedence, publication
   and evidence rules apply to every task and are not repeated per task.
2. Classify the task with the routing table below or with the documents responsible for each subject.
3. Open **only** the primary document and the additional documents whose activation
   condition is actually met. Reading all nine files is not required and is not a
   substitute for classifying the task.
4. Treat these documents as a map: confirm every claim against the code, the
   configuration and the tests of the current branch before relying on it.
5. Load the skill the routing table names *before* the step that needs its procedure.

A task that matches no row starts from
[the project map](01-PROJECT-MAP.md): it locates the owner of the code path, and
the owner's module docstring and tests name the contract.

## Documents responsible for each subject

| Document | Area of responsibility |
| --- | --- |
| [`INDEX.md`](INDEX.md) | task routing, activation conditions, required routes, which document and skill to open for a given task |
| [`01-PROJECT-MAP.md`](01-PROJECT-MAP.md) | tracked repository layout, purpose of each directory, entry points, source vs. build artefact vs. user data vs. local artefact, where permanent and local agent materials live |
| [`02-CORE-ARCHITECTURE.md`](02-CORE-ARCHITECTURE.md) | the shared core, dependency direction, configuration model, path contract, error kinds, text normalisation, CLI surface and public boundaries |
| [`03-DICTIONARIES.md`](03-DICTIONARIES.md) | dictionary data lifecycle: sources, archive formats and schemas, JMdict, lexical facts, user entries, SQLite storage, index, lookup, priorities, updates, diagnostics, recovery |
| [`04-PITCH-ACCENT.md`](04-PITCH-ACCENT.md) | the path from a query to a result: input grammar, reading resolution, morae, tone contours, dictionary evidence, statuses, ambiguity, and the boundary to the visual representation |
| [`05-ANKI-INTEGRATION.md`](05-ANKI-INTEGRATION.md) | Anki registration and launch, configuration window lifecycle, the Python adapter, UI model, bridge transport, resources, and the Anki Desktop environment boundary |
| [`06-FRONTEND.md`](06-FRONTEND.md) | the Svelte application: pages, components, state, bridge contract from the JavaScript side, geometry owner, styling, bundle build, and its links to Python contracts and to visual/native checks |
| [`07-VERIFICATION.md`](07-VERIFICATION.md) | the map of existing tests and of the contracts they prove, the split between CI, opt-in runs and local evidence, and routing to the skills that own evidence choice |
| [`08-DEVELOPMENT-ENVIRONMENT.md`](08-DEVELOPMENT-ENVIRONMENT.md) | Python/uv, Node/pnpm, tool configuration, build and packaging, version policy, Serena and the Python LSP, and the boundaries of the local environment |

Owners outside this folder:

| Owner | Owns |
| --- | --- |
| [`AGENTS.md`](../../AGENTS.md) | language, scope and escalation, rule precedence, publication authority, verification requirements, accurate reporting |
| [`README.md`](../../README.md), `docs/` | public product contracts and user guides |
| [`.agents/skills/git-workflow/`](../../.agents/skills/git-workflow/SKILL.md) | branch, index, commit, push, remote SHA check, Draft PR, Draft/Ready, merge, cleanup |
| [`.agents/skills/testing/`](../../.agents/skills/testing/SKILL.md) | choice of sufficient evidence, test design, isolated E2E stands |
| [`.agents/skills/systematic-debugging/`](../../.agents/skills/systematic-debugging/SKILL.md) | diagnosis of defects and unexpected failures |
| [`.agents/skills/visual-development/`](../../.agents/skills/visual-development/SKILL.md) | the iterative loop for user-visible interface work and visual acceptance |
| [`.agents/skills/python-best-practices/`](../../.agents/skills/python-best-practices/SKILL.md) | Python design, idioms, reliability, dependencies |
| [`.agents/skills/coderabbit-review/`](../../.agents/skills/coderabbit-review/SKILL.md) | an explicitly requested CodeRabbit cycle |
| [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) | the executable, CI-authoritative sequence of checks |
| [`pyproject.toml`](../../pyproject.toml), [`frontend/package.json`](../../frontend/package.json) | versions, pins, tool configuration, test and build entry points |

## Routing by task

Columns: **Primary** — open first. **Also** — open only when the stated condition
is met. **Skill** — load before that step. **Contracts** — the code and configuration
whose behaviour the change must honour. **Evidence** — the kind of check that can
prove the result; the exact commands are owned by `07-VERIFICATION.md`, the
configuration and CI.

| Task | Primary | Also, when | Skill | Contracts | Evidence |
| --- | --- | --- | --- | --- | --- |
| Core change: configuration model, defaults, merge, validation, errors, paths, text normalisation | [`02`](02-CORE-ARCHITECTURE.md) | the change alters the JSON shape or a default → [`docs/configuration.md`](../../docs/configuration.md); the CLI output changes → [`02`](02-CORE-ARCHITECTURE.md) CLI section | `python-best-practices`; `testing` for new behaviour | `src/anki_toolkit/core/config.py`, `core/errors.py`, `core/paths.py`, `core/text.py` | `tests/test_config_model.py`, `tests/test_config_io.py`, `tests/test_version_and_paths.py`; `ruff`, `pyright`, `pytest` |
| CLI surface: subcommand, flag, exit code, JSON document, human output | [`02`](02-CORE-ARCHITECTURE.md) | the command is dictionary- or pitch-related → [`03`](03-DICTIONARIES.md) or [`04`](04-PITCH-ACCENT.md); the document shape changes → the public doc of that area | `python-best-practices`; `testing` when the command behaviour changes and needs evidence | `src/anki_toolkit/cli/main.py`, `cli/dictionary.py`, `cli/pitch.py`; `src/anki_toolkit/__main__.py` | `tests/test_cli.py`, `tests/test_dictionary_cli.py`; a run of the built package from a directory outside the repository |
| Dictionary source, archive format, schema, JMdict, storage, index, priorities, updates, recovery | [`03`](03-DICTIONARIES.md) | the change touches the CLI mapping → [`02`](02-CORE-ARCHITECTURE.md); it touches reading selection → [`04`](04-PITCH-ACCENT.md); storage format changes → a migration and recovery review | `python-best-practices`; `testing` when the behaviour changes and needs evidence; `systematic-debugging` for a corrupt or unexpected state | `src/anki_toolkit/dictionaries/`; the vendored schemas in `src/anki_toolkit/dictionaries/schemas/`; [`docs/dictionaries.md`](../../docs/dictionaries.md) | the `test_dictionary_*` and `test_jmdict` suites under `tests/`; synthetic archives only, no user data |
| User entries: hand-written contours, editor semantics, `legacy`/`current` identification | [`03`](03-DICTIONARIES.md) | the visible editor behaviour changes → [`06`](06-FRONTEND.md) and `visual-development` | `python-best-practices`; `testing` when the stored contract changes and needs evidence; `visual-development` when the editor is touched | `src/anki_toolkit/dictionaries/user.py`, `dictionaries/service.py`, `anki/ui_model.py`; [`docs/user-entries.md`](../../docs/user-entries.md) | `tests/test_dictionary_storage.py`, `tests/test_ui_model.py`, `tests/test_visual_browser.py` |
| Linguistics: input grammar, reading resolution, morae, tone interpretation, status document | [`04`](04-PITCH-ACCENT.md) | the reading arrives from the dictionary layer → [`03`](03-DICTIONARIES.md); the result is displayed → [`06`](06-FRONTEND.md) | `python-best-practices`; `testing` when the resolution or the document semantics changes and needs evidence | `src/anki_toolkit/modules/pitch_accent/`; [`docs/pitch-accent.md`](../../docs/pitch-accent.md) | `tests/test_pitch_accent.py`, `tests/test_pitch_readings.py`; the reference verifier for end-to-end claims |
| Anki adapter: registration, window, bridge, background jobs, cancellation | [`05`](05-ANKI-INTEGRATION.md) | the change also edits the Svelte side → [`06`](06-FRONTEND.md); it changes a UI-model payload → the same document, bridge section | `python-best-practices`; `testing` when the bridge contract changes and needs evidence; `visual-development` for anything visible | `src/anki_toolkit/anki/`, `src/anki_toolkit/__init__.py`; [`docs/configuration.md`](../../docs/configuration.md) Anki window section | `tests/test_config_dialog.py`, `tests/test_ui_contract.py`, `tests/test_ui_model.py`; native capture for visible behaviour |
| Frontend, bridge payload, page, component, state | [`06`](06-FRONTEND.md) | the payload is produced in Python → [`05`](05-ANKI-INTEGRATION.md); the geometry changes → this row's next condition | `visual-development` for any visible effect; `testing` when the interface behaviour changes and needs evidence | `frontend/src/`, `frontend/vite.config.ts`, `frontend/package.json`; `src/anki_toolkit/anki/ui_model.py` | `pnpm --dir frontend check`, `pnpm --dir frontend build`, `tests/test_ui_contract.py`, `tests/test_visual_browser.py` |
| Visual geometry of the tone contour: layout, stroke, corners, gradient, tail | [`06`](06-FRONTEND.md) | a Python value feeds the style → [`02`](02-CORE-ARCHITECTURE.md) and the `DISPLAY_RANGES` contract | `visual-development`; `testing` when the geometry contract changes and needs independent expectations | `frontend/src/lib/pitch/contour.ts`, `frontend/src/lib/components/PitchContour.svelte`, `src/anki_toolkit/core/config.py` | `tests/test_contour_geometry.py`, `tests/test_ui_contract.py` (display ranges), and a capture inside the real Anki window; `tests/benchmarks/test_visual_benchmarks.py` measures page readiness, PNG capture and PNG comparison only, not geometry |
| Tests, fixtures, E2E stands, benchmarks | [`07`](07-VERIFICATION.md) | the stand needs an Anki build or a dictionary → the same document, opt-in sections; the run is an isolated container → `testing` | `testing` | `tests/`, `tests/benchmarks/`, `tests/e2e/` | the chosen run itself; never a substitute for the mandatory CI set |
| Build, packaging, distribution contents, dependency pins | [`08`](08-DEVELOPMENT-ENVIRONMENT.md) | the frontend bundle is part of the artefact → [`06`](06-FRONTEND.md) | — | `pyproject.toml` (`[tool.hatch.build]`), `uv.lock`, `frontend/pnpm-lock.yaml` | `uv lock --check`, `uv build`, the wheel and sdist contents; the CI packaging steps |
| Version change | [`08`](08-DEVELOPMENT-ENVIRONMENT.md), section "Version policy" | the change is an iteration of an already accounted result → the same section | — | `src/anki_toolkit/_version.py` as the only source | `tests/test_version_and_paths.py`; the four representations compared in CI |
| Public documentation: `README.md`, `docs/` | [`01`](01-PROJECT-MAP.md) | the described behaviour belongs to a subsystem → the matching document | — | the document being edited and the behaviour it describes | a read of the described code path; no product change is implied by a documentation task |
| Agent infrastructure: `AGENTS.md`, `.codex/context/`, `.agents/skills/` | this file | the change routes work differently → this file and the affected document; the change touches a skill → that skill's own contract | — | [`AGENTS.md`](../../AGENTS.md), `.codex/context/`, `.agents/skills/` | link and path resolution against the current tree; no product check is claimed |
| Diagnostics of a defect, a failing check or an unexpected state | [`07`](07-VERIFICATION.md) for the check map | the defect belongs to a subsystem → the matching document | `systematic-debugging` | the failing code path and its tests | reproduction plus the affected checks after the fix |
| Publication: commit, push, PR, Draft/Ready, merge | `.agents/skills/git-workflow/` | the version must change → [`08`](08-DEVELOPMENT-ENVIRONMENT.md) | `git-workflow` | [`AGENTS.md`](../../AGENTS.md), section "Git and publication" | the exact remote SHA; the checks that actually ran |
| Explicitly requested CodeRabbit cycle | `.agents/skills/coderabbit-review/` | the findings touch a subsystem → the matching document | `coderabbit-review` and `git-workflow` per iteration | [`AGENTS.md`](../../AGENTS.md), CodeRabbit conditions | each confirmed fix with its own checks |

### Cross-layer tasks

A task that spans layers is classified by the **deepest owner** — the layer whose
contract changes — and then widened along the actual data path:

- Frontend ↔ Python: the payload is defined once, on the Python side, in
  `src/anki_toolkit/anki/ui_model.py`; the JavaScript side declares its shape in
  `frontend/src/bridge.ts`; `tests/test_ui_contract.py` proves that the action sets
  and their single dispatch path, the mutation group, the phase and unit literals
  and the display ranges agree — it does not prove field-by-field compatibility of
  every DTO. Start from [`05`](05-ANKI-INTEGRATION.md), then read
  [`06`](06-FRONTEND.md).
- Linguistics ↔ dictionary ↔ frontend: the selection happens in
  `modules/pitch_accent/resolution.py`, the evidence comes from the dictionary
  service, and the display only receives finished morae and contours. Start from
  [`04`](04-PITCH-ACCENT.md), then [`03`](03-DICTIONARIES.md) or [`06`](06-FRONTEND.md)
  as the path requires.
- Configuration ↔ everything: `core/config.py` owns every parameter, its range and
  its default. A new parameter reaches the UI only after the schema, the Anki
  window and the frontend types agree; start from [`02`](02-CORE-ARCHITECTURE.md).
- Anything ↔ CI: the check map is [`07`](07-VERIFICATION.md); adding a step means
  editing `.github/workflows/ci.yml`, which is its own contract.

## Required routes and activation conditions

These are conditions, not suggestions. Each names the moment at which the owner
must already be read.

- **Before any change to the repository:** the primary document of the affected
  area. The routing table is the classifier.
- **Before choosing a version level, or deciding to keep it:** the version policy
  section of [`08`](08-DEVELOPMENT-ENVIRONMENT.md). The root file states the
  obligation, `08` states the policy, `_version.py` holds the number.
- **Before a semantic question about Python code:** the navigation rules in
  [`08`](08-DEVELOPMENT-ENVIRONMENT.md). Serena through MCP Manager is the first
  route; text search is the declared fallback, not an equal alternative.
- **Before claiming a check result:** [`07`](07-VERIFICATION.md) and the current
  `ci.yml`. A check that was not run is not a passing check.
- **Before any user-visible change:** `visual-development`, with the project stand
  described in [`06`](06-FRONTEND.md) and the commands in
  [`docs/visual-testing.md`](../../docs/visual-testing.md).
- **Before testing a behaviour change:** `testing`, on the contract the change
  establishes, not on the name of a status value.
- **Before any publication step:** `git-workflow`. It is the only owner of the
  procedure; the root file owns the authority.
- **Before starting or continuing CodeRabbit:** an explicit positive assignment in
  the current request. A mention, a denial and an ordinary review do not activate
  it.
- **Before editing this folder:** the maintenance rule below.

### Tasks without changes

Read-only work follows the same routing but a shorter chain, because no
publication and no product edit is implied:

| Read-only task | Route |
| --- | --- |
| Ordinary review of the current working copy or a PR | the primary document of the reviewed area, then [`07`](07-VERIFICATION.md) for what can be proven; `git-workflow` is **not** activated, publication authority is **not** granted, CodeRabbit is **not** activated |
| Review of Python code without edits | [`02`](02-CORE-ARCHITECTURE.md) or the subsystem document, plus `python-best-practices`, which applies to reviewing Python code; the review stays a check and grants no edit right |
| Review of tests, fixtures or a test design | [`07`](07-VERIFICATION.md) and `testing`, which owns the sufficiency of evidence and applies to reviewing tests; no test is changed without an assignment |
| Review of a user-visible surface without edits | [`06`](06-FRONTEND.md) or [`05`](05-ANKI-INTEGRATION.md) and the reference routes of `visual-development`, which applies to reviewing a visible surface; the loop is a review, not a rewrite, and no image is presented as an acceptance of an unrendered change |
| Answering "why is it like this" | [`02`](02-CORE-ARCHITECTURE.md) or the subsystem document; the code path is the final authority |
| Reading someone else's PR, branch or history | `git-workflow` is not activated for reading Git state alone |
| Investigating a failure | [`07`](07-VERIFICATION.md), then `systematic-debugging`; the diagnosis does not extend the assignment |
| Explaining a public behaviour | the public documentation owns the wording; these documents only locate the implementation |

A read-only task does not gain edit rights, a version bump, a publication step or
a CodeRabbit cycle because it touched a document that mentions them.

## Maintenance

Updated together with the change:

- the document that owns a changed architectural contract, owner, location, route
  or check;
- this index, when the routing changes — a new owner, a new document, a new
  activation condition or a new cross-layer path;
- `AGENTS.md` only when a **normative** rule changes, not when technical detail
  moves.

Not required:

- rewriting these documents for a code change that does not affect a described
  fact;
- a version, changelog, generated index or state file for this folder;
- storing task history, PR numbers, SHAs, reviews or local paths here. This folder
  is durable context, not a task log.
