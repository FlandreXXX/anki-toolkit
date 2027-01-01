"""Контракт метаданных, манифеста и управления моделями AivisHub/AIVMX."""

import hashlib
import json
from pathlib import Path
from threading import Event
from typing import Any
from unittest.mock import Mock

import pytest

from anki_toolkit.audio import models
from anki_toolkit.audio.transport import AudioError

UID = "ac09666c-6ae1-4c73-b0e6-404aa5915cdb"
PAYLOAD = b"payload"
BLANK = [" ", "   ", "\t", "\n", "\u00a0"]


def write_aivmx(path: Path, **manifest: Any) -> Path:
    data: dict[str, Any] = {"uuid": UID, "version": "1.0.0", "name": "Тест"} | manifest
    header = json.dumps({"__metadata__": {"aivm_manifest": json.dumps(data)}}).encode()
    path.write_bytes(len(header).to_bytes(8, "little") + header + PAYLOAD)
    return path


def catalog_metadata(**changes: Any) -> dict[str, Any]:
    metadata: dict[str, Any] = {
        "aivm_model_uuid": UID,
        "name": "Тест",
        "version": "1.0.0",
        "license_type": "CC0",
        "license_text": None,
        "file_size": len(PAYLOAD),
        "model_type": "AIVMX",
        "model_format": "ONNX",
        "model_architecture": "Style-Bert-VITS2",
        "checksum": hashlib.sha256(PAYLOAD).hexdigest(),
    }
    metadata.update(changes)
    return metadata


def engine_data() -> dict[str, Any]:
    return {
        "is_loaded": False,
        "is_update_available": True,
        "latest_version": "2.0.0",
        "file_path": "/models/voice.aivmx",
        "manifest": {
            "uuid": UID,
            "name": "Тест",
            "version": "1.0.0",
            "model_format": "ONNX",
            "model_architecture": "Style-Bert-VITS2",
            "license": "CC0",
            "speakers": [{"uuid": UID, "supported_languages": ["ja"]}],
        },
        "speakers": [
            {
                "speaker": {
                    "speaker_uuid": UID,
                    "name": "Голос",
                    "styles": [{"name": "Стиль", "id": 13}],
                }
            }
        ],
    }


def stored_model(version: str = "1.0.0") -> models.Model:
    data = engine_data()
    data["manifest"]["version"] = version
    return models.model(data, UID)


def record_request(events: list[str], *responses: Any):
    pending = iter(responses)

    def request(url: str, method: str = "GET", **kwargs: Any) -> Any:
        events.append(f"request:{method}")
        result = next(pending)
        if isinstance(result, BaseException):
            raise result
        return result

    return request


@pytest.mark.parametrize("license_text", [None, "", "Условия лицензии"])
def test_catalog_preserves_valid_metadata(monkeypatch, license_text):
    metadata = catalog_metadata(license_text=license_text)
    monkeypatch.setattr(models, "request", Mock(return_value={"model_files": [metadata]}))
    assert models.catalog(models.HUB + UID) == {
        "name": "Тест",
        "version": "1.0.0",
        "license_type": "CC0",
        "license_text": license_text,
        "model_architecture": "Style-Bert-VITS2",
        "file_size": len(PAYLOAD),
        "checksum": hashlib.sha256(PAYLOAD).hexdigest(),
        "uuid": UID,
        "source": models.HUB + UID,
    }


def test_catalog_keeps_padded_meaningful_metadata(monkeypatch):
    metadata = catalog_metadata(name=" Тест ", version=" 1.0.0 ", license_type=" CC0 ")
    monkeypatch.setattr(models, "request", Mock(return_value={"model_files": [metadata]}))
    result = models.catalog(models.HUB + UID)
    assert result["name"] == " Тест "
    assert result["version"] == " 1.0.0 "
    assert result["license_type"] == " CC0 "


@pytest.mark.parametrize("field", ["name", "version", "license_type"])
@pytest.mark.parametrize("blank", BLANK)
def test_catalog_rejects_blank_required_fields(monkeypatch, field, blank):
    metadata = catalog_metadata(**{field: blank})
    monkeypatch.setattr(models, "request", Mock(return_value={"model_files": [metadata]}))
    with pytest.raises(AudioError) as error:
        models.catalog(models.HUB + UID)
    assert error.value.kind == "model"
    assert "имя, версия или лицензия" in str(error.value)


