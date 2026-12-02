# anki-toolkit

Расширяемый аддон для Anki Desktop и самостоятельный CLI с одним общим ядром.
Назначение — добавлять к карточкам предметную информацию, которую Anki сам по себе не
показывает; первый запланированный модуль — японский тональный акцент (pitch accent).

Пакет предоставляет типизированную конфигурацию и локальные японские словари тонального
акцента. Словари можно устанавливать, обновлять и использовать для поиска через CLI
без Anki.

## Что готово и что нет

Реализовано:

- пакет `anki_toolkit` с единственным источником версии;
- ядро конфигурации: значения по умолчанию, рекурсивное слияние, валидация с именем
  параметра, иерархия ошибок с машинным `kind`, чтение и атомарная запись JSON-файла;
- контракт путей пакета и его ресурсов;
- CLI `anki-toolkit` с командами `config show` и `config validate`;
- словарный сервис и CLI `dictionary` с импортом Yomitan v3, каталогом Kanjium,
  локальным поиском по SQLite, управлением приоритетами, обновлением и восстановлением;
- модульные тесты и проверки стиля/типов/тестов в CI.

Ещё **не** реализовано (перечислено, чтобы не создавать ложных ожиданий):

- выбор акцента и сегментация мор;
- HTML/SVG-рендер тонального акцента;
- регистрация фильтра Anki и Qt-окно настроек;
- упаковка `.ankiaddon` и публикация релиза;
- поддержка Anki Mobile.

**Адаптер Anki ещё не написан.** Отдельного слоя, который связывает ядро с Anki, в
репозитории нет: каталоги `modules/pitch_accent/`, `renderer/`,
`adapters/anki/`, `resources/` намеренно не созданы. Ядро не импортирует `aqt` и Qt, и этот
запрет распространяется на весь код пакета, кроме будущего адаптера Anki. Подробнее о
границах — [docs/architecture.md](docs/architecture.md).

## Требования

