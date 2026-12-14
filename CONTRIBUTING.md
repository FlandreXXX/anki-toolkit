# Contributing to Anki Toolkit

**English** · [Русский](docs/i18n/CONTRIBUTING.ru.md) · [简体中文](docs/i18n/CONTRIBUTING.zh-CN.md)

<a name="участие-в-разработке-anki-toolkit"></a>

[English documentation](docs/i18n/en/README.md) · [Architecture (Russian)](docs/architecture.md)

The Russian documentation is authoritative. See the [language policy and English guides](docs/i18n/en/README.md) and the [current Russian contributor guide](docs/i18n/CONTRIBUTING.ru.md). [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/e68cb2b75c6b6ff410c4d66c0eb3cda108dd518d/docs/i18n/CONTRIBUTING.ru.md). The architecture and testing guides are available in Russian. The coverage, SonarQube Cloud, and CI platform sections were checked against this revision. Later changes may appear first in the Russian guide.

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

These are the standard Python checks. CI also checks and builds the web interface, verifies the installed wheel on Ubuntu and Windows, and runs functional Chromium scenarios on Linux. Native acceptance for macOS arm64 is temporarily disabled because of GitHub Actions runner instability. See the [CI configuration](https://github.com/FlandreXXX/anki-toolkit/blob/main/.github/workflows/ci.yml) for the actual commands and current test matrix. Routine unit tests don't require a personal deck, network access during testing, or Docker.

For changes to linguistic logic, dictionaries, or migrations, refer to the [analysis and E2E testing guide (Russian)](docs/pitch-accent-testing.md). For UI changes, see [Chromium and native Anki testing (Russian)](docs/visual-testing.md). Run live APKG tests in Anki, visual capture scenarios, and benchmarks separately. Passing pytest does not mean these checks have run.

<a name="покрытие-тестами"></a>

## Test coverage

Coverage runs on demand. After installing the dependencies, run either script below **from the repository root**. The script removes previous reports, runs the full test suite with Python and Node coverage, generates LCOV, and validates both files. On failure it removes the output files and returns a shell error.

The `.lock` directory in `coverage-reports` protects shared coverage files in one checkout. A second script exits before deleting any reports. Use separate checkouts for concurrent runs. If a forced stop leaves the lock directory behind, remove it only after all coverage processes in that checkout have stopped.

Coverage.py writes Cobertura to `coverage-reports/python-coverage.xml`. [pyproject.toml](pyproject.toml) sets the output path, branch measurement and relative filenames. The scenario in `tests/test_contour_geometry.py` runs `frontend/src/lib/pitch/contour.ts` in Node. `NODE_V8_COVERAGE` points to a fresh temporary directory. c8 reads from that directory after the variable is unset, which keeps c8's own coverage out of the input. `--all` includes uncovered files. Running from the repository root preserves project-relative paths in `coverage-reports/frontend/lcov.info`.

### POSIX shell

```sh
(
  set -eu
  reports=coverage-reports
  mkdir -p "$reports"
  lock="$reports/.lock"
  mkdir "$lock" || {
    printf 'Не удалось получить блокировку %s\n' "$lock" >&2
    exit 1
  }
  v8=
  complete=0
  clear_reports() {
    rm -f -- coverage-reports/python-coverage.xml coverage-reports/frontend/lcov.info
  }
  cleanup() {
    status=$?
    if [ "$complete" -eq 0 ]; then clear_reports || :; fi
    if [ -n "$v8" ]; then rm -rf -- "$v8" || :; fi
    rmdir "$lock" || :
    exit "$status"
  }
  trap cleanup 0
  clear_reports
  v8=$(mktemp -d)
  unset NODE_V8_COVERAGE
  NODE_V8_COVERAGE="$v8" uv run --locked --group visual pytest \
    --cov=anki_toolkit --cov-branch --cov-report=xml
  frontend/node_modules/.bin/c8 report --all --src=frontend/src --reporter=lcovonly \
    --temp-directory="$v8" --report-dir=coverage-reports/frontend
  uv run --no-sync python -X utf8 -m tests.sonar.producer
  complete=1
)
```

### PowerShell 7

```powershell
& {
    $ErrorActionPreference = 'Stop'
    $reports = 'coverage-reports/python-coverage.xml', 'coverage-reports/frontend/lcov.info'
    function Clear-Reports {
        foreach ($report in $reports) {
            if (Test-Path -LiteralPath $report) { Remove-Item -LiteralPath $report }
        }
    }

    $previousV8 = $env:NODE_V8_COVERAGE
    $v8 = $null
    $complete = $false
    New-Item -ItemType Directory -Force -Path 'coverage-reports' | Out-Null
    $lock = New-Item -ItemType Directory -Path (Join-Path 'coverage-reports' '.lock')
    try {
        Clear-Reports
        $v8 = [IO.Directory]::CreateTempSubdirectory('anki-toolkit-v8-')
        $env:NODE_V8_COVERAGE = $v8.FullName
        uv run --locked --group visual pytest --cov=anki_toolkit --cov-branch --cov-report=xml
        if ($LASTEXITCODE -ne 0) { throw 'Ошибка pytest' }

        Remove-Item Env:NODE_V8_COVERAGE
        & .\frontend\node_modules\.bin\c8.cmd report --all --src=frontend/src --reporter=lcovonly `
            "--temp-directory=$($v8.FullName)" --report-dir=coverage-reports/frontend
        if ($LASTEXITCODE -ne 0) { throw 'Ошибка c8' }

        uv run --no-sync python -X utf8 -m tests.sonar.producer
        if ($LASTEXITCODE -ne 0) { throw 'Отчёты о покрытии непригодны' }
        $complete = $true
    } finally {
        $env:NODE_V8_COVERAGE = $previousV8
        if (-not $complete) {
            try { Clear-Reports } catch { Write-Warning $_ }
        }
        if ($null -ne $v8 -and $v8.Parent.FullName -eq [IO.Path]::GetTempPath().TrimEnd('\', '/')) {
            Remove-Item -LiteralPath $v8.FullName -Recurse -ErrorAction Continue
        }
        Remove-Item -LiteralPath $lock.FullName -ErrorAction Continue
    }
}
```

Each report must contain executed lines and branch measurements. Validation imposes no percentage threshold. Before upload, Coverage.py checks every Cobertura line against the reportable statements, including exclusions. LCOV validation checks all lines under the pinned c8 format. An empty LCOV source still has a synthetic line and branch with zero hits.

### What coverage includes and what it does not

- Python coverage measures `src/anki_toolkit`, excluding generated resources. Uncovered files remain in the report with zero hits.
- TypeScript coverage includes `.ts` files, including `.svelte.ts`, in `frontend/src`. Files that the current tests do not execute remain in LCOV with zero hits. Sonar analyzes `frontend/vite.config.ts` outside the c8 coverage scope.
- `.svelte` files are outside both c8 coverage and JavaScript/TypeScript analysis. c8 measures `.js`, `.cjs`, `.mjs`, `.ts`, `.tsx`, and `.jsx` files subject to its exclusions.
- The 80% condition applies to new code in the Quality Gate. The local coverage tools impose no project-wide threshold.

<a name="анализ-sonarqube-cloud"></a>

## SonarQube Cloud analysis

CI runs SonarQube Cloud analysis. `sonar-project.properties` defines the organization, project key, analysis scope, exclusions, and report paths. `tests/sonar/test_sonar_config.py` checks `sonar.python.version` against `requires-python` and the development version in `.python-version`.

The source scope includes `src/anki_toolkit`, `frontend/src`, `frontend/index.html`, `frontend/vite.config.ts`, and `.github/workflows`. `sonar.tests` includes `tests`, with the test environments' Dockerfiles and shell scripts. The scanner recognizes Docker and Shell, but their specialized analyzers did not process the test environment files in the current run. `src/anki_toolkit/resources` and local E2E fixtures are excluded.

Renovate and pnpm check `renovate.json` and `frontend/pnpm-workspace.yaml` respectively. These files are outside the Sonar source scope, and the generic JSON and YAML analyzers were disabled in the current run. The TypeScript analyzer discovers `frontend/tsconfig.json` as project configuration outside the indexed source scope. Discovery alone does not establish that it resolves external types.

The `sonar` job uses OIDC. It requests a temporary token immediately before scanning and passes it only to the scan step. `id-token: write` applies to the whole job, so testing, builds, and dependency installation run separately. Coverage travels as an artifact within the same workflow run.

The OIDC trust boundary is the bound GitHub repository. Source code and the validator in PRs from that repository are trusted, as are contributors who can publish modified workflows from its branches. SonarQube Cloud scopes the token to analysis of one project for 30 minutes. The scanner arguments pin `https://sonarcloud.io`. CI rejects `sonar.host.url` in the project configuration. [SonarQube Cloud trust model](https://www.sonarsource.com/blog/inside-secretless-analysis/).