@pytest.mark.parametrize("license_text", [1, True, ["текст"]])
def test_catalog_rejects_non_string_license_text(monkeypatch, license_text):
    metadata = catalog_metadata(license_text=license_text)
    monkeypatch.setattr(models, "request", Mock(return_value={"model_files": [metadata]}))
    with pytest.raises(AudioError) as error:
        models.catalog(models.HUB + UID)
    assert error.value.kind == "model"


def test_catalog_keeps_optional_https_license_url_in_fingerprint(monkeypatch):
    metadata = catalog_metadata(license_url="https://example.org/license")
    monkeypatch.setattr(models, "request", Mock(return_value={"model_files": [metadata]}))
    result = models.catalog(models.HUB + UID)
    assert result["license_url"] == "https://example.org/license"
    plain = models._metadata(catalog_metadata(), UID)
    assert "license_url" not in plain
    assert models.fingerprint(result) != models.fingerprint(plain)
    metadata.pop("license_url")
    assert models._metadata(metadata, UID) == plain


@pytest.mark.parametrize("license_url", ["http://example.org", "", 1, True, "javascript:alert(1)"])
def test_catalog_rejects_invalid_license_url(monkeypatch, license_url):
    metadata = catalog_metadata(license_url=license_url)
    monkeypatch.setattr(models, "request", Mock(return_value={"model_files": [metadata]}))
    with pytest.raises(AudioError) as error:
        models.catalog(models.HUB + UID)
    assert error.value.kind == "model"


def test_onnx_manifest_skips_graph_and_checks_metadata_boundaries(tmp_path):
    path = tmp_path / "voice.aivmx"
    data = {"uuid": UID, "version": "1.0.0"}
    payload = json.dumps(data).encode()
    entry = b"\x0a\x0daivm_manifest\x12" + bytes([len(payload)]) + payload
    metadata = b"\x72" + bytes([len(entry)]) + entry
    graph = (
        b"\x08\x08\x3a\x80\x01"
        + metadata.ljust(128, b"\0")
        + b"\x39"
        + b"\0" * 8
        + b"\x3d"
        + b"\0" * 4
    )
    path.write_bytes(graph + b"\x72\x06\x0a\x01x\x12\x01y" + metadata)
    assert models.manifest(path) == data
    for invalid in (
        graph,
        graph + metadata[:-1],
        graph + b"\x72\x04\x0a\x00\x0a\x00",
        b"\x08\x01" * 65536 + metadata,
        graph + metadata + metadata,
        graph + b"\x72\x01\x12",
        graph + b"\x72\x02\x0a\x7f",
        graph + b"\x72" + b"\x80" * 10,
        graph + b"\x0f\x01",
    ):
        path.write_bytes(invalid)
        with pytest.raises(AudioError, match="манифест AIVMX"):
            models.manifest(path)


def test_manifest_reads_valid_header(tmp_path):
    path = write_aivmx(tmp_path / "voice.aivmx")
    assert models.manifest(path) == {"uuid": UID, "version": "1.0.0"}


@pytest.mark.parametrize("blank", BLANK)
def test_manifest_rejects_blank_version(tmp_path, blank):
    path = write_aivmx(tmp_path / "voice.aivmx", version=blank)
    with pytest.raises(AudioError) as error:
        models.manifest(path)
    assert error.value.kind == "model"
    assert "манифест AIVMX" in str(error.value)


@pytest.mark.parametrize("uid", ["", "   ", "not-a-uuid"])
def test_manifest_rejects_invalid_uuid(tmp_path, uid):
    path = write_aivmx(tmp_path / "voice.aivmx", uuid=uid)
    with pytest.raises(AudioError) as error:
        models.manifest(path)
    assert error.value.kind == "model"


def test_manifest_header_limit_is_named_and_enforced(tmp_path):
    assert models.AIVMX_HEADER_LIMIT == 100 * 1024**2
    path = tmp_path / "voice.aivmx"
    path.write_bytes((models.AIVMX_HEADER_LIMIT + 1).to_bytes(8, "little"))
    with pytest.raises(AudioError) as error:
        models.manifest(path)
    assert error.value.kind == "model"
    assert "манифест AIVMX" in str(error.value)


def test_prepare_snapshots_local_model(tmp_path):
    source = write_aivmx(tmp_path / "voice.aivmx")
    with models.prepare(str(source), Mock()) as (path, info, label):
        assert path != source
        assert path.read_bytes() == source.read_bytes()
        assert info == {"uuid": UID, "version": "1.0.0"}
        assert label == str(source)


