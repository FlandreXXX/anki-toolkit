# Core architecture

## Dependency and state boundaries

The shared Python package is the implementation; CLI and Anki are consumers, not alternative engines. [Architecture](../../docs/architecture.md) describes the public contract.

| Owner | Actual entry and responsibility |
| --- | --- |
| [core/config.py](../../src/anki_toolkit/core/config.py) | `Config.from_mapping`, `default_config`, `load_config_file`, `save_config_file`: one typed model, defaults, effective validation and file persistence. |
| [core/errors.py](../../src/anki_toolkit/core/errors.py) | `ConfigError` and specific subclasses; structured `kind`, message and parameter via `to_json`. |
| [core/paths.py](../../src/anki_toolkit/core/paths.py) | `package_dir()` and `resources_dir()`: installation-relative, not current-working-directory paths. |
| [core/text.py](../../src/anki_toolkit/core/text.py) | `strip_japanese_field`, `normalize_kana_width`, `term_key`, `reading_key`, `term_pattern`: shared Unicode keys and legacy exact-search patterns. |
| [audio/speech.py](../../src/anki_toolkit/audio/speech.py) | `analyze` reuses dictionary and pitch resolution for words. `prepare` resolves a running engine and installed style, verifies accent notation and keeps sentence phrasing. `synthesize` returns PCM16 WAV through the shared transport. [dsp.py](../../src/anki_toolkit/audio/dsp.py) processes and measures clips independently using FFmpeg and FFprobe. Named [profiles](../../src/anki_toolkit/core/speech.py) belong to AudioConfig. [CLI](../../src/anki_toolkit/cli/speech.py) owns file creation and presentation. |
| [audio/generation.py](../../src/anki_toolkit/audio/generation.py) | GenerationQueue owns asynchronous cache lookup, priority, cancellation and serialized misses. [cache.py](../../src/anki_toolkit/audio/cache.py) owns persistent source and processed audio, voice invalidation, pins and explicit eviction. Only a miss requiring synthesis may start a local engine. |
| [audio/service.py](../../src/anki_toolkit/audio/service.py) | Shared AivisSpeech lifecycle and state owner: `execute` and typed `status` validate operations, serialize process-record changes and journal updates in `control.sqlite`, coordinate dangerous model mutations with stopping the owned process, keep the validated persistent `pending-models.json` journal of unfinished model changes with unique `operation_id` per record, apply confirmations only to the recorded operation, expose `audio pending` diagnostics and proven-only `audio recover`, resolve the actual loopback peer with shared IPv4-mapped IPv6 canonicalization, reserve the port through `reserved-<port>.sqlite` during external mutations on actual `127.0.0.1`, enforce single readiness deadlines, and combine [runtime](../../src/anki_toolkit/audio/runtime.py) for managed installation ownership, integrity and rollback, [models](../../src/anki_toolkit/audio/models.py) for AivisHub metadata validation and engine-confirmed AIVMX state, and [transport](../../src/anki_toolkit/audio/transport.py) for bounded HTTP channels and Russian diagnostics. Only explicit audio operations may start the process or download assets. |
| [cli/main.py](../../src/anki_toolkit/cli/main.py) | `build_parser`, `main`, `_resolve_config`, `_run`: arguments, effective config, dispatch, human/JSON output and return codes. |
| [cli/dictionary.py](../../src/anki_toolkit/cli/dictionary.py), [cli/pitch.py](../../src/anki_toolkit/cli/pitch.py) | Command adapters and serialization; `dictionary.run`, `pitch.run`, `json_document`, shared error classification. |
| [dictionaries/service.py](../../src/anki_toolkit/dictionaries/service.py), [pitch_accent/resolution.py](../../src/anki_toolkit/modules/pitch_accent/resolution.py) | Shared dictionary lifecycle and linguistic request analysis respectively. See [03](03-DICTIONARIES.md) and [04](04-PITCH-ACCENT.md). |
| [anki/ui_model.py](../../src/anki_toolkit/anki/ui_model.py), [anki/config_dialog.py](../../src/anki_toolkit/anki/config_dialog.py) | UI projection and native host, not a second config or business layer. See [05](05-ANKI-INTEGRATION.md). |

