# Pitch accent

## Analysis pipeline

The public grammar, statuses and JSON are in [pitch-accent.md](../../docs/pitch-accent.md). Analysis is shared by CLI and the native UI, not implemented in JavaScript. Follow these actual owners:

1. [reading.py](../../src/anki_toolkit/modules/pitch_accent/reading.py): `parse_request`, `parse_input`, `segment_morae`. Parse the whole field, preserve original components and produce normalized display/key inputs through [core/text.py](../../src/anki_toolkit/core/text.py).
2. [resolution.py](../../src/anki_toolkit/modules/pitch_accent/resolution.py): `analyze_request`, `_readings`, `_candidates`, `_rank`, `_analyze_pairs`. Query exact-spelling reading evidence where needed, determine selected/limited/ambiguous candidates and reasons, then analyze selected pairs separately.
3. [analysis.py](../../src/anki_toolkit/modules/pitch_accent/analysis.py): `analyze`, `select_variant`. Resolve a single explicit pair, segment morae, request exact accent matches, interpret each variant and select the first usable one, preserving rejected variants and diagnostics.
4. [tones.py](../../src/anki_toolkit/modules/pitch_accent/tones.py): `interpret`, `interpret_stored`, `validate_stored`. Construct domain contour and downsteps, including known or unknown following tone and legacy semantics.
5. [cli/pitch.py](../../src/anki_toolkit/cli/pitch.py) serialises CLI results; [anki/ui_model.py](../../src/anki_toolkit/anki/ui_model.py) projects analysis into UI rows. [Frontend](06-FRONTEND.md) consumes mora strings and levels and draws them without choosing the Japanese reading.

## Request and text contracts

- `{工場}`: automatic single reading; `こうば{工場}`: one explicit pair; comma-separated explicit readings preserve order; `*{工場}`: all technically usable known readings.
- Syntax is whole-field, not substring search. A plain word/empty input is not a valid explicit analysis request. Outer ordinary and ideographic spaces may be trimmed; markup, internal spaces, invalid readings and duplicate normalized explicit readings are rejected. Spelling permits the supported kana/ideographs, ASCII Latin letters (A–Z, a–z) after width normalisation, and the specified Japanese signs. Fullwidth Latin letters are accepted through normalisation; other Latin letters such as é are rejected (`かふぇ{café}` yields `invalid_input`). Normalized keys preserve the original display forms separately.
- Segmentation is over the normalized display reading, not Unicode character count alone. Small-kana combinations, sokuon, moraic nasal, prolonged marks and iteration-mark constraints are owned by `segment_morae`. Its spans are half-open, zero-based Python code-point offsets. JavaScript must not treat them as UTF-16 indices without conversion. Do not independently segment in the editor or renderer.

## Reading evidence, ranking and ambiguity

[Dictionary service](03-DICTIONARIES.md) supplies `ReadingFacts` from exact-spelling JMdict, pitch dictionaries and personal entries; it preserves spelling/reading and sense restrictions. Resolution groups by normalized reading key and chooses a technically usable representative display reading. Automatic mode excludes search-only alternatives when an applicable ordinary entry is available. If active user readings exist, their first ordered candidate wins; otherwise the ranking compares reading commonness, reading frequency group, spelling commonness, spelling frequency group, usage restriction and stable source order. The chosen reason and rejected/limited/ambiguous candidates are evidence, not proof that a reading fits the user's intended meaning. The all-readings route retains usable alternatives rather than applying the automatic selection rule.

Exact-pair accent selection is a separate step: ordered source facts become interpreted variants, and `select_variant` selects the first valid contour. No fallback that invents a pronunciation or zero accent is implied by missing data. Preserve diagnostics if the best-ranked reading has no accent; do not silently select a different reading merely because it has an accent. Personal entries can cover a valid missing pair or override a pair without independent pronunciation evidence; distinguish technical coverage from linguistic truth.

## Tone contour contract

For N morae, integer position 0..N defines the Tokyo-style drop and the following tone: position zero starts low then high, position one starts high then low, other positions drop after the stated mora. H/L strings of N tones leave the following tone unknown; N+1 explicitly supplies it. Unknown continuation is not low, high, or a final drop. Downsteps are one-based positions after an H→L transition; internal rises and falls are preserved.

Current/legacy/unknown stored contour semantics are owned by `interpret_stored`. Legacy mixed-kana widths can be projected to current morae using the initial tone of a merged mora, preserving continuation. With unknown semantics only identical interpretations are accepted for display; archive integrity validation is deliberately distinct from a decision about an ambiguous display. The source-digest-bound identification operation is in [03](03-DICTIONARIES.md).

## Result boundaries

`Analysis` represents an explicit pair with status, parsed input, morae, matches, contours and optional selection; `RequestAnalysis` groups readings and their individual analyses for other request modes. Single-pair statuses distinguish `found`, `not_found`, `reading_mismatch`, `dictionary_unavailable`, `invalid_input` and `invalid_accent`. Request results distinguish missing readings/accent dictionaries, no accent, partial coverage and real dictionary errors. An error must not be hidden by another successful reading. Use the public JSON and exit-code mapping, not a recreated mapping in the frontend. The `pitch_accent.enabled` flag does not suppress explicit analysis.

There is no production card filter or card-template integration implementation yet. Configuration-window contours and native preview of an existing card are not evidence of such a feature.

## Diagnose and verify

For wrong reading, examine original input → normalized key → `ReadingFacts` (including restrictions, source and origin) → candidate decisions/reason → exact pair variants; fix the owner of the faulty evidence or ranking, not the presentation. [test_pitch_readings.py](../../tests/test_pitch_readings.py) covers source/user priority, restrictions, stable frequency fallback, raw equivalent readings and partial failures. [test_pitch_accent.py](../../tests/test_pitch_accent.py) covers segmentation, positions, unknown/legacy interpretation, variant order and CLI status. Use [test_jmdict.py](../../tests/test_jmdict.py) for lexical facts and [07](07-VERIFICATION.md) for independent reference and native/CLI E2E.
