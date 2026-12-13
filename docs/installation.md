# Установка и первый запуск

[English](i18n/en/installation.md) · **Русский**

[К документации](README.md) · [CLI](cli.md) · [Настройки Anki](configuration.md#словарное-окно-anki-desktop)

Сейчас проект распространяется как исходный код; готовый релиз и `.ankiaddon` не предусмотрены. CLI можно запустить из исходников или установить из собранного колеса. Anki Desktop использует отдельную папку дополнения с тем же Python-пакетом и собранным интерфейсом.

## Требования

| Способ | Что потребуется |
| --- | --- |
| Запуск CLI из исходников | Git, Python 3.13 или новее, [uv](https://docs.astral.sh/uv/); среда разработки определяется [`.python-version`](../.python-version) |
| Установка CLI из готового локального колеса | Совместимый Python и средство установки Python-пакетов; ниже используется uv |
| Самостоятельная сборка колеса с интерфейсом | Среда из [CONTRIBUTING.md](i18n/CONTRIBUTING.ru.md): Node.js и pnpm объявлены в `.github/workflows/ci.yml` и `frontend/package.json`, точные значения не дублируются |
| Подключение окна Anki | Anki Desktop с совместимым встроенным Python (не ниже 3.13) и Qt/WebEngine; собранное колесо и зависимости времени исполнения |

Для уже установленного CLI и аддона Node.js, pnpm, группа зависимостей разработки и Docker не нужны. Для CLI не нужны Anki, Qt и aqt. Сеть необходима при получении зависимостей и скачивании словарей, но не для локального анализа. Нативный стенд использует Linux x86-64; матрица автономного CLI не доказывает совместимость каждой версии Anki на каждой ОС.

## CLI из исходников

```console
git clone https://github.com/FlandreXXX/anki-toolkit.git
cd anki-toolkit
uv sync --locked --no-dev
uv run --no-dev anki-toolkit --version
uv run --no-dev anki-toolkit config validate
```

Для такой проверки CLI собирать веб-интерфейс не требуется. В следующих примерах `anki-toolkit` означает установленную команду; при запуске из корня исходников замените её на `uv run --no-dev anki-toolkit`.

## CLI из колеса

Соберите дистрибутив по [руководству разработчика](i18n/CONTRIBUTING.ru.md#сборка-дистрибутивов) либо используйте уже собранное доверенное колесо. Создайте отдельное окружение; в примере PowerShell переменная `$wheel` должна содержать абсолютный путь к фактическому файлу `.whl`.

```powershell
$envDir = Join-Path (Get-Location).Path 'toolkit-venv'
uv venv --python 3.13 $envDir
uv pip install --python $envDir $wheel
& (Join-Path $envDir 'Scripts/anki-toolkit.exe') --version
& (Join-Path $envDir 'Scripts/anki-toolkit.exe') config validate
```

На Linux/macOS задайте `wheel` абсолютным путём к фактическому файлу `.whl` и выполните в POSIX-совместимой оболочке:

```sh
wheel='/absolute/path/to/package.whl'
envDir="$PWD/toolkit-venv"
uv venv --python 3.13 "$envDir"
uv pip install --python "$envDir" "$wheel"
"$envDir/bin/anki-toolkit" --version
"$envDir/bin/anki-toolkit" config validate
```

Можно активировать это окружение или запускать его исполняемый файл напрямую. Для воспроизводимой установки из зафиксированных зависимостей используйте порядок CI, описанный в [CONTRIBUTING.md](i18n/CONTRIBUTING.ru.md#сборка-дистрибутивов).

## Первый анализ в CLI

Создайте отдельный каталог данных (установка словаря сама создаёт хранилище, если его нет). Пример PowerShell:

```powershell
$dictDir = Join-Path (Get-Location).Path 'toolkit-dictionaries'
anki-toolkit dictionary catalog
anki-toolkit dictionary install kanjium --data-dir $dictDir --json
anki-toolkit dictionary install jmdict --data-dir $dictDir --json
anki-toolkit dictionary verify --id kanjium --data-dir $dictDir
anki-toolkit pitch analyze 'まゆげ{眉毛}' --data-dir $dictDir --json
```

В POSIX-совместимой оболочке аналогичный абсолютный путь можно задать как `dictDir="$PWD/toolkit-dictionaries"`, подставляя `"$dictDir"`. Kanjium предоставляет акценты; JMdict нужен для лексических сведений и улучшает автоматический выбор чтения. Успешный анализ точной пары сообщает `status: "found"` и выбранный вариант. Если результата нет, смотрите [статусы анализа](pitch-accent.md#json-api-и-ошибки), а при ошибках хранилища — [восстановление](dictionaries.md#хранение-и-восстановление).

Чтобы не повторять путь, сохраните его в JSON-конфигурации и указывайте `-c PATH`. CLI не ищет конфигурационный файл автоматически. [Пример и правила путей](configuration.md#семантика-путей).

## Подключение Anki Desktop

Это ручная установка из собранного пакета, а не установка через AnkiWeb. Используйте отдельный тестовый профиль/каталог данных Anki и новую папку внутри его `addons21`, не заменяя рабочее дополнение. Закройте Anki до установки. Встроенный Python Anki должен соответствовать требованиям пакета; установка зависимостей для другого интерпретатора не гарантирует работоспособности. Для первичной сборки подготовьте [веб-интерфейс и колесо](i18n/CONTRIBUTING.ru.md#сборка-дистрибутивов).

Пример PowerShell рассчитан на Anki со встроенным Python 3.13: `$addon` — абсолютный путь к новой папке дополнения в тестовой среде Anki, `$wheel` — абсолютный путь к собранному колесу. Если Anki использует другую поддерживаемую версию Python, замените `3.13` в `--python` на фактическую совместимую версию или путь к соответствующему интерпретатору. Учитывайте ОС и архитектуру при подборе зависимостей.

```powershell
New-Item -ItemType Directory -Path $addon
uv pip install --python 3.13 --target (Join-Path $addon 'vendor') $wheel
Copy-Item (Join-Path $addon 'vendor/anki_toolkit/anki/launcher.py') (Join-Path $addon '__init__.py')
```

При первом запуске модуль `launcher.py` подключает `vendor` и регистрирует действие настройки. Дополнение формирует начальный `config.json` из канонической модели. Запустите Anki и нажмите «Anki Toolkit» справа от «Синхронизация». Чтобы открыть то же окно другим способом, откройте «Инструменты → Дополнения», выберите установленное дополнение и нажмите «Конфигурация». В «Словари» установите Kanjium и JMdict, затем в «Проверка слов» выберите режим исходного запроса и введите `まゆげ{眉毛}` и проверьте наличие чтения, контура и источника.

Если окно не открывается, проверьте наличие `vendor/anki_toolkit/resources/configuration/index.html` и соответствующих JS/CSS, версию встроенного Python и сообщение Anki. Для вывода акцента запишите [запрос](pitch-accent.md#тональный-акцент-на-карточке-anki-desktop) в обычное поле карточки. Карточные JS/CSS находятся в `vendor/anki_toolkit/resources/card-pitch/`. Полный нативный сценарий выполняется в [изолированном стенде](pitch-accent-testing.md#живой-прогон).

Anki по умолчанию использует `user_files/dictionaries/` внутри дополнения. Чтобы CLI использовал те же данные, скопируйте абсолютный путь из «О дополнении» и передайте его через `--data-dir`. Перед резервным копированием или ручным переносом остановите процессы, работающие с хранилищем. [Правила хранения](dictionaries.md#хранение-и-восстановление) · [Параметры и работа окна](configuration.md#словарное-окно-anki-desktop) · [Документация папок дополнений Anki](https://addon-docs.ankiweb.net/addon-folders.html).
