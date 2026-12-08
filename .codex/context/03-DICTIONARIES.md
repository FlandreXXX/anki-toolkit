# Dictionaries

The dictionary data lifecycle: which sources exist, how an archive is validated,
how data reaches SQLite, how a lookup resolves, how user entries are stored, how
updates and recovery work, and where the boundaries of the subsystem are. The
user-facing contract, including the full command table and every machine status, is
[`docs/dictionaries.md`](../../docs/dictionaries.md); the corpus of hand-written
entries is [`docs/user-entries.md`](../../docs/user-entries.md). This document is
the map for changing the subsystem without breaking the invariants those documents
promise.

## The owner

`src/anki_toolkit/dictionaries/service.py` — `DictionaryService` — is the public API of the subsystem. Both the CLI (`cli/dictionary.py`, `cli/pitch.py` through the pitch module) and the Anki window (`anki/ui_model.py`) construct it with one argument: an absolute `Path` from the effective configuration, or `None` when the data directory is not configured. Nothing outside the subsystem reads the SQLite files directly except the tests.

Ownership inside the subsystem is split, and the split is real rather than a convention to be tidied away:

- `dictionaries/storage.py` owns the schema of both databases, the connections, the transactions' building blocks and the storage operations — `lookup`, `lookup_readings`, `installations`, `require`, `save`, `archive_copy`, `priorities`, `index_name`, `markers`, the index writer and the row readers.
- `dictionaries/service.py` coordinates the transactions and executes a bounded part of the SQL itself: the listing queries in `list()` and `_listed()`, the token snapshot in `_tokens()`, the priority read and write in `priority()`, the addressed deletion in `remove()` and the orphan cleanup in `_purge()`.

Service-level operations that span both files, the source identity derived from the archive, and every recovery path belong to `service.py`, because they need the coordinated transaction and the verified archive rather than a single query. Do not prescribe moving the remaining service SQL into `storage.py`: the current split is the architecture, and a move is a separate decision with its own review, not a defect to correct.

Supporting modules, each with a narrow job:

| Module | Owns |
| --- | --- |
| `model.py` | the typed results (`Installation`, `ArchiveIndex`, `LookupResult`, `Match`, `UpdateCheck`, `UpdateResult`, `Progress`, `Operation`, `Source`) and `ErrorKind` |
| `archive.py` | reading a Yomitan ZIP without unpacking it to disk, the size and ratio limits, schema validation, index parsing |
| `jmdict.py` | streaming XML/gzip parsing, the JMdict source descriptor, lexical entries |
| `lexical.py` | the structured lexical facts and their applicability to a spelling/reading pair |
| `user.py` | the `user` source descriptor, `UserEntry`, validation of editable records, and the in-memory user archive |
| `storage.py` | the two SQLite databases, their schemas, transactions, the index writer and the SQL of lookup |
| `network.py` | bounded HTTPS: URL validation, public-address resolution, redirects, one deadline for the whole transfer |
| `schemas/` | the Yomitan JSON schemas used by `jsonschema` and their GPL licence |

A behaviour implemented outside these modules — a normalisation in the CLI, an
archive limit in the UI model, an SQL query in a test helper — is in the wrong
place: it is unreachable from the other interface and diverges from the index.

## Sources

Two dimensions are easy to confuse, and they are independent. `Source.format` is the
*family* (`3` for a Yomitan archive, `"jmdict"`, `"user"`); `Source.channel` is the
*publication channel* (`"local"`, `"yomitan"`, `"github_release"`, `"edrdg"`). A
source can be a Yomitan archive published over `github_release` (Kanjium), a Yomitan
archive that self-publishes an `indexUrl` (`yomitan`), a plain local archive
(`local`), JMdict (`jmdict` over `edrdg`) or the user records (`user` over `local`).
A new format may reuse an existing channel, and a new channel may carry an existing
format: neither dimension implies the other. `storage._source()` is the only place
that constrains the pair, through `expected_channels` and `expected_capabilities`.

- `kanjium` — a Yomitan ZIP published as a GitHub release of the pitch-accent
  converter. The catalogue pins the release, its data revision, its record and
  variant counts and its SHA-256, because GitHub publishes no checksum for it.
  `_KANJIUM_INITIAL` in `service.py` is that pin; changing it is a data-contract
  change, not a cosmetic edit, and `tests/test_dictionary_integrity.py`,
  `test_pinned_kanjium_rejects_conflicting_published_digest` guards the conflict
  case.
