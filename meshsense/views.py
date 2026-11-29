"""Multi-node views: Compare (one plot per parameter, a line per node), Slideshow, History."""
from __future__ import annotations

import time
from datetime import datetime, timedelta

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSizePolicy,
    QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .data import SeriesBank
from .protocol import METRICS, PARAM_ORDER
from .widgets import LegendBar, ParamGrid


def params_for(bank: SeriesBank, nodes: list[str]) -> list[str]:
    return [p for p in PARAM_ORDER if any(bank.has(n, p) for n in nodes)]


def auto_cols(n: int) -> int:
    return 1 if n <= 1 else 2 if n <= 4 else 3


class CompareView(QWidget):
    """Every parameter gets one plot; every node measuring it gets one line."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.legend = LegendBar()
        self.grid = ParamGrid()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.legend)
        lay.addWidget(self.grid, 1)
        self._sig = None

    def refresh(self) -> None:
        c = self.ctx
        nodes = c.visible_nodes()
        params = params_for(c.bank, nodes)
        sig = (tuple(nodes), tuple(params), c.th.lfl_warn, c.th.lfl_alarm, tuple(c.node_color(n) for n in nodes))
        if sig != self._sig:
            self._sig = sig
            self.legend.set_items([(c.node_name(n), c.node_color(n)) for n in nodes])
            self.grid.rebuild(params, nodes, {n: c.node_color(n) for n in nodes}, auto_cols(len(params)), c.th)
        lo, hi = c.bounds()
        self.grid.update_data(c.bank, lo, hi)


class SlideshowView(QWidget):
    """Pages through the parameter plots; rows x cols plots per page, auto-advancing."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        s = ctx.settings
        self.page = 0
        self._sig = None
        self.rows = QSpinBox(); self.rows.setRange(1, 4); self.rows.setValue(int(s.value("ss_rows", 2)))
        self.cols = QSpinBox(); self.cols.setRange(1, 4); self.cols.setValue(int(s.value("ss_cols", 2)))
        self.secs = QSpinBox(); self.secs.setRange(2, 300); self.secs.setSuffix(" s"); self.secs.setValue(int(s.value("ss_secs", 8)))
        self.prev = QPushButton("◀"); self.next = QPushButton("▶")
        self.play = QPushButton("Pause"); self.play.setCheckable(True); self.play.setChecked(True)
        self.play.toggled.connect(lambda on: self.play.setText("Pause" if on else "Play"))
        self.page_lbl = QLabel(""); self.page_lbl.setObjectName("muted")
        self.controls = QWidget()
        bar = QHBoxLayout(self.controls)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(8)
        for text, w in (("Grid", None), ("rows", self.rows), ("cols", self.cols), ("Every", None), ("", self.secs)):
            if w is None:
                lab = QLabel(text); lab.setObjectName("muted"); bar.addWidget(lab)
            elif text:
                bar.addWidget(w); lab = QLabel(text); lab.setObjectName("muted"); bar.addWidget(lab)
            else:
                bar.addWidget(w)
        bar.addSpacing(12)
        for w in (self.prev, self.play, self.next, self.page_lbl):
            bar.addWidget(w)
        bar.addStretch(1)
        self.legend = LegendBar()
        self.grid = ParamGrid()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.controls)
        lay.addWidget(self.legend)
        lay.addWidget(self.grid, 1)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._auto_advance)
        self.timer.start(self.secs.value() * 1000)
        self.secs.valueChanged.connect(lambda v: (self.timer.start(v * 1000), self._save()))
        self.rows.valueChanged.connect(lambda _: (self._reset_page(), self._save()))
        self.cols.valueChanged.connect(lambda _: (self._reset_page(), self._save()))
        self.prev.clicked.connect(lambda: self._step(-1, restart=True))
        self.next.clicked.connect(lambda: self._step(1, restart=True))

    def _save(self) -> None:
        s = self.ctx.settings
        s.setValue("ss_rows", self.rows.value()); s.setValue("ss_cols", self.cols.value()); s.setValue("ss_secs", self.secs.value())

    def _reset_page(self) -> None:
        self.page = 0
        self.refresh()

    def _pages(self) -> list[list[str]]:
        params = params_for(self.ctx.bank, self.ctx.visible_nodes())
        n = self.rows.value() * self.cols.value()
        return [params[i:i + n] for i in range(0, len(params), n)] or [[]]

    def _step(self, d: int, restart: bool = False) -> None:
        self.page = (self.page + d) % len(self._pages())
        if restart:
            self.timer.start(self.secs.value() * 1000)
        self.refresh()

    def _auto_advance(self) -> None:
        if self.play.isChecked() and self.isVisible():
            self._step(1)

    def refresh(self) -> None:
        c = self.ctx
        nodes = c.visible_nodes()
        pages = self._pages()
        self.page %= len(pages)
        page = pages[self.page]
        sig = (tuple(nodes), tuple(page), self.cols.value(), c.th.lfl_warn, c.th.lfl_alarm,
               tuple(c.node_color(n) for n in nodes))
        if sig != self._sig:
            self._sig = sig
            self.legend.set_items([(c.node_name(n), c.node_color(n)) for n in nodes])
            self.grid.rebuild(page, nodes, {n: c.node_color(n) for n in nodes}, self.cols.value(), c.th)
        names = ", ".join(METRICS[p].label for p in page)
        self.page_lbl.setText(f"Page {self.page + 1}/{len(pages)} · {names}")
        lo, hi = c.bounds()
        self.grid.update_data(c.bank, lo, hi)


