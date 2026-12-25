# Frequency dictionaries for Japanese

[Русский оригинал](../../frequency.md) · [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/b9ce18136e2a19bcc56002f29a593d19a9711edb/docs/frequency.md)

> The Russian original is authoritative. This translation reflects the linked revision and may not include later changes. See [language policy](https://github.com/FlandreXXX/anki-toolkit/blob/main/AGENTS.md#language-and-style).

In the Dictionaries section, the Install button downloads the source data from the publisher's official server and indexes it. For the BCCWJ1 SUW 1.0 and CEJC 2022.09 tables, a pinned revision is downloaded and the SHA-256 of the entire TSV is verified; for Tatoeba, the current official export is downloaded, whose origin is confirmed by the official address, and its structure is verified, while the SHA-256 of the received bytes is stored only as the snapshot revision. The shared Import file… button at the top of the section recognizes an already downloaded **extracted TSV**. Both operations use one source card, shared progress, and replacement confirmation. Do not change the encoding, line endings, or headers in a spreadsheet editor. Archives and derived databases are not part of the add-on distribution. To verify a file without installing it, the `dictionary verify --archive PATH --json` command is available.

Tatoeba has two different paths. The Install button downloads the official Japanese Tatoeba export and thereby confirms its origin. A local file requires explicit confirmation: in Anki, select the file via Import file… and confirm its origin in the dialog that opens. When replacing an installed corpus, a separate confirmation prompt appears. In the CLI, pass `--id tatoeba-jpn`. This is the user's declaration that the file is the Japanese sentence export from Tatoeba, not an authenticity check. Without such confirmation, a structurally compatible TSV is rejected and does not receive an ID, address, license, or attribution for Tatoeba.

The [`frequency`](frequency-analysis.md) command calculates a score from 0 to 100 separately from the raw observations of `dictionary frequency`.

## Getting the data

| Source and ID | Which file to choose | Coverage and terms |
| --- | --- | --- |
| [BCCWJ1](https://clrd.ninjal.ac.jp/bccwj/freq-list.html), `bccwj-suw` | From the [Short Unit Word list 1.0](https://doi.org/10.15084/00003218) extract `BCCWJ_frequencylist_suw_ver1_0.tsv` | Written materials from 1976–2005, including books, periodicals, blogs, and user answers. Terms of use and the warning about analysis errors are below. |
| [CEJC](https://www2.ninjal.ac.jp/conversation/cejc/cejc-wc.html), `cejc-suw` | From `CEJC短単位語彙表_語彙素のみ_語形別_ver202209.zip` extract `2_cejc_frequencylist_suw_token.tsv` | A separate lemma frequency table of the 2022.09 edition: 200 hours of CEJC recordings from April 2016 through 2020, Chunagon 2022.03, including units with frequencies down to one occurrence. Terms and the warning about errors are below. |
| [Tatoeba](https://tatoeba.org/en/downloads), `tatoeba-jpn` | Extract [jpn_sentences.tsv.bz2](https://downloads.tatoeba.org/exports/per_language/jpn/jpn_sentences.tsv.bz2) to `jpn_sentences.tsv` | Japanese sentences from Tatoeba contributors, CC BY 2.0 FR. When redistributing, comply with the attribution terms. It contains translations and learning examples; representativeness for spoken language, genre, and period are unknown. |

For NINJAL tables, the SHA-256 of the entire TSV is verified. Other editions, truncated copies, and long-unit exports are rejected. Tatoeba has changing content, so only the structure of the local snapshot is verified: an increasing positive ID, `jpn`, nonempty UTF-8 text. The full SHA-256 serves as the revision of the imported bytes but does not prove the origin or completeness of the snapshot. Keep the original file for reproducibility.

The `dictionary verify --archive` command only checks the structure or the checksum. For a sentence TSV without confirmation, it reports structural compatibility and returns neutral metadata: without the `tatoeba-jpn` ID, the official URL, the license, and Tatoeba attribution. The field `format: "tatoeba"` here denotes a compatible parsing format, not the origin of the file. A confirmed source is verified with the `dictionary verify --id tatoeba-jpn` command.

These sources have no automatic update check: `check-updates` returns `unsupported`, and the Download and install button manually loads the source data from the official address: a pinned revision for NINJAL and the current official export for Tatoeba. The network scenario does not make the corpus updatable; to reproduce Tatoeba analysis, keep the original file and its SHA-256. Reimporting the same bytes checks the saved original. To replace the snapshot, confirm the action or specify `--replace`. The ID of NINJAL tables is determined by the file. The `tatoeba-jpn` ID is assigned only after downloading from the official server or explicitly selecting Tatoeba; copies of one source under different IDs are not created. The usual verification, rebuilding from the saved TSV, and deletion are available.

Tatoeba confirmation is stored in the installation separately from the `tatoeba` format and is not derived from it during verification or rebuilding. Installations created by intermediate revisions of this branch before explicit confirmation was introduced are considered unconfirmed: `verify`, `rebuild`, `check-updates`, and frequency search do not use them as a confirmed source. To confirm such a snapshot, import the source file again with `--id tatoeba-jpn` (in Anki, via Import with a custom ID); for different bytes, additionally specify `--replace`. An unconfirmed legacy Tatoeba installation does not block index rebuilding for other dictionaries: during a general rebuild it is skipped and remains unavailable until it is reimported.

## Terms of use for BCCWJ1 SUW 1.0

The frequency table `BCCWJ_frequencylist_suw_ver1_0.tsv` is not an open license, and the string `Research and education` is not its name. According to the [publisher's manual](https://clrd.ninjal.ac.jp/bccwj/data-files/frequency-list/BCCWJ_frequencylist_manual_ver1_0b.pdf) and the [BCCWJ1](https://clrd.ninjal.ac.jp/bccwj/freq-list.html) page, the list can be used free of charge in research and education. Redistribution is prohibited; commercial use requires separate agreement with NINJAL. When citing results, indicate the source and version, for example `BCCWJ1 SUW 1.0` / `BCCWJ_frequencylist_suw_ver1_0`, and comply with the requirements of the publisher's manual. BCCWJ has about 2% analysis errors; the frequency table inherits these errors, so the frequencies cannot be considered error-free annotation.

In the code, `Source.license` for BCCWJ is `null`, as it is for CEJC: this is the absence of an open license, not permission; usage restrictions are not encoded in this field. The source table, its derived database, and bulk data derived from the corpus remain on the user's side and are not included in the repository, wheel, sdist, add-on package, CI artifacts, or release.

## Terms of use for CEJC 2022.09

The lemma frequency table `CEJC短単位語彙表・語数表 ver.2022.09` belongs to the CEJC corpus but does not replace its license and is not an open license. According to the [publisher's explanation for the 2022.09 table](https://www2.ninjal.ac.jp/conversation/cejc/data/0_CEJC短単位語彙表と語数表の解説_ver202209.pdf), the list is based on 200 hours of CEJC recordings collected from April 2016 through 2020 and on Chunagon 2022.03 data; the lemma table includes units with frequencies down to one occurrence. The publisher warns that analysis errors occur in CEJC and that the lexical and frequency tables also contain errors. Do not use the frequencies as error-free annotation.

The table can be used free of charge for research and education without submitting an application. Redistribution is prohibited; commercial use requires a separate consultation with NINJAL. When citing results, you must indicate the source and release version, for example `CEJC短単位語彙表・語数表 ver.2022.09`, and at least one work from the publisher's manual, for example Koiso et al., Design and Evaluation of the Corpus of Everyday Japanese Conversation, 2022. Editorial rights belong to NINJAL. The [general CEJC usage guidelines](https://www2.ninjal.ac.jp/conversation/cejc/guideline.html) specifically warn against publication in forms that are considered redistribution, including programs that contain CEJC data.

Therefore the CEJC source table, its derived database, and bulk data derived from the corpus remain on the user's side and are not included in the repository, wheel, sdist, add-on package, CI artifacts, or release. A limited query for individual words or expressions must not quietly turn into a bulk export. The exact scope of the prohibition on distributing individual derived search results is not unambiguously defined on the cited pages; the project does not draw a legal conclusion and does not expand data distribution or bulk access to it. In the code, `Source.license` for CEJC is `null`: this is the absence of an open license, not permission; usage restrictions are not encoded in this field.

## Queries

The PowerShell examples use a separate directory. After extracting, change to the directory with the tables.

```powershell
$dir = Join-Path $PWD 'dictionaries'
anki-toolkit dictionary install bccwj-suw --data-dir $dir --json
anki-toolkit dictionary install cejc-suw --data-dir $dir --json
anki-toolkit dictionary install tatoeba-jpn --data-dir $dir --json
anki-toolkit dictionary import BCCWJ_frequencylist_suw_ver1_0.tsv --data-dir $dir --json
anki-toolkit dictionary import 2_cejc_frequencylist_suw_token.tsv --data-dir $dir --json
anki-toolkit dictionary import jpn_sentences.tsv --id tatoeba-jpn --data-dir $dir --json
anki-toolkit dictionary frequency --term 降る --data-dir $dir --json
anki-toolkit dictionary frequency --term 雪が降る --unit expression --data-dir $dir --json
anki-toolkit dictionary verify --id tatoeba-jpn --data-dir $dir --json
```

`dictionary install` for BCCWJ1 SUW and CEJC SUW downloads the pinned official archive and verifies SHA-256 in the same way as the button in Anki; for Tatoeba the current official export is downloaded and its structure is verified. The `import` command remains for a previously downloaded file and does not require a network. Both operations can be combined: import replaces the installed copy only after confirmation.

The command returns all three results from one snapshot regardless of priority. Code 0 means the query was executed. For each `results` item, check `status`, `corpus.source`, `unit` inside `corpus`, `revision`, `sha256`, and the public metadata of `corpus`. Access errors and index mismatch are returned through the shared dictionary diagnostics.

### Corpus metadata in JSON

The fields `period`, `coverage`, and `minimum_observed_count` are part of `corpus` in each result of `anki-toolkit dictionary frequency --json`, including results with the statuses `unavailable`, `unsupported_unit`, and `not_listed`, and are serialized without renaming:

| Corpus | `period` | `coverage` | `minimum_observed_count` |
| --- | --- | --- | ---: |
| `bccwj-suw` | `1976–2005` | `published_lemmas_overlapping_samples` | `1` |
| `cejc-suw` | `2016–2020` | `published_lemmas_overlapping_speaker_and_conversation_groups` | `1` |
| `tatoeba-jpn` | `null` | `local_jpn_sentences_overlapping_substrings_min_2` | `null` |

- `period` — the time coverage of the source material; for Tatoeba it is unknown and equal to `null`.
- `coverage` — a machine identifier of the selection method and coverage limits: the intersection of published lemmas with BCCWJ samples, with CEJC speaker and conversation groups, and local Tatoeba Japanese sentences with overlapping substrings of two characters or more.
- `minimum_observed_count` — source metadata about the lower bound of the published list, not a threshold of the query itself. For Tatoeba the value is not applicable and is `null`. In all three fields, `null` means “unknown or not applicable”, not zero.

- `unavailable` means the absence of an installation, `unsupported_unit` an unsupported unit or a sequence that is too short, `not_listed` the absence of the lemma in the published list. None of these statuses gives a quantitative estimate.
- `match` returns `entries`. With `word`, an exact lemma is looked up by the shared spelling key. Each entry preserves the original spelling, the dictionary reading, the part of speech, the lemma subtype, and the word origin. Different entries, for example ハシ and キョウ for 橋, remain separate. Conjugation and automatic homonym selection are not performed.
- In `observations` the field `group` specifies the slice of the source table. BCCWJ has a grand total and 24 slices, including books PB, magazines PM, newspapers PN, blogs OY, fixed and variable samples, the core. CEJC has a total and 101 slices by communication, place, sex, age, and their combinations. The slices overlap. They cannot be added to the total or considered independent corpora.
- `count` — the number of occurrences, `tokens` — the sum of frequencies over the whole corresponding column of UniDic short units, including rows without a lemma. `pmw` is taken from the table and equals the number of occurrences per million such units with the publisher's rounding. `rank` is stored separately; there is no recalculation of rank into a counter. For the 11 empty CEJC slices with a zero base, the source count and rank are preserved, but PMW is not defined and is returned as `null`. An empty cell gives `null`, an explicit zero is preserved. Both lists go down to one occurrence in the whole corpus. The number of documents and the distribution across documents are unknown.
- In `expression` mode, the bigram index selects sentences by the beginning of the query. All occurrences of the whole normalized sequence of two characters or more, including overlapping ones, are counted within one sentence. Word boundaries are not checked, matches inside a longer word are possible. `sentences` and `matching_sentences` are measured in sentences, `count` in occurrences. If absent from the snapshot, 0 is returned. The token base, PMW, and rank remain unknown. Component frequencies are not used.

## Selection boundaries

BCCWJ1 SUW version 1.0 is deliberately pinned as a supported historical edition: with this implementation, the complete file, its columns, the PMW base, and the SHA-256 have been verified. [Version 1.1](https://clrd.ninjal.ac.jp/bccwj/bcc-chu.html) is also published on the official resource, but the current importer does not support it: it has not passed validation and is not accepted in place of the pinned file 1.0. Version 1.0 should not be called the latest; support for another edition may be a separate task.

[Current Chunagon lists](https://clrd.ninjal.ac.jp/bccwj/bcc-chu.html) are published in Excel among other formats. For reproducibility, the complete BCCWJ1 1.0 TSV with genre columns was chosen. Another breakdown of the same material cannot be counted a second time. LUW long units have a different base and do not guarantee coverage of arbitrary phrases. [CSJ 201803](https://clrd.ninjal.ac.jp/csj/chunagon.html) is available for education and research, but speeches occupy an important place in it; CEJC was chosen for everyday dialogue. [NWJC](https://masayu-a.github.io/NWJC/) offers a separate GSK2020-C for n-grams, and the full array requires an application. A free export of the full array through search has not been confirmed. There are no separate corpora of modern news, fictional dialogue, and Yomitan rank banks here. Tatoeba examples do not fill these gaps.

The general limits of a 64 MiB file and one million entries apply. A line is limited to 16 KiB, the sequence index to 8 million “bigram — sentence” pairs. Reading is line by line. For lemmas, one index document stores all groups, and their denominators are written once per corpus. A multi-million bigram index requires free space for the database and the rollback journal. On the verified snapshot, three corpora with originals occupied about 410 MiB. Opening the settings reads the metadata and the hash index, a full verification re-reads the original and compares entries and keys.