- `jmdict` — the English JMdict release from EDRDG, `JMdict_e.gz`, with a local XML
  or gzip accepted on import. The revision is the generation date from the header,
  or the SHA-256 when the first 128 KiB carry no date. `jmdict.CATALOG` owns the
  URLs and the attribution text.
- `user` — the editable records, described in `user.py` with `id: "user"`,
  `format: "user"`, no network channel and the capabilities `pitch` and `readings`.

Any other ZIP imported locally gets an identifier and a channel from `service._source()`. Four things are decided independently there and must not be described as one condition: the **format** read from `index.json`, the **identifier**, the **channel**, and the **publication metadata** attached afterwards.

| Imported Yomitan ZIP | Identifier | Channel |
| --- | --- | --- |
| No `--id`, no usable update index | derived from the archive digest: `local-<sha256 prefix>` | `local` |
| No `--id`, updatable with a usable `indexUrl` | derived from the URL: `yomitan-<sha256 prefix of indexUrl>` | `yomitan` |
| A valid explicit `--id` | the given identifier | whichever the update metadata implies, not the identifier |

The identifier grammar is `SOURCE_ID` in `model.py`; it is validated by `service._id()` on import and again at the UI-model boundary (`anki/ui_model.py`, `source_id()`), so an unchecked string never reaches SQL. `service._source()` is the owner of the derivation: do not turn the hash details into a second contract here, and do not infer the channel from the identifier — the channel follows `index.updatable` and `index.index_url`, so an explicitly named archive can be `yomitan` and an automatically named one can be `local`.

Two special branches sit in front of that derivation and are preserved deliberately: a canonical Kanjium archive (matching digest and an implied or explicit `kanjium` identifier) becomes the pinned catalogue source with the `github_release` channel and its publication metadata, and a JMdict archive goes through `_lexical_source()`, which keeps the `jmdict` catalogue descriptor and its `edrdg` channel or turns an explicit identifier into a local lexical source. A `--id` that collides with the catalogue, with Kanjium or with the user source is refused with `CONFLICT`; the reserved identifiers are exactly those. The publication metadata of Kanjium (`import_archive()` passes it only for that identifier) is a property of that one source, **not** a general condition of the `yomitan` channel.

### Adding a source: the real chokepoints

A new source is rarely one catalogue entry, but the set of places that must change
follows from the kind of source, not from a fixed list. These are the current
integration points; check which of them the new source actually touches instead of
editing all of them:

- `_CATALOG` and `DictionaryService.install()` — installation resolves the
  identifier through the catalogue and otherwise reports `UNKNOWN_SOURCE`. A source
  that is not installable from the catalogue (a local archive, a user-imported ZIP)
  does not need an entry here.
- `service._consistent()` and `service._catalog()` — they pin the `github_release`
  channel, the release asset name and the download root
  (`_KANJIUM_DOWNLOAD_ROOT`) to Kanjium. Only a second *GitHub-release* source needs
  that root and the asset handling generalised; a source on another channel does not.
- `service.import_archive()` — it attaches publication metadata only for the Kanjium
  identifier; another published archive needs the same treatment or it imports as a
  plain local source.
- `Source` in `model.py` — `channel` is a closed `Literal`, and `format` is
  `SourceFormat = Literal[3, "jmdict", "user"]`. Widen `format` only for a new
  family, `channel` only for a new publication channel, and neither when an existing
  value already covers the source.
- `storage._source()` — saved rows are re-validated against the allowed channel and
  capability sets per format (`expected_channels`, `expected_capabilities`); a
  channel that is not listed there makes the stored data unreadable with
  `METADATA_MISMATCH` instead of failing loudly at write time.
- `frontend/src/bridge.ts` — the `Source` type duplicates `format` and `channel`
  for the interface, and `Dictionaries.svelte` hides the update action for a local
  channel; both must follow a widened set, and neither changes for a source that
  reuses existing values.
- `docs/dictionaries.md` — the public command table and the status lists are the
  user-facing contract of the new source.

`archive.parse_index()` already reads `indexUrl`, `downloadUrl` and `isUpdatable`,
so a published archive needs no archive-layer change; the update comparison itself
is in `service._check()`, `service._grouped()` and `service._release()`.

## Archive validation

`archive.py` is deliberately strict, and its limits are part of the contract:

- the central directory is read first and checked before any member list is built
  (member count, file size, unpacked size, per-bank size, index size, tag-bank size,
  compression ratio);
- no member is extracted to disk by name; banks are read one at a time and a ZIP
  path is never trusted;
- encryption, ambiguous paths, duplicate names, duplicate JSON keys, invalid UTF-8
  and non-finite numbers are refused rather than normalised;
