# Configuration

[Русский оригинал](../../configuration.md) · [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/6220c0f6e19bbaaf465b0aee0035a2398a2ff906/docs/configuration.md)

> The Russian original is authoritative. This translation reflects the linked revision and may not include later changes. See [language policy](https://github.com/FlandreXXX/anki-toolkit/blob/main/AGENTS.md#language-and-style).

<a name="why-a-single-model"></a>

## A shared configuration model

The core defines one typed configuration model and validator in `core/config.py`. The CLI uses the shared model: parsing and validating settings a second time, in its own way, is not allowed, because otherwise the same file would produce different behavior in the command line and in the add-on.

The model is a single serializable format:

- For the CLI: a JSON file whose path is explicitly supplied with the `-c/--config` flag.
- For Anki: the dictionary returned by `getConfig()` and accepted by `writeConfig()`.

Both forms carry the same keys and the same values, so the same data from a file and from a dictionary produces the same model.

## Validation boundary

The guarantee of “valid values only” applies at the boundary, not at every step:

- `Config.from_mapping(...)` and `default_config()` are the only validation point: the result is either a valid model or a `ConfigError`.
- `save_config_file(...)` runs the model through `from_mapping` again before writing the file; the Anki adapter separately validates settings through the shared model before `writeConfig()`.
- `to_mapping()` only serializes: it does not validate values and is called on a model obtained from `from_mapping`.

Direct construction of dataclass classes (`Config(...)`, `DisplayConfig(...)`) and `dataclasses.replace()` do **not** perform validation: this is the internal way to assemble a model, not a documented input. An invalid model assembled bypassing `from_mapping` is rejected at the active save boundary — it never reaches the file.

## Settings

| Setting | Type | Rule | Default |
| --- | --- | --- | --- |
| `schema_version` | int | Only the current schema version (`1`) is supported | `1` |
| `pitch_accent.enabled` | bool | Strictly `true`/`false`; the explicit [`pitch analyze`](pitch-accent.md) command is available with either value | `true` |
| `dictionaries.data_dir` | null or str | `null` means not configured; a string is an absolute path with no NUL character and no empty string; the directory need not exist | `null` |
| `dictionaries.check_for_updates` | bool | Strictly `true`/`false` | `true` |
| `display.high_tone_color` | str | `#` followed by six hexadecimal digits (`#[0-9a-fA-F]{6}`), normalized to lowercase | `#d66796` |
| `display.low_tone_color` | str | Same rule | `#708bd4` |
| `display.outline_width` | number | Finite number, `0.0 ≤ x ≤ 8.0` | `2.5` |
| `display.corner_radius` | number | Finite number, `0.0 ≤ x ≤ 24.0` | `6.0` |
| `display.padding` | number | Finite number, `0.0 ≤ x ≤ 32.0` | `10.0` |
| `display.font_scale` | number | Finite number, `0.5 ≤ x ≤ 3.0` | `1.0` |
| `appearance.theme` | str | `"inherit"`, `"light"`, or `"dark"` | `"inherit"` |
| `frequency.rules` | list | Rules for frequency writing by note type; empty by default | `[]` |
| `frequency.overwrite` | bool | Strictly `true`/`false`; overwrite existing values and the previous frequency tag | `false` |

In the add-on window, line width, corner radius, and spacing are set in CSS pixels. Spacing is measured from the ink to the stroke edge. Each corner radius is constrained by the lengths of the adjacent segments and by the free space between the curve and the ink. Scale is displayed as a percentage, while the configuration stores a multiplier. Base font sizes are 18 px in the word list, 30 px in the editor and in analysis alternatives, 44 px in the preview and for the preferred analysis result. Exact input accepts valid fractions regardless of the slider step. If a field is empty or contains a number outside the range, it restores the last valid value when it loses focus. A long reading and a large contour can be scrolled within their area. Zero line width hides the line. The Pitch Accent toggle hides the line in the preview and word list. Word Analysis and the editor continue to show the accent for diagnostics and changing tones.

Sample contours illustrate the geometry. The “From My Words” option selects an example from the current personal dictionary. You can also enter a custom query and get a contour from the Word Analysis results.

### Frequency rules

A rule targets a note type of the active Anki collection, not a deck or card template. It stores `collection` — the profile and collection identifier, `model` — the note type ID, `name` and `schema` — a snapshot of the name and fields for staleness checks, `source` — the field with Japanese text, `targets` — destination fields, and `prefix` — a tag prefix without a number. At least one destination is required: fields without a tag, a tag without fields, and both variants are allowed. The source cannot be part of the destination fields; duplicate rules for the same note type and empty destinations are rejected. `prefix` contains no spaces or empty `::` segments; the resulting tag is formed as `prefix::78`.

The optional `context` field names an existing translation or example field for [manual review](frequency-analysis.md#manual-review). Select it in the note type settings or leave it unset. Old rules without this key continue to work. Older add-on versions that do not know `context` reject such a configuration file; before rolling back, remove the key from the rule or restore a compatible configuration copy. The field cannot be one of `targets`. If a context field is selected, its contents are part of the freshness snapshot (`Projection.source_digest`): changing the field after scanning makes the case stale. It does not affect the frequency calculation or JMdict definition selection; its contents are not shown in the review card.

A rule is saved only for an existing note type and its current fields. Renaming or deleting a note type or field does not switch the rule to another note type: it remains in the configuration as stale and requires correction or deletion. Rules of another collection are not changed from the current window. `frequency.overwrite` is off by default. If at least one destination contains a different value, the whole note is protected. When enabled, the flag can replace values of selected fields and immediate numeric tags of the selected prefix in the range 0–100. [Scanning and filling](frequency-analysis.md#batch-note-processing) use the saved rules.

Additional type rules:

- `bool` is not accepted as a number: `true` in the width or padding field is an error;
- `NaN` and `inf` are rejected: the value must be finite;
- A string is not replaced by a number and vice versa: there is no silent type coercion.

`display.*` values apply in the settings window and when [displaying ordinary fields on cards](pitch-accent.md#pitch-accent-on-anki-desktop-cards). Cards use the saved parameters and allow local CSS overrides.

## Example file

```json
{
  "schema_version": 1,
  "pitch_accent": {"enabled": true},
  "dictionaries": {"data_dir": null, "check_for_updates": true},
  "display": {
    "high_tone_color": "#d66796",
    "low_tone_color": "#708bd4",
    "outline_width": 2.5,
    "corner_radius": 6.0,
    "padding": 10.0,
    "font_scale": 1.0
  },
  "appearance": {"theme": "inherit"},
  "frequency": {"rules": [], "overwrite": false}
}
```

The minimal valid file is `{}`: all keys are absent, so the default values apply. A partial file such as `{"appearance": {"theme": "dark"}}` changes only the saved theme value and preserves the remaining settings.

<a name="application-order"></a>

## Configuration precedence

1. Built-in defaults.
2. Overrides from the file (or the `getConfig()` dictionary) — recursively by section.
3. Explicit CLI overrides — currently only `--data-dir`, which sets `dictionaries.data_dir`.

Rules:

- A missing key means the default value, not an error;
- An explicitly supplied invalid value is **never** replaced by the default value: instead, the operation fails with the parameter name;
- `--data-dir` is applied on top of the file and does not require editing the file;
- Precedence also applies to validation: a valid `--data-dir` replaces an invalid `dictionaries.data_dir` from the file before validation, so it fixes it rather than failing on it.

## Path semantics

`dictionaries.data_dir` is validated using the current operating system's facilities (`pathlib.Path.is_absolute()`), so the same path text behaves differently:

- `C:/…` is absolute on Windows and **not** absolute on Linux — a Windows path in a Linux environment gives the error `путь должен быть абсолютным` (the path must be absolute; `kind = "invalid_value"`);
- A value set in the file is preserved verbatim: `"C:/a//b/"` reaches the model and output without normalization;
- A value from `--data-dir` passes through `pathlib.Path` even before validation (argparse declares `type=Path` for the flag), so it is normalized using OS facilities: on Windows `C:/a//b/` becomes `C:\a\b`;
- Directory existence is not checked, and the core does not create it: a path may point to a directory that does not exist yet.

## Unknown keys

An unknown key at any level is a validation error `ConfigUnknownKeyError` (`kind = "unknown_key"`) that identifies the parameter. This applies both to the root (`{"unknown_option": 1}`) and to any nested section (`{"display": {"unknown_option": 1}}`).

The set of allowed keys is described once — by the default values in `core/config.py` (`DEFAULT_MAPPING`). There are no separate lists of allowed keys: validation compares the input structure with that same schema, so a second list that would have to be edited in parallel is not needed. The schema itself is protected from modification: both the root and every section are read-only.

Changing the schema alone, however, is not enough to properly extend the typed configuration. A new field requires coordinated edits in four places: the default value in `DEFAULT_MAPPING`, the field in the corresponding dataclass class, validation in `Config.from_mapping()`, and serialization in `to_mapping()`. Until the model knows about the key, it does not belong in the configuration: the value is accepted by key validation, but it does not reach the model and is lost during serialization.

A typo in a key name must not silently turn into a “default setting”: otherwise the user sees behavior different from what they configured and does not understand why. The policy does not lead to data loss: reading (`load_config_file`) writes nothing, and writing (`save_config_file`) accepts only an already validated model, so rejected input remains untouched in the original file.

## Duplicate keys

A duplicate key name at any level is a `ConfigFileError` (`kind = "invalid_json"`) error with the name of that key in the message. The file is not changed.

The policy is deliberately strict: standard JSON parsing keeps the last value, so `{"display": {"padding": "invalid", "padding": 2}}` would pass validation as a valid configuration, and the explicitly supplied invalid value would disappear without a trace. This contradicts the rule that “an explicitly supplied invalid value is not silently replaced”. The loader rejects the entire ambiguous file instead of choosing one of the variants.

A duplicate is not declared syntactically forbidden by the JSON standard: different implementations behave differently, and what is fixed here is the behavior of this particular application.

## Schema version

`schema_version` is an integer; currently the only supported value is `1`. Any other version is a `ConfigSchemaVersionError` (`kind = "schema_version_unsupported"`), a refusal without overwriting data: a file of a new version is not rewritten by an old model, because that could destroy unfamiliar but meaningful settings.

The configuration schema version is unrelated to the application version: the former describes the settings file format, the latter follows SemVer. Raising the application version does not change `schema_version`, and vice versa.

The version is checked **first**, before merging and before checking keys. Therefore the file `{"schema_version": <unsupported>, "unknown_option": 1}` reports an unsupported version rather than an unknown key: the contents of a foreign schema almost certainly carry keys that do not exist in the current version, and complaining about them would be pointless.

Diagnostics are not required to contain the full value of the unsupported version: an integer that CPython cannot convert to a string due to its own length limit is reported without it. The error type does not change — it is still `ConfigSchemaVersionError`, not a conversion error.

There is no general migration mechanism, and none is needed: while there is only one version, there is nothing to describe for migrations. Once a second version appears, a solution for how to convert the data will appear too.

<a name="diagnostics"></a>

## Diagnostics

Configuration errors are distinguished by type.

| Situation | Error type | `kind` |
| --- | --- | --- |
| File does not exist | `ConfigFileNotFoundError` | `file_not_found` |
| File exists but cannot be read | `ConfigFileError` | `file_unreadable` |
| Content is not valid JSON, contains a duplicate key, contains `NaN`/`Infinity`, cannot be decoded as UTF-8, exceeds the size limit, or is nested too deeply | `ConfigFileError` | `invalid_json` |
| `schema_version` is unsupported | `ConfigSchemaVersionError` | `schema_version_unsupported` |
| Unknown key | `ConfigUnknownKeyError` | `unknown_key` |
| Invalid value type, format, or range; JSON root is not an object | `ConfigValueError` | `invalid_value` |

A missing, unreadable, and corrupted file are three different situations, and both a person and calling code need to distinguish them: for the first it is enough to specify the path, for the second — access permissions, for the third — JSON syntax or the composition of the document.

Cases that a standard decoder silently accepts or does not turn into `JSONDecodeError` are treated as corrupted JSON: duplicate key names, the nonstandard constants `NaN` and `Infinity` (standard `json.loads` accepts them), bytes that cannot be decoded as UTF-8, and excessive nesting (`RecursionError`). All of them arise at the file parsing boundary and do not escape the `ConfigError` hierarchy.

Each error carries a machine-readable `kind`, a separate `parameter` field, and a separate `message` field. The parameter is stored separately from the text:

- the exception text itself (`str(error)`) is assembled as `f"{parameter}: {message}"` and therefore contains the parameter name;
- in human-readable mode, the CLI prints **not** `str(error)` but the `message` field, adding the parameter in parentheses: the parameter is visible exactly once, in parentheses;
- in JSON mode, `message` does not contain the parameter; it is moved to a separate `parameter` field, so there is no need to parse the message text.

`parameter` contains the configuration parameter name (`display.high_tone_color`) for value errors, and the file path for file errors.

Error output format:

- human-readable mode: one line to stderr, `ошибка конфигурации (<parameter>): <message>` (configuration error), without a stack trace;
- `--json` mode: an object in stdout, `{"error": {"kind": …, "parameter": …, "message": …}}`, diagnostics are not duplicated, exit code `1`.

<a name="atomic-saving"></a>

## Atomic saving

`save_config_file(path, config)` writes data so that a failed write does not corrupt an already saved file:

1. if `path` is a symbolic link, writing goes to its target: the file is replaced, not the link, so the configured path remains a link and does not turn into a regular file;
2. the temporary file is created in the same directory as the target (`tempfile.mkstemp`);
3. on POSIX, the temporary file is given the permission mode of the existing file: `mkstemp` creates it with `0600`, and without this adjustment group access to the configuration would be lost;
4. data is flushed to disk (`flush` + `os.fsync`);
5. `Path.replace(path)` is executed — replacement of the target file;
6. on POSIX, the directory is synchronized: without this, a successful replacement could be lost on a power failure even though the save has already returned success.

Consequences:

- on failure before replacing the target file, the previous content remains untouched;
- the directory is not silently created: a missing parent directory is a `ConfigFileError("file_unreadable")` error with a clear message, not an unexpectedly created directory structure;
- a loaded and validated model is saved again without losing meaning: `save` → `load` returns an equivalent configuration, and the file remains valid JSON.

Cleanup (closing the descriptor and deleting the temporary file) is always attempted, including on write failure, but it does not guarantee success:

- if closing the descriptor fails, deletion of the temporary file is still attempted — an independent attempt is not skipped because of a previous failure;
- a cleanup failure does not replace the primary save error: the original exception remains the cause of the failure, and information about the cleanup failure is added to it as a note (`__notes__`), so it remains available and is not lost;
- unconditional deletion of the file is not promised: if the OS does not allow deleting the temporary file, this is visible in the note rather than hidden, and such a file remains on disk.

Writing accepts a `Config` and revalidates its representation before saving. Therefore an invalid model created directly is not written.

Saving is a write of the full model, not a merge with the current file: reading, modifying, and writing are performed by the calling code, so two concurrent edits by different callers are not merged and the last write wins. Locking and stale-snapshot checks are not introduced here: the core has no persistent state, and the order of edits is determined by whoever performs them.

<a name="anki-desktop-dictionary-window"></a>

## Anki Desktop dictionary window

Click **Anki Toolkit** to the right of “Sync” on the Anki Desktop top bar. The same window opens through the add-ons list. Open “Tools → Add-ons”, select the installed add-on, and click “Config”. If it is not connected yet, start with [installation](installation.md).

The window follows Anki's light or dark theme, including when the theme changes in an open window. The draft is preserved in that case. The `appearance.theme` field is still accepted in files and the CLI. It does not affect the window, retains its value when appearance is reset in Anki, and does not change card colors.

The language of the window, warnings, and available contour descriptions comes from Anki. Russian, English, and Simplified Chinese are supported. After changing the language, restart Anki. For other languages, including Traditional Chinese, English is used. If a message has no translation, the add-on uses the English version, then the Russian original. Queries, readings, and custom entries remain in their original form.

- “Appearance” shows changes to colors and geometry on a live sample. “Defaults” changes the draft, and “Save” writes it through Anki. Closing the window with edits requires confirmation.
- “Dictionaries” shows the installed sources and the catalog. Here you can install, import through the system dialog, verify, update, repair, remove, and reorder sources. Long-running operations show progress and can be canceled where the service supports it.
- “My Words” lets you search by spelling and reading. To set a tone, click the upper or lower point of the corresponding mora, or select it with the Tab key and press Space. All morae of every variant are required. The tone after the word may remain unknown. New variants start with empty tones.
- “Word Analysis” in Raw query mode accepts [CLI syntax](pitch-accent.md#input-and-reading-selection); in Auto mode, enter only the spelling without braces. The section shows the selected readings, contours, and sources. The entry for the selected pair opens in the shared editor. Saving and deleting words take effect independently of the appearance draft.

Anki uses the configured `dictionaries.data_dir` directory or `user_files/dictionaries/` inside the add-on. The directory is shown in the “About” section. Anki settings and dictionary data are stored separately. The CLI accepts the same absolute path through `--data-dir` or `dictionaries.data_dir`.

The manual installation procedure is given in the [installation guide](installation.md#connecting-anki-desktop). Initial settings are generated from the canonical model; [Anki add-on configuration](https://addon-docs.ankiweb.net/addon-config.html).

## CLI examples

[Command reference and output formats](cli.md#configuration-output-formats).
