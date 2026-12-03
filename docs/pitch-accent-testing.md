# Проверки Pitch Accent

## Повседневные проверки

`uv run pytest` проверяет словари, разрешение чтений, синтаксис, моры,
контуры, пользовательские записи и CLI на синтетических данных. Для обычного
CI личная колода, Anki и сетевые загрузки не нужны.

## Фикстуры и эталон

Используйте готовые APKG из игнорируемого `tests/e2e/fixtures/apkg/`.
Для независимой сверки используйте назначенное поле в `deck.json`
соответствующего [CrowdAnki](https://github.com/Stvad/CrowdAnki) и прочитайте
количество карточек каждого GUID из SQLite внутри исходного APKG до нативного
импорта. Сверьте GUID и значения назначенного поля между экспортами и
зафиксируйте SHA-256 исходных файлов, включая медиа и пользовательские записи.
Повторите контроль хешей после прогона. Колоды, медиа и реестры хранятся локально.

Подготовьте описание запуска. `package` содержит путь APKG внутри контейнера.
`note_types` назначает ровно одно поле каждому типу заметки. Пример карты
для пользовательской фикстуры — [fields.json](../tests/e2e/fields.json).
Добавьте `analysis_rounds` со значением не меньше двух и `edge_inputs`
со списком дополнительных контрольных запросов, при их отсутствии — пустым.

Отдельный JSON-эталон содержит `apkg_sha256` и `jmdict_sha256`,
`cards` с количеством карточек по GUID и `notes` с записью для каждого GUID.

| Ключ записи | Ожидаемое значение |
| --- | --- |
| `value` | Точная строка из назначенного поля |
| `mode` | `auto`, `single`, `multiple`, `all`, `empty_input` или `invalid_input` |
| `term` | Написание из запроса, для пустого или невалидного поля — `null` |
| `readings` | Выбранные чтения в порядке анализа |
| `reason` | Причина выбора или `null`. Для нескольких явных чтений — `explicit`, для `*` с кандидатами — `all` |
| `candidates` | Словарные кандидаты в порядке чтения источников. Для явных и отрицательных входов без кандидатов — пустой список |

Ожидаемые чтения выводятся независимо из явного запроса или из исходных
[JMdict](https://www.edrdg.org/pub/Nihongo/JMdict_e.gz), Kanjium и пользовательских
записей. Для JMdict учитывайте `re_restr`, `re_nokanji`, `stagk`, `stagr`
и лексические пометы. Идентификаторы XML-сущностей помет должны сохраняться
при чтении. В автоматическом режиме сверяйте одно выбранное чтение, его
происхождение и альтернативы. Для пользовательской фикстуры отмечайте
словарное происхождение подтверждённых вариантов и отдельно отмечайте
синтетические контуры. Полное функциональное покрытие требует пригодного
для отображения контура у каждой выбранной пары.

## Живой прогон

Заранее подготовьте архив [Anki Desktop для Linux x86-64](https://github.com/ankitects/anki/releases),
Kanjium, JMdict, wheel проекта и Linux-колёса его зафиксированных зависимостей.
Ниже `$reports` — отдельный пустой локальный каталог запуска, а все файлы и
каталоги для bind mounts заданы абсолютными путями хоста.

```sh
run_id="pitch-$(date +%s)"
image="anki-toolkit-e2e:$run_id"
fixture="$PWD/tests/e2e/fixtures/apkg"
docker build --label "anki-toolkit.e2e=$run_id" -t "$image" tests/e2e
trap 'docker image rm "$image"' EXIT

run() {
  docker run --rm --network none --label "anki-toolkit.e2e=$run_id" \
    -e ANKI_PITCH_E2E_USER_ENTRIES -e ANKI_PITCH_E2E_CONFIGURATION \
    -v "$PWD/tests/e2e:/harness:ro" --tmpfs /harness/fixtures:ro \
    -v "$fixture:/fixtures:ro" -v "$reports:/output" \
    -v "$anki:/anki.tar.zst:ro" -v "$wheel:/toolkit/$(basename "$wheel"):ro" \
    -v "$kanjium:/kanjium.zip:ro" -v "$jmdict:/jmdict.gz:ro" \
    -v "$desktop_config:/desktop.json:ro" -v "$wheelhouse:/wheels:ro" \
    -v "$requirements:/requirements.txt:ro" -v "$expected_inputs:/expected-inputs.json:ro" \
    "$image" "$@"
}
installed_wheel="/toolkit/$(basename "$wheel")"
run sh /harness/run_desktop.sh /anki.tar.zst "$installed_wheel" /wheels /requirements.txt \
  /desktop.json /output /kanjium.zip /jmdict.gz
run sh /harness/run_cli.sh "$installed_wheel" /wheels /requirements.txt \
  /kanjium.zip /jmdict.gz /output/desktop-inputs.json /output
run python /harness/verify_reference.py /kanjium.zip /output/desktop-import.json \
  /output/desktop-restart.json /output/cli-results.json /output/cli-restart.json \
  /output/summary.json --expected-inputs /expected-inputs.json
```

Для прогона с пользовательским словарём подключите его файл только для этого
сценария. Передайте путь внутри контейнера в `ANKI_PITCH_E2E_USER_ENTRIES`
для Anki и CLI и через `--user-entries` для независимой сверки. Файл содержит
список записей с `term`, `reading`, `positions` и `source`. Стенд сохраняет их
через `DictionaryService` в хранилище изолированного запуска.

Для проверки интерфейса в сценарии без пользовательского словаря задайте
`ANKI_PITCH_E2E_CONFIGURATION=1` и передайте полученный
`desktop-configuration.json` через `--configuration`. Фаза проверяет
анализ, фильтр, создание, предпросмотр, изменение и удаление записей через
штатное окно. Для нового варианта фаза проверяет отказ при пустых тонах и при
пропуске одной моры с заданным следующим тоном. Заполненные контуры сохраняются
с заданным или неизвестным следующим тоном, а при редактировании загружаются
для повторного предпросмотра. Карточные шаблоны живой прогон не проверяет на рендеринг.

Anki нативно импортирует APKG в пустой профиль. Пустое поле получает
`empty_input`. Невалидная непустая строка проверяется через установленный
анализатор в Anki и CLI, включая диагностику и код завершения CLI.
После перезапуска сверяются все результаты, а в Anki — ещё состояние таблиц,
медиа и словарных файлов. CLI дважды запускает точку входа установленного
пакета в отдельных процессах Python и сверяет хеши словаря до и после анализа.

Сверка проверяет ожидаемые входы, чтения, полные составы совпадений из сырого
Kanjium и пользовательских записей, границы мор, контуры и выбор первого
пригодного варианта. `summary.json` различает полное и частичное покрытия,
их сумму, число заметок с выбранными чтениями и покрытие точных пар.
`guid-registry.json` хранит основания решений, диагностику и доли по категориям
можно пересчитать по статусам. Для отрицательных проверок приводите показатели
обработки отдельно от покрытия автоматических запросов.

## Бенчмарки

`pytest-benchmark` измеряет операции Pitch Accent и Kanjium, импорт,
перестроение и чтение JMdict, анализ одного и нескольких чтений и пакет колоды.
Изменяющие операции получают отдельное начальное состояние для каждого раунда.
Пакет берёт запросы из `desktop-inputs.json` того же нативного импорта,
включая намеренно невалидные непустые строки. Колода без запросов не имеет
пакетного замера. Для нескольких колод повторите `--pitch-benchmark-deck`.
Для сценария с пользовательским словарём запустите отдельный замер и добавьте
`--pitch-benchmark-user-entries "$user_entries"`.

```sh
uv run pytest tests/benchmarks --benchmark-only \
  --pitch-benchmark-archive "$kanjium" --pitch-benchmark-jmdict "$jmdict" \
  --pitch-benchmark-deck "$reports/desktop-inputs.json" \
  --benchmark-json="$reports/benchmark.json"
```

Медиана пакетного замера относится к прогретому словарному сервису и
исключает установку словарей и импорт APKG. Сохраняйте версию сборки, хеши
входов, конфигурацию среды и полный JSON. Сравнивайте лишь сопоставимые
выборки и режимы.
