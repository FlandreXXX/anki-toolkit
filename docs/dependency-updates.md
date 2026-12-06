# Сопровождение зависимостей через Renovate

Renovate подключён как облачное приложение Mend к репозиторию `FlandreXXX/anki-toolkit`.
Собственного self-hosted сервера, второго бота и отдельного workflow для запуска Renovate
нет: конфигурацию читает приложение Mend, а PR создаёт `renovate[bot]`.

Единственный владелец политики обновлений — корневой [`renovate.json`](../renovate.json).
Не создавайте второй файл в `.github/`: два конфига дают конкурирующие процессы.

## Что отслеживается

| Источник | Менеджер | Datasource | Что обновляется |
| --- | --- | --- | --- |
| `pyproject.toml` | `pep621` | `pypi`, `python-version` | `jsonschema`, `hatchling`, группы `dev` и `visual`, `requires-python` |
| `frontend/package.json` | `npm` | `npm` | `dependencies`, `devDependencies`, поле `packageManager` (pnpm) |
| `frontend/pnpm-lock.yaml` | `npm` | — | Lock-файл pnpm; обновляется вместе с manifest |
| `uv.lock` | `pep621` | — | Lock-файл uv; обновляется вместе с manifesto |
| `.python-version` | `pyenv` | `docker` | Линия Python 3.13 |
| `.github/workflows/ci.yml` | `github-actions` | `github-tags`, `github-releases` | Полные SHA действий и версии в `with:` (`node-version`) |
| `tests/e2e/Dockerfile` | `dockerfile` | `docker` | `ARG PYTHON_IMAGE` — тег и digest базового образа |

Менеджеры не ограничены вручную: будущие поддерживаемые manifests, Dockerfile и
Compose-файлы обнаруживаются штатно. Исключены только каталоги, не относящиеся к проекту:
`node_modules`, `bower_components`, `vendor`, `__fixtures__`. Стандартный пресет
`config:recommended` исключает и `tests/**`, поэтому `ignorePaths` переопределены явно —
иначе `tests/e2e/Dockerfile` не обнаруживается.

### Границы мониторинга

- **Debian apt-пакеты в `tests/e2e/Dockerfile`** — не цели обычных обновлений версий.
  Они не закреплены по версиям, и обновление digest базового образа не гарантирует
  воспроизводимость и не устраняет уязвимости в каждом отдельном пакете. Массовое
  закрепление версий apt и собственный updater в проект не входят.
- **Словари (Kanjium, JMdict) и архив Anki Desktop** — поставляются пользователем
  или вручную, стабильного upstream-релиза в этом репозитории у них нет. Это отдельная
  граница: Renovate их не отслеживает, и загрузка произвольных данных не автоматизируется.
- **Транзитивные зависимости** — Renovate сам их не обновляет. Их обновляют
  lock maintenance и ваш пакетный менеджер (`uv`, `pnpm`).

## Политика обновлений

| Категория | Поведение |
| --- | --- |
| Python runtime (`jsonschema`) | Отдельный PR на зависимость |
| Python dev-инструменты (`dev`) | Совместимые minor/patch одной группой `Python dev tools`; major — отдельно |
| Python build/visual (`hatchling`, `visual`) | Отдельные PR |
| Svelte (`svelte`, `@sveltejs/vite-plugin-svelte`, `svelte-check`) | Группа `Svelte ecosystem` для minor/patch |
| Tailwind (`tailwindcss`, `@tailwindcss/vite`, `tailwind-variants`, `tw-animate-css`) | Группа `Tailwind ecosystem` для minor/patch |
| Остальной frontend | Отдельные PR |
| GitHub Actions | Группа `GitHub Actions` для minor/patch, major — отдельно; полные SHA сохраняются |
| Docker | Отдельный PR; pin и digest не смешиваются с миграцией runtime |
| Major пакетов и Actions | Не отключены; отдельные PR и одобрение через Dashboard |
| Runtime-линии (Python, Node.js, major pnpm) | Одобрение через Dashboard, затем согласование всех связанных деклараций |
| Lock file maintenance | Еженедельно, понедельник до 04:00; ветки `lock-file-maintenance-uv` и `lock-file-maintenance-pnpm` раздельные |
| Security updates | Приоритетно: без ожидания обычного расписания и без одобрения Dashboard |

