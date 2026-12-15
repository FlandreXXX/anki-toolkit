# Installation and quick start

[Русский оригинал](../../installation.md) · [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/ec60ecdf7db7329dfc4f4f0aa1f10163297ff43a/docs/installation.md)

> The Russian original is authoritative. The CLI sections follow the revision linked above. The installation update cites its own source below. Later changes may be missing. See [language policy](https://github.com/FlandreXXX/anki-toolkit/blob/main/AGENTS.md#language-and-style).

[Documentation](README.md) · [CLI](cli.md) · [Anki settings](configuration.md#anki-desktop-dictionary-window)

## Installation and updates

[Russian installation instructions at the revision used for this section](https://github.com/FlandreXXX/anki-toolkit/blob/92aefa2f4f1d3edbd357f87757870dfac6b61606/docs/installation.md). The CLI examples below retain their earlier review date.

The minimum supported Anki Desktop version and the primary tested stable version are defined by the separate acceptance pins and the add-on manifest; current values are in the [release guide](../../release.md#сборка-и-приёмка) (Russian). The compatibility metadata does not block newer Anki Desktop releases, but their compatibility is not guaranteed until separately verified. If Anki reports that Toolkit 0.15.2 requires a different version, install the fixed release over the existing copy through the same channel and restart Anki. Release checks currently cover Windows x64 and Linux x64 with official aqt and Qt; native acceptance for macOS arm64 is temporarily disabled because of GitHub Actions runner instability. No separate Python or Node.js installation is needed for the add-on.

1. Back up your collection, the add-on folder including `meta.json` and `user_files`, and any external `dictionaries.data_dir`. Stop all writers before copying databases.
2. If a compatible [GitHub release](https://github.com/FlandreXXX/anki-toolkit/releases) is available, download its `.ankiaddon` and `SHA256SUMS`. Compare the `Get-FileHash -Algorithm SHA256` or `shasum -a 256` result with the archive line in `SHA256SUMS` before installing. In Tools → Add-ons, install from file and restart Anki. Repeat with the new file to update.
3. If an AnkiWeb page is available, use its numeric code and Anki’s update checker. The local package and the numeric ID are separate installations. Never enable both. To switch, disable the old copy, restart and install by code. With Anki closed, transfer the backed-up `user_files` to an empty destination and restore only the `config` object in `meta.json`. Preserve server metadata. Check the external path and personal entries before removing the old copy.

Save changes before updating. Anki background operations temporarily block saving. Installation closes the window and stops the running instance until restart, even after a timeout. If a database is busy, stop the CLI and retry. Leave SQLite journals intact. After interrupted extraction, check the backup and `files_backup` before retrying. Anki can preserve `user_files` while losing `meta.json`. Restore settings as above after reinstalling.

## Requirements

| Method | Requirements |
| --- | --- |
| Run the CLI from source | Git, Python 3.13 or later, [uv](https://docs.astral.sh/uv/); the development environment is defined by [`.python-version`](../../../.python-version) |
| Install the CLI from an existing local wheel | A compatible Python version and a package installer (the examples use uv) |
| Build a wheel that includes the interface | The environment in [CONTRIBUTING.md](../../../CONTRIBUTING.md): Node.js and pnpm versions are declared in `.github/workflows/ci.yml` and `frontend/package.json` and are not duplicated here |
| Developer installation from a wheel | Anki Desktop with compatible bundled Python (at least 3.13) and Qt/WebEngine; a built wheel and runtime dependencies |

Once the CLI or add-on is installed, you do not need Node.js, pnpm, the development dependency group, or Docker. The CLI does not require Anki, Qt, or aqt. You need internet access to install dependencies and download dictionaries, but not to analyze words locally. The separate rendering test environment uses Linux x86-64. CLI tests across platforms do not establish that every version of Anki works on every OS.

## CLI from source

```console
git clone https://github.com/FlandreXXX/anki-toolkit.git
cd anki-toolkit
uv sync --locked --no-dev
uv run --no-dev anki-toolkit --version
uv run --no-dev anki-toolkit config validate
```

These CLI checks do not require a web interface build. In the following examples, `anki-toolkit` refers to the installed command; when running from the source checkout root, replace it with `uv run --no-dev anki-toolkit`.

## CLI from a wheel

Build the distribution by following the [contributor guide](../../../CONTRIBUTING.md#build-distributions), or use a trusted wheel you have already built. Create a separate environment. In PowerShell, set `$wheel` to the absolute path of the actual `.whl` file.

```powershell
$envDir = Join-Path (Get-Location).Path 'toolkit-venv'
uv venv --python 3.13 $envDir
uv pip install --python $envDir $wheel
& (Join-Path $envDir 'Scripts/anki-toolkit.exe') --version
& (Join-Path $envDir 'Scripts/anki-toolkit.exe') config validate
```

On Linux or macOS, set `wheel` to the absolute path of the actual `.whl` file and run the following in a POSIX-compatible shell:

```sh
wheel='/absolute/path/to/package.whl'
envDir="$PWD/toolkit-venv"
uv venv --python 3.13 "$envDir"
uv pip install --python "$envDir" "$wheel"
"$envDir/bin/anki-toolkit" --version
"$envDir/bin/anki-toolkit" config validate
```

Activate the environment or invoke its executable directly. For reproducible installation from locked dependencies, follow the locked-dependency installation procedure in [CONTRIBUTING.md](../../../CONTRIBUTING.md#build-distributions).

## First CLI analysis

Use a separate data directory. Dictionary installation creates the storage if necessary. In PowerShell:

```powershell
$dictDir = Join-Path (Get-Location).Path 'toolkit-dictionaries'
anki-toolkit dictionary catalog
anki-toolkit dictionary install kanjium --data-dir $dictDir --json
anki-toolkit dictionary install jmdict --data-dir $dictDir --json
anki-toolkit dictionary verify --id kanjium --data-dir $dictDir
anki-toolkit pitch analyze 'まゆげ{眉毛}' --data-dir $dictDir --json
```

In a POSIX-compatible shell, you can set the equivalent absolute path with `dictDir="$PWD/toolkit-dictionaries"` and pass it as `--data-dir "$dictDir"` in the commands above. Kanjium supplies pitch accents; JMdict provides lexical information and improves automatic reading selection. If analysis of an exact pair succeeds, the output reports `status: "found"` and the selected variant. If no accent is found, see [analysis statuses](pitch-accent.md#json-api-and-errors); for storage errors, see [recovery](dictionaries.md#storage-and-recovery).

To avoid repeating the path, store it in a JSON configuration file and pass `-c PATH`. The CLI does not discover configuration files automatically. [Example and path rules](configuration.md#path-semantics).

<a name="connecting-anki-desktop"></a>

## Install the Anki Desktop add-on

The manual wheel setup below is for development. For regular use, follow [Installation and updates](#installation-and-updates). Use a separate Anki test profile or data directory and a new folder inside its `addons21` directory. Do not overwrite a working add-on. Close Anki before installation. Anki's bundled Python must meet the package requirements; installing dependencies for a different interpreter does not guarantee that they will work. To build the package, follow the instructions for the [web interface and wheel](../../../CONTRIBUTING.md#build-distributions).

The PowerShell example assumes Anki includes Python 3.13: `$addon` is the absolute path to the new add-on folder in the Anki test environment, and `$wheel` is the absolute path to the built wheel. If Anki uses another supported Python version, replace `3.13` in `--python` with the actual compatible version or the path to the corresponding interpreter. Choose dependencies that match Anki's OS and architecture.

```powershell
New-Item -ItemType Directory -Path $addon
uv pip install --python 3.13 --target (Join-Path $addon 'vendor') $wheel
Copy-Item (Join-Path $addon 'vendor/anki_toolkit/anki/launcher.py') (Join-Path $addon '__init__.py')
```

At startup, `launcher.py` temporarily adds `vendor` to the Python import path and registers the add-on's configuration action. The add-on creates the initial `config.json` from the canonical model. Start Anki, open Tools → Add-ons, select the installed add-on and click Config. Install Kanjium and JMdict in Dictionaries. Then switch the word lookup tool to raw query mode, enter `まゆげ{眉毛}`, and check the reading, contour, and source.

If the window does not open, make sure `vendor/anki_toolkit/resources/configuration/index.html` and its JS/CSS files exist, verify Anki's bundled Python version, and inspect its error message. See the full native test procedure in the [isolated test environment (Russian)](../../pitch-accent-testing.md#живой-прогон). Card rendering works directly with ordinary fields and leaves card templates unchanged.

By default, Anki uses `user_files/dictionaries/` within the add-on. To use the same data in the CLI, copy the absolute path shown in the add-on's information panel and pass it with `--data-dir`. Stop all processes using the storage before backing up or moving the data. [Storage rules](dictionaries.md#storage-and-recovery) · [Window settings and operation](configuration.md#anki-desktop-dictionary-window) · [Anki add-on folders documentation](https://addon-docs.ankiweb.net/addon-folders.html).
