# PR lifecycle: description, Draft/Ready, merge, conflicts, cleanup

This file owns the order of actions after a confirmed commit publication.
The contract and scope are set by `SKILL.md`; the postcondition of push is described in
[`publication.md`](publication.md); the structure of the description is in [`pr-body.md`](pr-body.md).

## 1. PR identity

An ordinary independent repository task has **one** PR. That one PR may however carry
several independent tasks: an open Draft, a matching branch and artefact directory, and a
matching PR number do not by themselves prove that a new task continues the previous one. The unit
of versioning is an independent task, not a PR (`AGENTS.md`, section "Versioning").

A new independent task in an already open PR is a normal state, not an exception: it
receives its **own** version bump based on its actual result. The sign of a
new task is the closure of the previous one (its result was delivered by a final report), not the content
of the changes and not who introduced the defect being fixed. Do not cancel the bump with the argument "it is the same
PR" or "it is an iteration": the version belongs to the task, not to the PR.

1. Establish the current repository, the expected base and head, including the repository
   of the head owner. List the open PRs by base/head through the GitHub API/connector
   or
   `gh pr list --repo <owner/name> --base <base> --head <head> --limit <sufficient limit> --json number,baseRefName,headRefName,headRepository,headRepositoryOwner`.
   Check the completeness of the output and the actual repository/base/head of every candidate:
   identical branch names in different forks do not prove identity. `gh pr view`
   without a number shows one PR of the branch and does not prove uniqueness.
2. Choosing an existing PR requires exactly one match. If the
   output is incomplete or ambiguous, check pagination, metadata,
   the task context and alternative ways of reading GitHub on your own. Until the target is proven,
   do not perform a modifying operation, do not guess and do not switch to another PR.
   If the absence of a PR is confirmed, act under item 3 if the assignment includes
   creating the missing PR; for an assignment on an existing PR apply
   the conditions for addressing the owner from `AGENTS.md`.
   With a single confirmed match, re-read the PR by number and use
   it for further operations.
3. For a separate operation of creating a new PR, the absence of matches is first
   established by a complete output; do not create a duplicate for the same pair. For now,
   do not create the PR: first prepare and check the description in the order below. A missing
   PR is a permissible state of preparing a new PR.

Do not create a new PR only because the next phase of the same working
task has started, and do not switch to another PR. A separate independent task may
continue in the same PR: what matters is not the fact that a new task has started but
the existence of an already open PR for the same base/head pair.

### Binding modifying commands to a verified target

Every modifying `gh` command that changes an **existing** PR is executed
only with an explicitly specified repository and PR number: `--repo <owner/name>` (or
the full PR URL) and the number from § 1. A bare PR
number without a repository is permissible only when the working copy has been proven
to belong to that repository, and `gh` cannot choose another one by its default;
in all other cases the target is specified explicitly.

Creating a missing PR is an exception: there is no number yet, so `gh pr create`
is executed with explicitly specified `--repo <owner/name>`, `--base` and `--head` after
§ 1 has established the absence of a PR for that pair. The created PR is then
re-read by number (§ 5), and that number is used for further
modifying commands.

For commands that change remote state, the host and the repository are equally significant:
`gh` has its own default (including for GitHub Enterprise), so verify the actual host
(`gh auth status`, `--hostname` where it is supported) against the expected one,
and do not rely on the current CLI configuration. If the host, the repository
or the number cannot be established unambiguously, investigate them under the shared
rule of `AGENTS.md`. Until the target is confirmed, do not execute a modifying
command by default; address the owner only when the permissible ways are exhausted
or an owner decision is needed.

## 2. Local task artefacts and the source of the PR description

One independent published task uses one meaningful directory and one working
branch; several independent tasks in one PR use its shared working branch, its
artefact directory and one canonical source of the description. A continuation of the same PR uses
the previous directory: a second task does not create its own `meta/body.md`.
The artefacts are located inside the root of the working copy of the task owner, and not
relative to an arbitrary current directory:

```text
.codex/local/pr/<meaningful-identifier>/
├── meta/body.md
├── scripts/
├── coderabbit/
├── reports/
└── worktrees/
```

