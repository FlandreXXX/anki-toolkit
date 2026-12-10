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

## Покрытие тестами

Покрытие снимается только по требованию, чтобы обычные проверки не платили за инструментацию, а бенчмарки не искажались. Оба отчёта создаются из чистого состояния и пишутся в `coverage-reports/`, который исключён из Git.

Python измеряется по производственному пакету, поэтому сами тесты в отчёт не попадают; строки и ветви нужны оба:

```console
uv run --group visual pytest --cov=anki_toolkit --cov-branch --cov-report=xml
```

Результат — `coverage-reports/python-coverage.xml` в формате Cobertura. Путь и параметры `branch` с `relative_files` объявлены в `[tool.coverage.run]` и `[tool.coverage.xml]` файла [pyproject.toml](../../pyproject.toml); относительные пути обязательны, иначе отчёт не сопоставится с файлами проекта на другой машине.

TypeScript измеряется существующим сценарием геометрии: `tests/test_contour_geometry.py` исполняет настоящий `frontend/src/lib/pitch/contour.ts` в Node, поэтому отдельного набора тестов ради покрытия не нужно. Переменная `NODE_V8_COVERAGE` заставляет Node записывать покрытие каждого запуска, а `c8` превращает их в LCOV. Обе команды выполняются раздельно: `c8` тоже написан на Node и при включённой переменной записал бы в тот же каталог собственное покрытие.

```console
NODE_V8_COVERAGE="$PWD/v8-coverage" uv run --group visual pytest tests/test_contour_geometry.py
node frontend/node_modules/c8/bin/c8.js report --all --src=frontend/src --reporter=lcovonly --report-dir=coverage-reports/frontend --temp-directory="$PWD/v8-coverage"
```

Результат — `coverage-reports/frontend/lcov.info`. Флаг `--all` обязателен: без него в отчёт попадают только исполненные файлы, и покрытие выглядит лучше реального. Каталог `NODE_V8_COVERAGE` держите вне репозитория.

Перед любым использованием отчётов проверьте их пригодность:

```console
uv run --no-project python -X utf8 tests/sonar/reports.py
```

Проверка завершается отказом, если отчёт отсутствует, пуст, не разбирается, содержит абсолютные пути, ссылается на несуществующие файлы, не содержит измеренных строк или ветвей.

### Что входит в покрытие и чего в нём нет

- Python: только `src/anki_toolkit`. Файлы без покрытия остаются в отчёте с нулём — это видимое состояние, а не пропуск.
- TypeScript: только `.ts`/`.svelte.ts` файлы в `frontend/src`. Большинство из них не исполняется ни одним текущим сценарием и потому показывается как 0 %; это реальный baseline, а не ошибка измерения.
- `.svelte`: **не измеряется и не анализируется**. Анализатор JavaScript/TypeScript в SonarQube Cloud не разбирает `.svelte`, а `c8` работает только с `.js`/`.cjs`/`.mjs`/`.ts`/`.tsx`/`.jsx`. Покрытие компонентов можно измерить отдельно (рендеринг через `svelte/server`), но Cloud его не примет, поэтому в отчёт Sonar оно не добавляется и не подменяется фиктивными данными.
- 80 % — условие Quality Gate **на новом коде** по формуле Sonar, а не порог pytest или c8. Общий порог покрытия проекта не задан намеренно.

## Анализ SonarQube Cloud

Анализ выполняется в CI, а не автоматически. Канонические параметры — в `sonar-project.properties` в корне; там же организация, ключ проекта, области анализа, исключения и пути отчётов. Версия Python в `sonar.python.version` выводится из `requires-python` и `.python-version`; соответствие проверяет `tests/sonar/test_sonar_config.py`, поэтому при обновлении интерпретатора настройка не устаревает незаметно.

Области анализа не пересекаются: `src/anki_toolkit`, `frontend/src`, `frontend/index.html`, `frontend/vite.config.ts` и `.github/workflows` — исходники, `tests` — тесты вместе с инфраструктурой стендов. Исключается только генерируемое и локальное: вывод сборки Vite и локальные фикстуры E2E. Написанный вручную код, включая UI-компоненты, остаётся в анализе.

Аутентификация — OIDC без постоянного секрета. Задание `sonar` получает `id-token: write` только на время сканирования, запрашивает временный токен непосредственно перед ним и передаёт его единственному шагу. Постоянных `SONAR_TOKEN` в секретах репозитория нет и быть не должно. Отчёты о покрытии переносятся из того же запуска как артефакт, поэтому данные другой ревизии недоступны.

Анализ включается явно: задание запускается только при переменной репозитория `SONAR_ANALYSIS_ENABLED=true`. Пока на проекте включён Automatic Analysis, сканер запускать нельзя — он валит сборку, поэтому сначала автоматический анализ отключается для проекта, и только затем ставится переменная. При выключенном переключателе задания нет, а check-run Sonar отсутствует: это состояние «анализ не выполнен», а не пройденный гейт.

PR из форка не получает `id-token: write`, поэтому проанализировать его в этом репозитории невозможно. Признак доверия — репозиторий-источник, а не имя автора: ветви Renovate и Dependabot приходят из этого же репозитория и анализируются. Для форка безопасный путь — перенести проверенную ревизию в доверенную ветку и открыть PR из неё.

Переключение и откат:

1. Убедиться, что проверки и покрытие проходят в обычном прогоне.
2. Отключить Automatic Analysis для проекта и **только затем** задать `SONAR_ANALYSIS_ENABLED=true`.
3. Для отката снять переменную или вернуть её в `false`: сканирование перестаёт запускаться, существующие проверки GitHub продолжают работать. Automatic Analysis возвращается после этого, а не одновременно.

Типовые причины пустого покрытия: отчёт создан не в тот путь, покрытие снималось без `--cov=anki_toolkit` и включило тесты, `relative_files` выключен и в XML попали абсолютные пути, для LCOV не использован `--all`, либо шаг покрытия упал и оставил пустой файл. Все эти случаи ловит `tests/sonar/reports.py`.

Результат анализа публикует приложение SonarQube Cloud отдельной проверкой на коммите; именно она, а не успешность шага сканирования, отражает Quality Gate. Обязательной она станет только после подтверждения положительного и отрицательного сценариев и отдельного решения владельца.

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
