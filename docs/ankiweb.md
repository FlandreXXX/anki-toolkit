<p>Anki Toolkit adds Japanese pitch accent lookup and rendering, corpus-based frequency analysis, and local dictionary management to Anki Desktop. It uses local dictionaries to determine word readings and pitch accent patterns and displays the results directly on flashcards.</p>
<p>The add-on includes a dictionary manager with frequency corpora, a custom dictionary editor, configurable pitch accent graphs, and a Word frequency section for manual checks, deck and note type rules, batch processing, and manual review.</p>
<p><a href="https://github.com/FlandreXXX/anki-toolkit/blob/main/DONATE.md" rel="noopener noreferrer"><img src="https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/main/docs/assets/readme/branding/support-development.svg" alt="Support Anki Toolkit"></a></p>
<p><strong>Features</strong></p>
<ul>
<li>Automatic Japanese reading and pitch accent lookup.</li>
<li>Support for multiple readings and pitch accent variants.</li>
<li>Automatic rendering of pitch accent graphs on flashcards.</li>
<li>Configurable colors, line thickness, corner radius, spacing, and font size.</li>
<li>Local Kanjium and JMdict dictionaries, plus BCCWJ1 SUW, CEJC SUW, and Tatoeba frequency sources.</li>
<li>Frequency scores from 0 to 100 for words and expressions, based on local corpora, with personal scores in the user dictionary.</li>
<li>Manual frequency check with reading, part of speech, and sublemma refinements.</li>
<li>Frequency rules for a selected deck and note type: write scores to selected fields and/or a tag, with optional reading or pitch and part-of-speech hints from the note.</li>
<li>Scanning and filling notes with confirmation, protection of existing values and cards, cancellation, and undo.</li>
<li>Manual review of ambiguous, unscored, and protected scores: compare candidates, choose a preliminary estimate or enter a value, keep or replace values per note, skip cases, and apply decisions.</li>
<li>Optional Sudachi morphological analysis installed inside the add-on window for offline frequency analysis.</li>
<li>Custom dictionary entries with configurable pitch accent patterns and optional personal frequency.</li>
<li>Built-in dictionary installation, verification, and updates.</li>
<li>Light and dark themes.</li>
<li>English, Russian, and Simplified Chinese interface languages.</li>
</ul>
<p><strong>Screenshots</strong></p>
<p><a href="https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/main/docs/assets/readme/screenshots/en/analysis-dark.png" rel="noopener noreferrer"><img src="https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/main/docs/assets/readme/screenshots/en/analysis-dark.png" width="260" alt="Word Analysis"></a>
<a href="https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/main/docs/assets/readme/screenshots/en/appearance-dark.png" rel="noopener noreferrer"><img src="https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/main/docs/assets/readme/screenshots/en/appearance-dark.png" width="260" alt="Appearance"></a>
<a href="https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/main/docs/assets/readme/screenshots/en/dictionaries-dark.png" rel="noopener noreferrer"><img src="https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/main/docs/assets/readme/screenshots/en/dictionaries-dark.png" width="260" alt="Dictionaries"></a>
<a href="https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/main/docs/assets/readme/screenshots/en/editor-dark.png" rel="noopener noreferrer"><img src="https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/main/docs/assets/readme/screenshots/en/editor-dark.png" width="260" alt="Custom dictionary editor"></a></p>
<p><em>Click an image to view it at full resolution.</em></p>
<p><strong>Getting Started</strong></p>
<p>After installing the add-on, restart Anki and open the configuration window by clicking <strong>Anki Toolkit</strong> next to the Sync button or by selecting <strong>Tools → Add-ons → Anki Toolkit → Config</strong>.</p>
<p>Open <strong>Dictionaries</strong> and install the following dictionaries:</p>
<ul>
<li><strong>Kanjium</strong> — Japanese pitch accent data.</li>
<li><strong>JMdict</strong> — Japanese readings and lexical information.</li>
</ul>
<p>Both dictionaries are downloaded separately. Once installed, word lookup and card rendering work offline.</p>
<p>To look up a word, open <strong>Word Analysis</strong> and enter its spelling, e.g. <code>眉毛</code>.</p>
<p>For frequency analysis, install <strong>BCCWJ1 SUW 1.0</strong> and <strong>CEJC 2022.09</strong> in <strong>Dictionaries</strong>; install <strong>Tatoeba</strong> as well if you need estimates for expressions or fallback estimates for words without suitable corpus observations. Then open <strong>Tools → Word frequency</strong> and click <strong>Install Sudachi</strong>. SudachiPy 0.7.0 and SudachiDict-core 20261015 are downloaded from PyPI into the add-on's <code>user_files</code> with SHA-256 verification and do not require an external Python or pip. After installation, frequency analysis works offline. These corpora and Sudachi are not required for pitch accent lookup or card rendering.</p>
<p><strong>Frequency Analysis</strong></p>
<p>Word frequency estimates how common Japanese words and expressions are on a scale from 0 to 100. Words are scored from BCCWJ1 SUW 1.0 (written materials, 1976–2005) and CEJC 2022.09 (natural conversation, 2016–2020); a word measured in only one available corpus receives a preliminary score for that source. Expressions and words without suitable corpus observations receive a preliminary estimate from confirmed Tatoeba sentences. Complete automatic scores require sufficient observations in both the written and spoken corpora. Preliminary results show their status and reason and can be written automatically when unambiguous; ambiguous, incomplete, and missing results do not give a number. Personal scores from 0 to 100 in the user dictionary take priority when they identify a single entry.</p>
<p>In <strong>Tools → Word frequency → Manual check</strong>, enter a word or expression and optionally refine the unit type, reading, full part of speech, and sublemma. The part of speech field accepts canonical UniDic labels as well as Russian, English, and Chinese names and their Japanese variants, such as <code>形状詞</code>, <code>形容動詞</code>, and <code>na-adjective</code>. Results show the reading, type, score, scale category, status, source, revisions, and observations. The check does not write to notes, templates, or tags.</p>
<p>BCCWJ1 SUW 1.0 and CEJC 2022.09 are not open licenses. They may be used free of charge for research and education; redistribution is prohibited, and commercial use requires separate agreement with NINJAL. The tables inherit analysis errors from their corpora. Tatoeba data is available under CC BY 2.0 FR; keep attribution when redistributing. The add-on does not bundle corpus data, derived databases, or raw Tatoeba TSV files. A locally imported Japanese Tatoeba TSV requires explicit confirmation of its origin; the network Install button confirms origin through the official Tatoeba address and verifies the file structure.</p>
<p><strong>Rules, Batch Processing, and Manual Review</strong></p>
<p>Frequency rules target a selected deck and note type of the active Anki collection. The selected deck covers itself and all its subdecks at any depth; a child deck limits the scope to its subtree. Temporarily filtered cards belong to their home deck. All cards of a note share its fields, so a filled value is visible on its cards in other decks too. A note is processed once even when its cards are in different descendant decks of the same scope. A note whose cards fall under several distinct rules, including parent and child rules, is skipped and counted as an overlap. Each rule selects a source field with Japanese text or whole-field pitch-accent syntax such as <code>{空く}</code>, <code>*{空く}</code>, or <code>あく{空く}</code>, and one or more destination fields and/or a tag prefix. Explicit readings in the source and additional reading or pitch field are combined; conflicting explicit readings leave the note ambiguous without a score. Optional reading or pitch and part-of-speech fields refine the analysis and cannot be chosen as destinations. The legacy context field is ignored when reading old rules. Overwriting existing values is disabled by default. When enabled, the rule can replace values of selected fields and existing numeric frequency tags with the chosen prefix, while personal dictionary entries stay unchanged.</p>
<p>After saving rules and installing Sudachi, click <strong>Scan</strong> in <strong>Tools → Word frequency</strong>. Before a new scan, unsaved edits in open supported Anki editors are saved so the plan reads the current collection. The summary shows total notes, overlaps, complete, personal, and preliminary results, protected destinations, skips, gaps by reason, and cases for manual review. <strong>Fill</strong> asks to confirm the number of changes, skips, and replacements, then writes unambiguous complete automatic scores, unambiguous preliminary estimates, and unambiguous personal scores, including zero, to fields and tags. Ambiguous and incomplete scores are not written automatically. Notes whose source text, hint fields, destination, relevant tags, or deck membership changed after scanning are skipped; a new scan is required after changing the collection, rules, schema, or dictionary generation. The add-on protects existing values unless overwriting is enabled, conservatively protects standard templates that could create missing cards, and avoids overwriting fields that would alter Cloze cards. Filling can be stopped between batches. The <strong>Apply frequency values</strong> action in Anki's undo menu restores the changes of one run in one Undo if Anki successfully merges the undo operations; otherwise several undo steps may be needed.</p>
<p>After scanning, click <strong>Review manually</strong> to handle ambiguous, unscored, and protected cases. Compare candidates by reading, part of speech, subtype, and JMdict meaning; choose a preliminary estimate or enter an integer from 0 to 100; keep existing data or allow replacement for a specific note; or skip the case. <strong>Open note</strong> opens the note in Anki's Browser window and switches that window between conflicts. Decisions are drafts until <strong>Save decisions</strong> and <strong>Apply decisions</strong>; drafts are scoped to the plan and configuration window. Decisions apply across pages and filters within the command length limit, do not change dictionaries, and do not start bulk filling. Anki undo restores the applied decisions of one run if the undo operations were merged successfully; re-scan after undo.</p>
<p><strong>Command-line interface</strong></p>
<p>The standalone CLI supports the same local dictionaries and frequency data. Frequency analysis requires the optional <code>frequency</code> extra (<code>uv sync --locked --extra frequency</code>), which installs the pinned SudachiPy and SudachiDict-core versions. Use <code>anki-toolkit frequency WORD</code> for scores; <code>dictionary frequency</code> shows raw observations; <code>dictionary install</code> and <code>dictionary import</code> manage corpora; and <code>dictionary user export/import</code> transfers personal entries with accents, frequency, refinements, and expressions.</p>
<p><strong>Card Rendering</strong></p>
<p>To display pitch accent graphs on your flashcards:</p>
<ol>
<li>
<p>Open <strong>Tools → Manage Note Types</strong> and select your note type.</p>
</li>
<li>
<p>Open <strong>Fields</strong> and create a field for pitch accent queries, for example <code>PitchAccent</code>, or use an existing field.</p>
</li>
<li>
<p>Enter a query such as <code>まゆげ{眉毛}</code> into that field.</p>
</li>
<li>
<p>Open <strong>Cards</strong> and select <strong>Front Template</strong> or <strong>Back Template</strong>, depending on where you want the pitch accent graph to appear.</p>
</li>
<li>
<p>Insert the field into the desired position in the template:</p>
<p><code>{{PitchAccent}}</code></p>
<p>The <code>{{text:PitchAccent}}</code> substitution is also supported.</p>
</li>
</ol>
<p>Replace <code>PitchAccent</code> with the actual name of your field. If your template already displays the field using either supported substitution, no template changes are required.</p>
<p>No additional JavaScript or CSS is required.</p>
<p>The example above produces the following pitch accent pattern:</p>
<img src="https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/main/docs/assets/readme/features/pitch-accent.svg" width="280" alt="Pitch accent pattern for 眉毛">
<p><strong>Supported query formats</strong></p>
<ul>
<li><code>{工場}</code> — Automatically select a reading.</li>
<li><code>こうじょう{工場}</code> — Use a specific reading.</li>
<li><code>こうじょう,こうば{工場}</code> — Use multiple readings in the specified order.</li>
<li><code>*{工場}</code> — Look up all known readings.</li>
</ul>
<p>The query must occupy the entire field. Queries embedded in sentences are ignored.</p>
<p>The add-on renders the reading and pitch accent graph when the card is displayed. The original field contents are preserved.</p>
<p><strong>Custom Dictionary</strong></p>
<p>The built-in editor allows you to add, modify, and remove custom entries. Each entry consists of a spelling, optional reading, one or more pitch accent patterns, and/or an optional personal frequency from 0 to 100. Frequency entries may omit the reading and accent; expressions do not use readings or tones. A personal frequency of 0 is a valid value and differs from an absent score.</p>
<p>Custom entries take precedence over external dictionary entries for the same spelling and reading. They can also be used independently of external dictionaries.</p>
<p><strong>Compatibility</strong></p>
<p>This add-on is intended for Anki Desktop. Automatic pitch accent rendering is currently unavailable on AnkiMobile, AnkiDroid, and AnkiWeb. Frequency analysis also requires the optional Sudachi package and compatible corpora; a platform with a compatible SudachiPy wheel is required. On Windows, CPython x64 in Anki 26.11 was tested.</p>
<p>Windows and Linux are covered by release testing. Native macOS testing is temporarily suspended.</p>
<p>If you previously installed the add-on manually from GitHub, please refer to the <a href="https://github.com/FlandreXXX/anki-toolkit/blob/main/docs/i18n/en/installation.md#installation-and-updates" rel="noopener noreferrer">migration instructions</a> before installing the AnkiWeb version.</p>
<p><strong>Documentation and Support</strong></p>
<ul>
<li><a href="https://github.com/FlandreXXX/anki-toolkit/blob/main/docs/i18n/en/README.md" rel="noopener noreferrer">Documentation</a></li>
<li><a href="https://github.com/FlandreXXX/anki-toolkit/blob/main/docs/i18n/en/frequency.md" rel="noopener noreferrer">Frequency dictionaries and terms of use</a></li>
<li><a href="https://github.com/FlandreXXX/anki-toolkit/blob/main/docs/i18n/en/frequency-analysis.md" rel="noopener noreferrer">Frequency analysis guide</a></li>
<li><a href="https://github.com/FlandreXXX/anki-toolkit" rel="noopener noreferrer">Source code</a></li>
<li><a href="https://github.com/FlandreXXX/anki-toolkit/releases" rel="noopener noreferrer">Changelog</a></li>
<li><a href="https://github.com/FlandreXXX/anki-toolkit/issues" rel="noopener noreferrer">Bug reports and feature requests</a></li>
<li><a href="https://github.com/FlandreXXX/anki-toolkit/blob/main/DONATE.md" rel="noopener noreferrer">Support development</a></li>
</ul>
<p>Please report bugs through GitHub Issues and include your Anki version, add-on version, operating system, and steps to reproduce the problem.</p>
<p><strong>License</strong></p>
<p>Anki Toolkit is distributed under the <a href="https://github.com/FlandreXXX/anki-toolkit/blob/main/LICENSE" rel="noopener noreferrer">GNU AGPL v3.0 or later</a>.</p>
<p>Third-party dictionary data is subject to its respective <a href="https://github.com/FlandreXXX/anki-toolkit/blob/main/docs/i18n/en/dictionaries.md" rel="noopener noreferrer">licenses and attribution requirements</a>.</p>
