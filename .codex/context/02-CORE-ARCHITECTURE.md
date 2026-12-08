# Core architecture

The shared Python core: what it owns, how the interfaces depend on it, how
configuration and paths work, how errors are classified, and where the public
boundaries are. The public summary of the same boundaries, written for users, is
[`docs/architecture.md`](../../docs/architecture.md); the parameter reference is
[`docs/configuration.md`](../../docs/configuration.md). This document adds the
navigation an agent needs: who to change, which neighbours are affected and which
tests prove it.

## One core, two interfaces

```text
CLI (cli/)  ─┐
             ├─→ core (config, errors, paths, text)
Anki (anki/) ┘        ↑
             └────────┴── dictionaries/ , modules/pitch_accent/
```

Every arrow means "imports and calls". Nothing imports back into `core`, and
`core` imports nothing from the interfaces. Three consequences are contract, not
style:

- `src/anki_toolkit/core/` depends only on the standard library. A dependency added
  there reaches both interfaces at once and is the hardest kind to remove.
- `src/anki_toolkit/anki/` is the **only** place allowed to import `aqt` and Qt. One
  probing test exists for that rule: `tests/test_version_and_paths.py`,
  `test_package_does_not_import_aqt`, runs a subprocess that imports `anki_toolkit`
  and `anki_toolkit.cli.main` and asserts that neither `aqt` nor `PyQt6` appears in
  `sys.modules`. It guards the two entry points a package consumer touches, not every
  importable module, so it is a tripwire for the "works without Anki" promise rather
  than a proof about the whole tree.
- The CLI contains no domain logic. It resolves arguments and paths, calls the core
  or a subsystem, and renders the result. A rule implemented in `cli/` is
  unreachable from the add-on and therefore a defect.

`src/anki_toolkit/__init__.py` is the public Python surface: the version and the
configuration names in `__all__`. Adding an export there widens a public boundary;
do it deliberately.

## Entry points

| Entry point | Module | Notes |
| --- | --- | --- |
| `anki-toolkit` console script | `anki_toolkit.cli.main:main` | declared in `pyproject.toml` `[project.scripts]` |
| `python -m anki_toolkit` | `src/anki_toolkit/__main__.py` | there is no `cli/__main__.py`; both paths call the same `main()` |
| Anki add-on folder | `src/anki_toolkit/anki/launcher.py` | runs at import time in Anki's Python; see [`05`](05-ANKI-INTEGRATION.md) |
| Library use | `DictionaryService` in `anki_toolkit.dictionaries`, and the public names of `anki_toolkit.modules.pitch_accent` | the interfaces used by both entry points and by tests |

`main(argv=None) -> int` never raises for an expected outcome: it returns the exit
code. `_configure_streams()` reconfigures stdout and stderr to UTF-8 with
`errors="replace"`, so Russian output does not crash in a cp1252 console; that
behaviour is covered by `tests/test_cli.py`, `test_success_output_survives_cp1252_console`.

## Configuration: one schema, one validator

`src/anki_toolkit/core/config.py` is the only owner of the configuration schema. It
holds one canonical default document (`DEFAULT_MAPPING`, a read-only mapping), the
frozen dataclasses (`PitchAccentConfig`, `DictionariesConfig`, `DisplayConfig`,
`AppearanceConfig`, `Config`), `SCHEMA_VERSION`, and the display ranges
(`DISPLAY_RANGES`).

Rules that a change must keep:

- **Validation happens at one boundary**: `Config.from_mapping()`. Constructing the
  dataclass directly or using `dataclasses.replace()` does not validate, which is
  why `save_config_file()` validates before writing.
- **The allowed keys, the defaults and the ranges are stated once.** The unknown-key
  check and the merge read the same document. A new parameter is added there, and
  then in `Config.to_mapping()`, the frontend type in `frontend/src/bridge.ts` and,
  where it is a display metric, `displayRanges` in `frontend/src/lib/pitch/contour.ts`.
  `tests/test_config_model.py`, `test_schema_keys_match_model_serialization` and
  `test_allowed_keys_follow_the_single_schema` enforce the first two;
  `tests/test_ui_contract.py`, `test_frontend_display_ranges_match_config_validation`
  enforces the last.
- **Overrides win over the file and apply before validation.** This is why a correct
  `--data-dir` can repair an invalid stored value; the behaviour is asserted in
  `tests/test_config_io.py` and `tests/test_cli.py`.
- **Configuration is written through three established paths, and each has its own guarantee.** `core/config.py:save_config_file()` is the validated atomic replacement: it re-validates the model, writes a temporary file in the target directory, flushes, `fsync`s, copies the existing mode and replaces the target, cleaning up and keeping the previous content on failure. `anki/config_dialog.py:_initialize_defaults()` publishes the defaults once, by writing a temporary file, flushing and `fsync`-ing it, and hard-linking it to the target so an existing file is never overwritten. `anki/config_dialog.py:_local("saveConfig")` writes through Anki itself, with `addonManager.writeConfig()`, and then re-reads the stored document to refuse a silent divergence. The single owner of the **schema and the defaults** is `core/config.py`; the single physical writer is a statement that belongs to none of these paths. Do not add a fourth path and do not bypass one of the three with a direct file write — that, not the existence of several entry points, is the defect this rule forbids.
- **Duplicate keys, non-finite numbers and non-JSON constants are rejected**, with a typed error rather than a crash.

