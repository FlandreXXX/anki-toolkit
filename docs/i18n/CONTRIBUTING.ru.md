# Участие в разработке Anki Toolkit

[English](../../CONTRIBUTING.md) · **Русский** · [简体中文](CONTRIBUTING.zh-CN.md)

[Документация и языковая политика](../../docs/README.md) · [Английские руководства](en/README.md) · [Архитектура](../../docs/architecture.md)

Проект — Python-пакет с общим ядром, CLI и Svelte-интерфейсом внутри Anki Desktop. Для первого вклада не нужно устанавливать Anki или использовать личную колоду: большая часть проверок работает на синтетических данных.

## Подготовка окружения

Нужны Git, Python из [`.python-version`](../../.python-version), [uv](https://docs.astral.sh/uv/), Node.js и pnpm для сборки окна. Минимальный Python пакета — 3.13; точные зависимости и версии инструментов определяют [pyproject.toml](../../pyproject.toml), [uv.lock](../../uv.lock), [`frontend/package.json`](../../frontend/package.json) и [pnpm-lock.yaml](../../frontend/pnpm-lock.yaml). Версию pnpm объявляет только поле `packageManager` в `frontend/package.json`, и CI ставит именно её, поэтому второго редактируемого источника версии нет; версию Node.js объявляет `node-version` в [.github/workflows/ci.yml](../../.github/workflows/ci.yml), а обновления зависимостей сопровождает Renovate ([dependency-updates.md](../dependency-updates.md)).

```console
git clone https://github.com/FlandreXXX/anki-toolkit.git
cd anki-toolkit
uv lock --check --no-build --no-build-isolation-package anki-toolkit
uv sync --locked --no-build --group visual --group build --no-build-isolation-package anki-toolkit
pnpm --dir frontend install --frozen-lockfile
pnpm --dir frontend check
pnpm --dir frontend build
```

`uv sync` создаёт `.venv`, устанавливает проект в режиме разработки, группу зависимостей разработки (Ruff, Pyright, pytest, pytest-benchmark и pytest-xdist) и при `--group visual` Playwright/Pillow. Сборка Vite создаёт ресурсы `src/anki_toolkit/resources/configuration/`. Редактируйте исходники в `frontend/src/`, не сгенерированный бандл.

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
uv run --no-sync ruff format --check
uv run --no-sync ruff check
uv run --no-sync pyright
uv run --no-sync pytest
```

Обычный pytest по умолчанию запускается на восьми процессах xdist; CI передаёт `-n auto`. Для последовательного запуска и бенчмарков используйте `-n 0`.

Для обычного pytest нужны Node и зависимости из `pnpm --dir frontend install --frozen-lockfile`. Команда `node --enable-source-maps tests/bridge.mjs` отдельно проверяет ответы хоста, повторные запросы и смену ревизии словарей. Она выводит команды из дерева TypeScript, которые pytest сверяет с диспетчеризацией Python. В LCOV строки моста и `AnalysisQuery` сопоставляются с исходниками через карты TypeScript и Svelte.

CI выполняет также проверку веб-интерфейса, сборку, проверку установленного колеса на Ubuntu и Windows, а на Linux — функциональные сценарии Chromium. Нативная приёмка macOS arm64 временно отключена из-за нестабильности раннеров GitHub Actions. Фактические команды и актуальная матрица — в [конфигурации CI](https://github.com/FlandreXXX/anki-toolkit/blob/main/.github/workflows/ci.yml). Личная колода, сеть во время тестов и Docker для обычных модульных проверок не нужны.

Для изменений лингвистики, словарей и миграций выбирайте [проверки анализа и E2E](../../docs/pitch-accent-testing.md). Для интерфейса — [Chromium и нативный Anki](../../docs/visual-testing.md). Живой APKG/Anki-стенд, визуальные захваты и бенчмарки — отдельные запуски; успешный pytest не означает, что они выполнены.

## Покрытие тестами

Покрытие снимается по требованию. Выполните один из сценариев ниже **из корня репозитория** после установки зависимостей. Сценарий удаляет прежние отчёты, запускает полный набор тестов с покрытием Python и Node, создаёт LCOV и проверяет оба файла. При сбое итоговые файлы удаляются, а ошибка генератора или проверки передаётся оболочке.

Каталог `.lock` внутри `coverage-reports` защищает общие файлы измерений в одной рабочей копии. Второй сценарий завершится до удаления отчётов. Для одновременных прогонов используйте разные рабочие копии. Если после принудительной остановки каталог блокировки остался, удалите его только после завершения всех процессов покрытия в этой копии.

Cobertura записывается в `coverage-reports/python-coverage.xml`. Путь, измерение ветвей и относительные имена файлов заданы в [pyproject.toml](../../pyproject.toml). Сценарий `tests/test_contour_geometry.py` запускает `frontend/src/lib/pitch/contour.ts` в Node. Для него `NODE_V8_COVERAGE` указывает на свежий временный каталог. c8 читает данные из этого каталога после снятия переменной, чтобы сам генератор туда ничего не записал. Флаг `--all` включает непокрытые файлы, а запуск из корня сохраняет пути проекта в `coverage-reports/frontend/lcov.info`.

### POSIX-оболочка

```sh
(
  set -eu
  reports=coverage-reports
  mkdir -p "$reports"
  lock="$reports/.lock"
  mkdir "$lock" || {
    printf 'Не удалось получить блокировку %s\n' "$lock" >&2
    exit 1
  }
  v8=
  complete=0
  clear_reports() {
    rm -f -- coverage-reports/python-coverage.xml coverage-reports/frontend/lcov.info
  }
  cleanup() {
    status=$?
    if [ "$complete" -eq 0 ]; then clear_reports || :; fi
    if [ -n "$v8" ]; then rm -rf -- "$v8" || :; fi
    rmdir "$lock" || :
    exit "$status"
  }
  trap cleanup 0
  clear_reports
  v8=$(mktemp -d)
  unset NODE_V8_COVERAGE
  NODE_V8_COVERAGE="$v8" uv run --no-sync pytest \
    --cov=anki_toolkit --cov-branch --cov-report=xml
  frontend/node_modules/.bin/c8 report --all --src=frontend/src --reporter=lcovonly \
    --temp-directory="$v8" --report-dir=coverage-reports/frontend
  uv run --no-sync python -X utf8 -m tests.sonar.producer
  complete=1
)
```

### PowerShell 7

```powershell
& {
    $ErrorActionPreference = 'Stop'
    $reports = 'coverage-reports/python-coverage.xml', 'coverage-reports/frontend/lcov.info'
    function Clear-Reports {
        foreach ($report in $reports) {
            if (Test-Path -LiteralPath $report) { Remove-Item -LiteralPath $report }
        }
    }

    $previousV8 = $env:NODE_V8_COVERAGE
    $v8 = $null
    $complete = $false
    New-Item -ItemType Directory -Force -Path 'coverage-reports' | Out-Null
    $lock = New-Item -ItemType Directory -Path (Join-Path 'coverage-reports' '.lock')
    try {
        Clear-Reports
        $v8 = [IO.Directory]::CreateTempSubdirectory('anki-toolkit-v8-')
        $env:NODE_V8_COVERAGE = $v8.FullName
        uv run --no-sync pytest --cov=anki_toolkit --cov-branch --cov-report=xml
        if ($LASTEXITCODE -ne 0) { throw 'Ошибка pytest' }

        Remove-Item Env:NODE_V8_COVERAGE
        & .\frontend\node_modules\.bin\c8.cmd report --all --src=frontend/src --reporter=lcovonly `
            "--temp-directory=$($v8.FullName)" --report-dir=coverage-reports/frontend
        if ($LASTEXITCODE -ne 0) { throw 'Ошибка c8' }

        uv run --no-sync python -X utf8 -m tests.sonar.producer
        if ($LASTEXITCODE -ne 0) { throw 'Отчёты о покрытии непригодны' }
        $complete = $true
    } finally {
        $env:NODE_V8_COVERAGE = $previousV8
        if (-not $complete) {
            try { Clear-Reports } catch { Write-Warning $_ }
        }
        if ($null -ne $v8 -and $v8.Parent.FullName -eq [IO.Path]::GetTempPath().TrimEnd('\', '/')) {
            Remove-Item -LiteralPath $v8.FullName -Recurse -ErrorAction Continue
        }
        Remove-Item -LiteralPath $lock.FullName -ErrorAction Continue
    }
}
```

В каждом отчёте должны быть исполненные строки и измерения ветвей. Процент покрытия на этом шаге не проверяется. До отправки артефакта набор строк Cobertura сверяется с анализом исходников Coverage.py, включая исключения. Для LCOV проверяются все строки по правилам закреплённого c8. Пустой исходник в LCOV получает синтетическое измерение строки и ветви с нулём попаданий.

### Что входит в покрытие и чего в нём нет

- Python: только `src/anki_toolkit`. Файлы без покрытия остаются в отчёте с нулём — это видимое состояние, а не пропуск.
- TypeScript: `.ts`, включая `.svelte.ts`, в `frontend/src`. Файлы, которые текущие сценарии не исполняют, остаются в LCOV с нулём попаданий. Сборочный `frontend/vite.config.ts` входит в анализ Sonar, а c8 измеряет только `frontend/src`.
- `.svelte` вне измерений c8 и анализа JavaScript/TypeScript. c8 измеряет файлы с расширениями `.js`, `.cjs`, `.mjs`, `.ts`, `.tsx` и `.jsx` с учётом исключений.
- 80 % — условие Quality Gate **на новом коде** по формуле Sonar, а не порог pytest или c8. Общий порог покрытия проекта не задан намеренно.

## Анализ SonarQube Cloud

Анализ выполняется в CI. Организация, ключ проекта, области анализа, исключения и пути отчётов заданы в `sonar-project.properties`. Соответствие `sonar.python.version` диапазону `requires-python` и версии разработки `.python-version` проверяет `tests/sonar/test_sonar_config.py`.

К исходникам относятся `src/anki_toolkit`, `frontend/src`, `frontend/index.html`, `frontend/vite.config.ts` и `.github/workflows`. В `sonar.tests` входит `tests`, включая Dockerfile и сценарии оболочки стендов. Сканер распознаёт языки Docker и Shell, но в текущем прогоне их специализированные анализаторы не обработали файлы стендов из тестовой области. Из анализа исключены `src/anki_toolkit/resources` и локальные фикстуры E2E.

`renovate.json` и `frontend/pnpm-workspace.yaml` проверяются средствами Renovate и pnpm. Эти файлы вне области исходников Sonar, а универсальные анализаторы JSON и YAML в текущем прогоне отключены. Анализатор TypeScript находит `frontend/tsconfig.json` как конфигурацию проекта за пределами индексируемых исходников. Обнаружение файла не подтверждает разрешение внешних типов.

Аутентификация — OIDC без постоянного секрета. Задание `sonar` получает разрешение `id-token: write` (оно действует на всё задание, поэтому в нём нет ни тестов, ни установки зависимостей), запрашивает временный токен непосредственно перед сканированием и передаёт его единственному шагу. Постоянных `SONAR_TOKEN` в секретах репозитория нет и быть не должно. Отчёты о покрытии переносятся из того же запуска как артефакт, поэтому данные другой ревизии недоступны.

Граница доверия OIDC проходит по привязанному GitHub-репозиторию. Исходники и валидатор из PR этого репозитория считаются доверенными, а авторы, способные публиковать изменённые рабочие процессы в его ветках, входят в эту границу. SonarQube Cloud ограничивает выданный токен анализом одного проекта и 30 минутами. Адрес `https://sonarcloud.io` закреплён в аргументах сканера. Свойство `sonar.host.url` в файле проекта отклоняется проверкой CI. [Модель доверия SonarQube Cloud](https://www.sonarsource.com/blog/inside-secretless-analysis/).

Анализ включается явно: задание запускается только при переменной репозитория `SONAR_ANALYSIS_ENABLED=true`. Automatic Analysis на проекте отключён; без этого одновременный запуск сканера валил бы сборку. При выключенном переключателе задания нет, а check-run Sonar отсутствует: это состояние «анализ не выполнен», а не пройденный гейт. Отсутствующий или пропущенный анализ не является успешным Quality Gate.

Сканирование допускает push в `main` и PR из текущего репозитория, включая ветви Renovate. Для Dependabot GitHub применяет ограничения запусков из форков даже при совпадении репозитория-источника. Если OIDC недоступен, перенесите проверенную ревизию в доверенную ветку и откройте PR из неё. [Ограничения Dependabot в GitHub Actions](https://docs.github.com/en/code-security/reference/supply-chain-security/troubleshoot-dependabot/dependabot-on-actions).

Эксплуатация и откат:

1. Убедиться, что проверки и покрытие проходят в обычном прогоне.
2. Убедиться, что Automatic Analysis для проекта отключён, и только затем задать `SONAR_ANALYSIS_ENABLED=true`.
3. Для аварийного отключения снять переменную или вернуть её в `false`: сканирование перестаёт запускаться, существующие проверки GitHub продолжают работать.
4. Учесть установленный обязательный контекст: `SonarCloud Code Analysis` добавлен в ruleset `Protect main`. Пока он там, отсутствие его результата блокирует merge, поэтому отключение переключателя — аварийная мера, а не способ обойти гейт. Вернуть слияние можно только решением владельца по составу обязательных проверок.

Типовые причины пустого покрытия: отчёт создан не в тот путь, покрытие снималось без `--cov=anki_toolkit` и включило тесты, `relative_files` выключен и в XML попали абсолютные пути, для LCOV не использован `--all`, либо шаг покрытия упал и оставил пустой файл. Все эти случаи ловит `tests/sonar/reports.py`.

Результат анализа публикует приложение SonarQube Cloud отдельной проверкой на коммите; именно она, а не успешность шага сканирования, отражает Quality Gate. В ruleset `Protect main` этот контекст уже обязателен вместе с `Проверки (ubuntu-latest)` и `Проверки (windows-latest)`.


## Сборка дистрибутивов

После сборки веб-интерфейса из раздела подготовки:

```console
uv sync --locked --no-build --group visual --group build --no-build-isolation-package anki-toolkit
uv build --offline --no-build-isolation --python .venv
uv run --no-sync python -I .github/scripts/package_addon.py dist
```

В `dist/` появятся колесо, архив исходников, дополнение и SHA256SUMS. Стабильный хост задаёт закрепление aqt в `tests/e2e/desktop/pyproject.toml`, минимум — отдельный проект `minimum/`. При обновлении стенда меняйте его закрепление вместе с uv.lock и повторяйте [приёмку на всех активных платформах](../release.md).

Для повторения CI используйте версию uv из [декларации](../../.github/requirements.txt) и чистое окружение. В CI кэш uv из других запусков не восстанавливается. Локально задайте пустой `UV_CACHE_DIR`, если происхождение кэша неизвестно. Один `--no-build` допускает ранее собранные колёса. В группу `build` входят Hatchling и editables. Их зависимости и хеши зафиксированы в `uv.lock`. Только сам проект устанавливается редактируемым из исходников с этим backend. Сборка sdist и колеса из него использует ту же среду без обращения uv к сети. Совпадение двух комплектов проверяется в пределах одного запуска Linux.

Проверяйте установленный пакет из каталога вне исходников. Например, в PowerShell задайте `$wheel` абсолютным путём к фактическому колесу:

```powershell
$verify = Join-Path ([IO.Path]::GetTempPath()) "anki-verify-$([guid]::NewGuid())"
$requirements = "$verify-requirements.txt"
uv venv --no-project --python 3.13 $verify
uv export --locked --offline --no-build --no-build-isolation-package anki-toolkit --no-dev --no-emit-project --format requirements-txt --output-file $requirements
uv pip sync --no-build --python $verify --require-hashes $requirements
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
