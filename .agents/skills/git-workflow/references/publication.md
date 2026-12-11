# Publication: branch, staging, commit, push, remote state

This file owns the order of actions of an ordinary published task up to the
confirmed remote state. The contract and scope are set by `SKILL.md`.

The commands below are given for a POSIX-like shell (`sh`, `bash`) with `git`
installed. In a Windows environment the same operations are performed in a shell where `git` is
available (for example Git Bash or a WSL distribution with access to the working copy); establish the actual
shell and the availability of `git`, do not assume them.

Pass the substituted values (the name of the remote repository, the branch, the path) in
quotes, as in the examples below. A reference name in Git may contain `;`, `|`, `&`,
`$(` and backticks, therefore an unquoted substitution of such a name is
executed by the shell before the `git` call.

## 1. Establish the actual state of the working copy

Before changing the state, record the identity of the repository and the current
state:

```bash
git rev-parse --show-toplevel
git remote -v
git rev-parse --abbrev-ref HEAD
git status --porcelain
git rev-parse HEAD
```

Before publishing, update the remote references and do not trust the cache of
remote tracking references:

```bash
git fetch "<remote>" --prune
```

Two different states are obstacles to publication, and they must not be confused:

- **irresolvable ambiguity of the destination** — the working copy does not belong to the
  expected repository, the target reference of the publication cannot be established
  unambiguously, or in an existing working task the expected link of the branch to the
  remote repository is lost or contradictory. This is a state requiring a
  decision: before turning to anyone, check the configuration, the context of the
  assignment, the reference history and the GitHub data on your own through the available permitted means under
  `AGENTS.md`. If the target is still not established, do not guess, do not switch branches
  silently and do not assign a remote repository arbitrarily;
- **routine absence of an upstream** in a working branch that has not yet been
  published. It is not an obstacle: the branch name is known from the current working
  copy, and the target remote repository is determined from the actual state (see § 2),
  after which the first publication is performed with `--set-upstream` (see § 5).

The absence of an upstream does not by itself block the work and is not a ground
to stop before performing the procedure.

## 2. Branch and the actual write destination

### New independent task

A task is new when the previous one is closed — its result is published and delivered
by a final report — and not when it changes a new area. A separate review and an assignment
to fix its findings count as a new task. In this case the branch is created only for
a new working stage: a new task in an already open PR continues in its branch.

1. Establish the actual remote repository and do not assume `origin` by
   default: take it from the upstream of the current branch, and if there is no upstream yet — from the
   actual state of `git remote -v`. The target repository and the target reference
   must be established unambiguously from the actual state; if there is
   no single candidate, investigate the destination under § 1 and `AGENTS.md`;
   only an irresolvable discrepancy blocks the publication, not the presence of
   several candidates by itself. Do not choose at random.
2. Establish the default branch and the base branch from the **remote** state, not
   from memory:

   ```bash
   git ls-remote --symref "<remote>" HEAD
   ```

   The local reference `refs/remotes/<remote>/HEAD` is cached and may be
   outdated, therefore it is not a source of truth.
3. Update the base safely (fetch; fast-forward the local base if necessary).
4. First check in [`pr-lifecycle.md`](pr-lifecycle.md), § 1, whether the task
   already has an open PR. If it does — continue in its verified branch and do not
   create a new one. A meaningful working branch from the base is created only when there is
   no such PR. The name reflects the scope and the content of the task; temporary identifiers of
   plan stages do not get into the branch name. For local artefacts use the single directory
   of the task per [`pr-lifecycle.md`](pr-lifecycle.md), § 2.
5. Do not mix in unknown user changes.

### Effective read and write destination

The name of the remote repository and an explicit refspec **do not exhaust** the actual
write destination. Before push, establish from the actual configuration:

```bash
git remote get-url "<remote>"
git remote get-url --push "<remote>"
git remote get-url --all --push "<remote>"
git config --get-regexp '^url\..*\.(push)?insteadof$'
git config --get push.followTags
git config --get remote.pushDefault
git config --get "remote.<remote>.mirror"
git config --get "branch.<branch>.pushRemote"
```

Take into account that:

