# Reliability and performance (Надёжность и производительность)

This reference covers runtime behaviour, trust boundaries, resources, asynchrony and concurrency, and measurement. It supplements the task contract and the project checks without introducing a separate mandatory testing system of its own.

## Exceptions and failure (Исключения и отказ)

- Catch only the exceptions you can actually handle, and as narrowly as possible. `except Exception: pass` and a bare `except:` hide defects, including `KeyboardInterrupt` and `SystemExit` (the latter inherit from `BaseException`, so a bare `except` intercepts them).
- Do not suppress an error for the sake of "resilience". If the failure can be handled, handle it meaningfully and log it with context. If it cannot, let it surface.
- Add context when re-raising through `raise NewError(...) from exc` so that the chain of causes is preserved. Do not lose the original exception and do not replace it with a message string.
- Create your own exception hierarchies for a library's public API so that the caller can classify the failure. Do not force the consumer to parse the message text as a stable interface.
- Do not use exceptions as ordinary control flow on a hot path: it is expensive and hides the intent. An exception for an exceptional situation is normal; an exception instead of an `if` is not.
- Choose `ValueError`, `TypeError`, `KeyError`, `LookupError`, `RuntimeError` by meaning. A `KeyError` from a missing key and `None` from a missing value are different contracts; choose deliberately.
- Returning `None` on error together with a valid `None` as a result is an ambiguous contract. Prefer an exception, a sentinel object or an explicit `Result`-like type if the project uses one.
- `assert` is not error handling: it is disabled by the `-O` flag. Do not rely on it in production.
- When working with `finally` remember: a `return` or `raise` inside `finally` suppresses the original exception. Use `finally` only to release resources.

## Resources and context managers (Ресурсы и контекстные менеджеры)

- Release files, connections, locks and pools on every exit path. Use `with` (and `async with` in async code) instead of manual `try/finally`.
- Do not leave a file open unnecessarily: `Path.read_text()`/`write_text()` are convenient but read everything. For large files iterate line by line or in chunks.
- Shape your own resource as a context manager: through `contextlib.contextmanager` for the simple case, or a class with `__enter__`/`__exit__` if an object is needed. For a group of resources use `contextlib.ExitStack`.
- In async code do not mix blocking calls with the event loop. Move blocking I/O, `time.sleep`, heavy computation and synchronous libraries into `asyncio.to_thread` or an executor pool; use `asyncio.sleep` instead of `time.sleep` inside a coroutine.
- Every created task and timer must have an owner: who will await it, who will cancel it and who will handle the exception. A "forgotten" task (`asyncio.create_task` without keeping a reference and awaiting it) loses the error and can be collected by the garbage collector at the wrong moment. Keep references and use a `TaskGroup` or an explicit `await`.
- Do not create a `ClientSession`/`httpx.AsyncClient`/connection per request: reuse the pool if the library supports it.
- On cancellation (`asyncio.CancelledError`) do not swallow it: it is not an error but a cancellation signal. Release the resources and re-raise it.

## Concurrency (Конкурентность)

- Distinguish the kinds of load: `asyncio` and threads for I/O, processes for CPU-bound work. The GIL does not make CPU load faster in threads; in Python 3.13+ a GIL-free mode exists but requires a separate build and is not the default behaviour. The exception is CPU work that releases the GIL (many NumPy operations): threads parallelise it without serialising data into processes.
- A shared mutable object between threads requires a lock. `queue.Queue` is the standard way to pass data between threads; do not synchronise manually with a list and flags.
- Limit the degree of parallelism: `asyncio.Semaphore`, `ThreadPoolExecutor(max_workers=...)`, `ProcessPoolExecutor`. Do not start an unlimited number of tasks on unlimited input.
- The iteration order of a `set` is undefined, and the completion order of parallel tasks is not guaranteed. The iteration order of a `dict` is insertion order, and it **does not depend** on the key type: the dictionary preserves it even with non-string keys (Python 3.7+). It is sets and concurrent completion that break the order, so collect results tied to the task rather than by completion order when order is part of the contract; for sets, set the order explicitly (`sorted`) where it matters.
- Data races in Python are real and do not always show up in tests. Do not treat the "atomicity" of an operation on a dictionary as sufficient synchronisation for a complex invariant group.

## Untrusted data, paths and secrets (Недоверенные данные, пути и секреты)

