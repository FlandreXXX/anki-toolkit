"""Контрольный аддон live-приёмки сетевой установки словарей в штатном Anki."""

import hashlib
import io
import json
import os
import socket
import ssl
import sys
import time
import traceback
from functools import partial
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from select import select
from threading import local
from types import SimpleNamespace
from unittest.mock import patch

PACKAGE = "anki_toolkit_local"
PHASE = os.environ.get("TOOLKIT_PHASE", "run")
ARCHIVE = Path(os.environ["TOOLKIT_ARCHIVE"])
RESULT = Path(os.environ["TOOLKIT_RESULT"])
helpers = import_module(str(__package__) + ".web_helpers")
_wait_until = helpers.wait_until
_evaluate = helpers.evaluate
aqt = import_module("aqt")
qt = import_module("aqt.qt")
QTimer = qt.QTimer
SOURCES = ("kanjium", "jmdict")
EMBEDDED_URL = "https://api.github.com/rate_limit"


def _version(name: str) -> str | None:
    try:
        return version(name)
    except PackageNotFoundError:
        return None


def _write(document: dict) -> None:
    RESULT.write_text(json.dumps(document, ensure_ascii=False, indent=2), "utf8")


def _note(step: str) -> None:
    RESULT.with_suffix(".progress").write_text(step, "utf8")


