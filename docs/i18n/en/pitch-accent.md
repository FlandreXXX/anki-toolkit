# Japanese pitch accent analysis

[Русский оригинал](../../pitch-accent.md) · [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/6bbfb2f0a4971ecae8a4529d664c33da66523ff7/docs/pitch-accent.md)

> Russian is the canonical documentation. This English translation was checked against the linked revision; later changes may not yet be reflected. See [language policy](https://github.com/FlandreXXX/anki-toolkit/blob/main/AGENTS.md#language-and-style).

```powershell
anki-toolkit pitch analyze 'おじょうさん{お嬢さん}' --data-dir $dictDir --json
python -m anki_toolkit pitch analyze '{工場}' -c ./config.json
```

`--data-dir` overrides `dictionaries.data_dir` before validation. An explicit analysis command is available even when `pitch_accent.enabled = false`. Installation, updates, and priorities are configured separately through [dictionary commands](dictionaries.md). Analysis runs locally. After readings have been determined, pitch accents are looked up for each exact pair.

## Input and reading selection

| Input | Readings |
| --- | --- |
| `{工場}` | One reading based on custom entries, JMdict, and pitch accent dictionaries |
| `こうば{工場}` | One explicit reading |
| `こうじょう,こうば{工場}` | Explicit list in the supplied order |
| `*{工場}` | All known readings of the exact spelling, including rare, historical, and custom readings |

The spelling may contain kana, kanji, ASCII Latin letters (`A–Z`, `a–z`) after width normalization, and the characters `々〆〇・`. Fullwidth Latin letters are accepted; other Latin letters such as `é` are not: `かふぇ{café}` returns `invalid_input`. Mixed spellings such as `{Tシャツ}` and `{PETボトル}` and abbreviations such as `{DQN}` are accepted. Lookup treats `Ｔシャツ` and `Tシャツ` as the same spelling while preserving the original form for display. Readings are still supplied in kana. Ordinary and ideographic spaces are allowed around components.

The analyzer validates the entire field. An empty field and ordinary text such as `工場` do not trigger lookup. Explicit API or CLI calls with these inputs return `invalid_input`. List separators and braces must be ASCII. Empty elements, duplicates after kana normalization, mixing `*` with a list, HTML, internal spaces, and nested braces produce an input error. An explicit reading is retained even if it is absent from JMdict.

Automatic mode selects one reading of the exact spelling. Custom readings take precedence over external ones. If multiple custom readings exist, selection follows the stable candidate order. For external readings, commonness markers and `nfXX` groups for the reading itself are compared first, followed by facts about the exact spelling and usage restrictions. A smaller `nfXX` number corresponds to a more frequent JMdict group. These markers provide an approximate measure of commonness. Ties use the configured source priority, then the stable order within the source. Different meanings and conflicting markers leave alternatives in the diagnostics. A single technically usable reading is selected immediately.

A pitch accent dictionary can supply a reading of the exact spelling even if it is not in JMdict. Selection among external readings by commonness takes place before contour validation. If the selected pair has no usable accent, the result reports this. An explicit list checks all supplied readings in input order. `*` includes all sources and removes duplicates by normalized reading key. For each exact pair, the custom contour takes precedence.

Analysis receives a complete string; the note's field name and other fields do not participate in reading selection. The E2E test environment assigns the field separately; card-filter integration does not exist yet. An accepted spelling is checked within its own dictionary entry. For an unknown expression, supply the full reading and, if there is no accent, add a [custom dictionary entry](user-entries.md#working-with-entries). An explicit pair works without JMdict. JMdict alone supplies readings and a separate report that an accent source is missing. External dictionaries are not required for custom entries.

## Morae

For display, halfwidth Japanese characters are converted to fullwidth with NFC. Hiragana versus katakana is preserved in the text, while lookup equivalence is determined by the dictionary. The spelling and reading are passed to the dictionary in their original forms after trimming leading and trailing spaces. Long vowels written with `ー` or vowel kana remain separate morae, without replacing one representation with the other.

Small kana combine into yōon and loanword combinations, including `ディ`, `ファ`, `ツァ`, `クヮ`, `スィ`, and `フョ`. The basis is the [tables and notes of Japan's Agency for Cultural Affairs](https://www.bunka.go.jp/kokugo_nihongo/sisaku/joho/joho/kijun/naikaku/gairai/honbun02.html). An isolated small kana or a combination outside the supported table forms a separate mora. `っ/ッ`, `ん/ン`, and `ー` are individual morae. Initial `ー` is rejected. `ゝゞヽヾ` count as one mora after a single kana of the same script. Iteration marks after a compound, small, or special mora are rejected. Non-composable diacritics, extensions for Ainu writing, and other characters outside the supported kana set are rejected.

## Contour and selection

For `N` morae, a numeric position `p` is valid in the range `0..N`. Position `0` gives a low first tone, followed by high tones including the following tone. Position `1` gives a high first tone, followed by low tones including the following tone. When `p > 1`, the first tone is low, the second through `p` inclusive are high, and the remaining tones and following tone are low. Thus for three morae, positions `0` and `3` give the same `LHH` within the word but different tones after it. For one mora, positions `0` and `1` give `L + H` and `H + L` respectively.

An explicit string of `H` and `L` can specify `N` word tones or `N+1` including the following tone. For three morae, `LHH` leaves the following tone and word boundary state unknown. `LHHH` explicitly specifies a high following tone without a drop, while `LHHL` specifies a low tone and a drop after the third mora. Internal transitions are preserved in either case. The `tags`, `nasal`, and `devoice` metadata are passed through unchanged. [Yomitan schema](https://github.com/yomidevs/yomitan/blob/master/ext/data/schemas/dictionary-term-meta-bank-v3-schema.json).

Custom variants come first. External variants follow the configured source priority, then source ID, entry order, and variant order. The first interpretable variant is selected. Rejection reasons and provenance remain in the result. If no match is usable, the result is `invalid_accent`.

Historical custom contours are interpreted according to their stored semantics: `current`, `legacy`, or unknown. When converting old segmentation, a merged mora receives the tone at its beginning, and the following tone is preserved. With unknown semantics, only an interpretation yielding the same result under both schemes is accepted; otherwise the variant is unusable until its provenance is established. [How to identify archive semantics](user-entries.md#working-with-entries).

## JSON, API and errors

A successfully parsed query with a single explicit pair uses JSON with `schema_version: 1`, including when analysis of the pair fails. If the request grammar itself is rejected by `parse_request`, `analyze_request` returns `RequestAnalysis` with schema 2 and `invalid_input`, even when the user attempted to supply a single pair. The separate `analyze` API always returns `Analysis`.

| Field | Contents |
| --- | --- |
| `input` | Input string including leading and trailing spaces. |
| `term`, `reading` | Original components after trimming leading and trailing spaces, or `null`. |
| `normalized_term`, `display_reading` | Forms after Unicode preparation, or `null`. |
| `morae` | Array of objects with `text`, `start`, `end`. Half-open ranges, zero-based Python code-point offsets into `display_reading`. For JS they must be converted separately to UTF-16. |
| `variants` | Ordered array. `match` contains original dictionary forms, `pitch.position`, available metadata, `source_id`, `revision`, `priority`, `record_order`, and `variant_order`. |
| `variants[].contour` | `tones` in mora order, `following_tone`, `downsteps`, and `word_final_drop`. Downsteps are one-based mora numbers after which an H→L transition occurs. If the boundary is unknown, `word_final_drop` is `null`. For an unusable variant the entire contour is `null` and `diagnostic` is present. |
| `selected`, `selection_reason` | Zero-based index of the selected variant and `first_valid` or `first_valid_after_rejections`. If none is selected, both are `null`. |
| `diagnostic` | On error, contains `code`, a Russian `message`, and the original `dictionary_kind` when available. On success it is `null`. |

| `status` | Exit code | Meaning |
| --- | --- | --- |
| `found` | 0 | One dictionary variant selected. |
| `not_found` | 3 | Spelling absent from installed dictionaries. |
| `reading_mismatch` | 3 | Spelling known, specified reading absent. |
| `dictionary_unavailable` | 4 or 5 | Storage unavailable, operation canceled, or dictionaries absent. Corruption and unsupported schemas give 5 according to the original `ErrorKind`. |
| `invalid_input` | 5 | Field or components rejected. |
| `invalid_accent` | 5 | Exact matches exist but no usable contour does. |

Before analysis, the usual CLI rules apply. A configuration error gives exit code 1 and a `{"error": …}` document with `--json`. A syntax error gives code 2 and argparse help in stderr.

Automatic mode, lists, all readings, and request parsing errors return `schema_version: 2` with `mode`, `term`, `reason`, `candidates`, and `analyses`. Each `analyses` item has the schema 1 structure, including provenance, contours, and its own diagnostics. `candidates` contains selected and rejected readings with lexical facts and sources. On cancellation the CLI preserves the mode's schema and returns code 4 and `cancelled` diagnostics. The `reason` field explains reading selection. For example, `user_priority` denotes custom-entry priority, `reading_frequency_group` identifies the decisive reading frequency group, and `source_order` denotes selection by order when other indicators are equal.

| Schema 2 status | Code | Meaning |
| --- | --- | --- |
| `found`, `partial` | 0 | Accents found for all or some selected readings |
| `no_accent`, `reading_not_found` | 3 | No accent found for any reading, or the dictionary has no known reading for the spelling. Individual statuses include `reading_mismatch` |
| `no_accent_dictionary`, `no_reading_dictionary` | 4 | Required source type absent |
| `invalid_input` | 5 | Input rejected |
| `dictionary_error` | 4 or 5 | Technical error with original `dictionary_kind` |

For all modes, use `anki_toolkit.modules.pitch_accent.analyze_request(value, dictionary)`. Existing `analyze(value, dictionary)` preserves the single-pair contract and accepts an implementation of `PitchLookup`. For the new modes, pass a configured `DictionaryService` with exact and lexical lookup.
