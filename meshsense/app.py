from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from datetime import date, datetime

import pyqtgraph as pg
from PySide6.QtCore import QSettings, QStandardPaths, QUrl, Qt, QTimer, Signal
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QComboBox, QDockWidget, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy,
    QStackedWidget, QToolBar, QVBoxLayout, QWidget,
)

from . import theme
from .data import SeriesBank
from .connection import ConnectionPage
from .dialogs import NodeEditDialog
from .settings import SettingsPage
from .link import DemoSource, MeshLink
from .protocol import KIND_LABEL, METRICS, TILE_KEYS, Reading, Thresholds, fmt, parse_meshy_csv, severity
from .store import Store
from .views import CompareView, HistoryView, SlideshowView
from .widgets import LflBar, MetricTile, NodeCard, PlotPanel, ago, repolish

VIEWS = ["Node", "Compare", "Slideshow"]
PAGES = ["Live", "History", "Settings"]
RANGES = [("5 min", 300), ("1 h", 3600), ("6 h", 6 * 3600), ("24 h", 86400), ("Today", "today"), ("All", None)]
LIVE_DAYS = 7           # how much stored history the live views load when "today only" is off
GAP_NOTICE_S = 300      # log a note when a node was silent this long
SIDE_W, SIDE_W_COMPACT = 290, 84


def clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w:
            w.setParent(None)
            w.deleteLater()


def seg_button(text: str) -> QPushButton:
    b = QPushButton(text)
    b.setCheckable(True)
    b.setProperty("seg", True)
    return b


