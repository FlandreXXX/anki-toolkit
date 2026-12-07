# Pitch accent

The path from a query to a result: input grammar, reading resolution, morae, tone
contours, dictionary evidence, statuses and ambiguity — and the boundary to the
visual representation. The public contract, with the full JSON schema and every
status and exit code, is [`docs/pitch-accent.md`](../../docs/pitch-accent.md); the
end-to-end validation procedure is
[`docs/pitch-accent-testing.md`](../../docs/pitch-accent-testing.md). This document
is the map: which module owns which decision, why a change has to go through that
owner and which check can verify it.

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

1. **One pair and the full request are different parsers.** `parse_input` in
   `reading.py` accepts exactly one explicit pair, `{工場}` or `こうば{工場}`, and
   returns a `PitchInput`; every other form is rejected there — an empty field fails
   the pair pattern, and a comma list fails the reading validation, which admits kana
   only. `parse_request` owns the whole grammar and returns a `ReadingRequest` whose
   `mode` is one of `auto`, `single`, `multiple` or `all`:

   | Input | Mode | `inputs` |
   | --- | --- | --- |
   | `{工場}` | `auto` | empty: the dictionary supplies the reading |
   | `こうば{工場}` | `single` | one pair |
   | `こうば,こうじょう{工場}` | `multiple` | the listed pairs, kept in the written order |
   | `*{工場}` | `all` | empty: every known reading is analysed |

   `parse_request` is the entry point above both; `analyze_request()` dispatches on
   the mode, and `parse_input` is the single-pair path that `analyze()` itself uses.
   Keep both functions: the single-pair contract is a supported API, not a leftover.
   The braces and the list separator are ASCII. The spelling may contain kana,
   kanji, Latin letters (including full-width, folded by `core.text`), and `々〆〇・`.
   An empty field or plain text without braces is not a query at all; called
   explicitly it yields `invalid_input`. Empty elements, duplicates after kana
   normalisation, `*` mixed with a list, HTML, inner spaces, nested braces and a
   reading whose morae cannot be segmented are rejected while parsing.
2. **An explicit reading survives even when JMdict does not list it.** The
   dictionary is asked for the exact pair, and an unknown pair yields
   `reading_mismatch` rather than a silent re-selection.
3. **Reading candidates.** For `auto` and `all`, `resolution.py` asks the dictionary
   for `lookup_readings(term)`. `storage.lookup_readings()` returns lexical facts
   from JMdict, from the user records and from the accent index, sorted by the
   installed source order; inside one entry `lexical.facts()` follows the record
   order of the article. That input order is significant: it is what a tie falls
   back to.

   `_candidates()` groups the facts by normalised reading and then:

   - drops the readings that cannot be segmented into morae
     (`_technically_usable`, the same table as the display path);
   - drops a candidate whose facts are all search-only (`sk`) records when the same
     source, revision and entry also provide an ordinary reading;
   - restricts the set to the user readings when any candidate comes from the user
     source, and reports `user_priority`;
   - otherwise scores every remaining candidate with `_rank()` and takes `max()`.

   `_rank()` is a five-component tuple, and only these five components are compared:
   the commonness of the *reading*, the `nfXX` frequency group of the reading, the
   commonness of the *spelling*, the frequency group of the spelling, and the usage
   rank. The source and the position inside an article are **not** components of the
   tuple; they act only through the order in which the candidates arrive. The tables
   `_COMMON`, `_SECONDARY_COMMON`, `_LIMITED`, `_READING_LIMITED`,
   `_SPELLING_LIMITED` and the regex `_FREQUENCY_GROUP` are the owner of the label
   vocabulary; a new JMdict label is added there, not sprinkled through the
   comparison.

   **A complete tie is a positional fallback, and that is a real limitation.** When
   all five components are equal — for example a pair whose readings carry no
   `re_pri`, `ke_pri` or `nfXX` evidence at all — `_selection_reason()` returns
   `source_order`, `max()` keeps the first candidate of the supplied order, and the
   winner is the first candidate in that order, which `storage.lookup_readings()`
   sorted by installed source priority and, inside a source, by record order. It is
   therefore the first reading of the highest-priority source that supplies one, not a
   universal first `<r_ele>` of a JMdict article. The same tie can be broken between
   different dictionary kinds:
   `tests/test_pitch_readings.py`,
   `test_source_priority_breaks_tie_across_dictionary_types`, pins exactly that
   behaviour, and `lexical.facts()` is the owner of the order of readings inside one
   article.

   A reported wrong reading is therefore not automatically an algorithm defect.
   Separate the cases before choosing a response: the evidence is missing (no
   frequency or commonness label applies), the behaviour is this documented
   limitation, the installed priority or the input order decides the outcome, or the
   comparison itself is wrong. Only the last case is a defect of `resolution.py`, and
   a stronger tie-break is a decision to be justified against the public contract,
   not a default fix.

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
   exact pair — `storage.lookup()` orders them by installed priority, source
   identifier, record order and variant order, with the user variants of an exact
   pair first — interprets each one, records a rejection diagnostic for an
   uninterpretable position, and selects the first variant that produced a contour.
   `selection_reason` is `first_valid` when that is the first match and
   `first_valid_after_rejections` otherwise. If every match is unusable the status
   is `invalid_accent`. The selection never reconsiders the reading: it decides only
   which accent of the already chosen pair is displayed.

## Statuses and the document

The single-pair document is `schema_version: 1`. `cli/pitch.py:json_document()`
builds it from the `Analysis` record and the parsed input: `status`, `input`,
`term`, `reading`, `normalized_term`, `display_reading`, `morae`, `variants`,
`selected`, `selection_reason` and `diagnostic`. The multi-reading document is
`schema_version: 2`: `status`, `input`, `mode`, `term`, `reason`, `candidates`,
`analyses` and `diagnostic`, where each element of `analyses` is itself a schema-1
document. Which schema a field lands in matters: a caller that reads a schema-1 key
from a schema-2 answer sees nothing rather than an error.

The exit code is decided in `cli/pitch.py:run()` in two steps. A diagnostic carrying
a dictionary `kind` returns the code of that `ErrorKind` first. Otherwise the status
map applies: `found` and `partial` → `0`; `not_found`, `reading_mismatch`,
`no_accent` and `reading_not_found` → `3`; `dictionary_unavailable`,
`no_accent_dictionary` and `no_reading_dictionary` → `4`; `invalid_input` and
`invalid_accent` → `5`; `dictionary_error` → the highest code among the per-analysis
kinds, `4` when there is none. A cancellation becomes a `diagnostic` with
`ErrorKind.CANCELLED` and keeps the schema of the request, which is why
`tests/test_pitch_readings.py`, `test_cancelled_analysis_preserves_schema`, pins both
documents.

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

The resolution suite is worth reading before changing either side of it. In
`test_resolution` the expected readings and the expected `reason` are written out in
the parametrisation, independently of the implementation; the synthetic JMdict corpus
`READING_ARTICLES` in `tests/dictionary_fixtures.py` is an *input* of that suite,
shared by the other resolution tests. Changing the algorithm with unchanged inputs is
exactly the regression this suite must catch, so a semantics change is expected to
change the expectations — and may legitimately leave the corpus untouched. Add or
adjust a fixture only when the input contract itself needs to change, and separate
that from the expected result: editing both sides in one go is how a real regression
is hidden. A review of these tests is a change of evidence, not of the product.
