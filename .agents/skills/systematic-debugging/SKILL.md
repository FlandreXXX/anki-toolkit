---
name: systematic-debugging
description: >-
  Evidence-based diagnosis of defects, unexpected failures, regressions,
  integrations and measured performance problems, including blocking tool
  failures and unexpected failures of checks, including mandatory ones. Do not
  apply to routine development, to the routine execution of checks and to
  expected negative test scenarios.
---

# Systematic diagnosis

Localise and confirm the cause within the assignment; do not turn an obvious defect into a long investigation. Follow the project instructions and the user's powers. The skill applies on its own and does not extend the right to make changes: a review remains a review only, and the specialised procedures for Git, CI and providers stay in force. Do not repeat a mutation with an unknown result blindly and do not start a specialised review without an assignment.

The general invariants — independence, assignment boundaries, handling of unrelated anomalies, stopping and honest acceptance — are set by `AGENTS.md` (sections "Assignment, scope and outcome" and "Rule precedence"); this skill holds the diagnosis procedure, not a second owner of those rules.

1. Before a separate diagnostic experiment, classify the observation by the scope of the assignment, the impact on the result and the powers. Establish on your own the facts needed for the classification, without assuming that the error is part of the assignment. The restriction concerns investigating the unrelated, not the completeness of diagnosing the assigned defect. Report an unrelated non-blocking anomaly without a separate investigation and fix, then continue the assignment. For a defect within the task, diagnose in proportion and fix only with the corresponding powers.
2. When an obstacle is found, read [scope and escalation](references/scope-and-escalation.md) and investigate the permissible ways to continue on your own according to the general rule in `AGENTS.md`. Do not confuse finding the cause with exhausting the ways to solve it. The order of stopping, asking and working with tools is in the reference; permitted isolated tools and a process `PATH` do not require repeated approval.
3. Establish the expected and the observed behaviour, the contract and the conditions; for an obvious cause a brief check is enough. Run a minimal experiment for the specific hypothesis, assess the evidence and choose the next step. Details are in the [diagnostic process](references/diagnostic-workflow.md).
4. If the cause and a safe fix are established and are part of the assignment, fix it at the owner of the rule and confirm the result with the project checks. If the evidence is insufficient, state the uncertainty.

## Boundary with testing

An expected negative scenario is routine work of testing: the failure semantics are specified by the contract, and such a failure is verified by [`testing`](../testing/SKILL.md).

This skill is used when a routine check failed **unexpectedly**: the failure does not match the predicted contract, the cause is unknown, the result does not reproduce, the environment or the tool behaves strangely, or a mandatory check blocks the work. Then the task boundaries are established on your own, hypotheses are checked and permissible solutions are sought; asking is only under the conditions in `AGENTS.md`; retrying until it passes and weakening the assertion by diagnosis are not part of it.

A language map for diagnosis is needed only where there is independently useful information for the language. Python diagnostic means (for example `python -X dev`, `-W error`, profiling) are proportionate to the change and are described in [`python-best-practices`](../python-best-practices/references/reliability-and-performance.md); a separate map for another language is introduced only when the project actually needs it. In the project apply the available language practices and check rules; their absence does not prevent the use of this skill.

## Working materials

Keep significant actions and results in the current context and, where needed, in the local area provided by the project — `AGENTS.md`, section "Local workspace"; the specifics are in [`pr-lifecycle.md`](../git-workflow/references/pr-lifecycle.md), § 2. A mandatory log and new tools are not needed. A helper does not replace the implementation under test or a mandatory check.

## Engineering diagnostics

Run only the relevant probe. Use new output paths with restricted access and isolated data. Commands assume the configured development environment and inputs from [CLI](../../../docs/cli.md) and [visual testing](../../../docs/visual-testing.md).

| Symptom | Probe | Read |
| --- | --- | --- |
| Missing reading or pitch | `anki-toolkit pitch analyze 'まゆげ{眉毛}' --data-dir "$data" --trace-output trace.jsonl --json` | parse, candidates, exact, variant, diagnostic, SQL plan and transaction |
| Incorrect field substitution or an outdated card display | `python -m tests.e2e.visual capture-batch --mode native --scenarios card-front card-back analysis --theme inherit --viewport 1152 832 --dpi 96 --inputs native.json --image "$image" --inspect --output native` | frame.show_id → show span → fields, projection, generation, cache and HTML |
| Delayed response from the Anki bridge | Same native probe | Group events by `request_id` (window and request number). Check worker activity, cancellation, and how the UI handled the reply |
| Geometry or font | `python -m tests.e2e.visual render 'まゆげ{眉毛}' --data-dir "$data" --inspect --output one` | instance, measurement, CSS, SVG, clean and overlay frames |
| Latency or memory | Add `--profile profile` to the pitch probe | Check `summary.json` for functions with the most CPU time and peak Python memory usage. Inspect `memory.rss` in the native trace for process memory |
| Environment | `anki-toolkit doctor --data-dir "$data" --json`, `python -m tests.e2e.visual doctor --mode chromium` | Check the installed package, configuration sources, dictionary capabilities, and whether Chromium starts |

Reject incomplete manifests and truncated evidence. Keep detailed traces and browser archives local.