Обычные обновления доступны ежедневно, без узкого временного окна. Одновременно
открыто не больше 5 обычных PR, не больше 2 новых в час. Автомердж выключен для всех
категорий, включая security, pin/digest и lock maintenance. Prerelease по умолчанию
не предлагаются, но обнаружение major-обновлений не блокируется.

Метки `dependencies` и `security` созданы в репозитории заранее. Renovate не создаёт
метки сам: отсутствующую метку он молча пропускает, поэтому при переименовании метки
поправьте и `renovate.json`, и саму метку.

## Возраст релизов и supply-chain защита

Renovate применяет `minimumReleaseAge` 7 дней для npm/PyPI и 3 дня для GitHub Actions,
Docker и runtimes. Используется `minimumReleaseAgeBehaviour: timestamp-optional`: если
registry не отдаёт метку времени (например, GHCR, Quay, ECR), обновление выходит без
проверки возраста, а не остаётся навсегда в ожидании. Исключения не выдаются за
полноценный age gate — это осознанный размен, а не гарантия.

Первичный pin уже используемой версии ожиданием не блокируется: для `pin`/`pinDigest`
`minimumReleaseAge` отключён.

Renovate отвечает только за предлагаемые обновления. Транзитивные зависимости при lock
maintenance он не проверяет, поэтому та же политика задана у самих пакетных менеджеров:

- `frontend/pnpm-workspace.yaml` — `minimumReleaseAge: 10080` (7 дней) со
  `minimumReleaseAgeExcludePrune: true`;
- `pyproject.toml` — `[tool.uv] exclude-newer = "7 days"`.

### Почему в исключениях стоят точные версии

pnpm применяет `minimumReleaseAge` ко всем записям lock-файла, включая транзитивные.
Версии, зафиксированные до включения политики, моложе 7 дней на момент включения, поэтому
`pnpm install --frozen-lockfile` падает с `ERR_PNPM_MINIMUM_RELEASE_AGE_VIOLATION`.
`minimumReleaseAgeExclude` в `frontend/pnpm-workspace.yaml` перечисляет **точные версии**
(не имена пакетов и не общие allowlist). `minimumReleaseAgeExcludePrune: true` удаляет
запись, как только lock-файл перестаёт её разрешать, поэтому список не растёт.

`uv` ведёт себя иначе: `exclude-newer` — дата отсечения, а не проверка при install.
`playwright` имеет точный pin `==1.65.3`, опубликованный позже общей отсечки; для него
задан более короткий интервал `exclude-newer-package = { playwright = "3 days" }`.
Без этого `uv lock --check` в CI не разрешает зависимости.

### Срочный security fix заблокирован политикой

Если security-обновление не проходит из-за возраста релиза у пакетного менеджера:

1. Renovate для pnpm может сам добавить версию в `minimumReleaseAgeExclude`, если
   включить `toolSettings.pnpmMinimumReleaseAgeExcludeSecurityUpdates` — по умолчанию
   это выключено;
2. иначе добавьте **точную версию** в `minimumReleaseAgeExclude`
   (`frontend/pnpm-workspace.yaml`) или `exclude-newer-package` (`pyproject.toml`),
   отдельным PR с указанием причины;
3. запись удаляйте после того, как версия перестала быть нужной.

Не отключайте `minimumReleaseAge` глобально и не расширяйте список до имён пакетов:
это снимает защиту для всех будущих версий пакета.

## Docker-образ стенда

`tests/e2e/Dockerfile` объявляет `ARG PYTHON_IMAGE` с тегом и digest:

```text
ARG PYTHON_IMAGE=python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
FROM ${PYTHON_IMAGE}
```

- Переопределяемость сохранена: `docker build --build-arg PYTHON_IMAGE=python:3.13-slim-trixie tests/e2e` работает.
- Renovate обнаруживает зависимость именно в Dockerfile (`depType: final`) и умеет
  предложить обновление digest при неизменном теге, а также обновление версии тега.
- Политика возраста для Docker — 3 дня; digest пиннинг включён `docker:pinDigests`.

Пока проект работает на Python 3.13, автоматический переход образа на другую minor-линию
или смену `slim-trixie` не выполняется: правило `matchPackageNames: ["python"]` требует
одобрения через Dashboard. Digest и обновления внутри линии 3.13 — обычные обновления.

### Проверка PR с Docker

Сборка образа и smoke-сценарий стенда:

```sh
docker build --progress=plain -t anki-e2e tests/e2e
docker run --rm anki-e2e python -c "import sys; print(sys.version)"
```

