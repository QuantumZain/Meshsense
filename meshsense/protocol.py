"""Payload definitions and parsing for the ADCUplink firmware JSON messages.

Firmware broadcasts (TEXT_MESSAGE_APP, every 30 s), one of:
  {"id","type":"air_quality","temp","hum","pm1","pm25","pm4","pm10","voc","nox","co2"}
  {"id","type":"sensor","temp","hum"}
  {"id","type":"propane","lfl","temp","alarm","err"}
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Metric:
    label: str
    unit: str
    decimals: int = 1


METRICS: dict[str, Metric] = {
    "temp": Metric("Temperature", "°C", 1),
    "hum": Metric("Humidity", "%RH", 0),
    "pm1": Metric("PM1.0", "µg/m³", 1),
    "pm25": Metric("PM2.5", "µg/m³", 1),
    "pm4": Metric("PM4.0", "µg/m³", 1),
    "pm10": Metric("PM10", "µg/m³", 1),
    "voc": Metric("VOC index", "", 0),
    "nox": Metric("NOx index", "", 0),
    "co2": Metric("CO₂ eq", "ppm", 0),
    "lfl": Metric("Propane", "%LFL", 2),
    "alarm": Metric("Alarm word", "", 0),
    "err": Metric("Error status", "", 0),
}

KIND_LABEL = {
    "air_quality": "Air quality (SEN66)",
    "sensor": "Temp / humidity (SHT31)",
    "propane": "Propane (AM4205)",
}

# Tiles shown in the detail view, in order.
TILE_KEYS = {
    "air_quality": ["co2", "pm25", "pm10", "pm1", "pm4", "voc", "nox", "temp", "hum"],
    "sensor": ["temp", "hum"],
    "propane": ["lfl", "temp", "alarm", "err"],
}

# Plots per kind: (title, y-unit, [keys])
PLOTS = {
    "air_quality": [
        ("Particulate matter", "µg/m³", ["pm1", "pm25", "pm4", "pm10"]),
        ("CO₂ equivalent", "ppm", ["co2"]),
        ("VOC / NOx index", "index", ["voc", "nox"]),
        ("Temperature", "°C", ["temp"]),
        ("Humidity", "%RH", ["hum"]),
    ],
    "sensor": [
        ("Temperature", "°C", ["temp"]),
        ("Humidity", "%RH", ["hum"]),
    ],
    "propane": [
        ("Propane concentration", "%LFL", ["lfl"]),
        ("Sensor temperature", "°C", ["temp"]),
    ],
}

# Order in which parameters appear in the Compare / Slideshow / History plots.
PARAM_ORDER = ["co2", "pm25", "pm10", "pm1", "pm4", "voc", "nox", "temp", "hum", "lfl"]

# Indicative (warn, alarm) bands for tile colouring. Tune to your application.
BANDS: dict[str, tuple[float, float]] = {
    "pm25": (15.0, 35.0),
    "pm10": (45.0, 100.0),
    "co2": (1000.0, 1500.0),
    "voc": (150.0, 250.0),
    "nox": (20.0, 100.0),
}


@dataclass
class Thresholds:
    lfl_warn: float = 10.0     # %LFL
    lfl_alarm: float = 20.0    # %LFL
    stale_s: float = 100.0     # ~3 missed 30 s broadcasts


def severity(key: str, value: float, th: Thresholds) -> int:
    """0 = ok, 1 = warning, 2 = alarm, -1 = no rating for this metric."""
    if key == "lfl":
        return 2 if value >= th.lfl_alarm else 1 if value >= th.lfl_warn else 0
    if key in ("alarm", "err"):
        return 2 if value != 0 else 0
    band = BANDS.get(key)
    if band is None:
        return -1
    return 2 if value >= band[1] else 1 if value >= band[0] else 0


@dataclass
class Reading:
    node: str
    kind: str
    ts: float
    values: dict[str, float]
    from_num: int | None = None
    rssi: float | None = None
    snr: float | None = None
    raw: str = ""
    persist: bool = True


def parse_payload(text: str, *, from_num=None, rssi=None, snr=None, ts=None) -> Reading | None:
    """Return a Reading if `text` is one of our JSON payloads, else None."""
    text = text.strip()
    if not text.startswith("{"):
        return None
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict) or "id" not in obj or "type" not in obj:
        return None
    values = {
        k: float(v)
        for k, v in obj.items()
        if k not in ("id", "type") and isinstance(v, (int, float)) and not isinstance(v, bool)
    }
    return Reading(
        node=str(obj["id"]),
        kind=str(obj["type"]),
        ts=ts if ts is not None else time.time(),
        values=values,
        from_num=from_num,
        rssi=rssi,
        snr=snr,
        raw=text,
    )


def parse_meshy_csv(path: str) -> list[Reading]:
    """Parse a readings.csv written by meshy.py (wide format, missing fields = 0).

    Header cells may be space-padded; timestamps are UTC ISO with a trailing Z.
    Kind is inferred per node from which columns are ever non-zero.
    """
    import csv
    from datetime import datetime

    with open(path, newline="", encoding="utf-8-sig") as f:
        rd = csv.reader(f)
        header = [h.strip().lower() for h in next(rd, [])]
        rows = [dict(zip(header, (c.strip() for c in line))) for line in rd if line]
    if "timestamp" not in header or "node" not in header:
        raise ValueError("not a meshy.py readings file (need 'timestamp' and 'node' columns)")
    sensor_cols = [h for h in header if h in METRICS]

    def num(x):
        try:
            return float(x)
        except (TypeError, ValueError):
            return 0.0

    by_node: dict[str, list[dict]] = {}
    for r in rows:
        by_node.setdefault(r["node"], []).append(r)
    out: list[Reading] = []
    for node, rs in by_node.items():
        used = {c for c in sensor_cols if any(num(r.get(c)) != 0 for r in rs)}
        if "lfl" in used:
            kind, keys = "propane", ["lfl", "temp"]
        elif used & {"co2", "pm1", "pm25", "pm4", "pm10", "voc", "nox"}:
            kind, keys = "air_quality", ["temp", "hum", "pm1", "pm25", "pm4", "pm10", "voc", "nox", "co2"]
        else:
            kind, keys = "sensor", ["temp", "hum"]
        keys = [k for k in keys if k in sensor_cols]
        for r in rs:
            try:
                ts = datetime.fromisoformat(r["timestamp"].replace("Z", "+00:00")).timestamp()
            except ValueError:
                continue
            out.append(Reading(node, kind, ts, {k: num(r.get(k)) for k in keys}))
    out.sort(key=lambda r: r.ts)
    return out


def fmt(key: str, value: float) -> str:
    m = METRICS.get(key)
    d = m.decimals if m else 1
    return f"{value:.{d}f}"
