# PR description

This file is the owner of the **substantive structure** of the PR description. The description source,
publication, re-reading, Draft/Ready, merge and cleanup belong to
[`pr-lifecycle.md`](pr-lifecycle.md); the branch, the index and the commit — to [`publication.md`](publication.md).

## 1. Main principle

**The hard limit of the PR description is 10 000 Unicode code points** after normalising
CRLF/CR line endings to LF, including Markdown. What is counted is precisely the code points, not
bytes and not on-screen "characters": Cyrillic differs from Latin in bytes but not
in code points.

An external Gist, a description generator and a publication state log are not created and not
needed: all the significant facts are in the PR itself.

The limit is a constraint, not a target size. Write for a person who has not read the chat
and sees only the PR: the description must quickly answer why the change exists, what
exactly changed, how it was checked, what the CI state is and what limitations
remain. Microscopic text is acceptable only for a genuinely small
task; a large task requires a substantive description, but not a retelling of the whole
process, all the files and every operation.

When approaching the limit or exceeding it, compress by meaning:

1. remove repetitions and insignificant work history;
2. merge homogeneous changes and checks;
3. tighten the wording and the technical enumerations.

Do not delete significant architectural decisions, contract changes, check
results, residual risks and unfulfilled guarantees. Do not truncate the text mechanically,
do not move the content into an external document and do not pad the volume artificially. If
completeness cannot be kept within the limit, state the obstacle rather than publishing
a truncated or unreliable result.

The heading and the regular text are in Russian; the exact names of APIs, the command line,
files, classes, commands, reason codes and CI tasks are preserved.

The description is built from the **actual state** of the current work task. Do not copy
the original statement, the agent transcript, the full command log, a temporary plan or
an old state that no longer matches HEAD.

## 2. Mandatory structure

Any substantive PR uses real Markdown second-level headings.
There are exactly five mandatory sections, each with exactly one visible heading, in the following
relative order:

```text
## Цель
## Изменения
## Проверки
## CI
## Ограничения
```

Additional `##` sections are permitted by meaning and may stand between the
mandatory ones; they have no machine schema. Do not replace the structure with one continuous
text, with labels like `Проверки:` or with a single list: the sections are separated
by `##` headings.

A heading counts only as visible: the canonical form `## Название` from
the start of the line (an indent of up to three spaces is allowed), optional closing `#`
are permissible with correct syntax. A heading does not count if it is inside
an HTML comment, a fenced code block, an indented code block or a
block quote — so do not hide sections in markup examples.

### Goal (`## Цель`)

The reason and the expected result: which problem or opportunity the PR closes, why
the change is needed and what observable state must exist after the merge. Usually 1–3
dense sentences.

### Changes (`## Изменения`)

The actual scope and implementation: the affected subsystems and types of artefacts, the boundaries
of the change, the significant engineering decisions and their reasons, the changed execution
flow or contract, the important failure and recovery semantics and
the preserved invariants. Write about the results, not about the sequence of the
agent's actions. Do not turn the section into a
full list of files, but do not limit it to an enumeration of paths without meaning either.

### Checks (`## Проверки`)

Only actually performed checks and their results. For each significant
check it must be clear what exactly it confirms: the command and its result.
Do not present a planned or unavailable check as a performed one — an honest status
"не выполнялось, потому что …" is acceptable and expected.

### CI (`## CI`)

The known state of the checks for the **specific current HEAD**: the exact HEAD
if it is needed to exclude outdated evidence, the mandatory CI tasks and
check contexts and their state. If there is no final result yet, state explicitly `pending` or
`not run`. Do not call a CI from the previous HEAD green and do not transfer the success of an old
revision of the description to a new one.

### Limitations (`## Ограничения`)

Only real limitations, risks, unavailable checks or unfinished work. If
there are no significant limitations, say so in one line ("Существенных ограничений нет")
instead of an artificial list.

## 3. Non-emptiness and placeholders