The shared contract of the area is `AGENTS.md`, section "Local workspace"; here
it is made specific for a published task.

`<meaningful-identifier>` is a short meaningful identifier of the current working
task in English, not a PR number, SHA or stage number. The content describes
the actual state of the task and does not store temporary identifiers, a one-off plan
or a transcript.

`meta/` stores the source of the description and only the necessary metainformation that allows
finding the connection with the task; `scripts/` holds temporary helpers; `coderabbit/` holds the materials
of CodeRabbit iterations; `reports/` holds reports, notes and evidence, including
test evidence; `worktrees/` is a nominal category for future permitted isolated
working trees and temporary test repositories. Create only the categories
in use, without a mandatory manifest or empty files. For a linked worktree
explicitly establish and pass to the executor the artefact root of the main task: one PR
does not get parallel sources of the description. Another repository and its test
PRs have their own directories in the corresponding working copies.

Helpers may prepare inputs, reproduce errors, call the code under test and
compare results with an independent reference. They do not replace the product, the linter,
a mandatory check or the work of the agent and do not correct the output of a defective implementation
for the sake of success. Permanent product logic and the logic of its tests belongs to tracked
files, not to a local helper.

The only source of the PR description is `meta/body.md` of that directory. Do not publish
local artefacts and do not store secrets in them. A new independent task in an already
open PR extends the same description with the result and version information, without creating
a second `meta/body.md` and without deleting information about previous tasks.

Rules:

- this type of artefact is covered by the ignore rule of `.gitignore`; the rule must
  be minimally sufficient and must not hide tracked files (`AGENTS.md`,
  `.agents/skills/**`);
- the path is actually ignored and not tracked — this is verified by fact
  (`git check-ignore -v <path>`, `git ls-files <path>`), not by assumption;
- no generator, schema or template engine for the description is introduced: a Markdown file
  is enough;
- the file is fully formed and **re-read** before publication;
- the file is kept at least until a confirmed re-reading of the published PR
  and is not deleted while the result of the operation is unknown.

### Finding the directory when resuming work

Resuming a known task in a new session starts with finding an already
existing directory, not with creating a new name. The order:

1. Establish the known connection of the task with the PR and the branch under § 1 and from the actual
   metainformation that the session already has: the path passed by the user,
   an explicitly named identifier, the PR number, the branch name. A similar directory name
   does not prove identity and is not a basis for the choice.
2. Find the candidates in `.codex/local/pr/` of the main working copy and check for
   each of them the actual correspondence: the presence of `meta/body.md`, the correspondence of the description with
   the published PR under § 5, known records about the same branch or PR.
3. One confirmed directory is reused in full; a new directory for the same
   task is not created.
4. The absence of a directory is established before restoration or creation: under
   `.codex/local/pr/` there is no candidate whose content confirms the connection with this
   task. An empty directory or one unrelated to the task is not an absence
   until it has been investigated.
5. If the ownership is unclear or there are several incompatible candidates, continue
   the permitted comparison of the context, the full PR description and the metadata. Do not create
   a second source of the description and do not overwrite either of them until the
   ownership is confirmed. With an unresolvable discrepancy, report which directories were found
   and how each of them is connected with the task; address the owner under the conditions of `AGENTS.md`.

A linked worktree uses the artefact directory of the main working copy: it is
given the artefact root of the task, and it does not create its own `meta/body.md`.
If the check and the change are performed in a linked tree, it writes reports,
scripts and working files into the passed directory, and the source of the description remains
in a single copy.

Restoring the directory does not create a manifest, a registry, a database or a separate CLI:
the source of the connection is the artefacts themselves, the metainformation of the task and the actual
state of the PR.

### Restoring the source for an existing PR

A local ignored file is a working source, but a published PR cannot be
reconstructed from memory, from the statement of the task or from a brief report.

First check for an already existing local source; do not create a new
file from the PR over an unmatched local source.

If the PR already exists and there is no local source of the description, or the current working
copy has not yet proven its correspondence with the published description:

