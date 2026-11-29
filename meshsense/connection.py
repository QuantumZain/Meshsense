"""Connection page: pick how to reach the gateway node, scan / pair / connect, and watch the live link status."""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QStackedWidget, QTableWidget, QTableWidgetItem,
    QToolButton, QVBoxLayout, QWidget,
)

from . import theme
from .ble import PAIR_STEPS, BleOps, BleScanner
from .link import list_serial_ports
from .widgets import repolish

MODES = [("BLE", "Bluetooth"), ("Serial", "USB serial"), ("TCP", "Network"), ("Demo", "Demo")]
STATE_TEXT = {"idle": "Not connected", "connecting": "Connecting…", "reconnecting": "Reconnecting…",
              "connected": "Connected", "error": "Connection failed"}


def _dur(s: float) -> str:
    s = int(max(s, 0))
    if s < 60:
        return f"{s} s"
    h, m = divmod(s // 60, 60)
    return f"{h} h {m:02d} min" if h else f"{m} min {s % 60:02d} s"


def _bars(rssi) -> str:
    if rssi is None:
        return "–"
    n = 4 if rssi >= -60 else 3 if rssi >= -70 else 2 if rssi >= -80 else 1
    return "▂▄▆█"[:n] + "  " + f"{rssi} dBm"


def card() -> QFrame:
    f = QFrame()
    f.setObjectName("panel")
    return f


def section(text: str) -> QLabel:
    lab = QLabel(text.upper())
    lab.setObjectName("section")
    return lab


class ConnectionPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        S = win.settings
        self.sel: dict | None = None            # {"name","address"} chosen from a scan or restored from settings
        self._sel_text = ""
        self._scanned_once = False
        self.devices: list[dict] = []
        self.scanner, self.ops = BleScanner(), BleOps()
        self.scanner.started.connect(self._scan_started)
        self.scanner.finished.connect(self._scan_finished)
        self.ops.done.connect(self._op_done)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)

        # ================= left: how to connect
        left = card()
        left.setMinimumWidth(500)
        left.setMaximumWidth(560)
        lv = QVBoxLayout(left)
        lv.setContentsMargins(16, 14, 16, 14)
        lv.setSpacing(10)
        t = QLabel("Connection")
        t.setObjectName("h1")
        sub = QLabel("Choose how this computer reaches the gateway node. The other nodes reach it over LoRa.")
        sub.setObjectName("muted")
        sub.setWordWrap(True)
        lv.addWidget(t)
        lv.addWidget(sub)

        seg = QHBoxLayout()
        seg.setSpacing(0)
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        for i, (key, label) in enumerate(MODES):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setProperty("seg", True)
            self.mode_group.addButton(b, i)
            seg.addWidget(b)
        seg.addStretch(1)
        lv.addLayout(seg)
        self.modes = QStackedWidget()
        lv.addWidget(self.modes, 1)
        self.modes.addWidget(self._ble_panel())
        self.modes.addWidget(self._serial_panel())
        self.modes.addWidget(self._tcp_panel())
        self.modes.addWidget(self._demo_panel())

        lv.addWidget(section("Behaviour"))
        self.auto_connect = QCheckBox("Connect automatically when the app starts")
        self.auto_connect.setChecked(S.value("auto_connect", True, type=bool))
        self.auto_reconnect = QCheckBox("Reconnect automatically if the link drops")
        self.auto_reconnect.setChecked(S.value("auto_reconnect", True, type=bool))
        self.silent = QSpinBox()
        self.silent.setRange(0, 240)
        self.silent.setSuffix(" min")
        self.silent.setSpecialValueText("off")
        self.silent.setValue(int(S.value("silent_min", 15)))
        self.silent.setToolTip("Bluetooth links can stall without reporting an error. If no packet of any kind arrives "
                               "for this long, the link is restarted. 0 = off.")
        sr = QHBoxLayout()
        sr.addWidget(QLabel("Restart the link after no packets for"))
        sr.addWidget(self.silent)
        sr.addStretch(1)
        for w in (self.auto_connect, self.auto_reconnect):
            lv.addWidget(w)
            w.toggled.connect(self._save_opts)
        lv.addLayout(sr)
        self.silent.valueChanged.connect(self._save_opts)

        self.go = QPushButton("Connect")
        self.go.setObjectName("primary")
        self.go.setMinimumHeight(34)
        self.go.clicked.connect(self._go)
        lv.addWidget(self.go)
        root.addWidget(left)

        # ================= right: live link status + activity log
        right = QVBoxLayout()
        right.setSpacing(14)
        st = card()
        sv = QVBoxLayout(st)
        sv.setContentsMargins(16, 14, 16, 14)
        sv.setSpacing(8)
        head = QHBoxLayout()
        head.addWidget(section("Link status"))
        head.addStretch(1)
        self.pill = QLabel("Not connected")
        self.pill.setObjectName("pill")
        self.pill.setProperty("state", "idle")
        head.addWidget(self.pill)
        sv.addLayout(head)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(18)
        self.grid.setVerticalSpacing(5)
        self.vals: dict[str, QLabel] = {}
        rows = [("device", "Gateway node"), ("address", "Address"), ("hw", "Hardware"), ("power", "Gateway power"),
                ("up", "Connected for"), ("last", "Last packet"), ("packets", "Packets received"),
                ("readings", "Sensor readings"), ("re", "Reconnects")]
        for i, (k, label) in enumerate(rows):
            a = QLabel(label)
            a.setObjectName("muted")
            v = QLabel("–")
            v.setTextInteractionFlags(Qt.TextSelectableByMouse)
            v.setWordWrap(True)
            self.vals[k] = v
            self.grid.addWidget(a, i, 0, Qt.AlignTop)
            self.grid.addWidget(v, i, 1)
        self.grid.setColumnStretch(1, 1)
        sv.addLayout(self.grid)
        self.err = QLabel("")
        self.err.setWordWrap(True)
        self.err.setTextFormat(Qt.RichText)
        sv.addWidget(self.err)
        retry_row = QHBoxLayout()
        self.retry_btn = QPushButton("Retry now")
        self.retry_btn.clicked.connect(lambda: self.win.mesh.retry_now())
        retry_row.addWidget(self.retry_btn)
        retry_row.addStretch(1)
        sv.addLayout(retry_row)
        right.addWidget(st)

        lg = card()
        lgv = QVBoxLayout(lg)
        lgv.setContentsMargins(16, 12, 16, 12)
        lh = QHBoxLayout()
        lh.addWidget(section("Activity log"))
        lh.addStretch(1)
        for text, fn in (("Copy", self._copy_log), ("Clear", lambda: self.log_view.clear())):
            b = QPushButton(text)
            b.setProperty("flat", True)
            b.clicked.connect(fn)
            lh.addWidget(b)
        lgv.addLayout(lh)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(2000)
        lgv.addWidget(self.log_view, 1)
        right.addWidget(lg, 1)
        root.addLayout(right, 1)

        # ---- restore saved state
        self.mode_group.idClicked.connect(self._mode_changed)
        saved = str(S.value("mode", "BLE"))
        idx = next((i for i, (k, _) in enumerate(MODES) if k == saved), 0)
        self.mode_group.button(idx).setChecked(True)
        self.modes.setCurrentIndex(idx)
        name, addr = str(S.value("ble_name", "")), str(S.value("ble_addr", ""))
        if name or addr:
            self.sel = {"name": name, "address": addr}
            self._sel_text = name or addr
            self.ble_edit.setText(self._sel_text)
        self.refresh_ports()
        self._update_ble_buttons()
        self.refresh()

    # ------------------------------------------------------------------ panels
    def _ble_panel(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 4, 0, 0)
        v.setSpacing(8)
        v.addWidget(section("Gateway device"))
        self.ble_edit = QLineEdit()
        self.ble_edit.setPlaceholderText("Name or address, e.g. Meshtastic_30f8   (blank = the only node in range)")
        self.ble_edit.textEdited.connect(self._edited)
        v.addWidget(self.ble_edit)

        row = QHBoxLayout()
        self.scan_btn = QPushButton("Scan nearby")
        self.scan_btn.clicked.connect(self.scan)
        self.all_cb = QCheckBox("Show all Bluetooth devices")
        self.all_cb.setToolTip("Normally only Meshtastic nodes are listed.")
        self.scan_lbl = QLabel("")
        self.scan_lbl.setObjectName("muted")
        row.addWidget(self.scan_btn)
        row.addWidget(self.all_cb)
        row.addStretch(1)
        row.addWidget(self.scan_lbl)
        v.addLayout(row)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Device", "Address", "Signal"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 190)
        self.table.setColumnWidth(1, 150)
        self.table.setMinimumHeight(150)
        self.table.itemSelectionChanged.connect(self._row_selected)
        self.table.doubleClicked.connect(lambda *_: self._go())
        v.addWidget(self.table, 1)

        pr = QHBoxLayout()
        self.pair_btn = QPushButton("Pair…")
        self.pair_btn.setToolTip("Pair this computer with the selected node (asks the OS; enter the PIN shown on the node).")
        self.pair_btn.clicked.connect(lambda: self._pair("pair"))
        self.unpair_btn = QPushButton("Remove pairing")
        self.unpair_btn.clicked.connect(lambda: self._pair("unpair"))
        self.forget_btn = QPushButton("Forget saved device")
        self.forget_btn.clicked.connect(self._forget)
        for b in (self.pair_btn, self.unpair_btn, self.forget_btn):
            pr.addWidget(b)
        pr.addStretch(1)
        v.addLayout(pr)
        self.pair_msg = QLabel("")
        self.pair_msg.setWordWrap(True)
        self.pair_msg.setObjectName("muted")
        v.addWidget(self.pair_msg)

        self.help_btn = QToolButton()
        self.help_btn.setText("▸ Pairing help")
        self.help_btn.setCheckable(True)
        self.help_btn.setStyleSheet("QToolButton{border:none;color:%s;text-align:left;}" % theme.MUTED)
        self.help = QLabel(PAIR_STEPS)
        self.help.setObjectName("muted")
        self.help.setWordWrap(True)
        self.help.hide()
        self.help_btn.toggled.connect(lambda on: (self.help.setVisible(on), self.help_btn.setText(("▾" if on else "▸") + " Pairing help")))
        v.addWidget(self.help_btn)
        v.addWidget(self.help)
        return w

    def _serial_panel(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 4, 0, 0)
        v.addWidget(section("USB serial port"))
        r = QHBoxLayout()
        self.port = QComboBox()
        self.port.setEditable(True)
        self.port.setMinimumWidth(280)
        b = QPushButton("Rescan")
        b.clicked.connect(self.refresh_ports)
        r.addWidget(self.port, 1)
        r.addWidget(b)
        v.addLayout(r)
        n = QLabel("Plug the gateway node into this computer with a USB cable. Auto-detect works when only one is attached.")
        n.setObjectName("muted")
        n.setWordWrap(True)
        v.addWidget(n)
        v.addStretch(1)
        return w

    def _tcp_panel(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 4, 0, 0)
        v.addWidget(section("Node address on the network"))
        self.host = QLineEdit(str(self.win.settings.value("host", "")))
        self.host.setPlaceholderText("hostname or IP, e.g. meshtastic.local")
        v.addWidget(self.host)
        n = QLabel("For nodes with Wi-Fi enabled (the Heltec V3 can join your Wi-Fi).")
        n.setObjectName("muted")
        v.addWidget(n)
        v.addStretch(1)
        return w

    def _demo_panel(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(0, 4, 0, 0)
        v.addWidget(section("Demo"))
        n = QLabel("Three simulated nodes (air quality, propane, temperature/humidity) so you can explore the dashboard "
                   "without hardware. Demo readings are not saved.")
        n.setObjectName("muted")
        n.setWordWrap(True)
        v.addWidget(n)
        v.addStretch(1)
        return w

    # ------------------------------------------------------------------ settings
    def mode(self) -> str:
        return MODES[max(self.mode_group.checkedId(), 0)][0]

    def _save_opts(self, *_):
        S = self.win.settings
        S.setValue("auto_connect", self.auto_connect.isChecked())
        S.setValue("auto_reconnect", self.auto_reconnect.isChecked())
        S.setValue("silent_min", self.silent.value())
        self.apply_link_options()

    def apply_link_options(self) -> None:
        self.win.mesh.configure(self.auto_reconnect.isChecked(), self.silent.value() * 60)

    def _mode_changed(self, i: int) -> None:
        self.modes.setCurrentIndex(i)
        self.win.settings.setValue("mode", MODES[i][0])
        self._update_ble_buttons()
        if MODES[i][0] == "BLE":
            self.maybe_first_scan()

    def set_mode(self, key: str) -> None:
        i = next((n for n, (k, _) in enumerate(MODES) if k == key), 0)
        self.mode_group.button(i).setChecked(True)
        self._mode_changed(i)

    def maybe_first_scan(self) -> None:
        """First time on the page with nothing saved: scan right away so the user sees their node."""
        if self.mode() == "BLE" and not self._scanned_once and not self.sel and not self.ble_edit.text().strip():
            self.scan()

    def current(self) -> tuple[str, str, str]:
        """-> (mode, target, alt) for MeshLink.start."""
        m = self.mode()
        if m == "BLE":
            text = self.ble_edit.text().strip()
            if self.sel and text == self._sel_text:
                return m, self.sel.get("address") or self.sel.get("name") or "", self.sel.get("name") or ""
            return m, text, ""
        if m == "Serial":
            i, txt = self.port.currentIndex(), self.port.currentText().strip()
            if i >= 0 and txt == self.port.itemText(i) and self.port.itemData(i) is not None:
                return m, str(self.port.itemData(i)), ""
            return m, txt, ""
        if m == "TCP":
            return m, self.host.text().strip(), ""
        return m, "", ""

    def remember(self) -> None:
        """Persist what we just connected to (called by the main window on a successful connect)."""
        S = self.win.settings
        m, target, alt = self.current()
        S.setValue("mode", m)
        if m == "BLE":
            name = (self.sel or {}).get("name") or alt or (target if not self._looks_like_address(target) else "")
            addr = (self.sel or {}).get("address") or (target if self._looks_like_address(target) else "")
            S.setValue("ble_name", name)
            S.setValue("ble_addr", addr)
            if name or addr:
                self.sel = {"name": name, "address": addr}
                self._sel_text = name or addr
                self.ble_edit.setText(self._sel_text)
        elif m == "TCP":
            S.setValue("host", target)
        elif m == "Serial":
            S.setValue("port", target)
        self._update_ble_buttons()

    @staticmethod
    def _looks_like_address(s: str) -> bool:
        s = s.strip()
        return s.count(":") == 5 or (len(s) == 36 and s.count("-") == 4) or (len(s) == 17 and s.count("-") == 5)

    # ------------------------------------------------------------------ BLE scan / select / pair
    def _edited(self, text: str) -> None:
        if self.sel and text.strip() != self._sel_text:
            self.sel = None
        self._update_ble_buttons()

    def scan(self) -> None:
        if self.win.link_active() and self.mode() == "BLE":
            self.scan_lbl.setText("Disconnect first: a connected node stops advertising.")
            return
        self._scanned_once = True
        self.scanner.scan(timeout=8.0, all_devices=self.all_cb.isChecked())

    def _scan_started(self) -> None:
        self.scan_btn.setEnabled(False)
        self.scan_btn.setText("Scanning…")
        self.scan_lbl.setText("about 8 s")
        self.win.log("[ble] scanning…")

    def _scan_finished(self, devices: list, err: str) -> None:
        self.scan_btn.setEnabled(True)
        self.scan_btn.setText("Scan nearby")
        if err:
            self.scan_lbl.setText("Scan failed")
            self.pair_msg.setText(err)
            self.win.log(f"[ble] scan failed: {err}")
            return
        self.devices = devices
        saved_addr = (self.sel or {}).get("address", "")
        saved_name = (self.sel or {}).get("name", "")
        self.table.blockSignals(True)
        self.table.setRowCount(len(devices))
        pick = -1
        for i, d in enumerate(devices):
            is_saved = (saved_addr and d["address"] == saved_addr) or (saved_name and d["name"] == saved_name)
            name = (d["name"] or "(unnamed)") + ("   ★ saved" if is_saved else "")
            vals = [name, d["address"], _bars(d["rssi"])]
            for j, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                if not d["meshtastic"]:
                    it.setForeground(QColor(theme.MUTED))
                elif j == 0:
                    it.setForeground(QColor(theme.OK))
                self.table.setItem(i, j, it)
            if is_saved and pick < 0:
                pick = i
        self.table.blockSignals(False)
        if pick < 0 and len(devices) == 1 and not self.sel and not self.ble_edit.text().strip():
            pick = 0
        if pick >= 0:
            self.table.selectRow(pick)
        n_mesh = sum(1 for d in devices if d["meshtastic"])
        self.scan_lbl.setText(f"{n_mesh} Meshtastic node(s)" + (f", {len(devices) - n_mesh} other" if len(devices) > n_mesh else ""))
        if not devices:
            self.pair_msg.setText("Nothing found. Make sure the node is powered, Bluetooth is on, and the phone app is "
                                  "closed (a connected node stops advertising).")
        self.win.log(f"[ble] scan found {[(d['name'], d['address'], d['rssi']) for d in devices]}")

    def _row_selected(self) -> None:
        r = self.table.currentRow()
        if 0 <= r < len(self.devices):
            d = self.devices[r]
            self.sel = {"name": d["name"], "address": d["address"]}
            self._sel_text = d["name"] or d["address"]
            self.ble_edit.setText(self._sel_text)
            self._update_ble_buttons()

    def _update_ble_buttons(self) -> None:
        busy = self.win.link_active() or self.ops.busy
        has_addr = bool(self.sel and self.sel.get("address"))
        self.pair_btn.setEnabled(has_addr and not busy)
        self.unpair_btn.setEnabled(has_addr and not busy)
        saved = bool(str(self.win.settings.value("ble_name", "")) or str(self.win.settings.value("ble_addr", "")))
        self.forget_btn.setEnabled(saved)
        self.pair_btn.setToolTip("" if has_addr else "Scan and select a node first (pairing needs its address).")

    def _pair(self, op: str) -> None:
        if not (self.sel and self.sel.get("address")):
            return
        if op == "unpair":
            if QMessageBox.question(self, "Remove pairing",
                                    f"Remove the pairing with {self.sel.get('name') or self.sel['address']}?\n"
                                    "You will need to pair again before connecting.") != QMessageBox.Yes:
                return
        self.pair_msg.setText("Pairing… confirm the PIN in the OS prompt (shown on the node's screen)." if op == "pair"
                              else "Removing pairing…")
        self.win.log(f"[ble] {op} {self.sel['address']}")
        self.ops.pair(self.sel["address"]) if op == "pair" else self.ops.unpair(self.sel["address"])
        self._update_ble_buttons()

    def _op_done(self, op: str, ok: bool, msg: str) -> None:
        self.pair_msg.setText(msg)
        self.win.log(f"[ble] {msg}")
        self._update_ble_buttons()

    def _forget(self) -> None:
        S = self.win.settings
        S.setValue("ble_name", "")
        S.setValue("ble_addr", "")
        self.sel, self._sel_text = None, ""
        self.ble_edit.clear()
        self.table.clearSelection()
        self._update_ble_buttons()

    def refresh_ports(self) -> None:
        cur = self.port.currentData() if self.port.count() else str(self.win.settings.value("port", ""))
        self.port.clear()
        self.port.addItem("Auto-detect", "")
        for dev, desc in list_serial_ports():
            self.port.addItem(f"{dev} — {desc}", dev)
        self.port.setCurrentIndex(max(self.port.findData(cur), 0))

    # ------------------------------------------------------------------ connect button
    def _go(self) -> None:
        if self.win.link_active():
            self.win.disconnect_source()
        else:
            self.win.connect_source()

    def log(self, line: str) -> None:
        self.log_view.appendPlainText(line)

    def _copy_log(self) -> None:
        QApplication.clipboard().setText(self.log_view.toPlainText())

    # ------------------------------------------------------------------ live status
    def refresh(self) -> None:
        """Called every second (and on status changes) while the page is visible."""
        win = self.win
        mesh = win.source is win.mesh
        s = win.mesh.snapshot() if mesh else {}
        state = s.get("state") or ("connected" if win.source is win.demo else "idle")
        self.pill.setText(STATE_TEXT.get(state, state))
        self.pill.setProperty("state", state)
        repolish(self.pill)
        active = win.link_active()
        self.go.setText("Disconnect" if active else ("Connect" if self.mode() != "Demo" else "Start demo"))
        self.go.setObjectName("danger" if active else "primary")
        repolish(self.go)
        for w in (self.ble_edit, self.scan_btn, self.all_cb, self.table, self.host, self.port, *self.mode_group.buttons()):
            if w is self.scan_btn and self.scanner.busy:
                continue
            w.setEnabled(not active)
        self._update_ble_buttons()
        v = self.vals
        if not mesh:
            demo = win.source is win.demo
            for k in v:
                v[k].setText("–")
            if demo:
                v["device"].setText("Simulated nodes")
            self.err.setText("")
            self.retry_btn.setVisible(False)
            return
        gw = s.get("gateway", {})
        v["device"].setText(gw.get("long") or gw.get("short") or (self.sel or {}).get("name") or s.get("alt") or s.get("target") or "–")
        v["address"].setText(s.get("address") or s.get("target") or "–")
        v["hw"].setText(str(gw.get("hw") or "–"))
        bat, volt = gw.get("battery"), gw.get("voltage")
        v["power"].setText("–" if bat is None else ("externally powered" if bat > 100 else f"battery {bat}%")
                           + (f"  ({volt:.2f} V)" if volt else ""))
        now = time.time()
        v["up"].setText(_dur(now - s["since"]) if state == "connected" and s.get("since") else "–")
        v["last"].setText(f"{_dur(now - s['last_rx'])} ago" if s.get("last_rx") and s.get("packets") else
                          ("none yet" if state == "connected" else "–"))
        ports = ", ".join(f"{k.replace('_APP', '').replace('_', ' ').title()} {n}" for k, n in sorted(s.get("ports", {}).items()))
        v["packets"].setText(f"{s.get('packets', 0)}" + (f"   ({ports})" if ports else ""))
        v["readings"].setText(str(s.get("readings", 0)))
        v["re"].setText(str(s.get("reconnects", 0)))
        msg = ""
        if state in ("connecting", "reconnecting"):
            msg = f"<span style='color:{theme.WARN}'>Attempt {s.get('attempt', 1)}"
            if s.get("next_retry"):
                msg += f" failed — retrying in {s['next_retry']} s"
            else:
                msg += " — scanning and handshaking (up to about a minute)…"
            msg += "</span>"
        if s.get("error") and state != "connected":
            msg += f"<br><span style='color:{theme.BAD}'><b>{s['error']}</b></span>"
            if s.get("hint"):
                msg += f"<br><span style='color:{theme.MUTED}'>{s['hint']}</span>"
        if state == "connected" and s.get("packets", 0) == 0 and now - s.get("since", now) > 90:
            msg = (f"<span style='color:{theme.WARN}'>Connected but no packets yet. Sensor nodes broadcast about every "
                   f"30 s; check they are powered and on the same LoRa channel.</span>")
        self.err.setText(msg)
        self.retry_btn.setVisible(state in ("reconnecting", "error") and bool(s.get("next_retry") or state == "error"))
