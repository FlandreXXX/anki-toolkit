# Designing Python code (Проектирование Python-кода)

Choose the structure that is easiest to read, change and use correctly. The number of lines does not measure simplicity. First check what problem the proposed boundary or abstraction solves. [PEP 8](https://peps.python.org/pep-0008/) and "The Zen of Python" are useful as clarity guidance, but they describe the style of the language, not a mandatory architecture for a particular project.

## Module and package boundaries (Границы модулей и пакетов)

- Keep together the code that changes for one reason and owns shared rules. A module should represent a comprehensible capability, and its public API should be the external contract that is needed.
- Direct dependencies towards the owner of the rule. Do not create a second source of truth, a forwarding layer or a circular import for the sake of symmetry. Keep dependencies and data passing explicit.
- Extract a package, a protocol (`Protocol`) or a layer when it establishes a real boundary of responsibility, data or implementation replacement. Do not impose Clean Architecture, SOLID, DDD or a directory structure regardless of the size and needs of the task.
- A package in Python is also a unit of installation and import. An extra nesting level complicates imports, tool configuration and stack traces. Add it when an independent responsibility appears.
- Do not introduce an engine, a DSL, pluggability, a settings system and a shared platform for hypothetical consumers. The absence of a second consumer does not cancel an abstraction that the existing contract needs.
- Do not split functions and modules by fixed numeric limits. Separate them when that clarifies an independent task or allows a specific part to be changed safely.

For a typical package structure consult the [Python Packaging User Guide](https://packaging.python.org/en/latest/) and the project configuration. Import rules in the project may be defined by a linter (for example `isort`/`ruff` with relative imports forbidden) — follow them.

## Abstractions on demand (Абстракции по необходимости)

- Start with a concrete function or class. Introduce a `Protocol` or an `ABC` when the behaviour must be separated at a real boundary or replaced at the call site. Do not add an interface just for mocks and do not declare it before a consumer exists.
- Duck typing in Python is often sufficient: if one method is needed, do not demand a whole interface. A `Protocol` is needed when the contract is worth pinning down for type checking and for the reader.
- Prefer composition over inheritance. Inheritance is justified by a genuine "is a" relation and a shared invariant. Mixins that glue together unrelated behaviour make the hierarchy opaque.
- Dependency injection does not have to be a framework. A function or constructor parameter is usually enough. Global singletons and import-time initialised state make testing harder and hide dependencies.

## Patterns on demand (Паттерны по необходимости)

Use a pattern when it makes an existing requirement clearer. First name the problem, then the criterion for applying it and the simplest mechanism that already covers the task.

| Problem | Pattern | Applicability criterion | Simpler option |
| --- | --- | --- | --- |
| Algorithm selection gets harder as the set of modes grows | Strategy | The variants are independent and the selection conditions keep growing | A dictionary of functions or `match` for a small stable selection |
| The external API contract differs from the internal one | Adapter | The conversion must be isolated at a real boundary | A direct call when the conversion is unambiguous and appears in one place |
| Shared behaviour has to be repeated around many functions | Decorator | The wrappers must combine independently | `contextlib.contextmanager` or plain code before and after the call |
| Creation rules spread across call sites | Factory | Invariants must be checked or one of several variants selected | A constructor function or a `dataclass` |
| Replacing an implementation or a resource depends on the calling code | Explicit dependency injection | Passing the dependency matches a real boundary | Direct use of a concrete dependency when replacement and passing are not needed |
| Application code must not depend on data access details | Repository | The storage contract separates the real store or its semantics | A call to a concrete storage client without an extra interface |
| One wrapper has to be applied to many handlers | Function decorator or middleware | A single wrapping mechanism exists in the framework in use | A plain function around one call |
| Processing consists of separate ordered stages | Pipeline | The stages have independent meaning or their own stopping rules | Consecutive function calls for a short fixed chain |
| Parallel work must be limited by the number of workers | Worker pool | The tasks are independent and the number of concurrent tasks must be limited | A sequential loop for a small volume or an already limited number of tasks |
| Permitted transitions between states must be enforced | State machine | The behaviour depends on the previous state and not all transitions are permitted | `Enum` and `match` for simple transitions |
| Optional constructor parameters are hard to maintain | Explicit configuration | There are many options, they are independent and calls must grow compatibly | Parameters, a `dataclass` with defaults or `@classmethod` builders |
| An action must be passed as data | Command | Actions must be queued, stored or selected separately from the call | A function reference for an immediate action |

Do not introduce a `Protocol` and a factory for a single function without a responsibility boundary. Do not create a state machine for an arbitrary flag. If mode selection fits `match` over an `Enum`, the Strategy pattern only adds layers.

## Fix the cause (Исправляй причину)

If the problem showed up on rare input, fix the shared rule that failed. Do not add a branch for the specific example, do not suppress the exception, do not weaken checks or tests and do not mask data loss with a fallback mechanism. A fallback path is justified when it is part of the contract and has defined behaviour on failure. Unbounded retries do not fix the failure condition.

Do not suppress linter and type diagnostics for the sake of a "green" run. `# noqa: <code>` and `# type: ignore[<code>]` are allowed pointwise and with the rule stated; `ignore = [...]` in the configuration is only a deliberate project decision, not a way to silence a message you do not want to deal with.

Preserve the existing guarantees and verifiable contracts. Choose a permissible compromise within the agreed guarantees and scope yourself; if it changes the agreed guarantees or goes beyond the scope, agree it first according to `AGENTS.md`. Do not leave a workaround, a temporary branch or a dead implementation behind once the fix is complete.

## Literals and comments (Литералы и комментарии)

Do not extract every literal into configuration or a named constant. Name a value when the name explains the meaning or expresses a shared invariant. Mutable user, test and environment data must not end up in production logic. Fixed protocol values are acceptable when their meaning is obvious.

Write a comment about the cause, the contract or the invariant that is not clear from the code. Do not retell obvious behaviour. A docstring is useful for a public API and a non-trivial contract; it must not repeat the signature. Check the docstring style (format, presence of `Args`/`Returns`/`Raises`) against the project and its documentation linter instead of introducing your own.
