---
name: git-workflow
description: >-
  The Git/GitHub lifecycle of the current work task: the working branch, the index,
  commit, push, an exact check of the remote SHA, creating and updating a Draft PR
  with a verified description, re-reading the published PR, Draft/Ready,
  updating the base and resolving conflicts, a separately permitted merge and cleanup
  after the merge. Apply it when preparing a publishable task, commit, push,
  creating, updating or re-reading a PR, switching Draft/Ready, resolving
  conflicts with the base, on a separately permitted merge, on cleanup after the merge and when
  continuing an already started publication, including through GitHub MCP in an environment without
  a local git and gh. Do not apply it to a simple explanation of Git, to reading someone else's PR
  or history without a change, to an ordinary code review and to changing the text of the skill
  itself as a reason for additional GitHub state changes.
---

# Git process of the work task

## Purpose

The skill is the **single owner** of the shared Git/GitHub procedure for the
current working copy: the working branch, the index, the commit, push, checking
the remote state, creating and updating a PR, the structured PR description,
Draft/Ready, a separately permitted merge and cleanup after the merge.

The skill does not own:

- the content of the work: what exactly has to change is determined by the task
  itself and the permanent repository documents (`AGENTS.md`, the documentation of the affected area);
- the set of repository checks — their owners are listed in `AGENTS.md`
  (sections "Checks" and "Python: LSP and checks") and in the repository CI itself;
- engineering practices and an independent review — those are external owners
  (for example, Ponytail); they do not extend the powers of this skill and do
  not cancel the agreed contract of the current task;
- someone else's PRs and someone else's branches: the skill serves the current task.

Do not create a second owner of this procedure in `AGENTS.md` or in another skill.
The skill does not create its own wrapper over `git`/`gh`, its own CLI, a state
machine, a persisted publication log or a separate state store.
The form of the PR description is checked substantively against
[`references/pr-body.md`](references/pr-body.md); there is no separate validator and no
special form check in CI.
The format, history and publication of the CodeRabbit cumulative report belong to
[`../coderabbit-review/references/review-report.md`](../coderabbit-review/references/review-report.md):
it is a separate PR comment, not part of the description.

## Routing contract

The skill **does not require** the literal skill name or a special phrase. It
applies when the work reaches the Git/GitHub lifecycle:

- creating or continuing the working branch;
- staging;
- commit;
- push;
- creating, updating or re-reading a PR;
- Draft/Ready;
- checking the remote state, CI and the review before handing over to the user;
- updating the base and resolving conflicts;
- a separately permitted merge;
- cleanup after the merge;
- continuing an already started publication, including in an environment without a local
  `git`/`gh` — through GitHub MCP/API.

Explicit user requests — "commit it", "push it", "create a PR", "update the PR",
"merge the PR", "make a Draft PR" — are routed here as well.

The skill is **not activated** for:

- a simple explanation of Git/GitHub without changes;
- reading history, branches or someone else's PR only for investigation, if the Git
  lifecycle is not performed;
- an ordinary code review — its owner is the reviewer, not this skill;
- a task to change this skill itself as a reason to perform additional
  GitHub actions beyond the current task.

## Final state contract: a commit is not a publication

This is the main contract of the skill.

If an ordinary repository task presupposes the publication of the result and the user
has not explicitly limited the task scope to local work, the state

```text
there is a new local commit
the remote branch does not contain it
```

**is not** the completion of the task. After the commit the workflow must, without
an additional user message "now push", continue the publication and
bring it to a confirmed remote state.

The expected chain of an ordinary publishable task:

```text
change
→ applicable checks
→ verified index
→ commit
→ push of the current working branch
→ exact match check of the remote HEAD
→ creating or updating the Draft PR with a description per `references/pr-body.md`
→ re-reading and checking the published PR
→ handing over to the user for review
```

Merge is **not part of** this automatic lifecycle: it is performed only
on a separate current explicit user command (see
[`references/pr-lifecycle.md`](references/pr-lifecycle.md), § "Merge").

The permissible override is only an explicit user instruction in the current request:
"local only", "commit only", "no push". Such an instruction limits the
chain exactly as far as it says and applies to the current task.

The local push return code by itself is not proof of the final
state, and neither is an outdated tracking reference for the remote branch. The publication
is confirmed only by an exact comparison of the expected local HEAD with the actual SHA
of the corresponding remote branch, read from the remote repository (see
[`references/publication.md`](references/publication.md)).

## Standard tools

The interface is chosen by the actual contract, not by its name: the presence of a
local working copy or a CLI is by itself neither a power nor a
ban on an alternative. The standard tool is preferable; if it is unavailable or does not
provide the guarantee of a specific already permitted operation, investigate on your own and
choose an available documented equivalent with the same contract. Equivalence
is determined by the actual capabilities of the interface, verified against its help,
documentation and live behaviour, not from memory.

- the standard `git` — the local history, `status`/`diff`, the branch, staging,
  the commit, fetch, merge/rebase under the permitted policy, push and reading the remote
  reference;
- `gh` — GitHub changes of the current task: creating/updating a PR, Draft/Ready and
  a permitted merge;
- GitHub MCP/connector and the GitHub API — structured reading of the remote GitHub
  state, as well as publishing a commit and a PR or a permitted merge, if the interface
  provides the same guarantees: checking the target reference, the exact SHA, the description
  structure and the re-read; this path bypasses neither the description check nor the
  SHA comparison;
