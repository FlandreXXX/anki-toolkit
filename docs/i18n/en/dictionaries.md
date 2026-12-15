# Japanese dictionary sources

[Русский оригинал](../../dictionaries.md) · [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/504e44c14ce46349e7eb0c889b5a0921be0dd356/docs/dictionaries.md)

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

Looking up or browsing stored data and starting the CLI require no network access. You can explicitly check for updates even with `dictionaries.check_for_updates: false`. Installation requires an explicit command. Downloads use public HTTPS with TLS 1.2 or later and verify the certificate and hostname. The downloader checks every address returned for each destination, including redirects. If any address is nonpublic, the download stops. Otherwise, the client connects to a validated IP address without resolving the destination again.

The connection timeout includes waiting for a DNS slot and starting the resolver. At most four resolver processes can run at once. On cancellation or timeout, the client requests termination and releases the slot only after confirming that the process has exited. If it is still running, the next request checks its status before allocating a slot.

The client starts Python using `sys.executable` and checks that the DNS worker is ready. If the executable is missing or unusable, as can happen in the official Anki Desktop build on Windows, the client uses a platform-specific fallback. Windows uses `System.Net.Dns` through Windows PowerShell, macOS uses `dscacheutil`, and Linux uses the running Python interpreter via `/proc/self/exe` or `getent ahosts`. The client never searches `PATH` for Python or requires a separate Python installation.

For HTTPS, the client checks `HTTPS_PROXY` first, then `ALL_PROXY`, then the system HTTPS proxy on Windows or macOS. It ignores `HTTP_PROXY`. The client reads environment variables and system settings independently. A nonempty `NO_PROXY` replaces system proxy bypass rules. Matching is case-insensitive and supports leading dots, ports, bracketed IPv6 addresses, and `*`. Otherwise, system proxy bypass rules apply, including `<local>` on Windows. The client selects a route again for every redirect.

The client supports HTTP CONNECT with Basic authentication and SOCKS5 with username/password authentication. Both protocols also work without authentication. The tunnel is established to the previously validated IP address. TLS SNI, certificate verification, and the HTTP Host header use the original hostname. Proxy discovery errors, invalid settings, and unreachable proxies never trigger a direct connection. Remote DNS resolution (`socks5h`), HTTPS proxies, and active PAC/WPAD settings without an applicable override result in a proxy configuration error. There is no built-in proxy editor.

A single overall deadline covers DNS resolution, proxy selection, connection and tunnel setup, TLS, sending the request, reading headers, following redirects, and reading the response body. Slow responses do not extend the deadline. The client cannot report success after it expires. Diagnostics distinguish proxy discovery, destination and proxy DNS lookups, TCP, authentication, tunneling, TLS and certificate verification, HTTP requests and responses, and redirects. Messages and JSON omit proxy credentials. Cancellation interrupts the wait and returns `cancelled`.

The service verifies the downloaded bytes against a published SHA-256 when available. If the published release is current and its SHA-256 matches the installed archive, `update` returns `unchanged` without downloading the ZIP. Without a hash, the service downloads the ZIP for comparison. Changed contents under the same revision or GitHub tag require `update --replace` or an explicit local replacement.

## Network transport verification

Deterministic checks need no external network and start local TLS, HTTP CONNECT, and SOCKS5 servers with a test certificate authority:

```console
uv run pytest tests/test_dictionary_network.py tests/test_dictionary_updates.py
```

They cover an absent or unusable `sys.executable`, proxy selection and priority, bypass, authentication, refusal of direct fallback, redirects, route re-selection, cancellation, timeouts, limits, and preservation of installed dictionaries. The full project checks remain unchanged.

The live test runs the built `.ankiaddon` in the installed official Anki Desktop build, using its embedded Python runtime. Each attempt gets its own output directory, `base`, and profile. The user's normal profile is untouched. The example assumes that the candidate directory already contains the package and `SHA256SUMS`.

```console
uv sync --locked --no-build --project tests/e2e/desktop
uv run --project tests/e2e/desktop --locked --no-build python -I tests/e2e/desktop/live.py .codex/local/tmp/candidate --mode both --output .codex/local/tmp/live
```

