# Anki Toolkit documentation

[Русский оригинал](../../README.md) · [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/6bbfb2f0a4971ecae8a4529d664c33da66523ff7/docs/README.md)

> Russian is the canonical documentation and is updated first. English is the priority translation; Chinese and other translations may follow later. Translations are not independent specifications and need not be synchronized with every change or release. Each reviewed translation links to its Russian source revision; later changes may not yet be reflected. See [language policy](https://github.com/FlandreXXX/anki-toolkit/blob/main/AGENTS.md#language-and-style).

[Product overview](../../../README.md) · [Contributing](../../../CONTRIBUTING.md)

Anki Toolkit brings together a CLI and an Anki Desktop configuration window for local Japanese dictionaries and pitch accent analysis. Choose a guide based on what you want to do; there is no need to read them in order.

| What you want to do | Guide |
| --- | --- |
| Install the CLI or connect the Anki window and run your first analysis | [Installation and quick start](installation.md) |
| Look up a word in the terminal, obtain JSON, or find a flag or exit code | [CLI reference](cli.md) |
| Change appearance, theme, or dictionary path, or diagnose a configuration error | [Configuration and Anki window](configuration.md) |
| Install, update, verify, or recover dictionaries; learn about formats and licenses | [Japanese dictionary sources](dictionaries.md) |
| Understand queries, reading selection, morae, pitch accent contours, and analysis results | [Japanese pitch accent analysis](pitch-accent.md) |
| Add a custom word, check variants, and prepare a test dataset | [Custom dictionary entries](user-entries.md) |
| Understand the project structure and subsystem boundaries | [Architecture (Russian)](../../architecture.md) |
| Set up the environment, build the project, and propose a change | [Contributor guide](../../../CONTRIBUTING.md) |
| Test linguistic behavior, dictionaries, E2E, and performance | [Pitch accent testing (Russian)](../../pitch-accent-testing.md) |
| Verify appearance in Chromium and native Anki | [Visual testing (Russian)](../../visual-testing.md) |

For a first look, start with installation and the query `まゆげ{眉毛}`. For troubleshooting, first inspect the effective configuration and dictionary status, then check the analysis status. Do not delete the entire data directory if the index is damaged: follow the [dictionary recovery instructions](dictionaries.md#storage-and-recovery).

An Anki card filter, a ready-to-install `.ankiaddon` package, custom-entry import/export as a user-facing feature, and mobile support are not yet implemented.
