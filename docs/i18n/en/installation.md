# Installation and first run

[Русский оригинал](../../installation.md) · [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/c090fe67b554d0ba77416b6fbfb07626d5ee3a94/docs/installation.md)

> The Russian original is authoritative. This translation reflects the linked revision and may not include later changes. See [language policy](https://github.com/FlandreXXX/anki-toolkit/blob/main/AGENTS.md#language-and-style).

[Documentation](README.md) · [CLI](cli.md) · [Anki settings](configuration.md#anki-desktop-dictionary-window)

For Anki Desktop, use a file from [GitHub Releases](https://github.com/FlandreXXX/anki-toolkit/releases) if a suitable release is available, or the code from the published AnkiWeb page. The CLI is installed separately from a wheel.

## Installation and updates

The minimum supported Anki Desktop version and the main tested stable version are defined by separate pins in the acceptance projects and the add-on manifest; the current values are in the [release guide](../../release.md#сборка-и-приёмка) (Russian). Compatibility metadata does not block newer Anki Desktop versions, but their compatibility is not guaranteed until separately tested. If Anki reports that Toolkit 0.15.2 requires a different version, install the fixed release over the existing copy in the same way and restart Anki. The current release's acceptance matrix in Actions with official aqt and Qt tests Windows x64 and Linux x64; native acceptance for macOS arm64 is temporarily disabled due to GitHub Actions runner instability. Other versions and architectures have not been tested. You do not need to install Python or Node.js separately for the add-on.

1. Back up your collection, the add-on folder with `meta.json` and `user_files`, and the external `dictionaries.data_dir` if set. Copy databases while writes are stopped.
2. Download `anki-toolkit-<version>.ankiaddon` and `SHA256SUMS` from the same release. Compare the result of `Get-FileHash -Algorithm SHA256 <file>` or `shasum -a 256 <file>` with the archive line. In Tools → Add-ons, choose Install from file. To update, repeat the installation over the same copy and restart Anki. The version is shown in About.
3. If an AnkiWeb page is available, you can use its numeric code and the built-in update check instead of the file. The server sends its own ID and modification time. The local package `anki_toolkit_local` remains a separate installation. Do not enable both copies at the same time.
4. To switch, save your settings and a backup, disable the old copy, restart Anki, and install the new one by code. With Anki closed, copy the saved `user_files` into an empty new installation without overwriting existing data. Restore only the `config` object from the previous `meta.json` through the add-on settings editor or in the new `meta.json` with Anki closed. Keep the server fields of the new installation. Check the external data path, dictionaries, and personal entries before removing the old copy. This switch is manual. For the old engineering vendor with DLLs, quit Anki first.

Save your changes in advance. During background operations, saving in Anki is temporarily unavailable. During installation, Toolkit closes its window and stops working until restart, including on a timeout failure. If a file is busy, wait for the CLI or another operation to finish and retry the installation. Do not delete SQLite journals. If extraction is interrupted, check the backup and the `files_backup` directory next to the add-ons before the next installation. Even if `user_files` is retained, the `meta.json` file may be missing. After a successful reinstallation, restore the `config` object from the backup with Anki closed and check the external path. Anki does not guarantee rollback and may delete user files when removing an add-on.

## Requirements

| Method | Requirements |
| --- | --- |
| Running the CLI from source | Git, Python 3.13 or newer, [uv](https://docs.astral.sh/uv/); the development environment is defined by [`.python-version`](../../../.python-version) |
| Installing the CLI from a ready-made local wheel | A compatible Python and a Python package installer; uv is used below |
| Building the wheel with the interface yourself | The environment from [CONTRIBUTING.md](../../../CONTRIBUTING.md): Node.js and pnpm are declared in `.github/workflows/ci.yml` and `frontend/package.json`; the exact values are not duplicated |
| Engineering installation of the window from a wheel | Anki Desktop with a compatible bundled Python (at least 3.13) and Qt/WebEngine; a built wheel and runtime dependencies |

For an already installed CLI and add-on, Node.js, pnpm, the development dependency group, and Docker are not needed. The CLI does not need Anki, Qt, or aqt. Network access is needed when obtaining dependencies and downloading dictionaries, but not for local analysis. The rendering test bench uses Linux x86-64; the standalone CLI matrix does not prove compatibility of every Anki version on every OS.

## CLI from source

```console
git clone https://github.com/FlandreXXX/anki-toolkit.git
cd anki-toolkit
uv sync --locked --no-dev
uv run --no-dev anki-toolkit --version
uv run --no-dev anki-toolkit config validate
```

For such a check, building the CLI's web interface is not required. In the following examples, `anki-toolkit` means the installed command; when running from the source root, replace it with `uv run --no-dev anki-toolkit`.

## CLI from a wheel

Build the distribution according to the [developer guide](../../../CONTRIBUTING.md#build-distributions), or use an already built trusted wheel. Create a separate environment; in the PowerShell example, the `$wheel` variable must contain the absolute path to the actual `.whl` file.

```powershell
$envDir = Join-Path (Get-Location).Path 'toolkit-venv'
uv venv --python 3.13 $envDir
uv pip install --python $envDir $wheel
& (Join-Path $envDir 'Scripts/anki-toolkit.exe') --version
& (Join-Path $envDir 'Scripts/anki-toolkit.exe') config validate
```

On Linux/macOS, set `wheel` to the absolute path to the actual `.whl` file and run the following in a POSIX-compatible shell:

```sh
wheel='/absolute/path/to/package.whl'
envDir="$PWD/toolkit-venv"
uv venv --python 3.13 "$envDir"
uv pip install --python "$envDir" "$wheel"
"$envDir/bin/anki-toolkit" --version
"$envDir/bin/anki-toolkit" config validate
```

You can activate this environment or run its executable directly. For a reproducible installation from locked dependencies, use the CI procedure described in [CONTRIBUTING.md](../../../CONTRIBUTING.md#build-distributions).

## Frequency data

For written and spoken language, as well as expressions, open Dictionaries and click Install next to BCCWJ1 SUW or CEJC SUW: the add-on downloads a pinned revision from the publisher's official server and verifies SHA-256. For Tatoeba, the Install button downloads the current official export: origin is confirmed by the official address, the structure is validated, and SHA-256 is stored as the snapshot revision; keep the original file for reproducibility. Alternatively, download and unpack the [tables](frequency.md) in advance and import them with the file-selection button or with the `anki-toolkit dictionary import PATH --data-dir DIRECTORY` command. For a local Japanese Tatoeba export, explicitly confirm the origin: specify `tatoeba-jpn` in Import with a custom ID in Anki or pass `--id tatoeba-jpn` in the CLI. The data is available through `dictionary frequency` and the [manual check](frequency-analysis.md#manual-check-in-anki). These tables are not required for pitch accent analysis.

For analysis in the Anki window, open Tools → Word frequency and click Install Sudachi. The component is downloaded from PyPI into the add-on's `user_files`, does not require an external Python or `pip`, and works offline after installation. In the CLI, the same versions are installed with the `frequency` extra: from source, with `uv sync --locked --extra frequency`; into the wheel-created environment above, with `uv pip install --python $envDir "${wheel}[frequency]"` (in a POSIX shell, `uv pip install --python "$envDir" "${wheel}[frequency]"`).

## First CLI analysis

Create a separate data directory (dictionary installation creates the storage itself if it does not exist). PowerShell example:

```powershell
$dictDir = Join-Path (Get-Location).Path 'toolkit-dictionaries'
anki-toolkit dictionary catalog
anki-toolkit dictionary install kanjium --data-dir $dictDir --json
anki-toolkit dictionary install jmdict --data-dir $dictDir --json
anki-toolkit dictionary verify --id kanjium --data-dir $dictDir
anki-toolkit pitch analyze 'まゆげ{眉毛}' --data-dir $dictDir --json
```

In a POSIX-compatible shell, the equivalent absolute path can be set as `dictDir="$PWD/toolkit-dictionaries"`, using `"$dictDir"` in the commands. Kanjium provides pitch accents; JMdict is needed for lexical information and improves automatic reading selection. A successful analysis of an exact pair reports `status: "found"` and the selected variant. If there is no result, see [analysis statuses](pitch-accent.md#json-api-and-errors), and for storage errors see [recovery](dictionaries.md#storage-and-recovery).

To avoid repeating the path, save it in the JSON configuration and specify `-c PATH`. The CLI does not search for a configuration file automatically. [Example and path rules](configuration.md#path-semantics).

<a name="connecting-anki-desktop"></a>

## Connecting Anki Desktop

This engineering method is intended for developing and testing a local wheel. For a regular installation, use the [add-on manager](#installation-and-updates). Use a separate Anki test profile/data directory and a new folder inside its `addons21`, without replacing the working add-on. Close Anki before installation. Anki's bundled Python must meet the package requirements; installing dependencies for a different interpreter does not guarantee that it will work. For the initial build, prepare the [web interface and wheel](../../../CONTRIBUTING.md#build-distributions).

The PowerShell example assumes Anki with bundled Python 3.13: `$addon` is the absolute path to the new add-on folder in the Anki test environment, `$wheel` is the absolute path to the built wheel. If Anki uses another supported Python version, replace `3.13` in `--python` with the actual compatible version or the path to the corresponding interpreter. Take the OS and architecture into account when choosing dependencies.

```powershell
New-Item -ItemType Directory -Path $addon
uv pip install --python 3.13 --target (Join-Path $addon 'vendor') $wheel
Copy-Item (Join-Path $addon 'vendor/anki_toolkit/anki/launcher.py') (Join-Path $addon '__init__.py')
```

At startup, `launcher.py` temporarily adds `vendor` to the import path and registers the configuration action. The add-on creates the initial `config.json` from the canonical model. Start Anki and click Anki Toolkit to the right of Sync. To open the same window another way, open Tools → Add-ons, select the installed add-on, and click Config. In Dictionaries, install Kanjium and JMdict, then in Word Analysis select Raw query mode, enter `まゆげ{眉毛}`, and check that the reading, contour, and source are present.

If the window does not open, check that `vendor/anki_toolkit/resources/configuration/index.html` and the corresponding JS/CSS files exist, check the bundled Python version, and check Anki's message. To display pitch accent, enter the [query](pitch-accent.md#pitch-accent-on-anki-desktop-cards) in an ordinary card field. The card JS/CSS files are in `vendor/anki_toolkit/resources/card-pitch/`. The full native scenario is performed in the [isolated test bench](../../pitch-accent-testing.md#живой-прогон) (Russian).

By default, Anki uses `user_files/dictionaries/` inside the add-on. To make the CLI use the same data, copy the absolute path from About and pass it with `--data-dir`. Before backup or manual transfer, stop processes working with the storage. [Storage rules](dictionaries.md#storage-and-recovery) · [Window settings and operation](configuration.md#anki-desktop-dictionary-window) · [Anki add-on folders documentation](https://addon-docs.ankiweb.net/addon-folders.html).
