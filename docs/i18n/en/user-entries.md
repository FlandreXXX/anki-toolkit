# Custom pitch accent dictionary entries

[Русский оригинал](../../user-entries.md) · [Russian source at reviewed revision](https://github.com/FlandreXXX/anki-toolkit/blob/59c8a04bb0a372df0597e3f77ff7970b3369b68e/docs/user-entries.md)

> The Russian original is authoritative. This translation reflects the linked revision and may not include later changes. See [language policy](https://github.com/FlandreXXX/anki-toolkit/blob/main/AGENTS.md#language-and-style).

[Documentation](README.md) · [Dictionary sources](dictionaries.md)

Custom entries supplement external dictionaries and override pitch contours for an exact spelling–reading pair. Create and edit them in the Anki Desktop add-on's configuration window or with the CLI. General-purpose JSON import and export are not yet available as user-facing features. The JSON file described below is a test fixture, not a way to edit SQLite directly.

## Working with entries

Each entry represents one normalized spelling–reading pair. Add a separate entry for each different reading. To supply several variants, repeat `--position`. Spellings follow the [pitch accent query grammar](pitch-accent.md#input-and-reading-selection), including Latin letters. When the analyzer selects a reading automatically, it gives priority to custom entries for that spelling. You can add an entry for any valid kana reading, including an entire expression. You can save any technically usable contour. Saving does not require independent confirmation of pronunciation from a dictionary or audio.

Use a number to specify the downstep position, or an H/L string to set individual mora tones. An optional extra character specifies the tone after the final mora. If omitted, the following tone is unknown. The editor or CLI rejects a string that does not match the mora count before saving.

In the add-on's entry editor, a new variant starts with no tones assigned. To save the entry, select H or L for every mora of every variant. The editor displays a variant's contour as soon as every mora has a tone. The following tone may remain unknown. Opening an existing entry loads its saved tones.

Use the absolute path of an isolated data directory for `$dictDir` in the following examples. Do not run these add and remove commands against your own working dictionary. External sources are optional for custom entries; if you need them, follow the [installation instructions](installation.md#first-cli-analysis).

```powershell
$dictDir = Join-Path ([IO.Path]::GetTempPath()) "anki-user-example-$([guid]::NewGuid())"
anki-toolkit dictionary user preview '電源を切る' 'でんげんをきる' --position LHHLLLL --data-dir "$dictDir" --json
anki-toolkit dictionary user add '電源を切る' 'でんげんをきる' --position LHHLLLL --position 3 --data-dir "$dictDir"
anki-toolkit dictionary user list --data-dir "$dictDir"
anki-toolkit dictionary user edit '電源を切る' 'でんげんをきる' --position LHHLLLLL --data-dir "$dictDir"
anki-toolkit dictionary user remove '電源を切る' 'でんげんをきる' --data-dir "$dictDir"
```

In a POSIX-compatible shell, replace the first line of the example with `dictDir=$(mktemp -d)`. Proceed only if this creates a separate, empty directory with an absolute path. Keep `--data-dir "$dictDir"` in the remaining commands of the example above. Do not substitute your working dictionary directory.

Use `--term` and `--reading` with `edit` to change an entry's key. Deleting an entry removes it from reading selection and restores precedence to the external pitch accent for that exact pair. The CLI and Anki share a database when they use the same data directory.

New entries use current mora segmentation rules. Historical archives may store the same numeric positions or H/L strings under different rules for segmenting mixed kana. If archive metadata does not identify the segmentation rules, analysis displays only contours that agree under both interpretations. Both analysis and the editor report ambiguity without altering the original data.

If you know the provenance of the **entire** archive, obtain its SHA-256 with `dictionary verify --id user --json` (the `installation.archive.sha256` field) and specify `legacy` for the older mixed-kana segmentation rules or `current` for the current rules. Point to the actual historical data directory, not the empty example directory. The command verifies the archive against the specified semantics and checks its metadata. It modifies metadata only. To identify semantics for the first time, the archive must have undefined semantics and a matching SHA-256. Repeating the command with the same SHA-256 and already established semantics revalidates the archive without changing metadata. Identification fails if you try to switch between `legacy` and `current`, the SHA-256 does not match, or no suitable custom archive exists (for example, an external source uses ID `user`). A conflict returns exit code 5; a missing source produces the corresponding storage error.

The next time you edit a legacy variant, the editor displays the converted tones. A merged mora takes the tone at its beginning; the following tone remains unchanged, including when it is unknown. Leave semantics undefined for archives of mixed or unknown provenance until you have verified the original entries.

If any contour has an ambiguous interpretation, `editable_entries` rejects the entire entry snapshot with `conflict`. You cannot list entries with `dictionary user list`, add, edit, or remove individual entries, or load the custom entry list in the add-on. Exact-pair analysis remains independent: the analyzer can still use unambiguous variants and rejects ambiguous ones. `preview` neither reads nor modifies the archive. Do not guess the archive's semantics or delete it to restore access.

For the next PowerShell example, set `$dictDir` to the historical data directory you are verifying. Use `legacy` only if you have confirmed the provenance of the entire archive.

```powershell
$verification = anki-toolkit dictionary verify --id user --data-dir $dictDir --json | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) { throw 'Archive verification failed.' }
$archiveSha256 = $verification.installation.archive.sha256
anki-toolkit dictionary user identify-contours --sha256 $archiveSha256 --semantics legacy --data-dir $dictDir --json
```

See [configuration](configuration.md#anki-desktop-dictionary-window) for the add-on window and the [CLI reference](cli.md#custom-entries) for all flags.

## Preparing a file for end-to-end testing

Create a local JSON file, such as `user-entries.json`, in a directory outside the repository and pass its absolute path explicitly. The format does not require a particular personal corpus or directory structure. A syntactically valid, usable contour is sufficient for technical coverage. Verifying pronunciation requires independent evidence.

## From query to entry

1. **Use the exact spelling from the deck field.** In `よみ{語}`, the spelling is `語` and the reading is `よみ`. For `{語}`, find the appropriate reading based on meaning in the note's context. If there are multiple readings, examine each required reading separately. A contour for a different reading does not establish which reading fits the note. If the analyzer reports `invalid_input`, check the field syntax separately; adding an entry cannot fix an invalid query.
2. **Find evidence for the exact spelling–reading pair.** First check Kanjium and other primary sources cited in existing entries, such as Irodori, WaDoku, or UniDic. JMdict helps verify reading and meaning. If the source uses another spelling, verify that it is a variant of the same word with the same reading and meaning. Record the spelling actually used by the source.
3. **Convert accent notation to the fixture format.** Segment the reading into morae. For down-arrow notation, count the morae to the left of the arrow. For example, `い↓くら` → `い | く | ら` → `[1]`. In Irodori, a circle indicates no downstep and is recorded as `[0]`. [Irodori notation, PDF page 2](https://www.irodori.jpf.go.jp/assets/data/wordlist_X.pdf#page=2).
4. **Check for an existing entry for the pair.** If one exists, verify and update the entire entry. List confirmed variants for one reading in `positions` in the desired order. Store another reading of the same spelling as a separate entry with its own source. Differences in Latin-letter width within the spelling, or hiragana versus katakana in the reading, do not create distinct pairs.
5. **Document the provenance of each variant.** Include the source edition or revision, link, and entry number, page, or line. For multiple variants, identify the source of each position. For an inferred contour of a compound or phrase, record its components, the rule used, and the calculation. If the goal is pronunciation verification, do not present an unconfirmed contour as a dictionary fact. A synthetic contour is acceptable for a separate technical test if explicitly labeled.

## What to put in JSON

A fixture is a nonempty JSON array of objects encoded in UTF-8. Each object contains four fields. The `UserEntry` model stores only the first three; `source` documents the fixture's provenance and is not part of the product data model.

| Field | Contents |
| --- | --- |
| `term` | Spelling from the query, without braces |
| `reading` | One reading in hiragana or katakana, without braces or commas |
| `positions` | Nonempty array of variants. Each variant is an integer from 0 to the mora count or a string of uppercase `H` and `L` |
| `source` | Nonempty explanation of the evidence for the reading and contour |

For an exact pair, the analyzer selects the first usable variant in `positions`. Humans and agents use `source` to check provenance. When installing the fixture, the test harness passes only the spelling, reading, and variants to the custom dictionary.

### How to read a pitch contour

This format counts morae, not syllables. For example, `こうじょう` is segmented as `こ | う | じょ | う`: `じょ` counts as one mora. `っ`, `ん`, and the long-vowel mark `ー` count separately. See [segmentation and contours](pitch-accent.md) for details.

For a three-mora reading, the following examples show how to encode tones.

| Element of `positions` | Three mora tones | Following tone | Meaning |
| --- | --- | --- | --- |
| `0` | `L H H` | `H` | No downstep |
| `1` | `H L L` | `L` | Downstep after the first mora |
| `3` | `L H H` | `L` | Downstep after the last mora |
| `"LHH"` | `L H H` | Unknown | Only the tones of the word itself are recorded |
| `"LHHL"` | `L H H` | `L` | The fourth character specifies the following tone |

For three morae, the validator rejects `[4]` and `["LH"]`. `[0]` specifies a concrete contour, so it cannot mean "accent unknown."

## Three dictionary examples

These three entries use abbreviated source notes to distinguish direct dictionary evidence, an inferred contour for an expression, and a synthetic test fixture.

```json
[
  {
    "term": "いくら",
    "reading": "いくら",
    "positions": [1],
    "source": "Irodori, The Japan Foundation, 入門, PDF p. 58, い↓くら meaning 'how much does it cost?': https://www.irodori.jpf.go.jp/assets/data/wordlist_X.pdf#page=58"
  },
  {
    "term": "即落ち",
    "reading": "そくおち",
    "positions": [4],
    "source": "Contour inferred for 即 + 落ち: the nucleus 落ち from Kanjium pitch1 has a downstep after its second mora, preceded by two morae. Result: 2 + 2 = 4."
  },
  {
    "term": "テンアゲ",
    "reading": "テンアゲ",
    "positions": [0],
    "source": "Synthetic contour for a technical test. No dictionary evidence supports this contour."
  }
]
```

- **Direct evidence.** Irodori marks a downstep after `い` in the entry for asking a price (入門, PDF page 58, い↓くら meaning "how much does it cost?"). For another meaning of `いくら`, check the relevant entry first. [Irodori line](https://www.irodori.jpf.go.jp/assets/data/wordlist_X.pdf#page=58).
- **Inferred contour.** In `そ | く | お | ち` the first two morae belong to `即`. This example applies a nucleus-shift rule: the nucleus `落ち` from Kanjium pitch1 has a drop after its second mora, preceded by two morae, giving 2 + 2 = 4. When checking a new pair, cite the source data for the component and justify why the rule applies to that expression. Treat the calculated contour as an inference, not direct evidence. [Kanjium](https://github.com/mifunetoshiro/kanjium).
- **Synthetic contour.** This entry tests whether the application can construct and display a technically valid contour. The value `0` is synthetic, not dictionary evidence or evidence of pronunciation.

Example task for an agent preparing entries manually:

> Check the pair `いくら{いくら}` meaning "how much does it cost?" Find the line with the accent in the source, segment the reading into morae, and propose a JSON object with `term`, `reading`, `positions`, and `source`. State whether this is direct evidence or an inference. Check whether the pair already exists in the file. If evidence is insufficient, explain exactly what is missing. Return the proposal for review by the file owner.

## How to verify a file before an end-to-end run

Validate a working copy and keep the original fixture for comparison between runs. From the repository root, run the PowerShell commands below with `$entries` set to the absolute path of your fixture. Replace the example path with the actual path. Use a separate `$data` directory for this check.

```powershell
$entries = 'C:/path/to/user-entries.json'
$data = Join-Path ([IO.Path]::GetTempPath()) "anki-user-entries-$([guid]::NewGuid())"
uv run --locked python -m tests.e2e.user_reference $entries $data
if ($LASTEXITCODE -ne 0) { throw 'Custom entry verification failed.' }
uv run --locked anki-toolkit pitch analyze --data-dir $data --json -- 'いくら{いくら}'
```

The verification command parses JSON, checks that `source` is present, validates pairs and contour lengths, and rejects duplicates. It then installs the entries in isolated storage and verifies the custom archive against the index. For the example `いくら{いくら}`, expect `status: "found"`, selected position `1` from the `user` source, and `H L L` tones. For another fixture, use a pair from that file. The `found` status confirms that the contour is technically usable. Verify pronunciation against the evidence recorded in `source`.

To measure the effect of custom entries on an entire deck, use the [Anki and CLI end-to-end test environment (Russian)](../../pitch-accent-testing.md#живой-прогон) with the same external dictionary revisions and source queries. An isolated check in an empty directory validates the fixture itself. The end-to-end test also verifies reading selection, source priorities, and coverage.
