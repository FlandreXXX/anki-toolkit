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


def _memory() -> dict[str, int]:
    if sys.platform != "win32":
        return {}
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    kernel32 = ctypes.windll.kernel32
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi = ctypes.windll.psapi
    psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(Counters),
        wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    process = kernel32.GetCurrentProcess()
    if not psapi.GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb):
        return {}
    return {
        "working_set": counters.WorkingSetSize,
        "peak_working_set": counters.PeakWorkingSetSize,
        "private": counters.PrivateUsage,
    }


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


def _batch_contract(dialog, snapshot):
    col = aqt.mw.col
    original = dialog.config.to_mapping()
    config = dialog.config.to_mapping()
    basic = next(m for m in col.models.all() if not m["type"] and len(m["tmpls"]) == 1)
    reverse = next(m for m in col.models.all() if len(m["tmpls"]) == 2 and len(m["flds"]) == 2)
    optional = next(m for m in col.models.all() if len(m["tmpls"]) == 2 and len(m["flds"]) == 3)
    custom = col.models.copy(basic, add=False)
    col.models.add_field(custom, col.models.new_field("頻度"))
    col.models.add(custom)
    context = dialog._local("noteTypes", {})
    rules = []
    for model, targets, prefix in (
        (custom, [1, 2], None),
        (reverse, [], "F"),
        (optional, [2], None),
    ):
        item = next(m for m in context["types"] if m["model"] == str(model["id"]))
        fields = item["fields"]
        rules.append(
            dict(
                collection=context["collection"],
                deck=str(col.decks.id("Проверка")) if model is reverse else "1",
                model=item["model"],
                schema=item["schema"],
                name=item["name"],
                source=fields[0],
                targets=[fields[i] for i in targets],
                prefix=prefix,
            )
        )
    config["frequency"] = dict(rules=rules, overwrite=True)
    service = dialog.model.service
    validated = import_module("anki_toolkit.dictionaries.user").validated
    zero = validated("学校", "", (), 0)
    service.save_user_entries([zero])
    notes = []
    for model, term, target in (
        (custom, "学校", "<br>"),
        (reverse, "食べた", "ответ"),
        (optional, "記憶", "ответ"),
        (custom, "今日", ""),
        (custom, "食べた", ""),
        (custom, "記憶", ""),
    ):
        note = col.new_note(model)
        note.fields[:2] = [term, target]
        note.tags = ["F::1", "F::2", "F::3::4", "F::101", "контроль"]
        col.add_note(note, col.decks.id("Проверка") if model is reverse else 1)
        notes.append(note)
    dialog._local("saveConfig", {"config": config})
    assert len(notes[1].card_ids()) == 2
    before = snapshot()
    dialog._batch(-1, "scan", {})
    _wait_until(lambda: -1 not in dialog.jobs, 120)
    plan = dialog.plan
    assert snapshot() == before and plan.valid
    assert plan.counts["ambiguous"] == plan.counts["protected"] == 1
    assert len(plan.page()["rows"]) == 6
    notes[-2].fields[1] = "правка"
    col.update_note(notes[-2])
    col.remove_notes([notes[-1].id])
    before = snapshot()
    dialog._batch(-2, "fill", dict(id=plan.id, confirmed=True))
    _wait_until(lambda: -2 not in dialog.jobs, 30)
    assert plan.counts["written"] == plan.counts["stale"] == 2
    assert col.get_note(notes[0].id).fields[1:] == ["0", "0"]
    assert set(col.get_note(notes[1].id).tags) == {"F::94", "F::3::4", "F::101", "контроль"}
    assert snapshot()[1:] == before[1:]
    col.undo()
    assert snapshot() == before
    for _ in range(260):
        extra = col.new_note(custom)
        extra.fields[0] = "学校"
        col.add_note(extra, 1)
    original_rows = snapshot()
    dialog._batch(-3, "scan", {})
    _wait_until(lambda: -3 not in dialog.jobs, 120)
    plan = dialog.plan
    assert plan.valid
    update = col.update_notes

    def stop_after_commit(batch):
        changes = update(batch)
        dialog.jobs[-4][1].set()
        return changes

    with patch.object(col, "update_notes", stop_after_commit):
        dialog._batch(-4, "fill", dict(id=plan.id, confirmed=True))
        _wait_until(lambda: -4 not in dialog.jobs)
    assert plan.state == "cancelled" and plan.counts["written"] == 128
    assert snapshot() != original_rows
    col.undo()
    assert snapshot() == original_rows

    cloze = next(m for m in col.models.all() if m["type"] == 1)
    custom_cloze = col.models.copy(cloze, add=False)
    custom_cloze["name"] = "Cloze frequency"
    col.models.add_field(custom_cloze, col.models.new_field("Word"))
    col.models.add(custom_cloze)
    context = dialog._local("noteTypes", {})
    item = next(m for m in context["types"] if m["model"] == str(custom_cloze["id"]))
    fields = item["fields"]
    cloze_rule = dict(
        collection=context["collection"],
        deck="1",
        model=item["model"],
        schema=item["schema"],
        name=item["name"],
        source=fields[2],
        targets=[fields[1]],
        prefix="F",
    )
    cloze_config = dialog.config.to_mapping()
    cloze_config["frequency"] = dict(rules=[cloze_rule], overwrite=True)
    cloze_notes = []
    for text, word, extra, tags in (
        ("A {{c1::x}} B {{c2::y}}", "学校", "старое", ["F::1"]),
        ("C {{c1::z}} D {{c2::w}}", "学校", "старое", []),
    ):
        note = col.new_note(custom_cloze)
        note[fields[0]] = text
        note[fields[1]] = extra
        note[fields[2]] = word
        note.tags = tags
        col.add_note(note, 1)
        cloze_notes.append(note)
    dialog._local("saveConfig", {"config": cloze_config})
    second = col.get_note(cloze_notes[1].id)
    removed = next(card for card in second.cards() if card.ord == 1)
    col.remove_cards_and_orphaned_notes([removed.id])
    assert len(col.get_note(cloze_notes[1].id).cards()) == 1
    before = snapshot()
    dialog._batch(-5, "scan", {})
    _wait_until(lambda: -5 not in dialog.jobs, 120)
    plan = dialog.plan
    assert plan.valid and plan.counts["ready"] == 1 and plan.counts["protected"] == 1
    assert snapshot() == before
    cards_before = (
        col.db.all("select * from cards order by id"),
        col.db.all("select * from revlog order by id"),
    )
    dialog._batch(-6, "fill", dict(id=plan.id, confirmed=True))
    _wait_until(lambda: -6 not in dialog.jobs, 30)
    assert plan.counts["written"] == 1
    assert col.get_note(cloze_notes[0].id)[fields[1]] == "0"
    assert set(col.get_note(cloze_notes[0].id).tags) == {"F::0"}
    assert col.get_note(cloze_notes[1].id)[fields[1]] == "старое"
    assert len(col.get_note(cloze_notes[1].id).cards()) == 1
    assert (
        col.db.all("select * from cards order by id"),
        col.db.all("select * from revlog order by id"),
    ) == cards_before
    col.undo()
    assert snapshot() == before
    col.remove_notes([note.id for note in cloze_notes])
    col.models.remove(custom_cloze["id"])

    dialog._local("saveConfig", {"config": original})
    service.remove_user_entry(zero)
    dialog.model.invalidate_entries()
    col.remove_notes([n.id for n in notes[:-1]])
    col.models.remove(custom["id"])


