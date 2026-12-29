"""Остановка дерева процессов, запущенных обработкой звука."""

import subprocess
from contextlib import suppress
from typing import Any

import psutil


def kill_tree(process: subprocess.Popen[Any], timeout: float = 1.0) -> None:
    """Завершить процесс с потомками, не ожидая их бесконечно."""
    try:
        children = psutil.Process(process.pid).children(recursive=True)
    except psutil.Error:
        children = []
    with suppress(OSError):
        process.kill()
    for child in children:
        with suppress(psutil.Error):
            child.kill()
    if children:
        psutil.wait_procs(children, timeout=timeout)
    with suppress(OSError, subprocess.TimeoutExpired):
        process.wait(timeout=timeout)