1. read the **full** current description of the remote PR;
2. create the missing local `.codex/local/pr/<meaningful-identifier>/meta/body.md`
   from that description without losing existing sections, tables and text;
3. re-read the local file and only after that make a new change.

If the local file exists but differs from the remote PR, and it is unknown
which side is newer, do not overwrite either side automatically: compare them and
explicitly reconcile the differences. For already published state the remote description is
the basis of restoration, not a reason to overwrite proven local changes.

The title, base and head are not stored in the description file: verify them separately against the arguments of
the call and the actual state under § 1.

### Work without a local working copy

If the task is explicitly performed **only through the GitHub MCP/API**, without an available
local working copy and `gh`, save the original Markdown in a temporary working
file of the agent environment (not in Git) and check it by the method from § 3. The connector is
a transport, not a second owner of the format and not a permission to bypass the description check and
the re-reading. When publishing through the API, pass the verified full value and
always re-read the published description back. If the check cannot be performed,
honestly name it an obstacle and do not declare the PR compliant with the
contract.

The form check is executable: run the exact `.github/scripts/check_pr_body.py` sources from
the repository over the exact payload. Without a checkout, run those sources in an
available isolated environment. If the validator cannot be executed, publication is
blocked; a manual read does not replace it.

## 3. Order of publishing the description

For every substantive manual PR, follow one order both for a new and for an
existing PR:

1. Establish the repository, base, head and the presence of a PR; do not create a second one.
2. Prepare the local description. For an existing PR, first restore it under § 2.
3. Re-read the full file, proofread it against the task, the final diff and the evidence,
   and check it against [`pr-body.md`](pr-body.md), § 7 — structure, content,
   correspondence with the actual state and length.
4. Run `python3 .github/scripts/check_pr_body.py --body-file <path>` over the exact
   payload and require exit code `0`. An edit after this run invalidates the result.
5. Create the missing PR or update the existing one (§ 4).
6. Read the PR back (§ 5), compare its full description with the local file and run the
   validator again over the published payload.

## 4. Creation and editing

A new PR is created as a **Draft** by default and remains a Draft until the final review
by the user. Moving to Ready is a separate power (§ 6), not a consequence of
the work being complete.

```bash
gh pr create --repo <owner/name> --draft --base <base> --head <head> --title <title> --body-file <path>
gh pr edit <number> --repo <owner/name> --title <title> --body-file <path>
```

`<head>` is the source branch in the form that `gh pr create` understands: the branch name
if it is in the target repository, or `<owner>:<branch>` with the fork owner
if the task branch is in a fork (§ 1). A bare branch name in that case does not
indicate the fork.

The `gh` interface depends on the version: check the flags and the ways to pass the description against the
output of `gh pr create --help` / `gh pr edit --help` of the actually installed version, and
not from memory. Do not rely on interactive prompts: the description is passed as a file.

A successful local validator run over the exact payload, after the substantive
proofreading, is a precondition of creating or editing the description. An edit after the
run invalidates it; run the validator again before writing. Editing the validator in the
PR requires validating the candidate and, when the trusted workflow is already deployed,
the applicable base contract.

When working through the local `gh`, the description is published only as a file. The built-in
`--body`, `--body-file -` with stdin and a heredoc directly in the provider call are
forbidden: they break the connection between the verified local file and the published
description. In the GitHub MCP/API mode without a local `gh`, passing the
verified full description through a structured API parameter with a mandatory
re-reading is permissible, as described in § 2. Neither path bypasses the description check
and neither cancels the exact SHA comparison.

## 5. Re-reading the published PR

After creating or every change of the PR (`gh` or GitHub MCP/API), re-read
the published PR and check:

```text
repository
base
head
Draft/Ready state
title
full description
```

Compare the published description with the local file taking into account the permissible normalisation
of line endings (CRLF/CR → LF, the trailing newline). Any other discrepancies
mean that the PR does not correspond to the local source, and they must be eliminated,
not ignored.

Write the re-read published body to a temporary file and run the same validator over it.
Exit code `0` is required; a non-zero code means the publication is not complete. Do not
reuse the pre-publication result for a changed payload.

