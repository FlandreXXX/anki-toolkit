---
name: testing
description: >
  Chooses sufficient checks of behaviour and risks when designing, writing,
  changing or reviewing tests, and also when changing behaviour that needs a
  check. Owns the choice of evidence and the lifecycle of isolated Docker
  stands for E2E. Do not apply when a routine check has already failed
  unexpectedly: the cause is established by `systematic-debugging`.
---

# Designing and checking tests (Проектирование и проверка тестов)

The skill determines which guarantees to check and what evidence is sufficient. It applies on its own. If Ponytail is available, the general engineering methodology and the independent review remain with it. Aiming at one small check does not replace checks of other independent significant risks; fixtures needed for the check are permissible.

## Short route (Короткий маршрут)

1. Establish the behaviour contract and the consequences of violating it.
2. Find the existing checks and the owner of the corresponding guarantee.
3. Choose the significant gap, the way to check it and the narrowest level that will reliably verify the contract that is needed.
4. Reuse or minimally extend the set; run the applicable checks and state what they actually prove.

Load the details only for the current decision:

- [Test design](references/test-design.md) — observable behaviour, the independent reference, risks, the level and the trustworthiness of test doubles.
- [Python test practices](references/python-testing.md) — placement, fixtures, parametrisation, running and interpreting results in Python.
- [Isolated Docker stands for E2E](references/docker-e2e-stands.md) — isolation, readiness, evidence and targeted cleanup.
- [Regressions and coverage](references/regression-and-coverage.md) — the decision to add a regression check and the interpretation of coverage.
- [Benchmarking](references/benchmarking.md) — reproducible measurements, comparison of runs and storage of results.

## Project languages and checks (Языки и проверки проекта)

Follow the project routing and take the actual commands from the local owner of the checks — `AGENTS.md` (sections "Checks" and "Python: LSP and checks"), the project configuration and CI. For Python code the language practices are the `python-best-practices` skill, and the Python specifics of tests are in [Python test practices](references/python-testing.md). If there are no project instructions, rely on the assignment and the project's standard tools.

Do not invent concrete commands, flags and thresholds: while the application and its configuration do not exist, the application's checks are not invented, and the absence of a run is not presented as success.

## Docker and E2E (Docker и E2E)

For E2E, isolated Docker stands are preferable to services already running on the user's machine. Docker is not mandatory for every unit or component test. The full lifecycle — isolation, readiness, preservation of evidence, targeted cleanup and verification of its result — is in the [stand contract](references/docker-e2e-stands.md).

Cleanup is targeted: global `docker system prune` and similar operations for cleaning up a single stand are forbidden. When cleanup is unconfirmed, name the remaining resources and the reason.

## Boundaries with diagnosis (Границы с диагностикой)

An expected negative scenario is a routine check: the test verifies the specified failure semantics, and its failure means a violation of the contract.

An unexpected failure of a routine check is a different case. If a check failed differently from what the contract predicts, the cause is unknown, the environment or the tool behaves strangely, or the failure does not reproduce — go to [`systematic-debugging`](../systematic-debugging/SKILL.md): task boundaries, hypotheses, a minimal experiment, escalation. Do not "stabilise" such a failure by retrying until it passes, do not weaken the assertion and do not skip the check.

## Working materials (Рабочие материалы)

Place temporary experiments and their evidence according to the project rules: `AGENTS.md`, section "Local workspace", with the specifics in [`pr-lifecycle.md`](../git-workflow/references/pr-lifecycle.md), § 2. A local task without Git may also use these artefacts. A helper does not replace the implementation under test or a mandatory check and does not imitate the result.

Respect the assigned scope and powers. In a review, make edits only under a separate assignment.
