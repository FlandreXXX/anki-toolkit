# Python test practices and organisation (Практики и организация Python-тестов)

This reference adds Python specifics to [test design](test-design.md):
placement, fixtures, parametrisation and running. Choose the guarantee and the level of checking
there as well; the project checks and commands come from the actual project configuration, not from here.

## Placement (Размещение)

- Place unit and component tests in `tests/` (or the directory adopted in the project)
  separately from the application; the `tests/` structure usually mirrors the structure of the
  package under test. Take the exact location from the project configuration
  (`testpaths`, `pythonpath`, the `pytest` settings).
- Integration and E2E scenarios go in separate directories (`tests/integration/`,
  `tests/e2e/`) when the boundaries of the scenario require it.
- Test data are small files next to the tests or in a shared directory
  `tests/data/`; do not generate them with a generator for the sake of "purity" if the fixture
  is naturally created by code. Secrets and real user data must not
  end up in tests.
- The file name is `test_<subject>.py`, the function name is `test_<observable behaviour>`;
  non-standard discovery is configured through `python_files`/`python_functions` in the configuration.

## Fixtures (Фикстуры)

- A fixture expresses the setup and release of a resource, not a "shared helper".
  Shape it at the level where it is actually needed: locally in the module, in the
  `conftest.py` of a directory for several modules, in the root `conftest.py` only
  for genuinely shared resources.
- Release everything created outside the owning test: a file, a connection, a temporary directory,
  a process. A `yield` fixture guarantees release when the test fails, so
  prefer it to a manual `try/finally` in the test.
- Choose the lifetime (`scope`) by the cost of the resource and by its isolation:
  `function` is the safe default; `session`/`module` only if
  the tests do not share mutable state through that resource. A shared
  mutable object in a wide-scope fixture is a frequent source of "flaky"
  tests.
- Do not hide the meaning of the scenario in a fixture with implicit side effects: the test must
  read as the behaviour under test. A factory fixture (a function returning
  an object) is appropriate when the scenarios need different configurations of one resource.
- Use `tmp_path` for a temporary directory in the test and `monkeypatch` to replace
  an attribute, an environment variable or the working directory with automatic
  restoration. No global state remains between tests.

## Parametrisation (Параметризация)

- Use `@pytest.mark.parametrize` when the cases check a shared rule with shared logic.
  Give the sub-cases `ids` that reflect the condition or the boundary so that a failure is
  readable.
- Do not merge different contracts and substantially different logic into one table: that
  makes diagnosis harder and hides which guarantee was violated.
- Boundaries and equivalence classes follow [test design](test-design.md).
  Do not inflate the set with equivalent inputs; a separate row must prove
  a new guarantee.
- Derive the expected value from the contract, not with the same algorithm that is
  under test. A "reference" computed inside the test is not
  independent evidence.

## Checking behaviour and failures (Проверки поведения и отказов)

- Check the observable result, the final state and the failure semantics; for
  exceptions use `pytest.raises` with the specific type and, where needed, with
  a check of the message or attributes. A bare `except`-like interception of any exception
  does not prove the required semantics.
- Check external boundaries at a suitable level: the real HTTP layer through the
  application's test client, the filesystem through a temporary directory. A test double
  is permissible per [choosing the implementation of a dependency](test-design.md) and must preserve
  the behaviour on which the guarantee depends.
- Do not weaken the assertion for the sake of success and do not widen tolerances without a reason. Justify a skip
  (`pytest.skip`) with a condition, not with a result.

## Running and interpretation (Запуск и интерпретация)

- Take the command and the flags from the actual project configuration (`pyproject.toml`,
  `pytest.ini`, `tox.ini`, `noxfile.py`, `Makefile`, CI). A typical pointwise run is
  `pytest path/to/test_module.py::test_name`; a full run is for when it is needed to
  verify the change.
- Read the report in full: failures, setup errors, skips, warnings and
  environment errors are different states, and not all of them mean a code defect.
  The absence of collected tests (`collected 0 items`) is not a successful run.
- Isolation and state: tests must not depend on the run order, files created
  earlier, the current working directory or the user configuration.
  Diagnose a non-deterministic test instead of "stabilising" it by retrying until it passes.
- Coverage is an indicator of risk, not a goal: the interpretation rules are in
  [regressions and coverage](regression-and-coverage.md). Apply a threshold and a growth requirement
  only if the project sets them.

## Real external components are needed (Нужны реальные внешние компоненты)

If the guarantee cannot be confirmed without a real environment, use an isolated
stand per the [Docker stand lifecycle](docker-e2e-stands.md). Docker is not needed
for every unit and component test and does not replace a narrower level
that reliably checks the same contract.

## Checking against the version and primary sources (Сверка с версией и первичные источники)

Check the available API, flags and behaviour against the actual version of `pytest` in the project
environment, not from memory: capabilities and defaults change between
versions. The exact set of plugins and settings comes from the project configuration.

- [pytest documentation](https://docs.pytest.org/) — fixtures, parametrisation,
  temporary directories, `monkeypatch`.
- [Standard library: `unittest`](https://docs.python.org/3/library/unittest.html)
  and [`tempfile`](https://docs.python.org/3/library/tempfile.html) — if the project
  uses them instead of `pytest`.