The CLI calls shared configuration, dictionary and pitch owners. The Anki dialog validates the host configuration and creates a UI model which calls the same services. Core has no CLI, Qt or Anki dependency. The package must import without `aqt`; the Anki adapter is the host-specific boundary. The dictionary and linguistic modules do have a narrow existing cross-dependency: [user.py](../../src/anki_toolkit/dictionaries/user.py) uses shared parsing and tones to validate entries; [storage.py](../../src/anki_toolkit/dictionaries/storage.py) uses contour semantics. Do not describe this as an entirely independent pair of packages or introduce a second parser.

## Effective configuration

[Configuration](../../docs/configuration.md) is the public schema and error contract. Core models `PitchAccentConfig`, `DictionariesConfig`, `DisplayConfig`, `AppearanceConfig`, `AudioConfig`, `FrequencyConfig` and `Config`. Defaults are merged recursively with the explicit file or Anki mapping, then with permitted explicit CLI overrides before validation. CLI does not auto-discover a config file; without one it uses defaults. In particular `--data-dir` overrides an invalid file value before validation when the override itself is valid.

`Config.from_mapping` is the validation boundary, not dataclass construction or `to_mapping`. Unknown keys, unsupported schema version, invalid types, non-finite/out-of-range values and invalid paths are rejected. File loading rejects duplicate JSON keys and malformed input; file saving validates and atomically replaces the target, preserving the previous content if atomic replacement fails. Do not bypass these owners in a new adapter. In Anki, the host owns persistence through `getConfig`/`writeConfig`; the shared model still validates both directions.

The dictionary data path is null or an absolute path for the current OS, separate from package resources. CLI requires the effective path for storage access; catalog/archive validation do not require a configured store. Anki supplies its own default when the model path is null. Do not silently use CWD, create a second implicit configuration or confuse runtime storage with bundled resources.

## Text and machine boundaries

Width normalization is targeted, not unrestricted NFKC over all input. The term key normalizes kana width/NFC and fullwidth Latin letters; the reading key additionally folds supported katakana to hiragana. Original display forms remain meaningful. `term_pattern` handles older exact keys and escapes glob metacharacters. Changes affect dictionary index keys, reading resolution and user entry identity; inspect migration and historical-index evidence before modifying them.

The installed script is declared in [pyproject.toml](../../pyproject.toml); [__main__.py](../../src/anki_toolkit/__main__.py) delegates module invocation to the same entry. Keep machine JSON, exit codes and error kinds at their public boundary; in JSON mode stdout is one document, not progress or human logs. Config and dictionary errors are different typed contracts; do not flatten them into an arbitrary generic message. `pitch_accent.enabled` does not disable explicit analysis.

## Verification route

Use [test_config_model.py](../../tests/test_config_model.py), [test_config_io.py](../../tests/test_config_io.py), [test_cli.py](../../tests/test_cli.py), [test_version_and_paths.py](../../tests/test_version_and_paths.py) and the affected dictionary/pitch tests. The package import boundary, version consistency, paths outside the checkout, validation before writing and stable CLI diagnostics are separate guarantees. Use [07](07-VERIFICATION.md) for cross-layer and installed-package checks and [08](08-DEVELOPMENT-ENVIRONMENT.md) for Python requirements.

## Engineering commands

[Engineering operations](../../src/anki_toolkit/cli/engineering.py) own JSONL transport, import planning, doctor and explicit config edits. [Diagnostics](../../src/anki_toolkit/core/diagnostics.py) limits the size of each trace and serializes concurrent writes. The Anki bridge propagates the active context to background workers. Use the window ID and request number together to correlate responses. A trace with pending jobs or dropped events is incomplete. [Profiling](../../src/anki_toolkit/cli/profiling.py) owns the opt-in CLI lifetime. Do not write reports during dictionary transactions or infer host state from CLI defaults. See the [Russian command reference](../../docs/cli.md).
