# Pitch accent

The path from a query to a result: input grammar, reading resolution, morae, tone
contours, dictionary evidence, statuses and ambiguity — and the boundary to the
visual representation. The public contract, with the full JSON schema and every
status and exit code, is [`docs/pitch-accent.md`](../../docs/pitch-accent.md); the
end-to-end validation procedure is
[`docs/pitch-accent-testing.md`](../../docs/pitch-accent-testing.md). This document
is the map: which module owns which decision, why a change has to go through that
owner and what proves it.

## The owner

`src/anki_toolkit/modules/pitch_accent/` — the package imports nothing from `aqt`,
Qt or rendering, and its `__init__.py` is the public surface
(`Analysis`, `Contour`, `Diagnostic`, `Mora`, `PitchInput`, `PitchLookup`,
`RequestAnalysis`, `Status`, `Tone`, `Variant`, `analyze`, `analyze_request`,
`interpret`, `parse_input`, `segment_morae`, `select_variant`).

| Module | Owns |
| --- | --- |
| `reading.py` | the input grammar (`parse_input`, `parse_request`), the `PitchInput`/`ReadingRequest`/`Mora` types, and mora segmentation (`segment_morae`) |
| `resolution.py` | reading candidates from the lexical evidence, their ranking, the selection reason, and the multi-reading `RequestAnalysis` |
| `tones.py` | the numeric position and the H/L string turned into a `Contour` (`interpret`), the legacy-width reading and validation of stored forms |
| `analysis.py` | the per-pair analysis, the variant list, rejection diagnostics and the first-usable-variant selection |

`analyze_request(value, dictionary)` in `resolution.py` is the entry point used by
the CLI and the Anki window; `analyze(value, dictionary)` in `analysis.py` keeps the
single-pair contract and is what the resolution path calls per pair. Both accept an
implementation of the `PitchLookup`/`ReadingDictionary` protocols, which is how the
tests avoid a real database and how a future caller could supply another source.

## From a query to a result

1. **Parsing.** `parse_input` in `reading.py` accepts `{工場}`,
   `こうば{工場}`, `こうば,こうじょう{工場}` and `*{工場}`. The braces and the list
   separator are ASCII. The spelling may contain kana, kanji, Latin letters
   (including full-width, folded by `core.text`), and `々〆〇・`. An empty field or
   plain text without braces is not a query at all; called explicitly it yields
   `invalid_input`. Empty elements, duplicates after kana normalisation, `*` mixed
   with a list, HTML, inner spaces and nested braces are rejected in the same place.
2. **Mode.** `parse_request` decides one of `single`, `multiple`, `all` (or the
   implicit automatic mode) and reports it in the schema-2 document. An explicit
   reading survives even when JMdict does not list it.
3. **Reading candidates.** `resolution.py` asks the dictionary for
   `lookup_readings(term)`, which returns lexical facts from JMdict, from the user
   records and from the accent index. User readings outrank external ones; for
   external readings the ranking compares frequency labels and the `nfXX` group of
   the reading itself first, then the same evidence for the spelling, then
   restricted-usage labels, then the configured source priority, then the stable
   in-source order. `_rank()` returns that key as a five-component tuple and
   `_candidates()` selects `max()` of it. The tables `_COMMON`,
   `_SECONDARY_COMMON`, `_LIMITED`, `_READING_LIMITED`, `_SPELLING_LIMITED` and the
   regex `_FREQUENCY_GROUP` are the owner of the label vocabulary; a new JMdict
   label is added there, not sprinkled through the comparison.

   **The terminal tie-break is positional and it is a real limitation.** When all
   five components tie — for example a pair whose readings carry no `re_pri`,
   `ke_pri` or `nfXX` evidence at all — `_selection_reason()` returns
   `source_order` and the winner is simply the first candidate the dictionary
   supplied, i.e. the first `<r_ele>` of the entry. No frequency signal exists in
   that case, so a "wrong reading" report for such a pair is about the missing
   evidence or about this fallback, not about a broken comparison. The fix belongs
   in `resolution.py` (a stronger tie-break), never in the dictionary, the CLI or
   the frontend; and `tests/test_pitch_readings.py` plus
   `tests/dictionary_fixtures.py` (`READING_ARTICLES`) encode the currently expected
   readings, so a deliberate semantics change must update both.

   The complete `reason` vocabulary of the schema-2 document is `only_reading`,
   `user_priority`, `reading_commonness`, `reading_frequency_group`,
   `spelling_commonness`, `spelling_frequency_group`, `usage_restriction`,
   `source_order`, `all`, `explicit` and `no_usable_reading`. `no_usable_reading`
   also turns the status into `reading_not_found`.