Separately check that the published head is exactly the expected HEAD of the current
working task, and not an outdated state.

Re-reading is a **check, not a lock**. Consecutive reads are not
an atomic operation: a parallel writer can change the description,
a comment or the head between your write and the read, and two executors can
lose changes confirmed by each other. Hence:

- the PR description and the cumulative comment are published by one coordinating executor
  of the current task; in explicitly parallel work external writes are not performed
  simultaneously;
- before writing, re-read the current state, and after writing compare it with
  the expected one; on an unexpected change stop and name the discrepancy;
- do not promise the impossibility of an external concurrent write and do not introduce a distributed
  locking service: detection and stopping are enough.

The cumulative CodeRabbit comment is a separate object: its format, history and
specialised publication belong to
[`../../coderabbit-review/references/review-report.md`](../../coderabbit-review/references/review-report.md).
Here the general mechanics of the PR remain; this procedure does not replace and does not duplicate
the reading and updating of that comment. The historical tables of the report are preserved:
a new row extends the previous ones rather than replacing them, because the accumulated history
remains evidence of previous verified revisions.

If the result of the operation of creating or changing the PR is unknown, first establish
the actual remote state and the PR number; do not repeat the creation blindly
([`publication.md`](publication.md), § 7).

## 6. Ready

The Draft is moved to Ready **only on a separate current explicit instruction
of the user** for a specific PR. The completion of the work, a previously agreed plan,
a successful push and a green CI do not give such an instruction; there is no shared agreed contract
of the task that replaces it (`AGENTS.md`, section "Git and publication").

```bash
gh pr ready <number> --repo <owner/name>
```

## 7. Merge

```text
successful push ≠ permission to merge
green CI ≠ permission to merge
created Draft PR ≠ permission to merge
```

Merge is performed **only** after a separate current explicit command of the user
for a specific PR. A permission given earlier and relating to another state of
the working task is not reused.

Before merge, check anew:

- the repository, base/head and the exact current HEAD of the PR (see the interface of the installed
  version of `gh` in `gh pr view --help`);
- the currency of the mandatory checks and the review relative to the **current** HEAD:
  after any change of HEAD, previous evidence is considered outdated;
- the applicable completion checks of § 11: the current HEAD, the individual jobs and
  check runs and the actual SonarCloud Quality Gate, not a general conclusion; a missing
  required context, a skipped or cancelled job and an error are not success;
- that the merge does not bypass the checks: `--admin` and any mechanisms of forced
  merging are forbidden; auto-merge requires the same separate permission, and a pending
  auto-merge is **not** considered a completed merge.

Choose a safe merge method that agrees with the actual policy of the
repository. Do not pin squash rigidly: verify against the actual state
of the repository and the interface of the installed `gh` (`gh pr merge --help`).

Checking HEAD immediately before merge does not exclude a change between the check and
the merge. A binding to the verified revision is needed: if the installed version of `gh`
supports `--match-head-commit <sha>` (present in `gh` 2.x — verify by
`gh pr merge --help`), pass the SHA of the HEAD that you checked.

The absence of this capability in a particular interface does not prove the impossibility of
the operation itself: first establish on your own whether there is an available and permitted
documented interface with an equivalent server-side check of the expected HEAD
(for example, the corresponding GitHub API or an available connector). Do not demand
a particular tool without checking its actual capabilities, powers and
limitations. The general routing of interfaces is [`../SKILL.md`](../SKILL.md),
§ "Standard tools".

Keep a strict guarantee: the operation must be bound to the revision of the PR
for which the necessary conditions were checked. The sequence "read HEAD, then
perform a merge without binding" is not such a guarantee: the branch may change
between the actions.

If no permissible way provides this guarantee, the merge is not performed.
Name the limitation and the actually available result; a question to the owner is permissible
only when there is a specific decision whose answer can help
continuation (for example, a change to the agreed mode or powers). Do not
weaken branch protection, the requirements for the currency of checks and reviews, and do not bypass them
with an administrator mode; do not switch the PR, base and head arbitrarily.

