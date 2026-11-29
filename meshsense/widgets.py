from __future__ import annotations

import time

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from . import theme
from .protocol import KIND_LABEL, METRICS, PLOTS, Reading, Thresholds, fmt


def repolish(w: QWidget) -> None:
    w.style().unpolish(w)
    w.style().polish(w)


def ago(seconds: float) -> str:
    s = int(max(0, seconds))
    if s < 90:
        return f"{s}s ago"
    if s < 5400:
        return f"{s // 60}m ago"
    if s < 172800:
        return f"{s // 3600}h ago"
    return f"{s // 86400}d ago"


def style_plot(p: pg.PlotItem, title: str, unit: str) -> None:
    p.setTitle(f"<span style='color:{theme.MUTED};font-size:11pt'>{title}</span>")
    p.showGrid(x=True, y=True, alpha=0.12)
    p.setLabel("left", unit)
    p.setMenuEnabled(False)
    for ax in ("left", "bottom"):
        p.getAxis(ax).setPen(pg.mkPen(theme.BORDER))
        p.getAxis(ax).setTextPen(pg.mkPen(theme.MUTED))


def set_curve(c: pg.PlotDataItem, x, y) -> None:
    c.setData(x, y, connect="finite")
    single = len(x) == 1
    c.setSymbol("o" if single else None)
    if single:
        c.setSymbolSize(6)
        c.setSymbolBrush(c.opts["pen"].color())


def apply_xrange(first: pg.PlotItem | None, lo, hi) -> None:
    if first is None:
        return
    if lo is None:
        first.enableAutoRange(axis="x")
    else:
        first.setXRange(lo, hi, padding=0.01)


class MetricTile(QFrame):
    def __init__(self, key: str):
        super().__init__()
        self.key = key
        self.setObjectName("tile")
        self.setProperty("sev", -1)
        m = METRICS.get(key)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(0)
        title = QLabel((m.label if m else key).upper())
        title.setObjectName("section")
        row = QHBoxLayout()
        row.setSpacing(6)
        self.value = QLabel("—")
        self.value.setObjectName("tileValue")
        self.unit = QLabel(m.unit if m else "")
        self.unit.setObjectName("muted")
        self.unit.setAlignment(Qt.AlignBottom)
        row.addWidget(self.value)
        row.addWidget(self.unit)
        row.addStretch(1)
        lay.addWidget(title)
        lay.addLayout(row)

    def set_value(self, v: float | None, sev: int) -> None:
        self.value.setText("—" if v is None else fmt(self.key, v))
        if self.property("sev") != sev:
            self.setProperty("sev", sev)
            repolish(self)