Every mandatory section must have visible substantive text. Not
counted as content: HTML comments, fenced code blocks, indented code
blocks, whitespace, a horizontal rule and obvious placeholders (`TODO`, `TBD`,
`заполнить`, `уточнить`, `…`). A list item marker by itself is not
content either: a section of nothing but placeholders in a bullet, numbered or
task list is rejected.

A minimum number of words, mandatory digits or a machine-recognisable
format of results is not required. Meaningful formulations like "Существенных ограничений нет" and
an honest status of an unavailable check are accepted. What is checked is the structure and
the non-emptiness, not the truthfulness of the content: the reliability of the facts is confirmed by the reviewer,
not by a linter.

## 4. Additional sections

Add separate `##` sections only when they are genuinely applicable:

- `## Производительность` — the impact on the execution time, the measured scenarios and
  the conclusion;
- `## Безопасность` — the trust boundary, secrets, a separate security check;
- `## Миграция и откат` — compatibility, data migration, the rollback order;
- `## Совместимость` — a change to the external contract, breaking changes;
- `## Проверка в реальной среде` — a manual run that is significantly stronger than
  static checks: the scenario, the observable result, the cleanup of temporary data.

These sections are optional and have no separate machine schema. If there are no facts —
do not create an empty section for the sake of appearance.

The CodeRabbit cumulative report lives in a separate PR comment and **not** in the
description: its format, history and publication belong to
[`../../coderabbit-review/references/review-report.md`](../../coderabbit-review/references/review-report.md).
The five mandatory sections above do not change because of this, and the report is not
moved into them.

## 5. Density and readability

Usually a short paragraph or 2–6 substantive items per section is enough. This is
a guideline, not a quota. For large work a section may be longer, but split continuous
text by meaning.

Prefer short paragraphs, lists for independent facts, tables only for
genuinely tabular data and inline code for paths, commands, SHAs and
identifiers. Do not repeat the same evidence in several sections.

A paragraph of regular text is written as **one physical line**, however long it may be: separate paragraphs are separated by an empty line. The same holds for any continuous prose paragraph, wherever it stands — a top-level paragraph, the continuous text of a list item, and a paragraph inside a block quote or a nested list. Wrapping to the width of the window or the editor is not markup but a hard line break: GitHub glues such lines into a common paragraph, and in a narrow column they break into ragged pieces. A description where a line of regular text continues a paragraph without an empty line between them is considered formatted incorrectly; the line length does not affect this decision, so two short adjacent lines are the same violation as wrapping to the width of the column.

A quoted paragraph obeys the same rule as an unquoted one. A single-line quote is `> one line of prose`; a quote whose prose spans several physical lines is width-wrapped prose, even though every continuation carries its own `>` marker. The `>` markers are structure, not permission to wrap: each quoted paragraph occupies one line after its marker, separate quoted paragraphs are separated by a `>` line, and a quoted list keeps its own item markers and nesting.

**This rule has no exceptions for convenience and is checked before every publication and every update, together with the structure.** A model or editor that formats prose near a fixed width produces this defect by default, so reflow generated prose and verify its formatting before publication instead of trusting it as written. Divide a document into two kinds of line, and the second kind never licenses a width-based break of the first:

- **Prose paragraphs** are one physical line each, at every nesting depth.
- **Structurally necessary lines** keep the lines and indentation their syntax requires: ATX and Setext headings, list item markers and nested list elements, a separate paragraph inside a list item, fenced and indented code, the `>` markers of a block quote, HTML block lines and blank lines. A GFM table row is always one physically whole line.

