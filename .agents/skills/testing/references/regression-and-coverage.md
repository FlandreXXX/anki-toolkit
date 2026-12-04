# Regressions, trustworthiness and coverage (Регрессии, достоверность и покрытие)

Use this section when deciding whether to add a regression check, how to keep the expectations trustworthy and what to conclude from the coverage report. The choice of behaviour, level and test double is described in [test design](test-design.md).

## First determine which guarantee to protect (Сначала определи, какую гарантию защищать)

Do not add a test for every symptom found, review comment or fixed example. First state the guarantee that was violated and check whether the existing set already proves it.

| State | Decision |
| --- | --- |
| An existing check already detects a violation of the same guarantee | Use it; do not duplicate the scenario |
| A contract check exists but does not distinguish the behaviour that is needed | Strengthen the assertion or extend the existing group of scenarios |
| The new input is equivalent to one already checked | Do not add it without proven new value |
| An independent invariant or a new significant class of behaviour was violated | Add a minimal check at a suitable level |
| Several symptoms have a shared cause | Check the shared rule, not each symptom separately |
| A significant defect has a unique reproducing input | Keep the minimal scenario or the input found by fuzzing if the guarantee would be lost without it |

With shared checking logic prefer a table of scenarios; each row must prove the behaviour that is needed. Do not inflate the table with equivalent inputs and do not merge different contracts into one big test. Deleting or merging existing tests is permissible only within the task and while all significant guarantees are preserved.

## Confirm the fix by cause (Подтверди исправление по причине)

For a reproducible defect the **RED → GREEN → refactor** cycle is preferable: an existing or minimally strengthened test fails before the fix because the guarantee that is needed is violated; the shared rule is fixed; the same check passes while the neighbouring contracts stay in force. TDD is useful but not mandatory as a ceremony for every task.

If the defect could not be reproduced before the fix, state the reason and give the available alternative evidence. Do not claim that RED was performed. Where necessary, the sensitivity of the assertion can be checked by a pointwise temporary violation of the invariant in an isolated environment, restoring the sources after the check; a separate mutation framework is not mandatory.

## Preserve the independent reference (Сохрани независимый эталон)

The expected value must follow from the contract, not be computed by the same mechanism under test. Do not change the reference merely because the implementation returned a different value. Fix the test if it is proven to be wrong, or if the behaviour contract was changed in an agreed order; verify the new reference independently and preserve the remaining guarantees.

Do not weaken or delete assertions for the sake of a passing run. Diagnose a known failure without masking it with a skip, an unjustified timeout change or repeated runs until it passes. A justified skip is acceptable, for example for input outside the scope of the check. Verify changes to reference files against an independent source. Do not tune the production code to the test case and do not exclude significant code from the coverage for the sake of a percentage.

## Use coverage as an indicator of risk (Используй покрытие как указатель на риск)

When the report helps to find a gap, study the uncovered errors, boundaries, state transitions and side effects. Check whether the tool measures lines, statements, branches or another unit. Even a high figure by itself does not confirm that significant combinations of conditions were checked and that the assertions detect violations.

Aim for high substantive coverage of significant guarantees. Choose checks by contract and by the consequences of missing them, avoiding trivial scenarios added for the sake of a percentage. Apply a threshold or a requirement for metric growth only if the project sets them.

## Sources (Источники)

- [Software Engineering at Google: Unit Testing](https://abseil.io/resources/swe-book/html/ch12.html) — the resilience of tests to refactoring and checking behaviour through the API.
