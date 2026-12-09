# Участие в разработке Anki Toolkit

[English](../../CONTRIBUTING.md) · **Русский** · [简体中文](CONTRIBUTING.zh-CN.md)

[Документация и языковая политика](../../docs/README.md) · [Английские руководства](en/README.md) · [Архитектура](../../docs/architecture.md)

Проект — Python-пакет с общим ядром, CLI и Svelte-интерфейсом внутри Anki Desktop. Для первого вклада не нужно устанавливать Anki или использовать личную колоду: большая часть проверок работает на синтетических данных.

## Подготовка окружения

Нужны Git, Python из [`.python-version`](../../.python-version), [uv](https://docs.astral.sh/uv/), Node.js и pnpm для сборки окна. Минимальный Python пакета — 3.13; точные зависимости и версии инструментов определяют [pyproject.toml](../../pyproject.toml), [uv.lock](../../uv.lock), [`frontend/package.json`](../../frontend/package.json) и [pnpm-lock.yaml](../../frontend/pnpm-lock.yaml). Версию pnpm объявляет только поле `packageManager` в `frontend/package.json`, и CI ставит именно её, поэтому второго редактируемого источника версии нет; версию Node.js объявляет `node-version` в [.github/workflows/ci.yml](../../.github/workflows/ci.yml), а обновления зависимостей сопровождает Renovate ([dependency-updates.md](../dependency-updates.md)).

```console
git clone https://github.com/FlandreXXX/anki-toolkit.git
cd anki-toolkit
uv lock --check
uv sync --locked --group visual
pnpm --dir frontend install --frozen-lockfile
pnpm --dir frontend check
pnpm --dir frontend build
```

`uv sync` создаёт `.venv`, устанавливает проект в режиме разработки, группу зависимостей разработки (Ruff, Pyright, pytest и pytest-benchmark) и при `--group visual` Playwright/Pillow. Сборка Vite создаёт ресурсы `src/anki_toolkit/resources/configuration/`. Редактируйте исходники в `frontend/src/`, не сгенерированный бандл.

## Где начать изменение

| Задача | Область |
| --- | --- |
| Схема настроек, ошибки, пути | [core](../../src/anki_toolkit/core) и [конфигурация](../../docs/configuration.md) |
| Команды и сериализация CLI | [cli](../../src/anki_toolkit/cli) и [справочник CLI](../../docs/cli.md) |
| Источники, импорт, поиск, восстановление | [dictionaries](../../src/anki_toolkit/dictionaries) |
| Чтения, моры и контуры | [modules/pitch_accent](../../src/anki_toolkit/modules/pitch_accent) |
| Нативное окно и мост | [anki](../../src/anki_toolkit/anki) |
| Внешний вид и взаимодействие | [`frontend/src`](../../frontend/src) |
| Регрессии и интеграция | [tests](../../tests), [tests/e2e](../../tests/e2e) |

Проследите вызов от входной точки до владельца логики. Не переносите лингвистику или операции SQLite в UI. При изменении публичного поведения обновляйте соответствующий канонический русский документ вместе с тестом; переводы можно актуализировать отдельно согласно языковому контракту проекта.

## Проверки

```console
uv run --group visual ruff format --check
uv run --group visual ruff check
uv run --group visual pyright
uv run --group visual pytest
```

Это стандартные проверки Python. CI выполняет также проверку веб-интерфейса, сборку, проверку установленного колеса на Ubuntu, Windows и macOS, а на Linux — функциональные сценарии Chromium. Фактические команды и актуальная матрица — в [конфигурации CI](https://github.com/FlandreXXX/anki-toolkit/blob/main/.github/workflows/ci.yml). Личная колода, сеть во время тестов и Docker для обычных модульных проверок не нужны.

Для изменений лингвистики, словарей и миграций выбирайте [проверки анализа и E2E](../../docs/pitch-accent-testing.md). Для интерфейса — [Chromium и нативный Anki](../../docs/visual-testing.md). Живой APKG/Anki-стенд, визуальные захваты и бенчмарки — отдельные запуски; успешный pytest не означает, что они выполнены.

## Сборка дистрибутивов

После сборки веб-интерфейса из раздела подготовки:

```console
uv build
```

В `dist/` появятся колесо и архив исходников. Hatchling закреплён в `pyproject.toml`; фиксация одного сборочного пакета не означает побитовой воспроизводимости транзитивных зависимостей. Проверяйте установленный пакет из каталога вне исходников. Например, в PowerShell задайте `$wheel` абсолютным путём к фактическому колесу:

```powershell
$verify = Join-Path ([IO.Path]::GetTempPath()) "anki-verify-$([guid]::NewGuid())"
$requirements = "$verify-requirements.txt"
uv venv --no-project --python 3.13 $verify
uv export --locked --no-dev --no-emit-project --format requirements-txt --output-file $requirements
uv pip sync --python $verify --require-hashes $requirements
uv pip install --python $verify --no-index --no-deps $wheel
Push-Location ([IO.Path]::GetTempPath())
try {
    & (Join-Path $verify 'Scripts/python.exe') -m anki_toolkit --version
    & (Join-Path $verify 'Scripts/anki-toolkit.exe') config show --json
} finally {
    Pop-Location
}
```

На POSIX используйте `bin/python` и `bin/anki-toolkit`. CI дополнительно сверяет версию источника, модуля, метаданных и обеих точек входа, выполняет сквозную проверку чтения и записи JSON, проверяет наличие ресурсов интерфейса и схем словарей. При изменении состава дистрибутива просмотрите содержимое обоих архивов (например, `python -m zipfile -l WHEEL` и `python -m tarfile -l SDIST`, подставив реальные файлы). Архив исходников включает документацию, исходники веб-интерфейса и тесты; колесо содержит Python-пакет и собранные ресурсы, а не всю рабочую копию. Подключение колеса в Anki описано в [установке](../../docs/installation.md#подключение-anki-desktop).

## Как предложить вклад

Создайте отдельную ветку в своей копии репозитория или форке. Сосредоточьтесь на одной задаче, добавьте проверку наблюдаемого поведения при необходимости, выполните применимые проверки. Откройте PR в [репозиторий проекта](https://github.com/FlandreXXX/anki-toolkit), опишите причину, изменения, реальные проверки и ограничения. Не публикуйте личные APKG, пользовательские словари, временные отчёты, зависимости окружения или сгенерированные ресурсы.

Версия проекта берётся из `src/anki_toolkit/_version.py`; не создавайте второй редактируемый источник версии. Изменения должны сохранять действующие интерфейсы либо явно объяснять несовместимость. Лицензия проекта — [AGPL-3.0-or-later](../../LICENSE); условия внешних словарных данных описаны [отдельно](../../docs/dictionaries.md#источники-и-обновления).
