"""Контракт метаданных, манифеста и управления моделями AivisHub/AIVMX."""

import hashlib
import json
from pathlib import Path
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


def test_manage_add_requires_prepared(monkeypatch):
    request = Mock(side_effect=AssertionError("manage не должен обращаться к сети"))
    download = Mock(side_effect=AssertionError("manage не должен скачивать модель"))
    prepare = Mock(side_effect=AssertionError("manage не должен готовить модель"))
    monkeypatch.setattr(models, "request", request)
    monkeypatch.setattr(models, "download", download)
    monkeypatch.setattr(models, "prepare", prepare)
    with pytest.raises(AudioError) as error:
        models.manage("http://127.0.0.1:1", "add", "voice.aivmx", Mock())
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
    install_prepared = Mock(return_value={"installed": [UID]})
    monkeypatch.setattr(models, "install_prepared", install_prepared)
    result = models.manage(
        "http://127.0.0.1:1",
        "add",
        "ignored",
        notify,
        check_engine=check,
        prepared=(path, info, "источник"),
    )
    assert result == {"installed": [UID]}
    install_prepared.assert_called_once_with(
        "http://127.0.0.1:1", path, info, "источник", notify, check_engine=check
    )


def test_legacy_transfer_and_install_removed():
    assert not hasattr(models, "transfer")
    assert not hasattr(models, "install")
