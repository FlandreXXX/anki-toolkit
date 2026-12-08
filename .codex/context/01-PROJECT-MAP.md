# Project map

What is where in the tracked repository, which directories are sources and which
are generated, where the persistent and local agent materials live, and which
owner answers which question. The content of each subsystem is in its own
document; this document maps the repository layout.

## Purpose in one paragraph

`anki-toolkit` is one Python package with one shared core, reached through two
interfaces: a command-line tool and an Anki Desktop add-on whose configuration
window is a Svelte application. The product adds information Anki does not show by
itself; the first module is Japanese pitch accent. Public behaviour is documented
in `README.md` and `docs/`, and the architecture summary — module owners, dependency
direction, implemented and missing features — is
[`docs/architecture.md`](../../docs/architecture.md). That document is the public owner of the subsystem boundaries; this file owns the *repository layout*.

## Tracked structure

```text
AGENTS.md                     normative agent contract (root, mandatory)
README.md                     public product entry point
LICENSE                       AGPL-3.0-or-later
pyproject.toml                project metadata, dependencies, tool configuration,
                              build targets, test entry point
uv.lock                       resolved Python environment (tracked)
.python-version               the interpreter version the project pins
.coderabbit.yaml              review configuration (path filters, guidelines)
.gitignore                    local artefacts and generated resources

.agents/skills/               permanent procedures, one directory per skill
.codex/context/               this durable agent context (tracked)
.github/workflows/ci.yml      the authoritative check sequence
.serena/project.yml           Serena project configuration (language server, paths)
docs/                         public product documentation (Russian)
frontend/                     Svelte configuration UI and its build
src/anki_toolkit/             the Python package
tests/                        test suites, benchmarks and E2E harnesses
```

### `src/anki_toolkit/`

| Path | Responsibility | Owner document |
| --- | --- | --- |
| `__init__.py` | public re-exports: version and configuration names | [`02`](02-CORE-ARCHITECTURE.md) |
| `__main__.py` | `python -m anki_toolkit` entry point | [`02`](02-CORE-ARCHITECTURE.md) |
| `_version.py` | the single source of the version number | [`08`](08-DEVELOPMENT-ENVIRONMENT.md) |
| `core/` | configuration model and validation, error hierarchy, path contract, shared Unicode normalisation | [`02`](02-CORE-ARCHITECTURE.md) |
| `cli/` | argument parsing, command dispatch, exit codes, human and JSON rendering | [`02`](02-CORE-ARCHITECTURE.md) |
| `dictionaries/` | Yomitan/JMdict/user sources, archive validation, SQLite storage and index, lookup, updates, recovery; `schemas/` holds the Yomitan schemas and their licence | [`03`](03-DICTIONARIES.md) |
| `modules/pitch_accent/` | input grammar, reading resolution, morae, tone interpretation, analysis document | [`04`](04-PITCH-ACCENT.md) |
| `anki/` | Anki registration, configuration window, web bridge, UI model; the only place that may import `aqt`/Qt | [`05`](05-ANKI-INTEGRATION.md) |
| `resources/configuration/` | **generated** bundle of the Svelte build; ignored by Git, produced by `pnpm --dir frontend build`; absent in a clean checkout | [`06`](06-FRONTEND.md) |

`resources/` does not exist in a clean checkout. It appears when the frontend is
built and is packaged as an artefact; never edit it by hand and never treat its
contents as a source of behaviour.

### `frontend/`

