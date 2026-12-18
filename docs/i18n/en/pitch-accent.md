# Japanese pitch accent analysis

[Русский оригинал](../../pitch-accent.md) · [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/59c8a04bb0a372df0597e3f77ff7970b3369b68e/docs/pitch-accent.md)

> The Russian original is authoritative. This translation reflects the linked revision and may not include later changes. See [language policy](https://github.com/FlandreXXX/anki-toolkit/blob/main/AGENTS.md#language-and-style).

Before the first example, set `$dictDir` in your current PowerShell session to the absolute path of the directory containing installed dictionaries. See [dictionary setup](installation.md#first-cli-analysis). The second example uses an existing `config.json` with the data directory configured; see [configuration](configuration.md).

```powershell
anki-toolkit pitch analyze 'おじょうさん{お嬢さん}' --data-dir "$dictDir" --json
python -m anki_toolkit pitch analyze '{工場}' -c ./config.json
```

`--data-dir` overrides `dictionaries.data_dir` before validation. You can run an explicit analysis even when `pitch_accent.enabled = false`. Manage dictionary installation, updates, and priorities separately with the [dictionary commands](dictionaries.md). Analysis runs locally. Once the analyzer has selected the readings, it looks up pitch accents for each exact spelling–reading pair.

## Input and reading selection

| Input | Readings |
| --- | --- |
| `{工場}` | One reading selected using custom entries, JMdict, and pitch accent dictionaries |
| `こうば{工場}` | One explicit reading |
| `こうじょう,こうば{工場}` | All specified readings, in the order supplied |
| `*{工場}` | All known readings of the exact spelling, including rare, historical, and custom readings |

Spellings may contain kana, kanji, ASCII Latin letters (`A–Z`, `a–z`) after width normalization, and the characters `々〆〇・`. Fullwidth Latin letters are valid, but letters outside ASCII after width normalization, such as `é`, are not: `かふぇ{café}` returns `invalid_input`. You can use mixed spellings such as `{Tシャツ}` and `{PETボトル}`, as well as abbreviations such as `{DQN}`. Lookup treats `Ｔシャツ` and `Tシャツ` as the same spelling while preserving the original form for display. Specify readings in kana. Components may have leading or trailing ordinary or ideographic spaces.

The analyzer validates the entire field. Empty fields and plain text such as `工場` do not trigger lookup. When you pass either input explicitly to the API or CLI, it returns `invalid_input`. List separators and braces must be ASCII. Empty elements, duplicates after kana normalization, mixing `*` with a list, HTML, internal spaces, and nested braces are invalid. The analyzer retains an explicit reading even if JMdict does not contain it.

Automatic mode selects one reading of the exact spelling. Custom readings take precedence over external ones. If several custom readings qualify, the analyzer selects one using a stable candidate order. For external readings, the analyzer first compares the reading's own commonness markers and `nfXX` frequency groups, then considers evidence about the exact spelling and usage restrictions. A smaller `nfXX` number corresponds to a more frequent JMdict group. These markers estimate how common a reading is. If readings tie, the analyzer uses the configured source priority, then the stable order within the source. When meanings differ or markers conflict, the diagnostics retain the alternatives. If only one technically usable reading exists, the analyzer selects it immediately.

A pitch accent dictionary can supply a reading of the exact spelling even if it is not in JMdict. The analyzer ranks external readings by commonness before validating their contours. If the selected pair has no usable accent, the result reports that condition. An explicit list checks all supplied readings in input order. The `*` mode includes all sources and deduplicates readings by their normalized keys. For each exact pair, the custom contour takes precedence.

The analyzer takes a complete query string. It does not use the note's field name or any other fields to select readings. The analyzer checks valid spellings against their own dictionary entries. For an unknown expression, supply the full reading and, if there is no accent, add a [custom dictionary entry](user-entries.md#working-with-entries). You can analyze an explicit pair without JMdict. With JMdict alone, the analyzer can identify readings but reports the absence of an accent source separately. Custom entries do not require external dictionaries.

## Pitch accent on Anki Desktop cards

This section summarizes [the Russian card guide](../../pitch-accent.md#тональный-акцент-на-карточке-anki-desktop) at [the reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/07e957c1c21bfc6c91ded48f94b61c59bf9b3345/docs/pitch-accent.md#тональный-акцент-на-карточке-anki-desktop). See the original for processing limits and dictionary error handling.

Enter a complete query such as `まゆげ{眉毛}` in an ordinary field. Toolkit renders each occurrence in place, including `{{text:Field}}` and repeats through `{{FrontSide}}`. It skips queries embedded in sentences and fields containing HTML.

Other add-ons can prepend or append HTML, such as the D/S/R block from FSRS Helper. Toolkit preserves these additions and checks each side independently. `{{FrontSide}}` uses the original question before those additions. Ordinary fields can appear next to a typed answer. Anki controls the input, comparison and answer separator.

Toolkit needs a unique match for the original fragment and a safe text position for each field. If another add-on duplicates the fragment, changes its contents or places it inside a comment, attribute or script, Toolkit leaves the unconfirmed side unchanged. The same applies to unknown filters and ambiguous replacements of the typed answer.

## Morae

For display, the analyzer converts halfwidth Japanese characters to fullwidth and applies NFC normalization. It preserves hiragana and katakana in the displayed text; the dictionary determines which forms are equivalent for lookup. After trimming leading and trailing spaces, the analyzer passes the original spelling and reading to the dictionary. Long-vowel marks (`ー`) and written vowel kana remain separate morae; neither notation is converted into the other.

The analyzer groups small kana into yōon and loanword combinations, including `ディ`, `ファ`, `ツァ`, `クヮ`, `スィ`, and `フョ`. These combinations follow the [tables and notes of Japan's Agency for Cultural Affairs](https://www.bunka.go.jp/kokugo_nihongo/sisaku/joho/joho/kijun/naikaku/gairai/honbun02.html). An isolated small kana or a combination outside the supported table forms a separate mora. `っ/ッ`, `ん/ン`, and `ー` are individual morae. The analyzer rejects an initial `ー`. `ゝゞヽヾ` count as one mora after a single kana of the same script. It rejects iteration marks after a compound, small, or special mora, as well as non-composable diacritics, extensions for Ainu writing, and other characters outside the supported kana set.

## Contour and selection

For `N` morae, a numeric position `p` is valid in the range `0..N`. Position `0` starts low and stays high from the second mora onward, including the tone after the word. Position `1` starts high and stays low thereafter, including the following tone. When `p > 1`, the first tone is low, the second through `p` inclusive are high, and the remaining tones and following tone are low. Thus for three morae, positions `0` and `3` give the same `LHH` within the word but different tones after it. For a one-mora word, positions `0` and `1` give `L + H` and `H + L` respectively.

An explicit string of `H` and `L` can specify `N` word tones or `N+1` including the following tone. For three morae, `LHH` leaves both the following tone and whether pitch drops at the word boundary unknown. `LHHH` explicitly specifies a high following tone without a drop, while `LHHL` specifies a low tone and a drop after the third mora. Internal transitions are preserved in either case. The analyzer preserves `tags`, `nasal`, and `devoice` metadata unchanged. [Yomitan schema](https://github.com/yomidevs/yomitan/blob/master/ext/data/schemas/dictionary-term-meta-bank-v3-schema.json).

Custom variants come first. The analyzer orders external variants by configured source priority, then source ID, entry order, and variant order. It selects the first variant it can interpret and retains the provenance and reasons for rejecting other variants in the result. If exact matches exist but none is usable, the result is `invalid_accent`.

The analyzer interprets historical custom contours according to their stored semantics: `current`, `legacy`, or unknown. When converting from legacy segmentation, assign each merged mora the tone at its beginning and preserve the following tone. If the semantics are unknown, the analyzer accepts a variant only when both interpretations produce the same contour. Otherwise it rejects the variant until its provenance is established. [How to identify archive semantics](user-entries.md#working-with-entries).

## JSON, API and errors

A valid query specifying a single explicit pair returns JSON with `schema_version: 1`, even when analysis of the pair fails. If `parse_request` rejects the query syntax, `analyze_request` returns `RequestAnalysis` with schema 2 and `invalid_input`, even for an attempted single-pair query. The separate `analyze` API always returns `Analysis`.

| Field | Contents |
| --- | --- |
| `input` | Original input string, including leading and trailing spaces. |
| `term`, `reading` | Original components after trimming leading and trailing spaces, or `null`. |
| `normalized_term`, `display_reading` | Unicode-normalized forms, or `null`. |
| `morae` | Array of objects with `text`, `start`, `end`. Half-open ranges with zero-based Python code-point offsets into `display_reading`. Convert these offsets to UTF-16 separately for JavaScript. |
| `variants` | Ordered array. `match` contains original dictionary forms, `pitch.position`, available metadata, `source_id`, `revision`, `priority`, `record_order`, and `variant_order`. |
| `variants[].contour` | `tones` in mora order, `following_tone`, `downsteps`, and `word_final_drop`. Downsteps are one-based mora numbers after which an H→L transition occurs. If the boundary is unknown, `word_final_drop` is `null`. An unusable variant has a `null` contour and a `diagnostic`. |
| `selected`, `selection_reason` | Zero-based index of the selected variant and the reason, `first_valid` or `first_valid_after_rejections`. If none is selected, both are `null`. |
| `diagnostic` | On error, contains `code`, a Russian `message`, and the original `dictionary_kind` when available. On success, this field is `null`. |

| `status` | Exit code | Meaning |
| --- | --- | --- |
| `found` | 0 | The analyzer selected a dictionary variant. |
| `not_found` | 3 | The spelling is absent from installed dictionaries. |
| `reading_mismatch` | 3 | The spelling exists, but not with the specified reading. |
| `dictionary_unavailable` | 4 or 5 | Storage is unavailable, the operation was canceled, or dictionaries are missing. Corruption and unsupported schemas return code 5 according to the original `ErrorKind`. |
| `invalid_input` | 5 | The query or one of its components is invalid. |
| `invalid_accent` | 5 | Exact matches exist, but none has a usable contour. |

The CLI validates configuration and arguments before analysis. A configuration error gives exit code 1 and a `{"error": …}` document with `--json`. A command-line syntax error returns code 2 and prints argparse help to stderr.

Automatic reading selection, explicit reading lists, all-reading queries, and query parsing errors return `schema_version: 2` with `mode`, `term`, `reason`, `candidates`, and `analyses`. Each item in `analyses` follows schema 1 and includes provenance, contours, and its own diagnostics. `candidates` contains selected and rejected readings with lexical facts and sources. On cancellation, the CLI preserves the schema for the requested mode, returns code 4, and reports `cancelled`. The `reason` field explains reading selection. For example, `user_priority` denotes custom-entry priority, `reading_frequency_group` identifies the reading frequency group that determined the choice, and `source_order` indicates that source order broke a tie.

| Schema 2 status | Code | Meaning |
| --- | --- | --- |
| `found`, `partial` | 0 | Accents found for all or some of the selected readings |
| `no_accent`, `reading_not_found` | 3 | No accent was found for any reading (`no_accent`); no reading is known for the spelling, or none of the known readings can be segmented into morae (`reading_not_found`, with `reason: "no_usable_reading"` in the latter case). Individual statuses include `reading_mismatch` |
| `no_accent_dictionary`, `no_reading_dictionary` | 4 | A required type of dictionary source is missing |
| `invalid_input` | 5 | Invalid query |
| `dictionary_error` | 4 or 5 | Technical error with original `dictionary_kind` |

For all modes, use `anki_toolkit.modules.pitch_accent.analyze_request(value, dictionary)`. The `analyze(value, dictionary)` API handles single explicit pairs and accepts a `PitchLookup` implementation. For automatic reading selection, explicit reading lists, or all-reading queries, pass a configured `DictionaryService` that supports both exact and lexical lookup.
