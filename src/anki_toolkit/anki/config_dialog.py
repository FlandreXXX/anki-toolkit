"""Управление словарными источниками и пользовательскими записями в Anki."""

import logging
from collections.abc import Callable
from concurrent.futures import Future
from html import escape
from importlib import import_module
from pathlib import Path
from typing import Any

from anki_toolkit.core.text import normalize_kana_width, reading_key, strip_japanese_field, term_key
from anki_toolkit.dictionaries import DictionaryError, DictionaryService, ErrorKind
from anki_toolkit.dictionaries.jmdict import ATTRIBUTION
from anki_toolkit.dictionaries.user import UserEntry, validated
from anki_toolkit.modules.pitch_accent import (
    Analysis,
    Mora,
    RequestAnalysis,
    analyze_request,
    interpret,
    segment_morae,
)
from anki_toolkit.modules.pitch_accent.tones import interpret_stored

from . import dictionary_directory
from .preview import contour_html

_aqt = import_module("aqt")
_qt = import_module("aqt.qt")
_utils = import_module("aqt.utils")


def register(module: str) -> None:
    manager = _aqt.mw.addonManager
    directory = dictionary_directory(Path(manager.addonsFolder(module)))
    manager.setConfigAction(module, lambda: ConfigDialog(directory, _aqt.mw).exec())


def _button(text: str, action: Callable[[], Any], layout: Any, name: str = "") -> Any:
    button = _qt.QPushButton(text)
    button.setObjectName(name)
    button.clicked.connect(lambda: action())
    layout.addWidget(button)
    return button


