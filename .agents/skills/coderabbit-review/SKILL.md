---
name: coderabbit-review
description: >-
  An explicitly requested cycle of the local CodeRabbit CLI: a new review of the
  published HEAD, an independent assessment of every finding, fixing the confirmed
  defects, the applicable checks, a separate commit and push for each completed
  iteration and a cumulative report in the PR. Apply only on an explicit positive
  assignment to start or continue CodeRabbit; the number of iterations is set by
  the user, otherwise three; a deep review only on an explicit request,
  and the topic focus is passed on verbatim. Do not apply to a mere mention or
  denial of CodeRabbit, to
  an ordinary code review, to PR preparation, to reading an existing result and to
  developing the skill itself.
---

# CodeRabbit review cycle

## Purpose

The skill owns **only** the CodeRabbit cycle procedure for the current working copy:
obtaining a new review from the installed local CLI, independently checking
every finding, fixing the confirmed one, the applicable checks and completing
each iteration with a separate commit and push with a cumulative report in the PR.

The skill does not own:

- the general Git/GitHub procedure: branch, staging, commit, push, checking the remote
  SHA, creating and updating the PR, Draft/Ready, merge and cleanup belong to
  [`../git-workflow/SKILL.md`](../git-workflow/SKILL.md);
- ordinary code review and independent verification on your own;
- the repository's set of checks — their owners are listed in `AGENTS.md`
  (sections "Checks" and "Python: LSP and checks") and in the repository CI itself;
- the format, history and publication of the cumulative report — its single
  owner is [`references/review-report.md`](references/review-report.md);
- the contents of `.coderabbit.yaml`: that is a separate repository configuration, not
  a side effect of the review;
- a server-side review without a local working copy (`review --remote`);
- Cloud Coding Agent and other cloud capabilities of the provider.

The CodeRabbit cycle requires a final state of a specific iteration and delegates
publication to the owner of the Git process, keeping its own rules: the provider
call, the proof of a completed review, the analysis and assessment of findings, the iteration
rules and failure handling stay here.

The skill is not a universal interface over CodeRabbit: a new CLI capability
does not automatically extend its area of responsibility. Do not create a second
owner of this procedure, a state machine, a persisted review log or a wrapper
over the CLI.

## Routing contract

The skill activates **only on an explicit positive assignment to start or
continue CodeRabbit** in the current request: "run CodeRabbit", "do 3
CodeRabbit iterations", "repeat CodeRabbit 2 more times", "do a deep CodeRabbit
review", "run CodeRabbit with a focus on …", a continuation of an already started cycle.

The following do not activate the skill:

- a mention of CodeRabbit without an assignment and a denial — "without CodeRabbit", "check
  it yourself, do not run CodeRabbit";
- an ordinary code review, independent verification on your own, PR preparation,
  an ordinary commit/push;
- reading an existing CodeRabbit result or its documentation;
- developing and editing this skill itself — that is not a request to run the provider.

The request "do an independent review, then compare it with the CodeRabbit result" first
completes and records your own conclusions; reading someone else's result does not authorise
a new run. The skill applies to the subsequent phase only on a separate explicit
positive assignment to start CodeRabbit.

## Iteration contract

```text
target_iterations = explicit_user_count ?? 3
```

An explicit positive number in the current request replaces the default value. That
number is the number of **completed iterations**, not the maximum number of attempts: a clean run and the absence of
necessary fixes do not shorten the cycle.

A completed iteration is the sequence:

```text
published HEAD (commit + push, confirmed remote SHA)
→ a new CodeRabbit review of that HEAD
→ confirmed completion of the review by the provider
→ independent checking of all findings against the verified HEAD revision
→ fixes of the confirmed ones and the applicable checks
→ a separate commit (or an empty marker commit)
→ publication per `git-workflow` and verification of the exact remote SHA
→ cumulative report per `references/review-report.md`, validated over the exact payload
  before and after writing
→ re-reading the published comment and the current PR
→ a clean tree, the local HEAD matching the remote one and the applicable CI checks
  successful for it per `git-workflow/references/pr-lifecycle.md`, § 11
```

