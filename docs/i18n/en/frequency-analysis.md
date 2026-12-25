# Frequency of Japanese vocabulary

[Русский оригинал](../../frequency-analysis.md) · [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/500ca45d2fd938164f80d35d0a42288e63addd54/docs/frequency-analysis.md)

> The Russian original is authoritative. This translation reflects the linked revision and may not include later changes. See [language policy](https://github.com/FlandreXXX/anki-toolkit/blob/main/AGENTS.md#language-and-style).

[Corpus installation and terms of use](frequency.md) · [Commands](cli.md)

To install the frequency analysis dependencies from the current sources, `uv sync --locked --extra frequency` is enough. To install a built wheel, add the quoted suffix `[frequency]` to the file path. [SudachiPy 0.7.0](https://pypi.org/project/SudachiPy/0.7.0/) and [SudachiDict-core 20261015](https://pypi.org/project/SudachiDict-core/20261015/) are needed only for new analysis. Mode A with short units, dictionary form, and POS is selected. The binary module and the dictionary (about 73 MiB of downloads) are not included in the `.ankiaddon`: in the Anki window, open “Tools” → “Word frequency” → “Install Sudachi”. The add-on downloads the pinned wheels from PyPI into `user_files`, verifies SHA-256 and size, and does not use an external Python or `pip`; after installation, analysis works offline. A platform with a compatible wheel is required; on Windows, CPython x64 in Anki 26.11 was tested.

```python
from pathlib import Path
from anki_toolkit.dictionaries import DictionaryService
from anki_toolkit.modules.frequency import Analyzer, Request

with DictionaryService(Path("/data/dictionaries")).frequency_snapshot() as snapshot:
    analyzer = Analyzer(snapshot)
    for text in ("食べた", "雪が降る"):
        result = analyzer.analyze(Request(text))
        print(result.status, result.score, result.preliminary)
```

One instance serves a series within a transaction. To cancel, pass `Operation(cancelled=...)` from `anki_toolkit.dictionaries` as the second argument. Close the snapshot before updating dictionaries. After closing, a request is rejected. A new snapshot re-reads the revisions and builds its index only on the first request for a construction. Separate CLI runs do not share an index. Token numbers, positions, and sentence fingerprints are kept in memory. The per-snapshot limits are 300 thousand distinct tokens and 16 million positions with separators. Exceeding them gives an error without truncation.

<a name="manual-check-in-anki"></a>

## Manual check in Anki

In the “Tools” section, open “Word frequency” → “Manual check”, enter a single word or expression, and press “Check” or Enter. An ordinary query does not need a reading or a part of speech. The expandable refinements let you set the unit type, reading, full part of speech, and sublemma for a word; they do not apply to an expression. The “Part of speech” field accepts canonical UniDic labels as well as Russian, English, and Chinese names and their Japanese variants: for example, `形状詞`, `形容動詞`, `(な) прилагательное`, `な-прилагательное`, `(na) adjective`, and `na-adjective` denote the same part of speech; for `形容詞`, in particular `形容詞`, `(い) прилагательное`, `い-прилагательное`, and `i-adjective` work. If the analysis returns `ambiguous`, choose one of the shown candidates: the interface fills in its refinements and repeats the query. Changing the main text clears the refinements tied to the previous query.

The result card shows the resolved identity, reading, and type, the score, the scale, the text category, and a human-readable status. `complete` means a full corpus score, `personal` a personal score, `preliminary` a preliminary one, and the other statuses give no number. “Details” provides the source, revisions, and observations. The result is not written to a note, template, or tags; the check runs outside cards. Closing the window, changing the query, and replacing dictionaries cancel the outdated request, and errors are displayed as a separate state with the option to retry the check.

<a name="batch-note-processing"></a>

## Batch note processing

In Tools, add rules for note types of the active collection, install Sudachi, and save the settings. Scan reads the source field of each matching note once regardless of decks and the number of cards. The summary shows matches, protected destinations, skips, and cases for manual review. While the dialog is open, details are available through `batchPage` by plan ID and the `after` cursor (up to 100 notes). The details contract is typed: `BatchCounts`, `BatchSummary`, `BatchPage`, `BatchNoteResult`, `BatchRule`, `BatchAnalysisResult`, and `ProjectionData` are declared in Python and repeated in TypeScript. The snapshot of values corresponds to the moment of scanning.

Fill asks to confirm the number of changes, skips, and replacements. Fields receive a decimal number; tags receive `prefix::number`. Complete automatic scores and unambiguous personal values, including zero, qualify. Preliminary and ambiguous scores are not written. A candidate has the `unit` type and the `origin`. Choosing a variant in Manual check lasts until the text changes; an explicitly selected mode is preserved.

If sources or rules differ, scan again. Notes whose source field, destination, or numeric tags changed are skipped. If changing a field or tag could enable a missing card of a standard template, the note is protected even when overwriting. The check parses conditional blocks and template substitutions the same way Anki card generation does rather than relying on the `req` cache, and separately from content protection applies Anki’s emptiness criterion (`field_is_empty`: whitespace and empty `br`/`div` tags), so `&nbsp;` and `<p></p>` count as non-empty; it reads only the required fields through `field_at_index` and does not render cards; for templates with conditions on `Tags` and other special fields, protection is conservative. For Cloze, cloze numbers in immutable fields are taken into account, so a missing expected card also protects the note; fields rendered by `cloze:` and `type:cloze:` filters are protected from overwriting so existing cloze cards are not destroyed. The “Apply frequency values” action in Anki’s undo menu restores changed values in one Undo if Anki successfully merged the undo operations of the run. If merging fails, the writes remain recorded and several actions may be needed to roll back. Stopping between batches leaves already written notes available for undo. If an Anki transaction fails while writing the next batch, Anki clears the undo history: already written notes remain changed and cannot be undone with Undo; restore them from a backup or manually, and the result shows the number of written notes. If registering the outcome in the plan or merging undo fails after Anki has written the notes, those notes are also included in the result as written. For the next write, click Scan again.

<a name="manual-review"></a>

### Manual review

After scanning, click “Review manually” in Tools → Word frequency. The number next to the button counts only cases with an available action. Review is available both without automatically ready notes and after filling them. The filter and navigation in pages of eight notes use the saved plan. The “Open note” button opens the note’s card in the Anki Browser window; clicking the button on another conflict switches the same window to its card. Long fields in the list are truncated after 4096 characters; the full text is available in the Anki editor.

- When there are several variants, compare reading, part of speech, subtype, and meaning. Variants without a suitable JMdict meaning remain available. English meanings are shown without translation. The number on the right estimates the frequency of the variant, not the probability that it suits this note.
- For a preliminary result, choose the variant marked “Preliminary” to accept the stated number. If no score is available, enter an integer from 0 to 100. Zero is a value in its own right.
- In case of a conflict with filled fields or a tag, you can keep the existing data or allow replacement in the specific note. With global overwriting disabled, choosing a variant alone is not enough for replacement.
- “Skip” removes the case from the current queue after confirmation. “Reset choice” cancels the draft for this note. Before confirmation, you can switch pages, filters, and settings sections without writing. Drafts are scoped to the plan and configuration window.

“Save decisions” shows the number of notes to change and how many of them contain replacements. Keeping existing data, skips, and the remaining queue are listed separately. “Apply decisions” processes ready decisions from all pages and under any filter. If the next selection does not fit into the command, apply the ready part and continue. Unreviewed notes remain in the list. A decision does not apply to matching spellings, does not change dictionaries, and does not start bulk filling. Anki undo restores the writes of one run in one step if the undo operations were merged successfully; if merging fails, several steps may be needed. If an Anki transaction fails while writing the next batch, the undo history is cleared, so already written decisions remain applied and cannot be undone with Undo; the result shows the number of such notes. If registering the outcome or merging undo is interrupted, already written notes are also included in the result. After undo, scan again.

When the source text, context, destination, or relevant tags change, the note is skipped. After changing the collection, rules, schema, or dictionary generation, a new plan is required. Empty or invalid input, analysis errors, and the risk of card changes require correcting the data or template and scanning again.

Historical measurement tables for batch processing and manual review (`0.20.2` and `0.21.0`) are kept in the [Russian original](../../frequency-analysis.md); this translation does not reproduce them.

## What exactly is measured

Input of up to 512 characters is stripped of leading and trailing Japanese and ordinary spaces and reduced to the common Toolkit key. In `auto` mode, a single token or a verb/adjective with a chain of auxiliary 助動詞 is treated as a word. Other sequences are checked as expressions. Compound words that Sudachi splits into several units may require refinement or remain unanswered. Specifying `word` does not permit dropping arbitrary components.

A word's identity includes the lemma, reading, full part of speech, and sublemma. Sudachi provides the parse, the dictionary-form reading, the POS, and its subtypes; JMdict provides entries, meanings, and related spellings and readings subject to restrictions. If JMdict has no entry for the spelling, the reading and POS variants are taken from the Sudachi dictionary. The Sudachi part of speech preferred automatically does not discard other confirmed variants: a standalone word, a prefix, and a suffix are retained even if a frequency row exists for only one of them. The presence of a row, its rank, and its count do not prove which meaning, reading, or POS was meant. Several remaining identities give `ambiguous` with the full set of candidates, without `score` and with `automatic=false`. Explicit `--reading`, `--pos`, and `--sublemma` remove the ambiguity only when they actually distinguish the candidates; `--pos` can specify a major part of speech or a more precise subtype. If a corpus row contains only a broad POS compatible with several full Sudachi POS, its count is not carried over to each narrow variant: choosing the narrow POS gives `incomplete` without a numeric score, and without a refinement `ambiguous` remains. If the chosen identity is absent from the tables, `not_listed` is returned without a number, rather than zero or another candidate's score.

Related spellings count as representations of one lexeme only when the JMdict entry and meaning, the reading, the full POS, and the subtype match, taking spelling and reading restrictions into account. Frequency rows recorded under the lemma's reading are also taken into account. A shared entry, a similar spelling, or the same major POS does not prove this by itself. Frequency table rows are observations of the UniDic-SUW unit of counting, not proof of the user's intent. Equivalent rows with different spellings are merged into one candidate and summed once, only if the reading, full POS, subtype, entry, and the full set of applicable JMdict meanings match and the token bases are the same; each individual row is counted once, so there is no double counting. One shared meaning is not enough: a row for a spelling that applies to several meanings is not summed with a narrower variant and is not presented as its measurement. If the count of at least one row is unknown or the bases differ, aggregation is not performed: the variants remain separate candidates without a numeric total. Different readings, POS subtypes, and sublemma subtypes, as well as standalone homonyms that differ in the available identity fields, remain separate candidates and are not merged. Meanings within one aggregated row remain indistinguishable; variants with different readings or subtypes may require an explicit refinement.

For an expression, a contiguous sequence of tokens within a sentence is searched for. The token key includes the dictionary form, four POS levels, and the canonical reading of the dictionary form. The surface reading and the inflection form are not part of the key, so forms of the same lemma continue to match. Homonymous parses are distinguished, for example 入る with the canonical reading ハイル in 入った人 and 入る with the reading イル in 気に入った人. The search starts from the rarest token and checks the entire sequence. Each starting position is counted once. Punctuation and spaces break the match and are excluded from the denominator. Unknown tokens in an expression query are not allowed. 雪が降る covers 雪が降った, 雪が降っている, and 雪が降らない thanks to the form 降る and a permissible continuation. An explicit `--unit expression` for 食べた also requires た. Different spellings of components, insertions, and reorderings may be missed. A match of form and POS does not distinguish literal from figurative meaning.

In `reference=tatoeba-sudachi-a`, the number of such occurrences per million Sudachi A tokens is computed. A weight of 1 applies only to the local snapshot. The scale is the same, but tokenization differs from UniDic, and learning material and translations bias the scores. With a positive count only `preliminary` is available; with no matches, `insufficient`. There is no conversion of sentences to tokens by a coefficient. `occurrences` also shows the number of sentences with matches, the distinct texts by 64-bit fingerprints, and the counts with bases for even and odd sentence positions. The texts may depend on each other.

## The suw-1 profile

The `bccwj-cejc` reference fixes 70% written material (BCCWJ1 SUW 1.0, 1976–2005) and 30% natural speech (CEJC 2022.09, 2016–2020). The original speech share is preserved; the remaining genres are represented by the general written total without a claim of matching news, the internet, fictional dialogue, or contemporary prose in the desired proportions. These samples are separated by time and material. No nested slice is added to the total.

For each total with occurrence count c, base N, and weight α, the contribution is α·c/N·10⁶. Their sum F is measured in PMW. When F > 0, the contribution shares p determine the concentration d = Σ|p−α| / (2·(1−min α)). With a single sample or F = 0, the concentration is unknown and there is no penalty. For a = α/N, the effective number of observations is n = (Σac)²/Σ(a²c), and the smoothing is s = n/(n+20). With zero occurrences, n = s = 0. The adjusted frequency is G = F·10^(−0.25·s·d). This is an adaptation of [Gries' DP](https://doi.org/10.1075/ijcl.13.4.02gri) with a Toolkit-specific correction.

When G ≤ 0.01, the answer is 0; when G ≥ 1000, it is 100. Inside the interval, 20·log₁₀(G/0.01) is taken, rounded to the nearest integer with halves up and limited to 1–99. The maximum penalty before rounding is 5 points. The scale does not depend on the current deck, rank, or the dictionary maximum.

| Score | Prevalence |
| --- | --- |
| 95–100 | exceptional |
| 85–94 | very high |
| 70–84 | high |
| 55–69 | above average |
| 40–54 | average |
| 25–39 | below average |
| 10–24 | low |
| 1–9 | very low |
| 0 | practically absent |

Only `complete` gives `automatic=true` and `score`. Both totals are required, n ≥ 20, and at least two observations in each corpus. This is a conservative admission rule tied to half the maximum smoothing and excluding a single confirmation. With smaller numbers, only `preliminary` is available. `removal_floor` shows the minimum score when one occurrence is subtracted in one of the possible sources while the bases are kept. This is a sensitivity check. The distribution across documents is unknown, so there is no basis for a confidence interval of independent tokens.

Missing sources (`unavailable`), unconfirmed origin (`unconfirmed`), a missing row (`not_listed`), an unresolved parse (`unresolved`), and an incomplete measurement (`incomplete`) give no final number. `not_listed` is returned only after all mandatory sources have been checked successfully. If one source gives `not_listed` and the other `unavailable`, the result gets `incomplete`; if both sources are unavailable, `unavailable` is kept. An observation in only one corpus, with the second unavailable or not containing a row, also gives `incomplete` without an automatic score. Rank, an empty cell, and an unknown base do not replace a measurement. A zero `score` must be distinguished from `null`. With the current corpus sizes, the admission threshold excludes an automatic zero. Dictionary errors are reported separately through `DictionaryError`. To check the integrity of an installed source, use `dictionary verify` before a long analysis.

## Personal score

The user dictionary stores an optional integer value from 0 to 100 with or without a pitch accent. An entry may contain only an accent, only a frequency, or both properties; the absence of a frequency is a separate state, different from 0. For a word, an entry without a reading is allowed if no accent is set; an expression does not require a reading or a pitch variant. The identity of a personal score includes the unit type, the normalized spelling, and the applicable refinements: reading, full part of speech, and sublemma. Localized part-of-speech labels are normalized for the entry key: new duplicates of an alias and a canonical label are rejected, while in existing archives coinciding entries with the same score are treated as one, whereas different scores are preserved and yield `ambiguous` without a number. Therefore scores of different homonyms or different types are not mixed, and the absence of a refinement does not become a universal template and does not pick a winner among ambiguous candidates.

If the query resolves to a single applicable personal entry, the result gets `status: "personal"`, `reference: "user"`, `score`, and `automatic: false`; `evidence` is empty because a personal score has no corpus observations. Such an entry takes priority over the automatic score, including when the corpora are unavailable, the score is preliminary, or there is no score. If several entries are applicable, `ambiguous` is returned without a number, and the choice is left to the user. Without a personal entry, the previous algorithm applies. The value 0 is preserved when the accent changes and counts as a full score; deleting one property does not delete the other, and deleting the whole entry returns the automatic calculation. Old archives without a frequency are read with `frequency: null`.

## Reproducing the calibration

In a separate directory, install the [three source TSVs](frequency.md) and JMdict. Run from the project root in a development environment without Python optimization. JMdict is mandatory: the script checks its presence, date, and SHA-256, as well as the SHA-256 of the installed snapshots and the three passed TSVs. If it is missing or does not match, the calibration stops with diagnostics; the revision is not substituted.

```console
uv run --no-sync python -m tests.frequency_calibration DATA_DIR BCCWJ.tsv CEJC.tsv jpn_sentences.tsv
```

The reference snapshots are listed below. NINJAL's redistribution restrictions apply. For CEJC, see Koiso et al., *Design and Evaluation of the Corpus of Everyday Japanese Conversation*, 2022.

| Source | SHA-256 |
| --- | --- |
| BCCWJ1 SUW 1.0 | `abdc1e9b1a4618cd4662f4d1469e62cab082167afb526267da4c7919d8d69801` |
| CEJC短単位語彙表・語数表 ver.2022.09 | `523f71c2ee5065cf5852dab4a0d97fefe2379fd2c9f4271ca6ba922094429e3e` |
| Tatoeba, 249,026 sentences | `d5e0c21f581273e31b9f69e988e95942448b11e0bcfbdf144d61643ebb6031b6` |
| JMdict 2026-12-11 | `1511028fa0ebd8572ee539195c8844f056859e9455381ef8fd817360e343a660` |

An independent reading of the raw columns gives bases of 104,612,423 and 2,419,171. For each corpus, lemma rows with a nonempty spelling are taken, then the intersection by spelling, reading, POS, and subtype. The intersection is merged into lexical groups by the confirmed entry and the full set of applicable JMdict meanings, taking spelling and reading restrictions into account: variants of one group are not separated. Rows with an empty count cell (an unknown value, not zero) are excluded from the numerical calibration, and their number is printed. Groups are ordered by the SHA-256 of their canonical identifier and included in full until the total sample size reaches 4096 rows; a partial group does not enter the sample.

Within each stratum, groups are deterministically split between fitting and validation, balanced by the number of rows. Groups linked by a shared JMdict meaning through overlapping anchors are assigned to one part so that one meaning does not fall into both. A stratum is defined by a frequency range, a major POS, a homonymy flag by shared spelling, and the kind of variants (no variants, by spelling, by reading, by spelling and reading). The script prints the actual composition of both parts by these features. BCCWJ genre proportions and CEJC demographic or situational slices do not form independent strata; the corpus periods differ, the genre and period of Tatoeba are unknown, aggregated rows do not distinguish meanings within a lemma, and the distribution across documents is not measured. These limitations are also listed in the script's output. The sample is biased toward jointly attested vocabulary and does not estimate the completeness of coverage for missing lemmas.

The Tatoeba reference numbers for words are obtained by an independent direct pass over the source TSV in the script itself, without `Positions.lookup()`. The pass uses the same Sudachi and the same token projection as the production index, so it is independent of the index implementation but not of the tokenizer and the morphological projection. This is an external approximate comparison of frequency order, not an independent oracle and not proof of transferability between UniDic-SUW and Sudachi. Changing `PROFILE` is not justified by such a check. Rows that `Analyzer` merges into one aggregated identity are excluded from the row-by-row comparison and correlation, and their number is printed. Pairs where the token of the source Sudachi parse does not match the chosen identity in lemma, reading, or POS are also excluded from the correlation and counted separately.

For 20 constructions, a direct enumeration of windows with a separate TSV read checks only the search algorithm and the agreement of counts with the positional index; both methods use the same morphological analyzer. There is no independent comparable frequency of expressions in this data, so expressions keep only `preliminary`, and the correlation on individual words does not prove the calibration of multiword expressions. Numbers from a previous revision of this document, obtained by splitting on the hash of a single spelling, are not the result of the grouping described here and are not cited as confirmation that there is no leakage. A full opt-in run prints the current aggregates for the new sample; the `PROFILE` parameters were not changed.

### Time and memory

The measurements were taken for 0.19.0 on the full pinned TSVs and JMdict 2026-12-11. Windows x64, Ryzen 7 5800X3D, CPython 3.15.2, one process. Three passes; in each pass the first request creates the index and the following ones use it. The time is given without installation, interpreter startup, and Sudachi initialization.

| Series | First pass | Repeat 1 | Repeat 2 |
| --- | ---: | ---: | ---: |
| 20 constructions with the first index build | 19.063 s | 12.6 ms | 13.0 ms |
| 2048 distinct sentence beginnings of 2–4 tokens, index ready | 0.820 s | 0.838 s | 0.849 s |
| 4096 dictionary queries, 3986 distinct spellings | 9.271 s | 7.261 s | 7.302 s |

Of the 2048 sentence beginnings, 1530 got a preliminary result, 446 were not parsed, and 72 did not match. For 4096 dictionary queries, 2063 complete, 1402 preliminary, 304 without a row, 280 unresolved, and 47 ambiguous were obtained. On the validation part of 974 pairs, the correlation coefficient between the profile and the independent direct Tatoeba pass was 0.7229; after excluding 281 pairs with a mismatched token, 0.7258. The process working set peak according to Windows PeakWorkingSet64 is 501,829,632 bytes, including the reference reading of the tables and the saved sample results; this is not the isolated index size.

Importing and indexing the full tables in a separate measurement in `tests/benchmarks/test_dictionary_benchmarks.py` took: BCCWJ 8.78 s, verification 6.99 s, rebuild 13.31 s; CEJC 4.15 s, 3.54 s, and 4.65 s; Tatoeba 52.43 s, 24.28 s, and 144.80 s. The storage file size after installation is 189, 103, and 185 MB respectively. A series of 2048 queries with snapshot reuse is 8.05 s (0.18.3 on the same data — 8.02 s); the working set grew from about 59 to 264 MB after the first snapshot and returned to 69 MB after closing. The full commands and measurement artifacts are given in the [testing guide](../../pitch-accent-testing.md). Network installation of corpora and installation of Sudachi inside Anki are not part of these reproducible benchmarks: their one-off manual measurements depend on the channel and are given separately in the acceptance description.