class NumItem(QTableWidgetItem):
    """Table cell that sorts numerically when it carries a number."""

    def __lt__(self, other):
        a, b = self.data(Qt.UserRole), other.data(Qt.UserRole)
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return a < b
        return self.text() < other.text()


def _cell(text: str, num=None, tip: str | None = None) -> NumItem:
    it = NumItem(text)
    if num is not None:
        it.setData(Qt.UserRole, num)
    if tip:
        it.setToolTip(tip)
    it.setFlags(it.flags() & ~Qt.ItemIsEditable)
    return it


SUMMARY_PARAMS = ["co2", "pm25", "pm10", "pm1", "pm4", "voc", "nox", "temp", "hum", "lfl"]
RAW_LIMIT = 5000


class HistoryView(QWidget):
    """Browse everything that was stored: Year > Month > Day tree, plots, and a sortable table."""

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.range = (0.0, None)
        self.node_filter: str | None = None

        self.node_box = QComboBox(); self.node_box.setMinimumWidth(180)
        self.group_box = QComboBox(); self.group_box.addItems(["Hour", "Day", "Month"]); self.group_box.setCurrentText("Day")
        self.mode_box = QComboBox(); self.mode_box.addItems(["Summary (averages)", "Raw readings"])
        reload_btn = QPushButton("Refresh"); reload_btn.clicked.connect(self.reload)
        export_btn = QPushButton("Export selection…"); export_btn.clicked.connect(self.export)
        top = QHBoxLayout(); top.setSpacing(8)
        for text, w in (("Node", self.node_box), ("Group by", self.group_box), ("Table", self.mode_box)):
            lab = QLabel(text); lab.setObjectName("muted"); top.addWidget(lab); top.addWidget(w)
        top.addStretch(1)
        top.addWidget(reload_btn); top.addWidget(export_btn)

        self.tree = QTreeWidget(); self.tree.setHeaderLabels(["Period", "Readings"]); self.tree.setMinimumWidth(270)
        self.tree.setColumnWidth(0, 160)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.legend = LegendBar()
        self.grid = ParamGrid()
        self.table = QTableWidget(); self.table.setAlternatingRowColors(True); self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows); self.table.verticalHeader().hide()
        self.caption = QLabel(""); self.caption.setObjectName("muted")

        plots = QWidget(); pl = QVBoxLayout(plots); pl.setContentsMargins(0, 0, 0, 0)
        pl.addWidget(self.legend); pl.addWidget(self.grid, 1)
        tab = QWidget(); tl = QVBoxLayout(tab); tl.setContentsMargins(0, 0, 0, 0); tl.addWidget(self.caption); tl.addWidget(self.table, 1)
        right = QSplitter(Qt.Vertical); right.addWidget(plots); right.addWidget(tab); right.setSizes([420, 260])
        main = QSplitter(Qt.Horizontal); main.addWidget(self.tree); main.addWidget(right); main.setSizes([260, 1000])
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(8)
        lay.addLayout(top); lay.addWidget(main, 1)

        self.node_box.currentIndexChanged.connect(self._node_changed)
        self.group_box.currentIndexChanged.connect(lambda _: self.show_range())
        self.mode_box.currentIndexChanged.connect(lambda _: self.show_range())
        self.tree.itemSelectionChanged.connect(self._tree_selected)

    # ---- data selection
    def reload(self) -> None:
        c = self.ctx
        keep = self.node_box.currentData()
        self.node_box.blockSignals(True)
        self.node_box.clear()
        self.node_box.addItem("All nodes", None)
        for n in sorted(c.store.node_stats()):
            self.node_box.addItem(c.node_name(n) if c.node_name(n) == n else f"{c.node_name(n)} ({n})", n)
        i = self.node_box.findData(keep)
        self.node_box.setCurrentIndex(max(i, 0))
        self.node_box.blockSignals(False)
        self.node_filter = self.node_box.currentData()
        self._build_tree()

    def _node_changed(self) -> None:
        self.node_filter = self.node_box.currentData()
        self._build_tree()

    def _build_tree(self) -> None:
        days = self.ctx.store.day_counts(self.node_filter)
        self.tree.blockSignals(True)
        self.tree.clear()
        total = sum(c for _, c in days)
        root = QTreeWidgetItem(self.tree, ["All time", f"{total:,}"])
        root.setData(0, Qt.UserRole, (0.0, None))
        years: dict[str, QTreeWidgetItem] = {}
        months: dict[str, QTreeWidgetItem] = {}
        ycount: dict[str, int] = {}
        mcount: dict[str, int] = {}
        newest = None
        for d, cnt in reversed(days):  # newest first
            y, m = d[:4], d[:7]
            dt = datetime.strptime(d, "%Y-%m-%d")
            if y not in years:
                years[y] = QTreeWidgetItem(self.tree, [y, ""])
                a = datetime(int(y), 1, 1)
                years[y].setData(0, Qt.UserRole, (a.timestamp(), datetime(int(y) + 1, 1, 1).timestamp()))
            if m not in months:
                months[m] = QTreeWidgetItem(years[y], [dt.strftime("%B %Y"), ""])
                a = datetime(dt.year, dt.month, 1)
                b = datetime(dt.year + (dt.month == 12), dt.month % 12 + 1, 1)
                months[m].setData(0, Qt.UserRole, (a.timestamp(), b.timestamp()))
            it = QTreeWidgetItem(months[m], [dt.strftime("%a %d %b"), f"{cnt:,}"])
            it.setData(0, Qt.UserRole, (dt.timestamp(), (dt + timedelta(days=1)).timestamp()))
            newest = newest or it
            ycount[y] = ycount.get(y, 0) + cnt
            mcount[m] = mcount.get(m, 0) + cnt
        for y, it in years.items():
            it.setText(1, f"{ycount[y]:,}")
        for m, it in months.items():
            it.setText(1, f"{mcount[m]:,}")
        for it in list(years.values())[:1] + list(months.values())[:1]:
            it.setExpanded(True)
        self.tree.blockSignals(False)
        target = newest or root
        self.tree.setCurrentItem(target)
        self._tree_selected()

    def _tree_selected(self) -> None:
        items = self.tree.selectedItems()
        if items:
            self.range = items[0].data(0, Qt.UserRole)
            self.show_range()

    # ---- display
    def _readings(self):
        a, b = self.range
        return self.ctx.store.history(a, b, self.node_filter)

    def show_range(self) -> None:
        c = self.ctx
        a, b = self.range
        rs = self._readings()
        bank = SeriesBank()
        for r in rs:
            bank.add(r)
        nodes = sorted({r.node for r in rs})
        params = params_for(bank, nodes)
        colors = {n: c.node_color(n) for n in nodes}
        self.legend.set_items([(c.node_name(n), colors[n]) for n in nodes])
        self.grid.rebuild(params, nodes, colors, auto_cols(len(params)), c.th)
        lo = a if b is not None else None
        hi = min(b, time.time() + 60) if b is not None else None
        self.grid.update_data(bank, lo, hi)
        if self.mode_box.currentIndex() == 0:
            self._summary(rs, params)
        else:
            self._raw(rs, params)

    def _summary(self, rs, params) -> None:
        fmt = {"Hour": "%Y-%m-%d %H:00", "Day": "%Y-%m-%d", "Month": "%Y-%m"}[self.group_box.currentText()]
        agg: dict[tuple[str, str], dict] = {}
        for r in rs:
            key = (time.strftime(fmt, time.localtime(r.ts)), r.node)
            g = agg.setdefault(key, {"n": 0})
            g["n"] += 1
            for k, v in r.values.items():
                s = g.setdefault(k, [0.0, 0, v, v])
                s[0] += v; s[1] += 1; s[2] = min(s[2], v); s[3] = max(s[3], v)
        cols = [p for p in SUMMARY_PARAMS if p in params]
        heads = ["Period", "Node", "Samples"] + [f"{METRICS[p].label} {METRICS[p].unit}".strip() for p in cols]
        if "lfl" in cols:
            heads.append("Propane peak %LFL")
        self._fill(heads, len(agg))
        self.table.setSortingEnabled(False)
        for row, ((per, node), g) in enumerate(sorted(agg.items(), reverse=True)):
            vals = [_cell(per), _cell(self.ctx.node_name(node), tip=node), _cell(f"{g['n']:,}", g["n"])]
            for p in cols:
                if p in g:
                    s = g[p]; avg = s[0] / s[1]
                    vals.append(_cell(f"{avg:.{METRICS[p].decimals}f}", avg, f"min {s[2]:.2f} · max {s[3]:.2f}"))
                else:
                    vals.append(_cell("—"))
            if "lfl" in cols:
                vals.append(_cell(f"{g['lfl'][3]:.2f}", g["lfl"][3]) if "lfl" in g else _cell("—"))
            for col, it in enumerate(vals):
                self.table.setItem(row, col, it)
        self.table.setSortingEnabled(True)
        self.caption.setText(f"{len(rs):,} readings in selection · {len(agg)} rows (click a header to sort)")

    def _raw(self, rs, params) -> None:
        cols = [p for p in SUMMARY_PARAMS if p in params]
        heads = ["Time", "Node", "Kind"] + [f"{METRICS[p].label} {METRICS[p].unit}".strip() for p in cols]
        shown = rs[::-1][:RAW_LIMIT]
        self._fill(heads, len(shown))
        self.table.setSortingEnabled(False)
        for row, r in enumerate(shown):
            vals = [_cell(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r.ts)), r.ts),
                    _cell(self.ctx.node_name(r.node), tip=r.node), _cell(r.kind)]
            for p in cols:
                vals.append(_cell(f"{r.values[p]:.{METRICS[p].decimals}f}", r.values[p]) if p in r.values else _cell("—"))
            for col, it in enumerate(vals):
                self.table.setItem(row, col, it)
        self.table.setSortingEnabled(True)
        extra = f" (newest {RAW_LIMIT:,} shown; export for all)" if len(rs) > RAW_LIMIT else ""
        self.caption.setText(f"{len(rs):,} readings in selection{extra}")

    def _fill(self, heads: list[str], rows: int) -> None:
        self.table.clear()
        self.table.setColumnCount(len(heads))
        self.table.setRowCount(rows)
        self.table.setHorizontalHeaderLabels(heads)
        self.table.horizontalHeader().setStretchLastSection(True)

    def export(self) -> None:
        a, b = self.range
        path, _ = QFileDialog.getSaveFileName(self, "Export selection", "readings.csv", "CSV (*.csv)")
        if not path:
            return
        n = self.ctx.store.export_csv(self.node_filter, path, a, b)
        QMessageBox.information(self, "Export", f"Wrote {n:,} readings to\n{path}")
