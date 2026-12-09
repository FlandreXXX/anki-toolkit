# Installation and quick start

[Русский оригинал](../../installation.md) · [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/6bbfb2f0a4971ecae8a4529d664c33da66523ff7/docs/installation.md)

> Russian is the canonical documentation. This English translation was checked against the linked revision; later changes may not yet be reflected. See [language policy](https://github.com/FlandreXXX/anki-toolkit/blob/main/AGENTS.md#language-and-style).

[Documentation](README.md) · [CLI](cli.md) · [Anki settings](configuration.md#anki-desktop-dictionary-window)

The project is currently distributed as source code; there is no prebuilt release or `.ankiaddon` package. You can run the CLI from source or install it from a locally built wheel. Anki Desktop uses a separate add-on folder with the same Python package and built interface.

## Requirements

| Method | Requirements |
| --- | --- |
| Run the CLI from source | Git, Python 3.13 or later, [uv](https://docs.astral.sh/uv/); Python 3.13 is the recommended project environment |
| Install the CLI from an existing local wheel | A compatible Python and a Python package installer; the examples below use uv |
| Build a wheel with the interface yourself | The environment in [CONTRIBUTING.md](../../../CONTRIBUTING.md), Node.js 24, pnpm 12.26.0 |
| Connect the Anki window | Anki Desktop with compatible bundled Python (at least 3.13) and Qt/WebEngine; a built wheel and runtime dependencies |

An installed CLI or add-on does not require Node.js, pnpm, the development dependency group, or Docker. The CLI does not require Anki, Qt, or aqt. Internet access is needed to obtain dependencies and download dictionaries, but not for local analysis. The native test environment uses Linux x86-64; the standalone CLI test matrix does not prove compatibility with every Anki version on every OS.

## CLI from source

```console
git clone https://github.com/FlandreXXX/anki-toolkit.git
cd anki-toolkit
uv sync --locked --no-dev
uv run --no-dev anki-toolkit --version
uv run --no-dev anki-toolkit config validate
```

You do not need to build the web interface to check the CLI this way. In the following examples, `anki-toolkit` refers to the installed command; when running from the source checkout root, replace it with `uv run --no-dev anki-toolkit`.

## CLI from a wheel

Build the distribution according to the [contributor guide](../../../CONTRIBUTING.md#build-distributions), or use an already built, trusted wheel. Create a separate environment; in the PowerShell example, `$wheel` must contain the absolute path to the actual `.whl` file.

```powershell
$envDir = Join-Path (Get-Location).Path 'toolkit-venv'
uv venv --python 3.13 $envDir
uv pip install --python $envDir $wheel
& (Join-Path $envDir 'Scripts/anki-toolkit.exe') --version
& (Join-Path $envDir 'Scripts/anki-toolkit.exe') config validate
```

On Linux/macOS, the executable is at `bin/anki-toolkit`. Activate the environment or run its executable directly. For reproducible installation from locked dependencies, follow the CI procedure described in [CONTRIBUTING.md](../../../CONTRIBUTING.md#build-distributions).

## First CLI analysis

Create a separate data directory (dictionary installation creates the storage if it does not exist). PowerShell example:

```powershell
$dictDir = Join-Path (Get-Location).Path 'toolkit-dictionaries'
anki-toolkit dictionary catalog
anki-toolkit dictionary install kanjium --data-dir $dictDir --json
anki-toolkit dictionary install jmdict --data-dir $dictDir --json
anki-toolkit dictionary verify --id kanjium --data-dir $dictDir
anki-toolkit pitch analyze 'まゆげ{眉毛}' --data-dir $dictDir --json
```

In a POSIX-compatible shell, you can set the equivalent absolute path with `dictDir="$PWD/toolkit-dictionaries"` and substitute `"$dictDir"`. Kanjium supplies pitch accents; JMdict provides lexical information and improves automatic reading selection. Successful analysis of an exact pair reports `status: "found"` and the selected variant. If there is no result, see [analysis statuses](pitch-accent.md#json-api-and-errors); for storage errors, see [recovery](dictionaries.md#storage-and-recovery).

To avoid repeating the path, save it in a JSON configuration file and supply `-c PATH`. The CLI does not discover configuration files automatically. [Example and path rules](configuration.md#path-semantics).

## Connecting Anki Desktop

This is manual installation from a built package, not installation through AnkiWeb. Use a separate Anki test profile/data directory and a new folder within its `addons21`, without replacing an existing working add-on. Close Anki before installation. Anki's bundled Python must meet the package requirements; installing dependencies for a different interpreter does not guarantee that they will work. For the initial build, prepare the [web interface and wheel](../../../CONTRIBUTING.md#build-distributions).

The PowerShell example assumes Anki bundles Python 3.13: `$addon` is the absolute path to the new add-on folder in the Anki test environment, and `$wheel` is the absolute path to the built wheel. If Anki uses another supported Python version, replace `3.13` in `--python` with the actual compatible version or the path to the corresponding interpreter. Take the OS and architecture into account when selecting dependencies.

```powershell
New-Item -ItemType Directory -Path $addon
uv pip install --python 3.13 --target (Join-Path $addon 'vendor') $wheel
Copy-Item (Join-Path $addon 'vendor/anki_toolkit/anki/launcher.py') (Join-Path $addon '__init__.py')
```

On first launch, `launcher.py` adds `vendor` and registers the configuration action. The add-on creates the initial `config.json` from the canonical model. Start Anki, open Tools → Add-ons («Инструменты → Дополнения»), select the installed add-on by its folder name in `addons21`, and click Config («Конфигурация»). Install Kanjium and JMdict in Dictionaries («Словари»), then enter `まゆげ{眉毛}` in Word Lookup («Проверка слов») and check for the reading, contour, and source.

If the window does not open, check for `vendor/anki_toolkit/resources/configuration/index.html` and the corresponding JS/CSS, the bundled Python version, and Anki's error message. The complete native scenario is run in an [isolated test environment (Russian)](../../pitch-accent-testing.md#живой-прогон). There is no card filter for the working collection yet: the configuration window does not change card templates.

By default, Anki uses `user_files/dictionaries/` within the add-on. To use the same data in the CLI, copy the absolute path from About («О дополнении») and pass it with `--data-dir`. Before making a backup or manually moving data, stop all processes using the storage. [Storage rules](dictionaries.md#storage-and-recovery) · [Window settings and operation](configuration.md#anki-desktop-dictionary-window) · [Anki add-on folders documentation](https://addon-docs.ankiweb.net/addon-folders.html).
