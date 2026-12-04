# Idiomatic Python (Идиоматичный Python)

Choose a construct by its semantics and by the minimum Python version you support. Check it against the surrounding code and the task contract. [PEP 8](https://peps.python.org/pep-0008/) defines the baseline style and [The Zen of Python](https://peps.python.org/pep-0020/) gives readability guidance, but neither overrides the project requirements and the linter settings adopted in it.

## Modules, packages and the public API (Модули, пакеты и публичный API)

- Keep related types and behaviour together. A module name should be short and specific. A subpackage is justified when it has its own responsibility. Do not create `utils`, `helpers`, `common` or `misc` as a home for unrelated functions: such a module turns into a dumping ground and a source of circular imports.
- Export only the names that are needed. The absence of an explicit `__all__` does not make internal names private, and an unnecessary `__all__` only widens the public surface. Follow the privacy convention (`_internal`) consistently.
- Avoid heavy work at import time: reading files, network access, starting processes, changing global state. Importing a module must not be a hidden side effect. Make lazy initialisation explicit.
- Do not fight circular imports with hacks such as an `import` inside a function until the cycle is confirmed. A cycle points to a wrong responsibility boundary; fix the boundary.

## Type annotations (Аннотации типов)

- Annotate public functions and methods, data structures and non-trivial internal boundaries. Trivial local variables may stay unannotated when the type is obvious.
- Type checking is a separate layer, not a runtime guarantee. Annotations do not validate input, do not perform coercion and do not replace checks at the boundary of untrusted data.
- Choose modern syntax when the project's minimum version supports it: `list[int]` instead of `typing.List` (3.9+), `X | None` instead of `Optional[X]` in annotations (3.10+), `typing.Self` (3.11+), the `type` operator for aliases and `typing.override` (3.12+). Do not mix both styles in one file without a reason — follow the rest of the code.
- Use `Protocol` for a structural contract, `ABC` when a shared implementation or an explicit hierarchy is needed, `TypedDict` for dictionaries with a fixed set of keys, `Literal` for closed sets of values, `Final` for constants, `Annotated` for metadata that does not change the type.
- The runtime semantics of annotations depend on the version: before lazy evaluation appeared ([PEP 649](https://peps.python.org/pep-0649/), Python 3.14) annotations are evaluated when the function is defined. If the code reads `__annotations__` (dataclasses, pydantic, FastAPI, DI containers), check the behaviour on the target version rather than relying on memory.
- Enable `from __future__ import annotations` deliberately: it turns annotations into strings and changes the result of `typing.get_type_hints` in non-obvious cases. Do not add it mechanically.
- `Any`, `# type: ignore` and `cast` are assertions that disable checking. Keep them pointwise, justified and, where that is the convention, with the reason stated.

## Values, mutability and ownership (Значения, изменяемость и владение)

- Do not use a mutable value as a default (`[]`, `{}`, `set()`): the object is created once and shared between calls. The default is `None` with explicit creation inside the function.
- Arguments are passed by reference to an object. A function that mutates a passed list or dictionary mutates the caller's data. If the mutation is not part of the contract, work on a copy deliberately: `list(x)`, `dict(x)`, `copy.copy` for a shallow copy and `copy.deepcopy` for a deep one. A deep copy is expensive and not always needed.
- Distinguish shallow and deep copies for nested structures: a copy of the outer list leaves the inner objects shared.
- Class attributes declared with mutable values are shared by all instances. Create mutable instance state in `__init__`.
- `is` compares identity, `==` compares value. For `None`, `True` and `False` use `is`/`is not`. For numbers, strings and other values use `==`. Do not rely on small-integer caching and string interning as a contract.
- Distinguish "absent" from "empty": `None` and `[]` are different states. If the contract distinguishes them, check `is None` explicitly rather than through the truthiness of the value.
- Comparison with `float`: exact equality is almost always a mistake. Compare with a tolerance (`math.isclose`) or use `decimal.Decimal` where decimal arithmetic is needed, for example for money.

## Data models and collections (Модели данных и коллекции)

- Choose the data model by need: `dataclass` for an aggregate of fields, with `frozen=True`, `slots=True` and `order=True` when needed; `NamedTuple` for a lightweight immutable structure with tuple behaviour; a regular class when invariants in the constructor and custom logic are needed; `Enum` for a closed set of values instead of "magic" strings and numbers.
- Do not mix external validation and type coercion with the domain model without a reason: a validation library (for example pydantic) belongs at the boundary of untrusted data, not as a universal replacement for dataclass throughout the code.
- Prefer list, set and dictionary comprehensions to manual accumulation in simple transformations. For large or early exits use generator expressions and `itertools` so that the whole sequence is not materialised in memory.
- Use the appropriate structures instead of hand-rolled emulation: `collections.defaultdict`, `Counter`, `deque` (double-ended queue), `heapq` (priority queue), `bisect` (search in a sorted list), `array`/`numpy` (dense numeric data). Do not reinvent them on top of a list when the task matches.
- Use `enumerate` to iterate by index and `zip` for parallel traversal (with `strict=True` where needed, 3.10+). Do not index a collection manually when only the element is needed.
- Dictionary element order has been preserved since Python 3.7, but do not rely on order where it is not part of the contract. For sets the order is undefined: if order affects the output, set it explicitly.

## Strings, paths and output (Строки, пути и вывод)

- Prefer f-strings for formatting. For logs use lazy formatting through `logging` (`logger.info("x=%s", x)`) so that the string is not built while the level is disabled.
- For paths use `pathlib.Path` rather than manually joining strings with separators. Distinguish a filesystem path from a format path or URL. `Path.resolve()` makes a path absolute, but by itself does not prove that it stays inside the permitted root — check that separately.
- For reading and writing specify the encoding explicitly (`encoding="utf-8"`); do not rely on the machine locale. For binary data use the `rb`/`wb` modes.
- `assert` is meant for checking developer invariants and is disabled when running with `-O`. Never use it to validate user input or to check permissions.

## Serialisation and external data (Сериализация и внешние данные)

- The `json` module does not serialise `datetime`, `Decimal`, sets, dataclass without explicit conversion or arbitrary objects. Do the conversion explicitly rather than with `default=str`: implicit coercion loses the type and masks schema errors.
- The standard `json` writes `NaN` and `Infinity`, which are outside the JSON specification. For exchange with external systems this can break compatibility.
- Preserve the distinction between `null`, an absent key and an empty collection: for an external schema these are different states. Do not normalise them silently.
- When parsing numbers take precision into account: by default `json` parses fractional numbers into `float`. For money and large integers use `parse_float=Decimal`, `parse_int` or an explicit schema.
- Do not parse `pickle`, `yaml.load`, XML and archives from untrusted sources without a safe mode. Details are in the material on reliability and security.
- `tomllib` (3.11+) reads TOML but does not write it. Do not use that as an argument for your own parser if writing is needed: take the library the project supports.

## Compatibility with the Python version (Совместимость с версией Python)

- Check the minimum supported version in `requires-python` in `pyproject.toml` (or `python_requires` in `setup.py`), `target-version` in the ruff configuration, the CI matrix and the target environments. Use only syntax and APIs available in that version.
- The `Programming Language :: Python :: X.Y` classifiers, `requires-python` and the matrix actually tested must agree. A mismatch is a configuration defect, not a formatting detail.
- Do not raise the minimum version just because a new feature is convenient. Raising `requires-python` is a change to the package's public contract.
- Do not fix the current Python version in this guide as a permanent requirement.
