# Test design (Проектирование тестов)

Choose checks by the guarantee they give. A test is needed when it reduces a significant risk or confirms a contract; the mere presence of a method, a line or a separate entry point is not a reason to add a scenario.

## Establish the observable contract (Определи наблюдаемый контракт)

- Check behaviour, domain invariants and external contracts: the meaningful result, the final state, the side effects and the failure semantics where they are specified.
- Check through the available behaviour boundary, usually through the public API. Check an internal detail only if that is the only reliable way to confirm a separate invariant.
- Derive the expected result from an independent contract: a specification, the rules of the domain, an approved example or an independently verifiable property. Do not compute the expectation with the same algorithm under test, and do not treat the self-consistency of implementations as proof of correctness.
- For a disputed expected result, establish the contract on your own from independent sources; turn to the owner only under the conditions in `AGENTS.md`. Do not change the reference just because the implementation produced a different value.

## Prioritise risk (Приоритизируй риск)

First consider the violations with the greatest combination of likelihood and consequences, paying particular attention to:

- preservation and integrity of data;
- security and trust boundaries;
- transformations and validation of input;
- critical operations, errors and recovery after failure.

Take the complexity of the affected logic and the cost of an error into account. A rare scenario deserves a check if it carries an independent significant risk. Do not inflate the coverage beyond the assigned task and do not measure sufficiency by the number of tests.

## Choose scenarios by contract (Выбери сценарии по контракту)

Pick representatives of equivalence classes and range boundaries where the behaviour is the same inside a class but changes at the boundary. Use a decision table for conditions with distinguishable outcomes, state transitions for sequences of actions, and property checks when the invariant must hold for a wide set of inputs. Check a combination of conditions only if it changes the behaviour or creates a separate risk. Do not automatically enumerate all values and combinations.

For failures and errors check the consequences specified by the contract. For example, after a failure the data stays intact, a partially performed operation is rolled back or the caller receives the required error. For complex or untrusted input choose a property check or fuzzing if that verifies the invariant more reliably than a fixed list of examples. Preserve the inputs according to the [regression criteria](regression-and-coverage.md).

One table suits cases with shared checking logic. Different contracts and substantially different logic are usually clearer in separate tests. A little duplication of data is acceptable if a shared helper would hide the meaning of the scenario; do not create a universal test framework.

## Choose the level that proves the contract (Выбери уровень, который доказывает контракт)

Use the narrowest and fastest level that reliably confirms the guarantee that is needed:

- a unit test — a local deterministic rule or transformation;
- a contract test — an agreed format or interface between parties;
- an integration test — real interaction of components or an external boundary;
- an E2E test — a user or system path whose guarantee cannot be reliably confirmed by a narrower check.

Do not duplicate the same scenario at every level without separate value: each level must confirm its own guarantee. The test pyramid helps to think about granularity and the cost of feedback, but it does not set a mandatory percentage ratio of levels.

## Choose the implementation of a dependency (Выбери реализацию зависимости)

Prefer a lightweight real dependency if it can be started quickly and in isolation. If the dependency is slow, unstable or the required failure is hard to reproduce, choose a test double with the guarantee under test in mind.

- A simplified working implementation (`fake`) reproduces the substantial behaviour of the dependency, for example storing data in memory.
- A stub (`stub`) returns the specified responses or errors in order to check the reaction of the caller.
- A test double with call verification (`mock`) is appropriate when the interaction itself is part of the contract. Check the order and the number of calls only when they are significant.

A test double must preserve the behaviour on which the guarantee under test depends. For a real inter-component or external contract use a narrow check with the real implementation and isolated data.

## Sources (Источники)

- [Software Engineering at Google: Unit Testing](https://abseil.io/resources/swe-book/html/ch12.html) — behaviour instead of methods, state instead of insignificant interactions, clarity and moderate reuse of test code.
- [Software Engineering at Google: Test Doubles](https://abseil.io/resources/swe-book/html/ch13.html) — the limits of the trustworthiness of test doubles and the cases where a real implementation is useful.
- [The Practical Test Pyramid, Ham Vocke](https://martinfowler.com/articles/practical-test-pyramid.html) — test levels and the cost of feedback; apply the pyramid as a heuristic, not as a local numeric norm.