def _review_contract(dialog, snapshot, js, click, wait, frame):
    col = aqt.mw.col
    original = dialog.config.to_mapping()
    basic = next(m for m in col.models.all() if not m["type"] and len(m["tmpls"]) == 1)
    model = col.models.copy(basic, add=False)
    col.models.add_field(model, col.models.new_field("頻度"))
    col.models.add(model)
    context = dialog._local("noteTypes", {})
    item = next(m for m in context["types"] if m["model"] == str(model["id"]))
    first, second, third = item["fields"]
    config = dialog.config.to_mapping()
    config["frequency"] = dict(
        overwrite=False,
        rules=[
            dict(
                collection=context["collection"],
                deck="1",
                model=item["model"],
                schema=item["schema"],
                name=item["name"],
                source=first,
                pos=second,
                targets=[third],
                prefix="F",
            )
        ],
    )
    notes = []
    for term, detail, old in [
        ("今日", "<b>Нынешние времена</b>", ""),
        ("今日", "Сегодня", ""),
        ("人気", "Следы присутствия", "42"),
        ("記憶", "Память", "42"),
    ]:
        note = col.new_note(model)
        note.fields[:] = [term, detail, old]
        note.tags = ["F::1::2", "контроль"]
        col.add_note(note, 1)
        notes.append(note)
    dialog._local("saveConfig", {"config": config})
    before = snapshot()
    click("[data-scan]")
    wait("!!document.querySelector('[data-batch=scanned]')", 120)
    assert not dialog.plan.valid and dialog.plan.counts["review"] == 4
    click("[data-review]")
    wait("document.querySelectorAll('[data-case]').length===4", 60)
    assert snapshot() == before
    frame("conflicts", "[data-resolution]")
    initial = dialog.size()
    dialog.resize(650, 520)
    frame("compact-review", "[data-resolution]")
    dialog.resize(initial)

    def browser():
        return aqt.dialogs.getInstance("Browser")

    def selected():
        current = browser()
        return list(current.selected_cards()) if current else []

    click("[data-case] [data-edit]")
    _wait_until(
        lambda: selected() == [notes[0].card_ids()[0]],
        15,
    )
    first_browser = browser()
    assert first_browser
    click(f'[data-case="{notes[1].id}"] [data-edit]')
    _wait_until(
        lambda: browser() is first_browser and selected() == [notes[1].card_ids()[0]],
        15,
    )
    first_browser.close()
    _wait_until(lambda: browser() is None, 15)
    selector = f'[data-case="{notes[0].id}"]'
    radios = selector + " input[type=radio]"
    assert not js(f"document.querySelector('{selector}').innerText.includes('Нынешние времена')")
    assert js(f"document.querySelectorAll('{radios}').length===2")
    values = js(
        f"Array.from(document.querySelectorAll('{radios}'),e=>Number(e.parentNode.lastElementChild.innerText))"
    )
    assert min(values) < max(values)
    js(f"document.querySelectorAll('{radios}')[{values.index(min(values))}].click()")
    frame("chosen-review", selector)
    frame("preliminary-review", f'[data-case="{notes[2].id}"]')
    protected = f'[data-case="{notes[3].id}"]'
    click(protected + " input[type=radio]")
    frame("protected-review", protected)
    click(protected + " input[type=checkbox]")
    click("[data-save-decisions]")
    frame("confirm-review", "[data-resolution]")
    assert snapshot() == before
    click("[data-apply]")
    wait("document.querySelectorAll('[data-case]').length===2", 60)
    frame("applied-review", "[data-resolution]")
    chosen = col.get_note(notes[0].id)
    assert chosen[third] == str(min(values)) and f"F::{min(values)}" in chosen.tags
    assert "F::1::2" in chosen.tags and chosen[second] == notes[0][second]
    assert not col.get_note(notes[1].id)[third]
    assert col.get_note(notes[3].id)[third] != "42"
    js("document.querySelectorAll('[data-skip]').forEach(e=>e.click())")
    click("[data-save-decisions]")
    click("[data-apply]")
    wait("!document.querySelector('[data-case]') && !!document.querySelector('[data-back]')")
    assert dialog.plan.counts["review"] == 0
    frame("empty-review", "[data-resolution]")
    assert snapshot()[1:] == before[1:]
    click("[data-back]")
    wait("!document.querySelector('[data-resolution]')")
    col.undo()
    assert snapshot() == before
    col.remove_notes([n.id for n in notes])
    col.models.remove(model["id"])
    dialog._local("saveConfig", {"config": original})


