# Reuse and dependencies (Переиспользование и зависимости)

Use this reference when choosing between the code you already have, the Python standard library, the current dependencies, a new library and your own implementation. Check behaviour against the contract that is needed and against the versions the project actually uses.

## Find the owner of the current contract (Найди владельца действующего контракта)

- Before writing a new mechanism, find the definitions, the calling code, the tests, the external formats and the project rules. Establish on your own who owns the behaviour and which consumers depend on it. For semantics use symbol navigation (Serena), not just text search.
- Reuse an existing function or type if the semantics match, including exception handling and edge cases. Extend the canonical owner of the rule if that is what should be responsible for the new behaviour.
- Do not merge outwardly similar rules with different contracts just to reduce lines or the number of functions. Keep separate implementations while their meaning really differs.
- If the shared mechanism does not support the required case, fix or extend it at the correct boundary. Do not add a parallel implementation, a local workaround or a special condition for one example.
- Check the standard library before third-party packages: `functools`, `itertools`, `collections`, `contextlib`, `dataclasses`, `pathlib`, `asyncio`, `concurrent.futures`, `subprocess`, `shutil`, `tempfile`, `logging`, `decimal`, `datetime`, `zoneinfo`, `sqlite3`, `http`, `json` cover more than it seems. This is an order of investigation, not a ban on a library.

## Choose a library by the required behaviour (Выбери библиотеку по требуемому поведению)

First check the documentation and sources of the package version available to the project. A library's name does not confirm that it preserves the data you need, accepts the grammar you need or provides the guarantees you need.

| Task | Where to start | When to consider another option |
| --- | --- | --- |
| HTTP requests | The standard client is usually not enough for production: `urllib.request` covers simple cases but does not give convenient connection, timeout and retry management | If the project already uses `httpx`/`requests`/`aiohttp`, use it. For new projects with async code `httpx` is usually appropriate. Choose by the task contract and the repository rules; the rules for timeouts, retries and cancellation are in [reliability and performance](reliability-and-performance.md). |
| HTTP server | Use the framework adopted in the project (FastAPI, Flask, Django, Starlette) | Do not write your own server on top of `http.server` for production. Compare options by contract, not by popularity. |
| Validation and data schemas | `dataclasses` plus explicit checks, or pydantic if the project already uses it | pydantic is appropriate at the boundary of untrusted external data. Do not turn the domain model into a validation schema without need. |
| Configuration | An explicit loading function and `os.environ`; `python-dotenv` if the project has adopted it | Do not add a library to read a single parameter. Do not store secrets in the repository. |
| CLI | `argparse` for a simple interface | For nested commands, generated help and typed arguments compare `click`/`typer` with the project's current dependencies. |
| Date and time, time zones | `datetime` + `zoneinfo` (3.9+); UTC inside, local time at the boundary | Do not store naive `datetime` without a zone where the time is compared between systems. |
| Money and decimal arithmetic | `decimal.Decimal` and integer minor units | `float` for money is a defect. |
| Paths | `pathlib` for the filesystem, `PurePosixPath` for protocol paths with `/` | If a file API or protocol defines special rules. The check "stay inside the root" is a separate operation. |
| JSON | `json` for data exchange | For schema validation and fast parsing compare `pydantic`, `msgspec` or `orjson`, if that is allowed by the project rules and matches the contract. Remember the differences in handling `NaN` and number precision. |
| TOML | `tomllib` (3.11+) for reading | Writing TOML is a separate library; assess the need and admissibility by the project rules. |
| YAML | A supported third-party parser (`PyYAML` in the safe `safe_load` mode, `ruamel.yaml` to preserve comments and order) | Do not use `yaml.load` without a safe loader on untrusted data. Do not replace full YAML with a simplified parser of your own. |
| CSV | `csv` | For specific dialects check the `csv` parameters before writing your own parser. |
| Async concurrency | `asyncio` for I/O, `asyncio.TaskGroup` (3.11+) to manage a group of tasks | For work limited by CPU performance and the GIL use processes (`concurrent.futures.ProcessPoolExecutor`), not threads and not `asyncio`. If the operation releases the GIL (many NumPy operations), threads give parallelism without serialising large arrays into processes. |
| Cryptography and TLS | `ssl` for TLS, `hashlib`, `hmac`, `secrets` for cryptographically strong randomness | Do not implement cryptographic primitives yourself. `random` is not suitable for tokens and passwords — use `secrets`. |

There is no requirement to choose only the standard library or to add a library for every operation. For a simple operation the cost of a new dependency may exceed its benefit. For formats, protocols and algorithms with a complex grammar or high consequences of error, a mature implementation is preferable if it matches the contract.

## Assess a new dependency (Оцени новую зависимость)

Compare the full cost of the dependency with the cost of a maintained implementation of your own, including handling of format edge cases, updates, vulnerability fixes and compatibility. Check the facts against the documentation, the code and the metadata of the specific version.

- Whether the API supports every behaviour that is needed without hidden data loss or a contract change.
- Whether the licence is compatible with distribution of the project and its rules.
- Whether there are clear signs of maintenance: published versions, documentation, a backwards compatibility policy.
- Whether the library supports the project's minimum Python version and target OSes; whether it pulls in C extensions that require compilation.
- Whether vulnerabilities are known in the chosen version and how the project will be able to receive security updates.
- Which transitive dependencies, platform restrictions and build requirements it adds.
- What the cost of integration, diagnosis, updating and further maintenance of the API is.

Do not judge suitability by popularity, the date of the last commit or a short example alone. Take the specific version and the actual call path into account. Justify the choice yourself and establish the admissibility of adding a new dependency according to `AGENTS.md`, section "Python: LSP and checks", before changing the dependency list; turn to it only under its general conditions.

## Project dependencies (Зависимости проекта)

Do not assume the project structure. First determine what is actually used: `pyproject.toml`, `uv.lock`, `poetry.lock`, `requirements*.txt`, `Pipfile`, `pdm.lock`, `setup.py`.

- Do not edit the dependency lock file by hand. Make the changes with the project manager's standard tools (`uv add`, `uv lock`, `poetry add`, `pip-compile`), and then review all changes to that file.
- Distinguish direct and transitive dependencies. Pinning the version range of a direct dependency is a decision about the contract, not cosmetics. Do not pin an exact version without a reason, but also do not leave an unlimited range where incompatible majors are known.
- Separate dependency groups (runtime, development, tests, documentation) if the project does so. Do not add a test package to the runtime dependencies.
- Take environment markers and extras into account (`sys_platform`, `python_version`, `extra == ...`) when a dependency is conditional.
- For reports on version drift use the manager's standard commands rather than manual recounting. Do not add new security tools and CI without separate agreement; apply the ones the project already has (`pip-audit`, `uv pip list --outdated`, Dependabot and the like).

Documentation: [Python Packaging User Guide](https://packaging.python.org/en/latest/), [uv](https://docs.astral.sh/uv/), [dependency specifiers (PEP 508)](https://peps.python.org/pep-0508/), [version specifiers (PEP 440)](https://peps.python.org/pep-0440/).
