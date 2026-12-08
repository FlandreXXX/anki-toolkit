<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/branding/hero-dark.svg">
  <img src="docs/assets/readme/branding/hero-light.svg" width="800" alt="Anki Toolkit — ваши карточки, ваш стиль, больше возможностей">
</picture>

# Anki Toolkit

**Японский тональный акцент — в привычном Anki Desktop.**

Проверяйте чтения и акценты японских слов, настраивайте вид контуров<br>
и дополняйте локальные словари собственными вариантами.

[![Статус: альфа](https://img.shields.io/badge/status-alpha-a53262)](#состояние-и-развитие)
[![Лицензия AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-326eb3)](LICENSE)
[![CI](https://github.com/FlandreXXX/anki-toolkit/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/FlandreXXX/anki-toolkit/actions/workflows/ci.yml)

**[Начать работу](#начало-работы)** · [Возможности](#возможности) · [Интерфейс](#интерфейс) · [Документация](#документация)

</div>

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/screenshots/analysis-dark.png">
  <img src="docs/assets/readme/screenshots/analysis-light.png" width="800" alt="Окно проверки слов: запрос まゆげ{眉毛}, чтение и цветной тональный контур">
</picture>
</p>

<p align="center"><sub>Проверка слов: найденное чтение, контур и источник. Реальные кадры версии 0.7.2 из Anki Desktop (светлая тема) и Chromium (тёмная). <a href="docs/assets/readme/screenshots/analysis-light.png">Светлый кадр</a> · <a href="docs/assets/readme/screenshots/analysis-dark.png">Тёмный кадр</a>.</sub></p>

## Возможности

### Увидеть тональный акцент, а не только прочитать слово

<p align="center">
<img src="docs/assets/readme/features/pitch-accent.svg" width="800" alt="Декоративная схема двух тональных контуров">
</p>

Введите слово или точную пару, например `まゆげ{眉毛}`. Toolkit определит доступные чтения, покажет варианты акцента и цветной контур по морам. Источник результата виден рядом, а неоднозначное чтение можно указать самостоятельно.

<table>
<tr>
<td width="50%" valign="top">
<img src="docs/assets/readme/features/appearance.svg" width="340" alt="Иллюстрация настроек оформления">
<h3>Настройте под себя</h3>
Цвета высокого и низкого тона, толщина линии, скругление, отступы и масштаб. Предпросмотр перед сохранением.
</td>
<td width="50%" valign="top">
<img src="docs/assets/readme/features/dictionaries.svg" width="340" alt="Иллюстрация словарей">
<h3>Словари под контролем</h3>
Kanjium для акцентов, JMdict для чтений и лексических сведений. Установка, обновление и проверка целостности.
</td>
</tr>
<tr>
<td valign="top">
<img src="docs/assets/readme/features/custom-entries.svg" width="340" alt="Иллюстрация редактора записи">
<h3>Добавляйте свои варианты</h3>
Сохраняйте собственные пары написания и чтения, задавайте несколько вариантов контура и их порядок.
</td>
<td valign="top">
<img src="docs/assets/readme/features/offline.svg" width="340" alt="Иллюстрация локальной работы">
<h3>Работайте локально</h3>
Анализ, поиск и редактирование записей работают без сети после установки словарей. Для автоматизации есть самостоятельный CLI.
</td>
</tr>
</table>

## Интерфейс

### Оформление без изменения шаблонов Anki

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/screenshots/appearance-dark.png">
  <img src="docs/assets/readme/screenshots/appearance-light.png" width="800" alt="Настройки цветов, толщины, скругления и масштаба тональных контуров">
</picture>
</p>

Светлая, тёмная и наследуемая от Anki тема. Пример контура обновляется в окне настройки. [Светлый кадр](docs/assets/readme/screenshots/appearance-light.png) · [Тёмный кадр](docs/assets/readme/screenshots/appearance-dark.png).

### Словари и собственные записи

<p align="center">
<img src="docs/assets/readme/screenshots/dictionaries-light.png" width="400" alt="Сведения об установленном словаре Kanjium и проверка целостности">
</p>

Управляйте источниками в разделе «Словари». В «Мои слова» можно добавлять и редактировать собственные записи.

<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/screenshots/editor-dark.png">
  <img src="docs/assets/readme/screenshots/editor-light.png" width="640" alt="Редактор собственной записи с вариантами высокого и низкого тона">
</picture>
</p>

<p align="center"><sub>Кадры разных состояний редактора: <a href="docs/assets/readme/screenshots/editor-light.png">светлый — компактное окно</a>, <a href="docs/assets/readme/screenshots/editor-dark.png">тёмный — расширенное</a>. <a href="docs/assets/readme/README.md">Происхождение изображений</a>.</sub></p>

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
<img src="docs/assets/readme/branding/logo.svg" width="48" alt="Логотип Anki Toolkit: два тональных контура">
</p>