def _click_install(web, source: str) -> str:
    script = (
        "(function(){"
        f"const button=document.querySelector('[data-install={source}]');"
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


def _verify_tls_waits(network):
    for cancel in (False, True):
        client, server = socket.socketpair()
        with client, server:

            def received(server=server):
                return bool(select([server], [], [], 0)[0])

            started = time.monotonic() if cancel else time.monotonic() - network.DEADLINE + 0.3
            operation = network.Operation(cancelled=received if cancel else None)
            start = time.monotonic()
            connection = network._PublicHTTPS(
                "dictionary.example", 443, started=started, operation=operation
            )
            try:
                with patch.object(
                    network, "_connect_public", lambda *_args, _client=client, **_kwargs: _client
                ):
                    try:
                        connection.connect()
                    except network.DictionaryError as error:
                        assert error.kind == (
                            network.ErrorKind.CANCELLED if cancel else network.ErrorKind.NETWORK
                        )
                    except TimeoutError:
                        assert not cancel
                    else:
                        raise AssertionError("TLS завершился без ответа сервера")
            finally:
                connection.close()
            elapsed = time.monotonic() - start
            assert received() and elapsed < 2
            if not cancel:
                assert elapsed >= 0.2


def _run_dialog(dialog, worker_errors: list[dict]) -> dict:
    toolkit = import_module("anki_toolkit")
    module_file = toolkit.__file__
    if not module_file:
        raise RuntimeError("У установленного anki_toolkit нет файла модуля")
    network = import_module("anki_toolkit.dictionaries.network")
    routes = []
    current = SimpleNamespace(action="automatic")
    connect = network._PublicHTTPS.connect
    context = network._tls_context()
    inner = getattr(context, "_ctx", context)
    assert inner.minimum_version >= ssl.TLSVersion.TLSv1_2
    assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
    assert issubclass(inner.sslsocket_class, network._TimedMixin)

    _verify_tls_waits(network)
    validated = local()
    public_addresses = network._public_addresses
    system_queries = network._system_query
    system_dns = []
    tunnel = network._tunnel

    def track_addresses(*args, **kwargs):
        rows = public_addresses(*args, **kwargs)
        validated.ips = [row[4][0] for row in rows]
        return rows

    def track_system_dns(host, port, deadline, operation):
        rows = system_queries(host, port, deadline, operation)
        system_dns.append({"host": host, "addresses": sorted({str(row[4][0]) for row in rows})})
        return rows

    def track_tunnel(sock, target, port, proxy, deadline, operation):
        tunnel(sock, target, port, proxy, deadline, operation)
        validated.authority = network._authority(target, port)

    def observed(connection):
        validated.ips = []
        validated.authority = None
        connect(connection)
        sock = connection.sock
        assert isinstance(sock, network._TimedMixin)
        peer = sock.getpeername()
        routes.append(
            {
                "action": current.action,
                "host": connection.host,
                "port": connection.port,
                "validated": validated.ips,
                "tunnel_target": validated.authority,
                "peer": peer[0],
                "peer_port": peer[1],
                "local_port": sock.getsockname()[1],
                "tls": sock.version(),
            }
        )

    with (
        patch.object(network, "_system_query", track_system_dns),
        patch.object(network, "_public_addresses", track_addresses),
        patch.object(network, "_tunnel", track_tunnel),
        patch.object(network._PublicHTTPS, "connect", observed),
    ):
        result = _exercise(dialog, current, worker_errors)
        embedded = _background(_embedded_regression, network, routes, system_dns, current)
    result.update(
        module=module_file,
        version=toolkit.__version__,
        routes=routes,
        tls_context=type(context).__module__,
        tls_waits=["deadline", "cancelled"],
        system_dns=system_dns,
        embedded_regression=embedded,
    )
    return result


def _embedded_regression(network, routes, system_dns, current) -> dict:
    variants = {}
    for name, executable in (
        ("empty", ""),
        ("missing", None),
        ("unusable", str(RESULT.with_name("missing-python"))),
    ):
        current.action = f"embedded:{name}"
        start_routes = len(routes)
        start_dns = len(system_dns)
        body = io.BytesIO()
        if name == "missing":
            absent = object()
            original = getattr(sys, "executable", absent)
            if original is not absent:
                del sys.executable
            try:
                network.PublicTransport().fetch(EMBEDDED_URL, body, 1 << 18, network.Operation())
            finally:
                if original is absent:
                    if hasattr(sys, "executable"):
                        del sys.executable
                else:
                    sys.executable = original
        else:
            with patch.object(sys, "executable", executable):
                network.PublicTransport().fetch(EMBEDDED_URL, body, 1 << 18, network.Operation())
        addresses = sorted(
            {
                str(address)
                for route in routes[start_routes:]
                for address in route.get("validated", [])
            }
        )
        variants[name] = {
            "executable": executable,
            "ok": True,
            "addresses": addresses,
            "bytes": len(body.getvalue()),
            "system_dns": list(system_dns[start_dns:]),
        }
    return {"url": EMBEDDED_URL, "variants": variants}


def _background(function, *args):
    task = aqt.mw.taskman.run_in_background(partial(function, *args), uses_collection=False)
    _wait_until(task.done, 240)
    return task.result()


def _update_scenario(status: str, result: dict | None) -> str:
    if status == "current":
        assert result is not None and result.get("status") == "unchanged", (status, result)
        return "current-verified"
    if result is None:
        return "check-only"
    if result["status"] == "installed":
        return "archive-replaced"
    return "unchanged"


def _exercise(dialog, current, worker_errors: list[dict]):
    _note("dialog-opened")
    web = dialog.web
    replies: list[dict] = []
    progress_phases: dict[str, list[str]] = {}
    original_send = dialog._send

    def record_send(name: str, data) -> None:
        if name == "reply":
            replies.append(data)
        elif name == "progress" and isinstance(data, dict):
            phase = data.get("phase")
            if isinstance(phase, str):
                phases = progress_phases.setdefault(current.action, [])
                if not phases or phases[-1] != phase:
                    phases.append(phase)
        original_send(name, data)

    dialog._send = record_send
    install_requests: list[dict] = []
    original_dispatch = dialog._dispatch

    def capture_install(command: str):
        if command.startswith("anki-toolkit:"):
            request = json.loads(command.removeprefix("anki-toolkit:"))
            if request.get("action") == "install":
                install_requests.append(request)
        return original_dispatch(command)

    dialog._dispatch = capture_install
    service = dialog.model.service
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
        "const tab=document.querySelector('[data-section=dictionaries]');"
        "if(!tab)return 'no-tab';"
        "tab.click();return 'clicked';"
        "})()",
    )
    if tab != "clicked":
        raise RuntimeError(f"Вкладка словарей недоступна: {tab}")
    _wait_until(
        lambda: _evaluate(
            web,
            "Array.from(document.querySelectorAll('[data-install]')).length>=2",
        ),
        30,
    )
    for source_id in SOURCES:
        replies.clear()
        request_count = len(install_requests)
        current.action = f"install:{source_id}"
        _note(f"click-install:{source_id}")
        status = _click_install(web, source_id)
        if status != "clicked":
            raise RuntimeError(f"Кнопка установки {source_id} недоступна: {status}")

        # Ответ установки приходит до обновления списка на странице.
        _wait_until(
            lambda count=request_count: len(install_requests) > count,
            30,
        )
        rid = install_requests[request_count]["id"]
        _wait_until(
            lambda request_id=rid: any(reply.get("id") == request_id for reply in replies),
            300,
        )
        reply = next(item for item in replies if item.get("id") == rid)
        if not reply.get("ok"):
            raise RuntimeError(f"Установка {source_id} завершилась ошибкой: {reply}")
        actual_source = reply.get("value", {}).get("installation", {}).get("source", {}).get("id")
        if actual_source != source_id:
            raise AssertionError(f"Установка вернула источник {actual_source}: {reply}")
        _wait_until(
            lambda target=source_id: (
                not dialog.jobs
                and _evaluate(web, f"!document.querySelector('[data-install={target}]')")
            ),
            60,
        )
        _note(f"installed:{source_id}")

    installed = _background(service.list)
    _note("verify-dictionaries")
    evidence = {}
    for item in installed:
        source_id = item.source.id
        verified = _background(service.verify, source_id)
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
    pitch = _background(service.lookup, "雨", "あめ")
    readings = _background(service.lookup_readings, "雨")
    _note("lookup-done")
    assert pitch.status == "match", pitch.status
    assert any(match.source_id == "kanjium" for match in pitch.matches), pitch
    assert readings.status == "found", readings.status
    assert any(fact.source_id == "jmdict" and fact.reading == "あめ" for fact in readings.readings)

    def request(action, source):
        current.action = "repeat" if action == "install" else f"{action}:{source}"
        _note(current.action)
        rid = dialog.last_id + 1
        args = {"id": source}
        command = {"id": rid, "action": action, "args": args}
        assert dialog._bridge("anki-toolkit:" + json.dumps(command)) is None
        _wait_until(lambda: any(item.get("id") == rid for item in replies), 240)
        reply = next(item for item in replies if item.get("id") == rid)
        assert reply["ok"], reply
        return reply["value"]

    check_statuses = {}
    for source in SOURCES:
        (row,) = request("check", source)
        assert row["source_id"] == source
        check_statuses[source] = row["status"]
    assert set(check_statuses) == set(SOURCES)
    assert all(status in {"current", "available"} for status in check_statuses.values())
    updates = {}
    for source in SOURCES:
        update = request("update", source)
        status = update["check"]["status"]
        result = update["result"]
        assert status == "current" or (result and result["status"] in {"installed", "unchanged"}), (
            update
        )
        updates[source] = {"check": status, "result": result["status"] if result else None}
        updates[source]["scenario"] = _update_scenario(status, result)
        verified = _background(service.verify, source).archive.sha256
        if result:
            assert verified == result["installation"]["archive"]["sha256"]
        if status == "current":
            assert verified == evidence[source]["archive_sha256"]
        evidence[source]["updated_sha256"] = verified

    _note("repeat-install")
    repeat = request("install", "kanjium")
    assert repeat["status"] in {"installed", "unchanged"}
    for source_id, item in evidence.items():
        verified = _background(service.verify, source_id).archive.sha256
        expected = (
            repeat["installation"]["archive"]["sha256"]
            if source_id == "kanjium"
            else item["updated_sha256"]
        )
        assert verified == expected
    _note("repeat-install-done")
    return {
        "runtime": {
            "python": sys.version,
            "executable": getattr(sys, "executable", None),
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
        "repeat_install": repeat["status"],
        "updates": updates,
        "progress_phases": progress_phases,
        "reply_count": len(replies),
        "worker_errors": worker_errors,
    }


def _run(worker_errors: list[dict]) -> dict:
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

    # Длительная синхронная проверка в главном потоке останавливает и WebEngine, и таймер Qt.
    elapsed = qt.QElapsedTimer()
    elapsed.start()
    longest_gap = 0

    def heartbeat():
        nonlocal longest_gap
        longest_gap = max(longest_gap, elapsed.restart())

    guard = QTimer()
    guard.timeout.connect(heartbeat)
    guard.timeout.connect(close_messages)
    guard.start(100)

    dialog_class = import_module("anki_toolkit.anki.config_dialog").ConfigDialog
    deadline = time.monotonic() + 60
    state = {"finished": False}

    def find_dialog():
        return next(
            (
                widget
                for widget in qt.QApplication.topLevelWidgets()
                if isinstance(widget, dialog_class) and widget.isVisible()
            ),
            None,
        )

    def capture() -> None:
        if state["finished"]:
            return
        dialog = find_dialog()
        ready = False
        if dialog is not None:
            try:
                ready = bool(
                    _evaluate(
                        dialog.web,
                        "!!document.querySelector('[data-section=dictionaries]')",
                    )
                )
            except (RuntimeError, TimeoutError):
                ready = False
        if dialog is None or not ready:
            if time.monotonic() < deadline:
                QTimer.singleShot(100, capture)
                return
            failures.append(RuntimeError("Окно Anki Toolkit не открылось"))
            for widget in qt.QApplication.topLevelWidgets():
                if isinstance(widget, qt.QDialog):
                    widget.done(0)
            return
        try:
            holder.update(_run_dialog(dialog, worker_errors))
        except BaseException as error:
            failures.append(error)
        finally:
            dialog.done(0)

    QTimer.singleShot(0, capture)
    manager.configAction(PACKAGE)()
    state["finished"] = True
    heartbeat()
    guard.stop()
    if not holder and not failures:
        failures.append(RuntimeError("Окно Anki Toolkit не открылось"))
    if failures:
        raise failures[0]
    holder["qt_max_gap_ms"] = longest_gap
    if dismissed:
        holder["anki_dialogs"] = dismissed
    return holder


def start() -> None:
    result: dict = {"stage": PHASE}
    worker_errors: list[dict] = []
    try:
        if PHASE == "install":
            result.update(_install_candidate())
        elif PHASE == "run":
            result.update(_run(worker_errors))
        else:
            raise ValueError(f"Неизвестный этап: {PHASE}")
        result["ok"] = True
    except BaseException:
        result["ok"] = False
        result["traceback"] = traceback.format_exc()
        if worker_errors:
            result["worker_errors"] = worker_errors
    _write(result)
    QTimer.singleShot(500, _leave)


def _leave() -> None:
    # Тестовый профиль одноразовый; прямой shutdown не зависит от фоновой
    # проверки обновлений Anki после установки дополнения.
    aqt.mw._unloadProfile()
    aqt.mw.cleanupAndExit()


aqt.gui_hooks.profile_did_open.append(lambda: QTimer.singleShot(900, start))
