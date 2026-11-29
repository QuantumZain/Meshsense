"""Bluetooth helpers that sit beside the meshtastic library.

* BleScanner  - scan with signal strength (bleak, like the BLE scanner app), flags real Meshtastic nodes
* BleOps      - OS-level pair / unpair (bleak), run off the GUI thread
* explain()   - turns BLE / meshtastic exceptions into a plain-English message + what to try + whether retrying is pointless
"""
from __future__ import annotations

import asyncio
import threading

from PySide6.QtCore import QObject, Signal

# GATT service every Meshtastic node advertises (same constant the meshtastic library filters on)
SERVICE_UUID = "6ba1b218-15a8-461f-9fa8-5dcae273eafd"

PAIR_STEPS = (
    "1. Put the node's Bluetooth in pairing mode (Heltec V3: it shows a 6-digit PIN on its screen; the default is 123456).\n"
    "2. Pair it once in the OS Bluetooth settings (or with the Pair button here), and enter the PIN.\n"
    "3. Remove any other paired Meshtastic entries from the OS list.\n"
    "4. Close the Meshtastic phone app: a node accepts only one BLE client at a time and stops advertising while it is connected."
)


def explain(exc: BaseException) -> tuple[str, str, bool]:
    """-> (short message, what to try, fatal). Fatal means retrying automatically cannot help."""
    text = f"{type(exc).__name__}: {exc}"
    low = text.lower()
    kind = getattr(exc, "kind", None)
    name = type(exc).__name__
    if isinstance(exc, ImportError):
        return ("Missing Python package", "pip install \"meshtastic[ble]\" bleak", True)
    if kind == "multiple_devices" or "more than one meshtastic" in low:
        return ("More than one matching node",
                "Select the exact device in the list (its address is unique), or remove duplicate paired entries.", True)
    if kind == "device_not_found" or "no meshtastic ble peripheral" in low:
        return ("Node not found",
                "Is it powered and in range? A node already connected to the phone app (or another computer) stops "
                "advertising: close that connection first.", False)
    if name == "BleakBluetoothNotAvailableError" or "turned off" in low or "no bluetooth adapter" in low \
            or "no adapter" in low or "adapter" in low and "not" in low:
        return ("Bluetooth is off or no adapter was found", "Turn Bluetooth on (and plug in the adapter), then retry.", False)
    if "permission" in low or "not authorized" in low or "access denied" in low:
        return ("Bluetooth permission denied",
                "macOS: System Settings > Privacy & Security > Bluetooth, allow your terminal / Python. "
                "Linux: add your user to the 'bluetooth' group.", True)
    if kind == "write_error" or "error writing ble" in low or "pin" in low and "pair" in low:
        return ("Node refused the connection (not paired?)",
                "Pair it in the OS Bluetooth settings and enter the PIN shown on the node; remove old paired "
                "Meshtastic entries; close the phone app.", False)
    if "timed out waiting for connection completion" in low or "timed out waiting for interface config" in low \
            or "waiting for channels" in low:
        return ("Connected, but the node did not answer",
                "Remove the pairing in the OS Bluetooth settings and pair again. Make sure no other app is connected.",
                False)
    if "org.bluez" in low or name == "BleakDBusError":
        return ("BlueZ (Linux Bluetooth) error",
                "Try: bluetoothctl remove <address>, then pair again; or sudo systemctl restart bluetooth.", False)
    if "inprogress" in low or "already in progress" in low or "already connected" in low:
        return ("Bluetooth is busy", "Another connection attempt is running. Wait a few seconds; if it persists, "
                                     "restart the Bluetooth service.", False)
    if "not connected" in low or "disconnected" in low:
        return ("Link dropped", "", False)
    if isinstance(exc, TimeoutError) or "timeout" in low or "timed out" in low:
        return ("Timed out", "The node may be out of range or busy with another client.", False)
    if "name or service not known" in low or "gaierror" in low or "nodename nor servname" in low:
        return ("Host not found", "Check the hostname / IP address.", False)
    if isinstance(exc, (PermissionError,)) or "could not open port" in low:
        return ("Cannot open the serial port", "Is another program using it? On Linux add your user to 'dialout'.", False)
    return (f"{name}: {exc}"[:140], "", False)


def _loop_run(coro_factory):
    """Run a bleak coroutine in this (non-GUI) thread with its own event loop, like the original BLE scanner app."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(coro_factory())
    finally:
        try:
            loop.close()
        except Exception:
            pass


class BleScanner(QObject):
    started = Signal()
    finished = Signal(list, str)   # devices [{name,address,rssi,meshtastic}], error message ("" if ok)

    def __init__(self):
        super().__init__()
        self.busy = False

    def scan(self, timeout: float = 8.0, all_devices: bool = False) -> None:
        if self.busy:
            return
        self.busy = True
        self.started.emit()
        threading.Thread(target=self._work, args=(timeout, all_devices), daemon=True, name="BleScan").start()

    def _work(self, timeout: float, all_devices: bool) -> None:
        out: list[dict] = []
        err = ""
        try:
            from bleak import BleakScanner

            async def go():
                return await BleakScanner.discover(timeout=timeout, return_adv=True)

            found = _loop_run(go)
            for addr, (dev, adv) in found.items():
                uuids = [str(u).lower() for u in (getattr(adv, "service_uuids", None) or [])]
                mesh = SERVICE_UUID in uuids
                if not mesh and not all_devices:
                    continue
                out.append({"name": dev.name or getattr(adv, "local_name", None) or "",
                            "address": dev.address, "rssi": getattr(adv, "rssi", None), "meshtastic": mesh})
            out.sort(key=lambda d: (not d["meshtastic"], -(d["rssi"] if d["rssi"] is not None else -999)))
        except Exception as e:  # noqa: BLE001
            title, hint, _ = explain(e)
            err = title + (f" - {hint}" if hint else "")
        self.busy = False
        self.finished.emit(out, err)


class BleOps(QObject):
    """Pair / unpair through the operating system, the same way the original scanner app did."""
    done = Signal(str, bool, str)   # op ("pair"|"unpair"), ok, message

    def __init__(self):
        super().__init__()
        self.busy = False

    def pair(self, address: str) -> None:
        self._start("pair", address)

    def unpair(self, address: str) -> None:
        self._start("unpair", address)

    def _start(self, op: str, address: str) -> None:
        if self.busy:
            return
        self.busy = True
        threading.Thread(target=self._work, args=(op, address), daemon=True, name=f"Ble{op}").start()

    def _work(self, op: str, address: str) -> None:
        ok, msg = False, ""
        try:
            from bleak import BleakClient, BleakScanner

            async def go():
                dev = await BleakScanner.find_device_by_address(address, timeout=10.0)
                if dev is None:
                    raise RuntimeError("Device not found: is it powered, in range and not connected to another app?")
                client = BleakClient(dev)
                await client.connect()
                try:
                    if op == "pair":
                        await client.pair()
                    else:
                        await client.unpair()
                finally:
                    try:
                        await client.disconnect()
                    except Exception:
                        pass

            _loop_run(go)
            ok = True
            msg = "Paired. You can connect now." if op == "pair" else "Pairing removed."
        except NotImplementedError:
            msg = ("This platform pairs automatically on first connect (an OS prompt appears; enter the PIN). "
                   "To remove a pairing use the OS Bluetooth settings.")
        except Exception as e:  # noqa: BLE001
            title, hint, _ = explain(e)
            msg = f"{op.capitalize()} failed: {title}" + (f" - {hint}" if hint else "")
        self.busy = False
        self.done.emit(op, ok, msg)