def _measure_queries(words: list[str], recurring: tuple[str, ...], size: int) -> list[str]:
    if not words:
        raise ValueError("Корпус BCCWJ не содержит слов для замера частотности.")
    return [words[i % len(words)] if i % 3 else recurring[i % len(recurring)] for i in range(size)]


def _batch_measure(dialog, rule, click, wait):
    sizes = json.loads(os.environ.get("TOOLKIT_BATCH_SIZES", "[]"))
    if not sizes:
        return
    col = aqt.mw.col
    model = col.models.get(int(rule.model))
    add = import_module("anki.collection").AddNoteRequest
    module = import_module("anki_toolkit.anki.batch")
    frequency = import_module("anki_toolkit.modules.frequency")
    path = Path(json.loads(os.environ["TOOLKIT_CORPORA"])["bccwj-suw"])
    with path.open(encoding="utf8") as stream:
        next(stream)
        words = list(dict.fromkeys(line.split("\t", 3)[2] for line in stream))
    times = {}

    def timed(fn, key):
        def measure(*args, **kwargs):
            start = time.monotonic()
            try:
                return fn(*args, **kwargs)
            finally:
                times[key] = times.get(key, 0) + time.monotonic() - start

        return measure

    beat = qt.QElapsedTimer()
    pulse = QTimer()

    def sample():
        times["qt_ms"] = max(times.get("qt_ms", 0), beat.restart())

    pulse.timeout.connect(sample)
    for size in sizes:
        times.clear()
        recurring = (
            "食べた",
            "今日",
            "記憶",
            "学校",
            "雪が降る",
            "雨が降る",
            "本を読む",
            "東京に行く",
        )
        queries = _measure_queries(words, recurring, size)
        for offset in range(0, size, 250):
            requests = []
            for term in queries[offset : offset + 250]:
                note = col.new_note(model)
                note[rule.source] = term
                requests.append(add(note, 1))
            col.add_notes(requests)
            qt.QApplication.processEvents()
        ids = col.db.list("select id from notes where mid=?", int(rule.model))
        assert len(ids) == size
        memory = {"notes_created": _memory()}
        if size >= 5000:
            click("[data-scan]")
            wait("!!document.querySelector('main .operation button')")
            click("main .operation button")
            _wait_until(lambda: not dialog._busy("scan"), 20)
            assert not dialog.plan
        for iteration in range(2):
            times.clear()
            beat.start()
            pulse.start(50)
            start = time.monotonic()
            with (
                patch.object(module.Plan, "read", timed(module.Plan.read, "read")),
                patch.object(module.Plan, "record", timed(module.Plan.record, "plan")),
                patch.object(
                    frequency.Analyzer, "__init__", timed(frequency.Analyzer.__init__, "init")
                ),
                patch.object(
                    frequency.Positions, "__init__", timed(frequency.Positions.__init__, "index")
                ),
                patch.object(
                    frequency.Analyzer, "analyze", timed(frequency.Analyzer.analyze, "analyze")
                ),
            ):
                memory["before_scan"] = _memory()
                click("[data-scan]")
                wait("!!document.querySelector('[data-batch=scanned]')", 1800)
            memory["after_scan"] = _memory()
            times["scan"] = time.monotonic() - start
            plan = dialog.plan
            assert plan is not None and plan.counts["total"] == size
            review = import_module("anki_toolkit.anki.resolution")
            web = dialog.web
            manual_written = False
            with (
                patch.object(review, "page", timed(review.page, "page_backend")),
                patch.object(review, "apply", timed(review.apply, "apply_backend")),
            ):
                for turn in range(3):
                    if not plan.counts.get("review"):
                        break
                    if not _evaluate(
                        web,
                        "Boolean(document.querySelector('[data-review]') "
                        "&& !document.querySelector('[data-review]').disabled)",
                    ):
                        break
                    start = time.monotonic()
                    click("[data-review]")
                    estimated = min(8, plan.counts["review"])
                    wait(
                        f"document.querySelectorAll('[data-case]').length==={estimated}",
                        60,
                    )
                    times[f"open_{turn}"] = time.monotonic() - start
                    memory[f"open_{turn}"] = _memory()
                    if not turn:
                        if plan.counts["review"] > 8:
                            start = time.monotonic()
                            click("[data-next]")
                            next_count = min(8, plan.counts["review"] - 8)
                            wait(
                                f"document.querySelectorAll('[data-case]').length==={next_count} "
                                "&& !document.querySelector('[data-resolution] select').disabled",
                                60,
                            )
                            times["page"] = time.monotonic() - start
                        start = time.monotonic()
                        _evaluate(
                            web,
                            """(()=>{const e=document.querySelector('[data-resolution] select');
                        e.value='ambiguous';
                        e.dispatchEvent(new Event('change',{bubbles:true}))})()""",
                        )
                        wait("!document.querySelector('[data-resolution] select').disabled", 60)
                        times["filter"] = time.monotonic() - start
                        picked = _evaluate(
                            web,
                            """(()=>{let picked=0; document.querySelectorAll('[data-case]').forEach(
                            e=>{const input=e.querySelector('label:has(.text-success) input');
                            if(input){input.click(); picked++}}); return picked})()""",
                        )
                        if picked and _evaluate(
                            web,
                            "Boolean(document.querySelector('[data-save-decisions]') "
                            "&& !document.querySelector('[data-save-decisions]').disabled)",
                        ):
                            click("[data-save-decisions]")
                            start = time.monotonic()
                            click("[data-apply]")
                            wait(
                                "!!document.querySelector('[data-review-result]') "
                                "&& !!document.querySelector('[data-back]')",
                                90,
                            )
                            times["apply"] = time.monotonic() - start
                            times["decisions"] = plan.counts["written"]
                            manual_written = bool(plan.counts["written"])
                    start = time.monotonic()
                    click("[data-back]")
                    wait("!document.querySelector('[data-resolution]')")
                    times[f"close_{turn}"] = time.monotonic() - start
                    memory[f"close_{turn}"] = _memory()
            filled = _evaluate(
                web,
                "Boolean(document.querySelector('[data-fill]') "
                "&& !document.querySelector('[data-fill]').disabled)",
            )
            if filled:
                start = time.monotonic()
                click("[data-fill]")
                click("[data-confirm-fill]")
                wait("!!document.querySelector('[data-batch=filled]')", 600)
                memory["after_fill"] = _memory()
                times["fill"] = time.monotonic() - start
            pulse.stop()
            assert plan.counts["written"] > 0
            if filled:
                start = time.monotonic()
                col.undo()
                memory["after_undo"] = _memory()
                times["undo"] = time.monotonic() - start
            if manual_written:
                col.undo()
            assert not col.db.scalar(
                "select count(*) from notes where mid=? and tags!=''", int(rule.model)
            )
            with RESULT.with_suffix(".ndjson").open("a", encoding="utf8") as output:
                print(
                    json.dumps(
                        dict(
                            size=size,
                            iteration=iteration,
                            unique=len(set(queries)),
                            counts=dict(plan.counts),
                            times=times,
                            revisions=plan.revisions,
                            memory=dict(memory),
                        )
                    ),
                    file=output,
                )
        col.remove_notes(ids)
        with RESULT.with_suffix(".ndjson").open("a", encoding="utf8") as output:
            print(
                json.dumps(dict(size=size, iteration="cleanup", memory=_memory())),
                file=output,
            )


