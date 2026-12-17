"""Общие операции ограниченного времени жизни дочерних процессов."""

import subprocess
from contextlib import suppress
from threading import Lock
from typing import Any

POLL = 0.05


def stop(process: subprocess.Popen[Any], timeout: float = POLL) -> bool:
    if process.returncode is not None:
        return True
    with suppress(OSError):
        process.kill()
    try:
        process.wait(timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return True


def reap(pending: set[subprocess.Popen[Any]], lock: Lock) -> list[subprocess.Popen[Any]]:
    stopped: list[subprocess.Popen[Any]] = []
    with lock:
        for process in tuple(pending):
            if stop(process, 0):
                pending.remove(process)
                stopped.append(process)
    return stopped