- Python 3.13 или новее (`requires-python = ">=3.13"`); разработка и CI идут на Python 3.13;
- [uv](https://docs.astral.sh/uv/) 0.13 или новее.

Anki, `aqt` и Qt для работы ядра и CLI не нужны. Сеть используется при скачивании
и явной проверке обновлений.

Конкретные версии инструментов и сборки Anki, а также основания выбора Python 3.13
зафиксированы в одном месте — [docs/architecture.md](docs/architecture.md), раздел «Среда и
версии». Совместимость ядра с встроенным интерпретатором установленной сборки Anki на
практике не проверялась: аддон в Anki не устанавливался, запуск внутри Anki не выполнялся.
Утверждение ограничено общим минором Python 3.13 и не является проверенной гарантией
совместимости с конкретной сборкой Anki.

## Воспроизводимая установка из чистой копии

Порядок рассчитан на только что склонированный репозиторий без готового окружения:

```console
git clone git@github.com:FlandreXXX/anki-toolkit.git
cd anki-toolkit
uv sync
```

`uv sync` создаёт `.venv` и ставит пакет в режиме разработки вместе с dev-группой
(`ruff`, `pyright`, `pytest`). Версия Python берётся из `.python-version`, точные версии
зависимостей — из `uv.lock`.

Отдельно от репозитория пакет проверяется так: `uv build` собирает в `dist/` колесо и
архив исходников, колесо устанавливается в чистое окружение (`uv venv` + `uv pip install
--python <окружение> <файл колеса>`), после чего `anki-toolkit --version` и
`config show --json` запускаются из чужого каталога. Ту же последовательность выполняет CI.
Такая проверка Python-пакета **не** является проверкой установки аддона в Anki: аддон
устанавливается в Anki иначе и проверяется отдельной задачей.

## Запуск CLI

Все примеры ниже выполняются из корня репозитория; `uv run` подставляет окружение проекта.

```console
uv run anki-toolkit --help
uv run anki-toolkit --version
uv run python -m anki_toolkit --version
```

`--version` печатает версию из единственного источника в пакете; конкретный номер
показывает сама команда. Пакет можно запускать и как модуль: `python -m anki_toolkit`.

### Полный цикл работы со словарём

Пример для PowerShell использует отдельный пустой каталог с абсолютным путём.
Поиск и проверка установленного словаря продолжают работать после отключения сети.
На `check-updates` и `update` понадобится HTTPS. Вторая команда применяет новую
публикацию, если она доступна, и подтверждает неизменность текущей в остальных
успешных случаях.

```powershell
$dictDir = Join-Path (Get-Location).Path '.словарный пример'
uv run anki-toolkit dictionary catalog
uv run anki-toolkit dictionary install kanjium --data-dir $dictDir --json
uv run anki-toolkit dictionary list --data-dir $dictDir
uv run anki-toolkit dictionary verify --id kanjium --data-dir $dictDir
uv run anki-toolkit dictionary lookup --term 眉毛 --reading まゆげ --data-dir $dictDir --json
uv run anki-toolkit dictionary check-updates kanjium --data-dir $dictDir
uv run anki-toolkit dictionary update kanjium --data-dir $dictDir
uv run anki-toolkit dictionary lookup --term 文句 --reading もんく --data-dir $dictDir --json
uv run anki-toolkit dictionary rebuild kanjium --data-dir $dictDir
uv run anki-toolkit dictionary priority kanjium --data-dir $dictDir
uv run anki-toolkit dictionary remove kanjium --data-dir $dictDir
```

Для собственного ZIP используйте `dictionary verify --archive ARCHIVE` и
`dictionary import ARCHIVE --id ID --data-dir PATH`. Используйте выданный или
явно заданный ID для ручной замены. Команды, машинные статусы, формат, лицензии
и восстановление описаны в [документации словарей](docs/dictionaries.md).

Показать эффективную конфигурацию (встроенные значения по умолчанию, если файл не задан):

```console
uv run anki-toolkit config show
uv run anki-toolkit config show -c ./config.json
uv run anki-toolkit config show -c ./config.json --json
uv run anki-toolkit config show --data-dir "D:\словари и данные"
```

Проверить конфигурацию. Человеческий режим печатает только результат проверки и не выводит
конфигурацию целиком; в режиме `--json` возвращается документ `{"valid": true, "config": {…}}`
с полной эффективной конфигурацией:

```console
uv run anki-toolkit config validate
uv run anki-toolkit config validate -c ./config.json
uv run anki-toolkit config validate -c ./config.json --json
```

Флаги команд:

- `-c/--config PATH` — явный файл конфигурации. Без флага используется только
  встроенная модель: CLI не ищет файл в текущем каталоге, в `%APPDATA%` или где-либо ещё;
- `--data-dir PATH` — явное переопределение `dictionaries.data_dir` (абсолютный путь;
  относительный отклоняется с ошибкой);
- `--json` — ровно один JSON-документ в stdout и ничего больше.

`config show` печатает по строке «имя параметра = значение» со значениями в форме JSON
(строки в кавычках, `null` для незаданного пути):

```console
$ uv run anki-toolkit config show
schema_version = 1
pitch_accent.enabled = true
dictionaries.data_dir = null
dictionaries.check_for_updates = true
display.high_tone_color = "#f06292"
...
```

`config validate` печатает `конфигурация корректна`. Точный формат обоих режимов —
[docs/configuration.md](docs/configuration.md).

## Конфигурация

Единая типизированная модель — один JSON-объект с секциями `pitch_accent`,
`dictionaries`, `display`, `appearance` и версией схемы `schema_version = 1`:

```json
{
  "schema_version": 1,
  "pitch_accent": {"enabled": true},
  "dictionaries": {"data_dir": null, "check_for_updates": true},
  "display": {
    "high_tone_color": "#f06292",
    "low_tone_color": "#42a5f5",
    "outline_width": 1.0,
    "corner_radius": 4.0,
    "padding": 2.0,
    "font_scale": 1.0
  },
  "appearance": {"theme": "inherit"}
}
```

Порядок применения: встроенные значения по умолчанию → переопределения из файла
(или словаря `getConfig()` в будущем адаптере) → явные переопределения CLI. Отсутствующий
ключ означает значение по умолчанию, но явно заданное некорректное значение никогда не
подменяется молча. Неизвестный ключ — ошибка валидации.

Полная схема, диапазоны значений и правила — [docs/configuration.md](docs/configuration.md).

## Диагностика и коды выхода

Ожидаемые ошибки конфигурации сообщаются одной строкой в stderr, без traceback; в режиме
`--json` — объектом `{"error": {"kind": …, "parameter": …, "message": …}}` в stdout.
Типы ошибок различают отсутствующий файл, недоступный файл, повреждённый JSON,
неподдерживаемую версию схемы, неизвестный ключ и некорректное значение. Параметр
передаётся отдельным полем `parameter` (в JSON) и печатается в скобках человеческого
сообщения; для ошибок файла в этом поле находится путь, а не имя параметра конфигурации.

Коды выхода:

- `0` — успех;
- `1` — ожидаемая ошибка конфигурации;
- `2` — ошибка использования (диагностику печатает argparse: неизвестная команда,
  отсутствующий обязательный аргумент).

Разбор типов ошибок, сообщений и примеров — в разделе «Диагностика» файла
[docs/configuration.md](docs/configuration.md).

## Проверки

```console
uv run ruff format --check
uv run ruff check
uv run pyright
uv run pytest
```

Те же шаги выполняет CI на `ubuntu-latest`, `windows-latest` и `macos-latest`; дополнительно
он собирает дистрибутивы и проверяет запуск CLI из чистого окружения и из чужого каталога.
Workflow запускается на push в `main` и на pull request. Модульные и компонентные
проверки не требуют Docker. E2E-проверки с реальным Anki/Qt и визуальные эталоны — отдельные
последующие задачи.

## Версия

Версия проекта следует [SemVer 2.0.0](https://semver.org/) (`MAJOR.MINOR.PATCH`); текущую
печатает `anki-toolkit --version`. Единственный источник — файл
`src/anki_toolkit/_version.py`: из него версию берёт сборка, реэкспортирует пакет и читает
CLI. Правило выбора уровня повышения закреплено в `AGENTS.md`, раздел «Версионирование».

## Кодировка вывода

CLI принудительно переводит `stdout` и `stderr` в UTF-8 с `errors="replace"`. Поэтому запуск
не падает на консоли, которая не понимает UTF-8 (например, `cp1252` в старом Windows-терминале),
но корректное отображение кириллицы в такой консоли не гарантируется: неподходящие символы
заменяются. Машинный вывод (`--json`) — UTF-8 без BOM и без экранирования не-ASCII символов.

## Поддерживаемая среда

| Среда | Статус |
| --- | --- |
| Windows, автономное ядро и CLI | проверяется в CI (`windows-latest`) |
| Linux, автономное ядро и CLI | проверяется в CI (`ubuntu-latest`) |
| macOS (Apple Silicon), автономное ядро и CLI | проверяется в CI (`macos-latest`, `macos-26-arm64`); локальных прогонов не было |
| Anki Desktop с аддоном | не реализовано |
| Anki Mobile | не поддерживается |

Локальные прогоны покрывают формат, линт, типы, тесты, сборку дистрибутивов, установку
колеса в чистое окружение и запуск CLI из чужого каталога.

Целевые платформы автономного ядра и CLI — Windows, Linux и macOS; все три проверяются в CI.
Поддержка macOS означает, что ядро и CLI работают на ней, и ничего больше: установка аддона
в Anki для macOS отдельно не проверялась, поскольку самого адаптера ещё нет.

Ядро и CLI не обращаются к сети, не запускают браузер и не требуют Anki, `aqt` или Qt.

## Куда добавлять следующие компоненты

Новые возможности распределяются по областям модульного монолита с одним общим ядром:
словарная инфраструктура, функциональный модуль предметной логики, рендерер, адаптер
Anki и CLI. Всё зависит от ядра; `aqt` и Qt разрешены только адаптеру Anki. Таблица
владельцев областей, направление зависимостей и контракт путей —
[docs/architecture.md](docs/architecture.md).

## Лицензия

AGPL-3.0-or-later.
