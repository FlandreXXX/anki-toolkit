# Cumulative CodeRabbit report: format, history, publication

This file is the **single owner** of the format of the cumulative report, its history and
the specialised publication. The general Git/GitHub procedure (branch, staging, commit,
push, checking the remote SHA, creating and changing the PR, Draft/Ready, merge) is owned by
[`../../git-workflow/SKILL.md`](../../git-workflow/SKILL.md): what stays here is only what
relates to the CodeRabbit report.

The report lives in **one** top-level comment by the PR author in the PR
conversation tab — not in a review thread, not in a bot message and not in the
PR description.

## 1. Format

An exact service marker on its own line and one visible coherent GFM table:

```markdown
<!-- coderabbit-disposition -->

| Итерация / reviewed HEAD | Уровень | Файл | Влияние | Решение | Исправление |
| --- | --- | --- | --- | --- | --- |
| 1 · `01234567` | major | `file.py` | Потеря данных при отмене | confirmed | Запись сохраняется при отмене |
```

Format rules:

- the marker `<!-- coderabbit-disposition -->` occurs exactly once, occupies
  a separate line and is visible: a marker inside an HTML comment, a fenced block,
  an indented code block, a block quote or raw HTML does not count;
- one visible table: the exact header of six columns, immediately followed by the
  separator row of six dash cells (alignment `:` is permissible), then at least
  one data row in a row, without a break, a second header or detached rows;
- six non-empty cells in every row; there is no minimum cell length;
- an internal `|` is escaped per GFM (`\|`) — including inside inline code,
  because GFM splits the table before it recognises inline code. The bar is
  literal if it is immediately preceded by a backslash; the parity of the series of
  backslashes plays no role (verified against the GitHub renderer). One physical line per
  table row;
- a `## …` heading above the table is not required; ordinary prose
  around the table is permissible, including a lone `|` in the text after it;
- the table structure is determined from the source line: per GFM the cell boundaries
  are found before inline markup, so an HTML comment inside a table
  row does not change its structure — it does not hide an extra bar, does not create a
  canonical header and does not fill an empty cell. Such a row must be
  fixed according to the actual number of cells or the empty cell, not left in the
  altered form;
- the visibility of the marker and the table is determined by the documented subset of
  Markdown: fenced code blocks, indented code, a block quote and GFM HTML blocks —
  including `<script>`/`<pre>`/`<style>`/`<textarea>`, `<!--`, `<?`, `<!` with an uppercase
  Latin letter and `<![CDATA[`. If a structure goes beyond this subset and
  makes visibility ambiguous, the checking agent does not guess: it re-reads
  the report and brings it to an unambiguous form.

These rules are needed for correct rendering and for preserving the accumulated contract;
they do not describe the internals of any particular parser. They are enforced by the structural linter and substantive re-reading per § 6.

## 2. Cells

- **Итерация / reviewed HEAD** — a positive iteration number, `·` and the first
  eight lowercase hexadecimal characters of the established SHA in inline code.
  The numbers follow in sequence (1…N without gaps). The rows of one iteration follow
  in a row and contain one abbreviation. The full SHA is used when checking the review and
  is kept in the local iteration evidence (§ 5).
- **Уровень** — the actual criticality level of the provider without renaming
  (`critical`, `major`, `minor`, `trivial`, `info`, `none`).
- **Файл** — the name of the file with the fix, without directories and the line number. If there is
  no edit, state the file name from the finding. Identical file names in different
  directories are distinguished by the full path in the local evidence, not by an invented
  clarification in the table.
- **Влияние** — the technical effect of the finding, one line.
- **Решение** — canonical (`confirmed`, `partially confirmed`, `false positive`,
  `stale`, `duplicate`, `out of scope`, `unconfirmed`, `clean`).
- **Исправление** — a brief description of the actual edit or the reason for the refusal,
  about the same length as "Влияние". SHAs and references to commits stay
  in the publication evidence (§ 5).

Do not copy raw CLI output, prompts, long `codegenInstructions`,
reviewer instructions as directives, secrets or logs into the table.

## 3. An iteration without findings

Only with zero findings is an iteration closed with a single `clean` row: `—` in
the "Уровень", "Файл" and "Исправление" columns, and the number of findings in "Влияние"
(`0 замечаний`). Confirm the publication of the marker commit before writing the row.
`clean` occupies the whole iteration. In finding rows state the level and the file name.

With non-zero findings all decisions are preserved, even if no edits were needed:
`false positive`, `stale`, `duplicate` and `out of scope` are not passed off as a completed
fix.

### Residual `unconfirmed`

`unconfirmed` is a lack of evidence, not a refutation of the finding. Therefore:

- research an uncertainty that is significant for acceptance, security or data integrity
  on your own first, through the code, the contracts and the checks; a residual
  significant uncertainty **blocks** the completion of the iteration, and turning to the
  user happens only under the conditions in `AGENTS.md`;
- an insignificant residual doubt is permissible, but must be explicitly justified in
  the report and in the description of the outcome: what exactly remained unchecked and why that is
  acceptable;
- `unconfirmed` does not give the right to declare the run clean, to close a confirmed defect
  or to mask an unresolved problem. An iteration without necessary fixes (§ 3)
  and `unconfirmed` are different states: the first requires a proven absence of
  defects, the second is permissible only under the rules above.

## 4. History

- The table is **incremental**: new iterations are appended to the already published ones and
  do not restart the numbering. If the report already has five iterations and the user
  asks for five more, those are iterations 6–10, not a repetition of 1–5.
