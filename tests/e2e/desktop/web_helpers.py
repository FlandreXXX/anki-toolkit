"""Ожидание событий Qt и результатов JavaScript в приёмке Anki."""

from importlib import import_module

qt = import_module("aqt.qt")


def wait_until(predicate, seconds=20):
    timer = qt.QElapsedTimer()
    timer.start()
    while not predicate():
        if timer.elapsed() >= seconds * 1000:
            raise TimeoutError("Истекло время ожидания Anki")
        loop = qt.QEventLoop()
        qt.QTimer.singleShot(40, loop.quit)
        loop.exec()


def evaluate(web, script):
    results = []
    web.evalWithCallback(script, results.append)
    wait_until(lambda: results)
    return results[0]
