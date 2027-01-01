<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/branding/hero-dark.svg">
  <img src="docs/assets/readme/branding/hero-light.svg" width="720" alt="">
</picture>

# Anki Toolkit

**English** · [Русский](docs/i18n/README.ru.md) · [简体中文](docs/i18n/README.zh-CN.md)

**Japanese pitch accent and frequency add-on for Anki Desktop.**

Look up readings and pitch accents for Japanese words, estimate vocabulary frequency from local corpora, customize pitch accent graphs, and add your own dictionary entries.

Use these features in the Anki Desktop add-on's configuration window. Enter a [pitch accent query](docs/pitch-accent.md#тональный-акцент-на-карточке-anki-desktop) in an ordinary field. With rendering enabled, the query must fill the entire field. For an ordinary `{{Field}}` substitution or a `text:` filter substitution such as `{{text:Field}}`, Toolkit shows the resolved reading and adds a contour when an accent is available. The template controls placement.

[![CI](https://img.shields.io/github/actions/workflow/status/FlandreXXX/anki-toolkit/ci.yml?branch=main&label=CI&logo=githubactions&logoColor=white)](https://github.com/FlandreXXX/anki-toolkit/actions/workflows/ci.yml)
[![CodeQL](https://github.com/FlandreXXX/anki-toolkit/actions/workflows/github-code-scanning/codeql/badge.svg?branch=main)](https://github.com/FlandreXXX/anki-toolkit/actions/workflows/github-code-scanning/codeql)
[![Quality Gate Status](https://sonarcloud.io/api/project_badges/measure?project=FlandreXXX_anki-toolkit&metric=alert_status)](https://sonarcloud.io/summary/new_code?id=FlandreXXX_anki-toolkit)
[![Coverage](https://sonarcloud.io/api/project_badges/measure?project=FlandreXXX_anki-toolkit&metric=coverage)](https://sonarcloud.io/summary/new_code?id=FlandreXXX_anki-toolkit)
[![Minimum Python version from pyproject.toml](https://img.shields.io/badge/dynamic/toml?url=https%3A%2F%2Fraw.githubusercontent.com%2FFlandreXXX%2Fanki-toolkit%2Fmain%2Fpyproject.toml&query=%24.project%5B%27requires-python%27%5D&label=Python&logo=python&logoColor=white&color=3776ab)](pyproject.toml)
[![Core and CLI CI platforms](https://img.shields.io/badge/CLI%20CI-Windows%20%7C%20Linux-informational)](https://github.com/FlandreXXX/anki-toolkit/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/dynamic/toml?url=https%3A%2F%2Fraw.githubusercontent.com%2FFlandreXXX%2Fanki-toolkit%2Fmain%2Fpyproject.toml&query=%24.project.license&label=license&color=blue)](LICENSE)
[![Latest commit on main](https://img.shields.io/github/last-commit/FlandreXXX/anki-toolkit/main)](https://github.com/FlandreXXX/anki-toolkit/commits/main)
[![AnkiWeb downloads](https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2FFlandreXXX%2Fanki-toolkit%2Fbadges%2Fankiweb-downloads.json&label=AnkiWeb%20downloads)](https://ankiweb.net/shared/info/2104278619)
[<img src="https://devin.ai/assets/askdeepwiki.png" alt="Ask DeepWiki" height="20">](https://deepwiki.com/FlandreXXX/anki-toolkit)

**[Get started](#getting-started)** · [Features](#features) · [Interface](#interface) · [Documentation](#documentation)

</div>

<p align="center">
  <a href="DONATE.md">
    <img
      src="docs/assets/readme/branding/support-development.svg"
      width="360"
      alt="Support Anki Toolkit — donate to fund development"
    >
  </a>
</p>

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/screenshots/en/analysis-dark.png">
  <img src="docs/assets/readme/screenshots/en/analysis-light.png" width="760" alt="Word lookup window: the query まゆげ{眉毛}, a matching pitch accent with its contour, and the source kanjium · pitch1">
</picture>
</p>

<p align="center"><sub>Word lookup: reading, mora-by-mora pitch contour, and data source. Anki Toolkit in Anki Desktop; the image follows the selected GitHub theme.</sub></p>

<a name="возможности"></a>

## Features

<a name="тональный-акцент-а-не-только-чтение-слова"></a>

<a name="see-the-pitch-accent-not-just-the-reading"></a>

### Japanese pitch accent lookup

<p align="center">
<img src="docs/assets/readme/features/pitch-accent.svg" width="560" alt="Pitch contour for まゆげ: high pitch on the mora ま, low pitch on ゆ and げ">
</p>

<p align="center"><strong>ま is high; ゆ and げ are low.</strong></p>

In the add-on window's automatic mode, enter a spelling without braces, such as `眉毛`. To enter a complete query with braces, switch to raw query mode and enter `{眉毛}` or an exact spelling–reading pair such as `まゆげ{眉毛}`. Anki Toolkit identifies available readings and displays pitch accent variants as color-coded, mora-by-mora graphs. Each result identifies its dictionary source. You can specify a reading when the spelling is ambiguous.

### Japanese vocabulary frequency

Estimate how common Japanese words and expressions are on a 0–100 scale. Written BCCWJ1 SUW 1.0 and spoken CEJC 2022.09 provide word scores; Tatoeba sentences give a preliminary estimate for expressions. In Tools → Word frequency, use Manual check with optional refinements, set rules for note types, scan and fill fields and tags, and review ambiguous or preliminary cases manually. You can store a personal 0–100 score in the user dictionary. Install the corpora in Dictionaries and Sudachi from the add-on window; neither is required for pitch accent. See the [frequency dictionaries guide](docs/i18n/en/frequency.md) and the [frequency analysis guide](docs/i18n/en/frequency-analysis.md).

<a name="дополнительные-возможности"></a>

### More features

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/assets/readme/features/appearance.svg" width="320" alt=""><br>
      <strong>Customizable pitch accent graphs</strong>
      <p>Adjust pitch colors, line width, corner rounding, spacing, and scale. Preview changes before saving.</p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/assets/readme/features/dictionaries.svg" width="320" alt=""><br>
      <strong>Offline Japanese dictionaries</strong>
      <p>Install, verify, and update dictionaries: Kanjium supplies pitch accents, and JMdict supplies readings and meanings. Once installed, the dictionaries support offline analysis, lookup, and entry editing.</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/assets/readme/features/custom-entries.svg" width="320" alt=""><br>
      <strong>Custom pitch accent dictionary entries</strong>
      <p>Add custom spelling–reading pairs and choose their pitch contour variants and order.</p>
    </td>
    <td width="50%" valign="top">
      <img src="docs/assets/readme/features/offline.svg" width="320" alt=""><br>
      <strong>Standalone command-line interface</strong>
      <p>Analyze words and manage dictionaries from a terminal or script without launching Anki. Get machine-readable JSON output.</p>
    </td>
  </tr>
</table>

<a name="интерфейс"></a>

## Interface

The screenshots show the interface in English and follow the selected GitHub theme.

<a name="оформление-контуров-в-окне-дополнения"></a>

### Pitch contour appearance in the add-on window

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/screenshots/en/appearance-dark.png">
  <img src="docs/assets/readme/screenshots/en/appearance-light.png" width="760" alt="Pitch contour settings: high and low pitch colors, line width, corner rounding, spacing, and a preview">
</picture>
</p>

<p align="center"><sub>The same settings in light and dark themes. Cards use the saved appearance settings. Both screenshots are from Anki Desktop; GitHub shows the image matching its theme.</sub></p>

<a name="словари-и-собственные-записи"></a>

### Dictionaries and custom entries

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/screenshots/en/dictionaries-dark.png">
  <img src="docs/assets/readme/screenshots/en/dictionaries-light.png" width="760" alt="Dictionaries window: JMdict and the frequency corpora BCCWJ1 SUW, CEJC SUW, and Tatoeba with installation status and details controls">
</picture>
</p>

The dictionary manager shows each source's installation status, including the frequency corpora and the user dictionary. Dictionary operations take effect immediately, and the custom entry editor lets you add and edit your own entries.

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/screenshots/en/editor-dark.png">
  <img src="docs/assets/readme/screenshots/en/editor-light.png" width="760" alt="Custom entry editor: spelling 猫, reading ねこ, frequency 65, unit Word, one pitch contour pattern, and controls to add a pattern, cancel, and save the entry">
</picture>
</p>

<p align="center"><sub><a href="docs/assets/readme/README.md">Screenshot sources, environment, and limitations (Russian)</a>.</sub></p>

<a name="начало-работы"></a>

<a name="getting-started"></a>

## Installation and quick start

**[Read the installation guide →](docs/i18n/en/installation.md)**

The minimum supported Anki Desktop version and the primary tested stable version are defined by the separate [desktop acceptance pins](tests/e2e/desktop/pyproject.toml) and the add-on manifest. The compatibility metadata permits newer Anki releases to load the add-on, but their compatibility has not been verified until separate acceptance. Renovate updates the primary pin after the release cooldown, and those updates are merged manually; the minimum changes only after acceptance. Back up your collection, add-on folder and any external dictionary directory. Try the add-on in a separate profile first.

1. Download the `.ankiaddon` and `SHA256SUMS` from a compatible [GitHub release](https://github.com/FlandreXXX/anki-toolkit/releases), verify the archive against the checksum, and install it using the [installation and update guide](docs/i18n/en/installation.md#installation-and-updates).
2. Start Anki and click **Anki Toolkit** next to Sync; you can also open the same configuration window via Tools → Add-ons: select Anki Toolkit and click Config. Install Kanjium and JMdict in Dictionaries.
3. Open **Word Analysis**, switch to **Raw query**, and enter `まゆげ{眉毛}` to see the reading, pitch contour, and source.
4. For frequency, install BCCWJ1 SUW and CEJC SUW in Dictionaries (and Tatoeba for expressions), then install Sudachi in Tools → Word frequency. After that, Manual check, note type rules, and manual review after scanning are available.

Prefer the terminal? [Installation and your first CLI lookup](docs/i18n/en/installation.md#first-cli-analysis) · [CLI reference](docs/i18n/en/cli.md).

<a name="состояние-и-развитие"></a>

## Project status and direction

Anki Toolkit is an extensible toolkit for Anki. Japanese pitch accent is its first module, not the limit of its scope.

| Available now | Not yet implemented |
| --- | --- |
| Anki Desktop configuration window, automatic field rendering, ready-to-install `.ankiaddon` packaging with standard Anki installation and updates, standalone CLI, and shared local core | Mobile support |
| Reading and pitch accent analysis, corpus-based frequency of words and expressions, rules and batch note processing, manual review, appearance settings, dictionaries, and custom entries | Import and export of personal entries in the Anki window (available in the CLI) |

The core and CLI are tested in CI on Windows and Linux. Release checks exercise installation and updates on both active platforms; native acceptance for macOS arm64 is temporarily disabled because of GitHub Actions runner instability, and re-enabling it requires a separate owner decision. Check the [GitHub releases](https://github.com/FlandreXXX/anki-toolkit/releases) for an available package; live AnkiWeb delivery has not been confirmed. A separate Linux environment tests card rendering. Compatibility with a particular Anki version depends on its bundled Python and Qt versions. The core requires Python 3.13 or later. An internet connection is required to download dictionaries and check for updates.

<a name="документация"></a>

## Documentation

The guides below are available in English unless marked otherwise. The Russian originals are authoritative and receive updates first; translations may lag behind. This overview was reviewed against the [current Russian product overview](docs/i18n/README.ru.md) and the [Russian source at the reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/dee0a68e7f56ed1aef52ff17fa11493650f7ddfd/docs/i18n/README.ru.md). See the [language policy](AGENTS.md#language-and-style) and the [English user guides](docs/i18n/en/README.md). The contributor guide is available in English, Russian, and Simplified Chinese. Technical guides marked Russian are not yet available in English.

| For users | For developers |
| --- | --- |
| [All documentation](docs/i18n/en/README.md) | [Architecture (Russian)](docs/architecture.md) |
| [Installation](docs/i18n/en/installation.md) · [CLI](docs/i18n/en/cli.md) | [Contributing](CONTRIBUTING.md) |
| [Configuration](docs/i18n/en/configuration.md) · [Dictionaries](docs/i18n/en/dictionaries.md) | [E2E testing (Russian)](docs/pitch-accent-testing.md) · [Visual testing (Russian)](docs/visual-testing.md) |
| [Pitch accent](docs/i18n/en/pitch-accent.md) · [Custom entries](docs/i18n/en/user-entries.md) | [Report an issue](https://github.com/FlandreXXX/anki-toolkit/issues) · [Security policy](SECURITY.md) |
| [Frequency dictionaries](docs/i18n/en/frequency.md) · [Frequency analysis](docs/i18n/en/frequency-analysis.md) | |

<a name="лицензия"></a>

## License

This project is licensed under [AGPL-3.0-or-later](LICENSE). See the [dictionary documentation](docs/i18n/en/dictionaries.md) for third-party dictionary data terms and attribution.

<p align="center">
<img src="docs/assets/readme/branding/logo.svg" width="48" alt="">
</p>
