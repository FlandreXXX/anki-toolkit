"""Остановка дерева процессов, запущенных обработкой звука."""

import subprocess
from contextlib import suppress
from typing import Any


def kill_tree(process: subprocess.Popen[Any], timeout: float = 1.0) -> None:
    """Завершить процесс с потомками; без psutil завершается только process."""
    try:
        import psutil
    except ImportError:
        psutil = None
    children: list[Any] = []
    if psutil is not None:
        with suppress(psutil.Error):
            children = psutil.Process(process.pid).children(recursive=True)
    with suppress(OSError):
        process.kill()
    if psutil is not None:
        for child in children:
            with suppress(psutil.Error):
                child.kill()
        if children:
            psutil.wait_procs(children, timeout=timeout)
    with suppress(OSError, subprocess.TimeoutExpired):
        process.wait(timeout=timeout)
