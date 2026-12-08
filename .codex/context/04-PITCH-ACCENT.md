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

1. **One pair and the full request are different parsers, and they disagree on purpose.** `parse_input` in `reading.py` accepts exactly one explicit pair and returns a `PitchInput`; `parse_request` owns the whole grammar and returns a `ReadingRequest` whose `mode` is one of `auto`, `single`, `multiple` or `all`. The same field therefore reaches a different outcome through each entry point:

   | Input | `parse_input()` | `parse_request()` |
   | --- | --- | --- |
   | `{工場}` | `ValueError`: the reading is empty, rejected by the separate `not pair[1]` check rather than by the pair pattern | `auto`, no pairs: the dictionary supplies the reading |
   | `こうば{工場}` | `PitchInput` | `single`, one pair |
   | `こうば,こうじょう{工場}` | `ValueError`: the reading admits kana only | `multiple`, the listed pairs in the written order |
   | `*{工場}` | `ValueError`: `*` is not kana | `all`, no pairs: every known reading is analysed |

   `_pair()` validates the spelling through `_term_char()` and the reading through the kana class; `parse_request()` additionally splits the explicit readings on the comma, rejects duplicates after kana normalisation and segments every explicit reading. `analyze_request()` is the entry point above both: it dispatches on the mode, `single` goes to `analyze()`, `multiple` goes to `_analyze_pairs()` with reason `explicit`, and `auto`/`all` go to `_readings()`. Keep both functions: the single-pair contract is a supported API, not a leftover.

   The two record types are not interchangeable either. `Analysis` (`analysis.py`) is the schema-1 document of one valid explicit pair; `RequestAnalysis` (`resolution.py`) is the schema-2 document that carries `auto`, `multiple` and `all`, and it also carries the **invalid** full request, where `mode`, `term`, `candidates` and `analyses` stay empty. A caller that reads a schema-1 field from a schema-2 answer sees nothing rather than an error, which is why the dispatch decides the document and not the parsing function alone.

   The braces and the list separator are ASCII. The spelling may contain kana, kanji, Latin letters (including full-width, folded by `core.text`), and `々〆〇・`. An empty field or plain text without braces is not a query at all; called explicitly it yields `invalid_input`. Empty elements, duplicates after kana normalisation, `*` mixed with a list, HTML, inner spaces, nested braces and a reading whose morae cannot be segmented are rejected while parsing.
2. **An explicit reading survives even when JMdict does not list it.** The
   dictionary is asked for the exact pair, and an unknown pair yields
   `reading_mismatch` rather than a silent re-selection.
