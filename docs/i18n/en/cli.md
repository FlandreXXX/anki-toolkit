# CLI reference

[Русский оригинал](../../cli.md) · [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/500ca45d2fd938164f80d35d0a42288e63addd54/docs/cli.md)

> The Russian original is authoritative. This translation reflects the linked revision and may not include later changes. See [language policy](https://github.com/FlandreXXX/anki-toolkit/blob/main/AGENTS.md#language-and-style).

[Documentation](README.md) · [Installation](installation.md)

Use the installed command `anki-toolkit` or `python -m anki_toolkit`. From the repository root, use `uv run anki-toolkit` in a development environment or `uv run --no-dev anki-toolkit` for an installation without development dependencies.

## Frequency scoring

Install the optional `frequency` extra with `--extra frequency` as described in the [analysis guide](frequency-analysis.md). In JSON, each candidate has the `unit` type and the `origin` (`user` for a personal entry, `lexical` for a lexical variant). The command accepts Japanese text, `--unit auto|word|expression`, and, for words, `--reading`, `--pos`, and `--sublemma`. The common options below apply.

```console
anki-toolkit frequency 食べた --json
anki-toolkit frequency 端 --reading はし --pos 名詞
anki-toolkit frequency 雪が降る --unit expression --json
```

A diagnostic response without a number also means the request succeeded. Automatic corpus scores require `automatic=true` and a numeric `score`; batch filling also accepts an unambiguous personal score (`status: "personal"`, including 0). A personal score has `status: "personal"`, `reference: "user"`, and empty `evidence`; the number 0 is a real score. In the text output the Russian word «Предварительно» (“Preliminary”) is printed only for a numeric `preliminary`; without a number the status and reason are printed without that label. Candidates in the text output show the reading, POS, and lemma subtype when present. Invalid input returns code 5; a missing morphology package returns 4. The raw observations remain available through `dictionary frequency`.

## Help and common options

```console
anki-toolkit --help
anki-toolkit --version
anki-toolkit dictionary user edit --help
python -m anki_toolkit --version
```

Use `-h/--help` at any command level. The global `--version` flag prints the package version. Pass the following options to the leaf subcommand, not its parent command group.

| Option | Purpose |
| --- | --- |
| `-c/--config PATH` | Path to a local JSON configuration file; omit to use built-in defaults |
| `--data-dir PATH` | Absolute data directory path; overrides `dictionaries.data_dir` before validation |
| `--json` | Machine-readable output: one JSON document on stdout, without progress messages |

If command-line syntax is invalid, argparse prints a diagnostic to stderr and exits with code 2, even with `--json`. Use `--` before a query that begins with a hyphen. See [configuration](configuration.md) for precedence and validation rules.

## Configuration

| Command | Result |
| --- | --- |
| `config show` | Effective configuration |
| `config validate` | Validate effective configuration |

```console
anki-toolkit config show -c ./config.json
anki-toolkit config validate -c ./config.json --json
anki-toolkit config show --data-dir "D:/словари и данные"
```

The last example uses a Windows path containing Cyrillic characters and spaces. On Linux or macOS, use an absolute path appropriate for your OS. Neither configuration command writes a configuration file.

### Configuration output formats

The human-readable output of `config show` lists one setting per line:

```console
$ anki-toolkit config show
schema_version = 1
pitch_accent.enabled = true
dictionaries.data_dir = null
dictionaries.check_for_updates = true
display.high_tone_color = "#d66796"
display.low_tone_color = "#708bd4"
display.outline_width = 2.5
display.corner_radius = 6.0
display.padding = 10.0
display.font_scale = 1.0
appearance.theme = "inherit"
frequency.rules = []
frequency.overwrite = false
```

The displayed values use JSON notation: quoted strings, unquoted `null` for an unset path, and numbers as-is. The output follows schema section order. Neither the layout nor its ordering is a stable machine interface. Use `--json` for scripts rather than parsing human-readable output.

Validate a file (the Russian success message means “configuration is valid”):

```console
$ anki-toolkit config validate -c ./config.json
конфигурация корректна
```

The exit code is `0`.

Both commands also support JSON output. `config show --json` prints the effective configuration object; `config validate --json` returns an object containing a validity flag and the configuration. The CLI indents JSON with two spaces:

```console
$ anki-toolkit config show --json
{
  "schema_version": 1,
  "pitch_accent": {
    "enabled": true
  },
  "dictionaries": {
    "data_dir": null,
    "check_for_updates": true
  },
  "display": {
    "high_tone_color": "#d66796",
    "low_tone_color": "#708bd4",
    "outline_width": 2.5,
    "corner_radius": 6.0,
    "padding": 10.0,
    "font_scale": 1.0
  },
  "appearance": {
    "theme": "inherit"
  },
  "frequency": {
    "rules": [],
    "overwrite": false
  }
}
```

`config validate --json` prints the same configuration object wrapped in `{"valid": true, "config": {…}}`.

Override the data directory. This example preserves the Unicode path and illustrates JSON backslash escaping:

```console
$ anki-toolkit config show --data-dir "D:\словари и данные"
...
dictionaries.data_dir = "D:\\словари и данные"
...
```

On a configuration error, human-readable mode prints one line to stderr and returns exit code `1`. The Russian diagnostic in this example says that the color must have the form #rrggbb:

```console
$ anki-toolkit config validate -c ./config.json
ошибка конфигурации (display.high_tone_color): цвет должен иметь вид #rrggbb
```

Machine-readable mode prints one JSON document to stdout:

```console
$ anki-toolkit config validate -c ./config.json --json
{
  "error": {
    "kind": "invalid_value",
    "parameter": "display.high_tone_color",
    "message": "цвет должен иметь вид #rrggbb"
  }
}
```

The fields `kind`, `parameter`, and `message` form a stable interface. The exact diagnostic text in `message` depends on the error. For file errors, `parameter` contains the path rather than a configuration parameter name.

Exit codes are listed in the [common table](#exit-codes). The CLI does not print a stack trace for expected errors.

At present, the CLI provides human-readable help and diagnostics in Russian, including help for nested commands and errors for unknown commands or missing required arguments. Command names, flags, and machine-readable keys and values are unchanged: for example, `--json`, `--data-dir`, `show`, and `validate`. Diagnostics originating outside the application, such as OS access errors or JSON decoder messages, appear as technical details alongside the Russian explanation.

## Dictionary commands

Each dictionary subcommand accepts `-c/--config`, `--data-dir`, and `--json`. The CLI applies `--data-dir` before validating `dictionaries.data_dir`. The catalog and `verify --archive` work even when `data_dir: null`. Installation and import can create storage; lookup and other read-only operations use existing files only.

| Subcommand after `dictionary` | Action |
| --- | --- |
| `catalog` | List known sources, terms of use, and update channels |
| `list` | Show installed sources, revisions, priorities, statistics, and state |
| `import ARCHIVE [--id ID] [--replace]` | Install a local Yomitan ZIP, JMdict XML or gzip, or a frequency TSV. For the Japanese Tatoeba export, `--id tatoeba-jpn` is mandatory and confirms the snapshot's origin. For targeted replacement, specify `--id ID --replace` |
| `install ID` | Download and install a catalog source: Kanjium, JMdict, BCCWJ1 SUW, CEJC SUW, or Tatoeba. For BCCWJ1 SUW and CEJC SUW the pinned official edition is downloaded and its SHA-256 verified; for Tatoeba the current official export is downloaded and its structure verified |
| `verify --archive ARCHIVE` | Validate the original file and print statistics |
| `verify --id ID` | Verify stored data, metadata, index rows, and index integrity |
| `frequency --term TERM [--unit word\|expression]` | Get [observations from all corpora](frequency.md) and the reasons for missing data. By default, a lemma is looked up |
| `lookup --term TERM --reading READING` | Retrieve the exact pair and all its accents |
| `check-updates [ID]` | Check for updates to one or all installed sources |
| `update ID [--replace]` | Download and install a verified update; `--replace` authorizes replacing content under the same revision or release |
| `rebuild ID` | Recover the index from stored original data; ID must identify an installed source |
| `remove ID` | Remove an installed source and its entries |
| `priority [ID ...]` | Show source priority, or set it by supplying every installed source ID in order |

### Updates and replacement confirmation

`dictionary update ID --json` returns an object with `check` (update-check status, revisions, and error details) and `result` (installation result or `null`). By default, an update cannot silently replace content under an unchanged revision or GitHub tag. Use `--replace` to authorize replacement from a verified release; the flag does not bypass SHA-256, metadata, integrity, or source-snapshot freshness checks. For JMdict, the flag permits changed content with the same release date, but not a downgrade. For Yomitan, it cannot authorize a revision that the update check rejects as not newer.

| Machine-readable result | Interpretation |
| --- | --- |
| `result.status: "installed"` | A verified update was installed |
| `result.status: "unchanged"` | The stored archive was confirmed unchanged |
| `result.status: "rebuilt"` | The index was rebuilt from verified data |
| `result: null`, `check.status: "unsupported"` | Source has no update channel; nothing installed, code 0 |
| `result: null`, `check.status: "unknown"` | The update check could not confirm an acceptable release. If `check.error` is present, its category determines the exit code |
| `error` | A dictionary operation failed (for example, due to a conflict) and returned the corresponding nonzero exit code |

`check.status` describes the update check, not whether installation took place. An explicitly authorized replacement may produce an installation result alongside an initial `unknown` status. The CLI returns 0 if `result` is present, or if it is absent and the check did not report an error. Exit code 0 alone does not establish that the dictionary is up to date. Check both fields and run `dictionary verify --id ID` if needed. For details on update channels, see [sources and updates](dictionaries.md#sources-and-updates).

### Exit codes

| Code | Machine-readable result |
| --- | --- |
| `0` | The operation succeeded. Lookup returns `match`; update checks can return `available`, `current`, or `unsupported`. Reimporting identical bytes into the same source returns `unchanged`. |
| `1` | Configuration error |
| `2` | Invalid command-line syntax |
| `3` | `not_found` for an unknown spelling, or `reading_mismatch` when the spelling is known but the requested reading is not |
| `4` | `no_dictionary` when an accent source is absent, `not_configured`, `storage_missing`, `storage_unavailable`, `archive_missing`, `unknown_source`, `busy`, `network`, or `cancelled` |
| `5` | `invalid_input`, `invalid_archive`, `archive_corrupt`, `storage_corrupt`, `schema_unsupported`, `metadata_mismatch`, `index_mismatch`, `unsafe_url`, `integrity`, or `conflict` |

A dictionary error contains `kind`, `message`, and `location`. For schema errors, `location` identifies the filename, schema field names, and array indices. The diagnostic replaces keys in open data mappings (such as `tagMeta`) with `*`. When checking multiple sources, each source error appears inside its own `unknown` result, and the command returns the highest exit code among those errors. `unsupported` means that no update channel is available. A successful update check does not modify installed dictionaries. Progress messages are excluded from JSON stdout. Press Ctrl+C to cancel the operation.

The CLI omits URL query strings, fragments, and credentials before the hostname from displayed URLs. The service uses the full stored URLs for network operations.

## Custom entries

| Command after `dictionary user` | Action |
| --- | --- |
| `list` | List custom entries |
| `export --output FILE` | Export all custom entries (with an accent, a frequency score, or both) to JSON |
| `import --input FILE [--apply] [--replace TERM READING]` | Validate or apply a set of entries; `--replace` permits replacing an existing pair, including an entry with refinements or an expression |
| `preview TERM [READING] [--position ...] [--frequency N]` | Validate an entry without saving it |
| `add TERM [READING] --position ...` / `add TERM --frequency N` | Add an accent, a frequency score, or both properties |
| `edit TERM [READING] [--position ...] [--frequency N] [--clear-accent] [--clear-frequency] [--term NEW_TERM] [--reading NEW_READING] [--new-pos POS] [--new-sublemma SUBLEMMA] [--clear-pos] [--clear-sublemma]` | Edit an entry, including its key, refinements, or one of its properties |
| `remove TERM [READING] [--unit word\|expression]` | Delete an exact entry |
| `identify-contours --sha256 HASH --semantics legacy/current` | Identify the known contour semantics of the entire stored custom archive |

For a word, an entry with only a frequency score is allowed: the reading may be omitted, `--frequency` accepts an integer from 0 to 100, and zero is stored as a value. `--unit expression` creates an expression entry without a reading or tones. The `--pos` and `--sublemma` refinements apply to words with a frequency score. Repeat `--position` for multiple variants; it accepts a number or an H/L string. `--clear-accent` and `--clear-frequency` remove one property while keeping the other; an entirely empty entry cannot be saved. For edit/remove, the original entry is given as positional arguments, `--unit`, `--pos`, and `--sublemma`; new refinement values are set only with `--new-pos`/`--new-sublemma` or removed with `--clear-pos`/`--clear-sublemma`. A missing original entry returns `not_found` and exit code 3.

A successful save returns `status: "saved"` and `entry`; removal returns `removed` and the entry; listing returns `entries`; preview returns `morae` and `contours`; import and export return counters and `applied`; identifying semantics returns `identified`, the hash, and the semantics. Examples, valid values, and limitations are in the [custom entries guide](user-entries.md).

## Pitch accent analysis

Before running these examples, set `$dictDir` in your shell to the absolute path of the directory containing installed dictionaries. If necessary, follow the [dictionary setup and quick start](installation.md#first-cli-analysis). In PowerShell, use the directory from that guide as follows:

```powershell
$dictDir = Join-Path (Get-Location).Path 'toolkit-dictionaries'
```

In a POSIX-compatible shell, set `dictDir="$PWD/toolkit-dictionaries"`. In subsequent commands, quote the path as `--data-dir "$dictDir"`.

```powershell
anki-toolkit pitch analyze 'まゆげ{眉毛}' --data-dir $dictDir --json
anki-toolkit pitch analyze '{工場}' --data-dir $dictDir --json
anki-toolkit pitch analyze 'こうじょう,こうば{工場}' --data-dir $dictDir
anki-toolkit pitch analyze '*{工場}' --data-dir $dictDir --json
```

`pitch analyze QUERY` accepts a single query string. See [pitch accent analysis](pitch-accent.md#json-api-and-errors) for reading selection, JSON schemas 1 and 2, `status` values, and exit codes. Exit code 0 also includes `partial` results: successful execution does not imply that every pair has a usable pitch contour.

## Complete dictionary workflow

This PowerShell example uses a separate, empty data directory with an absolute path. Once installed, a dictionary supports lookup and verification offline. `check-updates` and `update` require HTTPS. Inspect the JSON returned by `update`: a successful exit code alone does not establish that a release was installed or confirmed. See [updates and replacement confirmation](#updates-and-replacement-confirmation).

```powershell
$dictDir = Join-Path ([IO.Path]::GetTempPath()) "anki-dictionary-example-$([guid]::NewGuid())"
anki-toolkit dictionary catalog
anki-toolkit dictionary install kanjium --data-dir $dictDir --json
anki-toolkit dictionary list --data-dir $dictDir
anki-toolkit dictionary verify --id kanjium --data-dir $dictDir
anki-toolkit dictionary lookup --term 眉毛 --reading まゆげ --data-dir $dictDir --json
anki-toolkit dictionary check-updates kanjium --data-dir $dictDir
anki-toolkit dictionary update kanjium --data-dir $dictDir --json
anki-toolkit dictionary lookup --term 文句 --reading もんく --data-dir $dictDir --json
anki-toolkit dictionary rebuild kanjium --data-dir $dictDir
anki-toolkit dictionary priority kanjium --data-dir $dictDir
anki-toolkit dictionary remove kanjium --data-dir $dictDir
```

On Linux or macOS, replace the first PowerShell line in the full workflow with `dictDir=$(mktemp -d)`. Proceed only after successfully creating a separate, empty directory with an absolute path. In the remaining commands, pass `--data-dir "$dictDir"`. The `remove` command removes the dictionary from this test storage, not the directory itself.

For your own ZIP, use `dictionary verify --archive ARCHIVE` and `dictionary import ARCHIVE --id ID --data-dir PATH`. For a manual replacement, specify the assigned or explicitly chosen source ID. See the [dictionary documentation](dictionaries.md) for commands, status values, formats, licenses, and recovery.

## Encoding and diagnostics

The CLI uses UTF-8 on stdout and stderr with `errors="replace"`. Configuration JSON emits non-ASCII characters directly. Dictionary and analysis results instead escape non-ASCII characters (`ensure_ascii=True`). Both forms are valid JSON without a BOM; parse the JSON rather than comparing raw strings.

Successful dictionary commands in human-readable mode produce JSON-like output with control characters escaped, but this is not a stable machine interface. When analysis returns a nonzero exit code, its text output goes to stderr. Configuration errors in JSON contain `error.kind`, `error.parameter`, and `error.message`; dictionary errors contain `error.kind`, `error.location`, and `error.message`. Argument parsing errors do not use this format.

| Symptom | What to check |
| --- | --- |
| Code 1 | `config validate -c PATH --json` and [parameter diagnostics](configuration.md#diagnostics) |
| Code 2 | Final subcommand help, flag position, and required arguments |
| Code 3 | Spelling and reading; presence of the exact pair |
| Code 4 | Whether the configured path is absolute, required sources are installed, and the network is available for updates |
| Code 5 | Input, archive, and index diagnostics; [data recovery](dictionaries.md#storage-and-recovery) |

When integrating the CLI with scripts or other applications, inspect both the exit code and the response structure. When checking multiple sources, individual errors may be nested in the result array.

## Engineering operations

Use a separate absolute data directory and new output paths. For settings, import, export, and diagnostic files, specify direct paths without parent traversal or links. Relative paths are limited to the working directory. Choose an absolute path explicitly and verify its destination. The example is for the `sh` shell, after building the resources and installing the package into the project environment.

```sh
data="$PWD/lab"
anki-toolkit dictionary user add 眉毛 まゆげ --position 1 --data-dir "$data" --json
anki-toolkit doctor --data-dir "$data" --json
anki-toolkit config set display.outline_width 3.5 --config settings.json --json
anki-toolkit config reset display.corner_radius --config settings.json --json
anki-toolkit dictionary user export --data-dir "$data" --output entries.json --json
anki-toolkit dictionary user import --input entries.json --data-dir "$PWD/copy" --json
anki-toolkit dictionary user import --input entries.json --data-dir "$PWD/copy" --apply --json
```

New reports have `version: 1`. For scripts, specify `--json`. Code 1 means a configuration error, 2 an argument parsing error, 3 no match, 4 unavailability, cancellation, or an I/O failure, and 5 invalid data. If output fails after a write, re-read the state with `config show` or `dictionary user list` before retrying. If writing an artifact is refused, check the process exit code even when stdout has already been received.

`doctor` returns the version, environment, presence of both bundle files, the configuration and directory source, and each dictionary's identifier, revision, capabilities, and priority, plus the index state and generation identifier. Basic readiness requires matching package versions, the resources, and at least one source with every installed source in a healthy state. Installing only JMdict does not confirm that accents are available. Run a full content check separately with `dictionary verify`. The check does not install packages or read Anki profile settings.

`set` accepts one JSON value, including quoted strings, booleans, numbers, and `null` where the catalog allows it. `reset` restores one key from the built-in schema. Both commands require an explicit file, create it from the default values when it is absent, and save the validated full model atomically. `--data-dir` is not allowed here. The result contains `applied` and `config`. The Anki window uses the host's own storage.

Export is a JSON object with the `version`, `semantics`, and `entries` fields. If every entry is an accent word without refinements, the export remains compatible with the previous CLI: `{"version":1,"semantics":"current","entries":[{"term":"眉毛","reading":"まゆげ","positions":[1,"LHH"]}]}`. If the set contains a frequency score, expressions, or `pos`/`sublemma` refinements, `version: 2` is used with the full set of entry fields; import accepts both versions. Historical variants are converted by the service into an editable form while preserving semantics. Check `previous_semantics`. Undetermined semantics of an ambiguous archive require separate identification. Import accepts up to 16 MiB. Without `--apply` it returns a plan. `conflicts` lists the first 32 zero-based indices, and `conflict_count` gives the total. For targeted replacement, repeat `--replace 雨 あめ` for every permitted pair. Collisions within the input are forbidden. An empty or identical set gives `applied=false`. Applying repeats the plan against a fresh snapshot and validates it before a single publish. No lock is held between the two calls.

### Package, trace, and profile

```sh
printf '%s\n' '{"id":"a","query":"まゆげ{眉毛}"}' '{"id":"b","query":"{雨}"}' > requests.jsonl
anki-toolkit pitch analyze-batch --input requests.jsonl --output results.jsonl --data-dir "$data" --json
anki-toolkit pitch analyze 'まゆげ{眉毛}' --data-dir "$data" --trace-output trace.jsonl --profile profile --json
```

The input JSONL in UTF-8 contains exactly two string fields, an ID of 1–128 characters and a query. Each line is decoded strictly as UTF-8: UTF-16, UTF-32, and a BOM are rejected as invalid data with code 5. The limit is 1 MiB per line. Order and repetitions are preserved. Results contain `version,id,index,code,result`, the index is zero-based, and the domain JSON matches a single analysis. `--problems` excludes only `found` from the file. The final code is the maximum of the line codes; `partial` gives 0. The `counts` summary covers all processed lines. An empty input and a format violation give 5. An interruption can leave a file prefix; accept it only with the `complete` flag in mind. Completing the traversal does not mean every request succeeded. Each lookup uses the regular read transaction, and a single generation for the whole file is not guaranteed.

For both commands, the repeatable filters `--trace-component sql`, `--trace-request a` and the limits `--trace-limit 10000 --trace-bytes 4194304` are available (a maximum of 1 million events and 64 MiB plus the final line). For a single request the ID is `1`. Event relations are given by `trace_id`, `span_id`, and `parent_id`, and order by `sequence`. The last line contains counters, `dropped` losses, and the number of unfinished background requests `pending`. Zero losses do not confirm coverage of every stage. Filtering considers only the selected events. In detailed mode, candidates and contours are represented as JSON objects. Batch line identifiers reach the trace, so do not include private data in them. On POSIX, a new trace is created with permissions no broader than 0600 and the profile directory with 0700. On Windows, access depends on directory permissions and system settings. Local storage by itself does not ensure confidentiality. The SQLite plan is tied to the version, `execute` measures the call until the cursor returns, and `transaction` includes reads and waits. Only an explicit local `--detailed` enables the query, configuration, SQL with values, and detailed analysis. The profile in the new directory contains `profile.prof` for pstats and `summary.json` with per-function own time by CPU time, total duration, and the peak of Python allocations. The measurement covers the call after argument parsing until just before the profile and trace are written: writing the files is not included in the duration, and the profiler is stopped before they are saved. Both tools add their own overhead.