class ConfigDialog(_qt.QDialog):
    def __init__(self, path: Path, parent: Any) -> None:
        super().__init__(parent)
        self.setWindowTitle("Anki Toolkit — словари")
        self.resize(790, 560)
        self.service = DictionaryService(path)
        self.ids: tuple[str, ...] = ()
        self.entries: tuple[UserEntry, ...] = ()
        self.busy = False

        layout = _qt.QVBoxLayout(self)
        directory = _qt.QLineEdit(str(path), readOnly=True)
        layout.addWidget(_qt.QLabel("Каталог словарей"))
        layout.addWidget(directory)
        tabs = _qt.QTabWidget()
        layout.addWidget(tabs)
        sources = _qt.QWidget()
        tabs.addTab(sources, "Источники")
        source_layout = _qt.QVBoxLayout(sources)
        self.sources = _qt.QListWidget()
        self.sources.setObjectName("sources")
        source_layout.addWidget(self.sources)
        catalogue = _qt.QHBoxLayout()
        source_layout.addLayout(catalogue)
        self.catalogue = _qt.QComboBox()
        catalogue.addWidget(self.catalogue)
        for item in self.service.catalog():
            self.catalogue.addItem(item.title, item.id)
        _button("Установить", self._install, catalogue)
        _button("Импортировать файл…", self._import, catalogue, "importSource")
        self.source_details = _qt.QLabel()
        self.source_details.setTextFormat(_qt.Qt.TextFormat.PlainText)
        self.source_details.setWordWrap(True)
        source_layout.addWidget(self.source_details)
        actions = _qt.QGridLayout()
        source_layout.addLayout(actions)
        for i, (label, action) in enumerate(
            (
                ("Проверить целостность", lambda: self._source_action(self.service.verify)),
                ("Перестроить индекс", lambda: self._source_action(self.service.rebuild)),
                ("Проверить обновления", self._check_update),
                ("Обновить", self._update),
                ("Выше", lambda: self._move(-1)),
                ("Ниже", lambda: self._move(1)),
                ("Удалить источник", self._remove_source),
            )
        ):
            controls = _qt.QHBoxLayout()
            actions.addLayout(controls, i // 4, i % 4)
            _button(label, action, controls)
        self.replace_revision = _qt.QCheckBox("Разрешить замену той же ревизии")
        source_layout.addWidget(self.replace_revision)

        users = _qt.QWidget()
        users.setObjectName("userTab")
        tabs.addTab(users, "Пользовательские записи")
        users_layout = _qt.QVBoxLayout(users)
        self.user_filter = _qt.QLineEdit()
        self.user_filter.setObjectName("userFilter")
        self.user_filter.setPlaceholderText("Поиск по написанию или чтению")
        users_layout.addWidget(self.user_filter)
        self.users = _qt.QListWidget()
        self.users.setObjectName("userEntries")
        users_layout.addWidget(self.users)
        self.user_filter.textChanged.connect(self._filter_entries)
        user_actions = _qt.QHBoxLayout()
        users_layout.addLayout(user_actions)
        _button("Добавить…", lambda: self._edit(None), user_actions, "addEntry")
        _button("Изменить…", self._edit_selected, user_actions, "editEntry")
        _button("Удалить запись", self._remove_entry, user_actions, "removeEntry")

        analysis = _qt.QWidget()
        analysis.setObjectName("analysisTab")
        tabs.addTab(analysis, "Анализ")
        analysis_layout = _qt.QVBoxLayout(analysis)
        analysis_layout.addWidget(_qt.QLabel("{написание} или чтение{написание}"))
        self.analysis_input = _qt.QLineEdit()
        self.analysis_input.setObjectName("analysisInput")
        self.analysis_input.setPlaceholderText(
            "{написание}, чтение{написание}, чтение,чтение{написание}, *{написание}"
        )
        analysis_layout.addWidget(self.analysis_input)
        _button("Разобрать", self._analyze, analysis_layout, "analyze")
        self.analysis_view = _qt.QTextBrowser()
        self.analysis_view.setObjectName("analysisResult")
        analysis_layout.addWidget(self.analysis_view)
        self.status = _qt.QLabel()
        self.status.setTextFormat(_qt.Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        footer = _qt.QHBoxLayout()
        layout.addLayout(footer)
        _button("Закрыть", self.accept, footer, "closeConfig")
        self._refresh()

    def reject(self) -> None:
        if not self.busy:
            super().reject()

    def _refresh(self) -> None:
        selected = self._selected()
        self.sources.clear()
        self.users.clear()
        self.ids = ()
        self.entries = ()
        try:
            items = self.service.list()
            self.ids = tuple(item.source.id for item in items)
            for item in items:
                details = item.source.attribution or ""
                if item.source.license:
                    details += "\nЛицензия — " + item.source.license
                if item.source.origin:
                    details += "\nИсточник — " + item.source.origin
                label = (
                    f"{item.source.title} ({item.source.id}) — {item.archive.index.revision}"
                    if item.state == "installed"
                    else f"{item.source.title} ({item.source.id}) — требуется проверка"
                )
                self.sources.addItem(label)
                self.sources.item(self.sources.count() - 1).setToolTip(details.strip())
            self.source_details.setText(
                ATTRIBUTION if any(item.source.format == "jmdict" for item in items) else ""
            )
            if self.ids:
                self.sources.setCurrentRow(self.ids.index(selected) if selected in self.ids else 0)
            self.entries = self.service.user_entries()
            for item in self.entries:
                self.users.addItem(f"{item.term} — {item.reading} ({len(item.positions)})")
            self._filter_entries()
        except DictionaryError as error:
            if error.kind != ErrorKind.STORAGE_MISSING:
                self.status.setText(error.message)

    def _selected(self) -> str | None:
        row = self.sources.currentRow()
        return self.ids[row] if 0 <= row < len(self.ids) else None

    def _entry(self) -> UserEntry | None:
        row = self.users.currentRow()
        if 0 <= row < len(self.entries) and not self.users.item(row).isHidden():
            return self.entries[row]
        return None

    def _filter_entries(self) -> None:
        query = self.user_filter.text().strip()
        term, reading = term_key(query), reading_key(query)
        first = -1
        for row, entry in enumerate(self.entries):
            visible = term in term_key(entry.term) or reading in reading_key(entry.reading)
            self.users.item(row).setHidden(not visible)
            if visible and first == -1:
                first = row
        if self._entry() is None:
            self.users.setCurrentRow(first)

    def _run(self, action: Callable[[], Any], describe: Callable[[Any], str] | None = None) -> None:
        def finish(task: Future[Any]) -> None:
            self.busy = False
            self.setEnabled(True)
            try:
                result = task.result()
                self.status.setText(describe(result) if describe else "Готово.")
                self._refresh()
            except DictionaryError as error:
                self.status.setText(error.message)
            except Exception:
                logging.getLogger(__name__).exception("Словарная операция завершилась с ошибкой.")
                self.status.setText("Словарная операция завершилась с ошибкой.")

        self.busy = True
        self.status.setText("Выполняется словарная операция…")
        self.setEnabled(False)
        _aqt.mw.taskman.run_in_background(action, finish)

    def _source_action(self, action: Callable[[str], Any]) -> None:
        if (source := self._selected()) is not None:
            self._run(lambda: action(source))

    def _install(self) -> None:
        identifier: str = self.catalogue.currentData()
        self._run(lambda: self.service.install(identifier))

    def _check_update(self) -> None:
        if (source := self._selected()) is not None:
            self._run(
                lambda: self.service.check_updates(source)[0],
                lambda result: (
                    result.error["message"]
                    if result.error
                    else {
                        "available": f"Доступна ревизия {result.external_revision}.",
                        "current": "Установлена актуальная ревизия.",
                        "unsupported": "Источник обновляется локальной заменой.",
                        "unknown": "Не удалось определить доступность обновления.",
                    }[result.status]
                ),
            )

    def _update(self) -> None:
        if (source := self._selected()) is not None:
            allow_replacement = self.replace_revision.isChecked()
            self._run(
                lambda: self.service.update(source, replace_same_revision=allow_replacement),
                lambda result: (
                    result.check.error["message"]
                    if result.check.error
                    else "Ревизия обновлена."
                    if result.result
                    else "Обновление источника недоступно."
                ),
            )

    def _analyze(self) -> None:
        value = self.analysis_input.text()
        self._run(lambda: analyze_request(value, self.service), self._show_analysis)

    def _show_analysis(self, result: Analysis | RequestAnalysis) -> str:
        sections = []
        if isinstance(result, RequestAnalysis):
            if result.diagnostic is not None:
                sections.append(f"<p>{escape(result.diagnostic.message)}</p>")
            if result.mode == "auto" and any(
                item.decision != "selected" for item in result.candidates
            ):
                options = ", ".join(
                    item.reading for item in result.candidates if item.decision != "selected"
                )
                sections.append(f"<p>Альтернативные чтения — {escape(options)}</p>")
            results = result.analyses
        else:
            results = (result,)
        for item in results:
            if item.parsed is not None:
                title = f"{item.parsed.term} — {item.parsed.display_reading}"
                sections.append(f"<h3>{escape(title)}</h3>")
            if item.diagnostic is not None:
                sections.append(f"<p>{escape(item.diagnostic.message)}</p>")
            for index, variant in enumerate(item.variants):
                source = f"{variant.match.source_id}, ревизия {variant.match.revision}"
                selected = "Выбранный вариант" if item.selected == index else "Вариант"
                sections.append(f"<p>{selected} {index + 1} — {escape(source)}</p>")
                if variant.contour is not None:
                    sections.append(contour_html(item.morae, variant.contour))
                elif variant.diagnostic is not None:
                    sections.append(f"<p>{escape(variant.diagnostic.message)}</p>")
        self.analysis_view.setHtml("".join(sections))
        return "Анализ завершён."

    def _import(self) -> None:
        filename, _ = _qt.QFileDialog.getOpenFileName(self, "Выберите архив или XML JMdict")
        if not filename:
            return
        identifier, ok = _qt.QInputDialog.getText(self, "Импорт словаря", "ID (необязательно)")
        if not ok:
            return
        identifier = identifier.strip()

        def confirm(source_id: str) -> bool:
            answer: Future[bool] = Future()

            def ask() -> None:
                try:
                    answer.set_result(
                        _utils.askUser(f"Заменить содержимое источника {source_id}?", self)
                    )
                except Exception as error:
                    answer.set_exception(error)

            _aqt.mw.taskman.run_on_main(ask)
            return answer.result()

        self._run(
            lambda: self.service.import_archive(
                Path(filename), source_id=identifier or None, confirm_replace=confirm
            )
        )

    def _move(self, offset: int) -> None:
        row = self.sources.currentRow()
        if row < 0 or not 0 <= row + offset < len(self.ids):
            return
        order = list(self.ids)
        order[row], order[row + offset] = order[row + offset], order[row]
        self._run(lambda: self.service.priority(tuple(order)))

    def _remove_source(self) -> None:
        if (source := self._selected()) is not None and _utils.askUser(
            f"Удалить источник {source} и все его записи?", self
        ):
            self._run(lambda: self.service.remove(source))

    def _edit_selected(self) -> None:
        if (entry := self._entry()) is not None:
            self._edit(entry)

    def _edit(self, previous: UserEntry | None) -> None:
        editor = EntryDialog(previous, self)
        if editor.exec() and (entry := editor.entry) is not None:
            self._run(
                lambda: self.service.save_user_entry(
                    entry.term, entry.reading, entry.positions, previous=previous
                )
            )

    def _remove_entry(self) -> None:
        if (entry := self._entry()) is not None and _utils.askUser(
            f"Удалить запись {entry.term} — {entry.reading}?", self
        ):
            self._run(lambda: self.service.remove_user_entry(entry))


class EntryDialog(_qt.QDialog):
    _UNSET = "Не задан"

    def __init__(self, previous: UserEntry | None, parent: Any) -> None:
        super().__init__(parent)
        self.setWindowTitle("Пользовательская запись")
        self.resize(650, 540)
        self.entry: UserEntry | None = None
        self.morae: tuple[Mora, ...] = ()
        self.current_reading = ""
        layout = _qt.QVBoxLayout(self)
        fields = _qt.QFormLayout()
        layout.addLayout(fields)
        self.term = _qt.QLineEdit(previous.term if previous else "")
        self.term.setObjectName("term")
        self.reading = _qt.QLineEdit(previous.reading if previous else "")
        self.reading.setObjectName("reading")
        fields.addRow("Написание", self.term)
        fields.addRow("Чтение", self.reading)
        _button("Разбить чтение на моры", self._build, layout, "buildMorae")
        self.table = _qt.QTableWidget()
        self.table.setObjectName("toneTable")
        layout.addWidget(self.table)
        actions = _qt.QHBoxLayout()
        layout.addLayout(actions)
        _button("Добавить вариант", self._add, actions, "addVariant")
        _button("Удалить вариант", self._remove, actions)
        self.view = _qt.QTextBrowser()
        self.view.setObjectName("contourPreview")
        layout.addWidget(self.view)
        footer = _qt.QHBoxLayout()
        layout.addLayout(footer)
        _button("Предпросмотр", self._preview, footer, "previewEntry")
        self.save = _button("Сохранить", self.accept, footer, "saveEntry")
        self.save.setEnabled(False)
        _button("Отмена", self.reject, footer)
        self.term.textChanged.connect(self._invalidate)
        self.reading.textChanged.connect(self._invalidate)
        if previous is not None:
            self._build(previous.positions)

    def _invalidate(self) -> None:
        self.entry = None
        self.save.setEnabled(False)
        self.view.clear()

    def _build(self, positions: tuple[int | str, ...] = ()) -> None:
        self._invalidate()
        try:
            reading = normalize_kana_width(strip_japanese_field(self.reading.text()))
            morae = segment_morae(reading)
        except ValueError as error:
            self.view.setPlainText(str(error))
            return
        if reading == self.current_reading and self.table.rowCount():
            return
        self.current_reading, self.morae = reading, morae
        self.table.setRowCount(0)
        self.table.setColumnCount(len(morae) + 1)
        self.table.setHorizontalHeaderLabels([mora.text for mora in morae] + ["Следующий"])
        for position in positions or (None,):
            self._add(position)
        self.table.resizeColumnsToContents()

    def _add(self, position: int | str | None = None) -> None:
        if not self.morae:
            return
        self._invalidate()
        tones = (None,) * self.table.columnCount()
        if position is not None:
            contour = interpret_stored(position, self.morae)
            tones = (*contour.tones, contour.following_tone)
        row = self.table.rowCount()
        self.table.insertRow(row)
        for i, tone in enumerate(tones):
            pick = _qt.QComboBox()
            pick.addItems([self._UNSET, "H", "L"])
            pick.setCurrentText(tone or self._UNSET)
            pick.currentTextChanged.connect(self._invalidate)
            self.table.setCellWidget(row, i, pick)

    def _remove(self) -> None:
        if self.table.currentRow() >= 0:
            self.table.removeRow(self.table.currentRow())
            self._invalidate()

    def _preview(self) -> None:
        self._invalidate()
        reading = normalize_kana_width(strip_japanese_field(self.reading.text()))
        if reading != self.current_reading or not self.morae:
            self.view.setPlainText("Разбейте текущее чтение на моры перед предпросмотром.")
            return
        positions: list[str] = []
        for row in range(self.table.rowCount()):
            tones = [
                self.table.cellWidget(row, col).currentText()
                for col in range(self.table.columnCount())
            ]
            missing = [str(col) for col, tone in enumerate(tones[:-1], 1) if tone == self._UNSET]
            if missing:
                self.view.setPlainText(
                    f"Задайте тоны мор варианта {row + 1}: {', '.join(missing)}."
                )
                return
            following = tones[-1] if tones[-1] != self._UNSET else ""
            positions.append("".join(tones[:-1]) + following)
        try:
            self.entry = validated(self.term.text(), self.reading.text(), tuple(positions))
        except ValueError as error:
            self.view.setPlainText(str(error))
            return
        self.view.setHtml(
            "".join(
                f"<p>Вариант {i}</p>{contour_html(self.morae, interpret(value, len(self.morae)))}"
                for i, value in enumerate(positions, 1)
            )
        )
        self.save.setEnabled(True)
