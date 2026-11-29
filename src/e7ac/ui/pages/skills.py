"""Skill reader (dev tool, SPEC D91): hold a skill icon in the game and the program reads the popup the game shows (the
description at the hero's enhancement level, the soulburn variant, the enhancement steps and one panel for each effect
the text names), so nothing has to be typed or screenshotted. The table lists the heroes whose skills are still to be
read, the ones that matter most first; what was read feeds the simulation at once and `Export` writes one text file to
send."""

from __future__ import annotations

import sys
import threading
from typing import Any

from PySide6.QtCore import QObject, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QCompleter,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from e7ac.arena.met import met_heroes
from e7ac.cli.skills import describe
from e7ac.skills.export import export_text
from e7ac.skills.problems import clear_problems, effect_titles
from e7ac.skills.store import SkillStore, skills_dir
from e7ac.skills.summary import hero_summary
from e7ac.skills.worklist import SkillRow, progress, worklist
from e7ac.ui.context import AppContext
from e7ac.ui.pages.base import Page, card, heading
from e7ac.ui.skill_controller import RUNNING, STOPPED, STOPPING
from e7ac.ui.tasks import Task
from e7ac.ui.theme import STATUS_COLOURS, status_style
from e7ac.ui.widgets import SteadyComboBox

HEADERS = ("#", "Hero", "Code", "Skills", "Why")
LIST_SIZE = 400


def _state(row: SkillRow) -> str:
    """What the table says after the reason: complete, or what is wrong (SPEC D107)."""
    if row.problems:
        first = "; ".join(p.line() for p in row.problems[:2]) + (" ..." if len(row.problems) > 2 else "")
        lead = "complete, but " if row.complete else ""
        return f"  -  {lead}{len(row.problems)} problem(s): {first}"
    return "  -  complete" if row.complete else ""


class _Tiers(QObject):
    """The RTA tier list's order of the heroes (epic7db, cached a week), fetched once on a thread."""

    ready = Signal(list)

    def run(self, context: AppContext) -> None:
        threading.Thread(target=self._work, args=(context,), name="e7-tiers", daemon=True).start()

    def _work(self, context: AppContext) -> None:
        from e7ac.cli import catalog as catalog_cli
        from e7ac.sources.epic7db import fetch_tier_order, slug

        try:
            by_slug = {slug(h.name): code for code, h in context.heroes().items() if h.name}
            with catalog_cli.http_factory(context.paths, False) as http:
                self.ready.emit([by_slug[s] for s in fetch_tier_order(http) if s in by_slug])
        except Exception:  # the order is only a hint: the list still works without it
            self.ready.emit([])