The analysis job requires the repository variable `SONAR_ANALYSIS_ENABLED=true`. Keep Automatic Analysis disabled when CI runs the scanner. With the variable disabled, the scanner and the app's check are absent.

The scanner accepts pushes to `main` and PRs from the same repository, including Renovate branches. GitHub treats Dependabot runs as fork runs even when the head repository matches. If OIDC is unavailable, transfer the reviewed revision to a trusted branch and open a PR from there. [GitHub Actions restrictions for Dependabot](https://docs.github.com/en/code-security/reference/supply-chain-security/troubleshoot-dependabot/dependabot-on-actions).

To enable or roll back analysis:

1. Verify that the checks and coverage pass in a regular CI run.
2. Confirm that Automatic Analysis is disabled, then set `SONAR_ANALYSIS_ENABLED=true`.
3. For an emergency stop, unset the variable or set it to `false`. Existing GitHub checks continue to run.
4. `Protect main` requires `SonarCloud Code Analysis`, so a missing result blocks merging. The repository owner controls the list of required checks.

The validator detects missing or unusable reports, files outside the measured scope, absolute filenames, and incomplete coverage of the source tree. The SonarQube Cloud app publishes the Quality Gate as a separate commit check. `Protect main` requires that context along with `Проверки (ubuntu-latest)` and `Проверки (windows-latest)`.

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
