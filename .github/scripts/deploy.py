"""Изолированное исполнение закреплённого upload-anki-addon."""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import release
from package_addon import branches, checksum, files

REVISION = "1bf57ca6699852e0f9828857770aead6d817b05e"
DIGEST = "791e34f433235cd7b24eccd346f1874bf43e3e3acba0a01cf09e445ef4b8eb23"
ACTION = Path("uploader.mjs")


def inputs():
    identifier = os.environ["ADDON_ID"]
    if not re.fullmatch("[1-9][0-9]{0,9}", identifier) or int(identifier) > 4294967295:
        raise ValueError("Некорректный ID AnkiWeb")
    meta = json.loads(Path("docs/ankiweb.json").read_text("utf8"))
    if (
        set(meta) != {"title", "support-page", "tags", "addon-id"}
        or meta["addon-id"] != identifier
        or not all(
            isinstance(v, str) and v.strip() and len(v.splitlines()) == 1 for v in meta.values()
        )
        or not re.fullmatch(r"https://[^\s]+", meta["support-page"])
    ):
        raise ValueError("Неполные метаданные AnkiWeb")
    description = Path("docs/ankiweb.md")
    if not description.read_text("utf8").strip():
        raise ValueError("Нет описания AnkiWeb")
    return {
        **meta,
        "description-file": str(description),
        "branches": branches(),
        "addon-files": str(release.DIST / files()[0]),
    }


def fetch():
    url = (
        f"https://raw.githubusercontent.com/danny900714/upload-anki-addon/{REVISION}/dist/index.js"
    )
    subprocess.run(
        ["curl", "--disable", "--fail", "--silent", "--show-error", url, "-o", str(ACTION)],
        env={"PATH": os.environ["PATH"]},
        check=True,
    )
    if checksum(ACTION) != DIGEST:
        raise ValueError("Изменился исполняемый файл загрузчика")


def ensure_action():
    if not ACTION.is_file() or checksum(ACTION) != DIGEST:
        raise ValueError("Неверная сумма загрузчика")


def invoke(values):
    ensure_action()
    with tempfile.TemporaryDirectory() as folder:
        output = Path(folder) / "result"
        output.touch()
        env = {
            "PATH": os.environ["PATH"],
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
            "GITHUB_OUTPUT": str(output),
        }
        env.update({"INPUT_" + k.upper(): v for k, v in values.items()})
        # Ответ сервера и cookie не должны попадать даже в команды логирования Actions.
        result = subprocess.run(
            ["node", str(ACTION)],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=120,
            check=False,
        )
        lines = output.read_text("utf8").splitlines()
        if (
            result.returncode
            or len(lines) != 3
            or lines[1] != values["addon-id"]
            or not lines[2]
            or lines[0] != "addon-id<<" + lines[2]
        ):
            raise RuntimeError("Результат AnkiWeb неизвестен. Сверьте страницу до повтора.")


def prepare():
    if os.environ.get("DEPLOY") != "true":
        print("Доставка AnkiWeb выключена")
        return
    if release.state()[0] != release.main_push():
        print("Версия уже выпускалась")
        return
    if not (delivery := eligible(inputs())):
        return
    _, context = delivery
    fetch()
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf8") as file:
        print(f"context={context}", file=file)


def eligible(values):
    sha = release.confirmed()
    if release.unresolved_delivery(values["addon-id"]):
        raise ValueError("Неизвестный результат доставки предыдущей версии")
    context = f"ankiweb/{release.TAG}/{values['addon-id']}/{checksum(release.DIST / files()[0])}"
    status = release.delivery_state(sha, context)
    if status == "success":
        return None
    if status not in (None, "failure"):
        raise ValueError("Неизвестный результат предыдущей попытки")
    release.predecessor_releases("delivery")
    return sha, context


def send():
    if os.environ.get("DEPLOY") != "true":
        raise ValueError("Доставка AnkiWeb выключена")
    values = inputs()
    for key in ("username", "password"):
        values[key] = os.environ.pop(key.upper())
        if not values[key].strip():
            raise ValueError("Не заданы секреты AnkiWeb")
    if not (delivery := eligible(values)):
        return
    sha, context = delivery
    if os.environ["CONTEXT"] != context:
        raise ValueError("Не совпадает контекст доставки")
    release.verify_previous()
    ensure_action()
    release.api(f"statuses/{sha}", state="pending", context=context)
    invoke(values)
    release.api(f"statuses/{sha}", state="success", context=context)


if __name__ == "__main__":
    {"prepare": prepare, "send": send, "fetch": fetch}[sys.argv[1]]()
