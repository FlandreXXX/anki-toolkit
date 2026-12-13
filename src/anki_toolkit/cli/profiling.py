"""Профилирование только явно выбранного вызова."""

import argparse
import cProfile
import json
import marshal
import sys
import tracemalloc
from collections.abc import Callable
from time import perf_counter_ns, process_time_ns

from anki_toolkit.core.diagnostics import Trace, current, operation, private_opener

from .arguments import InvalidInput, local_path


def _save_trace(trace: Trace, args: argparse.Namespace) -> None:
    """Сохранить трассу, не вытесняя первичное исключение отказом записи."""
    primary = sys.exc_info()[1]
    try:
        trace.save(local_path(args.trace_output))
    except OSError as error:
        if primary is None:
            raise
        primary.add_note(f"Не удалось сохранить трассу: {error}")


def observe(args: argparse.Namespace, run: Callable[[argparse.Namespace], int]) -> int:
    if not 1 <= args.trace_limit <= 1000000 or not 1 <= args.trace_bytes <= 64 * 1024**2:
        raise InvalidInput
    trace = (
        Trace(
            detailed=args.detailed,
            components=tuple(args.trace_component),
            requests=tuple(args.trace_request),
            limit=args.trace_limit,
            size=args.trace_bytes,
        )
        if args.trace_output
        else None
    )
    used = peak = 0
    profiler = None
    if args.profile:
        if tracemalloc.is_tracing() or sys.getprofile():
            raise InvalidInput
        local_path(args.profile).mkdir(mode=0o700)
        profiler = cProfile.Profile(timer=process_time_ns, timeunit=1e-9)
    token = current.set(trace)
    started = perf_counter_ns()
    try:
        if profiler:
            tracemalloc.start()
            profiler.enable()
        with operation("cli", args.pitch_command):
            code = run(args)
            if trace:
                trace.event("cli", "exit", str(code))
    finally:
        current.reset(token)
        elapsed = perf_counter_ns() - started
        if profiler:
            try:
                profiler.disable()
                used, peak = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
        if trace:
            _save_trace(trace, args)
    if profiler:
        with open(local_path(args.profile / "profile.prof"), "xb", opener=private_opener) as file:
            profiler.create_stats()
            marshal.dump(profiler.stats, file)
        rows = sorted(profiler.getstats(), key=lambda row: row.inlinetime, reverse=True)
        top = [
            {
                "function": getattr(row.code, "co_name", str(row.code)),
                "calls": row.callcount,
                "cpu_seconds": row.inlinetime,
            }
            for row in rows[:15]
        ]
        with open(
            local_path(args.profile / "summary.json"), "x", encoding="utf8", opener=private_opener
        ) as stream:
            json.dump(
                {
                    "version": 1,
                    "boundary": args.pitch_command,
                    "wall_ns": elapsed,
                    "python_bytes": used,
                    "peak_bytes": peak,
                    "top": top,
                },
                stream,
            )
    return code
