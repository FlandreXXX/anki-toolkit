# Contributing to Anki Toolkit

**English** · [Русский](docs/i18n/CONTRIBUTING.ru.md) · [简体中文](docs/i18n/CONTRIBUTING.zh-CN.md)

<a name="участие-в-разработке-anki-toolkit"></a>

[English documentation](docs/i18n/en/README.md) · [Architecture (Russian)](docs/architecture.md)

The Russian documentation is authoritative. See the [language policy and English guides](docs/i18n/en/README.md) and the [current Russian contributor guide](docs/i18n/CONTRIBUTING.ru.md). [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/1745a18434817658e9ea70e547f4c1f70a71d911/docs/i18n/CONTRIBUTING.ru.md). The architecture and testing guides are available in Russian. The translation was checked against the linked revision and may not include later changes.

Anki Toolkit is a Python package with a shared core, a CLI, and a Svelte interface running inside Anki Desktop. Most checks use synthetic data, so you can start contributing without installing Anki or using a personal deck.

<a name="подготовка-окружения"></a>

## Set up the development environment

Use Git, Python from [`.python-version`](.python-version), and [uv](https://docs.astral.sh/uv/). Building the add-on interface also requires Node.js and pnpm. The package requires Python 3.13 or later. For the exact dependencies and tool versions, see [pyproject.toml](pyproject.toml), [uv.lock](uv.lock), [`frontend/package.json`](frontend/package.json), and [pnpm-lock.yaml](frontend/pnpm-lock.yaml). The pnpm version is declared only by `packageManager` in `frontend/package.json`, and CI installs exactly that version, so there is no second editable version of it; the Node.js version is declared by `node-version` in [.github/workflows/ci.yml](.github/workflows/ci.yml), and dependency updates are maintained by Renovate ([dependency-updates.md](docs/dependency-updates.md)).

```console
git clone https://github.com/FlandreXXX/anki-toolkit.git
cd anki-toolkit
uv lock --check
uv sync --locked --group visual
pnpm --dir frontend install --frozen-lockfile
pnpm --dir frontend check
pnpm --dir frontend build
```

`uv sync` creates `.venv`, installs the project in editable mode along with the development dependency group (Ruff, Pyright, pytest, and pytest-benchmark), and includes Playwright and Pillow when `--group visual` is specified. Vite generates the built resources in `src/anki_toolkit/resources/configuration/`. Edit the source files in `frontend/src/`, not the generated bundle.

<a name="где-начать-изменение"></a>

## Where to make changes

| Task | Area |
| --- | --- |
| Configuration schema, errors, and paths | [core](src/anki_toolkit/core) and [configuration documentation](docs/i18n/en/configuration.md) |
| CLI commands and serialization | [cli](src/anki_toolkit/cli) and the [CLI reference](docs/i18n/en/cli.md) |
| Dictionary sources, import, lookup, and recovery | [dictionaries](src/anki_toolkit/dictionaries) |
| Readings, morae, and pitch contours | [modules/pitch_accent](src/anki_toolkit/modules/pitch_accent) |
| Native window and bridge | [anki](src/anki_toolkit/anki) |
| Appearance and interactions | [`frontend/src`](frontend/src) |
| Regression and integration tests | [tests](tests), [tests/e2e](tests/e2e) |

Trace calls from their entry points to the components that own the behavior. Keep linguistic logic and SQLite operations out of the UI. When public behavior changes, update the relevant Russian documentation and tests together. You can update translations separately under the language policy.

<a name="проверки"></a>

## Run the checks

```console
uv run --group visual ruff format --check
uv run --group visual ruff check
uv run --group visual pyright
uv run --group visual pytest
```

These are the standard Python checks. CI also checks and builds the web interface, verifies the installed wheel on Ubuntu, Windows, and macOS, and runs functional Chromium scenarios on Linux. See the [CI configuration](https://github.com/FlandreXXX/anki-toolkit/blob/main/.github/workflows/ci.yml) for the actual commands and current test matrix. Routine unit tests don't require a personal deck, network access during testing, or Docker.

For changes to linguistic logic, dictionaries, or migrations, refer to the [analysis and E2E testing guide (Russian)](docs/pitch-accent-testing.md). For UI changes, see [Chromium and native Anki testing (Russian)](docs/visual-testing.md). Run live APKG tests in Anki, visual capture scenarios, and benchmarks separately. Passing pytest does not mean these checks have run.

<a name="покрытие-тестами"></a>

## Test coverage

Coverage is collected on demand only, so ordinary checks do not pay for instrumentation and benchmarks are not distorted. Both reports are produced from fresh data of one run and written to `coverage-reports/`, which is ignored by Git. Data accumulated by a previous run is not reused: a report assembled from mixed runs describes a state that is not being analyzed.

Python is measured on the production package, so the tests themselves are not reported; both lines and branches are required:

```console
uv run --group visual pytest --cov=anki_toolkit --cov-branch --cov-report=xml
```

The result is `coverage-reports/python-coverage.xml` in Cobertura format. The path and the `branch`/`relative_files` settings are declared in `[tool.coverage.run]` and `[tool.coverage.xml]` of [pyproject.toml](pyproject.toml); relative paths are mandatory, otherwise the report cannot be matched to project files on another machine.

TypeScript is measured by the existing geometry scenario: `tests/test_contour_geometry.py` executes the real `frontend/src/lib/pitch/contour.ts` in Node, so no separate test set is needed for coverage. `NODE_V8_COVERAGE` makes Node record coverage for every run, and `c8` turns those records into LCOV. The two commands run separately: `c8` is itself a Node program and would otherwise record its own coverage into the same directory. CI records the coverage of the **whole** suite under that variable; running a single scenario locally is a shortcut that yields the same shape of report but covers less.

The V8 directory must be new and must live outside the repository. The POSIX example below uses a temporary directory that is created again on every call:

```console
v8=$(mktemp -d) && NODE_V8_COVERAGE="$v8" uv run --group visual pytest
frontend/node_modules/.bin/c8 report --all --src=frontend/src --reporter=lcovonly \
  --temp-directory="$v8" --report-dir=coverage-reports/frontend
rm -rf "$v8"
```

The command is invoked from the repository root: `--src` and `--report-dir` are resolved against the working directory, so the paths in LCOV stay project-relative. In PowerShell the same steps use a `%TEMP%` directory and c8 runs as `frontend/node_modules/.bin/c8`.

The result is `coverage-reports/frontend/lcov.info`. The `--all` flag is mandatory: without it only executed files are reported and coverage looks better than it is.

Before using either report, check that it is usable:

```console
uv run --no-project python -X utf8 tests/sonar/reports.py
```

The check parses both reports completely and fails when a report is missing, empty, unparsable, contains absolute paths, references files outside the measured surface or files that do not exist, contains invalid numeric fields, duplicate records, branches on unmeasured lines, unterminated LCOV records, or does not describe the whole measured surface. A legitimate zero coverage of a single file and the absence of branches in a single file are not treated as a failure.

### What coverage includes and what it does not

- Python: `src/anki_toolkit` only. Uncovered files stay in the report with zero coverage, which is a visible state rather than an omission.
- TypeScript: only `.ts`/`.svelte.ts` files under `frontend/src`. Most of them are not executed by any current scenario and therefore show 0%; this is a real baseline, not a measurement error.
- `.svelte`: **not measured and not analyzed**. The SonarQube Cloud JavaScript/TypeScript analyzer does not parse `.svelte`, and `c8` handles only `.js`/`.cjs`/`.mjs`/`.ts`/`.tsx`/`.jsx`. Component coverage can be measured separately (rendering through `svelte/server`), but Cloud will not accept it, so it is not added to the Sonar report and is never replaced with fabricated data.
- 80% is a Quality Gate condition on **new code** using the Sonar formula, not a pytest or c8 threshold. No overall project coverage threshold is set, deliberately.

<a name="анализ-sonarqube-cloud"></a>

## SonarQube Cloud analysis

Analysis runs in CI, not automatically. The canonical parameters live in `sonar-project.properties` at the repository root: organization, project key, analysis scope, exclusions and report paths. The Python version in `sonar.python.version` is a declared value, and `tests/sonar/test_sonar_config.py` verifies that it matches `requires-python` and `.python-version`, so the setting does not silently go stale when the interpreter is updated.

Analysis scopes do not overlap: `src/anki_toolkit`, `frontend/src`, `frontend/index.html`, `frontend/vite.config.ts` and `.github/workflows` are sources, `tests` holds tests together with the stand infrastructure. Only generated and local material is excluded: the Vite build output and local E2E fixtures. Hand-written code, including UI components, stays in scope.

Authentication is OIDC without a long-lived secret. The `sonar` job receives the `id-token: write` permission (it applies to the whole job, which is why the job runs neither tests nor dependency installation), requests a temporary token immediately before the scan, and passes that token to a single step. There is no permanent `SONAR_TOKEN` in repository secrets, and there must not be one. Coverage reports are transferred from the same run as an artifact, so data from another revision is unreachable.

Analysis is enabled explicitly: the job runs only when the repository variable `SONAR_ANALYSIS_ENABLED=true`. Automatic Analysis is disabled for the project; without that, running the scanner alongside it would fail the build. With the switch off there is no job and no Sonar check run: that is the state "analysis did not run", not a passed gate. A missing or skipped analysis is not a successful Quality Gate.

A pull request from a fork does not receive `id-token: write`, so it cannot be analyzed in this repository. The trust signal is the source repository, not the author name: Renovate branches come from this repository and are analyzed. For a fork the safe path is to move the reviewed revision into a trusted branch and open a pull request from it.

Operation and rollback:

1. Confirm that the checks and coverage pass in an ordinary run.
2. Confirm that Automatic Analysis is disabled for the project, and **only then** set `SONAR_ANALYSIS_ENABLED=true`.
3. For emergency shutdown, remove the variable or set it back to `false`: scanning stops, and the existing GitHub checks keep working.
4. Account for the required context: `SonarCloud Code Analysis` is part of the `Protect main` ruleset. While it is there, a missing result blocks the merge, so turning the switch off is an emergency measure rather than a way around the gate. Restoring the merge is a separate owner decision about the set of required checks.

Typical causes of empty coverage: the report was written to the wrong path, coverage was collected without `--cov=anki_toolkit` and included the tests, `relative_files` was disabled so absolute paths appear in the XML, `--all` was omitted for LCOV, or the coverage step failed and left an empty file. All of these are caught by `tests/sonar/reports.py`.

The analysis result is published by the SonarQube Cloud app as a separate check on the commit; that check, not the success of the scanning step, reflects the Quality Gate. In the `Protect main` ruleset this context is already required together with `Проверки (ubuntu-latest)` and `Проверки (windows-latest)`.

<a name="сборка-дистрибутивов"></a>

## Build distributions

Build the web interface as described in the setup section, then run:

```console
uv build
```

The `dist/` directory will contain a wheel and a source distribution (sdist). `pyproject.toml` pins Hatchling, but pinning one build dependency does not guarantee bit-for-bit reproducibility of its transitive dependencies. Verify the installed package from a directory outside the source checkout. For example, in PowerShell, set `$wheel` to the absolute path of the actual wheel:

```powershell
$verify = Join-Path ([IO.Path]::GetTempPath()) "anki-verify-$([guid]::NewGuid())"
$requirements = "$verify-requirements.txt"
uv venv --no-project --python 3.13 $verify
uv export --locked --no-dev --no-emit-project --format requirements-txt --output-file $requirements
uv pip sync --python $verify --require-hashes $requirements
uv pip install --python $verify --no-index --no-deps $wheel
Push-Location ([IO.Path]::GetTempPath())
try {
    & (Join-Path $verify 'Scripts/python.exe') -m anki_toolkit --version
    & (Join-Path $verify 'Scripts/anki-toolkit.exe') config show --json
} finally {
    Pop-Location
}
```

On POSIX systems, use `bin/python` and `bin/anki-toolkit`. CI also compares the version reported by the source, installed module, package metadata, and both CLI entry points. It checks JSON read/write behavior end to end and verifies that UI resources and dictionary schemas are present. When changing distribution contents, inspect both archives (for example, run `python -m zipfile -l WHEEL` and `python -m tarfile -l SDIST`, substituting the actual file paths). The source distribution includes documentation, web interface source files, and tests; the wheel contains the Python package and built resources, not the entire checkout. See the [installation guide](docs/i18n/en/installation.md#connecting-anki-desktop) for how to install the wheel in Anki.

<a name="как-предложить-вклад"></a>

## Submit a contribution

Create a separate branch in your local copy or fork of the repository. Keep your changes focused on a single task, add a test for observable behavior where needed, and run the applicable checks. Open a pull request in the [project repository](https://github.com/FlandreXXX/anki-toolkit) and describe why the change is needed, what changed, which checks you ran, and any limitations. Do not commit personal APKG files, user dictionaries, temporary reports, installed environment dependencies, or generated resources.

The project version is defined in `src/anki_toolkit/_version.py`. Do not introduce a second editable version source. Changes must preserve existing interfaces or explicitly explain any incompatibility. The project is licensed under [AGPL-3.0-or-later](LICENSE); terms for external dictionary data are documented [separately](docs/i18n/en/dictionaries.md#sources-and-updates).
