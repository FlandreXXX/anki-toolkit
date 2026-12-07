# Verification

The map of what exists to prove a change, which contract each check covers, and
which runs are mandatory, optional or local evidence. It routes to the owners of
procedures instead of restating them: the choice of sufficient evidence is owned by
the `testing` skill, the diagnosis of an unexpected failure by
`systematic-debugging`, and the exact commands by `.github/workflows/ci.yml`,
`pyproject.toml` and `frontend/package.json`.

## Principles

- **CI is the authority for the command set.** The workflow runs on every pull
  request and on pushes to `main`, across `ubuntu-latest`, `windows-latest` and
  `macos-latest`. A command is authoritative because the configuration or CI defines
  it, not because a document mentions it.
- **A check proves a contract, not a claim.** Name the guarantee before choosing the
  suite: a shape, an exit code, an ordering, a recovery path, a pixel geometry.
- **Synthetic inputs are the default.** No test needs the network, Anki, Docker or a
  real user profile; kits build their own archives, JMdict excerpts and decks in
  temporary directories. Live runs are opt-in and are never presented as CI results.
- **A check that did not run is not a passing check.** Skipped, blocked and
  unavailable outcomes are reported as such.

## The mandatory set (CI)

`.github/workflows/ci.yml` runs, in this order, on each platform:

| Step | Proves |
| --- | --- |
| `uv lock --check` | `uv.lock` is in sync with `pyproject.toml`; nothing rewrites the lock |
| `uv sync --locked --group visual` | the declared environment resolves and installs |
| `pnpm --dir frontend install --frozen-lockfile`, `check`, `build` | the frontend type-checks, builds and produces the bundle the add-on serves |
| `ruff format --check` | formatting, as configured in `pyproject.toml` |
| `ruff check` | lint rules `E,F,I,UP,B,SIM,RUF,PTH` with the documented Unicode exceptions |
| `pyright` | types in `src` and `tests` under `standard` mode |
| `pytest` | the whole default suite |
| Chromium scenarios, Linux only, `ANKI_TOOLKIT_BROWSER_CHECK=1` | the built bundle driving real user actions |
| `uv build` | wheel and sdist build |
| clean venv outside the repository | the runtime dependencies install from the export with hashes, and the freshly built wheel installs with `--no-deps` |
| version consistency | the four representations of the version agree: `_version.py`, the installed module, the distribution metadata, and both CLI entry points |
| CLI from outside the repository | `config show --json` is reproducible and round-trips through `config validate` |
| resources and schemas from the wheel | the installed package serves `configuration/index.html` with both assets and the dictionary schemas |

The version-consistency step explains one non-obvious guarantee: the version is read
from the workspace source by absolute path while the import happens in an isolated
interpreter in another working directory, so a substituted module cannot fake
agreement.

## Test suites by contract

| File | Proves |
| --- | --- |
| `tests/test_config_model.py` | the schema is stated once: defaults, nested overrides, colour normalisation, ranges, schema-version handling, unknown keys, non-finite and huge numbers, `data_dir` rules |
| `tests/test_config_io.py` | atomic save, temporary-file cleanup, mode preservation, symlink behaviour, BOM and UTF-8 handling, duplicate keys, size and nesting limits, override-before-validation, failure paths keep the previous content |
| `tests/test_version_and_paths.py` | SemVer shape, version agreement across representations, `python -m` entry point, path independence from the working directory, and that importing the package does not import `aqt` |
| `tests/test_cli.py` | the CLI surface: help localisation, `--version`, `config show`/`validate`, `--json` documents, exit codes `0/1/2`, escaping of control sequences, cp1252 consoles, `--data-dir` precedence |
| `tests/test_dictionary_archive.py` | archive limits, member and ratio checks, schema validation, index row limits and rollback |
| `tests/test_dictionary_storage.py` | priority order, lookup semantics, addressed removal, index issues, targeted and full rebuild, recovery matrix |
| `tests/test_dictionary_updates.py` | update lifecycle against a synthetic server, grouped check isolation, cancellation, channel detection |
| `tests/test_dictionary_integrity.py` | rollback journal, `synchronous=EXTRA`, WAL rejection, the pinned Kanjium digest |
| `tests/test_dictionary_cli.py` | dictionary exit codes, safe diagnostics, URL sanitising |
| `tests/test_dictionary_diagnostics.py` | untrusted values never reach user-facing messages; messages stay Russian and safe |
| `tests/test_jmdict.py` | JMdict streaming parse, lexical lifecycle, identifier detection, current-index requirements |
| `tests/test_pitch_accent.py` | input grammar, width and composition, mora segmentation, `interpret` |
| `tests/test_pitch_readings.py` | resolution order and reasons, limited alternatives, cancellation preserving the schema, cross-type source priority. Its expected readings come from `READING_ARTICLES` in `tests/dictionary_fixtures.py`, so a deliberate change of the resolution semantics edits both files together |
| `tests/test_config_dialog.py` | the default configuration is published once; an import job resolves only its own confirmation |
| `tests/test_ui_contract.py` | bridge action sets, dispatch paths, mutation group, phase and unit literals, display ranges shared with the frontend |
| `tests/test_ui_model.py` | no stale page after a concurrent removal, cross-service visibility, long stored entries valid on every UI path |
| `tests/test_contour_geometry.py` | the real TypeScript contour module against independently written expected shapes and geometric invariants |
| `tests/test_visual_images.py` | frame comparison: change detection, rejection of empty or incompatible frames, condition verification, alias preservation, published result validation |
| `tests/test_visual_browser.py` | the built bundle in Chromium: CRUD, appearance, editor, dictionary actions, error states |
| `tests/test_e2e_reference.py` | the reference builder and verifier: APKG plus CrowdAnki plus raw dictionaries produce the expected notes, and the verifier rejects altered results |

