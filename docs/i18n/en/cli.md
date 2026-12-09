# CLI reference

[Русский оригинал](../../cli.md) · [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/59c8a04bb0a372df0597e3f77ff7970b3369b68e/docs/cli.md)

> The Russian original is authoritative. This translation reflects the linked revision and may not include later changes. See [language policy](https://github.com/FlandreXXX/anki-toolkit/blob/main/AGENTS.md#language-and-style).

[Documentation](README.md) · [Installation](installation.md)

Use the installed command `anki-toolkit` or `python -m anki_toolkit`. From the repository root, use `uv run anki-toolkit` in a development environment or `uv run --no-dev anki-toolkit` for an installation without development dependencies.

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
display.high_tone_color = "#f06292"
display.low_tone_color = "#42a5f5"
display.outline_width = 2.5
display.corner_radius = 6.0
display.padding = 10.0
display.font_scale = 1.0
appearance.theme = "inherit"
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
    "high_tone_color": "#f06292",
    "low_tone_color": "#42a5f5",
    "outline_width": 2.5,
    "corner_radius": 6.0,
    "padding": 10.0,
    "font_scale": 1.0
  },
  "appearance": {
    "theme": "inherit"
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
| `import ARCHIVE [--id ID] [--replace]` | Install a local Yomitan ZIP, JMdict XML, or gzip. For targeted replacement, specify `--id ID --replace` |
| `install kanjium` / `install jmdict` | Download and install a catalog source |
| `verify --archive ARCHIVE` | Validate the original file and print statistics |
| `verify --id ID` | Verify stored data, metadata, index rows, and index integrity |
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
| `preview TERM READING --position POSITION` | Validate a contour and return its morae and tones without writing data |
| `add TERM READING --position POSITION` | Add a pair |
| `edit TERM READING --position POSITION [--term NEW_TERM] [--reading NEW_READING]` | Edit an entry, including its key |
| `remove TERM READING` | Delete an exact pair |
| `identify-contours --sha256 HASH --semantics legacy/current` | Identify the known contour semantics of the entire stored custom archive |

Supply `--position` to preview/add/edit, repeating it for multiple variants. It accepts a numeric downstep position or an H/L string. For edit/remove, supply the original spelling–reading pair as positional arguments. If the pair is missing, the command returns `not_found` and exit code 3.

A successful save returns `status: "saved"` and `entry`; removal returns `removed` and the entry; listing returns `entries`; preview returns `morae` and `contours`; identifying semantics returns `identified`, the hash, and the semantics. Examples, valid values, and limitations are in the [custom entries guide](user-entries.md).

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