4. **Morae.** `segment_morae()` operates on the *display* reading after
   `strip_japanese_field()` and `normalize_kana_width()`, both in `core/text.py`. Small kana combine
   into yōon and loan-word clusters; `っ/ッ`, `ん/ン` and `ー` are single morae; a
   leading `ー` is rejected; `ゝゞヽヾ` count as one mora after a single kana of the
   same script; combining marks, Ainu extensions and unsupported kana are rejected.
   The table is the implementation, and it is covered by the parametrised cases in
   `tests/test_pitch_accent.py`.
5. **Contours.** `interpret(position, mora_count)` in `tones.py` turns a numeric
   position `0..N` or an H/L string of length `N` or `N+1` into tones, the following
   tone, the downsteps and `word_final_drop`. Position `0` and position `N` give the
   same tones inside the word and different tones after it — the distinction the
   whole feature rests on. A string shorter than the mora count is rejected, not
   padded. `interpret_stored()` and `validate_stored()` handle the stored forms,
   including the legacy division of mixed kana, and return the documented
   ambiguity marker instead of guessing.
6. **Variants and selection.** `analyze()` collects the accent variants for the
   exact pair, interprets each one, records the rejection diagnostic and selects the
   first interpretable variant: user variants first, then the installed priority
   order, then source identifier, record order and variant order. If all matches are
   unusable the status is `invalid_accent`.

## Statuses and the document

The single-pair document is `schema_version: 1` with `input`, `term`, `reading`,
`normalized_term`, `display_reading`, `morae`, `variants`, `selected`,
`selection_reason` and `diagnostic`. The multi-reading document is
`schema_version: 2` with `mode`, `term`, `reason`, `candidates` and `analyses`,
where each element of `analyses` is a schema-1 document. `cli/pitch.py`
(`json_document()`) builds both, and the status-to-exit-code map there is the
contract: `found`/`partial` → `0`, `not_found`/`reading_mismatch`/`no_accent`/
`reading_not_found` → `3`, `dictionary_unavailable`/`no_accent_dictionary`/
`no_reading_dictionary` → `4`, `invalid_input`/`invalid_accent` → `5`, with a
dictionary-level error taking the code of its `ErrorKind`.

`morae` carry `text`, `start` and `end` as half-open indices in Python code points
of `display_reading`. A JavaScript consumer must convert them to UTF-16 indices; a
change that emits UTF-16 offsets from Python silently offsets the contour on every
supplementary-plane character.

## Boundaries

- **Domain vs. presentation.** The module returns morae, tones and contour
  semantics; it never computes pixels, colours or layout. The single owner of
  geometry is `frontend/src/lib/pitch/contour.ts` (see [`06`](06-FRONTEND.md)). A
  geometry rule implemented in Python, or a selection rule implemented in
  TypeScript, breaks this split and duplicates a contract.
- **Domain vs. storage.** The module never opens SQLite; it consumes the
  `PitchLookup`/`ReadingDictionary` protocols that `DictionaryService` satisfies. A
  query added here must be added to the dictionary owner, not faked with a file read.
- **Domain vs. CLI.** `cli/pitch.py` renders and maps codes; the rules live in the
  package. The same rules therefore apply inside the Anki window through
  `anki/ui_model.py` (`analyze` action).
- **Normalisation.** Spelling and reading keys come from `core.text`. A local
  `.lower()`, a local katakana conversion or a local width fold is a defect.

## Known gaps

The feature boundary is stated in [`docs/architecture.md`](../../docs/architecture.md)
and in `README.md`: there is no card renderer, no Anki card filter and no generator
that writes an accent field into a note. Those are absent, not hidden behind a
flag; do not describe them as working. The accent data and the analysis path they
would need do exist, and `frontend/src/lib/pitch/contour.ts` already renders a
contour from morae and tones — the missing part is the Anki-side integration.

## Checks

`tests/test_pitch_accent.py` (input grammar, normalisation, mora segmentation,
`interpret`), `tests/test_pitch_readings.py` (resolution order, reasons,
cancellation, source priority across dictionary kinds),
`tests/benchmarks/test_pitch_benchmarks.py` (opt-in performance of parse, segment, interpret,
select, single, batch, deck), and the reference verifier
(`tests/e2e/verify_reference.py`) for an end-to-end claim. The geometry assertions
belong to the frontend check, not here.
