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
- **Synthetic inputs are the default.** The default suite needs no external network,
  no live Anki instance and no real user profile: kits build their own archives,
  JMdict excerpts and decks in temporary directories. Two local prerequisites are
  real and must be accounted for rather than hidden: `tests/test_dictionary_updates.py`
  runs a `ThreadingHTTPServer` on `127.0.0.1` and therefore needs a working local
  socket stack, and `tests/test_contour_geometry.py` requires Node.js on `PATH`
  (it calls `shutil.which("node")` and fails loudly when Node is absent). Live runs
  are opt-in and are never presented as CI results.
- **A check that did not run is not a passing check.** Skipped, blocked and
  unavailable outcomes are reported as such.

## The mandatory set (CI)

`.github/workflows/ci.yml` runs, in this order, on each platform:

| Step | Proves |
| --- | --- |
| `uv lock --check` | `uv.lock` is in sync with `pyproject.toml`; nothing rewrites the lock |
| `uv sync --locked --group visual` | the declared environment resolves and installs, including the `visual` group that the default suites import as well as the visual ones |
| `pnpm --dir frontend install --frozen-lockfile`, `check`, `build` | the frontend type-checks, builds and produces the bundle the add-on serves |
| `ruff format --check` | formatting, as configured in `pyproject.toml` |
| `ruff check` | lint, with the rule selection and the documented exceptions from `pyproject.toml` |
| `pyright` | types under the mode and over the paths declared in `[tool.pyright]` |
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
| `tests/test_version_and_paths.py` | SemVer shape, version agreement across representations, `python -m` entry point, path independence from the working directory, and that a subprocess importing `anki_toolkit` and `anki_toolkit.cli.main` leaves `aqt` and `PyQt6` out of `sys.modules` — the root package and the CLI entry, not every module of the package |
| `tests/test_cli.py` | the CLI surface: help localisation, `--version`, `config show`/`validate`, `--json` documents, exit codes `0/1/2`, escaping of control sequences, cp1252 consoles, `--data-dir` precedence |
| `tests/test_dictionary_archive.py` | archive limits, member and ratio checks, schema validation, index row limits and rollback |
| `tests/test_dictionary_storage.py` | priority order, lookup semantics, addressed removal, index issues, targeted and full rebuild, recovery matrix |
| `tests/test_dictionary_updates.py` | update lifecycle against a synthetic server, grouped check isolation, cancellation, channel detection |
| `tests/test_dictionary_integrity.py` | rollback journal, `synchronous=EXTRA`, WAL rejection, the pinned Kanjium digest |
| `tests/test_dictionary_cli.py` | dictionary exit codes, safe diagnostics, URL sanitising |
| `tests/test_dictionary_diagnostics.py` | schema error locations are the schema field names, the file name and array indices, with open map keys as `*`; untrusted values stay out of `message`, while the `location` field is treated separately — `archive.py:_member_name()` deliberately puts the rejected ZIP member name into the error's location, and `model.py:to_json()` and `cli/dictionary.py` handle that field apart from the message. The suite also proves that the reported `kind` follows the declared Yomitan record kind rather than the order of the `oneOf` branches, that `message` is a Russian sentence formed by this project rather than a library sentence, both through `DictionaryError` and through the CLI in JSON and human mode, that a SQLite failure maps to a Russian message, and that `ErrorKind` and `error_code()` stay one classification source. It is not a proof that no secret can ever reach a diagnostic |
| `tests/test_jmdict.py` | JMdict streaming parse, lexical lifecycle, identifier detection, current-index requirements |
| `tests/test_pitch_accent.py` | input grammar, width and composition, mora segmentation, `interpret` |
| `tests/test_pitch_readings.py` | resolution order and reasons, limited alternatives, cancellation preserving the schema, cross-type source priority. Its expected readings and reasons are written out in the parametrisation, independently of the implementation, and `READING_ARTICLES` in `tests/dictionary_fixtures.py` is a shared synthetic *input*. One rule governs both sides: an expectation is derived from the established contract, never from the current output of the implementation. A fixture may change when the input contract changes, a regression scenario is added, the coverage is extended or the data is wrong; the expectations may change when the contract they encode changes; neither edit implies the other, and neither is forbidden mechanically. An edit of the expectations proves nothing by itself — it needs an independent justification and a check of the new expectation |
| `tests/test_config_dialog.py` | the default configuration is published once; an import job resolves only its own confirmation |
| `tests/test_ui_contract.py` | three cross-language guarantees and no more: the bridge action set equals the union of the background groups, the local cases and `import`, with one dispatch path per action and a mutation group of exactly eight names; the Python `Phase`/`Unit` literals equal the TypeScript unions; `displayRanges` in `contour.ts` equals `DISPLAY_RANGES`. Field-by-field compatibility of every DTO, payload or scenario is **not** covered here |
| `tests/test_ui_model.py` | no stale page after a concurrent removal, cross-service visibility, long stored entries valid on every UI path |
| `tests/test_contour_geometry.py` | the real TypeScript contour module, run through Node against independently written expected shapes and geometric invariants, for the inputs the suite constructs |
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
| `tests/benchmarks/test_pitch_benchmarks.py` with `--benchmark-only` and its options | nothing external for `test_parse`, `test_segment` and `test_interpret`, which build their own input; a synthetic `service` fixture built from `tests.dictionary_fixtures` for `test_select`, `test_single` and `test_batch`; `--pitch-benchmark-archive`, `--pitch-benchmark-jmdict` and `--pitch-benchmark-deck` (plus `--pitch-benchmark-user-entries`) for `test_deck` through the `deck_dictionary` fixture, which skips when the archive or the JMdict file is missing, and a deck-less parametrisation that skips `test_deck` | comparative performance of those operations | a pass/fail threshold; there is none, and no real dictionary is required for the synthetic benchmarks |
| `tests/e2e/desktop_addon.py` | the container image | the add-on inside Anki | a CI step |