def _frequency(dialog) -> dict:
    web = dialog.web
    col = aqt.mw.col

    def snapshot():
        return (
            col.db.all("select id,flds,tags from notes"),
            col.db.all("select * from templates"),
            col.db.all("select * from cards"),
            col.db.all("select * from revlog"),
        )

    if not col.note_count():
        # Контрольная заметка не должна попадать в тип, по которому идёт замер.
        model = next(m for m in col.models.all() if m["type"] == 1)
        note = col.new_note(model)
        note.fields[0] = "今日"
        note.tags = ["контроль"]
        col.add_note(note, 1)
    basic = next(m for m in col.models.all() if m["type"] == 0 and len(m["tmpls"]) == 1)
    seed = None
    if not col.db.scalar("SELECT 1 FROM notes WHERE mid=?", basic["id"]):
        seed = col.new_note(basic)
        seed.fields[0] = "あああいうえお"
        col.add_note(seed, 1)
    before = snapshot()
    assert before[0]

    def js(code):
        return _evaluate(web, code)

    def wait(code, seconds=25):
        _note(code)
        _wait_until(lambda: js(code), seconds)

    def click(selector):
        node = f"document.querySelector({json.dumps(selector)})"
        wait(f"Boolean({node} && !{node}.disabled)")
        js(f"{node}.click()")

    def frame(name, selector="main"):
        js(f"document.querySelector({json.dumps(selector)}).scrollIntoView({{block:'center'}})")
        loop = qt.QEventLoop()
        QTimer.singleShot(400, loop.quit)
        loop.exec()
        assert js(
            "document.querySelector('main').scrollWidth<=document.querySelector('main').clientWidth+1"
        )
        assert dialog.grab().save(str(RESULT.with_name(RESULT.stem + "-" + name + ".png")))

    def fill(selector, value):
        js(f"""(()=>{{const e=document.querySelector({json.dumps(selector)});
        e.value={json.dumps(value)};e.dispatchEvent(new Event('input',{{bubbles:true}}))}})()""")

    def check(text, status):
        fill("main form input", text)
        click("main form button[type=submit]")
        wait(f"!!document.querySelector('[data-frequency={status}]')", 120)
        frame(status + "-" + text, "[data-frequency]")
        return js("document.querySelector('[data-frequency] strong:nth-of-type(1)').innerText")

    click("[data-section=dictionaries]")
    wait("!!document.querySelector('[data-source=tatoeba-jpn]')")
    frame("sources", "[data-source=cejc-suw]")
    times = {}
    if PHASE in ("frequency", "network"):
        for key, path in json.loads(os.environ["TOOLKIT_CORPORA"]).items():
            assert js(f"!!document.querySelector('[data-install={key}]')")
            start = time.monotonic()
            if PHASE == "network":
                click(f"[data-install={key}]")
                click("[role=alertdialog] button:last-child")
                wait(
                    f"!!document.querySelector('[data-source={key}] [data-state=installed]')"
                    " || !!document.querySelector('main [role=alert]')",
                    220,
                )
                assert js(
                    f"!!document.querySelector('[data-source={key}] [data-state=installed]')"
                ), js("document.querySelector('main').innerText")
                times[key] = time.monotonic() - start
                continue
            with patch.object(qt.QFileDialog, "getOpenFileName", return_value=(path, "")):
                click("[data-import]")
                if key == "tatoeba-jpn":
                    wait("!!document.querySelector('[role=alertdialog]')")
                    frame("origin", "[role=alertdialog]")
                    click("[role=alertdialog] button:last-child")
                frame("import-" + key)
                wait(f"!!document.querySelector('[data-source={key}] [data-state=installed]')", 200)
            times[key] = time.monotonic() - start
        frame("installed", "[data-source=cejc-suw]")
        for source in ("cejc-suw", "tatoeba-jpn"):
            details = f"[data-source={source}] details"
            click(details + " summary")
            frame(source + "-details", details)
            click(details + " summary")
    click("[data-section=tools]")
    wait("!!document.querySelector('main section button:not(:disabled)')")
    if PHASE == "restart":
        dialog.resize(650, 520)
    frame("tools")
    if (
        PHASE in ("frequency", "network")
        and not import_module("anki_toolkit.anki.morphology").installed()
    ):
        start = time.monotonic()
        click("main section:last-child button")
        frame("sudachi")
        wait("!!document.querySelector('main form input, [role=alert]')", 160)
        assert js("!!document.querySelector('main form input')"), js("document.body.innerText")
        times["sudachi"] = time.monotonic() - start
    wait("!!document.querySelector('main form input')")
    if PHASE in ("frequency", "network") and not dialog.config.frequency.rules:
        click("main section:first-of-type button")
        wait("!!document.querySelector('[role=alertdialog] select option:nth-child(2)')")

        def select(index):
            js(f"""(()=>{{const e=document.querySelectorAll('[role=alertdialog] select')[{index}];
            e.selectedIndex=1;e.dispatchEvent(new Event('change',{{bubbles:true}}))}})()""")

        select(0)
        js(
            "(()=>{const e=document.querySelectorAll('[role=alertdialog] select')[1];"
            f"e.value={json.dumps(str(basic['id']))};"
            "e.dispatchEvent(new Event('change',{bubbles:true}))})()"
        )
        wait("!document.querySelectorAll('[role=alertdialog] select')[2].disabled")
        select(2)
        click("fieldset input:not(:disabled)")
        frame("rule", "[role=alertdialog]")
        click("[role=alertdialog] input[type=checkbox]")
        click("[role=alertdialog] fieldset + label input")
        frame("advanced", "[role=alertdialog]")
        click("[role=alertdialog] button:last-child")
        click("main section:first-of-type input[type=checkbox]")
        click(".footer-actions button:nth-child(3)")
        _wait_until(lambda: dialog.config.frequency.rules)
    if seed is not None and PHASE == "frequency":
        col.remove_notes([seed.id])
        before = snapshot()
    assert dialog.config.frequency.overwrite
    assert len(dialog.config.frequency.rules) == 1
    wait("document.querySelector('[data-scan]')?.disabled===false")
    assert js("document.querySelector('[data-fill]').disabled")
    if PHASE == "frequency":
        rule = dialog.config.frequency.rules[0]
        model = col.models.get(int(rule.model))
        sample = col.new_note(model)
        sample[rule.source] = "<b>記憶</b>"
        sample.tags = ["контроль"]
        col.add_note(sample, 1)
        original = snapshot()
        click("[data-scan]")
        wait("!!document.querySelector('[data-batch=scanned]')", 120)
        assert snapshot() == original
        frame("batch", "[data-batch]")
        click("[data-fill]")
        click("[data-confirm-fill]")
        wait("!!document.querySelector('[data-batch=filled]')")
        assert dialog.plan.counts["written"] == 1
        updated = col.get_note(sample.id)
        assert all(updated[f] == "76" for f in rule.targets)
        assert f"{rule.prefix}::76" in updated.tags
        assert updated[rule.source] == sample[rule.source]
        assert snapshot()[1:] == original[1:]
        click("[data-scan]")
        wait("!!document.querySelector('[data-batch=scanned]')", 120)
        assert js("document.querySelector('[data-fill]').disabled")
        col.undo()
        assert snapshot() == original
        _batch_contract(dialog, snapshot)
        _review_contract(dialog, snapshot, js, click, wait, frame)
        col.remove_notes([sample.id])
        _batch_measure(dialog, rule, click, wait)
        assert snapshot() == before
    assert check("記憶", "complete") == "記憶"
    assert js("document.querySelector('[data-frequency] strong + span')!==null")
    assert js("document.querySelector('[data-frequency]').innerText.includes('76')")
    click("[data-frequency] summary")
    frame("details", "[data-frequency]")
    assert check("食べた", "complete") == "食べる"
    assert js("document.querySelector('[data-frequency]').innerText.includes('94')")
    check("今日", "ambiguous")
    click("[data-frequency] button")
    wait("!!document.querySelector('[data-frequency=complete]')")
    frame("chosen", "[data-frequency]")
    frame("refine-word", "main form")
    check("雪が降る", "preliminary")
    assert js("document.querySelector('main form select').value") == "auto"
    js("""(()=>{const e=document.querySelector('main form select');e.value='expression';
        e.dispatchEvent(new Event('change',{bubbles:true}))})()""")
    frame("refine-expression", "main form")
    js("""(()=>{const e=document.querySelector('main form select');e.value='auto';
        e.dispatchEvent(new Event('change',{bubbles:true}))})()""")
    click("main form summary")
    check("。", "unresolved")
    click("[data-section=words]")
    wait("!!document.querySelector('[data-testid=word-count]')")
    if PHASE != "restart":
        click("main header button")
        wait("!!document.querySelector('form input[type=number]')")
        fill("form input[lang=ja]", "学校")
        fill("form input[type=number]", "0")
        frame("edit-zero", "form")
        click("form button[type=submit]")
    wait("!!document.querySelector('tbody tr, main [role=alert]')", 60)
    assert js("!!document.querySelector('tbody tr')"), js(
        "document.querySelector('main').innerText"
    )
    frame("personal-list", "tbody tr")
    assert js("document.querySelector('tbody tr').innerText.includes('学校')")
    click("[data-section=tools]")
    wait("!!document.querySelector('main form input')")
    check("学校", "personal")
    assert js(
        "document.querySelector('[data-frequency] strong + span')"
        ".previousElementSibling.innerText==='0'"
    )
    if PHASE == "restart":
        click("[data-section=words]")
        click("tbody tr button:first-child")
        wait("!!document.querySelector('form input[type=number]')")
        fill("form input[type=number]", "28")
        click("form button[type=submit]")
        wait("document.querySelector('tbody tr')?.innerText.includes('28')")
        click("tbody tr button:last-child")
        click("[role=menuitem]")
        click("[role=alertdialog] button:last-child")
        wait("document.querySelector('[data-testid=word-count]')?.dataset.total==='0'")
        click("[data-section=tools]")
        wait("!!document.querySelector('main form input')")
        check("学校", "complete")
        assert js("document.querySelector('[data-frequency]').innerText.includes('91')")
        click("article button:first-child")
        wait("!!document.querySelector('[role=alertdialog] fieldset')")
        click("[role=alertdialog] label:has(+ fieldset) input")
        wait("!document.querySelector('[role=alertdialog] fieldset')")
        fill("[role=alertdialog] input:not([type=checkbox])", "Неверный тег")
        wait("document.querySelector('[role=alertdialog] button:last-child').disabled")
        frame("invalid", "[role=alertdialog]")
        fill("[role=alertdialog] input:not([type=checkbox])", "頻度")
        frame("tag-preview", "[role=alertdialog]")
        click("[role=alertdialog] button:last-child")
        click(".footer-actions button:nth-child(3)")
        _wait_until(lambda: dialog.config.frequency.rules[0].prefix == "頻度")
        assert not dialog.config.frequency.rules[0].targets
        frame("tag-only", "article")
        click("article button:last-child")
        click(".footer-actions button:nth-child(3)")
        _wait_until(lambda: not dialog.config.frequency.rules)
        click("[data-section=dictionaries]")
        row = "[data-source=cejc-suw]"

        def menu(number):
            click(row + " button[aria-haspopup=menu]")
            click(f"[role=menuitem]:nth-child({number})")

        def done():
            wait("!!document.querySelector('main .notice:not(.operation)')", 120)
            assert not js("!!document.querySelector('main [role=alert]')")

        menu(2)
        done()
        menu(3)
        done()
        menu(1)
        frame("replace", "[role=alertdialog]")
        click("[role=alertdialog] button:last-child")
        click("main .operation button")
        done()
        wrong = json.loads(os.environ["TOOLKIT_CORPORA"])["bccwj-suw"]
        with patch.object(qt.QFileDialog, "getOpenFileName", return_value=(wrong, "")):
            click(".advanced-import summary")
            fill(".advanced-import input", "cejc-suw")
            click(".advanced-import button")
            wait("!!document.querySelector('main [role=alert]')")
        frame("error", "main [role=alert]")
        for key in ("bccwj-suw", "cejc-suw"):
            assert js(f"document.querySelector('main [role=alert]').innerText.includes('{key}')")
        paths = json.loads(os.environ["TOOLKIT_CORPORA"])
        with patch.object(
            qt.QFileDialog, "getOpenFileName", return_value=(paths["tatoeba-jpn"], "")
        ):
            click("[data-import]")
            click("[role=alertdialog] button:last-child")
            wait("document.querySelector('[role=alertdialog]')?.innerText.includes('tatoeba-jpn')")
            frame("local-replace", "[role=alertdialog]")
            click("[role=alertdialog] button:first-child")
            done()
        menu(2)
        done()
        menu(5)
        frame("remove", "[role=alertdialog]")
        click("[role=alertdialog] button:last-child")
        wait("!!document.querySelector('[data-install=cejc-suw]')")
        click("[data-section=tools]")
        wait("!!document.querySelector('main form input')")
        check("記憶", "preliminary")
    assert snapshot() == before
    return {
        "seconds": times,
        "python": sys.version,
        "anki": _version("aqt"),
        "rules": len(dialog.config.frequency.rules),
    }