def test_prepare_rejects_changed_hub_metadata(monkeypatch):
    metadata = catalog_metadata()
    monkeypatch.setattr(models, "request", Mock(return_value={"model_files": [metadata]}))
    expected = models.fingerprint(models.catalog(models.HUB + UID))
    download = Mock(side_effect=AssertionError("скачивание не должно начинаться"))
    monkeypatch.setattr(models, "download", download)
    metadata["license_type"] = "Proprietary"
    with (
        pytest.raises(AudioError, match="изменились"),
        models.prepare(models.HUB + UID, Mock(), expected=expected),
    ):
        pass
    download.assert_not_called()


def test_model_maps_valid_engine_response():
    assert models.model(engine_data(), UID) == models.Model(
        uuid=UID,
        name="Тест",
        version="1.0.0",
        architecture="Style-Bert-VITS2",
        license="CC0",
        speakers=[
            {
                "uuid": UID,
                "name": "Голос",
                "styles": [{"name": "Стиль", "id": 13}],
                "languages": ["ja"],
            }
        ],
        loaded=False,
        update_available=True,
        latest_version="2.0.0",
        source="/models/voice.aivmx",
    )


def test_model_allows_optional_engine_fields_absent():
    data = engine_data()
    del data["manifest"]["license"]
    del data["latest_version"]
    del data["file_path"]
    result = models.model(data, UID)
    assert result.license is None
    assert result.latest_version is None
    assert result.source is None


@pytest.mark.parametrize("field", ["name", "version", "uuid"])
@pytest.mark.parametrize("blank", BLANK)
def test_model_rejects_blank_manifest_text(field, blank):
    data = engine_data()
    data["manifest"][field] = blank
    uid = blank if field == "uuid" else UID
    with pytest.raises(AudioError) as error:
        models.model(data, uid)
    assert error.value.kind == "model"
    assert str(error.value) == "Несовместимые данные модели"


def test_model_rejects_mismatched_uuid():
    data = engine_data()
    data["manifest"]["uuid"] = "11111111-1111-4111-8111-111111111111"
    with pytest.raises(AudioError) as error:
        models.model(data, UID)
    assert error.value.kind == "model"


@pytest.mark.parametrize(
    "case",
    [
        "missing_manifest",
        "manifest_not_dict",
        "missing_name",
        "missing_version",
        "missing_uuid",
        "non_text_name",
        "missing_loaded",
        "missing_manifest_speakers",
        "manifest_speakers_not_list",
        "bad_manifest_speaker",
        "missing_speakers",
        "speakers_not_list",
        "bad_speaker_entry",
        "bad_styles",
        "bad_license",
        "bad_latest_version",
        "bad_file_path",
    ],
)
def test_model_wraps_malformed_engine_response(case):
    data = engine_data()
    manifest = data["manifest"]
    if case == "missing_manifest":
        del data["manifest"]
    elif case == "manifest_not_dict":
        data["manifest"] = None
    elif case == "missing_name":
        del manifest["name"]
    elif case == "missing_version":
        del manifest["version"]
    elif case == "missing_uuid":
        del manifest["uuid"]
    elif case == "non_text_name":
        manifest["name"] = 123
    elif case == "missing_loaded":
        del data["is_loaded"]
    elif case == "missing_manifest_speakers":
        del manifest["speakers"]
    elif case == "manifest_speakers_not_list":
        manifest["speakers"] = None
    elif case == "bad_manifest_speaker":
        manifest["speakers"] = [None]
    elif case == "missing_speakers":
        del data["speakers"]
    elif case == "speakers_not_list":
        data["speakers"] = None
    elif case == "bad_speaker_entry":
        data["speakers"] = [{"speaker": None}]
    elif case == "bad_styles":
        data["speakers"][0]["speaker"]["styles"] = "стиль"
    elif case == "bad_license":
        manifest["license"] = {"name": "CC0"}
    elif case == "bad_latest_version":
        data["latest_version"] = 2
    elif case == "bad_file_path":
        data["file_path"] = 42
    with pytest.raises(AudioError) as error:
        models.model(data, UID)
    assert error.value.kind == "model"
    assert str(error.value) == "Несовместимые данные модели"


def test_installed_wraps_malformed_engine_response(monkeypatch):
    data = engine_data()
    data["manifest"]["version"] = " \t"
    monkeypatch.setattr(models, "request", Mock(return_value={UID: data}))
    with pytest.raises(AudioError) as error:
        models.installed("http://127.0.0.1:1")
    assert error.value.kind == "model"