- the archive comment is preserved in the stored ZIP and therefore changes its
  SHA-256;
- JSON is parsed with duplicate-key rejection and validated against the local
  Yomitan schemas by `jsonschema`, with schema errors converted to
  `DictionaryError(INVALID_ARCHIVE, ...)` carrying a `location` built from the file
  name, the schema field names and array indices. Open map keys (`tagMeta` and the
  like) appear as `*`.

One bad record aborts the whole import; there is no partial acceptance. The
observed effect of the limits is covered by `tests/test_dictionary_archive.py`.

## Priority, lookup and the index

Two SQLite files live in the data directory: `archives.sqlite3` holds the original
archives, the user records, the source rows, the priorities and the pointer to the
active index; `index.sqlite3` holds the derived keys and rows. `storage.py` owns
both schemas and both migrations (`SCHEMA_VERSION`, `_INDEX_VERSION`).

Invariants to preserve when touching storage:

- **Two-file commit.** Import and replacement touch both files in one SQLite transaction with `ATTACH`, a rollback journal in DELETE mode and `synchronous=EXTRA`. `tests/test_dictionary_integrity.py` asserts the journal mode and the synchronous level; opening a database in WAL mode is rejected rather than converted. `remove()` is the one deliberate exception: normally it deletes from both files in the same attached transaction, but when the index is unavailable it closes the connection to the damaged index, re-checks the active index pointer, and deletes from `main` in a separate transaction. Leftover index rows from that path are an inconsistent state, not a normal two-file operation, and recovery removes them through `_purge()` and a rebuild (`tests/test_dictionary_storage.py`, `test_removal_cleans_residual_index_entries_after_unavailable_index`).
- **Readers see a snapshot.** The index is replaced through a candidate file that is
  switched by the row pointer, so a reader never sees a half-built index.
- **Writers wait at most `BUSY_TIMEOUT`.** A source that changed after the check or
  the download started is refused by its revision marker rather than overwritten.
- **The index is derived, never authoritative.** `rebuild ID` reconstructs rows from
  the verified archive and the same external-key criteria as `verify`; when the index
  file itself is missing or physically corrupt the service builds a new one from all
  verified archives and switches the pointer atomically.
- **The deployed schema versions are independent** of the product version and of the
  configuration schema version.

Search semantics: keys are produced by `core.text` (`term_key`, `reading_key`), the
index stores the normalised pair plus the original forms, and `storage.lookup()`
resolves them with `LOOKUP_SQL`. Ordering is by source priority, bank number, row
order and variant order; user variants for an exact pair come first regardless of
the external order. An invalid stored pitch form or revision yields
`METADATA_MISMATCH` instead of a silent skip.

Priority is a total order over the installed identifiers, set through
`DictionaryService.priority()` and exposed as `dictionary priority [ID ...]` on the
CLI and as the `priority` action in the UI model. A partial list is refused; the
caller must name every installed source.

## User entries

`user.py` owns the editable records: one record per normalised spelling/reading
pair, positions either an integer or an H/L string, validated before anything is
stored. A string that does not match the mora count is rejected at validation time,
not at display time.

Mixed-kana contours written by older versions need a semantics hint. The archive
metadata records `legacy` or `current` per archive, set through
`set_user_contour_semantics()` (CLI: `dictionary user identify-contours`). When the
semantics are unknown and the two divisions disagree, the analysis reports the
ambiguity and preserves the stored values instead of guessing.

The editor in the Anki window saves through the same service
(`anki/ui_model.py`, `saveEntry`), so the CLI and the add-on always share one
database when they share one directory. Do not add a second writer, and do not
change the stored representation without a migration path and a recovery test:
`tests/test_dictionary_storage.py` and `tests/test_ui_model.py` are the evidence.

## Updates and network access

A lookup, a listing or a rendering does not touch the network, and neither does the ordinary analysis path. A download happens on an explicit `install`, `update` or `check-updates`, and there is exactly one automatic path beside them: the configuration window's own update check. Three things must be kept apart — the metadata request (`check-updates`, which fetches a publication description), the archive download (`install`/`update`, which fetches bytes), and the purely local analysis.