class LflBar(QWidget):
    """Horizontal gauge: green / amber / red zones with a marker at the current %LFL."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(64)
        self.value: float | None = None
        self.th = Thresholds()

    def set_state(self, v: float | None, th: Thresholds) -> None:
        self.value, self.th = v, th
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        th = self.th
        vmax = max(th.lfl_alarm * 2.0, 40.0)
        r = QRectF(4, 24, self.width() - 8, 16)

        def x(val):
            return r.left() + r.width() * min(max(val / vmax, 0), 1)

        zones = [(0, th.lfl_warn, theme.OK), (th.lfl_warn, th.lfl_alarm, theme.WARN), (th.lfl_alarm, vmax, theme.BAD)]
        for a, b, col in zones:
            c = QColor(col)
            c.setAlpha(70)
            p.fillRect(QRectF(x(a), r.top(), x(b) - x(a), r.height()), c)
        if self.value is not None:
            for a, b, col in zones:
                hi = min(self.value, b)
                if hi > a:
                    p.fillRect(QRectF(x(a), r.top(), x(hi) - x(a), r.height()), QColor(col))
            mx = x(self.value)
            p.setPen(QPen(QColor(theme.TEXT), 2))
            p.drawLine(int(mx), int(r.top() - 5), int(mx), int(r.bottom() + 5))
        p.setPen(QColor(theme.MUTED))
        f = QFont(self.font())
        f.setPointSize(8)
        p.setFont(f)
        for val in (0, th.lfl_warn, th.lfl_alarm, vmax):
            p.drawText(QRectF(x(val) - 25, r.bottom() + 6, 50, 14), Qt.AlignCenter, f"{val:g}")
        p.drawText(QRectF(4, 2, 200, 16), Qt.AlignLeft, "%LFL")


class NodeCard(QFrame):
    clicked = Signal(str)
    menu_requested = Signal(str, object)

    def __init__(self, node: str):
        super().__init__()
        self.node = node
        self.compact = False
        self.setObjectName("card")
        self.setProperty("selected", False)
        self.setCursor(Qt.PointingHandCursor)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(12, 10, 12, 10)
        self.lay.setSpacing(2)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.dot = QLabel("●")
        self.chip = QLabel("■")
        self.name = QLabel(node)
        self.name.setStyleSheet("font-weight:600; font-size:14px;")
        self.age = QLabel("")
        self.age.setObjectName("muted")
        for w in (self.dot, self.chip):
            top.addWidget(w)
        top.addWidget(self.name, 1)
        top.addWidget(self.age)
        self.kind = QLabel("")
        self.kind.setObjectName("muted")
        self.headline = QLabel("")
        self.headline.setStyleSheet("font-size:16px;")
        self.lay.addLayout(top)
        self.lay.addWidget(self.kind)
        self.lay.addWidget(self.headline)
        self._title = node
        self._color = theme.ACCENT

    def _style_name(self) -> None:
        if self.compact:
            self.name.setStyleSheet(f"font-weight:600; font-size:11px; color:{self._color};")
        else:
            self.name.setStyleSheet("font-weight:600; font-size:14px;")

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit(self.node)

    def contextMenuEvent(self, e):
        self.menu_requested.emit(self.node, e.globalPos())

    def set_selected(self, sel: bool) -> None:
        self.setProperty("selected", sel)
        repolish(self)

    def set_compact(self, c: bool) -> None:
        self.compact = c
        for w in (self.kind, self.headline, self.age, self.chip):
            w.setVisible(not c)
        m = 8 if c else 12
        self.lay.setContentsMargins(m, 8 if c else 10, m, 8 if c else 10)
        self.name.setText(self.node if c else self._title)
        self._style_name()

    def refresh(self, r: Reading, title: str, state: str, sev: int, color: str) -> None:
        self._title = title
        self._color = color
        self.name.setText(self.node if self.compact else title)
        self._style_name()
        self.kind.setText(KIND_LABEL.get(r.kind, r.kind))
        col = {"live": theme.OK, "stale": theme.WARN, "history": theme.IDLE}[state]
        if sev == 2:
            col = theme.BAD
        self.dot.setStyleSheet(f"color:{col};")
        self.chip.setStyleSheet(f"color:{color};")
        self.age.setText(ago(time.time() - r.ts))
        v = r.values
        if r.kind == "propane" and "lfl" in v:
            head = f"{v['lfl']:.2f} %LFL"
        elif r.kind == "air_quality" and "co2" in v:
            head = f"{v['co2']:.0f} ppm · PM2.5 {v.get('pm25', 0):.1f}"
        elif "temp" in v:
            head = f"{v['temp']:.1f} °C · {v.get('hum', 0):.0f} %"
        else:
            head = ""
        self.headline.setText(head)
        self.setToolTip(f"{title}\n{KIND_LABEL.get(r.kind, r.kind)}\n{head}\n{ago(time.time() - r.ts)}")


class LegendBar(QWidget):
    """One shared legend for a whole figure: coloured chip + node name."""

    def __init__(self):
        super().__init__()
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(4, 0, 4, 0)
        self.lay.setSpacing(16)

    def set_items(self, items: list[tuple[str, str]]) -> None:
        while self.lay.count():
            w = self.lay.takeAt(0).widget()  # spacer items have no widget
            if w:
                w.setParent(None)
                w.deleteLater()
        for name, color in items:
            lab = QLabel(f"<span style='color:{color}'>■</span>&nbsp; {name}")
            self.lay.addWidget(lab)
        self.lay.addStretch(1)


class PlotPanel(pg.GraphicsLayoutWidget):
    """Plots for a single node (all of its parameters)."""

    def __init__(self):
        super().__init__()
        self.setBackground(theme.BG)
        self.kind: str | None = None
        self.plots: list[tuple[pg.PlotItem, dict[str, pg.PlotDataItem]]] = []

    def build(self, kind: str, th: Thresholds, color: str = theme.ACCENT) -> None:
        self.clear()
        self.plots = []
        self.kind = kind
        first = None
        for i, (title, unit, keys) in enumerate(PLOTS.get(kind, [])):
            p = self.addPlot(row=i // 2, col=i % 2, axisItems={"bottom": pg.DateAxisItem()})
            style_plot(p, title, unit)
            if len(keys) > 1:
                p.addLegend(offset=(8, 4), labelTextColor=theme.MUTED, brush=pg.mkBrush(theme.PANEL + "cc"), pen=None)
            curves = {}
            for j, k in enumerate(keys):
                col = theme.SERIES[j % len(theme.SERIES)] if len(keys) > 1 else color
                curves[k] = p.plot(pen=pg.mkPen(col, width=2), name=METRICS[k].label if k in METRICS else k, connect="finite")
            if "lfl" in keys:
                for val, col in ((th.lfl_warn, theme.WARN), (th.lfl_alarm, theme.BAD)):
                    p.addItem(pg.InfiniteLine(pos=val, angle=0, pen=pg.mkPen(col, width=1, style=Qt.DashLine)))
            if first is None:
                first = p
            else:
                p.setXLink(first)
            self.plots.append((p, curves))

    def update_data(self, bank, node: str, lo, hi) -> None:
        for _, curves in self.plots:
            for k, c in curves.items():
                x, y = bank.get(node, k, lo, hi)
                set_curve(c, x, y)
        if self.plots:
            apply_xrange(self.plots[0][0], lo, hi)
            for p, _ in self.plots:
                p.enableAutoRange(axis="y")


class ParamGrid(pg.GraphicsLayoutWidget):
    """One plot per parameter, one line per node."""

    def __init__(self):
        super().__init__()
        self.setBackground(theme.BG)
        self._plots: list[pg.PlotItem] = []
        self._curves: dict[tuple[str, str], pg.PlotDataItem] = {}

    def rebuild(self, params: list[str], nodes: list[str], colors: dict[str, str], cols: int, th: Thresholds) -> None:
        self.clear()
        self._plots, self._curves = [], {}
        cols = max(1, cols)
        first = None
        for i, prm in enumerate(params):
            m = METRICS[prm]
            p = self.addPlot(row=i // cols, col=i % cols, axisItems={"bottom": pg.DateAxisItem()})
            style_plot(p, m.label, m.unit or "index")
            for n in nodes:
                self._curves[(prm, n)] = p.plot(pen=pg.mkPen(colors.get(n, theme.ACCENT), width=2), connect="finite")
            if prm == "lfl":
                for val, col in ((th.lfl_warn, theme.WARN), (th.lfl_alarm, theme.BAD)):
                    p.addItem(pg.InfiniteLine(pos=val, angle=0, pen=pg.mkPen(col, width=1, style=Qt.DashLine)))
            if first is None:
                first = p
            else:
                p.setXLink(first)
            self._plots.append(p)

    def update_data(self, bank, lo, hi) -> None:
        for (prm, n), c in self._curves.items():
            x, y = bank.get(n, prm, lo, hi)
            set_curve(c, x, y)
        if self._plots:
            apply_xrange(self._plots[0], lo, hi)
            for p in self._plots:
                p.enableAutoRange(axis="y")
