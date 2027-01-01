<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../docs/assets/readme/branding/hero-dark.svg">
  <img src="../../docs/assets/readme/branding/hero-light.svg" width="720" alt="">
</picture>

# Anki Toolkit

[English](../../README.md) · **Русский** · [简体中文](README.zh-CN.md)

**Японский тональный акцент и частотность — в привычном Anki Desktop.**

Проверяйте чтения и акценты японских слов, оценивайте частотность лексики
по локальным корпусам, настраивайте вид контуров и дополняйте локальные
словари собственными вариантами.

Настройки доступны в окне дополнения Anki Desktop. Введите [запрос тонального акцента](../../docs/pitch-accent.md#тональный-акцент-на-карточке-anki-desktop) в обычное поле. При включённом рендере запрос должен занимать всё поле. В обычной подстановке или подстановке с фильтром `text:` Toolkit покажет установленное чтение и, если известен акцент, контур. Место задаёт шаблон.

[![CI](https://img.shields.io/github/actions/workflow/status/FlandreXXX/anki-toolkit/ci.yml?branch=main&label=CI&logo=githubactions&logoColor=white)](https://github.com/FlandreXXX/anki-toolkit/actions/workflows/ci.yml)
[![CodeQL](https://github.com/FlandreXXX/anki-toolkit/actions/workflows/github-code-scanning/codeql/badge.svg?branch=main)](https://github.com/FlandreXXX/anki-toolkit/actions/workflows/github-code-scanning/codeql)
[![Состояние Quality Gate](https://sonarcloud.io/api/project_badges/measure?project=FlandreXXX_anki-toolkit&metric=alert_status)](https://sonarcloud.io/summary/new_code?id=FlandreXXX_anki-toolkit)
[![Покрытие тестами](https://sonarcloud.io/api/project_badges/measure?project=FlandreXXX_anki-toolkit&metric=coverage)](https://sonarcloud.io/summary/new_code?id=FlandreXXX_anki-toolkit)
[![Минимальная версия Python из pyproject.toml](https://img.shields.io/badge/dynamic/toml?url=https%3A%2F%2Fraw.githubusercontent.com%2FFlandreXXX%2Fanki-toolkit%2Fmain%2Fpyproject.toml&query=%24.project%5B%27requires-python%27%5D&label=Python&logo=python&logoColor=white&color=3776ab)](../../pyproject.toml)
[![Платформы проверки ядра и CLI](https://img.shields.io/badge/CLI%20CI-Windows%20%7C%20Linux-informational)](https://github.com/FlandreXXX/anki-toolkit/actions/workflows/ci.yml)
[![Лицензия](https://img.shields.io/badge/dynamic/toml?url=https%3A%2F%2Fraw.githubusercontent.com%2FFlandreXXX%2Fanki-toolkit%2Fmain%2Fpyproject.toml&query=%24.project.license&label=license&color=blue)](../../LICENSE)
[![Последний коммит в main](https://img.shields.io/github/last-commit/FlandreXXX/anki-toolkit/main)](https://github.com/FlandreXXX/anki-toolkit/commits/main)
[![Скачивания AnkiWeb](https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2FFlandreXXX%2Fanki-toolkit%2Fbadges%2Fankiweb-downloads.json&label=%D0%A1%D0%BA%D0%B0%D1%87%D0%B8%D0%B2%D0%B0%D0%BD%D0%B8%D1%8F%20AnkiWeb)](https://ankiweb.net/shared/info/2104278619)
[<img src="https://devin.ai/assets/askdeepwiki.png" alt="Ask DeepWiki" height="20">](https://deepwiki.com/FlandreXXX/anki-toolkit)

**[Начать работу](#начало-работы)** · [Возможности](#возможности) · [Интерфейс](#интерфейс) · [Документация](#документация)

</div>

<p align="center">
  <a href="DONATE.ru.md">
    <img
      src="../../docs/assets/readme/branding/support-development.svg"
      width="360"
      alt="Поддержать Anki Toolkit — пожертвовать на развитие проекта"
    >
  </a>
</p>

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../docs/assets/readme/screenshots/ru/analysis-dark.png">
  <img src="../../docs/assets/readme/screenshots/ru/analysis-light.png" width="760" alt="Окно проверки слов: запрос まゆげ{眉毛}, найденный акцент с контуром и источником kanjium · pitch1">
</picture>
</p>

<p align="center"><sub>Проверка слова: чтение, контур по морам и источник результата. Anki Toolkit в Anki Desktop; изображение следует выбранной теме GitHub.</sub></p>

## Возможности

### Тональный акцент, а не только чтение слова

<p align="center">
<img src="../../docs/assets/readme/features/pitch-accent.svg" width="560" alt="Схема контура для まゆげ: высокий тон на море ま, низкий тон на ゆ и げ">
</p>

<p align="center"><strong>ま — высокий тон; ゆ и げ — низкий.</strong></p>

В окне дополнения в автоматическом режиме введите написание без скобок, например `眉毛`. Для готового запроса со скобками переключитесь в режим исходного запроса и введите `{眉毛}` или точную пару `まゆげ{眉毛}`. Toolkit определит доступные чтения, покажет варианты акцента и цветной контур по морам. Источник результата виден рядом, а неоднозначное чтение можно указать самостоятельно.

### Частотность японской лексики

Оценивайте распространённость японских слов и выражений по шкале 0–100. Для слов используются письменный корпус BCCWJ1 SUW 1.0 и разговорный CEJC 2022.09, для выражений — предварительная оценка по предложениям Tatoeba. В разделе «Инструменты» → «Частотность слов» доступны ручная проверка и уточнения, правила для типов заметок, сканирование и заполнение полей и тегов, а также ручной разбор неоднозначных и предварительных случаев. Личную оценку 0–100 можно сохранить в пользовательском словаре. Для анализа установите корпуса в разделе «Словари» и Sudachi из окна дополнения; для тонального акцента они не требуются. Подробнее — в [частотных словарях](../../docs/frequency.md) и [руководстве по анализу](../../docs/frequency-analysis.md).

### Дополнительные возможности

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="../../docs/assets/readme/features/appearance.svg" width="320" alt=""><br>
      <strong>Настройте под себя</strong>
      <p>Цвета тонов, толщина линии, скругление, отступы и масштаб. Смотрите результат до сохранения.</p>
    </td>
    <td width="50%" valign="top">
      <img src="../../docs/assets/readme/features/dictionaries.svg" width="320" alt=""><br>
      <strong>Словари под контролем</strong>
      <p>Kanjium — акценты; JMdict — чтения и значения. Устанавливайте, проверяйте и обновляйте словари. После установки анализ, поиск и редактирование записей работают без сети.</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="../../docs/assets/readme/features/custom-entries.svg" width="320" alt=""><br>
      <strong>Добавляйте свои варианты</strong>
      <p>Свои пары написания и чтения, варианты контура и их порядок.</p>
    </td>
    <td width="50%" valign="top">
      <img src="../../docs/assets/readme/features/offline.svg" width="320" alt=""><br>
      <strong>Автономный CLI</strong>
      <p>Анализируйте слова и управляйте словарями из терминала или скриптов без запуска Anki. Доступен машиночитаемый JSON.</p>
    </td>
  </tr>
</table>

## Интерфейс

На снимках — русский интерфейс; тема изображений выбирается по теме GitHub.

### Оформление контуров в окне дополнения

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../docs/assets/readme/screenshots/ru/appearance-dark.png">
  <img src="../../docs/assets/readme/screenshots/ru/appearance-light.png" width="760" alt="Настройки контура: цвета высокого и низкого тона, толщина линии, скругление и отступ с предпросмотром">
</picture>
</p>

<p align="center"><sub>Одно и то же состояние настроек в светлой и тёмной теме. Сохранённое оформление используется и на карточках. Оба кадра — Anki Desktop; GitHub показывает изображение, соответствующее его теме.</sub></p>

### Словари и собственные записи

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../docs/assets/readme/screenshots/ru/dictionaries-dark.png">
  <img src="../../docs/assets/readme/screenshots/ru/dictionaries-light.png" width="760" alt="Раздел «Словари»: JMdict и частотные корпуса BCCWJ1 SUW, CEJC SUW и Tatoeba со статусом установки и кнопками «Подробнее»">
</picture>
</p>

Источники перечислены рядом со статусом установки, включая частотные корпуса и пользовательский словарь, а операции раздела применяются сразу. В «Мои слова» можно добавлять и редактировать собственные записи.

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../docs/assets/readme/screenshots/ru/editor-dark.png">
  <img src="../../docs/assets/readme/screenshots/ru/editor-light.png" width="760" alt="Редактор записи: написание 猫, чтение ねこ, частотность 65, единица «Слово», один вариант контура и кнопки «Добавить вариант», «Отмена» и «Сохранить запись»">
</picture>
</p>

<p align="center"><sub><a href="../../docs/assets/readme/README.md">Происхождение кадров, хосты и ограничения</a>.</sub></p>

## Начало работы

**[Открыть руководство по установке →](../../docs/installation.md)**

Минимальная поддерживаемая версия Anki Desktop и основная проверяемая стабильная версия задаются отдельными закреплениями в [проектах приёмки](../../tests/e2e/desktop/pyproject.toml) и манифесте выпуска. Метаданные совместимости не блокируют более новые версии Anki Desktop, но их совместимость не гарантируется до отдельной проверки. Основное закрепление сопровождает Renovate после выдержки с ручным слиянием, а минимальное меняется только по результатам приёмки. Перед обновлением сохраните копии коллекции, каталога дополнения и внешних словарей.

Установка из файла и обновление описаны в [инструкции](../installation.md). Для первого знакомства используйте отдельный тестовый профиль Anki.

1. Скачайте `.ankiaddon` и `SHA256SUMS` из подходящего [выпуска](https://github.com/FlandreXXX/anki-toolkit/releases), сверьте архив с контрольной суммой и установите его по [инструкции](../installation.md#установка-и-обновление-дополнения).
2. Запустите Anki и нажмите «Anki Toolkit» справа от «Синхронизация»; ту же настройку можно открыть через «Инструменты → Дополнения», выбрав Anki Toolkit и нажав «Конфигурация». Установите Kanjium и JMdict в разделе «Словари».
3. Перейдите в «Проверка слов», выберите режим исходного запроса и введите `まゆげ{眉毛}`, чтобы увидеть чтение, контур и источник.
4. Для частотности установите в «Словарях» BCCWJ1 SUW и CEJC SUW (для выражений также Tatoeba), затем в «Инструменты → Частотность слов» установите Sudachi. После этого доступны «Ручная проверка», правила для типов заметок и ручной разбор после сканирования.

Предпочитаете терминал? [Установка и первый анализ в CLI](../../docs/installation.md#первый-анализ-в-cli) · [Справочник команд](../../docs/cli.md).

## Состояние и развитие

Anki Toolkit — расширяемый инструментарий для Anki. Японский тональный акцент — первый модуль, а не ограничение будущего направления проекта.

| Уже доступно | Пока не реализовано |
| --- | --- |
| Окно настройки, автоматический рендер полей Anki Desktop, готовый к установке пакет `.ankiaddon` со штатной установкой и обновлением, автономный CLI и общее локальное ядро | Мобильная поддержка |
| Анализ чтений и акцентов, частотность слов и выражений по локальным корпусам, правила и массовая обработка заметок, ручной разбор, оформление, словари и собственные записи | Импорт и экспорт личных записей в окне Anki (доступны в CLI) |

Ядро и CLI входят в матрицу CI Windows и Linux. Перед выпуском на обеих активных платформах проверяется штатная установка и замена дополнения; нативная приёмка macOS временно отключена из-за нестабильности раннеров GitHub Actions и включается только по отдельному решению владельца. Отдельный стенд Linux проверяет рендеринг карточек. Совместимость с конкретной версией Anki зависит от встроенного Python и Qt. Для ядра требуется Python 3.13 или новее. Сеть необходима при загрузке и проверке обновлений словарей.

## Документация

Русский текст канонический. [Англоязычные пользовательские руководства](en/README.md) · [Документация и языковая политика](../../docs/README.md).

| Пользователям | Разработчикам |
| --- | --- |
| [Вся документация](../../docs/README.md) | [Архитектура](../../docs/architecture.md) |
| [Установка](../../docs/installation.md) · [CLI](../../docs/cli.md) | [Участие в разработке](CONTRIBUTING.ru.md) |
| [Настройки](../../docs/configuration.md) · [Словари](../../docs/dictionaries.md) | [Проверки E2E](../../docs/pitch-accent-testing.md) · [Визуальные проверки](../../docs/visual-testing.md) |
| [Тональный акцент](../../docs/pitch-accent.md) · [Свои записи](../../docs/user-entries.md) | [Сообщить о проблеме](https://github.com/FlandreXXX/anki-toolkit/issues) · [Безопасность](SECURITY.ru.md) |
| [Частотные словари](../../docs/frequency.md) · [Анализ частотности](../../docs/frequency-analysis.md) | |

## Лицензия

Проект распространяется по [AGPL-3.0-or-later](../../LICENSE). Условия сторонних словарных данных и атрибуция — в [документации словарей](../../docs/dictionaries.md).

<p align="center">
<img src="../../docs/assets/readme/branding/logo.svg" width="48" alt="">
</p>