The sections are `schema_version`, `pitch_accent`, `dictionaries`, `display` and `appearance`. `pitch_accent.enabled` gates automatic accent display, `dictionaries.data_dir` locates user data, `dictionaries.check_for_updates` gates the automatic update check — it is `True` by default — `display.*` are the contour metrics and colours and `appearance.theme` is `inherit`, `light` or `dark`.

## Errors: a machine kind plus a parameter

`src/anki_toolkit/core/errors.py` defines `ConfigError` and its subclasses, each
carrying a stable `kind` string and an optional `parameter` naming the failing
setting. `to_json()` is what the CLI prints in `--json` mode under the `error` key.
The CLI maps these to exit code `1`.

The dictionary subsystem has its own hierarchy in
`src/anki_toolkit/dictionaries/model.py` (`DictionaryError` with an `ErrorKind`
enum, a message and an optional `location`), mapped to codes `3`–`5` by
`cli/dictionary.py`. A new failure mode belongs to one of these two hierarchies; a
bare `ValueError` that escapes to the user is a defect, and the tests assert that
user-facing messages stay Russian and safe (`tests/test_dictionary_diagnostics.py`).

## Paths and three kinds of data

`src/anki_toolkit/core/paths.py` exposes `package_dir()` and `resources_dir()`,
both derived from `__file__` and therefore independent of the working directory,
the Anki profile, the drive letter and the user name.

| Data kind | Location | Who decides the path |
| --- | --- | --- |
| The shipped package and its resources | inside the installed `anki_toolkit`; resources at `resources_dir()` | the package itself |
| Persistent user data (dictionaries and the SQLite store) | `--data-dir`, `dictionaries.data_dir`, or `user_files/dictionaries/` under the add-on folder | the user and the interface that calls the core |
| Local test and diagnostic artefacts | temporary directories, `.codex/local/`, `tests/e2e/fixtures/` | the test or the developer, explicitly |

The core never guesses a user path: it always arrives from outside. `data_dir:
null` means "not configured", a string must be absolute, and the core does not create
or probe the directory. A change that silently creates a data directory, or that
derives one from the current working directory, breaks the contract and moves the
truth outside the configuration.

## Text normalisation

`src/anki_toolkit/core/text.py` is the shared owner of Japanese text preparation:
`strip_japanese_field()` removes ordinary and ideographic spaces at the edges;
`normalize_kana_width()` expands the half-width katakana block and applies NFC;
`term_key()` additionally folds full-width Latin to ASCII; `reading_key()` folds
katakana to hiragana; `term_pattern()` builds a SQL pattern that matches both Latin
widths and escapes pattern metacharacters, with an optional byte limit.

Both the dictionary layer and the linguistic layer call these functions. A second
normalisation implemented inline — in the CLI, the UI model or the frontend — will
disagree with the search index, which is the defect class these tests catch:
`tests/test_pitch_accent.py` (width and composition) and
`tests/test_dictionary_storage.py` (keys and lookup).

## The CLI surface

`src/anki_toolkit/cli/main.py` builds the parser and dispatches;
`cli/dictionary.py` and `cli/pitch.py` add their subcommands and render results.
The shared options on every leaf command are `-c/--config`, `--data-dir` and
`--json`, added by `_add_common_options()`.

Exit codes: `0` success, `1` configuration error, `2` usage error (argparse), and
then the dictionary and pitch maps in `cli/dictionary.py` / `cli/pitch.py`
(`3` not found, `4` unavailable, `5` invalid input or corrupt data). Those maps
are the contract; adding a status without mapping it silently changes an exit code.

Two safety rules live here rather than in the subsystems:

- untrusted text is escaped before it reaches the terminal (`_printable()`), so a
  value from a file or an argument cannot inject control sequences;
- the JSON mode writes exactly one document to stdout; progress and diagnostics do
  not pollute it.

Both are covered by `tests/test_cli.py` and `tests/test_dictionary_cli.py`.

`argparse` messages are localised by a small table in `cli/main.py` while keeping
machine identifiers inside them. A new argument that produces a new argparse
message without a table entry will surface English text to the user.

## Public boundaries

| Boundary | Owner | Change means |
| --- | --- | --- |
| Python public names (`__all__` of the package) | `src/anki_toolkit/__init__.py` | a compatibility question; applies SemVer |
| CLI commands, flags, exit codes, JSON documents | `cli/` and `docs/` | a documented public contract |
| Configuration document (`schema_version: 1`) | `core/config.py` | a schema change, hence its own versioning question |
| Add-on template integration and the bridge payload | `anki/` and `frontend/src/bridge.ts` | a contract shared by Python and JavaScript |
| Public documentation wording | `README.md`, `docs/` | a documentation task, not a behaviour change |

`src/anki_toolkit/_version.py` is the single version source; the policy is in
[`08`](08-DEVELOPMENT-ENVIRONMENT.md), not here.

## Checks for a core change

`tests/test_config_model.py` (schema, ranges, validation), `tests/test_config_io.py`
(atomic save, encodings, failure paths), `tests/test_version_and_paths.py` (version
formats, path independence, no `aqt` import), `tests/test_cli.py` (surface, exit
codes, escaping, console encodings). The full command set and the CI sequence are in
[`07`](07-VERIFICATION.md).