| Path | Responsibility |
| --- | --- |
| `frontend/src/main.ts` | bundle entry point, mounts the application |
| `frontend/src/App.svelte` | shell: pages, navigation, configuration draft, dirty/save state, operation and progress state |
| `frontend/src/Analysis.svelte` | the word analysis page and its result view |
| `frontend/src/Appearance.svelte` | theme, colours, contour metrics, live preview |
| `frontend/src/Dictionaries.svelte` | installed sources, catalogue, priority, updates |
| `frontend/src/Words.svelte` | paged list of user entries |
| `frontend/src/Editor.svelte` | create or edit one user entry, one tone per mora |
| `frontend/src/Confirm.svelte` | confirmation dialog composed from the shadcn-svelte alert dialog |
| `frontend/src/bridge.ts` | the typed request/reply contract to Python, transport resolution, error type |
| `frontend/src/analysis-query.svelte.ts` | a reactive query object for the analysis page and the preview |
| `frontend/src/lib/pitch/contour.ts` | **the single owner** of contour geometry and styling |
| `frontend/src/lib/components/PitchContour.svelte` | renders a contour from measured glyph boxes |
| `frontend/src/lib/components/`, `frontend/src/lib/components/ui/` | project controls and the shadcn-svelte component set |
| `frontend/src/lib/utils.ts` | class merging and hex validation helpers |
| `frontend/src/style.css` | Tailwind layers, theme tokens, dark variant |
| `frontend/vite.config.ts`, `tsconfig.json`, `components.json`, `package.json`, `pnpm-lock.yaml` | build, path aliases, component registry, exact pins |

The output directory is set in `vite.config.ts` and points at
`../src/anki_toolkit/resources/configuration`, which is why the bundle and the
package live in different trees.

### `tests/`

| Path | Responsibility | Owner document |
| --- | --- | --- |
| the `test_` suites directly under `tests/` | component and contract suites against the package | [`07`](07-VERIFICATION.md) |
| `tests/helpers.py`, `tests/dictionary_fixtures.py` | independent fixtures: a documented default document, synthetic archives, synthetic JMdict | [`07`](07-VERIFICATION.md) |
| `tests/contour_geometry.mjs` | runs the real TypeScript contour module through Node for the Python geometry suite | [`07`](07-VERIFICATION.md) |
| `tests/benchmarks/` | `pytest-benchmark` suites with opt-in options for real archives and decks | [`07`](07-VERIFICATION.md) |
| `tests/e2e/` | isolated harnesses: reference builder and verifier, CLI and Anki Desktop runners, Dockerfile, browser and native capture | [`07`](07-VERIFICATION.md) |
| `tests/e2e/fixtures/` | **ignored** local inputs for live runs; absent in a clean checkout | [`07`](07-VERIFICATION.md) |

### `docs/`

Public documentation in Russian, one file per area:
`architecture.md`, `configuration.md`, `dictionaries.md`, `pitch-accent.md`,
`pitch-accent-testing.md`, `visual-testing.md`, `user-entries.md`. It owns the
product wording and the user-facing commands; the agent context points at it and
does not restate it. Reorganising it, or the product `README.md`, is a separate
task from changing this folder.

### `.agents/skills/`

Six procedures, each a directory with `SKILL.md` and its references:
`git-workflow`, `testing`, `systematic-debugging`, `visual-development`,
`python-best-practices`, `coderabbit-review`. The skill is the procedure owner;
the index routes to it, and nothing in this folder may become a second owner of a
procedure. Adding a skill or changing its powers needs the owner's direct
decision.

### `.github/workflows/ci.yml`

The single workflow: a matrix over `ubuntu-latest`, `windows-latest` and
`macos-latest`, running lock verification, environment sync, frontend type check
and build, formatting, lint, types, tests, the Chromium scenario run on Linux, the
distribution build, a clean-environment install and a version consistency check.
Its steps are the authority for the commands; [`07`](07-VERIFICATION.md) maps them
to the contracts they prove.

### `.serena/project.yml`

Serena's project configuration: Python as the language server, UTF-8, the
repository root as the workspace, `.gitignore` honoured, read-only off. It is
configuration for the development tooling, not a product contract; changing it is
a separate assignment.

## Three kinds of files

A change must know which kind it touches, because the rules differ.