A violation is determined by the **GFM block structure**, not by a list of prefixes. ATX and Setext headings, lists, tables, fenced blocks, indented code and block quotes are recognised in their context as [GFM: paragraphs](https://github.github.com/gfm/#paragraphs) and [GFM: tables](https://github.github.com/gfm/#tables-extension-) define them, including lazy continuation: an unmarked line that continues a paragraph — including a paragraph inside a block quote or a list item — is still part of that paragraph and is a violation of this rule rather than a new block. The Setext underline turns the current paragraph into a heading. From list items a regular paragraph can interrupt a non-empty item with a bullet list marker or with the initial number 1. Indented code opens outside a regular paragraph. A table opens with a pair of a header and a delimiter with an equal number of cells on the block boundary. Inside an open table, lines with any number of cells are allowed, including one cell without pipes.

A manual line break inside a Markdown paragraph is a soft line break, not a syntactic hard break: it renders as a space and preserves none of the intended structure. A real hard break needs two trailing spaces or a backslash, and neither is a remedy for wrapped prose.

When a paragraph was already published with manual breaks, fix the whole paragraph in one edit and republish; do not patch it line by line. The rule also applies to the preamble before the first mandatory section: the check does not depend on the presence of the current section.

This is a readability rule, not a separate machine schema: the agent checks it by its own parsing when re-reading the file (§ 7).

## 6. Local description source

The owner of this contract is [`pr-lifecycle.md`](pr-lifecycle.md), § 2: the task
artefact directory `.codex/local/pr/<meaningful-identifier>/`, the canonical path `meta/body.md`,
the order of searching for an already existing directory when resuming work, the Git
ignore rule, the check that the file is absent from the index and the mode without a local
working copy are described there and are not duplicated here.

Only the content requirements remain here: the file is formed and
re-read in full before publication, its structure is checked against § 2–3, and a
templating engine, a generator or a description schema are not introduced.

## 7. Checking the description before publication

There is no separate description validator: neither a program nor a special CI task. The form,
the content and the length are checked by the agent on its own before every publication and
update.

The check order:

1. Re-read `meta/body.md` **in full**, not in fragments.
2. Check the structure against § 2–4: the five mandatory sections, each with exactly one
   visible `##` heading, non-emptiness, the absence of placeholders, the absence of nested
   signs of Markdown blocks hiding a section.
3. Check the correspondence to the **actual state** of the task: the description does not
   retell an old state, does not attribute the checks of the previous HEAD to the new one
   and does not present the unavailable as performed.
4. **Check the paragraph block structure against § 5**: every prose paragraph occupies exactly one physical line and no prose paragraph spans multiple physical lines — at the top level, as the continuous text of a list item, and inside a block quote or a nested list. Structurally necessary Markdown lines and indentation (§ 5) are not violations: headings, table rows, list markers, nested elements, separate paragraphs inside a list item, fenced and indented code and block quote markers are exempt; a width-based break of prose is not, and lazy continuation of a wrapped paragraph counts as a wrapped paragraph. This check is mandatory and is repeated after every update, not only at creation; a published description that violates it is a defect to republish, not an accepted state. Fix a violating paragraph as a whole, then repeat the check from step 1.
5. Check the length in Unicode code points after normalising CRLF/CR to LF (§ 1).
   The counting may be done with a standard shell command or a small situational
   helper; a permanent linting subsystem is not created for this.
6. If defects are found, fix the file and repeat the check from the beginning.

Neither this order nor its result proves the truthfulness of the content: the reliability of the
facts is confirmed by the reviewer and the actual state of the repository, not by a form check.

## 8. Updating the description

The description is the living PR description, not text only for the moment of creation.

When the facts change:

1. first update the local description source established per
   [`pr-lifecycle.md`](pr-lifecycle.md), § 2 — the existing `meta/body.md`
   of this task's directory (in the mode without a local working copy — a temporary working
   file, as described there);
2. re-read the full file and check it against § 7;
3. publish it in the way from [`pr-lifecycle.md`](pr-lifecycle.md);
4. re-read the published PR and compare its full description with the local source
   allowing for the permissible normalisation of line endings.

The re-read is a check, not an atomic lock: a parallel writer
is able to change the description between the write and the read. On a divergence do not
overwrite silently and do not consider the publication complete; establish the actual
state and name it.

Updating the description by itself creates a new revision and, if the repository
has checks on PR events, a new run of them. Do not arrange a cycle of "run → edit a
CI line → run". Name the specific HEAD or state explicitly that there is no current
result for the new revision yet.
