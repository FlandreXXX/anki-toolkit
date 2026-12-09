# Contributing to Anki Toolkit

**English** · [Русский](docs/i18n/CONTRIBUTING.ru.md) · [简体中文](docs/i18n/CONTRIBUTING.zh-CN.md)

<a name="участие-в-разработке-anki-toolkit"></a>

[English documentation](docs/i18n/en/README.md) · [Architecture (Russian)](docs/architecture.md)

The Russian documentation is authoritative. See the [language policy and English guides](docs/i18n/en/README.md) and the [current Russian contributor guide](docs/i18n/CONTRIBUTING.ru.md). [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/dd38688f7cceb0947e30708cd3a918d67a0186b3/docs/i18n/CONTRIBUTING.ru.md). The architecture and testing guides are available in Russian. Development environment wording has been updated after the linked baseline; the rest of the translation has not been re-reviewed.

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