| Kind | Examples | Rule |
| --- | --- | --- |
| Source of truth (tracked, hand-written) | `src/`, `frontend/src/`, `tests/`, `docs/`, `AGENTS.md`, `.codex/context/`, `.agents/`, `pyproject.toml`, both lock files | edit, review and verify; a change here is a real change |
| Generated build output (ignored, reproducible) | `src/anki_toolkit/resources/configuration/`, `dist/`, `build/`, `__pycache__/`, `.pytest_cache/`, `.ruff_cache/` | produced by a command from sources; never edited, never committed; its absence is normal |
| Local artefacts and user data (not for the repository) | `.codex/local/`, `tests/e2e/fixtures/`, `frontend/node_modules/`, a user dictionary directory | never committed; secrets, third-party material and permanent product or test logic do not belong in `.codex/local/` |

`.gitignore` excludes `/.codex/local/` and **not** `.codex/` as a whole; that is why `.codex/context/` is tracked and durable while `.codex/local/` stays private. Beyond that the ignore file names concrete paths only: `/.codex/local/`, `/tests/e2e/fixtures/`, `/frontend/node_modules/`, the generated bundle under `src/anki_toolkit/resources/configuration/`, and the Python build and cache outputs (`dist/`, `build/`, `__pycache__/`, `.pytest_cache/`, `.ruff_cache/` and the like). It says nothing about a user data directory that happens to sit inside the working tree: a `--data-dir` under the repository root is **not** guaranteed to be ignored, so a path of that kind must be checked with `git check-ignore -v -- <path>` and kept out of the staging area explicitly. A path outside the working tree never reaches the repository's staging area at all. The absence of an ignore rule never makes user material committable: a dictionary store, a live Anki profile and personal data stay out of the index because they are user data, not because the ignore file happened to forget them.

The prohibition on third-party material, user dictionary contents and permanent product or test logic belongs to `.codex/local/`, as `AGENTS.md`, section "Local workspace", states; it does not extend to the legitimate stores of the product or to an installed dependency tree. `frontend/node_modules/` is the reproducible environment of the declared dependencies, not irreproducible user data, and a dictionary database under `--data-dir` is product data. The prohibitions on committing local materials and secrets, and the rule that no tracked document refers to a local file by an absolute path, are unaffected.

## Agent materials: permanent and local

| Area | Purpose | Tracked |
| --- | --- | --- |
| `AGENTS.md` | the normative contract every agent must follow | yes |
| `.agents/skills/` | procedures and their reference material | yes |
| `.codex/context/` | durable navigation context, neutral to any particular agent runtime | yes |
| `.codex/local/` | task-local materials: prompts, plans, reports, evidence, images, review iterations, isolated Git worktrees | no |

Inside `.codex/local/`, the directory of a task is named after its meaning
(`pr/<name>/`), never after a PR number, a SHA, a session or an iteration. It
contains `meta/body.md` as the single canonical PR description, plus `scripts/`,
`coderabbit/`, `reports/` and `worktrees/` when they are actually needed. Only the
needed categories are created; there is no mandatory manifest, action log,
generator or state format. The owner's own prompts are kept in
`.codex/local/prompt/`, outside any task directory, because a prompt is the input
of a task and is not reused as its evidence. The detailed lifecycle, including the
search order and the ownership of a continuation, belongs to
[`pr-lifecycle.md`](../../.agents/skills/git-workflow/references/pr-lifecycle.md),
§ 2; this file only places the area.

## Where to look first

| Question | Owner |
| --- | --- |
| Which document answers my task? | [`INDEX.md`](INDEX.md) |
| Which module owns this behaviour? | this file, then the subsystem document |
| Which public contract does a change affect? | the page of that area under `docs/`, and the constant or dataclass in the code |
| Which command proves the result? | [`07`](07-VERIFICATION.md), then `ci.yml` and the tool configuration |
| Which procedure must I follow? | the skill named by the index routing table |
| Where do my task artefacts go? | `.codex/local/` per the table above and `pr-lifecycle.md` § 2 |
