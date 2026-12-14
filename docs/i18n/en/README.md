# Anki Toolkit documentation

[Русский оригинал](../../README.md) · [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/59c8a04bb0a372df0597e3f77ff7970b3369b68e/docs/README.md)

> The Russian originals are authoritative and receive updates first. English is the main translation for international readers; Chinese and other translations may follow later. Translations are not separate specifications, and they need not be updated with every change or release. Each reviewed translation links to the Russian revision it reflects; newer changes may not yet be included. See [language policy](https://github.com/FlandreXXX/anki-toolkit/blob/main/AGENTS.md#language-and-style).

[Product overview](../../../README.md) · [Contributing](../../../CONTRIBUTING.md)

Anki Toolkit provides a CLI and an Anki Desktop configuration window for working with local Japanese dictionaries and analyzing pitch accent. Start with the guide that fits your task; you can read the others as needed.

| What you want to do | Guide |
| --- | --- |
| Install the CLI or the Anki Desktop add-on and run your first analysis | [Installation and quick start](installation.md) |
| Look up a word in the terminal, get JSON output, or find a flag or exit code | [CLI reference](cli.md) |
| Customize appearance or theme, change the dictionary path, or troubleshoot configuration | [Configuration and Anki window](configuration.md) |
| Install, update, verify, or recover dictionaries; learn about formats and licenses | [Japanese dictionary sources](dictionaries.md) |
| Learn the query syntax, how readings are selected, how morae and pitch contours work, and how to interpret results | [Japanese pitch accent analysis](pitch-accent.md) |
| Add a custom word, check variants, and prepare a test dataset | [Custom dictionary entries](user-entries.md) |
| Understand the project structure and subsystem boundaries | [Architecture (Russian)](../../architecture.md) |
| Set up a development environment, build the project, and contribute | [Contributor guide](../../../CONTRIBUTING.md) |
| Test linguistic behavior and dictionaries; run end-to-end tests and benchmarks | [Pitch accent testing (Russian)](../../pitch-accent-testing.md) |
| Verify appearance in Chromium and native Anki | [Visual testing (Russian)](../../visual-testing.md) |

To get started, follow the installation guide and try `まゆげ{眉毛}`. When troubleshooting, check the effective configuration and dictionary status before interpreting the analysis result. Do not delete the entire data directory if the index is damaged: follow the [dictionary recovery instructions](dictionaries.md#storage-and-recovery).

Anki card filters, user-facing import and export of custom entries, and mobile support are not yet available. The `.ankiaddon` package build and standard Anki installation and update are implemented and exercised by release checks; check the [GitHub releases](https://github.com/FlandreXXX/anki-toolkit/releases) for an available package. Live AnkiWeb delivery has not been confirmed. This status was checked against the [current Russian source](../../README.md) and the [revision used for this check](https://github.com/FlandreXXX/anki-toolkit/blob/e5de0e3c200e1545d8e46e50e5ba202c7f54191d/docs/README.md); other sections retain the earlier review.
