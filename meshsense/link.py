"""Data sources: a live Meshtastic connection and a simulator.

Both expose the same Qt signals so the UI does not care where data comes from.

MeshLink mirrors the original meshy.py flow (subscribe to "meshtastic.receive", keep TEXT_MESSAGE_APP JSON,
BLEInterface(address=<name or MAC>)) and adds what the library lacks: automatic reconnect with back-off,
a silent-link watchdog, clean-up of half-open BLE connections, and a status snapshot for the UI.
"""
from __future__ import annotations

import logging
import math
import random
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal

from .ble import explain
from .protocol import Reading, parse_payload


def list_serial_ports() -> list[tuple[str, str]]:
    try:
        from serial.tools import list_ports
    except Exception:
        return []
    return [(p.device, p.description) for p in list_ports.comports()]


class Source(QObject):
    reading = Signal(object)      # Reading
    status = Signal(str, str)     # state ("idle"|"connecting"|"reconnecting"|"connected"|"error"), message
    message = Signal(str)         # log line

    def start(self, mode: str, target: str, alt: str = "") -> None: ...
    def stop(self, wait: float = 0.0, quiet: bool = False) -> None: ...
    def nodes(self) -> dict: return {}
    def snapshot(self) -> dict: return {}


class _LogBridge(logging.Handler):
    """Forward the meshtastic library's own log lines (scan progress, warnings) to the activity log."""

    def __init__(self, emit):
        super().__init__(level=logging.INFO)
        self._emit = emit

    def emit(self, record):  # noqa: A003
        try:
            self._emit(f"[lib] {record.getMessage()}")
        except Exception:
            pass


def _safe_ble(BLEInterface):
    """BLEInterface whose failed constructor always disconnects.

    The library only cleans up for BLEError; a handshake timeout would otherwise leave the Bluetooth link
    open with no handle to close it, and every later attempt would fail with 'already connected / in progress'."""

    class SafeBLE(BLEInterface):
        def __init__(self, *a, **kw):
            try:
                super().__init__(*a, **kw)
            except BaseException:
                try:
                    self.close()
                except Exception:
                    pass
                raise

    return SafeBLE