- a remote repository may have several push addresses, and then one push
  writes to all of them;
- `pushurl` substitutes the write address, differing from the read address; a check
  by the read address does not confirm writing to another address;
- `url.<base>.pushInsteadOf` rewrites the address only for writing, while
  `url.<base>.insteadOf` — for reading and writing;
- `push.followTags` is able to add to the publication tags that the task does not
  concern, even with an explicit refspec;
- `remote.<name>.mirror=true` does not widen the publication with an explicit refspec: Git
  refuses with `--mirror can't be combined with refspecs`. The publication is then not
  performed, but the refusal comes late and looks like a command error, not like an
  obstacle of the destination. Therefore an enabled `mirror` is checked in advance (§ 2) and
  stops the publication before push.

The publication must not affect additional references and repositories that
were not agreed. If the effective write location does not reduce to an unambiguous address and
one target reference — this is an irresolvable ambiguity of the destination (§ 1):
stop the dependent operations and name the concrete obstacle. The postcondition of § 6
relates to the actual write location established here.

An enabled `remote.<name>.mirror` is a separate obstacle: such a configuration
describes a mirror, not the publication of one branch. Stop the publication and report this,
without disabling the setting on your own.

Do not change these settings for the convenience of publication: editing `pushurl`,
`pushInsteadOf`, `push.followTags` and `mirror` is a change to the user's
configuration, not part of the procedure.

### Continuing an existing task

Use the existing branch, not a new one. Before continuing, check its
identity, upstream and the related PR per
[`pr-lifecycle.md`](pr-lifecycle.md), § "PR identity". A new branch is not
created just because the next phase of the same working task has begun;
local artefacts stay in the previous directory (§ 2 of the same reference).

### Direct work in the default branch

Work in the default branch is not done directly: this is a permanent rule of the
repository (`AGENTS.md`, section "Git and publication").

An explicit request to work directly in the default branch conflicts with this rule. This is
not an exception and not an override of the invariant for the future, but a state requiring a
decision: report the conflict and propose a working branch, and do not start writing silently into
the default branch.

## 3. Checks and staging

1. Perform the applicable checks from their actual owners (`AGENTS.md`,
   the documentation of the affected area, the repository CI). The skill does not substitute the set
   of checks and does not decide which checks are needed.
   Before publishing a PR description or a CodeRabbit report, the exact payload must pass
   its local validator per [`pr-body.md`](pr-body.md), § 7 and
   [`../../coderabbit-review/references/review-report.md`](../../coderabbit-review/references/review-report.md), § 6;
   an unavailable validation blocks publication.
2. Review the final diff as a whole, not only the list of files.
3. Establish the state of the index **before** adding:

   ```bash
   git status --porcelain
   git diff --cached --stat
   ```

4. If the index already contains staged changes, assess whether they belong to
   the current task. The index is the shared state of the working copy: an ordinary commit will take
   everything that is in it, regardless of what you added yourself.
   - Staged changes belong to the current task and are part of it — this is the
     routine case, continue;
   - the attribution is not established or there are someone else's fragments there — do not capture them
     and do not destroy the user's state. There is no safe shared way to separate
     someone else's from your own without risk to the user: stop and report the
     obstacle. `git reset`, `git restore --staged`, `git stash` and a broad
     `git add -A` do not apply here — they change someone else's state and mask
     the conflict.
5. Stage only the paths of the current working task:

   ```bash
   git add -- "<path>" ["<path>" ...]
   ```

6. Re-read the staged diff and make sure that exactly what is expected got into the index:

   ```bash
   git diff --cached --stat
   git diff --cached
   git status --porcelain
   ```

Random staged and untracked files of the user are not captured:
they are not added, not committed and not deleted. Local artefacts
`.codex/local/` and someone else's staging do not get into the index. If the attribution of the
changes cannot be established — this is a state requiring a decision, not a reason
to guess.

## 4. Commit

- The message is in Russian and describes the actual change, not the original
  intention.
- If the repository has a stable style of messages, keep it.
- The number of the current PR, a SHA, the name of the stage and a one-off plan do not get into the message.
- The commit is made in the current branch of the current working task; unrelated local
  changes do not get into it.
