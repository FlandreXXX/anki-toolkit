# Configuration

[Русский оригинал](../../configuration.md) · [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/6bbfb2f0a4971ecae8a4529d664c33da66523ff7/docs/configuration.md)

> Russian is the canonical documentation. This English translation was checked against the linked revision; later changes may not yet be reflected. See [language policy](https://github.com/FlandreXXX/anki-toolkit/blob/main/AGENTS.md#language-and-style).

## Why a single model

Configuration is defined by a single typed model in the core (`core/config.py`) and a single validator. The CLI uses this model: parsing and validating settings a second time in its own way would cause the same file to behave differently in the CLI and the add-on.

The model is a common serializable format:

- For the CLI: a JSON file whose path is explicitly supplied with `-c/--config`.
- For Anki: the mapping returned by `getConfig()` and accepted by `writeConfig()`.

Both forms carry the same keys and values, so identical data from a file and a mapping produces the same model.

## Validation boundary

The guarantee of valid values applies at the boundary, not at every step:

- `Config.from_mapping(...)` and `default_config()` are the single validation entry point: the result is either a valid model or `ConfigError`.
- `save_config_file(...)` runs the model through `from_mapping` again before writing the file; the Anki adapter separately validates settings through the common model before `writeConfig()`.
- `to_mapping()` only serializes: it does not validate values and is called on a model obtained from `from_mapping`.

Constructing dataclasses directly (`Config(...)`, `DisplayConfig(...)`) and using `dataclasses.replace()` do **not** validate values: these are internal ways to construct a model, not documented inputs. An invalid model constructed without `from_mapping` is rejected at the existing save boundary before it can reach the file.

## Settings

| Setting | Type | Rule | Default |
| --- | --- | --- | --- |
| `schema_version` | int | Only the current schema version (`1`) is supported | `1` |
| `pitch_accent.enabled` | bool | Strictly `true`/`false`; the explicit [`pitch analyze`](pitch-accent.md) command works with either value | `true` |
| `dictionaries.data_dir` | null or str | `null` means not configured; a string must be an absolute path, without NUL and not empty; the directory need not exist | `null` |
| `dictionaries.check_for_updates` | bool | Strictly `true`/`false` | `true` |
| `display.high_tone_color` | str | `#` followed by six hexadecimal digits (`#[0-9a-fA-F]{6}`), normalized to lowercase | `#f06292` |
| `display.low_tone_color` | str | Same rule | `#42a5f5` |
| `display.outline_width` | number | Finite number, `0.0 ≤ x ≤ 8.0` | `2.5` |
| `display.corner_radius` | number | Finite number, `0.0 ≤ x ≤ 24.0` | `6.0` |
| `display.padding` | number | Finite number, `0.0 ≤ x ≤ 32.0` | `10.0` |
| `display.font_scale` | number | Finite number, `0.5 ≤ x ≤ 3.0` | `1.0` |
| `appearance.theme` | str | `"inherit"`, `"light"`, or `"dark"` | `"inherit"` |

In the add-on window, line width, corner rounding, and padding are measured in CSS pixels. Padding is measured from the glyph ink to the stroke edge. Each corner's rounding is limited by the length of the adjacent segments and the available space between the curve and the ink. Scale is displayed as a percentage and stored as a multiplier in the configuration. Base font sizes are 18 px in the list, 30 px in the editor and analysis alternatives, and 44 px in the preview and preferred analysis result. Direct numeric input accepts valid fractional values independently of the slider step. If a field is empty or contains an out-of-range number, it restores the last valid value on losing focus. Long readings and large contours can be scrolled within their area. Zero width hides the line. The pitch accent switch hides the line in the preview and word list. Word Lookup and the editor still show accents for diagnostics and tone editing.

Demonstration contours illustrate geometry. The From My Words («Из моих слов») option selects an example from the current custom dictionary. You can also enter your own query and obtain a contour from the lookup results.

Additional type rules:

- `bool` is not accepted as a number: `true` in the width or padding field is an error.
- `NaN` and `inf` are rejected: values must be finite.
- Strings are not substituted for numbers or vice versa: there is no silent type coercion.

`display.*` values apply to the existing configuration window and its preview. They do not describe card appearance: a card renderer has not been implemented yet.

## Example file

```json
{
  "schema_version": 1,
  "pitch_accent": {"enabled": true},
  "dictionaries": {"data_dir": null, "check_for_updates": true},
  "display": {
    "high_tone_color": "#f06292",
    "low_tone_color": "#42a5f5",
    "outline_width": 2.5,
    "corner_radius": 6.0,
    "padding": 10.0,
    "font_scale": 1.0
  },
  "appearance": {"theme": "inherit"}
}
```

The smallest valid file is `{}`: all keys are absent, so defaults apply. A partial file such as `{"appearance": {"theme": "dark"}}` changes only the theme and preserves other settings.

## Application order

1. Built-in defaults.
2. Overrides from the file (or the `getConfig()` mapping), recursively by section.
3. Explicit CLI overrides: currently only `--data-dir`, which sets `dictionaries.data_dir`.

Rules:

- An absent key means the default value, not an error.
- An explicitly supplied invalid value is **never** replaced with a default: instead the operation fails with the parameter name.
- `--data-dir` is applied over the file and does not require editing it.
- Precedence also applies to validation: a valid `--data-dir` replaces an invalid `dictionaries.data_dir` from the file before validation, correcting it rather than failing on it.

## Path semantics

`dictionaries.data_dir` is validated using the current operating system (`pathlib.Path.is_absolute()`), so identical path text behaves differently:

- `C:/…` is absolute on Windows and **not** absolute on Linux. A Windows path in a Linux environment gives the error `путь должен быть абсолютным` (path must be absolute; `kind = "invalid_value"`).
- The value supplied in the file is preserved verbatim: `"C:/a//b/"` reaches the model and output without normalization.
- A value from `--data-dir` passes through `pathlib.Path` before validation (argparse declares `type=Path` for the flag), so the OS normalizes it: on Windows `C:/a//b/` becomes `C:\a\b`.
- The directory's existence is not checked and the core does not create it: the path may refer to a directory that does not yet exist.

## Unknown keys

An unknown key at any level is a `ConfigUnknownKeyError` validation error (`kind = "unknown_key"`), identifying the parameter. This applies to both the root (`{"unknown_option": 1}`) and every nested section (`{"display": {"unknown_option": 1}}`).

The allowed keys are defined once by the defaults in `core/config.py` (`DEFAULT_MAPPING`). There are no separate lists of allowed keys: validation compares the input structure with that same schema, so no second list needs to be maintained. The schema itself is protected against modification: the root and every section are read-only.

Changing the schema alone, however, is insufficient to extend typed configuration. A new field requires coordinated edits in four places: the default in `DEFAULT_MAPPING`, the field in the corresponding dataclass, validation in `Config.from_mapping()`, and serialization in `to_mapping()`. Until the model knows about the key, it does not belong in configuration: its name is accepted by key validation, but the value never reaches the model and is lost on serialization.

A typo in a key name must not silently become a default setting: otherwise users see behavior different from what they specified without knowing why. This policy does not cause data loss: reading (`load_config_file`) writes nothing, and writing (`save_config_file`) accepts only a validated model, so rejected input stays intact in the original file.

## Duplicate keys

A repeated key name at any level is a `ConfigFileError` (`kind = "invalid_json"`) with that key's name in the message. The file remains unchanged.

The strict policy is intentional: standard JSON parsing keeps the last value, so `{"display": {"padding": "ошибка", "padding": 2}}` would pass validation as correct configuration and the explicitly supplied invalid value would disappear without a trace. This contradicts the rule that an explicitly supplied invalid value must not be silently replaced. The loader rejects the entire ambiguous file instead of choosing one of the values.

Duplicate keys are not declared syntactically forbidden by the JSON standard: implementations behave differently, and this policy describes this application specifically.

## Schema version

`schema_version` is an integer; currently the only supported value is `1`. Another version is a `ConfigSchemaVersionError` (`kind = "schema_version_unsupported"`), a refusal without rewriting data: a file from a newer version is not rewritten using an older model because this could destroy unfamiliar but meaningful settings.

The configuration schema version is independent of the application version: the former describes the settings file format, the latter follows SemVer. Increasing the application version does not change `schema_version`, and vice versa.

The version is checked **first**, before merging and checking keys. Thus `{"schema_version": <неподдерживаемая>, "unknown_option": 1}` (unsupported version placeholder) reports an unsupported version rather than an unknown key: an unfamiliar schema is very likely to contain keys unknown to the current version, and complaining about them would be pointless.

Diagnostics need not include the full unsupported version value: an integer that CPython cannot convert to a string because of its own length limit is reported without the value. The error type does not change: it is still `ConfigSchemaVersionError`, not a conversion error.

There is no universal migration mechanism and none is needed: while there is only one version, there is nothing to migrate. When a second version appears, a decision about data migration will be needed.

## Diagnostics

Configuration errors are distinguished by type.

| Situation | Error type | `kind` |
| --- | --- | --- |
| File does not exist | `ConfigFileNotFoundError` | `file_not_found` |
| File exists but cannot be read | `ConfigFileError` | `file_unreadable` |
| Content is not valid JSON, contains a duplicate key or `NaN`/`Infinity`, cannot be decoded as UTF-8, exceeds the size limit, or is nested too deeply | `ConfigFileError` | `invalid_json` |
| `schema_version` is unsupported | `ConfigSchemaVersionError` | `schema_version_unsupported` |
| Unknown key | `ConfigUnknownKeyError` | `unknown_key` |
| Invalid value type, format, or range; JSON root is not an object | `ConfigValueError` | `invalid_value` |

A missing, inaccessible, and damaged file are three different situations. Both the user and calling code need to distinguish them: the first requires a path, the second access permissions, and the third checking JSON syntax or document contents.

Damaged JSON includes cases a standard decoder silently accepts or does not convert into `JSONDecodeError`: duplicate key names, nonstandard constants `NaN` and `Infinity` (standard `json.loads` accepts them), bytes that cannot be decoded as UTF-8, and excessive nesting (`RecursionError`). They all occur at the file parsing boundary and remain within the `ConfigError` hierarchy.

Each error carries a machine-readable `kind`, a separate `parameter` field, and a separate `message` field. The parameter is stored separately from the text:

- The exception text itself (`str(error)`) is assembled as `f"{parameter}: {message}"` and therefore contains the parameter name.
- In human-readable mode the CLI prints **not** `str(error)` but the `message` field, adding the parameter in parentheses: the parameter appears exactly once, in parentheses.
- In JSON mode, `message` does not contain the parameter; it has its own `parameter` field, so there is no need to parse the message text.

`parameter` contains the configuration parameter name (`display.high_tone_color`) for value errors, or the file path for file errors.

Error output format:

- Human-readable mode: one line in stderr, `ошибка конфигурации (<parameter>): <message>` (configuration error), without a stack trace.
- `--json` mode: one object in stdout, `{"error": {"kind": …, "parameter": …, "message": …}}`, without duplicate diagnostics, exit code `1`.

## Atomic saving

`save_config_file(path, config)` writes data so that a failed write does not damage an already saved file:

1. If `path` is a symbolic link, the write targets its destination: the file is replaced, not the link, so the configured path remains a link rather than becoming an ordinary file.
2. A temporary file is created in the same directory as the destination (`tempfile.mkstemp`).
3. On POSIX, the temporary file receives the existing file's permission mode: `mkstemp` creates it with `0600`, and without this adjustment the group would lose access to the configuration.
4. Data is flushed to disk (`flush` + `os.fsync`).
5. `Path.replace(path)` replaces the destination file.
6. On POSIX, the directory is synchronized: without this, a successful replacement could be lost in a power failure even after the save returned success.

Consequences:

- Failure before destination replacement leaves previous contents intact.
- A directory is not silently created: a missing parent directory results in `ConfigFileError("file_unreadable")` with a clear message, not an unexpectedly created directory structure.
- A loaded and validated model can be saved again without semantic loss: `save` → `load` returns an equivalent configuration and the file remains valid JSON.

Cleanup (closing the descriptor and deleting the temporary file) is always attempted, even on write failure, but success is not guaranteed:

- If closing the descriptor fails, deleting the temporary file is still attempted: one independent attempt is not skipped because another failed.
- Cleanup failure does not replace the primary save error: the original exception remains the cause of failure, with cleanup failure details attached as a note (`__notes__`), so they remain available and are not lost.
- Unconditional removal is not promised: if the OS prevents removal of the temporary file, the note reports it rather than hiding it, and the file stays on disk.

Writing accepts `Config` and revalidates its representation before saving. Thus a directly constructed invalid model is not written.

Saving writes a full model rather than merging with the current file: reading, modifying, and writing are performed by calling code, so two simultaneous edits by separate callers are not merged and the last write wins. No locking or stale-snapshot checks are introduced here: the core has no long-lived state, and the party performing edits determines their order.

## Anki Desktop dictionary window

Open Tools → Add-ons («Инструменты → Дополнения»), select the installed add-on, and click Config («Конфигурация»). If it is not connected yet, start with [installation](installation.md).

- Appearance («Оформление») shows changes to theme, colors, and geometry in a live example. Defaults («По умолчанию») changes the draft; Save («Сохранить») writes it using Anki. Closing a window with edits requires confirmation.
- Dictionaries («Словари») shows installed sources and the catalog. Installation, import via the system dialog, verification, update, recovery, removal, and source ordering are available here. Long operations show progress and allow cancellation where supported by the service.
- My Words («Мои слова») lets you search by spelling and reading. To set a tone, click the upper or lower point for the corresponding mora, or select it with Tab and press Space. Every mora of every variant is required. The following tone may remain unknown. New variants start with unset tones.
- Word Lookup («Проверка слов») accepts [CLI syntax](pitch-accent.md#input-and-reading-selection) and shows selected readings, contours, and sources. The selected pair's entry opens in the common editor. Saving and deleting words take effect independently of the appearance draft.

Anki uses the configured `dictionaries.data_dir` or `user_files/dictionaries/` within the add-on. The directory is shown in About («О дополнении»). Anki settings and dictionary data are stored separately. The CLI accepts the same absolute path through `--data-dir` or `dictionaries.data_dir`.

Manual installation is described in the [installation guide](installation.md#connecting-anki-desktop). Initial settings are generated from the canonical model; [Anki add-on configuration](https://addon-docs.ankiweb.net/addon-config.html).

## CLI examples

[Command reference and output formats](cli.md#configuration-output-formats).
