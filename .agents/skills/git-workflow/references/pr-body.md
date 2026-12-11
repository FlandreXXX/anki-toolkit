# PR description

This file is the owner of the **substantive structure and editorial contract** of the PR
description. The description source, publication, re-reading, Draft/Ready, merge and
cleanup belong to [`pr-lifecycle.md`](pr-lifecycle.md). The branch, the index and the
commit — to [`publication.md`](publication.md). The cumulative CodeRabbit report is a
separate PR comment owned by
[`../../coderabbit-review/references/review-report.md`](../../coderabbit-review/references/review-report.md).

The form is checked by the local validator `.github/scripts/check_pr_body.py`; the
published body and the optional report comment are checked by the candidate workflow
`Структура PR` and, after bootstrap, by the trusted workflow `Доверенная структура PR`.
The validator checks structure and non-emptiness; it does not prove that the stated
checks, CI results and performance numbers are true.

## 1. Main principle

**The hard limit is 10 000 Unicode code points** after normalising CRLF/CR line endings
to LF, including Markdown. Count precisely the code points, not bytes and not on-screen
"characters": Cyrillic differs from Latin in bytes but not in code points.

The limit is a constraint, not a target size, and there is **no minimum volume and no
fill quota**. The required volume is determined by the original task and the final diff,
not by a model's habit:

- a genuinely small task gets a short description and must not be inflated to look
  thorough;
- a large task gets a substantive description and must not lose significant decisions,
  contract changes, check results or residual risks to save tokens.

Do not create an external Gist, a description generator or a publication log: the
significant facts stay in the PR itself. If completeness cannot fit the limit, compress
by meaning — remove repetitions and insignificant work history, merge homogeneous
changes and checks, tighten the wording — but do not truncate mechanically, do not move
mandatory content into an external document and do not pad the volume.

Write for a reviewer who has not read the chat and sees only the PR. The description is
**self-sufficient**: it must convey the purpose, the observable result, the main
decisions, the checks and the limitations without the original assignment or any private
agent material. Every significant requirement is reflected in the final description, not
necessarily quoted.

The description is built from the **actual state** of the current work task. Do not copy
the original statement, the agent transcript, the full command log, a temporary plan or
an old state that no longer matches HEAD. Do not list the agent's actions instead of the
result: explain what changed and why it matters; a list of files or "improved
architecture" is not an explanation.

The heading and the regular text are in Russian; the exact names of APIs, the command
line, files, classes, commands, reason codes and CI jobs are preserved.

## 2. Mandatory structure

Any substantive PR uses real Markdown second-level headings. There are exactly eight
mandatory sections, each with exactly one visible `##` heading, in the following relative
order:

```text
## Цель
## Область изменений
## Реализация
## Проверки
## Производительность
## CI
## Готовность
## Ограничения
```

| Section | Content |
| --- | --- |
| `Цель` | The problem, why the change is needed, the observable result. |
| `Область изменений` | Affected subsystems, task boundaries and significant out of scope. |
| `Реализация` | Final behaviour, key decisions, changed contracts and significant invariants. |
| `Проверки` | Actually performed checks, their results and covered scenarios. |
| `Производительность` | Applicable measurements and their result, or a justified absence. |
| `CI` | Current HEAD, actual statuses of applicable checks and significant evidence. |
| `Готовность` | Completion of the original task, acceptance criteria, remaining blockers and the PR/review state. |
| `Ограничения` | Untested scenarios, residual risks, or a justified absence of significant limitations. |

Additional `##` and `###` headings are permitted by meaning and may stand between the
mandatory ones; they have no machine schema. Do not replace the structure with one
continuous text, with labels like `Проверки:` or with a single list: the sections are
separated by `##` headings. The CodeRabbit report is not moved into these sections.

A heading counts only as visible: the canonical form `## Название` from the start of the
line (an indent of up to three spaces is allowed), optional closing `#` are permissible
with correct syntax. A heading does not count if it is inside an HTML comment, a fenced
or indented code block, a block quote, a list item or a raw HTML block. The presence of
hidden example text does not make an otherwise valid document invalid.

