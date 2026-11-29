"""SQLite persistence: every reading (tagged by node) plus per-node metadata."""
from __future__ import annotations

import csv
import json
import sqlite3
import threading
import time

from .protocol import METRICS, Reading


class Store:
    def __init__(self, path: str, keep_days: int = 0):
        self.path = path
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            ex = self._db.execute
            ex(
                "CREATE TABLE IF NOT EXISTS readings ("
                "ts REAL, node TEXT, kind TEXT, data TEXT, rssi REAL, snr REAL, from_num INTEGER)"
            )
            try:
                ex("ALTER TABLE readings ADD COLUMN imported INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass  # already there
            ex("CREATE INDEX IF NOT EXISTS ix_node_ts ON readings(node, ts)")
            ex("CREATE INDEX IF NOT EXISTS ix_ts ON readings(ts)")
            ex(
                "CREATE TABLE IF NOT EXISTS nodes ("
                "node TEXT PRIMARY KEY, alias TEXT DEFAULT '', notes TEXT DEFAULT '', "
                "hidden INTEGER DEFAULT 0, color TEXT DEFAULT '')"
            )
            self._db.commit()
        self.purge(keep_days)

    # ------------------------------------------------------------ readings
    def purge(self, keep_days: int) -> int:
        """Delete readings older than keep_days (0 = keep forever)."""
        if keep_days <= 0:
            return 0
        with self._lock:
            cur = self._db.execute("DELETE FROM readings WHERE ts < ?", (time.time() - keep_days * 86400,))
            self._db.commit()
            return cur.rowcount

    def add(self, r: Reading) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO readings VALUES (?,?,?,?,?,?,?,0)",
                (r.ts, r.node, r.kind, json.dumps(r.values), r.rssi, r.snr, r.from_num),
            )
            self._db.commit()

    def add_imported(self, readings: list[Reading]) -> list[Reading]:
        """Insert imported readings, skipping ones already stored. Returns the ones added."""
        added = []
        with self._lock:
            for r in readings:
                if self._db.execute("SELECT 1 FROM readings WHERE node=? AND ts=?", (r.node, r.ts)).fetchone():
                    continue
                self._db.execute(
                    "INSERT INTO readings VALUES (?,?,?,?,?,?,?,1)",
                    (r.ts, r.node, r.kind, json.dumps(r.values), r.rssi, r.snr, r.from_num),
                )
                added.append(r)
            self._db.commit()
        return added

    @staticmethod
    def _rows(rows) -> list[Reading]:
        return [Reading(n, k, ts, json.loads(d), fn, rssi, snr) for ts, n, k, d, rssi, snr, fn in rows]

    def history(self, since: float = 0.0, until: float | None = None, node: str | None = None) -> list[Reading]:
        q = "SELECT ts,node,kind,data,rssi,snr,from_num FROM readings WHERE ts >= ?"
        args: list = [since]
        if until is not None:
            q += " AND ts < ?"
            args.append(until)
        if node:
            q += " AND node = ?"
            args.append(node)
        q += " ORDER BY ts"
        with self._lock:
            return self._rows(self._db.execute(q, args).fetchall())

    def last_per_node(self) -> dict[str, Reading]:
        q = (
            "SELECT r.ts,r.node,r.kind,r.data,r.rssi,r.snr,r.from_num FROM readings r "
            "JOIN (SELECT node, MAX(ts) m FROM readings GROUP BY node) x ON r.node=x.node AND r.ts=x.m"
        )
        with self._lock:
            rows = self._rows(self._db.execute(q).fetchall())
        return {r.node: r for r in rows}

    def node_stats(self) -> dict[str, tuple[int, float, float]]:
        with self._lock:
            rows = self._db.execute("SELECT node, COUNT(*), MIN(ts), MAX(ts) FROM readings GROUP BY node").fetchall()
        return {n: (c, a, b) for n, c, a, b in rows}

    def day_counts(self, node: str | None = None) -> list[tuple[str, int]]:
        q = "SELECT strftime('%Y-%m-%d', ts, 'unixepoch', 'localtime') d, COUNT(*) FROM readings"
        args: list = []
        if node:
            q += " WHERE node = ?"
            args.append(node)
        q += " GROUP BY d ORDER BY d"
        with self._lock:
            return [(d, c) for d, c in self._db.execute(q, args).fetchall()]

    # ------------------------------------------------------------ node metadata
    def load_meta(self) -> dict[str, dict]:
        with self._lock:
            rows = self._db.execute("SELECT node, alias, notes, hidden, color FROM nodes").fetchall()
        return {n: {"alias": a or "", "notes": no or "", "hidden": bool(h), "color": c or ""} for n, a, no, h, c in rows}

    def set_meta(self, node: str, alias: str, notes: str, hidden: bool, color: str) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO nodes(node, alias, notes, hidden, color) VALUES (?,?,?,?,?) "
                "ON CONFLICT(node) DO UPDATE SET alias=excluded.alias, notes=excluded.notes, "
                "hidden=excluded.hidden, color=excluded.color",
                (node, alias, notes, int(hidden), color),
            )
            self._db.commit()

    def delete_node(self, node: str) -> int:
        with self._lock:
            cur = self._db.execute("DELETE FROM readings WHERE node = ?", (node,))
            self._db.execute("DELETE FROM nodes WHERE node = ?", (node,))
            self._db.commit()
            return cur.rowcount

    # ------------------------------------------------------------ export
    def export_csv(self, node: str | None, path: str, since: float = 0.0, until: float | None = None) -> int:
        rows = self.history(since, until, node)
        keys = [k for k in METRICS if any(k in r.values for r in rows)]
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["timestamp_local", "unix_ts", "node", "kind", *keys, "rssi", "snr"])
            for r in rows:
                iso = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r.ts))
                w.writerow([iso, f"{r.ts:.0f}", r.node, r.kind, *[r.values.get(k, "") for k in keys], r.rssi, r.snr])
        return len(rows)

    def close(self) -> None:
        with self._lock:
            self._db.close()