- `gh ... --json` — a permissible fallback and a short state check.

The guarantees without which a permitted operation is not performed through any interface
are set by the subject section: for merge — binding to the verified revision per
[`references/pr-lifecycle.md`](references/pr-lifecycle.md), § "Merge".

Version-dependent operations are not described as an eternal contract: verify the specific
`gh` version, the field names and the flags against the actual interface of the installed
tool where this is really needed, and not from memory and not from the text of this
skill.

## Powers

Automatic publication covers exactly the commit and push of the working branch
of the publishable task and the creation or updating of its Draft PR. Everything else
requires a separate current explicit user instruction for a specific PR:

- Ready (removing Draft) — including when the task looks complete;
- merge — in any mode, including auto-merge and merge queue;
- force-push and rewriting the published history — beyond that, with a separate
  justified permission, and not only for a technical reason;
- changing the base, closing a PR and deleting unknown remote branches.

The absence of user objections, a passing check run, a successful push and the existing
draft pull request do not extend the powers. The shared rule and its owner are `AGENTS.md`,
section "Git and publication".

## Invariants

- One independent publishable task — one local artefact directory,
  one working branch and one PR. Several independent tasks may use
  the same PR, its working branch and its single canonical description source:
  a new task in an already open PR does not create a second directory and does not replace
  the description of the previous tasks. A continuation uses the previous directory, branch and PR;
  the directory layout and the preservation of materials are in `references/pr-lifecycle.md`.
- The unit of work for versioning purposes is an independent assignment, not a PR and not an execution iteration; the SemVer level is assessed per the "Version policy" section of `.codex/context/08-DEVELOPMENT-ENVIRONMENT.md`, which owns the policy, and the root file states the obligation to read it. The boundary is set by the closure of the previous result: after the result is delivered with the final report, the next direct assignment of the owner is a new independent assignment with its own assessment of the version, even if it fixes defects of the result just delivered; until that fix and its checks are delivered, the work is an iteration and does not bump the version again for a result already accounted for. Do not reclassify a separate piece of work named by the owner as an iteration and do not cancel a bump by referring to a common PR, branch or artefact directory; the version is also kept when there are no sufficient semantic grounds, and a major version needs the owner's explicit consent.
- Do not work directly in the default branch: this is a permanent repository rule
  (`AGENTS.md`). Branches are not switched silently.
- Do not treat a local commit as proof of publication.
- Do not treat the push return code as proof of the remote final state without
  reading the actual remote reference.
- Permission for commit and push does not permit Ready or merge. Draft is the default
  state; Ready and merge — only on a separate current explicit user
  instruction (§ "Powers").
- Do not create a duplicate PR for the same repository/base/head.
- Do not fix in the text a PR number, a branch name, a SHA, a stage number, absolute local
  paths and a user name: neither in this skill nor in its reference documents.
- Do not mix in or destroy unknown user changes and someone else's
  staging.
- Force-push and rewriting the published history require a separate
  justified permission in the current request: a single technical ground —
  a divergence, a conflict or convenience — is not enough for them. Deleting unknown
  remote branches is of the same order.
- The PR description is passed as a verified file; in the mode without a local CLI —
  as a verified full value through the API with a mandatory re-read.
- A prose paragraph of the PR description has no manual width-based line breaks: it occupies exactly one physical line wherever it stands — at the top level, as the continuous text of a list item, and inside a block quote or a nested list — and a GFM table row is one physically whole line. Markdown that is structurally line-based — headings, list markers, nested elements, separate paragraphs inside a list item, fenced and indented code, block quote markers — keeps the lines and indentation its syntax requires; that exemption never licenses wrapping prose by width, and a quoted paragraph is subject to the same rule as an unquoted one. What counts as a wrapped paragraph is decided by the GFM block structure, lazy continuation included, not by the presence of a `>` marker or of neighbouring non-empty lines. This is a hard formatting requirement of `references/pr-body.md`, § 5 and § 7, checked before every creation and every update. Reflow generated prose and verify its formatting before publication.
- Do not weaken the applicable repository checks and do not invent fictitious checks
  for the sake of a green result. Bypassing checks is forbidden.
- Do not treat a successful check run as proof for another revision of the description
  or another HEAD.
- Do not extend the responsibility scope of the skill with "for the future" infrastructure.

## Detailed order of actions

- [`references/publication.md`](references/publication.md) — the branch, staging,
  the commit, push, an exact check of the remote state, the protocol for an
  unknown result of a network operation and the forbidden publication operations.
- [`references/pr-body.md`](references/pr-body.md) — the substantive structure
  of the PR description, the five mandatory sections, the non-emptiness rules, the 10 000
  Unicode code point limit and the independent check of the description without a separate
  validator.
- [`references/pr-lifecycle.md`](references/pr-lifecycle.md) — task artefacts,
  PR identification, the description source, publication and re-reading, Ready, merge,
  conflicts with the base, cleanup and the role of CI.

Read the needed reference document before performing the corresponding step:
`SKILL.md` sets the contract and the scope, the reference documents own the order of actions.

---

*The process was transferred and adapted from `anki-deck-toolkit` under GNU AGPL v3.*
