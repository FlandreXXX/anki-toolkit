<p>Anki Toolkit adds Japanese pitch accent lookup and rendering to Anki Desktop. It uses local dictionaries to determine word readings and pitch accent patterns and displays the results directly on flashcards.</p>
<p>The add-on includes a dictionary manager, a custom dictionary editor, and configurable pitch accent graphs.</p>
<p><a href="https://github.com/FlandreXXX/anki-toolkit/blob/main/DONATE.md" rel="noopener noreferrer"><img src="https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/v0.16.6/docs/assets/readme/branding/support-development.svg" alt="Support Anki Toolkit"></a></p>
<p><strong>Features</strong></p>
<ul>
<li>Automatic Japanese reading and pitch accent lookup.</li>
<li>Support for multiple readings and pitch accent variants.</li>
<li>Automatic rendering of pitch accent graphs on flashcards.</li>
<li>Configurable colors, line thickness, corner radius, spacing, and font size.</li>
<li>Local Kanjium and JMdict dictionaries.</li>
<li>Custom dictionary entries with configurable pitch accent patterns.</li>
<li>Built-in dictionary installation, verification, and updates.</li>
<li>Light and dark themes.</li>
<li>English, Russian, and Simplified Chinese interface languages.</li>
</ul>
<p><strong>Screenshots</strong></p>
<p><a href="https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/v0.16.6/docs/assets/readme/screenshots/en/analysis-dark.png" rel="noopener noreferrer"><img src="https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/v0.16.6/docs/assets/readme/screenshots/en/analysis-dark.png" width="260" alt="Word Analysis"></a>
<a href="https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/v0.16.6/docs/assets/readme/screenshots/en/appearance-dark.png" rel="noopener noreferrer"><img src="https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/v0.16.6/docs/assets/readme/screenshots/en/appearance-dark.png" width="260" alt="Appearance"></a>
<a href="https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/v0.16.6/docs/assets/readme/screenshots/en/dictionaries-dark.png" rel="noopener noreferrer"><img src="https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/v0.16.6/docs/assets/readme/screenshots/en/dictionaries-dark.png" width="260" alt="Dictionaries"></a>
<a href="https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/v0.16.6/docs/assets/readme/screenshots/en/editor-dark.png" rel="noopener noreferrer"><img src="https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/v0.16.6/docs/assets/readme/screenshots/en/editor-dark.png" width="260" alt="Custom dictionary editor"></a></p>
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
<img src="https://raw.githubusercontent.com/FlandreXXX/anki-toolkit/v0.16.6/docs/assets/readme/features/pitch-accent.svg" width="280" alt="Pitch accent pattern for 眉毛">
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
<p>The built-in editor allows you to add, modify, and remove custom entries. Each entry consists of a spelling, a reading, and one or more pitch accent patterns.</p>
<p>Custom entries take precedence over external dictionary entries for the same spelling and reading. They can also be used independently of external dictionaries.</p>
<p><strong>Compatibility</strong></p>
<p>This add-on is intended for Anki Desktop. Automatic pitch accent rendering is currently unavailable on AnkiMobile, AnkiDroid, and AnkiWeb.</p>
<p>Windows and Linux are covered by release testing. Native macOS testing is temporarily suspended.</p>
<p>If you previously installed the add-on manually from GitHub, please refer to the <a href="https://github.com/FlandreXXX/anki-toolkit/blob/main/docs/i18n/en/installation.md#installation-and-updates" rel="noopener noreferrer">migration instructions</a> before installing the AnkiWeb version.</p>
<p><strong>Documentation and Support</strong></p>
<ul>
<li><a href="https://github.com/FlandreXXX/anki-toolkit/blob/main/docs/i18n/en/README.md" rel="noopener noreferrer">Documentation</a></li>
<li><a href="https://github.com/FlandreXXX/anki-toolkit" rel="noopener noreferrer">Source code</a></li>
<li><a href="https://github.com/FlandreXXX/anki-toolkit/releases" rel="noopener noreferrer">Changelog</a></li>
<li><a href="https://github.com/FlandreXXX/anki-toolkit/issues" rel="noopener noreferrer">Bug reports and feature requests</a></li>
<li><a href="https://github.com/FlandreXXX/anki-toolkit/blob/main/DONATE.md" rel="noopener noreferrer">Support development</a></li>
</ul>
<p>Please report bugs through GitHub Issues and include your Anki version, add-on version, operating system, and steps to reproduce the problem.</p>
<p><strong>License</strong></p>
<p>Anki Toolkit is distributed under the <a href="https://github.com/FlandreXXX/anki-toolkit/blob/main/LICENSE" rel="noopener noreferrer">GNU AGPL v3.0 or later</a>.</p>
<p>Third-party dictionary data is subject to its respective <a href="https://github.com/FlandreXXX/anki-toolkit/blob/main/docs/i18n/en/dictionaries.md" rel="noopener noreferrer">licenses and attribution requirements</a>.</p>
