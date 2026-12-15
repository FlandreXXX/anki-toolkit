"""Контрольный аддон live-приёмки сетевой установки словарей в штатном Anki."""

import hashlib
import json
import os
import sys
import traceback
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

PACKAGE = "anki_toolkit_local"
PHASE = os.environ.get("TOOLKIT_PHASE", "run")
ARCHIVE = Path(os.environ["TOOLKIT_ARCHIVE"])
RESULT = Path(os.environ["TOOLKIT_RESULT"])
INSTALL_LABEL = os.environ.get("TOOLKIT_INSTALL_LABEL", "Установить")
aqt = import_module("aqt")
qt = import_module("aqt.qt")
QTimer = qt.QTimer
SOURCES = (
    ("kanjium", "Kanjium Pitch Accents"),
    ("jmdict", "JMdict"),
)


def _version(name: str) -> str | None:
    try:
        return version(name)
    except PackageNotFoundError:
        return None


def _write(document: dict) -> None:
    RESULT.write_text(json.dumps(document, ensure_ascii=False, indent=2), "utf8")


def _note(step: str) -> None:
    RESULT.with_suffix(".progress").write_text(step, "utf8")


def _wait_until(predicate, seconds: float = 180.0) -> None:
    timer = qt.QElapsedTimer()
    timer.start()
    while not predicate():
        if timer.elapsed() > seconds * 1000:
            raise TimeoutError("Истекло время ожидания live-приёмки")
        loop = qt.QEventLoop()
        QTimer.singleShot(50, loop.quit)
        loop.exec()


def _evaluate(web, script: str):
    results = []
    web.evalWithCallback(script, results.append)
    _wait_until(lambda: results, 30)
    return results[0]


def _click_label(web, title: str, label: str) -> str:
    script = (
        "(function(){"
        f"const title={json.dumps(title)};"
        f"const label={json.dumps(label)};"
        "const row=Array.from(document.querySelectorAll('li.source-row')).find("
        "item=>(item.querySelector('h2')?.textContent||'').trim()===title);"
        "if(!row)return 'no-row';"
        "const button=Array.from(row.querySelectorAll('button')).find("
        "item=>(item.textContent||'').includes(label));"
        "if(!button)return 'no-button';"
        "if(button.disabled)return 'disabled';"
        "button.click();return 'clicked';"
        "})()"
    )
    timer = qt.QElapsedTimer()
    timer.start()
    while True:
        status = _evaluate(web, script)
        if status != "disabled" or timer.elapsed() > 30_000:
            return status
        loop = qt.QEventLoop()
        QTimer.singleShot(100, loop.quit)
        loop.exec()


def _install_candidate() -> dict:
    addons = import_module("aqt.addons")

    manager = aqt.mw.addonManager
    result = manager.install(str(ARCHIVE))
    if not (isinstance(result, addons.InstallOk) and result.compatible):
        raise RuntimeError(f"Anki отклонила установку дополнения: {result!r}")
    meta = manager.addon_meta(PACKAGE)
    folder = Path(manager.addonsFolder(PACKAGE))
    return {
        "installed": True,
        "archive": str(ARCHIVE),
        "archive_sha256": hashlib.sha256(ARCHIVE.read_bytes()).hexdigest(),
        "enabled": meta.enabled,
        "compatible": meta.compatible(),
        "min_version": meta.min_version,
        "max_version": meta.max_version,
        "folder": str(folder),
    }


