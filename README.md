<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/branding/hero-dark.svg">
  <img src="docs/assets/readme/branding/hero-light.svg" width="720" alt="">
</picture>

# Anki Toolkit

**Японский тональный акцент — в привычном Anki Desktop.**

Проверяйте чтения и акценты японских слов, настраивайте вид контуров
и дополняйте локальные словари собственными вариантами.

Сейчас всё это работает в окне дополнения Anki Desktop: автоматического
отображения контуров в карточках пока нет.

[![Статус: альфа](https://img.shields.io/badge/статус-альфа-a53262)](#состояние-и-развитие)
[![Лицензия: AGPL-3.0-or-later](https://img.shields.io/badge/лицензия-AGPL--3.0--or--later-326eb3)](LICENSE)
[![CI](https://github.com/FlandreXXX/anki-toolkit/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/FlandreXXX/anki-toolkit/actions/workflows/ci.yml)

**[Начать работу](#начало-работы)** · [Возможности](#возможности) · [Интерфейс](#интерфейс) · [Документация](#документация)

</div>

<p align="center">
<img src="docs/assets/readme/screenshots/analysis.png" width="760" alt="Окно проверки слов: запрос まゆげ{眉毛}, найденный акцент с контуром и источником kanjium · pitch1">
</p>

<p align="center"><sub>Проверка слова: чтение, контур по морам и источник результата. Кадр 0.7.2 из Anki Desktop.</sub></p>

## Возможности

### Тональный акцент, а не только чтение слова

<p align="center">
<img src="docs/assets/readme/features/pitch-accent.svg" width="640" alt="Схема контура для まゆげ: высокий тон на море ま, низкий тон на ゆ и げ">
</p>

Введите слово или точную пару, например `まゆげ{眉毛}`. Toolkit определит доступные чтения, покажет варианты акцента и цветной контур по морам. Источник результата виден рядом, а неоднозначное чтение можно указать самостоятельно.

**Всё остальное — вокруг этого**

<img src="docs/assets/readme/features/appearance.svg" width="22" alt=""> **Настройте под себя**
Цвета высокого и низкого тона, толщина линии, скругление, отступы и масштаб. Предпросмотр перед сохранением.

<img src="docs/assets/readme/features/dictionaries.svg" width="22" alt=""> **Словари под контролем**
Kanjium для акцентов, JMdict для чтений и лексических сведений. Установка, обновление и проверка целостности.

<img src="docs/assets/readme/features/custom-entries.svg" width="22" alt=""> **Добавляйте свои варианты**
Собственные пары написания и чтения, несколько вариантов контура и их порядок.

<img src="docs/assets/readme/features/offline.svg" width="22" alt=""> **Работайте локально**
Анализ, поиск и редактирование записей работают без сети после установки словарей. Для автоматизации есть самостоятельный CLI.

## Интерфейс

### Оформление контуров в окне дополнения

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/screenshots/appearance-dark.png">
  <img src="docs/assets/readme/screenshots/appearance-light.png" width="760" alt="Настройки контура: цвета высокого и низкого тона, толщина линии, скругление и отступ с предпросмотром">
</picture>
</p>

<p align="center"><sub>Одно и то же состояние настроек в светлой и тёмной теме. Цвета, толщина линии, скругление, отступ и масштаб действуют на предпросмотр и список слов внутри окна; шаблоны карточек Anki не изменяются. Светлый кадр — Anki Desktop, тёмный — Chromium.</sub></p>

### Словари и собственные записи

<p align="center">
<img src="docs/assets/readme/screenshots/dictionaries-dark.png" width="620" alt="Раздел «Словари»: Kanjium и JMdict со статусом установки и меню проверки обновления, проверки целостности и восстановления">
</p>

Источники перечислены рядом со статусом установки, а операции раздела применяются сразу. В «Мои слова» можно добавлять и редактировать собственные записи.

<p align="center">
<img src="docs/assets/readme/screenshots/editor-dark.png" width="640" alt="Редактор записи: написание 来客, чтение きゃく, два варианта контура, кнопка «Добавить вариант» и сохранение">
</p>

<p align="center"><sub><a href="docs/assets/readme/README.md">Происхождение кадров, хосты и ограничения</a>.</sub></p>

## Начало работы

**[Открыть руководство по установке →](docs/installation.md)**

Сейчас подключение к Anki Desktop выполняется вручную из собранного пакета. Готового `.ankiaddon` и кода установки AnkiWeb пока нет. Для первого знакомства используйте отдельный тестовый профиль Anki.

1. Соберите пакет и подключите дополнение по [инструкции](docs/installation.md#подключение-anki-desktop).
2. Откройте «Инструменты → Дополнения → Anki Toolkit → Конфигурация» и установите Kanjium и JMdict в разделе «Словари».
3. Перейдите в «Проверка слов» и введите `まゆげ{眉毛}`, чтобы увидеть чтение, контур и источник.

Предпочитаете терминал? [Установка и первый анализ в CLI](docs/installation.md#первый-анализ-в-cli) · [Справочник команд](docs/cli.md).

## Состояние и развитие

Anki Toolkit — расширяемый инструментарий для Anki. Японский тональный акцент — первый модуль, а не ограничение будущего направления проекта.

| Уже доступно | Пока не реализовано |
| --- | --- |
| Окно настройки Anki Desktop, автономный CLI и общее локальное ядро | Автоматический рендер в карточках и фильтр шаблона Anki |
| Анализ чтений и акцентов, оформление, словари и собственные записи | Пользовательский импорт/экспорт записей, готовый `.ankiaddon`, опубликованные релизы и мобильная поддержка |

Ядро и CLI входят в матрицу CI Windows, Linux и macOS; нативный Anki проверяется отдельным Linux-стендом. Совместимость с конкретной версией Anki зависит от встроенного Python и Qt. Для ядра требуется Python 3.13 или новее. Сеть необходима при загрузке и проверке обновлений словарей.

## Документация

| Пользователям | Разработчикам |
| --- | --- |
| [Вся документация](docs/README.md) | [Архитектура](docs/architecture.md) |
| [Установка](docs/installation.md) · [CLI](docs/cli.md) | [Участие в разработке](CONTRIBUTING.md) |
| [Настройки](docs/configuration.md) · [Словари](docs/dictionaries.md) | [Проверки E2E](docs/pitch-accent-testing.md) · [Визуальные проверки](docs/visual-testing.md) |
| [Тональный акцент](docs/pitch-accent.md) · [Свои записи](docs/user-entries.md) | [Сообщить о проблеме](https://github.com/FlandreXXX/anki-toolkit/issues) |

## Лицензия

Проект распространяется по [AGPL-3.0-or-later](LICENSE). Условия сторонних словарных данных и атрибуция — в [документации словарей](docs/dictionaries.md).

<p align="center">
<img src="docs/assets/readme/branding/logo.svg" width="48" alt="">
</p>