After merge, read the actual final status of the PR (`merged`) and the merge SHA: the
exit code of the command itself does not confirm the remote result. Then proceed to
cleanup (§ 9).

## 8. Advancing base and conflicts

If the base has advanced or a conflict has arisen:

1. Establish the common ancestor and the actual change of both sides (`git merge-base`,
   the diff of each side) before any edits.
2. Resolve the conflict by meaning: the whole-file strategies `ours`/`theirs` and the general choice
   of "your own" side are not applied as a mechanical technique. Someone else's changes are not
   deleted.
3. A generated or derived file that has an owner source is
   recreated from the source rather than edited by hand.
4. The published branch is updated by merging the current base, without force and without
   rewriting history; rebase is permissible only for history not yet published.
5. After the resolution, check the absence of unmerged paths and unfinished
   merge/rebase, as well as the origin of the new base and the resulting diff.
6. After a change of HEAD, consider the previous CI and review results outdated
   relative to the new commit and check the state anew: first update the local
   description file, then publish and re-read it (§ 3–5).
7. Do not force-push the published branch merely for convenience.

## 9. Cleanup after merge

After a **confirmed** merge, the usual cleanup of your own working
task is permissible. Keep `meta/`, reports, notes and useful scripts; do not delete the whole
directory automatically. Clean up your own completed experiments, caches and working
trees only after preserving the evidence and checking the required state.
Delete a registered worktree with the standard `git worktree remove` without force;
do not delete unknown, dirty or unsaved-result ones. Other
destructive actions require the corresponding powers.

Deleting a remote branch requires a precondition fulfilled **immediately before the
deletion**:

1. the fact of the merge of the specific PR is confirmed by reading its state (`merged`), not by
   the exit code of the merge command;
2. the state of the working branch that was merged is established: the confirmed HEAD
   of that branch at the moment of merge (the one the PR contained) and the corresponding
   remote SHA;
3. immediately before the deletion, the actual SHA of the corresponding
   remote reference is read — by the same reading of the remote state as in
   [`publication.md`](publication.md), § 6.

Only one of the two is permitted:

- the reference is already absent — a repeated deletion is not required, this is not an error;
- the actual SHA matches the confirmed state of the merged PR — the branch
  is deleted.

If the SHA has changed, the ownership and the preservation of the result are not proven: **do not
delete the branch**, leave it and report the cause. The requirement of equality of the SHA of the working
commit and the merge SHA is not imposed: with squash-merge and rebase they legitimately
differ, so the state of the working branch is compared with its own
confirmed HEAD, not with the merge SHA.

The race between reading the reference and the deletion is taken into account: use a deletion with a check
of the expected state if the available tool supports it and the operation fits into the current
powers (for example `git push --delete` with
`--force-with-lease=<branch>:<expected-SHA>` for deleting the reference by the expected
value). If there is no support, automatic deletion is unsafe and is not
performed: leave the branch and report the limitation.

Limitations:

- delete a branch only after the result has been proven preserved: a local one —
  through `git branch -d`, a remote one — only under the precondition above;
- do not delete someone else's work and someone else's artefacts;
- if squash-merge prevents `git branch -d`, leave the branch and report the limitation:
  an automatic transition to `-D` and forced deletion is forbidden;
- cleanup is not part of the automatic lifecycle: it is performed after a
  confirmed merge, and not instead of the checks;
- rewriting published history and forced local cleanup are
  forbidden here as well. This clarification of the procedure is not a permission to perform
  real merge or branch deletion operations without a separate command.

## 10. Completed state of the working task

```text
the commit is published and the remote SHA is confirmed
the PR exists in a single copy for the current working branch
the PR was re-read after the last change and corresponds to the local description file
the published body passed the local validator over the exact published payload
the applicable checks for the current HEAD are successful per § 11
the Draft/Ready state corresponds to the expected one
merge is not performed until there is a separate current explicit command
```

Until a separate permission for merge and for Ready, the final result of an ordinary task is
a verified Draft PR. The result is passed to the user for review; Ready and merge
remain with the user.

