# Справочник CLI

[English](i18n/en/cli.md) · **Русский**

[К документации](README.md) · [Установка](installation.md)

Используйте установленную команду `anki-toolkit` или `python -m anki_toolkit`. В корне исходников можно запускать `uv run anki-toolkit` (среда разработчика) или `uv run --no-dev anki-toolkit` (пользовательская установка).

## Справка и общие параметры

```console
anki-toolkit --help
anki-toolkit --version
anki-toolkit dictionary user edit --help
python -m anki_toolkit --version
```

`-h/--help` доступен на каждом уровне. `--version` — глобальный флаг; печатает версию пакета. Следующие параметры задаются у конечной подкоманды, а не у родительской группы.

| Параметр | Назначение |
| --- | --- |
| `-c/--config PATH` | Явный локальный JSON-файл; без флага применяются встроенные значения |
| `--data-dir PATH` | Абсолютный путь, переопределяющий `dictionaries.data_dir` до валидации |
| `--json` | Машинный режим: один JSON-документ в stdout при выполнении команды, без прогресса |

При ошибке синтаксиса argparse выводит диагностику в stderr и возвращает 2, даже если был задан `--json`. Для запроса, начинающегося с дефиса, используйте разделитель `--`. Порядок слоёв и правила валидации — в [конфигурации](configuration.md).

## Конфигурация

| Команда | Результат |
| --- | --- |
| `config show` | Эффективная конфигурация |
| `config validate` | Проверка эффективной конфигурации |

```console
anki-toolkit config show -c ./config.json
anki-toolkit config validate -c ./config.json --json
anki-toolkit config show --data-dir "D:/словари и данные"
```

В последней команде указан путь для Windows. На Linux/macOS используйте абсолютный путь текущей ОС. Ни одна из этих команд не записывает конфигурационный файл.


### Форматы вывода конфигурации

Показать эффективную конфигурацию в человеческом виде — по строке на параметр:

```console
$ anki-toolkit config show
schema_version = 1
pitch_accent.enabled = true
dictionaries.data_dir = null
dictionaries.check_for_updates = true
display.high_tone_color = "#f06292"
display.low_tone_color = "#42a5f5"
display.outline_width = 2.5
display.corner_radius = 6.0
display.padding = 10.0
display.font_scale = 1.0
appearance.theme = "inherit"
```

Значения печатаются в форме JSON: строки в кавычках, отсутствующий путь — без кавычек как
`null`, числа — как есть. Порядок строк повторяет порядок секций схемы. И то, и другое —
свойство реализации, а не контракт формата: разбирать человеческий вывод не следует, для
машинной обработки есть `--json`.

Проверить файл:

```console
$ anki-toolkit config validate -c ./config.json
конфигурация корректна
```

Код выхода при этом `0`.

Тот же успех в машинном виде (`config show --json` печатает объект эффективной
конфигурации, `config validate --json` — объект с признаком и конфигурацией). JSON выводится
с отступом в два пробела:

```console
$ anki-toolkit config show --json
{
  "schema_version": 1,
  "pitch_accent": {
    "enabled": true
  },
  "dictionaries": {
    "data_dir": null,
    "check_for_updates": true
  },
  "display": {
    "high_tone_color": "#f06292",
    "low_tone_color": "#42a5f5",
    "outline_width": 2.5,
    "corner_radius": 6.0,
    "padding": 10.0,
    "font_scale": 1.0
  },
  "appearance": {
    "theme": "inherit"
  }
}
```

`config validate --json` печатает тот же объект конфигурации, обёрнутый в
`{"valid": true, "config": {…}}`.

Переопределение пути к данным:

```console
$ anki-toolkit config show --data-dir "D:\словари и данные"
...
dictionaries.data_dir = "D:\\словари и данные"
...
```

Ошибки. Человеческий режим — одна строка в stderr и код выхода `1`:

```console
$ anki-toolkit config validate -c ./config.json
ошибка конфигурации (display.high_tone_color): цвет должен иметь вид #rrggbb
```