def test_manage_add_requires_prepared(monkeypatch, tmp_path):
    source = write_aivmx(tmp_path / "voice.aivmx")
    request = Mock(side_effect=AssertionError("manage не должен обращаться к сети"))
    download = Mock(side_effect=AssertionError("manage не должен скачивать модель"))
    prepare = Mock(side_effect=AssertionError("manage не должен готовить модель"))
    monkeypatch.setattr(models, "request", request)
    monkeypatch.setattr(models, "download", download)
    monkeypatch.setattr(models, "prepare", prepare)
    with pytest.raises(AudioError) as error:
        models.manage("http://127.0.0.1:1", "add", str(source), Mock())
    assert error.value.kind == "model"
    assert "не подготовлена" in str(error.value)
    prepare.assert_not_called()
    request.assert_not_called()
    download.assert_not_called()


def test_manage_add_installs_prepared_tuple(monkeypatch, tmp_path):
    path = tmp_path / "snapshot.aivmx"
    info = {"uuid": UID, "version": "1.0.0"}
    notify = Mock()
    check = Mock()
    before = Mock()
    after = Mock()
    install_prepared = Mock(return_value={"installed": [UID]})
    monkeypatch.setattr(models, "install_prepared", install_prepared)
    result = models.manage(
        "http://127.0.0.1:1",
        "add",
        "ignored",
        notify,
        check_engine=check,
        before_mutation=before,
        after_mutation=after,
        prepared=(path, info, "источник"),
    )
    assert result == {"installed": [UID]}
    install_prepared.assert_called_once_with(
        "http://127.0.0.1:1",
        path,
        info,
        "источник",
        notify,
        check_engine=check,
        before_mutation=before,
        after_mutation=after,
        request_started=None,
        cancel=None,
    )


def test_install_prepared_callback_order(monkeypatch, tmp_path):
    events: list[str] = []
    installed_results = [{}, {UID: stored_model()}]

    def fake_installed(endpoint, *, cancel=None):
        events.append("installed")
        return installed_results.pop(0)

    def fake_upload(endpoint, path, notify, *, cancel=None, on_start=None):
        events.append("upload")

    def fake_check():
        events.append("check_engine")

    monkeypatch.setattr(models, "installed", fake_installed)
    monkeypatch.setattr(models, "upload", fake_upload)
    result = models.install_prepared(
        "http://127.0.0.1:1",
        tmp_path / "model.aivmx",
        {"uuid": UID, "version": "1.0.0"},
        "источник",
        Mock(),
        check_engine=fake_check,
        before_mutation=lambda: events.append("before_mutation"),
        after_mutation=lambda: events.append("after_mutation"),
    )
    assert events == [
        "check_engine",
        "installed",
        "before_mutation",
        "upload",
        "after_mutation",
        "installed",
    ]
    assert result["source"] == "источник"
    assert result["installed"] == [UID]
    assert result["changed"][0]["version"] == "1.0.0"


def test_install_prepared_cancel_after_preflight_skips_upload(monkeypatch, tmp_path):
    cancel = Event()
    upload = Mock()
    monkeypatch.setattr(models, "installed", lambda endpoint, *, cancel=None: {})
    monkeypatch.setattr(models, "upload", upload)
    with pytest.raises(AudioError) as error:
        models.install_prepared(
            "http://127.0.0.1:1",
            tmp_path / "model.aivmx",
            {"uuid": UID, "version": "1.0.0"},
            "источник",
            Mock(),
            before_mutation=cancel.set,
            cancel=cancel,
        )
    upload.assert_not_called()
    assert error.value.kind == "closed"


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ("check_engine", ["check_engine"]),
        ("before_installed", ["check_engine", "installed"]),
        ("before_mutation", ["check_engine", "installed", "before_mutation"]),
        ("upload", ["check_engine", "installed", "before_mutation", "upload"]),
        (
            "after_mutation",
            ["check_engine", "installed", "before_mutation", "upload", "after_mutation"],
        ),
        (
            "verification",
            [
                "check_engine",
                "installed",
                "before_mutation",
                "upload",
                "after_mutation",
                "installed",
            ],
        ),
    ],
)
def test_install_prepared_callback_failures(monkeypatch, tmp_path, failure, expected):
    events: list[str] = []
    installed_count = 0

    def fake_installed(endpoint, *, cancel=None):
        nonlocal installed_count
        installed_count += 1
        events.append("installed")
        if failure == "before_installed" and installed_count == 1:
            raise RuntimeError("сбой")
        if installed_count == 1:
            return {}
        return {UID: stored_model("9.9.9" if failure == "verification" else "1.0.0")}

    def fake_upload(endpoint, path, notify, *, cancel=None, on_start=None):
        events.append("upload")
        if failure == "upload":
            raise AudioError("model", "сбой")

    def fake_check():
        events.append("check_engine")
        if failure == "check_engine":
            raise RuntimeError("сбой")

    def fake_before():
        events.append("before_mutation")
        if failure == "before_mutation":
            raise RuntimeError("сбой")

    def fake_after():
        events.append("after_mutation")
        if failure == "after_mutation":
            raise RuntimeError("сбой")

    monkeypatch.setattr(models, "installed", fake_installed)
    monkeypatch.setattr(models, "upload", fake_upload)
    with pytest.raises((AudioError, RuntimeError)):
        models.install_prepared(
            "http://127.0.0.1:1",
            tmp_path / "model.aivmx",
            {"uuid": UID, "version": "1.0.0"},
            "источник",
            Mock(),
            check_engine=fake_check,
            before_mutation=fake_before,
            after_mutation=fake_after,
        )
    assert events == expected