class SkillsPage(Page):
    def __init__(self, context: AppContext) -> None:
        super().__init__(context)
        self._skills = context.skills
        self._store = SkillStore(skills_dir(context.paths.home))
        self._rows: list[SkillRow] = []
        self._codes: list[str] = []
        """The hero of each row of the table, in order."""
        self._tier_order: list[str] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        layout.addWidget(
            heading(
                "Skill reader",
                "Press Start, open a hero's Skill tab in the game and hold each skill icon for about two seconds: "
                "the program reads the popup (numbers, enhancement steps, effect descriptions). Three skills a hero. "
                "Open the hero first and wait a second: the program reads its name there and remembers it (the popup "
                "covers the name). The Hero box is only for when that does not work: change or clear it for the next "
                "hero.",
            )
        )
        controls = QHBoxLayout()
        self._start = QPushButton("Start reading")
        self._start.setObjectName("go")
        self._start.clicked.connect(self._toggle)
        self._overlay = QCheckBox("Badge on the game")
        self._overlay.setChecked(sys.platform == "win32")
        self._overlay.setEnabled(sys.platform == "win32")
        self._hero = SteadyComboBox()
        self._hero.setEditable(True)
        self._hero.setInsertPolicy(SteadyComboBox.InsertPolicy.NoInsert)
        self._hero.setMinimumWidth(330)
        self._hero.setMinimumHeight(34)  # the text was cut at the top and bottom in a box that was too low
        line = QLineEdit()
        line.setMinimumHeight(30)
        line.setPlaceholderText("Hero open in the game (empty: read the name)")
        line.setClearButtonEnabled(True)
        self._hero.setLineEdit(line)
        completer = QCompleter(self._hero.model(), self._hero)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self._hero.setCompleter(completer)
        self._chosen = ""
        """The hero named in the box: a plain string, because the reader asks for it from its own thread."""
        self._hero.editTextChanged.connect(self._hero_named)
        self._clear = QPushButton("Clear problem readings")
        self._clear.setToolTip(
            "Drops the readings that look wrong or cut (the program's own text taken for a skill, a description that "
            "stops short) so you can hold those skills again. The skills read well are kept."
        )
        self._clear.clicked.connect(self._clear_problems)
        self._hide = QCheckBox("Hide complete heroes")
        self._hide.setChecked(False)
        self._hide.toggled.connect(self._fill)
        self._wrong = QCheckBox("Only heroes with a problem")
        self._wrong.setToolTip(
            "Show only the heroes that need a fix: a text that looks cut, a reading that is not a skill."
        )
        self._wrong.setChecked(False)
        self._wrong.toggled.connect(self._fill)
        self._sync = QPushButton("Sync catalog")
        self._sync.setToolTip(
            "Brings the catalog up to date: a hero released after the last sync is not known to the reader, and its "
            'popups are refused ("no catalog hero is called ...") until it is.'
        )
        self._sync.clicked.connect(self._sync_catalog)
        export = QPushButton("Export file")
        export.setToolTip("Write everything read as one text file, to send.")
        export.clicked.connect(self._export)
        copy = QPushButton("Copy export")
        copy.setToolTip("Everything read as text on the clipboard, to paste in the chat.")
        copy.clicked.connect(self._copy_export)
        for widget in (self._start, self._hero, self._overlay):
            controls.addWidget(widget)
        controls.addStretch()
        layout.addLayout(controls)
        more = QHBoxLayout()  # two rows: one row of nine widgets was wider than the window (SPEC D137)
        for widget in (self._hide, self._wrong, self._clear, self._sync):
            more.addWidget(widget)
        more.addStretch()
        more.addWidget(export)
        more.addWidget(copy)
        layout.addLayout(more)

        summary, summary_layout = card()
        self._summary = QLabel()
        self._summary.setWordWrap(True)
        self._status = QLabel()
        self._status.setObjectName("muted")
        self._status.setWordWrap(True)
        summary_layout.addWidget(self._summary)
        summary_layout.addWidget(self._status)
        layout.addWidget(summary)

        self._table = QTableWidget(0, len(HEADERS))
        self._table.setHorizontalHeaderLabels(list(HEADERS))
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setAlternatingRowColors(True)
        self._table.setIconSize(QSize(32, 32))
        header = self._table.horizontalHeaderItem(HEADERS.index("Skills"))
        if header is not None:
            header.setToolTip(
                "The hero's three skills in order (S1, S2, S3): S read, P a passive read, ? read but not placed "
                "(its slot is not known), - not read."
            )
        self._table.verticalHeader().setDefaultSectionSize(40)
        self._table.verticalHeader().hide()
        self._table.horizontalHeader().setStretchLastSection(True)
        self._table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self._table.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)  # the width is the window's
        self._table.itemSelectionChanged.connect(self._selected)
        layout.addWidget(self._table, 3)

        self._detail = QPlainTextEdit()
        self._detail.setReadOnly(True)
        self._detail.setFixedHeight(170)
        self._detail.setPlaceholderText("Select a hero: its three skills, in order, as they were read.")
        layout.addWidget(self._detail)

        wrong = QHBoxLayout()
        wrong.addWidget(QLabel("A reading that came out wrong:"))
        self._which = SteadyComboBox()
        self._which.setMinimumWidth(280)
        self._which.setToolTip("Which reading of the selected hero to clear.")
        self._forget = QPushButton("Clear this reading")
        self._forget.setToolTip(
            "Drops the reading you picked (or all of the hero's) so you can hold the skill again and read it anew. "
            "Nothing else is touched."
        )
        self._forget.clicked.connect(self._forget_reading)
        wrong.addWidget(self._which)
        wrong.addWidget(self._forget)
        wrong.addStretch()
        layout.addLayout(wrong)

        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setMaximumBlockCount(300)
        self._log.setFixedHeight(100)
        layout.addWidget(self._log)

        self._sync_task = Task()
        self._sync_task.line.connect(self._log.appendPlainText)
        self._sync_task.finished.connect(self._synced)
        self._tiers = _Tiers()
        self._tiers.ready.connect(self._tiers_ready)
        self._skills.state.connect(self._state)
        self._skills.line.connect(self._log.appendPlainText)
        self._skills.said.connect(self._said)
        self._skills.read.connect(self._read)
        self._skills.failed.connect(lambda why: self._set_status(f"The reader stopped: {why}", "bad"))
        self._state(STOPPED)

    def shown(self) -> None:
        if not self._tier_order:
            self._tiers.run(self.context)
        self.reload()

    def reload(self) -> None:
        heroes = {code: h.name for code, h in self.context.heroes().items() if h.name}
        self._rows = worklist(
            heroes, met_heroes(self.context.paths.home), self._tier_order, self._store, self.context.paths.home
        )
        complete, started, skills, total = progress(self._rows)
        effects = len(self._store.effects())
        wrong = sum(bool(r.problems) for r in self._rows)
        self._wrong.setText(f"Only heroes with a problem ({wrong})")
        self._wrong.setEnabled(wrong > 0)
        if not wrong and self._wrong.isChecked():
            self._wrong.setChecked(False)  # nothing is left to fix: the whole list is back
        self._clear.setEnabled(not self._skills.running and any(r.clearable for r in self._rows))
        self._clear.setText(f"Clear problem readings ({sum(len(r.clearable) for r in self._rows)})")
        self._fill_heroes()
        self._summary.setText(
            f"{complete} of {total} heroes complete  |  {started} started  |  {skills} skills read  |  "
            f"{effects} effects described" + (f"  |  {wrong} with a problem (amber)" if wrong else "")
        )
        self._fill()

    def _hero_named(self, text: str) -> None:
        self._chosen = text.strip()

    def _fill_heroes(self) -> None:
        """The heroes still to read, in the order of the table, to pick from (typing narrows the list)."""
        typed = self._hero.currentText()
        self._hero.blockSignals(True)
        self._hero.clear()
        self._hero.addItems([r.name for r in self._rows if not r.done][:LIST_SIZE])
        self._hero.setEditText(typed)
        self._hero.blockSignals(False)

    def _fill(self) -> None:
        rows = [
            r
            for r in self._rows
            if not (self._hide.isChecked() and r.done) and not (self._wrong.isChecked() and not r.problems)
        ][:LIST_SIZE]
        keep = self._selected_code()
        table = self._table
        table.blockSignals(True)
        table.setRowCount(len(rows))
        self._codes = [r.code for r in rows]
        done = QBrush(QColor(STATUS_COLOURS["ok"]))
        cut = QBrush(QColor(STATUS_COLOURS["warn"]))
        for number, row in enumerate(rows):
            cells = [
                QTableWidgetItem(str(number + 1)),
                QTableWidgetItem(QIcon(self.context.portraits.pixmap(row.code, 32)), row.name),
                QTableWidgetItem(row.code),
                QTableWidgetItem(row.marks),
                QTableWidgetItem(row.why + _state(row)),
            ]
            for column, cell in enumerate(cells):
                if row.problems:
                    cell.setForeground(cut)
                    cell.setToolTip("\n".join(p.line() for p in row.problems))
                elif row.complete:
                    cell.setForeground(done)
                table.setItem(number, column, cell)
        table.resizeColumnsToContents()
        table.horizontalHeader().setStretchLastSection(True)
        table.blockSignals(False)
        if keep in self._codes:
            table.selectRow(self._codes.index(keep))
        self._selected()

    def _selected_code(self) -> str | None:
        rows = self._table.selectionModel().selectedRows() if self._table.selectionModel() is not None else []
        return self._codes[rows[0].row()] if rows and rows[0].row() < len(self._codes) else None

    def _selected(self) -> None:
        """The skills of the selected hero, in order, under the table."""
        code = self._selected_code()
        if code is None:
            self._detail.clear()
            return
        name = next((r.name for r in self._rows if r.code == code), code)
        skills = self._store.load(code)
        self._detail.setPlainText(hero_summary(name, code, skills, effect_titles(self._store)))
        self._which.clear()
        if skills:
            self._which.addItem(f"All {len(skills)} reading(s) of {name}", None)
            for skill in skills:
                where = f"S{skill.slot}" if skill.slot is not None else "?"
                self._which.addItem(f"{where}  {skill.name}", skill.name)
        self._forget.setEnabled(bool(skills) and not self._skills.running)

    def show_hero(self, code: str) -> None:
        """Select a hero's row (the one just read) and show it, scrolled into view."""
        if code in self._codes:
            row = self._codes.index(code)
            self._table.selectRow(row)
            item = self._table.item(row, 0)
            if item is not None:
                self._table.scrollToItem(item)

    def _tiers_ready(self, order: list[str]) -> None:
        self._tier_order = order
        self.reload()

    def _toggle(self) -> None:
        if self._skills.running:
            self._skills.stop()
            return
        self._log.clear()
        if not self._skills.start(overlay=self._overlay.isChecked(), chosen=lambda: self._chosen or None):
            self._set_status("The Arena watch is running: stop it there first.", "warn")
            return
        self._set_status("Starting: reading the catalog...", "")

    def _read(self, event: Any) -> None:
        self._set_status(describe(event), "warn" if event.problem else "ok")
        self.reload()
        if event.hero_code is not None:
            self.show_hero(event.hero_code)  # the hero just read stays in view, with its skills in order

    def _said(self, top: str, bottom: str, _colour: str) -> None:
        if self._skills.running:
            self._status.setText(f"{top}  -  {bottom}")

    def _state(self, state: str) -> None:
        self._start.setText({STOPPED: "Start reading", RUNNING: "Stop", STOPPING: "Stopping..."}[state])
        self._start.setObjectName("danger" if state == RUNNING else "go")
        self._start.style().unpolish(self._start)
        self._start.style().polish(self._start)
        self._start.setEnabled(state != STOPPING)
        self._overlay.setEnabled(state == STOPPED and sys.platform == "win32")
        self._clear.setEnabled(state == STOPPED and any(r.clearable for r in self._rows))
        self._forget.setEnabled(state == STOPPED and self._which.count() > 0)
        self._sync.setEnabled(state == STOPPED and not self._sync_task.running)

    def _sync_catalog(self) -> None:
        """Bring the catalog up to date from here: the heroes released since the last sync are then known."""
        from e7ac.cli import catalog as catalog_cli

        self._sync.setEnabled(False)
        self._set_status("Syncing the catalog (politely: one request per second, cached)...", "")
        if not self._sync_task.start(lambda: catalog_cli.sync(source=None, world=None, refresh=False, offline=False)):
            self._sync.setEnabled(True)

    def _synced(self, problem: str) -> None:
        self._sync.setEnabled(not self._skills.running)
        self.context.heroes(reload=True)
        self.reload()
        self._set_status(
            f"The catalog could not be synced: {problem}" if problem else "The catalog is up to date.",
            "bad" if problem else "ok",
        )

    def _forget_reading(self) -> None:
        """Clear by hand the reading picked (or every reading of the selected hero), after asking: it is read again by
        holding the skill again."""
        code = self._selected_code()
        if code is None or self._skills.running or self._which.count() == 0:
            return
        name = self._which.currentData()
        what = "all the readings of this hero" if name is None else f"the reading of {name}"
        if QMessageBox.question(self, "Clear this reading", f"Clear {what}? Hold the skill again to read it anew.") != (
            QMessageBox.StandardButton.Yes
        ):
            return
        gone = self._store.forget(code, name)
        self.reload()
        self._set_status(
            f"Cleared {gone} reading(s): hold {'those skills' if gone != 1 else 'that skill'} again."
            if gone
            else "Nothing to clear.",
            "ok" if gone else "",
        )

    def _clear_problems(self) -> None:
        """Drop the skills that have a problem, so they can be held again (the table then shows what is missing)."""
        if self._skills.running:
            return
        gone = clear_problems(self._store)
        heroes = len({p.code for p in gone})
        self.reload()
        if gone:
            self._set_status(
                f"Cleared {len({(p.code, p.skill) for p in gone})} reading(s) of {heroes} hero(es): "
                "hold those skills again.",
                "ok",
            )
        else:
            self._set_status("Nothing to clear.", "")

    def _export(self) -> None:
        text, target = self._export_text(), skills_dir(self.context.paths.home) / "skills_export.txt"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        QGuiApplication.clipboard().setText(str(target))
        self._set_status(f"Written {target} (the path is on the clipboard): send the file.", "ok")

    def _copy_export(self) -> None:
        QGuiApplication.clipboard().setText(self._export_text())
        self._set_status("Copied: paste it in the chat.", "ok")

    def _export_text(self) -> str:
        names = {code: h.name or code for code, h in self.context.heroes().items()}
        return export_text(self._store, names)

    def _set_status(self, text: str, kind: str) -> None:
        self._status.setText(text)
        self._status.setStyleSheet(status_style(kind) if kind else "")