def _review_measure(dialog) -> dict:
    """Полная импортированная колода и сохранённое правило одноразового профиля."""
    web = dialog.web
    test = import_module("PyQt6.QtTest").QTest
    clock = time.monotonic
    measurements = []
    timings = {}
    frames = RESULT.with_suffix(".frames")
    frames.mkdir()
    started = clock()
    gaps = []
    pulse = QTimer()
    capture = QTimer()
    previous = started

    def sample():
        nonlocal previous
        current = clock()
        gaps.append(current - previous)
        previous = current

    def frame():
        if not dialog.isActiveWindow():
            return
        rect = dialog.geometry()
        for point in (rect.center(), rect.topLeft(), rect.bottomRight()):
            widget = qt.QApplication.widgetAt(point)
            if widget is None or widget.window() != dialog:
                return
        image = dialog.screen().grabWindow(int(dialog.winId()))
        if not image.isNull():
            image.save(str(frames / f"{round((clock() - started) * 1000):08}.jpg"), "JPG", 90)

    def wait(code):
        _note(code)
        _wait_until(lambda: _evaluate(web, code), 180)

    def click(selector):
        x, y = _evaluate(
            web,
            f"""(()=>{{
            const node=document.querySelector({json.dumps(selector)});
            node.scrollIntoView({{block:'nearest'}});
            const r=node.getBoundingClientRect();
            return [r.x+r.width/2,r.y+r.height/2]}})()""",
        )
        target = web.focusProxy()
        point = target.mapFromGlobal(web.mapToGlobal(qt.QPoint(round(x), round(y))))
        test.mouseMove(target, point)
        test.mouseClick(target, qt.Qt.MouseButton.LeftButton, pos=point)

    def record(action, start, first=None):
        sample()
        measurements.append(
            dict(
                action=action,
                seconds=clock() - start,
                first=first,
                gap=max(gaps),
                memory=_memory(),
                calls=dict(timings),
            )
        )
        timings.clear()
        gaps.clear()

    def counted(fn, key):
        def wrapped(*args, **kwargs):
            timings[key] = timings.get(key, 0) + 1
            return fn(*args, **kwargs)

        return wrapped

    def browser():
        return aqt.dialogs.getInstance("Browser")

    wait("!!document.querySelector('[data-section=tools]')")
    click("[data-section=tools]")
    wait("!!document.querySelector('[data-scan]:not(:disabled)')")
    before = aqt.mw.col.db.all("select id,flds,tags from notes order by id")
    pulse.timeout.connect(sample)
    capture.timeout.connect(frame)
    pulse.start(16)
    sample()
    gaps.clear()
    try:
        start = clock()
        click("[data-scan]")
        wait("!!document.querySelector('[data-review]:not(:disabled)')")
        record("scan", start)
        plan = dialog.plan
        assert plan.counts["total"] == len(before) and plan.counts["review"] > 8
        frequency = import_module("anki_toolkit.modules.frequency")
        ready = (
            "!!document.querySelector('[data-case]') && "
            "!!document.querySelector('[data-resolution] select:not(:disabled)')"
        )
        capture.start(80)
        with (
            patch.object(
                frequency.Analyzer, "__init__", counted(frequency.Analyzer.__init__, "analyzer")
            ),
            patch.object(
                frequency.Positions, "__init__", counted(frequency.Positions.__init__, "positions")
            ),
            patch.object(
                frequency.Analyzer, "candidate", counted(frequency.Analyzer.candidate, "candidate")
            ),
        ):
            for turn in range(3):
                test.qWait(300)
                start = clock()
                click("[data-review]")
                wait("!!document.querySelector('[data-resolution]')")
                first = clock() - start
                wait(ready)
                record("open", start, first)
                test.qWait(300)
                if turn == 0:
                    start = clock()
                    click("[data-next]")
                    wait(ready)
                    record("next", start)
                    start = clock()
                    click("[data-resolution] select")
                    test.qWait(150)
                    target = qt.QApplication.focusWidget() or web.focusProxy()
                    test.keyClick(target, qt.Qt.Key.Key_Down)
                    test.keyClick(target, qt.Qt.Key.Key_Return)
                    wait("document.querySelector('[data-resolution] select')?.value==='ambiguous'")
                    wait(ready)
                    record("filter", start)
                    test.keyClick(web.focusProxy(), qt.Qt.Key.Key_PageDown)
                    test.qWait(200)
                    test.keyClick(web.focusProxy(), qt.Qt.Key.Key_PageUp)
                    dialog.resize(dialog.width() - 40, dialog.height() - 40)
                    test.qWait(300)
                if turn == 2:
                    start = clock()
                    click("[data-edit]")
                    _wait_until(lambda: browser() and browser().isVisible())
                    record("edit", start)
                    test.qWait(800)
                    start = clock()
                    browser().close()
                    dialog.activateWindow()
                    _wait_until(dialog.isActiveWindow)
                    test.qWait(200)
                    wait(ready)
                    record("return", start)
                start = clock()
                click("[data-back]")
                wait("!document.querySelector('[data-resolution]')")
                record("close", start)
    finally:
        pulse.stop()
        capture.stop()
        RESULT.with_suffix(".timings.json").write_text(json.dumps(measurements), "utf8")
    assert aqt.mw.col.db.all("select id,flds,tags from notes order by id") == before
    assert not any(item["calls"] for item in measurements), "Очередь повторила анализ"
    return dict(
        measurements=measurements,
        counts=dict(plan.counts),
        revisions=plan.revisions,
        frames=len(list(frames.glob("*.jpg"))),
        scale=dialog.devicePixelRatioF(),
        anki=aqt.appVersion,
        qt=qt.qVersion(),
        environment=_evaluate(web, "[document.documentElement.dataset.theme,navigator.userAgent]"),
    )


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
            if PHASE == "review":
                holder.update(_review_measure(dialog))
            elif PHASE in ("frequency", "restart", "network"):
                holder.update(_frequency(dialog))
            else:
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
        elif PHASE in ("run", "frequency", "restart", "network", "review"):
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