Для digest/tag PR достаточно сборки образа. Полный нативный прогон Anki требует архива
Anki Desktop, APKG и словарей — они передаются отдельно (см.
[pitch-accent-testing.md](pitch-accent-testing.md)). Отсутствие архива не заменяется
мнимым нативным E2E.

## CI на PR Renovate

Renovate создаёт PR в `main` как обычный участник, поэтому `.github/workflows/ci.yml`
запускается на них штатно и проверяет изменённые lock-файлы:

- `uv lock --check` — согласованность `uv.lock` и `pyproject.toml`;
- `pnpm --dir frontend install --frozen-lockfile`;
- `pnpm --dir frontend check && pnpm --dir frontend build`;
- `ruff`, `pyright`, `pytest`, сборка колеса и проверки установленного колеса.

Версия pnpm объявлена **только** в `frontend/package.json` (`packageManager`). Шаг CI
`pnpm/action-setup` читает её оттуда через `package_json_file` и не задаёт собственную
версию, поэтому второго редактируемого источника нет. Действие закреплено полным SHA.

### Что требует нативной проверки перед слиянием

Chromium CI не равен нативному Anki E2E. Перед слиянием dependency PR, затрагивающего
визуальный стек (`svelte`, `@sveltejs/vite-plugin-svelte`, `svelte-check`, `tailwind*`,
`vite`, `playwright`, `pillow`), выполните нативную проверку в окне Anki по
[pitch-accent-testing.md](pitch-accent-testing.md). Для PR, меняющих только
инструменты вне визуального слоя, достаточно обычного CI.

## Защита `main`

Активный ruleset `Protect main` требует PR и squash merge, запрещает force-push и
удаление ветки; bypass actors нет. GitHub Auto-merge выключен, и включать его не нужно:
`automerge: false` действует для всех категорий.

Обязательные status checks для ruleset — три фактические проверки CI:

| Контекст | Источник |
| --- | --- |
| `Проверки (ubuntu-latest)` | GitHub Actions, workflow `CI` |
| `Проверки (windows-latest)` | GitHub Actions, workflow `CI` |
| `Проверки (macos-latest)` | GitHub Actions, workflow `CI` |

Добавлять в required checks контексты, которых ещё нет на целевой ветке, нельзя:
PR навсегда останется заблокированным. Пустой список required checks не является
настроенной защитой.

## Где смотреть состояние

- **Dependency Dashboard** — issue `Dependency Dashboard` в репозитории: ожидающие
  одобрения обновления, pending status checks, ошибки конфигурации, lock maintenance.
- **Логи запусков Mend** — <https://developer.mend.io/github/FlandreXXX/anki-toolkit>:
  результаты каждого запуска, включая ошибки конфигурации и artifact errors.
- **Список PR бота** — `is:pr author:app/renovate` в поиске GitHub.

## Активация и остановка

**Активация.** Конфигурация начинает действовать, когда `renovate.json` попадает в
default branch. Onboarding PR бота — внешний PR, а не результат этой задачи; изменять
и закрывать его не нужно. После слияния итогового PR проверьте в Mend: конфигурация
распознана, ошибок конфигурации и artifact errors нет, `tests/e2e/Dockerfile` покрыт,
и есть хотя бы один настоящий update PR с прошедшим CI.

**Остановка без затрагивания зависимостей продукта.** Добавьте в `renovate.json`
верхнеуровневое `"enabled": false` отдельным PR. Renovate перестанет создавать ветки и
PR, но существующие зависимости продукта, lock-файлы и CI не изменятся. Точечная
остановка категории — правило `packageRules` с `"enabled": false` и нужным селектором.

Не удаляйте `renovate.json` ради остановки: без него приложение Mend вернётся к
дефолтному onboarding и снова предложит создать файл.

## Проверка конфигурации локально

```sh
npx --yes renovate@45.16.2-config-validator --strict --no-global renovate.json
npx --yes renovate@45.16.2 --platform=local --dry-run=lookup --repository-cache="$TMP/renovate-cache"
```

Валидатор запускайте на зафиксированной версии Renovate (сейчас 45.16.2), иначе
результат зависит от дня запуска. `--strict` превращает предупреждения и необходимую
миграцию в ошибку. Для проверки обнаружения зависимостей используйте `--dry-run=extract`
и смотрите `INFO: Extracted dependencies` в логе.

Rate limiting GitHub может прервать lookup в `--platform=local`: extract работает
без токена, lookup GitHub-зависимостей требует токен.