## 11. Publication checks and completion of CI

This section owns the CI predicate of an ordinary task with publication. The exact
commands, jobs and contexts are owned by the workflow files; the mandatory contexts are
owned by the active ruleset and are read from it, not from this summary.

### 11.1 Publication workflows

- `Структура PR` (`.github/workflows/pr-body.yml`, `pull_request`) checks the published
  body and the optional cumulative report with the **candidate** code on `opened`,
  `edited`, `synchronize`, `reopened` and `ready_for_review`. It is a candidate check and
  not independent evidence: the candidate can change the validator.
- `Доверенная структура PR` (`.github/workflows/pr-body-trusted.yml`,
  `pull_request_target`) checks the same published objects with only the exact base SHA
  for PRs targeting the default branch. For other targets only the candidate check applies.
  It does not fetch or execute head code, head artefacts, imports or caches; its token is
  read-only and is not persisted. A validator changed in the PR affects this check only
  after merge.
- The linter regressions in `.github/scripts/test_*.py` run in the `checks` job on Linux;
  they do not depend on macOS or on the product E2E.
- There is no `issue_comment` workflow. Changing only a comment does not guarantee a new
  CI run, so a report is validated before and after writing by the local validator
  ([`review-report.md`](../../coderabbit-review/references/review-report.md), § 5–6).

### 11.2 Bootstrap of the trusted workflow

Until the trusted workflow is merged into the base, GitHub does not take it from the PR:
the first PR can run only the candidate check. This is a deployment boundary, not a
successful trusted run. The order is: validate the candidate and the trusted boundary by
regressions, merge the workflow, then confirm the trusted check on a subsequent PR. Do not
change the ruleset as part of this bootstrap. When the trusted workflow is deployed,
future contract changes must satisfy both the active base and the candidate; an
incompatibility is resolved explicitly, not by disabling the trusted check.

### 11.3 Completion predicate

For an ordinary task with publication, completion requires a confirmed current HEAD and
successful **applicable** CI checks:

- a confirmed remote HEAD matching the local HEAD and the PR head;
- on the current configuration: `Проверки (ubuntu-latest)`, `Проверки (windows-latest)`,
  `Покрытие`, `Анализ SonarQube Cloud`, the actual SonarCloud Quality Gate check run and
  the applicable publication checks (`Структура PR`; `Доверенная структура PR` after
  bootstrap);
- the individual jobs and check runs and the active ruleset are checked, not a general
  conclusion; a missing mandatory context, a skipped or cancelled check and an error are
  not success.

**There are no active macOS jobs.** Both matrices (`checks` and `desktop`) temporarily contain
only `ubuntu-latest` and `windows-latest`: macOS is excluded from them because of the
instability of GitHub Actions runners. Only the active platforms take part in waiting and
in the blocking predicate. Do not weaken the ruleset or other checks, do not hide or
misstate available results, and do not ignore a confirmed defect of the changed code.
Returning macOS to the matrices requires a separate owner decision after runner stability
is confirmed; the date alone does not enable it. A separate owner instruction for a
specific task may include macOS in its acceptance.

After every new HEAD, previous results are stale. Keep the current summary in `## CI`.
After the final body edit, wait for the applicable checks triggered by the edit, but do
not rewrite the body for a new run ID of an identical successful run. If the HEAD and the
significant facts did not change, finish by re-reading and the actual statuses, without
an edit → run → edit loop.

### 11.4 Red applicable CI

Establish the cause, fix a defect within the PR scope, publish a new HEAD and repeat the
waiting. Diagnostics and the choice of tests stay with `systematic-debugging` and
`testing`. An external blocker permits a limited justified retry; an unresolvable error or
a problem outside the scope is not a successful completion and is reported as an unmet
criterion, not as success.

The usual repository checks are not weakened or replaced by this policy. Check the actual
settings of branch protection and the mandatory contexts before conclusions about them
and do not weaken the existing rules. Introducing a new **required** context is a
separate agreed action; the publication workflows are added without changing the ruleset.
