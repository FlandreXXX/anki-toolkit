"""Строгий разбор свойств проекта для проверок SonarQube Cloud."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def parse_properties(path: Path = ROOT / "sonar-project.properties") -> dict[str, str]:
    result: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "!")):
            continue
        key, separator, value = stripped.partition("=")
        key = key.strip()
        assert key and separator, f"Некорректная строка свойства: {line!r}"
        assert key not in result, f"Повторяющийся ключ свойства: {key!r}"
        result[key] = value.strip()
    return result