### 2.1 Section content

- `Цель` — the reason and the expected result: which problem or opportunity the PR
  closes, why the change is needed and what observable state must exist after the
  merge. Usually 1–3 dense sentences.
- `Область изменений` — the actual boundary: affected subsystems, owners and types of
  artefacts, important out of scope when the boundary is not obvious. Do not turn it
  into a full file list.
- `Реализация` — the result: final behaviour, the significant engineering decisions and
  their reasons, the changed execution flow or contract, important failure and recovery
  semantics and the preserved invariants.
- `Проверки` — only actually performed checks and their results. For each significant
  check it must be clear what exactly it confirms: the command and its result. Do not
  present a planned or unavailable check as performed; an honest "не выполнялось,
  потому что …" is expected.
- `Производительность` — per § 3.
- `CI` — the known state for the **specific current HEAD**: the exact HEAD when it is
  needed to exclude outdated evidence, the applicable jobs and check contexts with their
  state and significant evidence. If there is no final result, state explicitly
  `pending` or `not run`; never call a CI from a previous HEAD green.
- `Готовность` — whether the original task is complete, which acceptance criteria are
  met, what blockers remain and the actual PR/review state (Draft/Ready, review,
  whether merge is permitted).
- `Ограничения` — only real limitations, residual risks, unavailable checks or
  unfinished work. If there are none, say so in one line ("Существенных ограничений
  нет") instead of an artificial list.

## 3. Performance

`Производительность` adapts the three-status scheme. Use exactly one `Статус:` line
with one of three values; the value is lowercase. Do not require measurements for a task
without a significant performance effect.

- `Статус: не применимо` — a concrete `Причина:` explaining why the change has no
  significant runtime effect. Do not use it for executable code with a plausible
  performance effect.
- `Статус: не измерено` — `Причина:`, `Диагностика:` and the exact line
  `Доказательство производительности: отсутствует`. Do not present the absence of a
  measurement as a measured result.
- `Статус: измерено` — for every significant scenario state `Сценарий:`, `База:`,
  `Кандидат:`, `Результат:` with a numerical value and a unit, `Вывод:` and
  `Регрессии:`. Several scenarios use one `###` subsection each; a single scenario may
  stay in the section body. The scenarios must be substantially comparable: same
  environment, same inputs, same mode and a recorded program revision. State the
  measured metric, before → after, the delta and the spread when available; do not hide
  a significant regression for compactness.

Use the comparability rules of
[`../../testing/references/benchmarking.md`](../../testing/references/benchmarking.md):
record the environment and inputs, compare repeatable measurements, look at the median,
the spread and the repeatability, and justify a regression threshold. Do not copy a
Rust-specific `benchmark-history report`, full metric tables, raw stdout or every run's
environment into the PR, and do not invent artificial minimum lengths for the section.

The validator checks the formalised fields, exactly one known status, the required
`Причина`/`Диагностика`/evidence line and a numerical result with a unit. It does not
prove that the numbers were obtained or are comparable — that is checked separately
against the actual evidence.

## 4. Editorial contract

### 4.1 Density and readability

Usually a short paragraph or 2–6 substantive items per section is enough. This is a
guideline, not a quota. Split continuous text by meaning; do not repeat the same evidence
in several sections. Keep short paragraphs, lists for independent facts and inline code
for paths, commands, SHAs and identifiers.

Use GFM meaningfully, not as decoration:

- **bold** for key conclusions;
- *italic* for explanations;
- lists for independent facts;
- numbering for sequences and ordered criteria;
- tables for genuinely comparable data;
- inline code for technical literals, including literal `#` and issue-like text;
- short fenced blocks for useful examples;
- links for evidence;
- task lists for acceptance criteria;
- alerts for significant warnings.

Do not require this whole set in every PR and do not use formatting to decorate. The
contract of physical lines and the GFM structure exceptions below is preserved.

### 4.2 Physical lines

A paragraph of regular text is written as **one physical line**, however long it may be:
separate paragraphs are separated by an empty line. Wrapping to the width of the window
or the editor is not markup but a hard line break: GitHub glues such lines into a common
paragraph, and in a narrow column they break into ragged pieces. A description where a
line of regular text continues a paragraph without an empty line between them is
considered formatted incorrectly; the line length does not affect this decision, so two
short adjacent lines are the same violation as wrapping to the width of the column.

A violation is determined by the Markdown block structure, as in
[GFM: paragraphs](https://github.github.com/gfm/#paragraphs) and
[GFM: tables](https://github.github.com/gfm/#tables-extension-). ATX and Setext
headings, lists, tables, fenced blocks, indented code and block quotes are excluded from
this rule when the corresponding block is recognised in its context. The Setext
underline turns the current paragraph into a heading. From list items a regular
paragraph can interrupt a non-empty item only with a bullet list marker or with the
initial number 1. Indented code opens outside a regular paragraph. A table opens with a
pair of a header and a delimiter with an equal number of cells on the block boundary;
inside an open table lines with any number of cells are allowed, including one cell
without pipes. The content of a list, including item continuations and nested blocks, is
exempt from this rule. A run of formalised `Поле: значение` lines in the performance
section is a field block, not a prose paragraph.

The rule also applies to the preamble before the first mandatory section. The validator
checks it with a documented Markdown subset; it does not implement the whole GFM.

### 4.3 Links

Do not use implicit references `#123` or `owner/repo#123` in visible prose. Use `№123`
for iteration numbers, tests and remarks:

```text
Проверка №3 покрывает повторный запуск.
```

Literal technical values belong in code spans: `#123`, `owner/repo#123`. Intentional
cross-references are explicit links with the target verified before publication, for
example `[PR №15](https://github.com/FlandreXXX/anki-toolkit/pull/15)`. A trailing
`#123` inside a URL is a fragment, not an implicit reference.

Do not apply GitHub closing keywords (`Closes`, `Fixes`, `Resolves` and similar) without
the owner's permission to close the Issue; the presence of the permission is established
semantically, not guessed from the text.

### 4.4 Updating the description

The description is a living PR description, not text only for the moment of creation.
When the facts change, rewrite the **affected sections** against the final diff: delete
outdated information, repetitions and insignificant history; merge homogeneous changes.
Do not append a new chronological layer over the old description. Do not replace the
explanation with a file list or with "улучшена архитектура".

## 5. Examples

The examples below describe one change: a cancelled dictionary save no longer loses the
previous record. They are deliberately compact and are not a template with fill quotas.

**Insufficient** — the reviewer cannot understand the result:

```markdown
## Цель
Исправлено.

## Проверки
Тесты прошли.
```

**Bloated** — a transcript and a file list instead of a result:

```markdown
## Цель
Агент проанализировал задачу, открыл `storage.py`, затем `service.py`, запустил
`pytest` три раза, посмотрел логи и решил переписать обработчик отмены. Работа
заняла несколько итераций, ниже полный журнал команд…

## Реализация
Изменены файлы `storage.py`, `service.py`, `test_storage.py`, `test_service.py`,
`CHANGELOG.md`; подробный список строк приведён в приложении…
```

**Quality** — the same change with a self-sufficient result:

```markdown
## Цель
Отмена сохранения словаря не должна оставлять запись в промежуточном состоянии. После отмены пользователь видит прежнюю запись, а повторное сохранение работает.

## Область изменений
Хранилище словаря и операция сохранения; формат файла и CLI не меняются.

## Реализация
Отмена теперь откатывает запись до последней подтверждённой ревизии. Инвариант «индекс и данные согласованы» сохраняется, частично записанный файл удаляется.

## Проверки
`pytest tests/test_dictionary_storage.py` — 12 passed. Новый сценарий №4 воспроизводит отмену на середине записи и проверяет прежнюю запись после неё.

## Производительность
Статус: не применимо
Причина: отмена выполняется только по действию пользователя и не меняет
производительность основного пути сохранения.

## CI
HEAD `0123456`; `Проверки (ubuntu-latest)` и `Проверки (windows-latest)` — success,
`Покрытие` и `Анализ SonarQube Cloud` — success, Quality Gate — passed.

## Готовность
Задача выполнена, критерии приёмки закрыты; PR — Draft, merge не выполнялся.

## Ограничения
Отмена во время сетевого обновления словаря не проверялась: сценарий вне задачи.
```

A safe explicit link and a literal technical value:

```text
[PR №15](https://github.com/FlandreXXX/anki-toolkit/pull/15) объясняет прежний подход.
Литерал `#123` в примере не является ссылкой.
```

## 6. Local description source

The owner of the contract is [`pr-lifecycle.md`](pr-lifecycle.md), § 2: the task
artefact directory `.codex/local/pr/<meaningful-identifier>/`, the canonical path
`meta/body.md`, the order of finding an existing directory when resuming work, the Git
ignore rule, the check that the file is absent from the index and the mode without a
local working copy. Those mechanics are not duplicated here.

Only the content requirements remain here: the file is formed and re-read in full before
publication, its structure is checked against § 2–4, and no templating engine, generator
or description schema is introduced.

## 7. Mandatory validation before and after publication

The local validator is a **predicate of writing**, not an optional formality.

```bash
python3 .github/scripts/check_pr_body.py --body-file <path-to-body.md>
```

Exit codes: `0` — valid, `1` — contract violation, `2` — validation not performed
(unreadable file, wrong encoding, missing event object). Publication is forbidden on `1`
and `2`.

Order:

1. **Proofread first.** Check the whole file against the task requirements, the final
   diff and the evidence: remove substantive and stylistic defects, outdated facts,
   repetitions and false claims. Formatting success does not prove the quality of the
   content.
2. Run the validator over the **exact payload** that will be published, after the
   proofreading. Any edit after this run invalidates the result: run it again on the
   edited file.
3. Publish the description as described in [`pr-lifecycle.md`](pr-lifecycle.md), § 3–4.
4. Re-read the published body, write the published payload to a temporary file, compare
   it with the local source (allowing CRLF/CR → LF and a trailing newline) and run the
   validator again over the published payload.
5. If a defect appears, fix it, proofread the changed sections, re-run the validator and
   publish again from step 3.

The re-read is a check, not an atomic lock: a parallel writer can change the description
between write and read. On a divergence do not overwrite silently and do not consider
the publication complete.

When the validator itself changes in the PR, validate the candidate and, when the trusted
workflow is already deployed in the base, the applicable base contract as well; an
incompatibility is resolved explicitly, not by disabling the trusted check. When the task
is performed without a checkout, run the exact sources in an available isolated
environment. If validation cannot be performed, publication is blocked: a manual review
does not replace the validator.

The candidate workflow checks the published body and the optional report with the PR's
code; the trusted workflow uses only the exact base SHA. A green form check does not prove
the truthfulness of the content: reliability is confirmed by the reviewer, the actual
repository state and separate evidence.

## 8. Updating the published description

When the facts change:

1. update the local description source established per
   [`pr-lifecycle.md`](pr-lifecycle.md), § 2 — the existing `meta/body.md` of this
   task's directory (in the mode without a local working copy — a temporary working
   file, as described there);
2. rewrite the affected sections against § 4.4, re-read the full file, proofread it and
   run the validator from § 7;
3. publish it in the way from [`pr-lifecycle.md`](pr-lifecycle.md);
4. re-read the published PR, compare its full description with the local source and
   re-run the validator over the published payload.

Updating the description by itself creates a new revision and, if the repository has
checks on PR events, a new run of them. After the final edit wait for the applicable
checks triggered by the edit, but do not arrange a cycle of "run → edit a CI line → run".
If the HEAD and the significant facts did not change, finish by re-reading and the actual
statuses, without an edit → run → edit loop.
