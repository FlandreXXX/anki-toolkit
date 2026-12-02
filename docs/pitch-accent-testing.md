# Проверки Pitch Accent

## Повседневные проверки

`uv run pytest` проверяет парсер, моры, тональные контуры, словарный выбор и
CLI на независимых примерах и временных SQLite-словарях. Для CI достаточно
исходников и зафиксированных зависимостей. Замеры запускаются отдельно.

## Бенчмарки

Стандартный набор измеряет импорт и перестроение индекса небольшого ZIP,
успешный и безрезультатный поиск, серию запросов, парсинг, сегментацию,
числовой и H/L-контур, выбор варианта, один полный анализ и серию анализов.
Практические опции подключают настоящий словарь и проверенные пары колоды.
Для импорта каждый раунд начинается в пустом хранилище, для перестроения
перед каждым раундом есть полный установленный индекс. Поиск и анализ
измеряются после предварительного обращения при уже установленном словаре.

```powershell
uv run pytest tests/benchmarks --benchmark-only --benchmark-json="$reports/standard.json"
uv run pytest tests/benchmarks --benchmark-only --pitch-benchmark-archive "$archive" --pitch-benchmark-deck "$reference" --benchmark-json="$reports/practical.json" --benchmark-autosave --benchmark-storage="$reports/runs"
uv run pytest tests/benchmarks --benchmark-only --pitch-benchmark-archive "$archive" --pitch-benchmark-deck "$reference" --benchmark-storage="$reports/runs" --benchmark-compare
```

`$reports` — локальный игнорируемый каталог, `$archive` — проверенный локальный
ZIP Kanjium, `$reference` — `desktop-reference.json` для импортированной
колоды или `reference.json` для экспорта CrowdAnki. Для сравнения прежних
словарных операций запустите только `tests/benchmarks/test_dictionary_benchmarks.py`
тем же интерпретатором с импортом базовой версии из отдельной копии. Проверьте
происхождение импортированного пакета и сохраните оба SHA. Сравнивайте прогоны
с одинаковыми архивом и выборкой. Параллельная нагрузка или смена файловой
системы могут повлиять на результат сильнее, чем изменение программы.

## Проверка установленного колеса и Anki Desktop

Нужны официальный стабильный архив [Anki Desktop для Linux x86-64](https://github.com/ankitects/anki/releases),
архив Kanjium, [многоязычный JMdict](https://www.edrdg.org/jmdict/edict_doc_depr.html),
полный APKG и соответствующий экспорт CrowdAnki с медиа. Запишите версии и
SHA-256 входов. Используйте копии экспортов и новый каталог отчётов. Docker
должен работать на Linux или в WSL2. Команды ниже предназначены для оболочки
Linux/WSL2 из корня репозитория.

```sh
uv build --out-dir "$artifacts/dist"
uv export --locked --no-dev --no-emit-project --format requirements-txt --output-file "$artifacts/requirements.txt"
image="anki-toolkit-e2e:$run_id"
docker build --label "anki-toolkit.e2e=$run_id" -t "$image" tests/e2e
docker run --rm --label "anki-toolkit.e2e=$run_id" -v "$artifacts:/artifacts" "$image" python -m pip download --only-binary=:all: --require-hashes -r /artifacts/requirements.txt -d /artifacts/wheelhouse
```

Задайте уникальный `run_id` и абсолютные пути `artifacts` и `reports`.
В примерах `$wheel_name` — имя только что собранного колеса. Файл
`fields.json` сопоставляет логические роли с именами полей в метаданных
CrowdAnki. Обязательное соответствие — `fields.word`. Дополнительные роли
`reading`, `accent`, `pos`, `meaning`, `context` задаются по экспорту.
`focus_class` указывает класс HTML с выделенным написанием.
`media_pair_pattern` — необязательное выражение Python с именованными
группами `term` и `reading` для имени файла без расширения.
`pos_rules` сопоставляет регулярные выражения для меток части речи с
регулярными выражениями для описаний в JMdict. Диагностика неоднозначных
заметок хранится в JSON. С опцией `--ocr` Tesseract сверяет изображения у
заметок с несколькими словарными кандидатами; принимается только совпадение
с чтением из JMdict.

```sh
docker run --rm --network none --label "anki-toolkit.e2e=$run_id" \
  -v "$PWD/tests/e2e:/harness:ro" -v "$artifacts:/artifacts:ro" -v "$reports:/output" "$image" \
  python /harness/deck_reference.py /artifacts/crowdanki/deck.json /artifacts/fields.json /artifacts/JMdict.gz /output/reference.json --ocr
docker run --rm --network none --label "anki-toolkit.e2e=$run_id" \
  -v "$PWD/tests/e2e:/harness:ro" -v "$artifacts:/artifacts:ro" -v "$reports:/output" "$image" \
  sh /harness/run_cli.sh "/artifacts/dist/$wheel_name" /artifacts/wheelhouse /artifacts/requirements.txt /artifacts/kanjium.zip /output/dictionary /output
```

В `desktop.json` укажите пути внутри контейнера `package` (APKG),
`reference` (результат подготовки), `field_map`, `jmdict` и `data_dir`
(словарь из прогона CLI). Для сверки изображений задайте `ocr: true`.
Укажите поисковый запрос Anki `deck_query`,
`analysis_rounds` (минимум два), число проверяемых изменений
`prepare_count` (положительное) и необязательные пограничные `edge_inputs`.
Сценарий ниже сверяет результаты CLI и Anki, если в `edge_inputs` включён
`おじょうさん{お嬢さん}`.

```sh
docker run --rm --network none --label "anki-toolkit.e2e=$run_id" \
  -v "$PWD/tests/e2e:/harness:ro" -v "$artifacts:/artifacts:ro" -v "$reports:/output" "$image" \
  sh /harness/run_desktop.sh /artifacts/anki-linux.tar.zst "/artifacts/dist/$wheel_name" /artifacts/wheelhouse /artifacts/requirements.txt /artifacts/desktop.json /output
uv run python tests/e2e/verify_reference.py "$artifacts/kanjium.zip" "$reports/desktop-import.json" "$reports/desktop-restart.json" "$reports/docker-cli-match.json" "$reports/independent-check.json"
```

Стенд определяет чтения по фактически импортированным полям с тем же JMdict
и сравнивает два экспорта по GUID и хешам полей. Отчёт `desktop-reference.json`
включает все импортированные заметки и причины исключений.

Ожидаемые свидетельства — версии Anki и встроенного Python, происхождение
колеса, количество GUID и карточек, отчёт по исключениям, совпадениям
и ошибкам, хеши коллекции, медиа и словаря до и после анализа, измерения
памяти и файловых дескрипторов. Первые две фазы используют один
изолированный профиль и разные процессы. Снимок сохраняется до третьей
фазы, которая заменяет содержимое сопоставленного поля у нескольких
заметок тестовой копии и проверяет чтение сохранённого значения. Приоритеты
и отбраковку проверяют на отдельной копии словарного хранилища.
Контейнерный прогон относится к сборке Anki для Linux.

Сохраните отчёты и логи локально, в том числе при сбое. После прогона удалите
только созданный для него образ и проверьте остатки по его метке.

```sh
docker image rm "$image"
docker ps -a --filter "label=anki-toolkit.e2e=$run_id"
docker image ls --filter "label=anki-toolkit.e2e=$run_id"
```
