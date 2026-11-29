"""Settings page: Connection, Nodes, Display & alerts, Data & storage. Changes apply immediately."""
from __future__ import annotations

import os
import time

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel, QListWidget,
    QPushButton, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .connection import card, section
from .protocol import KIND_LABEL

KEEP_CHOICES = [("Forever", 0), ("30 days", 30), ("90 days", 90), ("180 days", 180), ("1 year", 365)]


def _title(text: str, sub: str = "") -> QWidget:
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 6)
    v.setSpacing(2)
    t = QLabel(text)
    t.setObjectName("h1")
    v.addWidget(t)
    if sub:
        s = QLabel(sub)
        s.setObjectName("muted")
        s.setWordWrap(True)
        v.addWidget(s)
    return w


def _spin(v, lo, hi, suffix):
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setValue(v)
    s.setSuffix(suffix)
    s.setDecimals(1)
    return s


class NodesPage(QWidget):
    """Every node ever seen: rename, recolour, hide/unhide, delete."""

    HEADS = ["Name", "ID", "Type", "Readings", "First reading", "Last reading", "Visible"]

    def __init__(self, win):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(_title("Nodes", "Rename, recolour, hide or delete the sensor nodes the dashboard has seen. "
                                      "Hidden nodes keep recording; their red alarm alerts still show."))
        self.table = QTableWidget()
        self.table.setColumnCount(len(self.HEADS))
        self.table.setHorizontalHeaderLabels(self.HEADS)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setStretchLastSection(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.setAlternatingRowColors(True)
        self.table.doubleClicked.connect(lambda *_: self._edit())
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.edit_b = QPushButton("Edit…")
        self.hide_b = QPushButton("Hide / Show")
        self.del_b = QPushButton("Delete…")
        self.del_b.setObjectName("danger")
        for b, f in ((self.edit_b, self._edit), (self.hide_b, self._toggle), (self.del_b, self._delete)):
            b.clicked.connect(f)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.empty = QLabel("No nodes yet. They appear here as soon as the first reading arrives.")
        self.empty.setObjectName("muted")
        lay.addWidget(self.empty)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        self.refresh()

    @staticmethod
    def _fmt(ts) -> str:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "—"

    def refresh(self) -> None:
        rows = self.win.node_rows()
        self.empty.setVisible(not rows)
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            vals = [r["name"], r["node"], KIND_LABEL.get(r["kind"], r["kind"]), f"{r['count']:,}",
                    self._fmt(r["first"]), self._fmt(r["last"]), "hidden" if r["hidden"] else "yes"]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if j == 0:
                    it.setForeground(QColor(r["color"]))
                self.table.setItem(i, j, it)
        if rows:
            self.table.selectRow(0)
        for b in (self.edit_b, self.hide_b, self.del_b):
            b.setEnabled(bool(rows))

    def _node(self) -> str | None:
        r = self.table.currentRow()
        it = self.table.item(r, 1) if r >= 0 else None
        return it.text() if it else None

    def _keep(self, node) -> None:
        self.refresh()
        for r in range(self.table.rowCount()):
            if self.table.item(r, 1).text() == node:
                self.table.selectRow(r)
                break

    def _edit(self) -> None:
        n = self._node()
        if n:
            self.win.edit_node(n)
            self._keep(n)

    def _toggle(self) -> None:
        n = self._node()
        if n:
            self.win.toggle_hidden(n)
            self._keep(n)

    def _delete(self) -> None:
        n = self._node()
        if n:
            self.win.delete_node(n)
            self.refresh()


class DisplayPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(_title("Display & alerts"))
        f = QFormLayout()
        f.setLabelAlignment(Qt.AlignLeft)
        f.setHorizontalSpacing(24)
        f.setVerticalSpacing(10)
        self.today = QCheckBox("Live views show today's readings only")
        self.today.setChecked(win.today_only)
        self.today.toggled.connect(self._today)
        note = QLabel("Older days stay saved and are always available under History.")
        note.setObjectName("muted")
        f.addRow(self.today)
        f.addRow(note)
        f.addRow(section("Alerts"))
        self.warn = _spin(win.th.lfl_warn, 0.1, 100, " %LFL")
        self.alarm = _spin(win.th.lfl_alarm, 0.1, 100, " %LFL")
        self.stale = _spin(win.th.stale_s, 10, 3600, " s")
        self.beep = QCheckBox("Beep when a new alarm appears")
        self.beep.setChecked(win.beep)
        for w in (self.warn, self.alarm, self.stale):
            w.setMaximumWidth(150)
            w.valueChanged.connect(self._alerts)
        self.beep.toggled.connect(self._alerts)
        f.addRow("Propane warning at", self.warn)
        f.addRow("Propane alarm at", self.alarm)
        f.addRow("Node counts as stale after", self.stale)
        f.addRow(self.beep)
        v.addLayout(f)
        v.addStretch(1)

    def _today(self, on: bool) -> None:
        self.win.set_today_only(on)
        self.win.tick()

    def _alerts(self, *_):
        w = self.win
        w.th.lfl_warn = self.warn.value()
        w.th.lfl_alarm = max(self.alarm.value(), w.th.lfl_warn)
        w.th.stale_s = self.stale.value()
        w.beep = self.beep.isChecked()
        w.detail_key = None
        w.tick()


class StoragePage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(_title("Data & storage", "Every reading is saved to a local database the moment it arrives, tagged by node."))
        f = QFormLayout()
        f.setHorizontalSpacing(24)
        f.setVerticalSpacing(10)
        self.keep = QComboBox()
        for label, days in KEEP_CHOICES:
            self.keep.addItem(label, days)
        self.keep.setCurrentIndex(max(self.keep.findData(win.keep_days), 0))
        self.keep.currentIndexChanged.connect(lambda *_: win.set_retention(int(self.keep.currentData())))
        self.keep.setMaximumWidth(150)
        f.addRow("Keep stored readings", self.keep)
        path = QLabel(win.store.path)
        path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        path.setWordWrap(True)
        open_btn = QPushButton("Open folder")
        open_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(win.store.path))))
        row = QHBoxLayout()
        row.addWidget(path, 1)
        row.addWidget(open_btn)
        f.addRow("Database", row)
        v.addLayout(f)
        v.addWidget(section("Import / export"))
        r = QHBoxLayout()
        imp = QPushButton("Import meshy.py readings.csv…")
        imp.clicked.connect(win.import_csv)
        exp = QPushButton("Export selected node (CSV)…")
        exp.clicked.connect(win.export_csv)
        r.addWidget(imp)
        r.addWidget(exp)
        r.addStretch(1)
        v.addLayout(r)
        v.addStretch(1)


class SettingsPage(QWidget):
    SECTIONS = ["Connection", "Nodes", "Display & alerts", "Data & storage"]

    def __init__(self, win, conn_page):
        super().__init__()
        self.win = win
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)
        self.nav = QListWidget()
        self.nav.setObjectName("settingsnav")
        self.nav.setFixedWidth(190)
        self.nav.addItems(self.SECTIONS)
        lay.addWidget(self.nav)
        self.stack = QStackedWidget()
        self.nodes = NodesPage(win)
        self.display = DisplayPage(win)
        self.storage = StoragePage(win)
        for w in (conn_page, self.nodes, self.display, self.storage):
            host = QWidget()
            hv = QVBoxLayout(host)
            hv.setContentsMargins(0, 0, 0, 0)
            if w is conn_page:
                hv.addWidget(w)
            else:
                c = card()
                cv = QVBoxLayout(c)
                cv.setContentsMargins(20, 16, 20, 16)
                cv.addWidget(w)
                hv.addWidget(c)
            self.stack.addWidget(host)
        lay.addWidget(self.stack, 1)
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)

    def show_section(self, i: int) -> None:
        self.nav.setCurrentRow(i)