- The commit by itself does not complete the published task (`SKILL.md`).

An empty commit is permissible only where a separately defined order of work of
the repository requires it, and not as a way to close a task without changes.

A narrow permission of this repository: `git commit --allow-empty` is permissible as a
marker of an iteration of the CodeRabbit cycle in which the review passed completely and there are
no necessary fixes. The marker is created after the confirmed completion of the review and
green applicable checks; push and re-reading the report remain conditions of
counting the iteration, but do not precede the marker — otherwise the cycle could not
close a review without edits. The conditions of the completeness of the iteration and
the content of such a message are set by the specialised contract:
[`../../coderabbit-review/SKILL.md`](../../coderabbit-review/SKILL.md),
[`../../coderabbit-review/references/review-report.md`](../../coderabbit-review/references/review-report.md).
This permission does not extend to ordinary tasks: an empty commit there remains
impermissible.

## 5. Push

Publish the current working branch **explicitly** to the write location and
reference established in § 2.

Before push, read the remote reference and compare it with the local state: this is how
remote commits invisible locally are detected, and the publication does not turn
into an unexpected failure. A bare `git push` is not a contract of the skill: it
obeys `push.default` and other Git settings and in configurations like
`matching` may publish several references.

If the remote reference diverges from the local state, the order is as follows:

1. fetch the remote commits and study them before any actions: `git fetch "<remote>"`,
   then the graph (`git log --graph --oneline "<remote>/<branch>"`) and the actual
   change relative to the common ancestor (`git merge-base`, `git diff`);
2. determine what this state is. Someone else's commits are not overwritten. A discrepancy
   that cannot be reduced by the ordinary path of the current working task is an obstacle:
   stop, name the concrete cause and the last confirmed published
   HEAD. Do not widen the task silently to resolve someone else's history;
3. force-push and history rewriting to "resolve" a discrepancy are forbidden
   (see § 8) and the discrepancy is not a ground for them.

The failure of an ordinary push without force on non-fast-forward is a later barrier, not
a replacement for reading the remote state. Check the reference immediately before push and
do not continue the push if the reference changed between the check and the push.

```bash
git ls-remote --refs "$(git remote get-url --push "<remote>")" "refs/heads/<branch>"

# first publication of the branch: a new upstream
git push --set-upstream "<remote>" "refs/heads/<branch>:refs/heads/<branch>"

# subsequent publication: an explicit remote repository and refspec
git push "<remote>" "refs/heads/<branch>:refs/heads/<branch>"
```

An explicit refspec and `--set-upstream` with a single target reference narrow the publication
to one branch. `remote.<name>.mirror` is excluded in advance in § 2. If the
configuration of § 2 still adds other references (`push.followTags`, additional
push addresses), the publication through it is not performed: this is an obstacle, not a reason
to disable the setting on your own.

The first publication of a working branch that has no upstream yet is a routine state,
not an obstacle. Two conditions are mandatory for it, established **from the actual
state**, not by agreement:

- the target remote repository and its write address are determined unambiguously (§ 1–2);
- the target reference `refs/heads/<branch>` is determined unambiguously from the current working
  copy and does not yet contain someone else's commits of this task (reading the write address, § 6).

The push is performed without force: force-push requires a separate justified permission
(see § 8).

## 6. Remote postcondition

The publication is confirmed only when the following is fulfilled:

```text
expected local HEAD == actual SHA of the corresponding remote branch
```

A tracking reference for the remote branch (`refs/remotes/...`) is not suitable for this: it
may be outdated. Read the remote reference itself from the actual write location
established in § 2. `git ls-remote <remote>` reads the **read** address, and with
different read and write addresses (`pushurl`, `pushInsteadOf`) the result relates not to
the repository the push went to. Therefore in all checks of the reference — before push,
in the postcondition and on a retry — read the write address, not the remote name:

```bash
git rev-parse HEAD
git ls-remote --refs "$(git remote get-url --push "<remote>")" "refs/heads/<branch>"
```

