# Custom pitch accent dictionary entries

[Русский оригинал](../../user-entries.md) · [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/6bbfb2f0a4971ecae8a4529d664c33da66523ff7/docs/user-entries.md)

> Russian is the canonical documentation. This English translation was checked against the linked revision; later changes may not yet be reflected. See [language policy](https://github.com/FlandreXXX/anki-toolkit/blob/main/AGENTS.md#language-and-style).

[Documentation](README.md) · [Dictionary sources](dictionaries.md)

Personal entries supplement external dictionaries and override the contours of an exact spelling–reading pair. For everyday use, create them in My Words («Мои слова») in the Anki window or via the CLI. General user-facing JSON import/export is not yet available. The separate JSON file below is intended for the test environment, not for manual SQLite editing.

## Working with entries

One entry corresponds to a normalized spelling–reading pair. For a different reading, add a separate entry. Repeat `--position` for multiple variants. Spelling follows the common [Pitch Accent grammar](pitch-accent.md#input-and-reading-selection), including Latin letters. For an automatic query, custom entries for that spelling take priority. You can add an entry for any valid kana reading, including an entire expression. A technically usable contour is sufficient to save it; pronunciation does not have to be confirmed by an external dictionary or audio.

A number specifies the downstep position, while an H/L string specifies the mora tones. An extra character after all morae specifies the following tone. Without it, the following tone is unknown. A string inconsistent with the mora count is rejected before saving.

In the Anki editor, all tones for a new variant are initially unset. To save the entry, select H or L for every mora of every variant. As soon as all tones for a variant are set, the editor displays its contour. The following tone may remain unknown. When an entry is opened, the editor loads its saved tones.

Before trying the examples, set `$dictDir` to the absolute path of a separate practice data store. Do not use your working personal dictionary for an example that adds and deletes entries. If you need external sources, install them using the [instructions](installation.md#first-cli-analysis). They are optional for custom entries.

```powershell
$dictDir = Join-Path ([IO.Path]::GetTempPath()) "anki-user-example-$([guid]::NewGuid())"
anki-toolkit dictionary user preview '電源を切る' 'でんげんをきる' --position LHHLLLL --data-dir $dictDir --json
anki-toolkit dictionary user add '電源を切る' 'でんげんをきる' --position LHHLLLL --position 3 --data-dir $dictDir
anki-toolkit dictionary user list --data-dir $dictDir
anki-toolkit dictionary user edit '電源を切る' 'でんげんをきる' --position LHHLLLLL --data-dir $dictDir
anki-toolkit dictionary user remove '電源を切る' 'でんげんをきる' --data-dir $dictDir
```

`edit` accepts `--term` and `--reading` to change the key. After deletion, the entry no longer participates in reading selection, and the external accent of the exact pair becomes first again. The CLI and Anki use the same database when their data directories match.

A new entry uses current mora segmentation. Old archives could store identical numbers and H/L strings with different segmentation of mixed kana. If such an archive has no semantics marker in its metadata, analysis displays only contours that produce the same result under both interpretations. When there is ambiguity, analysis and the editor report it while preserving the original data.

If the provenance of the **entire** archive is known, obtain its SHA-256 using `dictionary verify --id user --json` (the `installation.archive.sha256` field) and specify `legacy` for previous mixed-kana segmentation or `current` for current segmentation. Use the path to the actual historical store, not the empty directory from the example above. The command verifies the archive under the supplied semantics and checks its metadata, changing only the metadata. Initial identification is allowed for an archive with undefined semantics and a matching SHA-256. Calling it again with the same SHA-256 and the same established semantics revalidates the archive without changing metadata. Trying to switch `legacy` to `current` or vice versa, a SHA-256 mismatch, or absence of a suitable custom archive (for example, an external source under ID `user`) prevents identification; a conflict returns code 5, while a missing source returns the corresponding storage error.

On the next edit, old variants open with converted tones. A merged mora receives the tone at its beginning, and the following tone is preserved, including its absence. For an archive of mixed or unknown provenance, leave semantics undefined until the original entries have been verified.

If even one contour has an ambiguous interpretation, `editable_entries` rejects the entire snapshot of entries with `conflict`. In this state, `dictionary user list`, adding, editing, and deleting individual entries, and loading the My Words («Мои слова») list are unavailable. Analysis of exact pairs is a separate operation: unambiguous variants can still be used, while ambiguous ones are rejected. `preview` neither reads nor modifies the archive. Do not guess its semantics or delete the archive just to restore access.

In the next example, `$dictDir` must point to the historical storage being verified, and `legacy` is only acceptable if the provenance of the entire archive is confirmed. The Russian exception text means that archive verification failed.

```powershell
$verification = anki-toolkit dictionary verify --id user --data-dir $dictDir --json | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) { throw 'Проверка архива не пройдена.' }
$archiveSha256 = $verification.installation.archive.sha256
anki-toolkit dictionary user identify-contours --sha256 $archiveSha256 --semantics legacy --data-dir $dictDir --json
```

For the Anki window see [settings](configuration.md#anki-desktop-dictionary-window); for all flags see the [CLI reference](cli.md#custom-entries).

## Preparing a file for end-to-end testing

Use any local JSON file, for example `user-entries.json` in a directory of your choice outside the repository, and pass its absolute path explicitly. Personal corpora and their directory structures are not format requirements. A syntactically usable contour is sufficient for technical coverage; pronunciation verification requires independent evidence.

## From query to entry

1. **Take the exact spelling from the deck field.** In `よみ{語}`, the spelling is `語` and the reading is `よみ`. For `{語}`, find the appropriate reading based on meaning in the note's context. If there are multiple readings, examine each required reading separately. A contour for another reading says nothing by itself about the appropriate reading for the note. For `invalid_input`, examine the field syntax separately. A dictionary entry does not repair query syntax.
2. **Look for evidence for the spelling + reading pair.** First check Kanjium and other primary sources cited in existing entries, such as Irodori, WaDoku, or UniDic. JMdict helps verify reading and meaning. If the source uses a different spelling, check that it is a variant of the same word with the same reading and meaning, and record the spelling given in the source.
3. **Convert the notation to the file format.** Segment the reading into morae. For down-arrow notation, count the morae to the left of the arrow. For example, `い↓くら` → `い | く | ら` → `[1]`. In Irodori, a circle indicates no downstep and is recorded as `[0]`. [Irodori notation, PDF page 2](https://www.irodori.jpf.go.jp/assets/data/wordlist_X.pdf#page=2).
4. **Find the entry for the same pair in the file.** If it exists, verify and update it as a whole. List confirmed variants for one reading in `positions` in the desired order. A different reading for the same spelling is a separate entry with its own source. Latin-letter width in the spelling and hiragana versus katakana in the reading do not create a new pair.
5. **Record where each variant came from.** Provide the source edition or revision, link, and entry number, page, or line. With multiple variants, the explanation must make it clear which source gives which position. For a composite inference, record the components, rule, and calculation. If the goal is pronunciation verification, do not present an unconfirmed contour as a dictionary fact. A synthetic contour is acceptable for a separate technical test if explicitly labeled.

## What to put in JSON

The test fixture is a nonempty UTF-8 array of objects. Each object has four fields. In the production `UserEntry` model only the first three are stored; `source` is a fixture explanation, not a product field.

| Field | Contents |
| --- | --- |
| `term` | Spelling from the query, without braces |
| `reading` | One reading in hiragana or katakana, without braces or commas |
| `positions` | Nonempty array of variants. Each variant is an integer from 0 to the mora count or a string of uppercase `H` and `L` |
| `source` | Nonempty textual explanation of the basis for the reading and contour |

The first usable variant in `positions` is selected for the exact pair. `source` helps humans and agents verify provenance. During installation, the test environment passes only spelling, reading, and variants to the custom dictionary.

### How to read a pitch contour

A mora is the counting unit in this format. For example, `こうじょう` is segmented as `こ | う | じょ | う`: `じょ` counts as one mora. `っ`, `ん`, and the long-vowel mark `ー` count separately. See [segmentation and contours](pitch-accent.md) for details.

For three morae, the following variants illustrate ways to encode tone.

| Element of `positions` | Three mora tones | Following tone | Meaning |
| --- | --- | --- | --- |
| `0` | `L H H` | `H` | No downstep |
| `1` | `H L L` | `L` | Downstep after the first mora |
| `3` | `L H H` | `L` | Downstep after the last mora |
| `"LHH"` | `L H H` | Unknown | Only the tones of the word itself are recorded |
| `"LHHL"` | `L H H` | `L` | The fourth letter specifies the following tone |

For three morae, `[4]` and `["LH"]` are rejected. `[0]` specifies a concrete contour, so it cannot mean "accent unknown."

## Three dictionary examples

The following three entries have abbreviated explanations. They illustrate the difference between direct evidence, an inference for an expression, and a technical fixture. The original Russian explanation strings are retained in the example; their meaning is explained in English below.

```json
[
  {
    "term": "いくら",
    "reading": "いくら",
    "positions": [1],
    "source": "Irodori, The Japan Foundation, 入門, стр. 58 PDF, い↓くら в значении «сколько стоит»: https://www.irodori.jpf.go.jp/assets/data/wordlist_X.pdf#page=58"
  },
  {
    "term": "即落ち",
    "reading": "そくおち",
    "positions": [4],
    "source": "Контур выведен для 即 + 落ち: ядро 落ち из Kanjium pitch1, падение после второй моры ядра, перед ядром две моры. Итог 2 + 2 = 4."
  },
  {
    "term": "テンアゲ",
    "reading": "テンアゲ",
    "positions": [0],
    "source": "Синтетический контур для технического сценария. Словарного свидетельства для этого контура нет."
  }
]
```

- **Direct evidence.** Irodori specifies a down arrow after `い` for a question about price (Irodori, The Japan Foundation, 入門, PDF page 58, い↓くら meaning "how much does it cost?"). For another meaning of `いくら`, check the relevant entry first. [Irodori line](https://www.irodori.jpf.go.jp/assets/data/wordlist_X.pdf#page=58).
- **Inferred contour.** In `そ | く | お | ち` the first two morae belong to `即`. The entry uses a nucleus-shift rule: the nucleus `落ち` from Kanjium pitch1 has a drop after its second mora, preceded by two morae, giving 2 + 2 = 4. When checking a new pair, specify the concrete source data for the component and the reason the rule applies to this expression. Such a calculation has the status of an inference. [Kanjium](https://github.com/mifunetoshiro/kanjium).
- **Synthetic contour.** This entry tests construction and display of a technically correct curve. Value `0` was chosen for testing, and there is no dictionary evidence for this contour; it is not evidence of pronunciation.

Example instruction to an agent for manual preparation:

> Check the pair `いくら{いくら}` meaning "how much does it cost?" Find the line with the accent in the source, segment the reading into morae, and propose a JSON object with `term`, `reading`, `positions`, and `source`. State whether this is direct evidence or an inference. Check whether the pair already exists in the file. If evidence is insufficient, explain exactly what is missing. Return the proposal for review by the file owner.

## How to verify a file before an end-to-end run

Verify a working copy and retain the original fixture for comparing runs. From the repository root, run the following PowerShell commands, specifying the file to check in `$entries`. The `$data` directory is created separately for this check. Replace the illustrative path `путь/к/user-entries.json` with the actual path (the Russian exception means that custom entries failed verification).

```powershell
$entries = 'путь/к/user-entries.json'
$data = Join-Path ([IO.Path]::GetTempPath()) "anki-user-entries-$([guid]::NewGuid())"
uv run --locked python -m tests.e2e.user_reference $entries $data
if ($LASTEXITCODE -ne 0) { throw 'Пользовательские записи не прошли проверку.' }
uv run --locked anki-toolkit pitch analyze --data-dir $data --json -- 'いくら{いくら}'
```

The verification command reads JSON, checks for `source`, validates pairs and contour lengths, and checks duplicates. It then installs the set into separate storage and compares the custom archive with the index. For `いくら{いくら}`, expect `status: "found"`, selected position `1` from the `user` source, and `H L L` tones. For another file, substitute a pair from that file. `found` confirms technical usability of the contour. Pronunciation accuracy is checked using the evidence in `source`.

To check the effect of entries on the entire deck, use the [Anki and CLI end-to-end test environment (Russian)](../../pitch-accent-testing.md#живой-прогон) with the same external dictionary revisions and source queries. A targeted check in an empty directory verifies the file contents. End-to-end acceptance additionally verifies reading selection, source priorities, and coverage.