Машинный режим — один JSON-документ в stdout:

```console
$ anki-toolkit config validate -c ./config.json --json
{
  "error": {
    "kind": "invalid_value",
    "parameter": "display.high_tone_color",
    "message": "цвет должен иметь вид #rrggbb"
  }
}
```

Структура (`kind`, `parameter`, `message`) стабильна, а точный текст `message` привязан к
конкретному нарушению. Для ошибок файла в `parameter` попадает путь, а не имя параметра
конфигурации.

Коды завершения приведены в [общей таблице](#коды-завершения). В ожидаемых сценариях трассировка стека не печатается.

Человекочитаемая справка и собственная диагностика приложения русскоязычные, включая
вложенные команды, неизвестную команду и отсутствие обязательных аргументов. Машинные
имена команд, ключей и значений при этом не переводятся: `--json`, `--data-dir`, `show`,
`validate` остаются как есть. Ошибки, текст которых формирует не приложение (например,
системный отказ в доступе или сообщение декодера JSON), приводятся как техническая
подробность рядом с русским описанием причины.


## Словарные команды

К каждой подкоманде можно добавить `-c/--config`, `--data-dir` и `--json`.
`--data-dir` переопределяет `dictionaries.data_dir` до валидации. Каталог и
`verify --archive` доступны при `data_dir: null`. Установка и импорт могут создать
хранилище. Поиск и другие операции чтения используют только существующие файлы.

| Подкоманда после `dictionary` | Действие |
| --- | --- |
| `catalog` | Показать известные источники, условия использования и каналы |
| `list` | Показать установленные источники, ревизии, приоритеты, статистику и состояние |
| `import ARCHIVE [--id ID] [--replace]` | Установить локальный Yomitan ZIP, XML или gzip JMdict. Для адресной замены укажите `--id ID --replace` |
| `install kanjium` / `install jmdict` | Скачать и установить источник из каталога |
| `verify --archive ARCHIVE` | Проверить исходный файл и вывести статистику |
| `verify --id ID` | Сверить сохранённые данные, метаданные, строки и целостность индекса |
| `lookup --term TERM --reading READING` | Получить точную пару и все её акценты |
| `check-updates [ID]` | Сверить публикацию для одного или всех установленных источников |
| `update ID [--replace]` | Скачать и применить проверенную публикацию; `--replace` подтверждает замену байтов при той же ревизии или публикации |
| `rebuild ID` | Восстановить индекс из сохранённых исходных данных |
| `remove ID` | Удалить установленный источник и его записи |
| `priority [ID ...]` | Показать порядок или задать его полным списком установленных ID |

### Обновление и подтверждение замены

`dictionary update ID --json` возвращает объект с полями `check` (состояние проверки публикации, ревизии, данные об ошибке) и `result` (результат установки либо `null`). Обычное обновление не разрешает незаметно заменить содержимое под той же ревизией или тем же тегом GitHub. Флаг `--replace` явно разрешает такую замену при проверенной публикации, но не отменяет проверку SHA-256, метаданных, целостности и актуальности снимка источника. Для JMdict он допускает замену содержимого с той же датой выпуска, но не откат на старый выпуск. Для Yomitan не разрешает загрузку ревизии, отклонённой как не более новая.

| Машинный результат | Как трактовать |
| --- | --- |
| `result.status: "installed"` | Проверенная публикация установлена |
| `result.status: "unchanged"` | Операция подтвердила неизменность сохранённого архива |
| `result.status: "rebuilt"` | Восстановлен индекс из проверенных данных |
| `result: null`, `check.status: "unsupported"` | У источника нет канала обновления; ничего не установлено, код 0 |
| `result: null`, `check.status: "unknown"` | Проверка не подтвердила допустимую публикацию; при наличии `check.error` код соответствует её категории |
| `error` | Операция завершилась словарной ошибкой, например конфликтом, с соответствующим ненулевым кодом |

`check.status` отражает состояние проверки, а не факт установки: при подтверждённой замене возможен результат установки вместе с исходным `unknown`. CLI возвращает код 0, если `result` присутствует, либо если `result` отсутствует и нет ошибки проверки. Поэтому код 0 сам по себе не доказывает актуальность словаря. Проверяйте оба поля и при необходимости выполняйте `dictionary verify --id ID`. Подробнее о каналах — [источники и обновления](dictionaries.md#источники-и-обновления).

### Коды завершения

| Код | Машинный результат |
| --- | --- |
| `0` | Операция успешна. Поиск вернул `match`, проверка обновления может вернуть `available`, `current` или `unsupported`. Повторный импорт тех же байтов в тот же источник возвращает `unchanged`. |
| `1` | Ошибка конфигурации из существующего CLI |
| `2` | Ошибка синтаксиса командной строки |
| `3` | `not_found` для отсутствующего написания или `reading_mismatch` для найденного написания с другим чтением |
| `4` | `no_dictionary` при отсутствии источника акцентов, `not_configured`, `storage_missing`, `storage_unavailable`, `archive_missing`, `unknown_source`, `busy`, `network` или `cancelled` |
| `5` | `invalid_input`, `invalid_archive`, `archive_corrupt`, `storage_corrupt`, `schema_unsupported`, `metadata_mismatch`, `index_mismatch`, `unsafe_url`, `integrity` или `conflict` |

Словарная ошибка содержит `kind`, `message` и `location`. `location` схемной
диагностики состоит из имени файла, имён полей схемы и индексов массива; ключ
открытой карты данных (`tagMeta` и подобных) заменяется на `*`. При групповой
проверке обновлений ошибка отдельного источника вложена в его результат `unknown`,
а команда возвращает наибольший код среди этих ошибок. `unsupported` обозначает
отсутствие канала. Успешная проверка не меняет установленный набор. Прогресс
сервиса не попадает в JSON stdout. Ctrl+C отменяет операцию CLI.
В выводе CLI адреса показываются без строк запроса, фрагментов и учётных данных
перед именем хоста. Для сетевых операций сервис использует полные сохранённые
адреса.

## Пользовательские записи

| Команда после `dictionary user` | Действие |
| --- | --- |
| `list` | Список личных записей |
| `preview TERM READING --position POSITION` | Проверить контур и получить моры и тоны без записи |
| `add TERM READING --position POSITION` | Добавить пару |
| `edit TERM READING --position POSITION [--term NEW_TERM] [--reading NEW_READING]` | Изменить запись, в том числе её ключ |
| `remove TERM READING` | Удалить точную пару |
| `identify-contours --sha256 HASH --semantics legacy/current` | Указать известную семантику всего сохранённого пользовательского архива |

`--position` обязателен для preview/add/edit, повторяется для нескольких вариантов и принимает число или H/L. У edit/remove исходная пара указывается позиционными аргументами; отсутствие пары даёт `not_found` и код 3. Успешное сохранение возвращает `status: "saved"` и `entry`, удаление — `removed` и запись, список — `entries`, preview — `morae` и `contours`, определение семантики — `identified`, хеш и семантику. Примеры, допустимые значения и ограничения — в [руководстве по пользовательским записям](user-entries.md).

## Анализ тонального акцента

Перед примерами задайте в текущей оболочке переменную `$dictDir` абсолютным путём к каталогу с установленными словарями. Если словари ещё не установлены, выполните [первый анализ и подготовку словарей](installation.md#первый-анализ-в-cli). Например, для каталога из той инструкции:

```powershell
$dictDir = Join-Path (Get-Location).Path 'toolkit-dictionaries'
```

В POSIX-совместимой оболочке: `dictDir="$PWD/toolkit-dictionaries"`. В последующих командах заключайте путь в кавычки: `--data-dir "$dictDir"`.

```powershell
anki-toolkit pitch analyze 'まゆげ{眉毛}' --data-dir $dictDir --json
anki-toolkit pitch analyze '{工場}' --data-dir $dictDir --json
anki-toolkit pitch analyze 'こうじょう,こうば{工場}' --data-dir $dictDir
anki-toolkit pitch analyze '*{工場}' --data-dir $dictDir --json
```

`pitch analyze QUERY` принимает одну строку запроса. Для выбора чтений и формы JSON (схемы 1 и 2), значений `status` и их кодов обращайтесь к [предметному контракту](pitch-accent.md#json-api-и-ошибки). Общий код 0 включает `partial`: успех процесса не означает полного покрытия каждой пары.

## Полный цикл работы со словарём

Пример для PowerShell использует отдельный пустой каталог с абсолютным путём.
Поиск и проверка установленного словаря продолжают работать после отключения сети.
На `check-updates` и `update` понадобится HTTPS. Проверяйте машинный результат
`update`: успешный код сам по себе не гарантирует, что публикация установлена
или подтверждена. См. [обновление и подтверждение замены](#обновление-и-подтверждение-замены).

```powershell
$dictDir = Join-Path ([IO.Path]::GetTempPath()) "anki-dictionary-example-$([guid]::NewGuid())"
anki-toolkit dictionary catalog
anki-toolkit dictionary install kanjium --data-dir $dictDir --json
anki-toolkit dictionary list --data-dir $dictDir
anki-toolkit dictionary verify --id kanjium --data-dir $dictDir
anki-toolkit dictionary lookup --term 眉毛 --reading まゆげ --data-dir $dictDir --json
anki-toolkit dictionary check-updates kanjium --data-dir $dictDir
anki-toolkit dictionary update kanjium --data-dir $dictDir --json
anki-toolkit dictionary lookup --term 文句 --reading もんく --data-dir $dictDir --json
anki-toolkit dictionary rebuild kanjium --data-dir $dictDir
anki-toolkit dictionary priority kanjium --data-dir $dictDir
anki-toolkit dictionary remove kanjium --data-dir $dictDir
```

На Linux/macOS для полного цикла вместо первой строки PowerShell создайте отдельный пустой каталог командой `dictDir=$(mktemp -d)`. Продолжайте только при успешном создании каталога с абсолютным путём; в остальных командах используйте `--data-dir "$dictDir"`. Команда `remove` удаляет словарь из этого тестового хранилища, а не сам каталог.

Для собственного ZIP используйте `dictionary verify --archive ARCHIVE` и
`dictionary import ARCHIVE --id ID --data-dir PATH`. Используйте выданный или
явно заданный ID для ручной замены. Команды, машинные статусы, формат, лицензии
и восстановление описаны в [документации словарей](dictionaries.md).

## Кодировка и диагностика

CLI настраивает stdout/stderr в UTF-8 с `errors="replace"`. JSON конфигурации выводит не-ASCII символы непосредственно, а результаты словарных команд и анализа используют ASCII-экранирование Unicode (`ensure_ascii=True`). Оба варианта — корректный JSON, без BOM; используйте JSON-парсер, не сравнивайте сырые представления строк. Человекочитаемый вывод словарных операций без ошибки представляет данные в JSON-подобном виде с экранированием управляющих символов; это не машинный контракт. Текст анализа при ненулевом коде направляется в stderr. Для ошибок конфигурации машинный объект содержит `error.kind`, `error.parameter` и `error.message`; для словарных ошибок — `error.kind`, `error.location` и `error.message`. Ошибки разбора аргументов не оформляются этим объектом.

| Симптом | Что проверить |
| --- | --- |
| Код 1 | `config validate -c PATH --json` и [диагностику параметра](configuration.md#диагностика) |
| Код 2 | Справку конечной подкоманды, позицию флага и обязательные аргументы |
| Код 3 | Написание и чтение, наличие нужной точной пары |
| Код 4 | Настроенный абсолютный путь, наличие источников, доступность сети при обновлении |
| Код 5 | Диагностику ввода, архивов и индекса; [восстановление данных](dictionaries.md#хранение-и-восстановление) |

Для машинных интеграций проверяйте одновременно код завершения и структуру ответа. При групповой проверке обновлений отдельные ошибки могут находиться внутри массива результатов.
