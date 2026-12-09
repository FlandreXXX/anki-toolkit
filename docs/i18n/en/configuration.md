# Configuration

[Русский оригинал](../../configuration.md) · [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/59c8a04bb0a372df0597e3f77ff7970b3369b68e/docs/configuration.md)

> The Russian original is authoritative. This translation reflects the linked revision and may not include later changes. See [language policy](https://github.com/FlandreXXX/anki-toolkit/blob/main/AGENTS.md#language-and-style).

<a name="why-a-single-model"></a>

## A shared configuration model

The core defines one typed configuration model and validator in `core/config.py`. The CLI uses the shared model rather than parsing and validating settings independently, which could make the same configuration behave differently in the CLI and the add-on.

Both interfaces use the same serializable format:

- For the CLI: a JSON file whose path is explicitly supplied with `-c/--config`.
- For Anki: the mapping returned by `getConfig()` and accepted by `writeConfig()`.

The keys and values are identical in both representations. The same input produces the same model whether it comes from a file or a mapping.

## Validation boundary

Validation guarantees apply at the model's input and persistence boundaries, not at every intermediate step:

- `Config.from_mapping(...)` and `default_config()` are the entry points for validated configuration: they return a valid model or raise `ConfigError`.
- `save_config_file(...)` revalidates the model with `from_mapping` before writing the file. The Anki adapter also validates its settings using the shared model before calling `writeConfig()`.
- `to_mapping()` only serializes: it does not validate values and expects a model obtained from `from_mapping`.

Constructing dataclasses directly (`Config(...)`, `DisplayConfig(...)`) and using `dataclasses.replace()` do **not** validate values: use them for internal model construction, not as validated configuration inputs. Saving rejects invalid models constructed without `from_mapping` before writing anything to the file.

## Settings

| Setting | Type | Rule | Default |
| --- | --- | --- | --- |
| `schema_version` | int | Only the current schema version (`1`) is supported | `1` |
| `pitch_accent.enabled` | bool | Strictly `true`/`false`; the explicit [`pitch analyze`](pitch-accent.md) command works with either value | `true` |
| `dictionaries.data_dir` | null or str | `null` means unset; strings must be nonempty absolute paths with no NUL character. The directory need not exist | `null` |
| `dictionaries.check_for_updates` | bool | Strictly `true`/`false` | `true` |
| `display.high_tone_color` | str | `#` followed by six hexadecimal digits (`#[0-9a-fA-F]{6}`), normalized to lowercase | `#f06292` |
| `display.low_tone_color` | str | Same rule | `#42a5f5` |
| `display.outline_width` | number | Finite number, `0.0 ≤ x ≤ 8.0` | `2.5` |
| `display.corner_radius` | number | Finite number, `0.0 ≤ x ≤ 24.0` | `6.0` |
| `display.padding` | number | Finite number, `0.0 ≤ x ≤ 32.0` | `10.0` |
| `display.font_scale` | number | Finite number, `0.5 ≤ x ≤ 3.0` | `1.0` |
| `appearance.theme` | str | `"inherit"`, `"light"`, or `"dark"` | `"inherit"` |

The add-on window measures line width, corner radius, and padding in CSS pixels. Padding is the distance from the glyph ink to the stroke edge. Each corner radius is constrained by the lengths of its neighboring segments and the clearance between the curve and the ink. The interface displays scale as a percentage, but the configuration stores it as a multiplier.

Base font sizes are 18 px in the word list, 30 px in the editor and alternate analysis results, and 44 px in the preview and preferred result. You can enter any valid fractional value directly, regardless of the slider increment. An empty field or an out-of-range number reverts to the last valid value when the field loses focus. Scroll within the reading or contour area to view content that does not fit.

Set the width to zero to hide the line. Turning off pitch accent hides the line in the preview and word list. The lookup tool and entry editor still display accents so you can diagnose results and edit tones.

Sample contours demonstrate the effect of geometry settings. You can preview an entry from your custom dictionary or enter a query and use a contour from the lookup results.

Additional type rules:

- `bool` is not accepted as a number: `true` in the width or padding field is an error.
- `NaN` and `inf` are rejected: values must be finite.
- The validator does not silently convert strings to numbers or numbers to strings.

`display.*` settings control the configuration window and its preview. They do not affect card appearance; card rendering is not yet available.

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

An empty object (`{}`) is a valid configuration file and uses all defaults. A partial file such as `{"appearance": {"theme": "dark"}}` changes only the theme and preserves other settings.

<a name="application-order"></a>

## Configuration precedence

1. Built-in defaults.
2. File or `getConfig()` overrides, merged recursively by section.
3. Explicit CLI overrides: currently only `--data-dir`, which sets `dictionaries.data_dir`.

Rules:

- Omitted keys use their defaults.
- An explicitly supplied invalid value **never** falls back to a default. The operation fails and identifies the parameter.
- `--data-dir` overrides the file without modifying it.
- Precedence also applies to validation: a valid `--data-dir` replaces an invalid `dictionaries.data_dir` from the file before validation, so validation uses the override instead of rejecting the file value.

## Path semantics

The validator uses `pathlib.Path.is_absolute()` on the host OS, so the same `dictionaries.data_dir` string may have different meanings on different platforms:

- `C:/…` is absolute on Windows and **not** absolute on Linux. A Windows path in a Linux environment gives the error `путь должен быть абсолютным` (path must be absolute; `kind = "invalid_value"`).
- File values are preserved verbatim: `"C:/a//b/"` reaches the model and output without normalization.
- argparse uses `type=Path` for `--data-dir`, so `pathlib.Path` normalizes the argument for the host OS before validation: on Windows `C:/a//b/` becomes `C:\a\b`.
- The core neither checks whether the directory exists nor creates it. A path may refer to a directory that does not yet exist.

## Unknown keys

The validator raises `ConfigUnknownKeyError` (`kind = "unknown_key"`) for an unknown key at any level and identifies the parameter. This applies to both the root (`{"unknown_option": 1}`) and every nested section (`{"display": {"unknown_option": 1}}`).

The defaults in `core/config.py` (`DEFAULT_MAPPING`) define the allowed keys. Validation compares input against that schema directly, so there is no separate list of keys to maintain. The root and each section of the schema are read-only.

Adding a key to the schema alone does not extend the typed configuration model. A new field requires coordinated edits in four places: the default in `DEFAULT_MAPPING`, the field in the corresponding dataclass, validation in `Config.from_mapping()`, and serialization in `to_mapping()`. Do not add a key to configuration until the typed model supports it: otherwise key validation accepts it, but serialization drops its value because it never reaches the model.

Rejecting misspelled keys prevents silent fallback to settings the user did not choose. It does not discard data: `load_config_file` never writes, and `save_config_file` accepts only validated configuration, leaving rejected input intact.

## Duplicate keys

The loader raises `ConfigFileError` (`kind = "invalid_json"`) for a duplicate key at any level and names the key in the message. The file remains unchanged.

This strict policy prevents the usual last-value-wins JSON parsing behavior from hiding invalid data: `{"display": {"padding": "invalid", "padding": 2}}` would otherwise validate successfully, silently discarding the explicitly supplied invalid value. This contradicts the rule that an explicitly supplied invalid value must not be silently replaced. The loader rejects the entire ambiguous file instead of choosing one of the values.

The JSON standard does not make duplicate keys a syntax error. Implementations handle them differently; this rule describes Anki Toolkit's behavior.

## Schema version

`schema_version` is an integer; currently the only supported value is `1`. Any other version raises `ConfigSchemaVersionError` (`kind = "schema_version_unsupported"`) without rewriting the file. An older model must not rewrite a newer schema and destroy settings it does not recognize.

The configuration schema version is independent of the application version: the former describes the settings file format, the latter follows SemVer. Increasing the application version does not change `schema_version`, and vice versa.

The loader checks the version **first**, before merging configuration or validating keys. Thus `{"schema_version": <unsupported_version>, "unknown_option": 1}` (replace the placeholder with an unsupported integer) reports an unsupported version rather than an unknown key: an unfamiliar schema is very likely to contain keys unknown to the current version, and complaining about them would be pointless.

Diagnostics may omit the unsupported version value if the integer exceeds CPython's limit for conversion to a string. The error type does not change: it is still `ConfigSchemaVersionError`, not a conversion error.

There is no general migration mechanism. Only one schema version is supported; introducing a second version will require a migration policy.

## Diagnostics

Configuration errors have distinct types and machine-readable categories.

| Situation | Error type | `kind` |
| --- | --- | --- |
| File does not exist | `ConfigFileNotFoundError` | `file_not_found` |
| File exists but cannot be read | `ConfigFileError` | `file_unreadable` |
| Content is not valid JSON, contains a duplicate key or `NaN`/`Infinity`, cannot be decoded as UTF-8, exceeds the size limit, or is nested too deeply | `ConfigFileError` | `invalid_json` |
| `schema_version` is unsupported | `ConfigSchemaVersionError` | `schema_version_unsupported` |
| Unknown key | `ConfigUnknownKeyError` | `unknown_key` |
| Invalid value type, format, or range; JSON root is not an object | `ConfigValueError` | `invalid_value` |

Distinguish missing, unreadable, and invalid files in both user-facing diagnostics and calling code. Check the path for a missing file, permissions for an unreadable file, and JSON syntax or contents for an invalid file.

Invalid JSON also covers inputs that a standard decoder silently accepts or fails to report as `JSONDecodeError`: duplicate key names, nonstandard constants `NaN` and `Infinity` (standard `json.loads` accepts them), bytes that cannot be decoded as UTF-8, and excessive nesting (`RecursionError`). These failures all occur while parsing the file and are reported through the `ConfigError` hierarchy.

Each error carries a machine-readable `kind`, a separate `parameter` field, and a separate `message` field. The parameter is distinct from the diagnostic text:

- The exception string (`str(error)`) uses `f"{parameter}: {message}"` and therefore contains the parameter name.
- In human-readable mode the CLI prints the `message` field rather than `str(error)`, adding the parameter once in parentheses.
- In JSON mode, read the separate `parameter` field rather than parsing `message`, which excludes the parameter.

`parameter` contains the configuration parameter name (`display.high_tone_color`) for value errors, or the file path for file errors.

Error output format:

- Human-readable mode: one line in stderr, `ошибка конфигурации (<parameter>): <message>` (configuration error), without a stack trace.
- `--json` mode: one object in stdout, `{"error": {"kind": …, "parameter": …, "message": …}}`, without duplicate diagnostics, exit code `1`.

<a name="atomic-saving"></a>

## Atomic writes

`save_config_file(path, config)` protects the previously saved file against write failures:

1. If `path` is a symbolic link, replace its target file rather than the link itself, preserving the link.
2. Create a temporary file in the destination directory (`tempfile.mkstemp`).
3. On POSIX, copy the existing file's permission mode to the temporary file: `mkstemp` creates it with `0600`, and without this adjustment the group would lose access to the configuration.
4. Flush data to disk (`flush` + `os.fsync`).
5. `Path.replace(path)` replaces the destination file.
6. On POSIX, synchronize the directory; otherwise a power failure could undo the replacement even after the save reported success.

Consequences:

- Failure before destination replacement leaves previous contents intact.
- The function does not create parent directories implicitly. A missing parent results in `ConfigFileError("file_unreadable")` with a clear message, not an unexpectedly created directory structure.
- Saving and reloading a validated model preserves its meaning: `save` → `load` returns an equivalent configuration and the file remains valid JSON.

The function always attempts to close the descriptor and remove the temporary file, even if writing fails. Cleanup itself may fail:

- A failure to close the descriptor does not prevent an attempt to delete the temporary file.
- A cleanup failure does not mask the original save error. Cleanup details are attached to the original exception as a note (`__notes__`).
- If the OS prevents removal, the temporary file remains on disk and the note reports the failure.

The save function accepts a `Config` and revalidates its serialized form before writing, rejecting even invalid models constructed directly.

Saving replaces the entire configuration rather than merging it with the file on disk. Callers handle the read–modify–write sequence, so concurrent edits by different callers do not merge: the last write wins. The stateless core does not lock the file or check for stale snapshots. Callers are responsible for coordinating edits.

<a name="anki-desktop-dictionary-window"></a>

## Anki Desktop configuration window

Open the installed add-on's configuration window from Anki's add-on manager. If necessary, follow the [installation guide](installation.md) first.

- Preview changes to theme, colors, and geometry in the appearance settings. Resetting to defaults changes the draft; saving persists it through Anki. Closing the window with unsaved changes requires confirmation.
- The dictionary manager lists installed sources and the catalog. Use it to install dictionaries, import files through the system file picker, verify, update, recover, remove, and reorder sources. Long-running operations report progress and can be canceled when the service supports cancellation.
- Search custom entries by spelling or reading. To set a tone in the editor, click the upper or lower point for the mora, or use Tab to focus it and Space to select it. Set every mora's tone for every variant. You can leave the following tone unknown. New variants start without assigned tones.
- In raw query mode, the lookup tool accepts [CLI query syntax](pitch-accent.md#input-and-reading-selection); in automatic mode, enter only the spelling without braces. The tool shows the selected readings, contours, and dictionary sources. Open an entry for the selected pair in the shared editor. Saving or deleting entries takes effect independently of unsaved appearance settings.

Anki uses the configured `dictionaries.data_dir` or `user_files/dictionaries/` within the add-on. The add-on's information panel displays the data directory. Anki settings and dictionary data are stored separately. The CLI accepts the same absolute path through `--data-dir` or `dictionaries.data_dir`.

See the manual installation instructions in the [installation guide](installation.md#connecting-anki-desktop). The add-on generates its initial settings from the shared model; [Anki add-on configuration](https://addon-docs.ankiweb.net/addon-config.html).

## CLI examples

[Command reference and output formats](cli.md#configuration-output-formats).