- **The automatic check is enabled by default, configuration-controlled and rate-limited.** `core/config.py:DEFAULT_MAPPING` sets `dictionaries.check_for_updates = True`, so a fresh installation performs it. `reloadSources()` in `frontend/src/App.svelte` calls `checkUpdates()` only when all of these hold: the dictionaries page was just opened, the request is still the current one and no conflicting operation is running (`canCheck()`), the stored configuration has the flag on, at least one installed source has a revision and a non-local channel, and `claimCheck` returns true for the current request. `config_dialog.py` answers `claimCheck` with `self.config.dictionaries.check_for_updates and self.claim_check()`, where `claim_check()` keeps a session-level guard (`last_automatic_check`, `monotonic()`) that permits one automatic check per hour. Turning the configuration flag off disables the whole automatic path; the flag alone is not enough to start it, and the session guard alone is not either. The one-hour interval is set by `claim_check()` in `config_dialog.py`; take it from there rather than from a copy.
- `network.py` permits public HTTPS only, at TLS 1.2 or above, with certificate
  verification and a public-address check on every redirect. Name resolution runs in
  a child process with its own budget, so cancellation and timeouts are real.
- One deadline covers resolution, connection, TLS, request, headers, redirects and
  the body read. A slow stream cannot extend it, and a transfer that finishes after
  the deadline is not reported as success.
- Cancellation surfaces as `CANCELLED`, not as a network error.
- A published SHA-256 is verified against the actual bytes. When the publication is
  current and its checksum matches the installed copy, `update` returns `unchanged`
  without downloading the ZIP. Different bytes under the same revision or tag
  require `--replace`.
- `check_updates()` returns one `UpdateCheck` per source; a broken source is
  isolated into its own `unknown` result and the command exits with the highest code
  among the individual errors.

`tests/test_dictionary_updates.py` drives the whole lifecycle against a local
synthetic HTTP server bound to `127.0.0.1` and an injected transport, so the suite
uses no external network; `DictionaryService(..., _transport=...)` is the injection
point. "Offline" here means no external host, not "no local sockets".

## Diagnostics and recovery

The recovery matrix is the part that is easiest to break and hardest to notice:

| State | Behaviour |
| --- | --- |
| Stored archive missing or unreadable | `list` shows the state without computing a hash; search reports the mismatch; an explicit import of a correct original restores the copy, keeping identifier, priority and neighbours |
| Index missing | `list` shows `index_missing`; search reports the discrepancy; `rebuild` performs a full reconstruction |
| Index physically corrupt | A new index is built from all verified archives and the pointer is switched; the damaged file stays on disk for diagnosis |
| Empty store with a corrupt index | A new installation is accepted and gets a working index under a new name |
| `archives.sqlite3` corrupt | Requires the original archives or a backup; the service does not invent data |
| Interrupted rebuild | The same candidate file is reused; SQLite rolls back the unfinished write |
| Removal with an unusable index | `remove ID` closes the connection to the damaged index, re-checks the active index pointer, and deletes the source and its archive from the main database in a separate transaction; leftover index rows are an inconsistent state that `rebuild` clears through `_purge()` |

Error kinds are the vocabulary of this matrix (`ErrorKind` in `model.py`); a new
failure path needs a kind, a user-facing Russian message and a test in
`tests/test_dictionary_storage.py` or `tests/test_dictionary_diagnostics.py`.

## Boundaries

- **Storage boundary**: the service owns everything inside the data directory. It
  never writes outside it and never assumes the directory exists.
- **Network boundary**: only `network.py`, only through the service, and only on an
  explicit command or through the bounded automatic check described above.
- **Responsibility boundary**: the service returns typed facts about spellings,
  readings, accents and lexical entries. Choosing a reading, segmenting morae and
  interpreting a contour belong to [`04`](04-PITCH-ACCENT.md). Rendering belongs to
  [`06`](06-FRONTEND.md). A selection rule implemented inside the dictionary layer
  would be invisible to the CLI and to the tests that pin the resolution order.
- **Vocabulary boundary**: `src/anki_toolkit/dictionaries/schemas/` is a vendored
  copy of the Yomitan schemas at the pinned upstream revision, with its licence.
  Update both together, and never hand-edit a vendored schema to make an archive
  pass.

## Checks

`tests/test_dictionary_archive.py` (archive and schema limits),
`tests/test_dictionary_storage.py` (priority, lookup, index issues, rebuild,
recovery), `tests/test_dictionary_updates.py` (check, update, cancellation,
offline transport), `tests/test_dictionary_integrity.py` (transaction guarantees,
pinned digest), `tests/test_dictionary_cli.py` (exit codes, escaping, URL
sanitising), `tests/test_dictionary_diagnostics.py` (safe Russian messages),
`tests/test_jmdict.py` (JMdict parsing and lexical lifecycle),
`tests/benchmarks/test_dictionary_benchmarks.py` and `tests/benchmarks/test_jmdict_benchmarks.py`
(opt-in performance). The command set is in [`07`](07-VERIFICATION.md).