- Validate external data at the boundary before use. Besides syntax, validate the meaning, the ranges, the permitted variants and the size limits before large memory allocations or work with disk and network.
- `eval`, `exec`, `pickle`, `marshal`, `shelve` and `yaml.load` without a safe loader execute or restore arbitrary code. Never apply them to untrusted data. Use `yaml.safe_load` instead of `yaml.load`.
- `subprocess` without `shell=True` is the default rule. If `shell=True` is unavoidable, the arguments must be fixed; never interpolate user input into the command line.
- For filesystem paths check that the permitted operation stays inside the designated root, taking separators, `..`, symbolic links and case into account. `Path.resolve()` and `os.path.normpath` normalise the form but do not by themselves restrict access. Compare the resolved path with the root via `Path.is_relative_to` (3.9+) after resolution and take `symlink`/`realpath` into account. `Path.walk` is **not** a protection against escaping the root: it traverses the tree from the given directory, but it does not restrict the path and does not prevent escaping through symbolic links when `follow_symlinks=True`. Moreover, `Path.walk` assumes that the directory structure does not change during the traversal: a directory from `dirnames` replaced by a link will still be traversed even with `follow_symlinks=False`. Any preliminary path check is a check at the moment of checking, not a guarantee at the moment of use: the directory structure can change between `resolve()`/`is_relative_to()` and `open` (TOCTOU). Choose the degree of protection by the threat model: for untrusted input, forbid following links and work through a file descriptor of an opened directory (`os.open` with `O_NOFOLLOW`/`O_DIRECTORY` where available, `dir_fd`), and on Windows take junctions and the absence of some of these flags into account. There is no single portable way that guarantees safety under all races; do not present one technique as universal protection.
- Respect the distinction between a filesystem path and a protocol path with the `/` separator. For portability take the actual differences between Linux, Windows and WSL into account.
- Bound the operations that can consume unlimited resources: response body size, number of records, nesting depth, timeout, number of retries and concurrent requests.
- In `re` use precompiled patterns with care about catastrophic backtracking (ReDoS). Do not feed untrusted input into a pattern with nested quantifiers; bound the input length.
- Do not put tokens, passwords, private keys, personal data or raw input into logs if it may contain secrets. Mask sensitive values at the logging boundary. Log through `logging`, not `print`; do not log the `repr` of objects containing secrets.
- Randomness: `secrets` and `os.urandom` for tokens, passwords and identifiers, `random` only for tasks unrelated to security. Compare secrets with `hmac.compare_digest`, not with `==`.
- Do not weaken validation to speed up execution or to accept one problematic example. Fix the cause at the level of the shared contract and keep a clear refusal for inadmissible input.

## Checks in a Python project (Проверки в Python-проекте)

- Lint and format: `ruff check` and `ruff format --check` (or the project's formatter). Read the `[tool.ruff]` configuration in `pyproject.toml`: `target-version`, `line-length`, `lint.select` and `lint.ignore` determine the applicable rules. Do not disable a rule instead of fixing the code.
- Types: run the checker configured in the project — `basedpyright`, `mypy` or `pyright`. The mode is set by the configuration (`typeCheckingMode`, `strict`, `disallow_untyped_defs` and the like), so "strict mypy" and "strict basedpyright" are different rule sets. Do not invent flags: check the configuration and the help of the installed version.
- Tests: `pytest` on the affected tests, pointwise where possible (`pytest path::test_name`). Report the actual results, including skips and environment errors. The details of choosing checks are in the `testing` skill.
- Useful diagnostic modes: `python -X dev` (enables development checks and warnings), `-W error` (warnings as errors), `PYTHONASYNCIODEBUG=1` for debugging async code. Apply them in proportion to the change, not always.
- Do not install or change tools, the linter configuration or dependencies without an assignment. If a check is unavailable in the environment, say so plainly rather than presenting the absence of a result as success.

## Measure only justified optimisation (Измеряй только обоснованную оптимизацию)

- Do not make unnecessary network requests and repeated conversions. Avoid obvious needless allocations and copies if reducing them does not complicate data ownership or control flow. To optimise, pin down the real problem, a representative load and the expected result. Do not introduce caching (`functools.lru_cache`, `cachetools`), manual memoisation or concurrency without measurements or another confirmed reason.
- A cache is a responsibility for invalidation and memory. `functools.cache` and `functools.lru_cache(maxsize=None)` are **not bounded in size**: they grow without limit with the number of distinct arguments. Only `lru_cache` with a finite `maxsize` bounds the number of entries. All of them require hashable arguments and hold references to the arguments and results until the entry is evicted or the cache is cleared (`cache_clear`), so a long-lived process accumulates memory. When decorating a method, `self` becomes part of the cache key: instances are kept alive, and the cache remains a property of the function rather than a separate store of each instance. Check this before applying and measure the actual size.
- For a bottleneck use `time.perf_counter`, `timeit` for micro-measurements, `cProfile`/`profile` for a call profile, `tracemalloc` for memory and `py-spy` for a profile of a running process. Choose the tool for the symptom.
- Measure comparable conditions: the same input, the same environment, warm-up. A single fast run does not prove a speed-up.
- Do not demand a profile or a benchmark for every edit. Choose the check in proportion to the changed path and the confirmed risk, respecting the project owner's checks.

Documentation: [`logging`](https://docs.python.org/3/library/logging.html), [`asyncio`](https://docs.python.org/3/library/asyncio.html), [`contextlib`](https://docs.python.org/3/library/contextlib.html), [`pathlib`](https://docs.python.org/3/library/pathlib.html), [`subprocess`](https://docs.python.org/3/library/subprocess.html) — the security section, [`secrets`](https://docs.python.org/3/library/secrets.html), [`tracemalloc`](https://docs.python.org/3/library/tracemalloc.html), [`cProfile`](https://docs.python.org/3/library/profile.html).