The live-run inputs are user data: the APKG, the CrowdAnki export, the dictionaries
and the wheelhouse live outside Git, and `tests/e2e/fixtures/` is ignored and absent
in a clean checkout. A capture report (`capture.json`, a summary document) from one
of these runs is evidence about the environment it ran in. It is not a contract and
it is not a CI status.

## Where each guarantee is verified

| Guarantee | Primary evidence |
| --- | --- |
| The configuration schema has one owner | `test_config_model.py` (schema keys versus serialisation), `test_ui_contract.py` (ranges) |
| A saved configuration cannot be half-written | `test_config_io.py` (atomic replace, temporary-file cleanup, failure keeps the old content) |
| The CLI contract (commands, JSON, exit codes) | `test_cli.py`, `test_dictionary_cli.py`, the CI run of the built wheel from outside the tree |
| The Qt boundary holds for the entry points a consumer imports | `test_version_and_paths.py:test_package_does_not_import_aqt` runs a subprocess that imports `anki_toolkit` and `anki_toolkit.cli.main` and asserts that neither `aqt` nor `PyQt6` appears in `sys.modules`. It covers those two entry points and not every importable module, so it is a tripwire for the architectural rule, not a proof that the whole package works without Anki |
| Dictionary storage survives interruption | `test_dictionary_storage.py`, `test_dictionary_integrity.py`, `check_legacy.py` |
| Archive input cannot escape its limits | `test_dictionary_archive.py` |
| Updates cannot silently overwrite changed data | `test_dictionary_updates.py`, `test_dictionary_integrity.py` |
| Reading resolution follows one documented order | `test_pitch_readings.py` |
| Mora segmentation follows one documented table | `test_pitch_accent.py` |
| The documented cross-language payload literals agree | `test_ui_contract.py` (action sets and dispatch, mutation group, phases and units, display ranges) |
| The contour geometry module computes the expected shapes | `test_contour_geometry.py` (real module through Node); that no second implementation exists is an architectural rule, not a result of this suite |
| The window still behaves for a user | `test_visual_browser.py`, the native capture runs |
| Version representations agree | `test_version_and_paths.py`, the CI consistency step |
| The distribution contains what it must | the CI packaging and wheel-content steps; `pyproject.toml` build targets |

## Routing

- Which evidence is *sufficient* for a change → `testing`. It owns test design,
  regression and coverage questions, benchmarking methodology and the lifecycle of
  isolated Docker stands.
- A routine check that failed **unexpectedly** → `systematic-debugging`; the failure
  is not cleared by retrying and not cleared by weakening an assertion.
- A visible change, and a review of a visible surface → `visual-development` for the
  loop and the capture procedure, with the commands from
  [`docs/visual-testing.md`](../../docs/visual-testing.md); a review without edit
  rights stays a review.
- Reviewing tests, or choosing what proves a behaviour change → `testing`; it applies
  to reviewing a test design as much as to writing one.
- Reviewing Python code without edits → `python-best-practices`, together with the
  owner document of the changed area.
- Publication and what may be claimed in a PR → `git-workflow`;
- A check for a change outside this repository's code (documentation, agent
  infrastructure) → the plainest honest evidence: link resolution, a run of the
  affected command, a read of the affected behaviour. No product suite is invoked to
  make a documentation change look verified.