def _run_dialog(dialog) -> dict:
    toolkit = import_module("anki_toolkit")
    module_file = toolkit.__file__
    if not module_file:
        raise RuntimeError("У установленного anki_toolkit нет файла модуля")
    _note("dialog-opened")
    web = dialog.web
    replies: list[dict] = []
    original_send = dialog._send

    def record_send(name: str, data) -> None:
        if name == "reply":
            replies.append(data)
        original_send(name, data)

    dialog._send = record_send
    service = dialog.model.service
    worker_errors: list[dict] = []
    original_finish = dialog._finish

    def finish(rid: int, cancelled, trace, task) -> None:
        try:
            task.result()
        except BaseException as error:
            worker_errors.append(
                {
                    "id": rid,
                    "error": f"{type(error).__name__}: {error}",
                    "traceback": traceback.format_exc(),
                }
            )
        original_finish(rid, cancelled, trace, task)

    dialog._finish = finish

    tab = _evaluate(
        web,
        "(function(){"
        "const tab=Array.from(document.querySelectorAll('button,[role=tab],a')).find("
        "item=>(item.textContent||'').trim()==='Словари');"
        "if(!tab)return 'no-tab';"
        "tab.click();return 'clicked';"
        "})()",
    )
    if tab != "clicked":
        raise RuntimeError(f"Вкладка словарей недоступна: {tab}")
    _wait_until(
        lambda: _evaluate(
            web,
            "Array.from(document.querySelectorAll('li.source-row')).length>=2",
        ),
        30,
    )
    for source_id, title in SOURCES:
        replies.clear()
        _note(f"click-install:{source_id}")
        status = _click_label(web, title, INSTALL_LABEL)
        if status != "clicked":
            raise RuntimeError(f"Кнопка установки {source_id} недоступна: {status}")

        def is_installed(target: str = source_id) -> bool:
            try:
                return any(
                    item.source.id == target and item.state == "installed"
                    for item in service.list()
                )
            except Exception:
                return False

        _wait_until(
            lambda target=source_id: (
                is_installed(target) or any(not item.get("ok") for item in replies)
            ),
            300,
        )
        if not is_installed():
            raise RuntimeError(
                f"Установка {source_id} не удалась: replies={replies}, "
                f"worker_errors={worker_errors}"
            )
        _wait_until(lambda: not dialog.jobs, 60)
        _wait_until(lambda: bool(replies), 30)
        errors = [item for item in replies if not item.get("ok")]
        if errors:
            raise RuntimeError(f"Установка {source_id} завершилась ошибкой: {errors}")
        _note(f"installed:{source_id}")

    installed = service.list()
    _note("verify-dictionaries")
    evidence = {}
    for item in installed:
        source_id = item.source.id
        verified = service.verify(source_id)
        evidence[source_id] = {
            "state": item.state,
            "channel": item.source.channel,
            "revision": item.archive.index.revision,
            "publication": item.publication,
            "archive_sha256": item.archive.sha256,
            "archive_size": item.archive.size,
            "verified_sha256": verified.archive.sha256,
        }
    assert set(evidence) == {"kanjium", "jmdict"}, evidence
    assert all(item["state"] == "installed" for item in evidence.values())
    assert all(item["archive_sha256"] == item["verified_sha256"] for item in evidence.values())
    pitch = service.lookup("雨", "あめ")
    readings = service.lookup_readings("雨")
    _note("lookup-done")
    assert pitch.status == "match", pitch.status
    assert any(match.source_id == "kanjium" for match in pitch.matches), pitch
    assert readings.status == "found", readings.status
    assert any(fact.source_id == "jmdict" and fact.reading == "あめ" for fact in readings.readings)

    rid = dialog.last_id + 1
    _note("check-updates")
    assert (
        dialog._bridge(f"anki-toolkit:{json.dumps({'id': rid, 'action': 'check', 'args': {}})}")
        is None
    )
    _wait_until(lambda: any(item.get("id") == rid for item in replies), 240)
    check_reply = next(item for item in replies if item.get("id") == rid)
    assert check_reply["ok"], check_reply
    check_statuses = {row["source_id"]: row["status"] for row in check_reply["value"]}
    assert set(check_statuses) == {"kanjium", "jmdict"}, check_statuses
    assert all(status in {"current", "available"} for status in check_statuses.values())
    _note("check-updates-done")

    rid = dialog.last_id + 1
    _note("repeat-install")
    assert (
        dialog._bridge(
            "anki-toolkit:"
            + json.dumps({"id": rid, "action": "install", "args": {"id": "kanjium"}})
        )
        is None
    )
    _wait_until(lambda: any(item.get("id") == rid for item in replies), 240)
    repeat_reply = next(item for item in replies if item.get("id") == rid)
    assert repeat_reply["ok"], repeat_reply
    assert repeat_reply["value"]["status"] in {"installed", "unchanged"}
    for source_id, item in evidence.items():
        assert service.verify(source_id).archive.sha256 == item["archive_sha256"]
    _note("repeat-install-done")
    return {
        "module": module_file,
        "version": toolkit.__version__,
        "runtime": {
            "python": sys.version,
            "executable": sys.executable,
            "platform": sys.platform,
            "aqt": _version("aqt"),
            "anki": _version("anki"),
        },
        "folder": str(dialog.path.parent.parent),
        "dictionary_data": str(dialog.path),
        "dictionaries": evidence,
        "lookup": {
            "pitch_status": pitch.status,
            "pitch_sources": sorted({match.source_id for match in pitch.matches}),
            "readings_status": readings.status,
            "reading_sources": sorted({fact.source_id for fact in readings.readings}),
        },
        "check_updates": check_statuses,
        "repeat_install": repeat_reply["value"]["status"],
        "reply_count": len(replies),
        "worker_errors": worker_errors,
    }


