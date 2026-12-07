# Визуальная проверка Anki Toolkit

## Сборка

Используйте ту линию Node.js, которая объявлена в `node-version` шага `actions/setup-node`
в `.github/workflows/ci.yml`: отдельного файла версии Node.js в проекте нет, и дублировать
её здесь нельзя. Версию pnpm отдельно не выбирайте: её объявляет поле
`packageManager` в `frontend/package.json`, и CI устанавливает именно её. Интерфейс собирается в `resources_dir()/configuration`. Собирайте Python-дистрибутив после frontend. В обычной установленной сборке Anki достаточно Python-колеса и зависимостей времени исполнения. Браузерная оснастка и её синтетические данные живут в `tests/e2e`.

```sh
pnpm --dir frontend install --frozen-lockfile
pnpm --dir frontend check
pnpm --dir frontend build
uv build
uv sync --locked --group visual
uv run --group visual playwright install chromium
```

[Установка колеса в отдельную папку дополнения](configuration.md#словарное-окно-anki-desktop) и [подготовка Anki, APKG, словарей и Linux-колёс](pitch-accent-testing.md#живой-прогон) используют один стенд.

## Сценарии и захват

```sh
uv run --group visual python -m tests.e2e.visual list-scenarios
uv run --group visual python -m tests.e2e.visual capture --mode chromium \
  --scenarios appearance --theme dark --viewport 1100 760 --dpi 96 --output "$out"
uv run --group visual python -m tests.e2e.visual capture-batch --mode chromium \
  --scenarios all --theme light --viewport 650 520 --dpi 120 --output "$compact"
```

Автономный режим загружает тот же бандл. Без `--inputs` локальный тестовый транспорт подготавливает синтетические записи и прогоняет операции через Python в отдельном временном каталоге. В `--inputs` можно задать `kanjium`, `jmdict`, `words` и `query`. Для пустого словаря задайте `"empty": true` и выберите сценарии без ожидания найденного акцента. `--bundle` позволяет указать явно распакованный каталог ресурсов колеса. Набор из CI обходится без локальных данных владельца.

`words` показывает фактическое состояние личного словаря, в том числе пустое. Для `search-empty` нужна хотя бы одна личная запись. Сценарии `word-remove-long`, `dictionary-remove-long`, `recover-user` и `words-error` сами готовят изолированные данные для проверки соответствующего состояния.

В нативном режиме `--inputs` принимает следующий документ. Пути разрешаются относительно самого JSON. В `wheel` укажите имя фактически собранного колеса. При захвате Chromium поле `wheel` необязательно и проверяет совпадение загруженных ресурсов с содержимым колеса. `words` необязателен. `crowdanki` указывает на `deck.json` или его каталог для записи SHA-256. Сверка состава APKG и CrowdAnki выполняется независимым [эталоном](pitch-accent-testing.md). `query` задаёт запрос с известным найденным акцентом, `card_index` выбирает карту в порядке ID из импортированного APKG. Для нескольких исходных карт повторите запуск с разными индексами и каталогами.

```json
{
  "anki": "inputs/anki-linux.tar.zst",
  "wheel": "inputs/anki_toolkit-<версия>-py3-none-any.whl",
  "wheelhouse": "inputs/wheelhouse",
  "requirements": "inputs/runtime-requirements.txt",
  "kanjium": "inputs/kanjium.zip",
  "jmdict": "inputs/JMdict_e.gz",
  "package": "inputs/deck.apkg",
  "crowdanki": "inputs/crowdanki",
  "words": "inputs/user-entries.json",
  "query": "まゆげ{眉毛}",
  "card_index": 0
}
```

```sh
run_id="visual-$(date +%s)"
image="anki-toolkit-e2e:$run_id"
docker build --label "anki-toolkit.e2e=$run_id" -t "$image" tests/e2e
trap 'docker image rm "$image"' EXIT
uv run --group visual python -m tests.e2e.visual capture-batch --mode native \
  --scenarios appearance dictionaries words analysis file-dialog card-front card-back \
  --theme inherit --viewport 1100 760 --dpi 96 --inputs "$native_inputs" \
  --image "$image" --output "$native_out"
```

На Windows укажите `--wsl <дистрибутив>`, если Docker работает в WSL. Сценарии Anki запускают штатное действие конфигурации и пользуются установленным колесом в чистом профиле. Карточные сценарии открывают штатный предпросмотр исходной карты с темой Anki и отключают автовоспроизведение звука через хук предпросмотра. `--theme` меняет тему окна дополнения. DPI задаёт масштаб окна Qt или DPR Chromium относительно 96 DPI. В Linux-образе установлен Noto Sans CJK. `--font` позволяет явно подключить локальный файл шрифта в Xvfb.

Чтобы проверить наследование тёмной темы, сочетайте `--theme inherit` с `--anki-dark`. Флаг меняет тему Anki в изолированном профиле. Для запуска функционального браузерного набора установите Chromium командой выше и задайте `ANKI_TOOLKIT_BROWSER_CHECK=1` в окружении `uv run --group visual pytest tests/test_visual_browser.py`.

Chromium снимает кадр через Playwright после ответа транспорта, загрузки шрифтов и двух кадров отрисовки. В Linux для WebEngine снимается видимая область Xvfb через `QScreen.grabWindow()`; перед сохранением проверяется появление и исчезновение временного маркера композитного слоя. Обычный Qt-диалог выбора файла снимается через `QFileDialog.grab()`. Сценарии открытия, ввода, поиска, редактора, подтверждения закрытия и карточек используют пользовательские действия, а функциональные проверки дополнительно подтверждают запись и повторное чтение данных. Подробности выполнения и хеши входов остаются в `capture.json`, журнал Anki — в `desktop-visual.log`.

## Сравнение и замеры

```sh
uv run --group visual python -m tests.e2e.visual compare \
  --before "$out/appearance-dark.png" --after "$second/appearance-dark.png" --output "$comparison"
uv run --group visual pytest tests/benchmarks/test_visual_benchmarks.py --benchmark-only \
  --benchmark-json="$reports/visual-benchmarks.json"
```

`capture-batch` создаёт контактный лист и отдельные PNG. Для каждого захвата используйте пустой каталог. Стенд публикует `capture.json` после проверки набора кадров, ресурсов, состояния исходников и готовности артефактов. В отчёте указаны заданные параметры сценария, фактическое состояние интерфейса и SHA-256 использованных входов. В режиме `empty` проигнорированные файлы не входят в отчёт.

Сравнение записывает `before.png`, `after.png`, `side-by-side.png`, `diff.png` и JSON с долей и границами изменённых пикселей. Используйте отдельный каталог для результатов. Сравнение учитывает заданные параметры запуска и фактические viewport, DPR и DPI каждого кадра. Для нативного захвата также учитывается семейство японского системного шрифта, для карточек — идентификатор, индекс и отрисованная сторона. Известное различие условий отклоняет сравнение. При неполных метаданных попиксельное сравнение имеет неподтверждённый статус. При одинаковых условиях можно сравнить кадры разных сборок. Их HEAD и хеши ресурсов и колёс приводятся в отчёте. Изменение пикселей подлежит визуальному разбору. Личные колоды, кадры и отчёты храните в локальной области, а кандидаты в эталоны утверждайте отдельно.

Бенчмарк большого списка измеряет чтение 676 синтетических записей и подготовку одной страницы. Замеры браузера раздельно показывают готовность страницы до кадра, запись PNG и сравнение двух PNG. В нативном отчёте сохраняются времена открытия до видимой готовности, отдельно от взаимодействия и захвата. Порог прохождения по этим метрикам отсутствует.