Install the Anki version pinned in `tests/e2e/desktop/pyproject.toml`. Use `--anki-exe` to specify its path if needed. The test installs the add-on through Anki's add-on manager, opens the configuration window, and clicks the install buttons for Kanjium and JMdict. It verifies integrity and lookup, checks for updates, runs an update for each dictionary, and reinstalls Kanjium. The report records `sys.executable`. A run with a nonempty value cannot establish that the downloader works without a Python executable.

In `--mode direct`, the test disables proxies and checks the peer address of each TLS connection. A slow connection may exceed the overall deadline. In `--mode proxy`, the test uses the client port to match each TLS connection to a CONNECT request at an instrumented HTTP CONNECT proxy. In both modes, the destination must be one of the validated DNS addresses. Use `--upstream-proxy` to specify an upstream proxy or let the test select one from the environment and system settings. Only HTTP upstream proxies without authentication are supported. Each run writes `live-direct.json` and `live-proxy.json` for the selected modes in its own directory. Failed runs retain their profiles and diagnostics.

The same scenario is available manually through `workflow_dispatch` of the “Live-проверка сети словарей” workflow: it builds the candidate, installs the pinned official Anki build, and runs the selected mode. It is not part of ordinary PR or push checks; before release, run both modes for the exact candidate or explicitly record that the external network prevented the direct mode.

## Storage and recovery

### Custom entries

The `user` source stores custom entries separately from external dictionaries. A custom entry takes precedence for its exact spelling–reading pair regardless of external source order. See the [custom entries guide](user-entries.md) for editing, verification, identifying historical semantics, and preparing JSON test data.

### SQLite

In the data directory, `archives.sqlite3` contains original files and custom entries, source information, priorities, and a reference to the active index file. The `index.sqlite3` index contains original forms and pair keys; its variant rows store positions and metadata. Lexical entries have separate rows in the same index and are retrieved by normalized spelling. The service can read version 1 of the derived index. On the first write, it extends that index within a transaction, preserving original data and installed dictionary rows.

Importing, replacing, or removing a dictionary updates both database files in a SQLite transaction using `ATTACH`, a rollback journal in DELETE mode, and `synchronous=EXTRA`. The service writes original ZIPs in chunks. SQLite rolls back an incomplete transaction after process interruption. Readers see a consistent snapshot. If writes conflict, SQLite waits up to two seconds for a lock. A revision marker lets the service reject a source that has changed since checking or downloading began. These guarantees require a single directory on a local filesystem with correct SQLite locking. Concurrent access to the same database from Windows and WSL has not been tested. [SQLite atomic commit of multiple databases](https://www.sqlite.org/atomiccommit.html#multi_file_commit).

`verify --id` checks the stored hash and original data, then compares index metadata and entries with the archive. `list` reports whether the ZIP is present and the state of the index reference without computing the hash. On reimport, the service checks the stored ZIP's hash before returning `unchanged`. The service does not report a corrupted copy as `unchanged`. Without `--replace`, it rejects the import; explicitly importing the correct original atomically restores the copy and preserves its ID, priority, and other sources.

If the index is missing or unreadable, `remove ID` deletes the source and ZIP from the primary database. Stale rows left in the index after removal are inconsistent. If any sources remain installed, `list` reports `index_missing` and lookup reports the mismatch. Run `dictionary rebuild ID` with the ID of a remaining installed source (for example, `rebuild B` after `remove A` if B is still installed). The command removes orphaned rows, replaces the selected dictionary's indexed rows from its verified archive, and checks foreign keys using the same criteria as `verify`. You cannot rebuild a removed ID: the installed-source check returns `unknown_source`. If the index file is missing or physically corrupted, recovery builds a new index from verified archives of all installed sources and atomically switches the reference.

If you removed the last source, `list` returns an empty list and lookup returns `no_dictionary`. To recover when you next use the storage, install a catalog source (`dictionary install ID`) or import an original archive (`dictionary import ARCHIVE`). When no sources are installed, a new installation purges orphaned rows from an accessible index, creates a missing index, or publishes a working index under a new filename if the old one is physically corrupted. The damaged file remains on disk for diagnosis. You do not need to delete the entire data directory manually. If recovery is canceled or interrupted, retrying uses the same candidate file for the current index. SQLite rolls back incomplete writes to that file. If full recovery cannot proceed because a usable archive is missing, the service preserves the previous state. Recovering a damaged `archives.sqlite3` requires the original ZIPs or a backup. To make a file-level backup, stop all processes using the storage and copy the entire directory. The SQLite schema version is independent of the configuration, product, and data versions.
