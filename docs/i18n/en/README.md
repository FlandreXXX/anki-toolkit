# Anki Toolkit documentation

[Русский оригинал](../../README.md) · [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/b9ce18136e2a19bcc56002f29a593d19a9711edb/docs/README.md)

> The Russian originals are authoritative and receive updates first. English is the main translation for international readers; Chinese and other translations may follow later. Translations are not separate specifications, and they need not be updated with every change or release. Each reviewed translation links to the Russian revision it reflects; newer changes may not yet be included. See [language policy](https://github.com/FlandreXXX/anki-toolkit/blob/main/AGENTS.md#language-and-style).

[Product overview](../../../README.md) · [Contributing](../../../CONTRIBUTING.md)

Anki Toolkit combines a CLI and an Anki Desktop configuration window around local Japanese dictionaries and pitch accent analysis. Choose the guide that fits your task; you do not have to read them in order.

| What you want to do | Guide |
| --- | --- |
| Install the CLI or connect the Anki window and run your first analysis | [Installation and quick start](installation.md) |
| Look up a word in the terminal, get JSON output, or find a flag or exit code | [CLI reference](cli.md) |
| Customize appearance and theme, change the dictionary path, or troubleshoot configuration | [Configuration and Anki window](configuration.md) |
| Install, update, verify, or recover dictionaries; learn about formats and licenses | [Japanese dictionary sources](dictionaries.md) |
| Get lemma and expression frequencies from the corpora | [Frequency dictionaries](frequency.md) |
| Check the frequency of a word or expression in the Anki window | [Manual check](frequency-analysis.md#manual-check-in-anki) |
| Learn the query syntax, how readings are selected, how morae and pitch contours work, and how to interpret results | [Japanese pitch accent analysis](pitch-accent.md) |
| Add a custom word, check variants, and prepare a test dataset | [Custom dictionary entries](user-entries.md) |
| Understand the project structure and subsystem boundaries | [Architecture (Russian)](../../architecture.md) |
| Understand how dependencies are updated and how their pull requests are checked | [Dependency maintenance (Russian)](../../dependency-updates.md) |
| Set up a development environment, build the project, and contribute | [Contributor guide](../../../CONTRIBUTING.md) |
| Test linguistic behavior, dictionaries, end-to-end flows, and performance | [Pitch accent testing (Russian)](../../pitch-accent-testing.md) |
| Verify appearance in Chromium and native Anki | [Visual testing (Russian)](../../visual-testing.md) |

To get started, install the toolkit and try the query `まゆげ{眉毛}`. For diagnostics, first check the effective configuration and dictionary status, then look at the analysis status. Do not delete the entire data directory if the index is damaged: follow the recovery procedure in the [dictionary guide](dictionaries.md#storage-and-recovery).

[Standard installation and update](installation.md#installation-and-updates) · [Build, acceptance, and delivery (Russian)](../../release.md). Import and export of personal entries are available in the CLI; mobile support is not yet implemented.