class MeshLink(Source):
    """Meshtastic python API over BLE, serial or TCP, with automatic reconnect."""

    BACKOFF = (3, 5, 10, 15, 30)   # seconds between attempts; the last value repeats

    def __init__(self):
        super().__init__()
        self.iface = None
        self.auto_reconnect = True
        self.silent_s = 15 * 60        # reconnect when no packet at all arrived for this long (0 = never)
        self._subscribed = False
        self._gen = 0
        self._running = False
        self._connect_lock = threading.Lock()   # one connection attempt at a time (BLE adapters dislike parallel ones)
        self._wake = threading.Event()          # set -> skip the current back-off wait
        self._lost = threading.Event()          # set -> the link dropped
        self._sl = threading.Lock()
        self._snap = self._blank()
        self._bridge = _LogBridge(self.message.emit)

    # --- status snapshot for the UI ---------------------------------------
    @staticmethod
    def _blank() -> dict:
        return {"state": "idle", "mode": "", "target": "", "alt": "", "attempt": 0, "next_retry": 0, "error": "",
                "hint": "", "address": "", "gateway": {}, "since": 0.0, "last_rx": 0.0, "packets": 0,
                "readings": 0, "ports": {}, "reconnects": 0, "was_connected": False}

    def _set(self, **kw) -> None:
        with self._sl:
            self._snap.update(kw)

    def snapshot(self) -> dict:
        with self._sl:
            s = dict(self._snap)
            s["ports"] = dict(s["ports"])
            s["gateway"] = dict(s["gateway"])
        return s

    # --- lifecycle ---------------------------------------------------------
    def configure(self, auto_reconnect: bool, silent_s: float) -> None:
        self.auto_reconnect = bool(auto_reconnect)
        self.silent_s = max(0.0, float(silent_s))

    def start(self, mode: str, target: str, alt: str = "") -> None:
        self.stop(quiet=True)
        self._gen += 1
        gen = self._gen
        self._running = True
        self._lost.clear()
        self._wake.clear()
        self._snap = self._blank()
        self._set(state="connecting", mode=mode, target=target, alt=alt)
        try:
            self._subscribe()
        except Exception as e:  # noqa: BLE001 - e.g. pypubsub missing
            title, hint, _ = explain(e)
            self._running = False
            self._set(state="error", error=title, hint=hint)
            self.status.emit("error", title)
            return
        self.status.emit("connecting", f"Connecting ({mode})…")
        threading.Thread(target=self._run, args=(mode, target, alt, gen), daemon=True, name="MeshLink").start()

    def retry_now(self) -> None:
        self._wake.set()

    def stop(self, wait: float = 0.0, quiet: bool = False) -> None:
        self._gen += 1
        self._running = False
        self._wake.set()
        self._lost.set()
        iface, self.iface = self.iface, None
        t = None
        if iface is not None:
            t = threading.Thread(target=self._close, args=(iface,), daemon=True, name="MeshClose")
            t.start()
        if t is not None and wait:
            t.join(wait)
        self._set(state="idle", next_retry=0)
        if not quiet:
            self.status.emit("idle", "Disconnected")

    @staticmethod
    def _close(iface) -> None:
        try:
            iface.close()
        except Exception:
            pass

    def _subscribe(self) -> None:
        if self._subscribed:
            return
        from pubsub import pub
        # Same topic as meshy.py: everything the library receives, filtered to text messages below.
        pub.subscribe(self._on_receive, "meshtastic.receive")
        pub.subscribe(self._on_lost, "meshtastic.connection.lost")
        pub.subscribe(self._on_established, "meshtastic.connection.established")
        lg = logging.getLogger("meshtastic")
        if lg.level in (logging.NOTSET, logging.WARNING) or lg.level > logging.INFO:
            lg.setLevel(logging.INFO)
        lg.addHandler(self._bridge)
        self._subscribed = True

    # --- worker thread -----------------------------------------------------
    def _alive(self, gen: int) -> bool:
        return gen == self._gen and self._running

    def _delay(self, attempt: int) -> int:
        return self.BACKOFF[min(max(attempt, 1), len(self.BACKOFF)) - 1]

    def _sleep(self, gen: int, secs: int) -> bool:
        """Back-off wait that stops early on stop() or retry_now(). False when the link was stopped."""
        for i in range(secs):
            if not self._alive(gen):
                return False
            self._set(next_retry=secs - i)
            if self._wake.wait(1.0):
                self._wake.clear()
                break
        self._set(next_retry=0)
        return self._alive(gen)

    def _run(self, mode: str, target: str, alt: str, gen: int) -> None:
        attempt = 0
        while self._alive(gen):
            attempt += 1
            again = self._snap["was_connected"]
            self._set(state="reconnecting" if again else "connecting", attempt=attempt, next_retry=0)
            if again or attempt > 1:
                self.status.emit("reconnecting" if again else "connecting", f"Reconnecting (attempt {attempt})…")
            iface, err = None, None
            try:
                with self._connect_lock:
                    if not self._alive(gen):
                        return
                    iface = self._open(mode, target, alt)
            except Exception as e:  # noqa: BLE001 - surface any driver error to the UI
                err = e
            if not self._alive(gen):
                if iface is not None:
                    self._close(iface)
                return
            if err is not None:
                title, hint, fatal = explain(err)
                self._set(error=title, hint=hint)
                self.message.emit(f"[link] {title}" + (f"  ->  {hint}" if hint else "") + f"   ({type(err).__name__}: {err})"[:300])
                if fatal or not self.auto_reconnect:
                    self._running = False
                    self._set(state="error")
                    self.status.emit("error", title)
                    return
                self.status.emit("reconnecting", f"{title} - retrying in {self._delay(attempt)} s")
                if not self._sleep(gen, self._delay(attempt)):
                    return
                continue

            # ---- connected
            self.iface = iface
            self._lost.clear()
            gw = self._gateway(iface)
            with self._sl:
                if self._snap["was_connected"]:
                    self._snap["reconnects"] += 1
                self._snap.update(state="connected", was_connected=True, since=time.time(), attempt=0, next_retry=0,
                                  gateway=gw, error="", hint="", last_rx=time.time(),
                                  address=self._address(iface) or self._snap["address"])
            name = gw.get("long") or gw.get("short") or target or "node"
            self.status.emit("connected", f"Connected to {name}")
            reason = self._watch(gen)
            if not self._alive(gen):
                return
            lost, self.iface = self.iface, None
            if lost is not None:
                t = threading.Thread(target=self._close, args=(lost,), daemon=True)
                t.start()
                t.join(8.0)
            self._set(error=reason)
            self.message.emit(f"[link] {reason}")
            if not self.auto_reconnect:
                self._running = False
                self._set(state="error")
                self.status.emit("error", reason)
                return
            attempt = 0
            self._set(state="reconnecting")
            self.status.emit("reconnecting", f"{reason} - reconnecting in {self._delay(1)} s")
            if not self._sleep(gen, self._delay(1)):
                return

    def _open(self, mode: str, target: str, alt: str):
        if mode == "Serial":
            from meshtastic.serial_interface import SerialInterface
            return SerialInterface(devPath=target or None)
        if mode == "TCP":
            from meshtastic.tcp_interface import TCPInterface
            return TCPInterface(hostname=target)
        if mode == "BLE":
            from meshtastic.ble_interface import BLEInterface
            Safe = _safe_ble(BLEInterface)
            # Try the address first (unique), then the name (survives an address change); blank = the only node in range.
            cands = [c for c in dict.fromkeys([target, alt]) if c] or [None]
            last: Exception | None = None
            for i, c in enumerate(cands):
                try:
                    self.message.emit(f"[ble] connecting to {c or 'the only Meshtastic node in range'} "
                                      f"(scan ~10 s, then handshake)…")
                    return Safe(address=c)
                except Exception as e:  # noqa: BLE001
                    last = e
                    if getattr(e, "kind", None) == BLEInterface.BLEError.DEVICE_NOT_FOUND and i < len(cands) - 1:
                        continue
                    raise
            raise last  # pragma: no cover
        raise ValueError(f"unknown mode {mode}")

    def _watch(self, gen: int) -> str:
        """Block while connected. Returns why the link ended."""
        while self._alive(gen):
            if self._lost.wait(1.0):
                return "Connection lost"
            s = self.silent_s
            if s and time.time() - self._snap["last_rx"] > s:
                return f"No packets for {int(s // 60)} min (link stalled?)"
        return "stopped"

    @staticmethod
    def _address(iface) -> str:
        try:
            return str(iface.client.bleak_client.address)
        except Exception:
            return ""

    @staticmethod
    def _gateway(iface) -> dict:
        try:
            mi = iface.getMyNodeInfo() or {}
            u = mi.get("user", {}) or {}
            dm = mi.get("deviceMetrics", {}) or {}
            return {"long": u.get("longName"), "short": u.get("shortName"), "hw": u.get("hwModel"), "id": u.get("id"),
                    "num": mi.get("num"), "battery": dm.get("batteryLevel"), "voltage": dm.get("voltage")}
        except Exception:
            return {}

    # --- pubsub callbacks (run on the meshtastic reader thread) ----------
    def _on_receive(self, packet, interface):
        if not self._running:
            return
        try:
            now = time.time()
            dec = packet.get("decoded", {}) or {}
            port = dec.get("portnum") or "ENCRYPTED"
            with self._sl:
                self._snap["last_rx"] = now
                self._snap["packets"] += 1
                self._snap["ports"][port] = self._snap["ports"].get(port, 0) + 1
            if port != "TEXT_MESSAGE_APP":
                return  # e.g. NODEINFO_APP / TELEMETRY_APP: counted above, not sensor data
            text = dec.get("text")
            if not text:
                return
            # Prefer the receiving node's own timestamp: after (re)connecting the node can flush queued packets in a
            # burst, and arrival time would stamp them all "now".
            rx = packet.get("rxTime")
            ts = rx if isinstance(rx, (int, float)) and 1.6e9 < rx <= now + 60 else now
            r = parse_payload(text, from_num=packet.get("from"), rssi=packet.get("rxRssi"),
                              snr=packet.get("rxSnr"), ts=ts)
            if r:
                with self._sl:
                    self._snap["readings"] += 1
                self.reading.emit(r)
            else:
                self.message.emit(f"[rx] non-sensor text from {packet.get('fromId')}: {text[:80]}")
        except Exception as e:  # noqa: BLE001
            self.message.emit(f"[rx] receive error: {e}")

    def _on_lost(self, interface):
        if self.iface is not None and interface is self.iface:
            self._lost.set()

    def _on_established(self, interface):
        self.message.emit("[link] node reported: connection established")

    # --- node table for names / battery ----------------------------------
    def nodes(self) -> dict:
        iface = self.iface
        out: dict = {}
        if iface is None:
            return out
        try:
            for n in list(iface.nodes.values()):
                user = n.get("user", {}) or {}
                dm = n.get("deviceMetrics", {}) or {}
                out[n.get("num")] = {
                    "short": user.get("shortName"),
                    "long": user.get("longName"),
                    "battery": dm.get("batteryLevel"),
                    "voltage": dm.get("voltage"),
                    "snr": n.get("snr"),
                    "last_heard": n.get("lastHeard"),
                }
        except Exception:
            pass
        return out