3. **Reading candidates.** For `auto` and `all`, `resolution.py` asks the dictionary for `lookup_readings(term)`. `storage.lookup_readings()` returns lexical facts from JMdict, from the user records and from the accent index, sorted by the installed source order; inside one entry `lexical.facts()` follows the record order of the article. That input order is significant: it is what a tie falls back to.

   `_candidates()` groups the facts by normalised `reading_key` and then runs one common stage: each group gets a representative reading from `_representative_reading()`, a `usage` from `_usage()`, and a technical eligibility verdict from `_technically_usable()`, which excludes a reading whose morae cannot be segmented by `segment_morae()`. The representative is the first technically usable **user** reading of the group; failing that, the first usable fact, where `auto` prefers ordinary (not search-only) facts and `all` considers every fact; failing that, any usable fact, and finally the first raw reading of the group. It is not a global preference for the user source: it is a per-group choice of which raw form to analyse.

   The two modes then diverge, and the difference is not only the ranking:

   - **`all` finishes before any suppression, user priority or ranking.** Every candidate is kept: the usable ones are `selected`, the unusable ones `limited`, and the reason is `all`. When no candidate is usable every candidate becomes `limited` and the reason is `no_usable_reading`, which also turns the status into `reading_not_found`. Only the `selected` candidates are analysed; `all` does not analyse every known reading.
   - **`auto` filters, then chooses.** With no usable candidate, every candidate is `limited` and the reason is `no_usable_reading`. Otherwise a candidate drops out of `active` when all of its facts are search-only (`sk`) and the same source, revision and entry also provide an ordinary reading. When that leaves `active` empty, the usable candidates are restored — that fallback is reachable and must stay documented. If any active candidate carries a user fact, the first such candidate wins with reason `user_priority`, or `only_reading` when the whole `candidates` tuple holds one entry. Otherwise `_rank()` scores every active candidate and `max()` takes the best.

   The winner is `selected`; every candidate outside `active` and every unusable candidate is `limited`; the remaining unselected candidates are `ambiguous` when their usage is not `limited` and `limited` when it is.

   `_rank()` is a five-component tuple compared strictly in this order: the commonness of the *reading*, the **negative** frequency group of the reading, the commonness of the *spelling*, the negative frequency group of the spelling, and the usage rank. A smaller `nfXX` number is therefore preferred at equal earlier components, `_MISSING_FREQUENCY_GROUP` (49) ranks below every real group, and an unknown group or an unknown usage falls back to the values those two functions define. The source and the position inside an article are **not** components of the tuple; they act only through the order in which the candidates arrive. The tables `_COMMON`, `_SECONDARY_COMMON`, `_LIMITED`, `_READING_LIMITED`, `_SPELLING_LIMITED`, `_USAGE_RANK` and the regex `_FREQUENCY_GROUP` are the owner of the label vocabulary; a new JMdict label is added there, not sprinkled through the comparison.

   `_selection_reason()` reports `only_reading` for a single score, otherwise the label of the **first** component in which the winner differs from its strongest alternative, and `source_order` when the whole tuple is equal. Source order is not a sixth component of the rank, and the absence of frequency labels does not by itself imply that the entire tuple is equal.

   **A complete tie is a positional fallback, and that is a real limitation.** When all five components are equal — for example a pair whose readings carry no `re_pri`, `ke_pri` or `nfXX` evidence at all — `_selection_reason()` returns `source_order` and `max()` keeps the first candidate of the supplied order, which `storage.lookup_readings()` sorted by installed source priority and, inside a source, by record order. It is therefore the first of the equally ranked **active** candidates in arrival order — not unconditionally the first `<r_ele>` of a JMdict article and not unconditionally the first reading of the most privileged source. The same tie can be broken between different dictionary kinds: `tests/test_pitch_readings.py`, `test_source_priority_breaks_tie_across_dictionary_types`, pins exactly that behaviour, and `lexical.facts()` is the owner of the order of readings inside one article.

   A reported wrong reading is therefore not automatically an algorithm defect, and it is not automatically a defect of `_rank()` either — grouping, eligibility and the selection branch can each produce it. Separate the cases before choosing a response: the evidence is missing, the behaviour is this documented limitation, the installed priority or the input order decides the outcome, one of the eligibility filters removed the expected reading, or the comparison itself is wrong. Only the last case is a defect of `_rank()`, and a stronger tie-break is a decision to be justified against the public contract, not a default fix.

   Explicit readings never pass through this selection: `single` and `multiple` build the exact pairs from the request and analyse each one, so a request whose reading the dictionary does not list yields `reading_mismatch` and not a silent re-selection.

   The `_readings()` branches are distinct states and must not be merged in prose: no installed reading dictionary (`no_reading_dictionary`), the spelling absent from every source (`reading_not_found`), the spelling known but no technically usable reading (`reading_not_found` with reason `no_usable_reading`), and the analysed exact pairs.

   The complete `reason` vocabulary of the schema-2 document is `only_reading`, `user_priority`, `reading_commonness`, `reading_frequency_group`, `spelling_commonness`, `spelling_frequency_group`, `usage_restriction`, `source_order`, `all`, `explicit` and `no_usable_reading`. `no_usable_reading` also turns the status into `reading_not_found`. The statuses and the schemas are fixed by [`docs/pitch-accent.md`](../../docs/pitch-accent.md); do not add or rename one here.
