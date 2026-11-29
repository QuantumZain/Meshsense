"""In-memory time series keyed by (node, metric), with gap-aware, spike-preserving output for plotting."""
from __future__ import annotations

import numpy as np

MIN_GAP_S = 150.0   # never call a gap shorter than this (firmware broadcasts every 30 s)
GAP_FACTOR = 5.0    # ...or shorter than this many typical sample intervals
EMPTY = (np.array([]), np.array([]))


class SeriesBank:
    def __init__(self) -> None:
        self._ts: dict[tuple[str, str], list[float]] = {}
        self._v: dict[tuple[str, str], list[float]] = {}
        self._unsorted: set[tuple[str, str]] = set()
        self._cache: dict[tuple[str, str], tuple[int, np.ndarray, np.ndarray]] = {}

    def clear(self) -> None:
        self._ts.clear(); self._v.clear(); self._unsorted.clear(); self._cache.clear()

    def add(self, r) -> None:
        for k, v in r.values.items():
            key = (r.node, k)
            t = self._ts.setdefault(key, [])
            if t and r.ts < t[-1]:
                self._unsorted.add(key)
            t.append(r.ts)
            self._v.setdefault(key, []).append(v)

    def drop_node(self, node: str) -> None:
        for key in [k for k in self._ts if k[0] == node]:
            self._ts.pop(key); self._v.pop(key, None); self._cache.pop(key, None); self._unsorted.discard(key)

    def has(self, node: str, metric: str) -> bool:
        return bool(self._ts.get((node, metric)))

    def _arrays(self, key):
        t = self._ts.get(key)
        if not t:
            return None
        c = self._cache.get(key)
        if c and c[0] == len(t) and key not in self._unsorted:
            return c[1], c[2]
        x = np.asarray(t, dtype=float)
        y = np.asarray(self._v[key], dtype=float)
        if key in self._unsorted:
            o = np.argsort(x, kind="stable")
            x, y = x[o], y[o]
            self._ts[key], self._v[key] = x.tolist(), y.tolist()
            self._unsorted.discard(key)
        self._cache[key] = (len(x), x, y)
        return x, y

    def get(self, node: str, metric: str, lo: float | None = None, hi: float | None = None,
            max_points: int = 4000):
        """(x, y) for plotting. NaN is inserted wherever data is missing for a long stretch, so a
        'finite'-connected line shows an empty stretch instead of a misleading straight segment."""
        arr = self._arrays((node, metric))
        if arr is None:
            return EMPTY
        x, y = arr
        i0 = 0 if lo is None else int(np.searchsorted(x, lo, side="left"))
        i1 = len(x) if hi is None else int(np.searchsorted(x, hi, side="right"))
        x, y = x[i0:i1], y[i0:i1]
        n = len(x)
        if n < 2:
            return x, y
        dt = np.diff(x)
        gap = max(MIN_GAP_S, GAP_FACTOR * float(np.median(dt)))
        seg = np.concatenate(([0], np.cumsum(dt > gap)))
        if n > max_points:  # min/max per bucket keeps spikes (e.g. a gas leak) visible
            nb = max_points // 2
            bs = n // nb
            m = nb * bs
            blocks = y[:m].reshape(nb, bs)
            base = np.arange(nb) * bs
            keep = np.unique(np.concatenate([base + blocks.argmin(axis=1), base + blocks.argmax(axis=1), [0, n - 1]]))
            x, y, seg = x[keep], y[keep], seg[keep]
        brk = np.nonzero(np.diff(seg))[0]
        if brk.size:
            x = np.insert(x, brk + 1, x[brk] + 1.0)
            y = np.insert(y, brk + 1, np.nan)
        return x, y