def dur(seconds: float) -> str:
    s = int(seconds)
    h, m = divmod(s // 60, 60)
    return f"{h}h {m:02d}m" if h else f"{m}m {s % 60:02d}s"


class MainWindow(QMainWindow):
    def __init__(self, db_path: str | None = None):
        super().__init__()
        self.setWindowTitle("MeshSense — LoRa sensor dashboard")
        self.resize(1440, 900)
        self.settings = QSettings("meshsense", "dashboard")
        S = self.settings
        self.th = Thresholds(float(S.value("lfl_warn", 10.0)), float(S.value("lfl_alarm", 20.0)), float(S.value("stale_s", 100.0)))
        self.today_only = S.value("today_only", False, type=bool)
        self.keep_days = int(S.value("keep_days", 0))
        if db_path is None:
            d = QStandardPaths.writableLocation(QStandardPaths.AppDataLocation)
            os.makedirs(d, exist_ok=True)
            db_path = os.path.join(d, "readings.db")
        self.store = Store(db_path, self.keep_days)

        self.bank = SeriesBank()
        self.latest: dict[str, Reading] = {}
        self.meta: dict[str, dict] = self.store.load_meta()
        self.demo_nodes: set[str] = set()
        self.live_nodes: set[str] = set()
        self.node_info: dict[int, dict] = {}
        self.cards: dict[str, NodeCard] = {}
        self.selected: str | None = None
        self.window_s = RANGES[min(int(S.value("range_idx", 2)), len(RANGES) - 1)][1]
        self.active_alerts: dict = {}
        self.tiles: dict[str, MetricTile] = {}
        self.detail_key: tuple | None = None
        self.fs = False
        self.beep = S.value("alarm_beep", True, type=bool)
        self.link_state = ("idle", "")
        self.sidebar_collapsed = S.value("sidebar_collapsed", False, type=bool)
        self._day = date.today()

        self.mesh, self.demo = MeshLink(), DemoSource()
        self.source = None
        for s in (self.mesh, self.demo):
            s.reading.connect(self.ingest)
            s.status.connect(lambda st, msg, src=s: self.on_status(src, st, msg))
            s.message.connect(self.log)

        self._build_ui()
        self._shortcuts()
        self._reload_live()
        self.set_sidebar(self.sidebar_collapsed)
        self.set_view(min(int(S.value("view", 0)), 2))
        self.set_page(0)
        self.conn_page.apply_link_options()

        self.tick_timer = QTimer(self)
        self.tick_timer.timeout.connect(self.tick)
        self.tick_timer.start(1000)
        self.nodes_timer = QTimer(self)
        self.nodes_timer.timeout.connect(self.poll_nodes)
        self.nodes_timer.start(10000)
        self.tick()

    # ================================================================ UI build
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        col = QVBoxLayout(root)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)

        # ---- top bar: brand, page navigation, connection status chip, fullscreen
        self.topbar = QFrame()
        self.topbar.setObjectName("topbar")
        tl = QHBoxLayout(self.topbar)
        tl.setContentsMargins(16, 8, 16, 8)
        tl.setSpacing(6)
        brand = QLabel("MeshSense")
        brand.setObjectName("brand")
        tl.addWidget(brand)
        tl.addSpacing(20)
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        for i, name in enumerate(PAGES):
            b = QPushButton(name)
            b.setCheckable(True)
            b.setProperty("nav", True)
            b.clicked.connect(lambda _=False, i=i: self.set_page(i))
            self.nav_group.addButton(b, i)
            tl.addWidget(b)
        tl.addStretch(1)
        self.chip = QPushButton("Not connected")
        self.chip.setObjectName("chip")
        self.chip.setProperty("state", "idle")
        self.chip.setToolTip("Connection status. Click to open the connection settings.")
        self.chip.clicked.connect(self.open_connection)
        tl.addWidget(self.chip)
        self.fs_btn = QPushButton("⛶")
        self.fs_btn.setToolTip("Fullscreen, plots only (F11). Esc exits.")
        self.fs_btn.setFixedWidth(38)
        self.fs_btn.clicked.connect(lambda: self.set_fullscreen(True))
        tl.addWidget(self.fs_btn)
        col.addWidget(self.topbar)

        body = QWidget()
        self.outer = QVBoxLayout(body)
        self.outer.setContentsMargins(14, 12, 14, 14)
        self.outer.setSpacing(10)
        col.addWidget(body, 1)

        self.banner = QFrame()
        self.banner.setObjectName("banner")
        bl = QHBoxLayout(self.banner)
        self.banner_text = QLabel("")
        self.banner_text.setWordWrap(True)
        self.banner_text.setStyleSheet("font-weight:600;")
        bl.addWidget(self.banner_text)
        self.banner.hide()
        self.outer.addWidget(self.banner)

        self.pages = QStackedWidget()
        self.outer.addWidget(self.pages, 1)
        live = QWidget()
        outer = QHBoxLayout(live)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(14)
        self.pages.addWidget(live)

        # ---- sidebar (collapsible)
        self.side = QFrame()
        sv = QVBoxLayout(self.side)
        sv.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        self.side_title = QLabel("NODES")
        self.side_title.setObjectName("section")
        self.collapse_btn = QPushButton("«")
        self.collapse_btn.setProperty("flat", True)
        self.collapse_btn.setToolTip("Collapse sidebar (Ctrl+B)")
        self.collapse_btn.clicked.connect(lambda: self.set_sidebar(not self.sidebar_collapsed))
        head.addWidget(self.side_title, 1)
        head.addWidget(self.collapse_btn)
        sv.addLayout(head)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        holder = QWidget()
        holder.setStyleSheet("background: transparent;")
        self.card_layout = QVBoxLayout(holder)
        self.card_layout.setContentsMargins(0, 0, 6, 0)
        self.card_layout.setSpacing(8)
        self.card_layout.addStretch(1)
        self.scroll.setWidget(holder)
        sv.addWidget(self.scroll, 1)
        outer.addWidget(self.side)

        # ---- right side
        right = QVBoxLayout()
        right.setSpacing(10)
        outer.addLayout(right, 1)

        self.vbar_w = QWidget()
        vbar = QHBoxLayout(self.vbar_w)
        vbar.setContentsMargins(0, 0, 0, 0)
        vbar.setSpacing(0)
        self.view_group = QButtonGroup(self)
        self.view_group.setExclusive(True)
        for i, name in enumerate(VIEWS):
            b = seg_button(name if name != "Node" else "Node view")
            b.clicked.connect(lambda _=False, i=i: self.set_view(i))
            self.view_group.addButton(b, i)
            vbar.addWidget(b)
        vbar.addStretch(1)
        self.today_lbl = QLabel("Showing today only")
        self.today_lbl.setObjectName("muted")
        vbar.addWidget(self.today_lbl)
        vbar.addSpacing(10)
        self.range_box = QWidget()
        rl = QHBoxLayout(self.range_box)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        self.range_group = QButtonGroup(self)
        for i, (name, secs) in enumerate(RANGES):
            b = seg_button(name)
            b.setChecked(secs == self.window_s)
            b.clicked.connect(lambda _=False, i=i: self.set_range(i))
            self.range_group.addButton(b, i)
            rl.addWidget(b)
        vbar.addWidget(self.range_box)
        right.addWidget(self.vbar_w)

        self.stack = QStackedWidget()
        right.addWidget(self.stack, 1)
        self.exit_fs = QPushButton("✕", root)
        self.exit_fs.setObjectName("exitfs")
        self.exit_fs.setToolTip("Exit fullscreen (Esc)")
        self.exit_fs.setFixedSize(34, 34)
        self.exit_fs.setCursor(Qt.PointingHandCursor)
        self.exit_fs.setStyleSheet("QPushButton#exitfs{background:rgba(20,28,40,170);color:#cfd8e6;border:1px solid #3a4658;border-radius:17px;font-size:15px;}"
                                   "QPushButton#exitfs:hover{background:rgba(220,70,70,220);color:white;}")
        self.exit_fs.clicked.connect(lambda: self.set_fullscreen(False))
        self.exit_fs.hide()

        # page 0: single-node view
        page0 = QWidget()
        p0 = QVBoxLayout(page0)
        p0.setContentsMargins(0, 0, 0, 0)
        self.empty = QWidget()
        ev = QVBoxLayout(self.empty)
        ev.setAlignment(Qt.AlignCenter)
        ev.setSpacing(8)
        self.empty_title = QLabel("")
        self.empty_title.setObjectName("h1")
        self.empty_title.setAlignment(Qt.AlignCenter)
        self.empty_lbl = QLabel("")
        self.empty_lbl.setObjectName("muted")
        self.empty_lbl.setAlignment(Qt.AlignCenter)
        self.empty_lbl.setWordWrap(True)
        self.empty_lbl.setMaximumWidth(520)
        er = QHBoxLayout()
        er.setAlignment(Qt.AlignCenter)
        self.empty_cta = QPushButton("Set up connection")
        self.empty_cta.setObjectName("primary")
        self.empty_cta.clicked.connect(self.open_connection)
        self.empty_demo = QPushButton("Try the demo")
        self.empty_demo.clicked.connect(self.start_demo)
        er.addWidget(self.empty_cta)
        er.addWidget(self.empty_demo)
        ev.addStretch(1)
        ev.addWidget(self.empty_title)
        ev.addWidget(self.empty_lbl, 0, Qt.AlignCenter)
        ev.addSpacing(6)
        ev.addLayout(er)
        ev.addStretch(2)
        p0.addWidget(self.empty, 1)
        self.detail = QWidget()
        dl = QVBoxLayout(self.detail)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(10)
        hv = QVBoxLayout()
        hv.setSpacing(0)
        self.title_lbl = QLabel("")
        self.title_lbl.setObjectName("h1")
        self.sub_lbl = QLabel("")
        self.sub_lbl.setObjectName("muted")
        hv.addWidget(self.title_lbl)
        hv.addWidget(self.sub_lbl)
        dl.addLayout(hv)
        self.lfl_bar = LflBar()
        self.lfl_bar.hide()
        dl.addWidget(self.lfl_bar)
        self.tiles_w = QWidget()
        self.tile_grid = QGridLayout(self.tiles_w)
        self.tile_grid.setContentsMargins(0, 0, 0, 0)
        self.tile_grid.setSpacing(10)
        dl.addWidget(self.tiles_w)
        self.plots = PlotPanel()
        dl.addWidget(self.plots, 1)
        p0.addWidget(self.detail, 1)
        self.detail.hide()
        self.stack.addWidget(page0)

        self.compare = CompareView(self)
        self.slideshow = SlideshowView(self)
        for w in (self.compare, self.slideshow):
            self.stack.addWidget(w)

        self.history = HistoryView(self)
        self.conn_page = ConnectionPage(self)
        self.settings_page = SettingsPage(self, self.conn_page)
        self.pages.addWidget(self.history)
        self.pages.addWidget(self.settings_page)

    def _shortcuts(self) -> None:
        QShortcut(QKeySequence("F11"), self, activated=lambda: self.set_fullscreen(not self.fs))
        QShortcut(QKeySequence("Esc"), self, activated=lambda: self.set_fullscreen(False))
        QShortcut(QKeySequence("Ctrl+B"), self, activated=lambda: self.set_sidebar(not self.sidebar_collapsed))
        for i in range(len(VIEWS)):
            QShortcut(QKeySequence(f"Ctrl+{i + 1}"), self, activated=lambda i=i: self.set_view(i))
        QShortcut(QKeySequence("Ctrl+4"), self, activated=lambda: self.set_page(1))
        QShortcut(QKeySequence("Ctrl+,"), self, activated=lambda: self.set_page(2))

    # ================================================================ context for views
    def midnight(self) -> float:
        return datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()

    def live_since(self) -> float:
        return self.midnight() if self.today_only else time.time() - LIVE_DAYS * 86400

    def bounds(self):
        """(lo, hi) of the visible time window; lo is None for an auto-ranged 'All'."""
        now = time.time()
        w = self.window_s
        lo = self.midnight() if w == "today" else None if w is None else now - w
        if self.today_only:
            lo = self.midnight() if lo is None else max(lo, self.midnight())
        return lo, now

    def visible_nodes(self) -> list[str]:
        return sorted(n for n in self.latest if not self.meta.get(n, {}).get("hidden"))

    def node_color(self, node: str) -> str:
        return self.meta.get(node, {}).get("color") or theme.ACCENT

    def node_name(self, node: str) -> str:
        return self.meta.get(node, {}).get("alias") or node

    def title_for(self, node: str) -> str:
        alias = self.meta.get(node, {}).get("alias")
        if alias:
            return f"{alias} · {node}"
        r = self.latest.get(node)
        info = self.node_info.get(r.from_num) if r and r.from_num is not None else None
        name = (info or {}).get("long") or (info or {}).get("short")
        return f"{name} · {node}" if name else node

    # ================================================================ data
    def ensure_meta(self, node: str, persist: bool) -> None:
        m = self.meta.get(node)
        if m and m.get("color"):
            return
        used = {x.get("color") for x in self.meta.values()}
        color = next((c for c in theme.NODE_COLORS if c not in used), theme.NODE_COLORS[len(self.meta) % len(theme.NODE_COLORS)])
        m = self.meta.setdefault(node, {"alias": "", "notes": "", "hidden": False, "color": color})
        m["color"] = color
        if persist:
            self.store.set_meta(node, m["alias"], m["notes"], m["hidden"], color)

    def _reload_live(self) -> None:
        """(Re)load what the live views show from the database: today only, or the last LIVE_DAYS days."""
        self.bank.clear()
        for r in self.store.history(since=self.live_since()):
            self.bank.add(r)
        for n, r in self.store.last_per_node().items():
            if n not in self.latest or r.ts > self.latest[n].ts:
                self.latest[n] = r
        for n in list(self.latest):
            self.ensure_meta(n, persist=n not in self.demo_nodes)
        self._day = date.today()

    def ingest(self, r: Reading) -> None:
        if r.persist:
            self.store.add(r)
        else:
            self.demo_nodes.add(r.node)
        prev = self.latest.get(r.node)
        live = abs(time.time() - r.ts) < 5
        if r.persist and prev and r.ts - prev.ts > GAP_NOTICE_S:
            self.log(f"[gap] {self.node_name(r.node)}: no data for {dur(r.ts - prev.ts)} (until {time.strftime('%H:%M:%S', time.localtime(r.ts))})")
        if r.ts >= self.live_since():
            self.bank.add(r)
        if prev is None or r.ts >= prev.ts:
            self.latest[r.node] = r
        self.ensure_meta(r.node, persist=r.persist)
        if live:
            self.live_nodes.add(r.node)
            if r.persist:
                self.log(f"[rx] {r.node}  rssi={r.rssi} snr={r.snr}  {r.raw}")

    def log(self, line: str) -> None:
        self.conn_page.log(f"{time.strftime('%H:%M:%S')}  {line}")

    def poll_nodes(self) -> None:
        if self.source is self.mesh:
            self.node_info = self.mesh.nodes()

    def node_state(self, node: str) -> str:
        age = time.time() - self.latest[node].ts
        if age <= self.th.stale_s:
            return "live"
        return "stale" if node in self.live_nodes else "history"

    def node_severity(self, node: str) -> int:
        if self.node_state(node) == "history":
            return 0
        return max([severity(k, v, self.th) for k, v in self.latest[node].values.items()] + [0])

    # ================================================================ views / layout
    def set_page(self, i: int) -> None:
        """Top-level page: 0 Live, 1 History, 2 Settings."""
        if i != 0 and self.fs:
            self.set_fullscreen(False)
        self.pages.setCurrentIndex(i)
        self.nav_group.button(i).setChecked(True)
        self.fs_btn.setEnabled(i == 0)
        if i == 1:
            self.history.reload()
        self.tick()

    def set_view(self, i: int) -> None:
        """Live view: 0 Node, 1 Compare, 2 Slideshow."""
        self.stack.setCurrentIndex(i)
        self.view_group.button(i).setChecked(True)
        self.today_lbl.setVisible(self.today_only)
        if self.pages.currentIndex() != 0:
            self.set_page(0)
        else:
            self.tick()

    def open_connection(self) -> None:
        self.set_page(2)
        self.settings_page.show_section(0)
        self.conn_page.maybe_first_scan()

    def set_fullscreen(self, on: bool) -> None:
        """Plots only: hide toolbar, sidebar, view/range bar, log, tiles and slideshow controls.
        Esc / F11 / the round corner button leave it. Alert banner stays (safety)."""
        if on == self.fs or (on and self.pages.currentIndex() != 0):
            return
        self.fs = on
        if on:
            self._was_max = self.isMaximized()
            self.showFullScreen()
        else:
            (self.showMaximized if getattr(self, "_was_max", False) else self.showNormal)()
        for w in (self.topbar, self.side, self.vbar_w, self.tiles_w, self.sub_lbl, self.slideshow.controls):
            w.setVisible(not on)
        if on:
            self.lfl_bar.hide()
        self.outer.setContentsMargins(*((8, 8, 8, 8) if on else (14, 12, 14, 14)))
        self.exit_fs.setVisible(on)
        self._place_exit()
        self.refresh_detail()
        self.tick()

    def _place_exit(self) -> None:
        r = self.centralWidget()
        self.exit_fs.move(r.width() - self.exit_fs.width() - 10, 10)
        self.exit_fs.raise_()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if getattr(self, "fs", False):
            self._place_exit()

    def set_range(self, i: int) -> None:
        self.window_s = RANGES[i][1]
        self.tick()

    def set_sidebar(self, collapsed: bool) -> None:
        self.sidebar_collapsed = collapsed
        w = SIDE_W_COMPACT if collapsed else SIDE_W
        self.side.setFixedWidth(w)
        self.side_title.setVisible(not collapsed)
        self.collapse_btn.setText("»" if collapsed else "«")
        self.collapse_btn.setToolTip("Expand sidebar (Ctrl+B)" if collapsed else "Collapse sidebar (Ctrl+B)")
        for c in self.cards.values():
            c.set_compact(collapsed)

    def on_card_clicked(self, node: str) -> None:
        self.select(node)
        if self.stack.currentIndex() != 0 or self.pages.currentIndex() != 0:
            self.set_view(0)

    def select(self, node: str) -> None:
        self.selected = node
        for n, c in self.cards.items():
            c.set_selected(n == node)
        self.detail_key = None
        self.refresh_detail()

    # ================================================================ tick / refresh
    def sync_cards(self) -> None:
        for n in [n for n in self.cards if n not in self.latest]:
            c = self.cards.pop(n)
            c.setParent(None)
            c.deleteLater()
        for n in sorted(self.latest):
            if n not in self.cards:
                c = NodeCard(n)
                c.clicked.connect(self.on_card_clicked)
                c.menu_requested.connect(self.card_menu)
                c.set_compact(self.sidebar_collapsed)
                self.cards[n] = c
                idx = sum(1 for k in self.cards if k < n)
                self.card_layout.insertWidget(idx, c)
            self.cards[n].setVisible(not self.meta.get(n, {}).get("hidden"))
            self.cards[n].set_selected(n == self.selected)

    def tick(self) -> None:
        if self.today_only and date.today() != self._day:
            self._reload_live()
        self.sync_cards()
        for n, c in self.cards.items():
            c.refresh(self.latest[n], self.title_for(n), self.node_state(n), self.node_severity(n), self.node_color(n))
        vis = self.visible_nodes()
        if self.selected not in vis:
            self.selected = vis[0] if vis else None
            self.detail_key = None
            for n, c in self.cards.items():
                c.set_selected(n == self.selected)
        page, i = self.pages.currentIndex(), self.stack.currentIndex()
        if page == 0:
            if i == 0:
                self.refresh_detail()
            elif i == 1:
                self.compare.refresh()
            else:
                self.slideshow.refresh()
        elif page == 2 and self.settings_page.stack.currentIndex() == 0:
            self.conn_page.refresh()
        self.update_chip()
        self.update_alerts()

    def refresh_detail(self) -> None:
        node = self.selected
        self.empty.setVisible(node is None)
        self.detail.setVisible(node is not None)
        if node is None:
            self.update_empty()
        if node is None or node not in self.latest:
            return
        r = self.latest[node]
        key = (node, r.kind, self.node_color(node), self.th.lfl_warn, self.th.lfl_alarm)
        if key != self.detail_key:
            self.detail_key = key
            clear_layout(self.tile_grid)
            self.tiles.clear()
            keys = TILE_KEYS.get(r.kind) or sorted(r.values)
            cols = 3 if len(keys) > 4 else 4
            for i, k in enumerate(keys):
                t = MetricTile(k)
                self.tiles[k] = t
                self.tile_grid.addWidget(t, i // cols, i % cols)
            self.plots.build(r.kind, self.th, self.node_color(node))
            self.lfl_bar.setVisible(r.kind == "propane" and not self.fs)
        self.title_lbl.setText(self.title_for(node))
        bits = [KIND_LABEL.get(r.kind, r.kind), f"id {node}", f"last reading {ago(time.time() - r.ts)}"]
        if r.rssi is not None:
            bits.append(f"RSSI {r.rssi:.0f} dBm")
        if r.snr is not None:
            bits.append(f"SNR {r.snr:.1f} dB")
        info = self.node_info.get(r.from_num) if r.from_num is not None else None
        if info and info.get("battery") is not None:
            b = info["battery"]
            bits.append("externally powered" if b > 100 else f"battery {b}%" + (f" ({info['voltage']:.2f} V)" if info.get("voltage") else ""))
        notes = self.meta.get(node, {}).get("notes")
        if notes:
            bits.append(notes)
        self.sub_lbl.setText("  ·  ".join(bits))
        stale = self.node_state(node) != "live"
        for k, t in self.tiles.items():
            v = r.values.get(k)
            t.set_value(v, -1 if (v is None or stale) else severity(k, v, self.th))
        if r.kind == "propane":
            self.lfl_bar.set_state(r.values.get("lfl"), self.th)
        lo, hi = self.bounds()
        self.plots.update_data(self.bank, node, lo, hi)

    def update_empty(self) -> None:
        state = self.link_state[0]
        snap = self.mesh.snapshot() if self.source is self.mesh else {}
        demo_btn, cta = True, "Set up connection"
        if state in ("connecting", "reconnecting"):
            t, m = "Connecting to the gateway…", "Over Bluetooth this can take up to a minute: a scan, then the handshake."
            demo_btn, cta = False, "Connection details"
        elif state == "connected":
            t, m = "Connected. Waiting for the first reading…", "Sensor nodes broadcast about every 30 seconds."
            demo_btn, cta = False, "Connection details"
        elif state == "error":
            t = "Could not connect"
            m = (snap.get("error") or self.link_state[1] or "") + ("\n" + snap["hint"] if snap.get("hint") else "")
            cta = "Open connection settings"
        else:
            t = "No data yet"
            m = ("Connect to your gateway node to start receiving sensor readings. "
                 "Everything is saved automatically, so you can close the app and pick up later.")
        self.empty_title.setText(t)
        self.empty_lbl.setText(m)
        self.empty_cta.setText(cta)
        self.empty_demo.setVisible(demo_btn)

    # ================================================================ alerts
    def update_alerts(self) -> None:
        now = time.time()
        found: dict = {}
        for node, r in self.latest.items():
            hidden = self.meta.get(node, {}).get("hidden")
            name = self.node_name(node)
            age = now - r.ts
            if age > self.th.stale_s:
                if node in self.live_nodes and not hidden:
                    found[(node, "stale")] = (1, f"{name}: no data for {dur(age)}")
                continue
            for k, v in r.values.items():
                s = severity(k, v, self.th)
                m = METRICS.get(k)
                if s == 2:
                    txt = f"{name}: {m.label if m else k} {fmt(k, v)} {m.unit if m else ''}".strip()
                    if k == "alarm":
                        txt = f"{name}: sensor alarm word = {int(v)}"
                    if k == "err":
                        txt = f"{name}: sensor error status = {int(v)}"
                    found[(node, k)] = (2, txt)  # alarm level shows even for hidden nodes
                elif s == 1 and k == "lfl" and not hidden:
                    found[(node, k)] = (1, f"{name}: propane {v:.2f} %LFL (warning ≥ {self.th.lfl_warn:g})")
        if self.beep and any(k not in self.active_alerts and v[0] == 2 for k, v in found.items()):
            QApplication.beep()
        self.active_alerts = found
        if not found:
            self.banner.hide()
            return
        top = max(v[0] for v in found.values())
        items = sorted(found.values(), key=lambda v: -v[0])
        self.banner_text.setText("⚠  " + "   •   ".join(t for _, t in items[:4]) + (f"   (+{len(items) - 4} more)" if len(items) > 4 else ""))
        self.banner.setProperty("sev", top)
        repolish(self.banner)
        self.banner.show()

    # ================================================================ node management
    def node_rows(self) -> list[dict]:
        stats = self.store.node_stats()
        rows = []
        for n in sorted(set(stats) | set(self.latest)):
            cnt, first, last = stats.get(n, (0, 0, 0))
            r = self.latest.get(n)
            rows.append({"node": n, "name": self.node_name(n), "kind": r.kind if r else "", "count": cnt,
                         "first": first, "last": last or (r.ts if r else 0),
                         "hidden": self.meta.get(n, {}).get("hidden", False), "color": self.node_color(n)})
        return rows

    def _save_meta(self, n: str) -> None:
        m = self.meta[n]
        if n not in self.demo_nodes:
            self.store.set_meta(n, m["alias"], m["notes"], m["hidden"], m["color"])
        self.tick()

    def edit_node(self, n: str) -> None:
        self.ensure_meta(n, persist=n not in self.demo_nodes)
        dlg = NodeEditDialog(n, self.meta[n], self)
        if dlg.exec():
            self.meta[n].update(dlg.values())
            self._save_meta(n)

    def toggle_hidden(self, n: str) -> None:
        self.ensure_meta(n, persist=n not in self.demo_nodes)
        self.meta[n]["hidden"] = not self.meta[n]["hidden"]
        self._save_meta(n)

    def delete_node(self, n: str) -> None:
        cnt = self.store.node_stats().get(n, (0,))[0]
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Delete node")
        box.setText(f"Delete node {self.node_name(n)} ({n}) and all {cnt:,} stored readings?")
        box.setInformativeText("This cannot be undone. If the node is still transmitting it will reappear on its next "
                               "broadcast; use Hide instead to keep recording without showing it.")
        box.setStandardButtons(QMessageBox.Cancel | QMessageBox.Yes)
        box.setDefaultButton(QMessageBox.Cancel)
        if box.exec() != QMessageBox.Yes:
            return
        self.store.delete_node(n)
        self._forget(n)
        self.log(f"[node] deleted {n} ({cnt:,} readings)")
        self.tick()

    def _forget(self, n: str) -> None:
        self.bank.drop_node(n)
        self.latest.pop(n, None)
        self.meta.pop(n, None)
        self.live_nodes.discard(n)
        self.demo_nodes.discard(n)
        if n in self.cards:
            c = self.cards.pop(n)
            c.setParent(None)
            c.deleteLater()
        if self.selected == n:
            self.selected = None

    def card_menu(self, node: str, pos) -> None:
        m = QMenu(self)
        m.addAction("Edit…", lambda: self.edit_node(node))
        hidden = self.meta.get(node, {}).get("hidden")
        m.addAction("Show" if hidden else "Hide", lambda: self.toggle_hidden(node))
        m.addSeparator()
        m.addAction("Delete…", lambda: self.delete_node(node))
        m.exec(pos)

    def open_nodes(self) -> None:
        self.set_page(2)
        self.settings_page.show_section(1)

    def _purge_demo(self) -> None:
        for n in list(self.demo_nodes):
            self._forget(n)
        self.demo_nodes.clear()
        self.tick()

    # ================================================================ settings
    def set_today_only(self, on: bool) -> None:
        changed = on != self.today_only
        self.today_only = on
        self.today_lbl.setVisible(on)
        if changed:
            self._reload_live()

    def set_retention(self, days: int) -> None:
        if days == self.keep_days:
            return
        self.keep_days = days
        n = self.store.purge(days)
        if n:
            self.log(f"[store] removed {n:,} readings older than {days} days")
            self._reload_live()

    # ================================================================ connection
    def link_active(self) -> bool:
        return self.source is not None and self.link_state[0] in ("connecting", "reconnecting", "connected")

    def connect_source(self) -> None:
        cp = self.conn_page
        mode, target, alt = cp.current()
        if mode == "TCP" and not target:
            QMessageBox.information(self, "Network", "Enter the node's hostname or IP address.")
            return
        if mode == "BLE" and not target:
            self.log("[ble] no device chosen: will use the only Meshtastic node in range")
        if self.source is self.demo and mode != "Demo":
            self.demo.stop(quiet=True)
            self._purge_demo()
        elif self.source is not None:
            self.source.stop(quiet=True)
        cp.apply_link_options()
        self.source = self.demo if mode == "Demo" else self.mesh
        self.link_state = ("connecting", "")
        self.source.start(mode, target, alt)
        cp.refresh()
        self.update_chip()

    def disconnect_source(self) -> None:
        src, self.source = self.source, None
        if src is not None:
            src.stop()

    def start_demo(self) -> None:
        self.conn_page.set_mode("Demo")
        self.connect_source()

    def autoconnect(self) -> None:
        """On launch: reconnect to what was used last time, or send first-time users to the connection page."""
        cp = self.conn_page
        mode, target, alt = cp.current()
        saved = (mode == "BLE" and (target or alt)) or (mode == "TCP" and target) or mode == "Serial"
        if cp.auto_connect.isChecked() and saved and mode != "Demo" and self.source is None:
            self.connect_source()
        elif not saved and not self.latest and self.source is None:
            self.open_connection()

    def on_status(self, src, state: str, msg: str) -> None:
        if src is not self.source and state != "idle":
            return
        self.link_state = (state, msg)
        if state == "connected" and src is self.mesh:
            self.conn_page.remember()
        if src is self.demo and state == "idle":
            self._purge_demo()
        self.log(f"[link] {msg}")
        self.update_chip()
        self.conn_page.refresh()

    def update_chip(self) -> None:
        state, msg = self.link_state
        snap = self.mesh.snapshot() if self.source is self.mesh else {}
        if self.source is None:
            state = "idle"
        if state == "connected":
            if self.source is self.demo:
                text = "Demo mode"
            else:
                gw = snap.get("gateway", {})
                name = gw.get("long") or gw.get("short") or snap.get("target") or "gateway"
                last = snap.get("last_rx")
                text = f"Connected · {name}" + (f" · last packet {ago(time.time() - last)}" if last and snap.get("packets") else "")
        elif state == "reconnecting":
            nr = snap.get("next_retry")
            text = "Reconnecting…" + (f" retry in {nr} s" if nr else "")
        elif state == "connecting":
            text = "Connecting…"
        elif state == "error":
            text = "Connection failed · details"
        else:
            text = "Not connected · set up"
        if self.chip.text() != text or self.chip.property("state") != state:
            self.chip.setText(text)
            self.chip.setProperty("state", state)
            repolish(self.chip)

    # ================================================================ import / export
    def import_csv(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import meshy.py readings", "", "CSV (*.csv)")
        if not path:
            return
        try:
            readings = parse_meshy_csv(path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Import failed", str(e))
            return
        added = self.store.add_imported(readings)
        self._reload_live()
        nodes = sorted({r.node for r in added})
        self.log(f"[import] {len(added)} new of {len(readings)} rows from {os.path.basename(path)} ({', '.join(nodes)})")
        self.set_page(1)  # imported data is usually old: show it in History

    def export_csv(self) -> None:
        if not self.selected:
            QMessageBox.information(self, "Export", "Select a node first.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export CSV", f"{self.selected}.csv", "CSV (*.csv)")
        if path:
            n = self.store.export_csv(self.selected, path)
            self.log(f"[export] {n} rows -> {path}")

    # ================================================================ shutdown
    def closeEvent(self, e) -> None:
        S = self.settings
        S.setValue("alarm_beep", self.beep)
        S.setValue("lfl_warn", self.th.lfl_warn)
        S.setValue("lfl_alarm", self.th.lfl_alarm)
        S.setValue("stale_s", self.th.stale_s)
        S.setValue("today_only", self.today_only)
        S.setValue("keep_days", self.keep_days)
        S.setValue("sidebar_collapsed", self.sidebar_collapsed)
        S.setValue("view", self.stack.currentIndex())
        S.setValue("range_idx", max(self.range_group.checkedId(), 0))
        self.demo.stop()
        self.mesh.stop(wait=4.0)  # let the BLE link disconnect cleanly (nodes accept one client)
        self.store.close()
        super().closeEvent(e)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="start in demo mode")
    ap.add_argument("--db", help="SQLite database path")
    args = ap.parse_args()
    app = QApplication(sys.argv)
    app.setApplicationName("MeshSense")
    app.setStyle("Fusion")
    app.setStyleSheet(theme.QSS)
    pg.setConfigOptions(antialias=True, foreground=theme.MUTED, background=theme.BG)
    w = MainWindow(args.db)
    w.show()
    if args.demo:
        w.start_demo()
    else:
        QTimer.singleShot(600, w.autoconnect)
    code = app.exec()
    os._exit(code)  # bleak/meshtastic threads can otherwise keep the process alive