@pytest.mark.parametrize("action", ["update", "delete"])
def test_manage_update_and_delete_callback_order(monkeypatch, action):
    events: list[str] = []
    updated = engine_data()
    updated["manifest"]["version"] = "2.0.0"
    updated["latest_version"] = "2.0.0"
    updated["is_update_available"] = False
    responses = [engine_data(), None]
    if action == "update":
        responses.append(updated)
    installed = Mock(side_effect=lambda endpoint, *, cancel=None: events.append("installed") or {})
    monkeypatch.setattr(models, "request", record_request(events, *responses))
    monkeypatch.setattr(models, "installed", installed)
    before = Mock(side_effect=lambda: events.append("before_mutation"))
    after = Mock(side_effect=lambda: events.append("after_mutation"))
    notify = Mock(side_effect=lambda _: events.append("notify"))
    result = models.manage(
        "http://127.0.0.1:1",
        action,
        UID,
        notify,
        before_mutation=before,
        after_mutation=after,
    )
    if action == "update":
        assert events == [
            "request:GET",
            "notify",
            "before_mutation",
            "request:POST",
            "after_mutation",
            "request:GET",
        ]
        assert result["version"] == "2.0.0"
        installed.assert_not_called()
    else:
        assert events == [
            "request:GET",
            "before_mutation",
            "request:DELETE",
            "after_mutation",
            "installed",
        ]
        assert result == {"removed": UID}
    assert before.call_count == 1
    assert after.call_count == 1


@pytest.mark.parametrize(
    ("action", "stage", "expected"),
    [
        ("update", "precheck", ["request:GET"]),
        ("delete", "precheck", ["request:GET"]),
        ("update", "send", ["request:GET", "notify", "before_mutation", "request:POST"]),
        ("delete", "send", ["request:GET", "before_mutation", "request:DELETE"]),
        ("update", "before", ["request:GET", "notify", "before_mutation"]),
        ("delete", "before", ["request:GET", "before_mutation"]),
        (
            "update",
            "after",
            ["request:GET", "notify", "before_mutation", "request:POST", "after_mutation"],
        ),
        ("delete", "after", ["request:GET", "before_mutation", "request:DELETE", "after_mutation"]),
    ],
)
def test_manage_mutation_callback_failures(monkeypatch, action, stage, expected):
    events: list[str] = []
    error = AudioError("model", "сбой")
    if stage == "precheck":
        responses = [error]
    elif stage == "send":
        responses = [engine_data(), error]
    else:
        responses = [engine_data(), None]
    installed = Mock(side_effect=lambda endpoint, *, cancel=None: events.append("installed") or {})
    monkeypatch.setattr(models, "request", record_request(events, *responses))
    monkeypatch.setattr(models, "installed", installed)

    def before():
        events.append("before_mutation")
        if stage == "before":
            raise RuntimeError("сбой")

    def after():
        events.append("after_mutation")
        if stage == "after":
            raise RuntimeError("сбой")

    with pytest.raises((AudioError, RuntimeError)):
        models.manage(
            "http://127.0.0.1:1",
            action,
            UID,
            Mock(side_effect=lambda _: events.append("notify")),
            before_mutation=before,
            after_mutation=after,
        )
    assert events == expected
    installed.assert_not_called()


