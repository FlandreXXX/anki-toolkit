"""Сборка дополнения из готового колеса и проверка комплекта поставки."""

import ast
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path
from zipfile import ZipFile, ZipInfo

DESKTOP = Path("tests/e2e/desktop")


def version():
    tree = ast.parse(Path("src/anki_toolkit/_version.py").read_text("utf8"))
    (value,) = (
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "__version__"
    )
    if not isinstance(value, str) or not re.fullmatch(
        r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", value
    ):
        raise ValueError("Ожидалась стабильная версия SemVer")
    return value


def point(value):
    match = re.fullmatch(r"([1-9][0-9])\.(0?[1-9]|1[0-2])(?:\.([0-9]{1,2}))?", value)
    if not match:
        raise ValueError(f"Некорректная стабильная версия Anki: {value!r}")
    year, month, patch = map(int, match.groups("0"))
    return year * 10000 + month * 100 + patch


def desktop(project):
    deps = tomllib.loads((project / "pyproject.toml").read_text("utf8"))["project"]["dependencies"]
    (pin,) = (dep.removeprefix("aqt[qt]==") for dep in deps if dep.startswith("aqt[qt]=="))
    expected = point(pin)
    packages = tomllib.loads((project / "uv.lock").read_text("utf8"))["package"]
    for name in ("anki", "aqt"):
        (locked,) = (pkg["version"] for pkg in packages if pkg["name"] == name)
        if point(locked) != expected:
            raise ValueError(f"Версия {name} в uv.lock не совпадает с {pin}")
    return expected


def verify_host(project, *versions):
    expected = desktop(project)
    for actual in versions:
        if point(actual) != expected:
            raise ValueError(f"Фактическая версия Anki {actual} расходится с {expected}")
    return expected


def bounds():
    minimum, current = desktop(DESKTOP / "minimum"), desktop(DESKTOP)
    if minimum > current:
        raise ValueError("Стенд старше минимальной версии Anki")
    return minimum, current


def branches():
    def calendar(number):
        year, rest = divmod(number, 10000)
        month, patch = divmod(rest, 100)
        return f"{year}.{month:02}" + (f".{patch}" if patch else "")

    minimum, current = bounds()
    return f"{calendar(minimum)}-{calendar(current)}+"


def files():
    name = f"anki_toolkit-{version()}"
    return [f"anki-toolkit-{version()}.ankiaddon", f"{name}-py3-none-any.whl", f"{name}.tar.gz"]


def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sums(folder):
    return "".join(f"{checksum(folder / name)}  {name}\n" for name in files()).encode()


def verify(folder):
    if (folder / "SHA256SUMS").read_bytes() != sums(folder):
        raise ValueError("Контрольные суммы расходятся")


def build(folder):
    addon, wheel, _ = files()
    minimum, current = bounds()
    manifest = dict(
        package="anki_toolkit_local",
        name="Anki Toolkit",
        mod=0,
        min_point_version=minimum,
        max_point_version=current,
        conflicts=[],
    )
    payload = {
        "manifest.json": json.dumps(manifest, sort_keys=True).encode(),
        "LICENSE": Path("LICENSE").read_bytes(),
    }
    with ZipFile(folder / wheel) as source:
        for name in source.namelist():
            if not name.startswith("anki_toolkit/"):
                continue
            if (
                not re.fullmatch(r"[a-zA-Z0-9_/-]+\.(?:py|json|txt|css|js|html|md)", name)
                or "//" in name
                or name in {"anki_toolkit/config.json"}
            ):
                raise ValueError(f"Недопустимый путь в wheel: {name}")
            payload["vendor/" + name] = source.read(name)
    payload["__init__.py"] = payload.pop("vendor/anki_toolkit/anki/launcher.py")
    sys.path.insert(0, str(folder / wheel))
    from anki_toolkit.core.config import default_config

    payload["config.json"] = json.dumps(
        default_config().to_mapping(), ensure_ascii=False, indent=2
    ).encode()
    for part in ("configuration", "card-pitch"):
        for file in (part + ".js", part + ".css", "THIRD-PARTY-NOTICES.md"):
            if not payload[f"vendor/anki_toolkit/resources/{part}/{file}"]:
                raise ValueError(f"Пустой ресурс {part}/{file}")
    with ZipFile(folder / addon, "w") as archive:
        for name, data in sorted(payload.items()):
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    (folder / "SHA256SUMS").write_bytes(sums(folder))
    verify(folder)
    print(sums(folder).decode())


if __name__ == "__main__":
    build(Path(sys.argv[1]))
