# CLI reference

[Русский оригинал](../../cli.md) · [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/6bbfb2f0a4971ecae8a4529d664c33da66523ff7/docs/cli.md)

> Russian is the canonical documentation. This English translation was checked against the linked revision; later changes may not yet be reflected. See [language policy](https://github.com/FlandreXXX/anki-toolkit/blob/main/AGENTS.md#language-and-style).

[Documentation](README.md) · [Installation](installation.md)

Use the installed command `anki-toolkit` or `python -m anki_toolkit`. From the source checkout root, you can run `uv run anki-toolkit` (developer environment) or `uv run --no-dev anki-toolkit` (user installation).

## Help and common options

```console
anki-toolkit --help
anki-toolkit --version
anki-toolkit dictionary user edit --help
python -m anki_toolkit --version
```

`-h/--help` is available at every level. `--version` is a global flag; it prints the package version. Supply the following options to the final subcommand, not the parent group.

| Option | Purpose |
| --- | --- |
| `-c/--config PATH` | Explicit local JSON file; built-in defaults apply without the flag |
| `--data-dir PATH` | Absolute path overriding `dictionaries.data_dir` before validation |
| `--json` | Machine-readable mode: one JSON document in stdout when executing the command, without progress output |

On a syntax error argparse prints diagnostics to stderr and returns 2, even if `--json` was specified. For a query starting with a hyphen, use the separator `--`. Layer precedence and validation rules are described in [configuration](configuration.md).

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

The last command uses a Windows path. On Linux/macOS, use an absolute path for the current OS. Neither of these commands writes a configuration file.

### Configuration output formats

Display effective configuration in human-readable form, one line per parameter:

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

Values are printed in JSON form: strings in quotes, an absent path as unquoted `null`, and numbers as they are. Line order follows the schema's section order. Both are implementation details, not format contracts: do not parse human-readable output; use `--json` for machine processing.

Validate a file (the actual Russian output means "configuration is valid"):

```console
$ anki-toolkit config validate -c ./config.json
конфигурация корректна
```

The exit code is `0`.

The same successful operation in machine-readable form (`config show --json` prints the effective configuration object, while `config validate --json` prints an object containing a validity flag and the configuration). JSON is indented with two spaces:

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

Override the data path:

```console
$ anki-toolkit config show --data-dir "D:\словари и данные"
...
dictionaries.data_dir = "D:\\словари и данные"
...
```

Errors. Human-readable mode produces one line in stderr and exit code `1` (the Russian diagnostic says that the color must have the form #rrggbb):

```console
$ anki-toolkit config validate -c ./config.json
ошибка конфигурации (display.high_tone_color): цвет должен иметь вид #rrggbb
```

Machine-readable mode produces one JSON document in stdout:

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

The structure (`kind`, `parameter`, `message`) is stable, while the exact text of `message` depends on the specific violation. For file errors, `parameter` contains the path rather than a configuration parameter name.

Exit codes are listed in the [common table](#exit-codes). Expected scenarios do not print a stack trace.

Human-readable help and application diagnostics are in Russian, including nested commands, unknown commands, and missing required arguments. Machine-readable command names, keys, and values are not translated: `--json`, `--data-dir`, `show`, and `validate` remain unchanged. Errors whose text is generated outside the application (for example, OS access denial or a JSON decoder message) appear as technical details alongside the Russian explanation.

## Dictionary commands

You can add `-c/--config`, `--data-dir`, and `--json` to each subcommand. `--data-dir` overrides `dictionaries.data_dir` before validation. The catalog and `verify --archive` work with `data_dir: null`. Installation and import can create storage. Lookup and other read operations use existing files only.

| Subcommand after `dictionary` | Action |
| --- | --- |
| `catalog` | Show known sources, terms of use, and channels |
| `list` | Show installed sources, revisions, priorities, statistics, and state |
| `import ARCHIVE [--id ID] [--replace]` | Install a local Yomitan ZIP, JMdict XML, or gzip. For targeted replacement, specify `--id ID --replace` |
| `install kanjium` / `install jmdict` | Download and install a catalog source |
| `verify --archive ARCHIVE` | Validate the original file and print statistics |
| `verify --id ID` | Verify stored data, metadata, rows, and index integrity |
| `lookup --term TERM --reading READING` | Retrieve the exact pair and all its accents |
| `check-updates [ID]` | Check the publication for one or all installed sources |
| `update ID [--replace]` | Download and apply a verified publication; `--replace` confirms byte replacement under the same revision or publication |
| `rebuild ID` | Recover the index from stored original data |
| `remove ID` | Remove an installed source and its entries |
| `priority [ID ...]` | Show order or set it using the complete list of installed IDs |

### Updates and replacement confirmation

`dictionary update ID --json` returns an object with `check` (publication-check state, revisions, error information) and `result` (installation result or `null`). An ordinary update does not allow contents to be silently replaced under the same revision or GitHub tag. `--replace` explicitly permits such replacement for a verified publication, but does not bypass SHA-256, metadata, integrity, or source-snapshot freshness checks. For JMdict it permits replacing contents with the same release date, but not downgrading to an older edition. For Yomitan it does not permit downloading a revision rejected as not newer.

| Machine-readable result | Interpretation |
| --- | --- |
| `result.status: "installed"` | Verified publication installed |
| `result.status: "unchanged"` | Operation confirmed that the stored archive is unchanged |
| `result.status: "rebuilt"` | Index recovered from verified data |
| `result: null`, `check.status: "unsupported"` | Source has no update channel; nothing installed, code 0 |
| `result: null`, `check.status: "unknown"` | Check did not confirm an acceptable publication; if `check.error` exists, the code follows its category |
| `error` | Operation ended with a dictionary error, such as a conflict, and the corresponding nonzero code |

`check.status` reflects the check state, not the fact of installation: a confirmed replacement can return an installation result alongside the original `unknown`. The CLI returns code 0 when `result` is present, or when `result` is absent and there is no check error. Code 0 alone therefore does not prove that the dictionary is current. Check both fields and run `dictionary verify --id ID` if needed. For channel details, see [sources and updates](dictionaries.md#sources-and-updates).

### Exit codes

| Code | Machine-readable result |
| --- | --- |
| `0` | Operation successful. Lookup returned `match`; update checks can return `available`, `current`, or `unsupported`. Reimport of identical bytes into the same source returns `unchanged`. |
| `1` | Configuration error from the existing CLI |
| `2` | Command-line syntax error |
| `3` | `not_found` for absent spelling or `reading_mismatch` for a known spelling with a different reading |
| `4` | `no_dictionary` when an accent source is absent, `not_configured`, `storage_missing`, `storage_unavailable`, `archive_missing`, `unknown_source`, `busy`, `network`, or `cancelled` |
| `5` | `invalid_input`, `invalid_archive`, `archive_corrupt`, `storage_corrupt`, `schema_unsupported`, `metadata_mismatch`, `index_mismatch`, `unsafe_url`, `integrity`, or `conflict` |

A dictionary error contains `kind`, `message`, and `location`. For schema diagnostics, `location` consists of the filename, schema field names, and array indices; keys of open data mappings (`tagMeta` and similar) are replaced with `*`. During a grouped update check, an individual source error is nested inside its `unknown` result, and the command returns the highest code among those errors. `unsupported` indicates that no channel exists. A successful check does not change the installed set. Service progress is excluded from JSON stdout. Ctrl+C cancels the CLI operation.

In CLI output, addresses are shown without query strings, fragments, and credentials preceding the hostname. The service uses the complete stored addresses for network operations.

## Custom entries

| Command after `dictionary user` | Action |
| --- | --- |
| `list` | List personal entries |
| `preview TERM READING --position POSITION` | Validate the contour and get morae and tones without writing |
| `add TERM READING --position POSITION` | Add a pair |
| `edit TERM READING --position POSITION [--term NEW_TERM] [--reading NEW_READING]` | Edit an entry, including its key |
| `remove TERM READING` | Delete an exact pair |
| `identify-contours --sha256 HASH --semantics legacy/current` | Specify the known semantics of the entire stored custom archive |

`--position` is required for preview/add/edit, can be repeated for multiple variants, and accepts a number or H/L. For edit/remove, the original pair is supplied as positional arguments; an absent pair gives `not_found` and code 3. Successful saving returns `status: "saved"` and `entry`; deletion returns `removed` and the entry; listing returns `entries`; preview returns `morae` and `contours`; semantics identification returns `identified`, the hash, and semantics. Examples, valid values, and limitations are in the [custom entries guide](user-entries.md).

## Pitch accent analysis

Before the examples, set `$dictDir` in the current PowerShell session to the absolute path of the directory containing installed dictionaries. If they are not installed yet, follow [first analysis and dictionary setup](installation.md#first-cli-analysis). For example, for the directory from that guide:

```powershell
$dictDir = Join-Path (Get-Location).Path 'toolkit-dictionaries'
```

```powershell
anki-toolkit pitch analyze 'まゆげ{眉毛}' --data-dir $dictDir --json
anki-toolkit pitch analyze '{工場}' --data-dir $dictDir --json
anki-toolkit pitch analyze 'こうじょう,こうば{工場}' --data-dir $dictDir
anki-toolkit pitch analyze '*{工場}' --data-dir $dictDir --json
```

`pitch analyze QUERY` takes one query string. For reading selection, JSON forms (schemas 1 and 2), `status` values, and exit codes, refer to the [domain contract](pitch-accent.md#json-api-and-errors). Overall code 0 includes `partial`: process success does not imply full coverage of every pair.

## Complete dictionary workflow

This PowerShell example uses a separate empty directory with an absolute path. Lookup and verification of an installed dictionary continue to work after disconnecting from the network. `check-updates` and `update` require HTTPS. Check the machine-readable result of `update`: a successful exit code alone does not guarantee that the publication was installed or confirmed. See [updates and replacement confirmation](#updates-and-replacement-confirmation).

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

For your own ZIP, use `dictionary verify --archive ARCHIVE` and `dictionary import ARCHIVE --id ID --data-dir PATH`. Use the assigned or explicitly chosen ID for manual replacement. Commands, machine-readable statuses, format, licenses, and recovery are described in the [dictionary documentation](dictionaries.md).

## Encoding and diagnostics

The CLI configures stdout/stderr as UTF-8 with `errors="replace"`. Configuration JSON prints non-ASCII characters directly, while dictionary command and analysis results use ASCII Unicode escaping (`ensure_ascii=True`). Both are valid JSON without a BOM; use a JSON parser rather than comparing raw string representations. Human-readable output of successful dictionary operations presents data in JSON-like form with control characters escaped; this is not a machine-readable contract. Analysis text with a nonzero exit code goes to stderr. For configuration errors, the machine-readable object contains `error.kind`, `error.parameter`, and `error.message`; for dictionary errors, `error.kind`, `error.location`, and `error.message`. Argument parsing errors do not use this object.

| Symptom | What to check |
| --- | --- |
| Code 1 | `config validate -c PATH --json` and [parameter diagnostics](configuration.md#diagnostics) |
| Code 2 | Final subcommand help, flag position, and required arguments |
| Code 3 | Spelling and reading; presence of the exact pair |
| Code 4 | Configured absolute path, source presence, and network availability for updates |
| Code 5 | Input, archive, and index diagnostics; [data recovery](dictionaries.md#storage-and-recovery) |

For machine integrations, check both the exit code and response structure. During grouped update checks, individual errors may be nested inside the result array.