@pytest.mark.parametrize("action", ["info", "check", "list", "load", "unload"])
def test_manage_non_mutation_actions_do_not_call_callbacks(monkeypatch, action):
    before = Mock(side_effect=AssertionError("callback не должен вызываться"))
    after = Mock(side_effect=AssertionError("callback не должен вызываться"))
    if action == "list":
        monkeypatch.setattr(models, "installed", Mock(return_value={}))
        monkeypatch.setattr(
            models, "request", Mock(side_effect=AssertionError("запрос не должен выполняться"))
        )
    elif action in ("info", "check"):
        monkeypatch.setattr(models, "request", Mock(return_value=engine_data()))
    else:
        current = engine_data()
        current["is_loaded"] = action == "unload"
        result = engine_data()
        result["is_loaded"] = action == "load"
        monkeypatch.setattr(models, "request", Mock(side_effect=[current, None, result]))
    outcome = models.manage(
        "http://127.0.0.1:1",
        action,
        UID,
        Mock(),
        before_mutation=before,
        after_mutation=after,
    )
    assert outcome["models" if action == "list" else "uuid"] == ([] if action == "list" else UID)
    before.assert_not_called()
    after.assert_not_called()


def test_catalog_cancel_reaches_transport(monkeypatch):
    cancel = Event()
    request = Mock(return_value={"model_files": [catalog_metadata()]})
    monkeypatch.setattr(models, "request", request)
    assert models.catalog(models.HUB + UID, cancel=cancel)["uuid"] == UID
    assert request.call_args.kwargs["cancel"] is cancel


def test_installed_cancel_reaches_transport(monkeypatch):
    cancel = Event()
    endpoint = "http://localhost:10101"
    canonical = Mock(return_value="http://127.0.0.1:10101")
    request = Mock(return_value={UID: engine_data()})
    observe = Mock()
    monkeypatch.setattr(models, "canonical_endpoint", canonical)
    monkeypatch.setattr(models, "request", request)
    monkeypatch.setattr(models.cache, "observe_models", observe)
    assert UID in models.installed(endpoint, cancel=cancel)
    canonical.assert_called_once_with(endpoint, cancel=cancel)
    assert request.call_args.kwargs["cancel"] is cancel
    assert observe.call_args.kwargs["cancel"] is cancel


@pytest.mark.parametrize("action", ["info", "check"])
def test_manage_read_cancel_reaches_transport(monkeypatch, action):
    cancel = Event()
    endpoint = "http://localhost:10101"
    canonical = Mock(return_value="http://127.0.0.1:10101")
    request = Mock(return_value=engine_data())
    observe = Mock()
    monkeypatch.setattr(models, "canonical_endpoint", canonical)
    monkeypatch.setattr(models, "request", request)
    monkeypatch.setattr(models.cache, "observe_models", observe)
    result = models.manage(endpoint, action, UID, Mock(), cancel=cancel)
    assert result["uuid"] == UID
    canonical.assert_called_once_with(endpoint, cancel=cancel)
    assert request.call_args.kwargs["cancel"] is cancel
    assert observe.call_args.kwargs["cancel"] is cancel


def test_manage_list_cancel_reaches_installed(monkeypatch):
    cancel = Event()
    endpoint = "http://localhost:10101"
    canonical = Mock(return_value="http://127.0.0.1:10101")
    installed = Mock(return_value={})
    monkeypatch.setattr(models, "canonical_endpoint", canonical)
    monkeypatch.setattr(models, "installed", installed)
    assert models.manage(endpoint, "list", "", Mock(), cancel=cancel) == {"models": []}
    canonical.assert_called_once_with(endpoint, cancel=cancel)
    installed.assert_called_once_with("http://127.0.0.1:10101", cancel=cancel)


def test_install_prepared_cancel_reaches_preflight_transport(monkeypatch, tmp_path):
    cancel = Event()
    endpoint = "http://localhost:10101"
    canonical = Mock(return_value="http://127.0.0.1:10101")
    installed = Mock(side_effect=[{}, {UID: stored_model()}])
    monkeypatch.setattr(models, "canonical_endpoint", canonical)
    monkeypatch.setattr(models, "installed", installed)
    monkeypatch.setattr(models, "upload", Mock())
    monkeypatch.setattr(models.cache, "invalidate", Mock())
    models.install_prepared(
        endpoint,
        tmp_path / "model.aivmx",
        {"uuid": UID, "version": "1.0.0"},
        "источник",
        Mock(),
        cancel=cancel,
    )
    canonical.assert_called_once_with(endpoint, cancel=cancel)
    assert [call.kwargs["cancel"] for call in installed.call_args_list] == [cancel, cancel]
