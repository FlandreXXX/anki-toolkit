---
name: python-best-practices
description: Apply when designing, writing, changing, refactoring or reviewing Python code, including tests, type annotations and tool configuration. Helps choose idiomatic, reliable and maintainable solutions. A review stays a check without edits unless the user assigned them separately. Do not apply to tasks without Python, to pure Git operations or to CodeRabbit setup.
---

# Python development practices (Практики разработки на Python)

Apply this skill together with the repository instructions. It adds Python specifics to the general Ponytail methodology and is useful without it. Neither this skill nor a review extends the agreed scope and powers.

## Order of work (Порядок работы)

1. Determine what was assigned: development, refactoring or review only. Establish the contract, the boundaries, compatibility and limitations on your own from the assignment, the code, the tests and the sources; turn to others only under the conditions in `AGENTS.md`. Find the affected call sites, the existing implementations and their owners.
2. Before choosing an implementation and the dependent changes, load only the material relevant to the question. If the scope becomes clearer as the work proceeds, read the additional material before the decision it affects:
   - [Idiomatic Python](references/idiomatic-python.md) — the language, type annotations, data models, mutability, collections, serialisation and the Python version.
   - [Design and patterns](references/software-design.md) — module and package boundaries, abstractions, responsibility and the choice of patterns.
   - [Reuse and dependencies](references/reuse-and-dependencies.md) — finding owners, choosing APIs and libraries, managing project dependencies.
   - [Reliability and performance](references/reliability-and-performance.md) — exceptions, resources, asynchrony and concurrency, security and measurement.
3. After reading the needed material, choose or assess a solution, considering in order the existing implementation, the language and the standard library, the dependencies already in use, a suitable third-party library and your own code. This is an order of investigation, not a ban on a more suitable option. Compare solutions by contract, complexity and maintenance. The powers to choose and add dependencies are defined by `AGENTS.md`, section "Python: LSP and checks", and for installation by section "Assignment, scope and outcome"; do not request repeated consent for a permitted choice.
4. In development and refactoring make only the assigned changes. Preserve validation, compatibility, the reasons for errors and the integrity guarantees. Fix the cause of the defect in the shared logic. Choose permissible technical compromises yourself; a change to the agreed contract, architecture or task boundaries requires consent according to `AGENTS.md`. If only a review was assigned, check the code and the evidence, report justified findings and do not change the code.
5. Run checks in proportion to the changes and their risks, according to the project rules. The owner of the command set is `AGENTS.md`, section "Python: LSP and checks", and the actual project configuration: usually `ruff` (lint and format), the configured type checker (`basedpyright`, `mypy` or `pyright`) and `pytest` on the affected tests. Run exactly the tools and in the form defined in `pyproject.toml`, `ruff.toml`, `noxfile.py`, `Makefile` or CI, and report only the actual results. For a review, confirm the findings with concrete evidence in the code and the checks.

## Section boundaries (Границы раздела)

- Semantic navigation over Python code goes through Serena, and checks go through the project's Python tools. The exact rules for this machine are defined in `AGENTS.md` ("Code navigation" and "Python: LSP and checks"); this skill does not duplicate them and is not a second owner of the command set.
- The skill does not require a particular Python version, package manager, linter or test framework. Check the contract of the specific repository.
- Installation of tools and dependencies is governed by `AGENTS.md` in the sections from point 3; do not change `requires-python`, the linters and their rules without a direct assignment.
- Choosing sufficient checks of behaviour and the trustworthiness of evidence is the domain of the `testing` skill; an unexpected failure of a check is the domain of `systematic-debugging`.