`tests/helpers.py` and `tests/dictionary_fixtures.py` deliberately duplicate the
documented format instead of importing the production default, so a change to the
default document is caught rather than mirrored.

## Opt-in and local evidence

The **procedure** of the live Anki run — required inputs, the `desktop.json` and
criteria documents, the container invocation and the report semantics — is owned by
[`docs/pitch-accent-testing.md`](../../docs/pitch-accent-testing.md). This table maps
that procedure to what it can and cannot establish; it does not replace it.

| Run | Needs | Proves | Never |
| --- | --- | --- | --- |
| `tests/test_visual_browser.py` with `ANKI_TOOLKIT_BROWSER_CHECK=1` | Chromium installed for Playwright | the built bundle behaves like a user expects | a substitute for the native window |
| `python -m tests.e2e.visual capture`/`capture-batch` with `--mode chromium` | the bundle, optionally a wheel | frames of the built interface | a verdict on Anki rendering |
| the same with `--mode native --image <docker image>` | Docker, an Anki Linux build, the wheel, dictionary archives | the real window, theme inheritance, native dialogs, card preview | a CI result |
| `tests/e2e/build_reference.py`, then `run_desktop.sh` and `run_cli.sh`, then `verify_reference.py` | Anki, APKG, CrowdAnki, JMdict, Kanjium, a wheelhouse and hashed requirements | the live analysis path end to end: native import into a clean profile, the add-on and the CLI agreeing on the same deck, a restart with unchanged hashes, and independent verification against raw JMdict and Kanjium rows | a CI result; behaviour on an OS other than the container's Linux; network downloads; and any semantic claim beyond what the independently derived expectations encode |
| `tests/e2e/check_legacy.py` | the synthetic historical archives in `tests/e2e/historical-storage.zip` (`--regenerate` needs the pinned commits present) | migration and recovery across historical storage versions | a migration guarantee for unsupported data |
| `tests/benchmarks/` with `--benchmark-only` and its options | real archives and decks | comparative performance of the operations | a pass/fail threshold; there is none |
| `tests/e2e/desktop_addon.py` | the container image | the add-on inside Anki | a CI step |

The live-run inputs are user data: the APKG, the CrowdAnki export, the dictionaries
and the wheelhouse live outside Git, and `tests/e2e/fixtures/` is ignored and absent
in a clean checkout. A capture report (`capture.json`, a summary document) from one
of these runs is evidence about the environment it ran in. It is not a contract and
it is not a CI status.

## Where each guarantee is proven

| Guarantee | Primary evidence |
| --- | --- |
| The configuration schema has one owner | `test_config_model.py` (schema keys versus serialisation), `test_ui_contract.py` (ranges) |
| A saved configuration cannot be half-written | `test_config_io.py` (atomic replace, temporary-file cleanup, failure keeps the old content) |
| The CLI contract (commands, JSON, exit codes) | `test_cli.py`, `test_dictionary_cli.py`, the CI run of the built wheel from outside the tree |
| The package works without Anki | `test_version_and_paths.py` (no `aqt` after import) |
| Dictionary storage survives interruption | `test_dictionary_storage.py`, `test_dictionary_integrity.py`, `check_legacy.py` |
| Archive input cannot escape its limits | `test_dictionary_archive.py` |
| Updates cannot silently overwrite changed data | `test_dictionary_updates.py`, `test_dictionary_integrity.py` |
| Reading resolution follows one documented order | `test_pitch_readings.py` |
| Mora segmentation follows one documented table | `test_pitch_accent.py` |
| Python and TypeScript agree on the payload | `test_ui_contract.py` |
| The contour geometry stays one implementation | `test_contour_geometry.py` (real module through Node) |
| The window still behaves for a user | `test_visual_browser.py`, the native capture runs |
| Version representations agree | `test_version_and_paths.py`, the CI consistency step |
| The distribution contains what it must | the CI packaging and wheel-content steps; `pyproject.toml` build targets |

## Routing

- Which evidence is *sufficient* for a change → `testing`. It owns test design,
  regression and coverage questions, benchmarking methodology and the lifecycle of
  isolated Docker stands.
- A routine check that failed **unexpectedly** → `systematic-debugging`; the failure
  is not cleared by retrying and not cleared by weakening an assertion.
- A visible change → `visual-development` for the loop and the capture procedure,
  with the commands from [`docs/visual-testing.md`](../../docs/visual-testing.md).
- Publication and what may be claimed in a PR → `git-workflow`;
- A check for a change outside this repository's code (documentation, agent
  infrastructure) → the plainest honest evidence: link resolution, a run of the
  affected command, a read of the affected behaviour. No product suite is invoked to
  make a documentation change look verified.