def _run() -> dict:
    _note("run-start")
    manager = aqt.mw.addonManager
    folder = Path(manager.addonsFolder(PACKAGE))
    if "anki_toolkit" not in sys.modules:
        raise RuntimeError("Anki не загрузил установленное дополнение")
    toolkit = import_module("anki_toolkit")
    module_file = toolkit.__file__
    if not module_file or not Path(module_file).is_relative_to(folder):
        raise RuntimeError("anki_toolkit импортирован не из установленного дополнения")
    failures: list[BaseException] = []
    holder: dict = {}
    dismissed: list[list[str]] = []

    def close_messages() -> None:
        for widget in qt.QApplication.topLevelWidgets():
            if not widget.isVisible() or not isinstance(widget, qt.QMessageBox):
                continue
            try:
                dismissed.append(
                    [
                        widget.windowTitle(),
                        widget.text(),
                        widget.informativeText(),
                        widget.detailedText(),
                    ]
                )
                RESULT.with_suffix(".dialogs").write_text(
                    json.dumps(dismissed, ensure_ascii=False, indent=2), "utf8"
                )
                widget.done(0)
            except RuntimeError:
                continue

    guard = QTimer()
    guard.timeout.connect(close_messages)
    guard.start(100)

    def capture() -> None:
        dialog = next(
            (
                widget
                for widget in qt.QApplication.topLevelWidgets()
                if widget.windowTitle() == "Anki Toolkit" and widget.isVisible()
            ),
            None,
        )
        try:
            if dialog is None:
                raise RuntimeError("Окно Anki Toolkit не открылось")
            holder.update(_run_dialog(dialog))
        except BaseException as error:
            failures.append(error)
        finally:
            if dialog is not None:
                dialog.done(0)

    QTimer.singleShot(2400, capture)
    manager.configAction(PACKAGE)()
    if failures:
        raise failures[0]
    if dismissed:
        holder["anki_dialogs"] = dismissed
    return holder


def start() -> None:
    result: dict = {"stage": PHASE}
    try:
        if PHASE == "install":
            result.update(_install_candidate())
        elif PHASE == "run":
            result.update(_run())
        else:
            raise ValueError(f"Неизвестный этап: {PHASE}")
        result["ok"] = True
    except BaseException:
        result["ok"] = False
        result["traceback"] = traceback.format_exc()
    _write(result)
    QTimer.singleShot(500, _leave)


def _leave() -> None:
    # Тестовый профиль одноразовый; прямой shutdown не зависит от фоновой
    # проверки обновлений Anki после установки дополнения.
    aqt.mw._unloadProfile()
    aqt.mw.cleanupAndExit()


aqt.gui_hooks.profile_did_open.append(lambda: QTimer.singleShot(900, start))