The counter increases exactly once and only when the whole sequence is confirmed:
the commit, the remote SHA, a clean tree, the exact comment, the preserved history,
a current PR and the applicable CI checks for the current HEAD and the last relevant
description edit per
[`references/pr-lifecycle.md`](../git-workflow/references/pr-lifecycle.md), § 11.
A pending or unsuccessful applicable check leaves the iteration incomplete, and a
check result observed before a description edit does not prove the result after it.
The jobs and contexts are not listed here: § 11 owns that predicate, the macOS platform policy
and the bootstrap of the trusted workflow. The next iteration checks the new published
revision.

The following do not count as an iteration: rate limiting, an authorisation, network or provider error,
a corrupted or incomplete result, any failure before the result is actually received,
`review_skipped` and the absence of changes, an unavailable deep review
or its topic focus, a scope rejected as too large,
`action_required`/`awaiting_confirmation`,
an interrupted stream, and any state where the completion of the review is not proven.
Findings that arrived do not by themselves prove completion.

## An iteration without necessary fixes

A separate commit and push are required after **every** completed iteration, including
when the review returned zero findings, all findings turned out to be outdated,
repeated or false, or no fixes were needed. Such an iteration
is closed with `git commit --allow-empty` and an honest message about a completed review without
necessary fixes.

A marker commit is forbidden for skipping the review, for reusing it, for an incomplete
result, a red check and a genuine blocker. If there are fixes, no empty
commit is created: the commit contains them and describes the actual root cause.

A clean run is not an early completion: the cycle continues until
`target_iterations` completed iterations.

## Invariants

- The object of the review is the **current unambiguously identified working copy**. Branches,
  the PR and the base are not switched silently.
- An iteration starts from a clean tree and a **published** HEAD; a divergence of the
  local HEAD from upstream is an obstacle, not material for review. Do not publish
  unknown commits.
- The ordinary mode is the default. A deep review is enabled only by an explicit request;
  the topic focus is passed on verbatim, without reformulation or shortening.
  The subject of the request by itself does not authorise a deep review.
- The review scope is not narrowed or split silently: a truncated scope is a different review,
  not a completed iteration.
- CodeRabbit is a consulting reviewer, not a source of truth; every finding
  is checked against the verified HEAD revision before any fix.
- Rate limiting, `action_required` and `awaiting_confirmation` are not success, not a clean
  review and not a completed iteration.
- The version-dependent CLI mechanics are not pinned as a permanent contract:
  the actual interface of the installed version is established at the start of the cycle.
- `.coderabbit.yaml` is not changed as a side effect of the review.
- The report is published only after a successful validator run over the exact payload and
  the exact previous snapshot; a manual read does not replace it. After writing, the
  re-read payload is validated again.
- The skill does not become a second copy of the repository's set of checks and does not replace its
  owners.

## What the skill does not authorise

- Ready and merge of the PR — they require a separate current explicit instruction from the user
  (`git-workflow`, § "Powers");
- force-push, rewriting published history, rebasing published
  commits;
- changing the PR base, the branch or the PR itself, closing the PR;
- publishing unrelated local changes and unknown local commits;
- spending paid credits, updating and setting up the CLI without a separate assignment.

Permission to commit and push is part of the explicitly requested cycle, is limited by it and by
the current branch and is confirmed by the actual remote SHA, not by the exit code of
push.

## Detailed order of actions

The cycle is described in [`references/review-workflow.md`](references/review-workflow.md):
the initial state, the CLI interface, the run and the proof of a new review, the assessment of
findings, the completion of an iteration and the report of the cycle.

The format, history and publication of the cumulative report are set by
[`references/review-report.md`](references/review-report.md) — the single
owner of that contract; what remains here is only the data that an iteration is obliged
to publish.

The rare branches of the same reference are read **on the corresponding event**:
a deep review and a topic focus — on an explicit request for a deep review and on a
request for a focus without one (an ordinary review has no separate focus argument,
so such a request requires a decision);
a review scope that is too large — on a refusal due to size;
saved findings and `--clear` — when the saved result needs to be re-read;
rate limiting and consent to credits — on an actual refusal;
operational locks — when the cycle stops.

The general Git/GitHub procedure remains with `git-workflow` and is not duplicated:
[`publication.md`](../git-workflow/references/publication.md) — branch, staging,
commit, push, the exact remote SHA;
[`pr-lifecycle.md`](../git-workflow/references/pr-lifecycle.md) — the PR, Draft/Ready,
merge and re-reading; [`pr-body.md`](../git-workflow/references/pr-body.md) —
the PR description.

---

*The process is ported and adapted from `anki-deck-toolkit` under GNU AGPL v3.*
