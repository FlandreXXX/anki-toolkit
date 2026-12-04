# Boundaries, stopping and escalation (Границы, остановка и эскалация)

The general invariants of independence, powers, assignment boundaries and turning
to the user are set by `AGENTS.md` (sections "Assignment, scope and outcome" and
"Rule precedence"). This reference makes them concrete for diagnosis; it does not
introduce additional grounds for escalation.

## When to continue (Когда продолжать)

Continue while there is a justified safe next step capable of giving
substantial new information or verifiable progress. Do not repeat a command under
unchanged conditions without a diagnostic reason, do not return to a refuted
hypothesis without new evidence and do not widen the search for the sake of the number of actions.
Controlled retries for non-determinism or for a temporary failure provided for by the contract
are permissible with an explanation and a stopping condition; special
retry rules stay in force.

Unproductive cycles are a reason to reconsider the hypotheses, the sources and the way of checking,
not to turn to the user automatically. There is no fixed number of attempts:
the decision to stop is determined by the actual exhaustion of reasonable permissible
ways to continue or by the need for powers or a decision of the owner.
Do not postpone asking with pointless retries if there are no permissible alternatives.

## How to act (Как действовать)

For an obstacle first establish the actual state and the cause as far as
necessary for the assignment. Check the relevant sources according to
`AGENTS.md`: the standard help, the configuration, the history, independent reading of the state,
another documented mode, the primary documentation and the available alternative
tools. Check hypotheses with minimal controlled experiments.
One failure or a contradictory answer does not prove that continuing is impossible.
Assessment of alternatives must preserve the original guarantee rather than replace it with a
weaker check or change the agreed result.

| Situation | Action |
| --- | --- |
| The defect is part of the assignment | Establish the cause yourself and choose a permissible fix; implement and verify it if edits were assigned. In a review without edits, report the confirmed finding. |
| An unrelated anomaly does not block the result | Report the observation and continue without a separate investigation and edits. |
| An unrelated defect, dependency, access or environment blocks the work | Determine the impact, find a permitted way to continue without fixing the unrelated defect and without losing the required guarantees; apply the conditions for asking from `AGENTS.md` only when there is no such way. |
| Several permissible solutions | Compare them and choose the justified option yourself; the presence of alternatives does not require a question. |
| The reasonable permissible ways are exhausted, or the owner's decision or permission is needed | Stop the affected and dependent actions; ask according to `AGENTS.md` only if the owner's answer can help remove the obstacle. Otherwise report the limitation and the available result. |

Do not cancel part of the task, do not skip a mandatory check and do not choose
an unagreed workaround. Continue independent permitted work if it does not
pre-empt the choice. The grounds, the channel and the timeliness of turning to the owner
are determined by `AGENTS.md`; this reference does not rewrite them and adds only
the diagnosis of available ways to continue.

Asking does not replace verification: before the question establish exactly how
the suspended work was actually confirmed. The presence of a utility file outside `PATH`
or of execute permission by itself does not confirm a successful run;
call what was not checked unchecked. After the answer act within the agreed
boundaries.

## Tools and delegation (Инструменты и делегирование)

For a missing utility check the availability in the provided environment,
the documented ways to run it, the alternatives and the applicability of the check.
Prefer the project's standard tools, permitted isolated tools
and process settings according to `AGENTS.md`, section "Assignment, scope and outcome".
Use an equivalent check only when the equivalence of guarantees is proven.
Do not change system packages, the global configuration, services, permissions, protection and
external systems beyond the granted powers. If continuing is genuinely
blocked by the absence of permission for a feasible next step, name the specific
permission required and the consequences. If the obstacle is technical and an additional
permission will not remove it, report the limitation and the available result; do not invent
a request for permission. If an otherwise unavailable fact or a decision of the owner can help,
turn to `AGENTS.md`. Do not investigate the whole environment because of a missing command.

If delegation is permitted, pass on the goal, the evidence, the read and
write boundaries and the stopping conditions. Separate independent hypotheses, exclude conflicting
changes. The executor passes the obstacle to the main agent; that agent
compares the results himself, checks the alternatives and turns to the user
only under the general rule. A handover, a new session or renaming the hypothesis does not
reset the absence of progress. Multi-agency is not mandatory.