Compare the obtained SHAs by the exact value. `git ls-remote --refs` is preferable here
because it returns only references, without `^{}` lines of dereferenced
annotations, and gives an unambiguous comparison. If the actual environment requires another
native mechanism, use an equivalent that reads precisely the remote reference at the
write location, and name it explicitly.

Distinguish three states, without reducing them to one:

- **delivered** — the expected commit is present in the history of the remote branch
  (for example, a check by `git merge-base --is-ancestor <expected> <remote>`);
- **strict equality** — the remote HEAD is exactly equal to the expected one;
- **unknown** — the reading gave no trustworthy answer.

Strict equality remains the condition of completing the publication. The advancement of the remote
branch by itself does not prove non-delivery: another participant could have advanced it with a
commit containing the expected revision. Therefore, on a mismatch, first
establish whether the expected commit was delivered, and determine whose advancement it is. If the
expected commit was delivered but the HEAD has moved forward, the publication is not completed as a
strict final state: name the actual remote HEAD, the cause and
the last confirmed state, do not rewrite someone else's work and do not repeat
the mutation blindly.

## 7. Protocol for an unknown result of a network operation

If a push (or any other network change) ended with an unknown result —
a timeout, a connection break, an unclear response — the order is strictly as follows:

1. First establish the actual remote state by **reading** the write address:
   `git ls-remote --refs "$(git remote get-url --push "<remote>")" "refs/heads/<branch>"`.
2. Do not repeat the push blindly.
3. Repeat the change only when it is proven that the expected change was
   not delivered.
4. Do not overwrite someone else's new remote commits.

The same rule applies to creating and editing a PR: an unknown result
is first resolved by reading the remote state of the PR, and only then is the change
repeated — if it is proven that it did not apply. The appearance of a second PR for
the same repository/base/head is a defect, not a permissible outcome of a race.

A permanent publication log or a state machine is not needed for this: it is enough
to read the actual remote state.

## 8. Forbidden without a separate justified permission in the current request

- force-push;
- rewriting published history (rebase/amend of already published
  commits);
- deleting unknown remote branches;
- publishing another branch instead of the current working task;
- publishing unrelated local changes;
- changing the PR base, switching to another PR and closing a PR.

## 9. Execution through GitHub MCP without a local working copy

When the user assigned GitHub operations through a connector and a local working
copy is unavailable, use the structured GitHub API. Establish the actual
base commit/ref from the remote state. Create a branch from the exact SHA only
when the task has no open PR ([`pr-lifecycle.md`](pr-lifecycle.md), § 1); if the PR
exists, publish the commit into its verified branch from § 2, not into a new one — otherwise the changes
will not get into its PR. This rule is the same for a new independent task and for
continuing an existing one.
Prepare a Git tree with **explicitly listed** changed files, create a commit with
this parent and publish it by an ordinary fast-forward update of **only** the
working branch reference. After the update, re-read the remote reference and compare its exact
SHA with the commit. Before creating the PR, check the real diff of this branch. If the remote
reference does not match the expected one or the result of the change is unknown, first
re-read the state; never overwrite someone else's changes.

This path does not bypass the check of the description per
[`pr-body.md`](pr-body.md) and does not cancel the comparison of the exact SHA, the re-reading of the
published PR and the ban on merge without a separate command: the connector is a transport,
not a second owner of the procedure. The same powers apply (`SKILL.md`,
§ "Powers").

## 10. Completed state of publication

The publication step is completed when:

```text
the staged diff corresponds to the task
the commit is created in the working branch of the current task
the push is performed to the established actual write location and the target reference
the actual SHA of the remote branch equals the expected local HEAD
```

The published description and the optional report are not part of this predicate: for a
new branch the PR does not exist yet, so requiring their published state here would
make the sequence circular. Their mandatory validation is not removed — it stays with
its owners and is performed when the object itself is published or updated:
[`pr-body.md`](pr-body.md), § 7 for the description and
[`../../coderabbit-review/references/review-report.md`](../../coderabbit-review/references/review-report.md),
§ 6 for the report.

Only after this, move to the PR lifecycle
([`pr-lifecycle.md`](pr-lifecycle.md)) and to handing the result over to the user.