class DemoSource(Source):
    """Simulated nodes so the UI can be used/tested without hardware."""

    NODES = [("DM01", "air_quality"), ("DM02", "propane"), ("DM03", "sensor")]
    PERIOD = 2.0   # seconds between simulated broadcasts
    SEED_S = 15.0  # spacing of the seeded history

    def __init__(self):
        super().__init__()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._rng = random.Random(7)

    def start(self, mode: str, target: str, alt: str = "") -> None:
        self.status.emit("connected", "Demo mode (simulated nodes)")
        now = time.time()
        for i in range(160, 0, -1):
            for node, kind in self.NODES:
                self.reading.emit(self._make(node, kind, now - i * self.SEED_S))
        self._tick()
        self._timer.start(int(self.PERIOD * 1000))

    def stop(self, wait: float = 0.0, quiet: bool = False) -> None:
        self._timer.stop()
        if not quiet:
            self.status.emit("idle", "Disconnected")

    def _tick(self) -> None:
        now = time.time()
        for node, kind in self.NODES:
            self.reading.emit(self._make(node, kind, now))

    def _make(self, node: str, kind: str, ts: float) -> Reading:
        g = self._rng.gauss
        v: dict[str, float]
        if kind == "air_quality":
            pm25 = max(1.0, 12 + 8 * math.sin(ts / 600) + g(0, 1.2))
            v = {
                "temp": 22.5 + 1.5 * math.sin(ts / 900) + g(0, 0.05),
                "hum": 45 + 6 * math.sin(ts / 1100) + g(0, 0.3),
                "pm1": pm25 * 0.6, "pm25": pm25, "pm4": pm25 * 1.25, "pm10": pm25 * 1.5,
                "voc": max(1, 110 + 60 * math.sin(ts / 500) + g(0, 4)),
                "nox": max(1, 4 + 3 * math.sin(ts / 700) + g(0, 0.5)),
                "co2": 650 + 450 * math.sin(ts / 800) ** 2 + g(0, 12),
            }
        elif kind == "propane":
            phase = ts % 900
            lfl = 1.2 + 0.5 * math.sin(ts / 300) + g(0, 0.05)
            if phase < 150:  # periodic simulated leak
                lfl += 24 * math.sin(math.pi * phase / 150)
            v = {"lfl": max(0.0, lfl), "temp": 19 + 0.8 * math.sin(ts / 1200) + g(0, 0.05),
                 "alarm": 1.0 if lfl >= 20 else 0.0, "err": 0.0}
        else:
            v = {"temp": 18 + 2 * math.sin(ts / 1000) + g(0, 0.05), "hum": 55 + 5 * math.sin(ts / 1300) + g(0, 0.3)}
        return Reading(node, kind, ts, v, from_num=None, rssi=-90 + g(0, 3), snr=7 + g(0, 1), persist=False)