4. **Morae.** `segment_morae()` operates on the *display* reading after
   `strip_japanese_field()` and `normalize_kana_width()`, both in `core/text.py`. Small kana combine
   into yōon and loan-word clusters; `っ/ッ`, `ん/ン` and `ー` are single morae; a
   leading `ー` is rejected; `ゝゞヽヾ` count as one mora after a single kana of the
   same script; combining marks, Ainu extensions and unsupported kana are rejected.
   The table is the implementation, and it is covered by the parametrised cases in
   `tests/test_pitch_accent.py`.
5. **Contours.** `interpret(position, mora_count)` in `tones.py` turns a numeric position `0..N` or an H/L string of length `N` or `N+1` into tones, the following tone, the downsteps and `word_final_drop`. A string shorter than the mora count is rejected, not padded.

   The numeric branch has three cases, and the shape of the identity between positions `0` and `N` depends on `N`:

   | Position | Tones | Following |
   | --- | --- | --- |
   | `0` | `L` followed by `N-1` × `H` | `H` |
   | `1` | `H` followed by `N-1` × `L` | `L` |
   | `2..N` | `L`, `position-1` × `H`, `N-position` × `L` | `L` |

   For `N > 1`, positions `0` and `N` give the same tones **inside** the word and different tones **after** it — the distinction the whole feature rests on. For `N = 1` that identity does not hold: `(0, 1)` gives `L` with following `H`, and `(1, 1)` gives `H` with following `L`, so both the inside and the following tone differ. For `N = 2`, positions `0` and `2` both give `LH` inside, but a following `H` against a following `L`. Do not state the `0`/`N` equivalence without its `N > 1` condition.

   `interpret_stored()` and `validate_stored()` handle the stored forms, including the legacy division of mixed kana, and keep the `current`, `legacy` and `unknown` semantics distinct: `unknown` returns the documented ambiguity marker rather than guessing.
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

The exit code is decided in `cli/pitch.py:run()` in two steps. A diagnostic carrying a dictionary `kind` returns the code of that `ErrorKind` first. Otherwise the status map applies: `found` and `partial` → `0`; `not_found`, `reading_mismatch`, `no_accent` and `reading_not_found` → `3`; `dictionary_unavailable`, `no_accent_dictionary` and `no_reading_dictionary` → `4`; `invalid_input` and `invalid_accent` → `5`; `dictionary_error` → the highest code among the per-analysis kinds, `4` when there is none.

A `KeyboardInterrupt` is caught in `run()` itself and turned into a `diagnostic` with `ErrorKind.CANCELLED`; `CANCELLED` maps to `4`, so the kind wins over the status map. The record type follows the request, not the interruption: a `single` request re-parses only to learn its mode and yields a schema-1 `Analysis` with status `dictionary_unavailable`, while `auto`, `multiple` and `all` — and a request whose re-parse fails — yield a schema-2 `RequestAnalysis` with status `dictionary_error` and empty `candidates` and `analyses`. The schema of the request therefore survives a cancellation, which is what `tests/test_pitch_readings.py`, `test_cancelled_analysis_preserves_schema`, pins for both documents.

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

The resolution suite is worth reading before changing either side of it, and the rule is about where an expectation comes from, not about which files move together. In `test_resolution` the expected readings and the expected `reason` are written out in the parametrisation, independently of the implementation; the synthetic JMdict corpus `READING_ARTICLES` in `tests/dictionary_fixtures.py` is an *input* of that suite, shared by the other resolution tests.

One rule governs both sides: **an expectation is derived from the established contract, never from the current output of the implementation.** A fixture may be changed when the input contract changes, when a regression scenario is added, when the coverage is extended, or when the data itself is wrong; the expectations may be changed when the contract they encode changes. Neither edit is mechanically required by the other, and no change of both at once is forbidden — but an edit of the expectations proves nothing by itself: it needs an independent justification against the contract and a check that the new expectation is the correct one. A behaviour change proved only by re-recording the current output hides a regression instead of catching it. A review of these tests is a change of evidence, not of the product.