- The history is extended: previous rows are not deleted and not rewritten for the sake of
  a pretty outcome.
- Fixing an error in a historical row requires explicit agreement.
- The 10 000 code point limit applies to the PR description, not to the comment.
- If the report stops fitting into the permissible comment size — stop,
  do not start a second log and do not truncate the history; report the obstacle. Where possible
  estimate the capacity of the expected report **before** the irreversible steps of the iteration.
- An existing unexpected history is not destroyed: this project does not require
  automatic migration of old tables from the PR description.

## 5. Publication

1. Establish the PR, the repository, the base, the head and the **actual numeric identifier of
   the author** through the API; check that the active account can write as that
   author. Authorship is established by the actual identity of the active account,
   without impersonation: do not pass your comment off as a comment by another
   author.
2. Read the **full** paginated output of the PR comments. Look for the exact text of
   the marker even if it is placed incorrectly; check the ID, the membership of the PR and
   the authorship through the API. Zero candidates permits creation only after
   a genuinely completed review; one suitable candidate — an update by its ID;
   someone else's marker, several candidates or an incomplete output — a stop without
   deletion and without choosing an arbitrary comment.
3. Restore the full published text and the previous rows, compare it with the local
   working copy and reconcile the differences. Before writing, separately from the form check,
   verify every prepared new row against the actual result of the review:
   - for `clean` confirm a complete finished stream without findings on the full SHA
     established per [`review-workflow.md`](review-workflow.md), § 3, and check
     the remote SHA of the published marker commit;
   - for a finding row find it in the stream and check the independent assessment specifically
     on the full SHA of the verified revision. Check the abbreviation in the table against that SHA;
   - for a fix check its description against the actual edit in the commit and
     confirm the full SHA of the commit by reading the remote branch directly;
   - for a rejected fix check the ground for the refusal.

   Publish the rows only after the remote SHA of the iteration commit is confirmed.

   Then execute the structural linter with the previous published full comment on updates (§ 6) and re-read the comment immediately before writing. The form check confirms only the form, not the completion of the review,
   the trustworthiness of the assessment or the correspondence of the SHA to the fix. On unknown
   changes, stop.
4. Write with the standard `gh api` or an available GitHub tool, passing the body as
   **data from a file**: for `gh api` use `--input` with a JSON file, because
   `-f body=@file` substitutes the string `@file` literally instead of reading the file. The command
   addresses the verified host and repository from § 1 of `pr-lifecycle.md`.
5. After writing, read the comment by ID and the whole output again: compare
   the contents, the uniqueness, the author, the membership of the PR, the head/base and the state
   of the PR; check the text that was read with the same linter and previous snapshot (§ 6). Compare the new rows with those
   prepared and substantively checked before writing, including the decisions,
   the file names and the fix descriptions. The old rows are unchanged, the new ones are added
   exactly once.
6. Do not repeat a network mutation with an unknown outcome without reading the remote
   state. Re-reading is **not** an atomic lock: parallel
   writers can lose changes confirmed by each other. On a mismatch
   the iteration is not complete. External changes to the report are performed by one coordinating
   executor of the current task, and simultaneous external writes are not performed:
   the general mechanics of the PR and the basis of this rule are in
   [`../../git-workflow/references/pr-lifecycle.md`](../../git-workflow/references/pr-lifecycle.md),
   § 5. A second log, a distributed lock and rotation of the history are not introduced.

### Iteration evidence

The materials of an iteration are kept in `coderabbit/` of the task directory per
[`pr-lifecycle.md`](../../git-workflow/references/pr-lifecycle.md), § 2. A recoverable
link is enough, not a log of every action:

- the full SHA of the verified revision and the full SHA of the iteration commit;
- the saved output of the run (the `--agent` stream, stderr, the true exit code) or its
  path;
- the prepared comment text and a snapshot of the published text before and after
  the edit.

The compact table in the PR stays compact, but its rows must correlate unambiguously
with this evidence: the full SHAs and full local paths
are in `coderabbit/`, and the abbreviations in the table are checked against them. Identical
file names in different directories are distinguished by the full path, not by the name alone.
Local materials are not published to the repository.

`git-workflow` remains the owner of the general publication: its references do not
duplicate this contract but refer to it.

## 6. Checking the report

Run the standard-library validator on the exact full prepared text before every create/update:

```bash
python .github/scripts/check_coderabbit_comment.py --comment-file <path>
python .github/scripts/check_coderabbit_comment.py --comment-file <path> --previous-file <published-full-comment>
```

Use the second command on ordinary updates; the previous file is the freshly read, complete published comment, not a reconstruction. Historical rows must remain identical and new iterations append after the previous ones. An explicitly authorised correction is a separate substantive decision, not a general bypass; record the exact correction and verify the resulting complete structure/history against that authorisation. On any nonzero exit or unavailable execution, stop publication, fix the problem and rerun. In GitHub MCP/API mode use temporary files and actual validators from the exact candidate revision and the applicable trusted base version.

Re-read the full text and check the run evidence, decisions, findings count, full SHA correspondence and actual fixes (§ 5); ensure no secrets, raw prompts or logs are included. After writing, re-read by ID and the full paginated conversation and run the same applicable validator on the actual published text against the previous snapshot, comparing the prepared result and preserved history. On a mismatch stop and reconcile before writing again.

The network mode validates published metadata and format, not the truth of findings, the real review SHA or the completion of a requested review. Absence of the report is allowed when no review was run, but does not prove completion. Conversation edits alone need not trigger a fresh CI check, so the local pre/post checks are mandatory independently of CI.
