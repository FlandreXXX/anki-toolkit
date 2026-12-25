# Custom dictionary entries

[Русский оригинал](../../user-entries.md) · [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/500ca45d2fd938164f80d35d0a42288e63addd54/docs/user-entries.md)

> The Russian original is authoritative. This translation reflects the linked revision and may not include later changes. See [language policy](https://github.com/FlandreXXX/anki-toolkit/blob/main/AGENTS.md#language-and-style).

[Documentation](README.md) · [Dictionary sources](dictionaries.md)

Personal entries supplement external dictionaries and override the contours of an exact spelling–reading pair or set a personal frequency for a word or expression. For everyday use, create them in My Words in the Anki window or via the CLI. The `dictionary user export` and `dictionary user import` commands transfer the entire set of entries to a JSON object with the fields `version`, `semantics`, and `entries` (see the [CLI reference](cli.md#custom-entries)). The array of entries below describes the test bench fixture and is not the import format.

## Working with entries

One entry can contain an accent, a frequency, or both properties. For another reading, add a separate entry. Repeat `--position` for several variants. Spelling follows the shared [Pitch Accent grammar](pitch-accent.md#input-and-reading-selection), including Latin letters. For an automatic query, custom accent entries for that spelling keep their priority under the previous contract. An accent entry can be added for any valid kana reading, including an entire expression. A technically usable contour is sufficient to save an accent; confirmation of pronunciation by an external dictionary or audio is not required. Frequency is an optional integer 0–100, and the absence of a value differs from 0. A number specifies the downstep position, and an H/L string specifies mora tones. An additional character after all morae specifies the following tone. If it is absent, the following tone is unknown. A string that does not match the number of morae is rejected before saving. In the Anki editor, all tones of a new variant are initially unset. To save the entry, select H or L for every mora of each variant. As soon as all tones of a variant are set, the editor displays its contour. The following tone can be left unknown. When an entry is opened, the editor loads the saved tones.

Before the examples, set `$dictDir` to the absolute path to a separate practice storage. Do not use your working personal dictionary for the add-and-remove example. If external sources are needed, install them according to the [instructions](installation.md#first-cli-analysis). They are optional for personal entries.

```powershell
$dictDir = Join-Path ([IO.Path]::GetTempPath()) "anki-user-example-$([guid]::NewGuid())"
anki-toolkit dictionary user preview '電源を切る' 'でんげんをきる' --position LHHLLLL --data-dir "$dictDir" --json
anki-toolkit dictionary user add '電源を切る' 'でんげんをきる' --position LHHLLLL --position 3 --data-dir "$dictDir"
anki-toolkit dictionary user edit '電源を切る' 'でんげんをきる' --frequency 42 --data-dir "$dictDir"
anki-toolkit dictionary user add '雪が降る' --unit expression --frequency 50 --data-dir "$dictDir"
anki-toolkit dictionary user list --data-dir "$dictDir"
anki-toolkit dictionary user edit '電源を切る' 'でんげんをきる' --position LHHLLLLL --data-dir "$dictDir"
anki-toolkit dictionary user edit '電源を切る' 'でんげんをきる' --clear-accent --data-dir "$dictDir"
anki-toolkit dictionary user remove '電源を切る' 'でんげんをきる' --data-dir "$dictDir"
```

In a POSIX-compatible shell, use `dictDir=$(mktemp -d)` instead of the first line of the example. Continue only after successfully creating a separate empty directory with an absolute path; keep `--data-dir "$dictDir"` in the remaining commands of the example above. Do not substitute your working personal dictionary.

`edit` accepts `--term` and `--reading` to change the key. The source entry is specified by positional spelling and reading, and by `--unit`, `--pos`, and `--sublemma`; the new part of speech and sublemma are set with `--new-pos` and `--new-sublemma` and removed with `--clear-pos` and `--clear-sublemma`. `--clear-accent` removes the tones while preserving frequency, and `--clear-frequency` removes the score together with its refinements while preserving the accent. Both properties cannot be removed with one command: to do so, delete the entry entirely. After deletion, the entry no longer participates in reading selection and scoring, and the external accent or the previous exact-pair calculation comes first again. The CLI and Anki use the same database when the data directory matches.

New entries use the current mora segmentation. Old archives could store the same numbers and H/L strings with different segmentation of mixed kana. If the metadata of such an archive does not specify semantics, analysis shows only contours with the same result under both interpretations. When a contour is ambiguous, analysis and the editor report the ambiguity while preserving the original data.

If the provenance of the **entire** archive is known, obtain its SHA-256 from `dictionary verify --id user --json` (the `installation.archive.sha256` field) and specify `legacy` for the previous mixed-kana segmentation or `current` for the current one. Use the path to the actual historical storage, not the empty example directory above. The command verifies the archive against the specified semantics and its metadata and modifies only the metadata. Initial identification is allowed for an archive with undefined semantics and a matching SHA-256. A repeated call with the same SHA-256 and the same established semantics re-verifies the archive without modifying the metadata. An attempt to change `legacy` to `current` or vice versa, a SHA-256 mismatch, or the absence of a suitable custom archive (for example, an external source under ID `user`) does not permit identification; a conflict returns code 5, and a missing source returns the corresponding storage error.

On the next edit, previous variants open with converted tones. A merged mora receives the tone of its beginning, and the following tone is preserved, including its absence. For an archive with mixed or unknown provenance, leave the semantics undefined until the original entries are checked.

If at least one contour has an ambiguous interpretation, `editable_entries` rejects the entire entry snapshot with `conflict`. In this state, `dictionary user list`, adding, editing, and deleting individual entries, and loading the My Words list are unavailable. Exact-pair analysis remains a separate operation: unambiguous variants can be used, and ambiguous ones are rejected. `preview` neither reads nor modifies the archive. Do not assign semantics at random and do not delete the archive to restore access.

## Frequency

The personal score is stored in the same `user` source, not in a separate dictionary or database. Zero is a valid value; the absence of frequency (`null`) means that the user did not set it. An entry with only frequency does not require a reading, an accent, or a tonal variant. An expression has no reading or refinements, so an expression is specified by spelling and score.

The identity of a frequency entry takes into account the unit type, the normalized spelling, and, for a word, the applicable reading, full part of speech, and sublemma. A word without refinements is stored separately from homonyms with refinements, and the absence of a refinement does not extend to all words with the same spelling. If an ordinary query resolves to one applicable personal entry, it takes priority over the corpus score and is designated as `personal` (`reference: "user"`), without fictitious corpus observations. If there are several applicable entries or the query is ambiguous, no number is assigned: the result remains `ambiguous`. Without a personal entry, the previous automatic calculation is used; the absence of corpora by itself does not cancel an unambiguous personal entry.

The personal frequency of a word also applies to exact text that Sudachi parses into several morphemes if the spelling matches. An expression is matched against the stored spelling in full, including punctuation.

For a word with a frequency, `--pos` and `--sublemma` can also be specified; in the Anki editor they are available in the refinement section. Accent duplicates for a spelling–reading pair are not created: an entry with the same key is edited in full. Localized part-of-speech labels are normalized for the entry key: an alias and a canonical label are treated as the same pair when saving. In old archives, entries that coincide after normalization are read; equal scores do not create ambiguity, while different scores are preserved and yield `ambiguous` without a number. Export and import transfer such old entries without merging or losing data. Old archives without frequency are read as entries with `frequency: null`. As long as the archive contains only accent entries for a word without refinements, it is saved in the previous list format, and the `user` source manifest keeps the previous `pitch` and `readings` capabilities; such data is read and modified by previous versions while the shared storage contains no sources of new formats. After a frequency score, refinements, or expressions appear, the archive is saved as a `version: 2` object and the manifest gains the `frequency` capability; previous versions reject such an archive entirely without overwriting the data. Installing a frequency corpus (BCCWJ, CEJC, or Tatoeba) also moves the shared index to version 4 and adds a manifest of a new format, so afterwards previous versions cannot open the catalog. To roll back to a previous version, remove all frequency corpora and return My Words to ordinary accent words without refinements using the current version — the index returns to version 3; if the new data cannot be removed, restore a copy of the data directory made before it appeared.

In the following example, `$dictDir` must point to the historical storage being verified, and `legacy` is allowed only when the provenance of the entire archive is confirmed.

```powershell
$verification = anki-toolkit dictionary verify --id user --data-dir $dictDir --json | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) { throw 'Archive verification failed.' }
$archiveSha256 = $verification.installation.archive.sha256
anki-toolkit dictionary user identify-contours --sha256 $archiveSha256 --semantics legacy --data-dir $dictDir --json
```

For the Anki window, see [configuration](configuration.md#anki-desktop-dictionary-window); for all flags, see the [CLI reference](cli.md#custom-entries).

## Preparing a file for end-to-end testing

Use any local JSON file, such as `user-entries.json` in a directory of your choice outside the repository, and pass its absolute path explicitly. Personal corpora and their directory structure are not requirements of the format. A syntactically valid contour is sufficient for technical coverage; verifying pronunciation requires independent evidence.

## From query to entry

1. **Take the exact spelling from the deck field.** In the query `よみ{語}`, the spelling is `語`, and the reading is `よみ`. For the query `{語}`, find the appropriate reading by meaning in the note's context. If there are several readings, analyze each required reading separately. The existence of a contour for another reading says nothing by itself about which reading fits the note. For `invalid_input`, analyze the field syntax separately. A dictionary entry does not fix the query syntax.
2. **Look for evidence for the spelling + reading pair.** First check Kanjium and other primary sources cited in existing entries, such as Irodori, WaDoku, or UniDic. JMdict helps verify the reading and meaning. If the source uses a different spelling, verify that it is a variant of the same word with the same reading and meaning, and record which spelling the source uses.
3. **Convert the notation into the file format.** Split the reading into morae. For down-arrow notation, count the morae to the left of the arrow. For example, `い↓くら` → `い | く | ら` → `[1]`. In Irodori, a circle denotes the absence of a downstep and is recorded as `[0]`. [Irodori notation, PDF page 2](https://www.irodori.jpf.go.jp/assets/data/wordlist_X.pdf#page=2).
4. **Find an entry for the same pair in the file.** If one exists, verify and update it in full. List confirmed variants of one reading in `positions` in the desired order. Make another reading of the same spelling a separate entry with its own source. The width of Latin letters in the spelling and the distinction between hiragana and katakana in the reading do not create a new pair.
5. **Record where each variant came from.** Include the source edition or revision, a link, and the entry number, page, or line. If there are several variants, the explanation must make clear which source provides which position. For a compound inference, record the components, the rule, and the calculation. If the goal is pronunciation verification, do not present an unconfirmed contour as a dictionary fact. For a separate technical check, an explicitly labeled synthetic contour is acceptable.

## What to put in JSON

The test bench fixture is a nonempty array of objects in UTF-8. In the working model, `UserEntry` stores the fields below; the `source` field is allowed only as a fixture explanation and is not a product field.

| Field | What to record |
| --- | --- |
| `term` | Spelling from the query, without curly braces |
| `reading` | One reading in hiragana or katakana, without parentheses or commas. May be omitted for frequency without accent and for an expression |
| `positions` | Array of accent variants. Each variant is an integer from 0 to the number of morae or a string of uppercase `H` and `L`. An empty array is allowed when frequency is specified |
| `frequency` | Optional integer 0–100; `null` or absence means “not set” |
| `unit` | `word` or `expression`; defaults to `word` |
| `pos`, `sublemma` | Optional refinements for a word with frequency; not applicable to an expression |
| `source` | Nonempty text explanation with the basis for the reading and contour |

The first usable variant from `positions` will be selected for the exact pair. The `source` field serves a human and an agent when checking provenance. During installation, the test bench passes the spelling, reading, variants, and specified frequency, unit type, and refinements to the custom dictionary; the `source` field remains a fixture explanation.

### How to read a pitch contour

A mora is the unit of counting in this format. For example, `こうじょう` is segmented as `こ | う | じょ | う`: `じょ` counts as one mora. `っ`, `ん`, and the long-vowel mark `ー` count separately. See [segmentation and contours](pitch-accent.md) for details.

For three morae, the variants below show possible ways to record tones.

| Element of the `positions` array | Tone of three morae | Following tone | Meaning |
| --- | --- | --- | --- |
| `0` | `L H H` | `H` | No downstep |
| `1` | `H L L` | `L` | Downstep after the first mora |
| `3` | `L H H` | `L` | Downstep after the last mora |
| `"LHH"` | `L H H` | Unknown | Only the tones of the word itself are recorded |
| `"LHHL"` | `L H H` | `L` | The fourth letter specifies the following tone |

For three morae, `[4]` and `["LH"]` will be rejected. `[0]` specifies a concrete contour, so it cannot be used to mean “accent unknown”.

## Three dictionary examples

Below are three entries with abbreviated explanations. They show the difference between a direct source, an inference for an expression, and a technical fixture.

```json
[
  {
    "term": "いくら",
    "reading": "いくら",
    "positions": [1],
    "source": "Irodori, The Japan Foundation, 入門, PDF p. 58, い↓くら meaning 'how much does it cost': https://www.irodori.jpf.go.jp/assets/data/wordlist_X.pdf#page=58"
  },
  {
    "term": "即落ち",
    "reading": "そくおち",
    "positions": [4],
    "source": "Contour inferred for 即 + 落ち: the nucleus 落ち from Kanjium pitch1 has a downstep after the second mora of the nucleus, with two morae before the nucleus. Result: 2 + 2 = 4."
  },
  {
    "term": "テンアゲ",
    "reading": "テンアゲ",
    "positions": [0],
    "source": "Synthetic contour for a technical scenario. There is no dictionary evidence for this contour."
  }
]
```

- **Direct evidence.** Irodori shows an arrow after `い` for the question about the price. For another meaning of `いくら`, first check the corresponding entry. [Irodori line](https://www.irodori.jpf.go.jp/assets/data/wordlist_X.pdf#page=58).
- **Inferred contour.** In `そ | く | お | ち`, the first two morae belong to `即`. This entry uses a nucleus-shift rule. When checking a new pair, specify the concrete source data for the component and the basis for applying the rule to this expression. Such a calculation has the status of an inference. [Kanjium](https://github.com/mifunetoshiro/kanjium).
- **Synthetic contour.** The entry makes it possible to check the construction and display of a technically correct curve. The value `0` was chosen here for testing, so the entry does not serve as evidence of pronunciation.

Example task for an agent preparing entries manually:

> Check the pair `いくら{いくら}` meaning “how much does it cost”. Find the line with the accent in the source, split the reading into morae, and propose a JSON object with `term`, `reading`, `positions`, and `source`. State whether this is direct evidence or an inference. Check whether such a pair exists in the file. If the evidence is insufficient, describe exactly what is missing. Return the proposal for review by the file owner.

## How to verify a file before an end-to-end run

Validate a working copy of the file and keep the original fixture for comparing runs. From the repository root, run the following PowerShell commands, specifying the path to the file being checked in `$entries`. The `$data` directory is created separately for this check.

```powershell
$entries = 'path/to/user-entries.json'
$data = Join-Path ([IO.Path]::GetTempPath()) "anki-user-entries-$([guid]::NewGuid())"
uv run --locked python -m tests.e2e.user_reference $entries $data
if ($LASTEXITCODE -ne 0) { throw 'Custom entries failed verification.' }
uv run --locked anki-toolkit pitch analyze --data-dir $data --json -- 'いくら{いくら}'
```

The verification command reads the JSON, checks the presence of `source`, the validity of pairs, contour lengths, and duplicates. It then installs the set into separate storage and verifies the custom archive against the index. For the example `いくら{いくら}`, expect `status: "found"`, selected position `1` from the `user` source, and `H L L` levels. For another file, substitute a pair from it. The `found` status confirms the technical usability of the contour. Pronunciation accuracy is checked against the source in `source`.

To check the effect of entries on the entire deck, use the [Anki and CLI end-to-end test bench](../../pitch-accent-testing.md#живой-прогон) with the same external dictionary revisions and original queries. A targeted check in an empty directory checks the contents of the file. End-to-end acceptance also checks reading selection, source priorities, and coverage.
