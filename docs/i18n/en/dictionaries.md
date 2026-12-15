# Japanese dictionary sources

[Русский оригинал](../../dictionaries.md) · [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/bd4dc3e014ae65fa5641b79ad22f34372620a485/docs/dictionaries.md)

> The Russian original is authoritative. This translation reflects the linked revision and may not include later changes. See [language policy](https://github.com/FlandreXXX/anki-toolkit/blob/main/AGENTS.md#language-and-style).

The CLI and Anki configuration window use `DictionaryService` from `anki_toolkit.dictionaries`. Initialize it with an absolute `Path` from the effective configuration, or `None`. The synchronous service returns typed results. Long-running methods accept an `Operation` with a `Progress` handler and a function that checks for cancellation. The UI adapter runs these operations in a worker thread. The service stores source formats and capabilities separately. `lookup_readings(term)` looks up readings for the exact spelling in JMdict, custom entries, and the pitch accent index, identifying each source. Lexical evidence includes applicable markers, meanings, the dictionary entry, and its revision. `lookup(term, reading)` returns pitch accent variants for the exact pair. Reading selection, mora segmentation, and accent interpretation belong to the [Pitch Accent module](pitch-accent.md).

<a name="cli-and-machine-readable-statuses"></a>

## CLI reference

See the [CLI reference](cli.md#dictionary-commands) for commands, arguments, output formats, and exit codes. To install dictionaries and run your first analysis, follow the [quick start](installation.md#first-cli-analysis).

## Format and lookup

| Format | Capabilities |
| --- | --- |
| Yomitan ZIP v3 | Readings and accents from `pitch` |
| JMdict XML / gzip | Readings and meanings |
| Editable `user` entries | Readings and accents |

A Yomitan v3 archive contains `index.json` with `format: 3` or `version: 3` and at least one `term_meta_bank_*.json` with a valid `pitch` entry. Encode an accent as a nonnegative integer or a nonempty H/L sequence, including the following tone if specified. Variants preserve `tags`, `nasal`, `devoice`, and their original order. Tag definitions come from `tag_bank_*.json` and the deprecated `tagMeta`. The importer includes valid `freq` and `ipa` records, term banks, and kanji banks in its skipped-item counts, but does not index their contents for lexical lookup. An invalid entry aborts the entire import. The importer does not count morae.

Lookup keys use NFC normalization, including conversion of halfwidth katakana and decomposed dakuten and handakuten. Spelling keys convert fullwidth Latin letters to ASCII. Reading keys convert katakana to hiragana. Spelling keys preserve the distinction between hiragana and katakana; long vowels are not collapsed. Results preserve the original forms, accent, source ID, revision, and entry order. If a stored accent or revision is invalid, lookup returns `metadata_mismatch`. Position zero counts as a match. Results are ordered by source priority, numeric bank number, row order, and variant order within each row. Custom-entry variants come first for their exact pair regardless of external source order.

`jsonschema` validates formats against local Draft 7 schemas from Yomitan at `dec411cbe08edb82547885aa4f511611006df734`. The wheel and source distribution include the schemas and their GNU GPL v3 license. Schema references resolve locally within the package. [Original Yomitan schemas and license](https://github.com/yomidevs/yomitan/tree/dec411cbe08edb82547885aa4f511611006df734/ext/data/schemas).

Archive limits are 64 MiB for the ZIP file, 256 MiB total uncompressed, 8 MiB per bank, 256 KiB for `index.json`, 4 MiB for tag banks, 2 MiB for the central directory, and 1,024 objects. The importer checks the central directory's record count before creating the list of ZIP objects. The original ZIP retains its archive comment, which contributes to the SHA-256 hash. Import and `verify --archive` limit the combined count of entry rows and indexed variants to one million. The maximum ratio of uncompressed to compressed size is 200. Kanjium contains 15 files, 10,069,061 uncompressed bytes, and banks up to 909,065 bytes. The importer reads one bank at a time and does not extract ZIP members to disk by filename. It rejects encryption, ambiguous paths, duplicate filenames or JSON keys, invalid UTF-8, and nonfinite numbers.

## Sources and updates

- **JMdict** comes from the official EDRDG HTTPS server as the English-language edition `JMdict_e.gz`. You can also import local XML and gzip files. Import retains entry identifiers, spellings, restrictions on readings and individual senses, priority markers, usage markers, and dialect markers. Japanese and English glosses are indexed. The importer streams XML and rejects external DTDs and entities. By default, the source uses ID `jmdict` and the EDRDG update channel. Specify a different ID to create a local source. The revision is the generation date from the header or SHA-256 if the date is absent from the first 128 KiB of uncompressed XML. [JMdict project](https://www.edrdg.org/wiki/JMdict-EDICT_Dictionary_Project.html) · [English edition](https://www.edrdg.org/pub/Nihongo/JMdict_e.gz).
- JMdict data is provided by the Electronic Dictionary Research and Development Group and James William Breen under CC BY-SA 4.0 with EDRDG terms. The dictionary is downloaded separately from the package. EDRDG publishes data daily. To check for and install new editions, use `dictionary check-updates jmdict` and `dictionary update jmdict`. The service compares the date and SHA-256 of the downloaded file. Changed contents under the same release date require `update jmdict --replace`. [EDRDG license and update terms](https://www.edrdg.org/edrdg/licence.html).
- **Kanjium** uses a stable release of the dictionary converter on GitHub. The verified release `1.0.0` contains data revision `pitch1`, 124,137 entries, 141,993 variants, and 5 tags. The ZIP is 1,072,708 bytes. Its SHA-256 is `f89db29fd2cdec90fe6965d4ef1d92bfb59e201fc7b2f7b39f49a6cda2e99871`. The project pins the hash of the verified ZIP because GitHub did not publish a checksum for this release. A matching release confirms that the published ZIP is current. [Converter release](https://github.com/toasted-nutbread/yomichan-pitch-accent-dictionary/releases/tag/1.0.0).
- Pitch accent annotations are provided by Uroš Ozvatič through Kanjium. The converter at the specified release and the historical `accents.txt` reproduce all 15 files in the ZIP. Kanjium supplementary data is distributed under CC BY-SA 4.0 subject to the terms of the original EDRDG materials. The converter code is MIT-licensed. The separately downloaded ZIP retains the original attribution. [Converter version and license](https://github.com/toasted-nutbread/yomichan-pitch-accent-dictionary/tree/d8e7f181d04d0ed08f00de359b32dd5b9a0221bd) · [Historical Kanjium and terms](https://github.com/mifunetoshiro/kanjium/tree/94473cd69598abf54cc338a0b89f190a6c02a01c).
- **Updatable Yomitan** uses `isUpdatable: true`, `indexUrl`, and `downloadUrl`. The external index may omit `downloadUrl`, in which case the URL from the installed archive is used. The service follows Yomitan's revision comparison rules: it compares numeric revisions with the same number of components component by component, and uses string comparison otherwise. The service uses the update channel and title to establish that the ZIP belongs to the source. [Yomitan comparison implementation](https://github.com/yomidevs/yomitan/blob/dec411cbe08edb82547885aa4f511611006df734/ext/js/dictionary/dictionary-data-util.js).
- **Local ZIP** uses a content-derived ID on first import. Use `--id` immediately or specify the assigned ID during a subsequent manual replacement. For updatable dictionaries, the index URL determines the generated ID. Reimporting verified Kanjium with its original hash and no explicit ID uses `kanjium`. The title does not affect the generated ID.

Lookup, viewing stored data, and starting the CLI make no network requests. You can explicitly check for updates even with `dictionaries.check_for_updates: false`. Installation requires an explicit command. Downloads use public HTTPS with TLS 1.2 or later. The downloader validates certificates and verifies addresses on every redirect, then connects to the verified DNS address in one lookup. DNS resolution must finish within the connection timeout and supports cancellation. Official Windows Anki with an empty or unusable `sys.executable` uses the asynchronous Windows system resolver; with a usable interpreter, a bounded child process runs the same interpreter or `/proc/self/exe` (never searching `PATH` for Python) and terminates on cancellation or timeout. If all resolver slots are busy, the request waits for a free slot within the same deadline.

Proxy selection is automatic. Priority: `HTTPS_PROXY`, then `ALL_PROXY` from the environment; otherwise the Windows or macOS system HTTPS proxy. `HTTP_PROXY` is not used for HTTPS. `NO_PROXY` from the environment (case-insensitive, with a leading dot, port, bracketed IPv6, and `*`) takes precedence over system overrides; without it, operating-system overrides apply, including `<local>` on Windows. HTTP CONNECT and SOCKS5 (including Basic and username/password) are supported. The tunnel is requested to the already verified numeric IP, while the original hostname is kept for TLS SNI, certificate verification, and the HTTP Host header. Every redirect selects the proxy and validates the destination again. An unavailable, invalid, or unsupported proxy is not bypassed with a direct connection. Remote DNS resolution (`socks5h`), HTTPS proxies, PAC/WPAD, and a built-in proxy editor are unsupported and reported as a stage error.

One fixed deadline covers the entire download: name and proxy resolution, connection, tunnel, TLS, request, headers, redirects, and reading the response body. Slow responses do not extend the deadline, and the downloader cannot report success after it expires. Diagnostics distinguish proxy discovery and connection, DNS, TCP, TLS/certificate, HTTP/redirect, request sending, and response reading; proxy credentials and untrusted values never appear in messages or JSON. Cancellation interrupts blocking waits and returns `cancelled` rather than a network error.

## Network transport verification

Deterministic checks need no external network and start local TLS, HTTP CONNECT, and SOCKS5 servers with a test certificate authority:

```console
uv run pytest tests/test_dictionary_network.py tests/test_dictionary_updates.py
```

They cover an absent or unusable `sys.executable`, proxy selection and priority, bypass, authentication, refusal of direct fallback, redirects, route re-selection, cancellation, timeouts, limits, and preservation of installed dictionaries. The full project checks remain unchanged.

Live acceptance runs the built `.ankiaddon` in installed official Anki (including its embedded Python) in an isolated `base` and profile under the output directory without touching the user's normal profile:

```console
uv sync --locked --no-build --project tests/e2e/desktop
uv run --project tests/e2e/desktop --locked --no-build python -I \
  tests/e2e/desktop/live.py candidate --mode both --output diagnostics-live
```

Before running it, install official Anki matching the pin in `tests/e2e/desktop/pyproject.toml`; on Windows, pass its executable explicitly with `--anki-exe` if needed. The scenario installs the `.ankiaddon` through Anki's normal add-on manager, opens the configuration window, clicks “Install” for Kanjium and JMdict, then checks integrity, lookup, `check-updates`, and a repeated installation. `--mode direct` uses a direct connection (requires a suitable network; a slow link may not fit the overall limit), while `--mode proxy` routes requests through an observed HTTP CONNECT proxy and checks that every tunnel targets a numeric IP; the original system proxy is used as the upstream. Results and diagnostics are saved in `live-direct.json` and `live-proxy.json`; a failed run keeps the isolated `base` and `capture` for diagnosis.

The same scenario is available manually through `workflow_dispatch` of the “Live-проверка сети словарей” workflow: it builds the candidate, installs the pinned official Anki build, and runs the selected mode. It is not part of ordinary PR or push checks; before release, run both modes for the exact candidate or explicitly record that the external network prevented the direct mode.

One fixed deadline covers the entire download, including name resolution, connection, TLS, request, headers, redirects, and reading the response body. Slow responses do not extend the deadline, and the downloader cannot report success after it expires. Cancellation interrupts blocking waits and returns `cancelled` rather than a network error.

The service verifies the downloaded bytes against a published SHA-256 when available. If the published release is current and its SHA-256 matches the installed archive, `update` returns `unchanged` without downloading the ZIP. Without a hash, the service downloads the ZIP for comparison. Changed contents under the same revision or GitHub tag require `update --replace` or an explicit local replacement.

## Storage and recovery

### Custom entries

The `user` source stores custom entries separately from external dictionaries. A custom entry takes precedence for its exact spelling–reading pair regardless of external source order. See the [custom entries guide](user-entries.md) for editing, verification, identifying historical semantics, and preparing JSON test data.

### SQLite

In the data directory, `archives.sqlite3` contains original files and custom entries, source information, priorities, and a reference to the active index file. The `index.sqlite3` index contains original forms and pair keys; its variant rows store positions and metadata. Lexical entries have separate rows in the same index and are retrieved by normalized spelling. The service can read version 1 of the derived index. On the first write, it extends that index within a transaction, preserving original data and installed dictionary rows.

Importing, replacing, or removing a dictionary updates both database files in a SQLite transaction using `ATTACH`, a rollback journal in DELETE mode, and `synchronous=EXTRA`. The service writes original ZIPs in chunks. SQLite rolls back an incomplete transaction after process interruption. Readers see a consistent snapshot. If writes conflict, SQLite waits up to two seconds for a lock. A revision marker lets the service reject a source that has changed since checking or downloading began. These guarantees require a single directory on a local filesystem with correct SQLite locking. Concurrent access to the same database from Windows and WSL has not been tested. [SQLite atomic commit of multiple databases](https://www.sqlite.org/atomiccommit.html#multi_file_commit).

`verify --id` checks the stored hash and original data, then compares index metadata and entries with the archive. `list` reports whether the ZIP is present and the state of the index reference without computing the hash. On reimport, the service checks the stored ZIP's hash before returning `unchanged`. The service does not report a corrupted copy as `unchanged`. Without `--replace`, it rejects the import; explicitly importing the correct original atomically restores the copy and preserves its ID, priority, and other sources.

If the index is missing or unreadable, `remove ID` deletes the source and ZIP from the primary database. Stale rows left in the index after removal are inconsistent. If any sources remain installed, `list` reports `index_missing` and lookup reports the mismatch. Run `dictionary rebuild ID` with the ID of a remaining installed source (for example, `rebuild B` after `remove A` if B is still installed). The command removes orphaned rows, replaces the selected dictionary's indexed rows from its verified archive, and checks foreign keys using the same criteria as `verify`. You cannot rebuild a removed ID: the installed-source check returns `unknown_source`. If the index file is missing or physically corrupted, recovery builds a new index from verified archives of all installed sources and atomically switches the reference.

If you removed the last source, `list` returns an empty list and lookup returns `no_dictionary`. To recover when you next use the storage, install a catalog source (`dictionary install ID`) or import an original archive (`dictionary import ARCHIVE`). When no sources are installed, a new installation purges orphaned rows from an accessible index, creates a missing index, or publishes a working index under a new filename if the old one is physically corrupted. The damaged file remains on disk for diagnosis. You do not need to delete the entire data directory manually. If recovery is canceled or interrupted, retrying uses the same candidate file for the current index. SQLite rolls back incomplete writes to that file. If full recovery cannot proceed because a usable archive is missing, the service preserves the previous state. Recovering a damaged `archives.sqlite3` requires the original ZIPs or a backup. To make a file-level backup, stop all processes using the storage and copy the entire directory. The SQLite schema version is independent of the configuration, product, and data versions.
