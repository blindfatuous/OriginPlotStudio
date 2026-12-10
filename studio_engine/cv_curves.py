"""Locate the last complete measured CV loop in acquisition order."""
import re

import numpy as np

from .data_importer import NeedsInput, grouping_values
from .electrochem_analysis import turning_points
from . import rust_core


def _cycle_blocks(ds):
    col = ds.mapping.get('cycle')
    if not col:
        return [(0, len(ds.frame))]
    ids = grouping_values(ds, 'cycle')
    if ids.isna().any():
        raise NeedsInput(f'{ds.path.name} 的循环编号含空值。')
    cuts = np.flatnonzero(ids.to_numpy()[1:] != ids.to_numpy()[:-1]) + 1
    edges = np.r_[0, cuts, len(ids)]
    if ids.iloc[edges[:-1]].duplicated().any():
        raise NeedsInput(f'{ds.path.name} 的同一循环编号出现在不连续的区间。')
    return list(zip(edges[:-1], edges[1:]))


def _cutoffs(v, low, high, tol):
    """Keep the extreme measured point of each consecutive visit to one cutoff."""
    visits = []
    for i in turning_points(v):
        if abs(v[i] - low) <= tol:
            side = -1
        elif abs(v[i] - high) <= tol:
            side = 1
        else:
            continue
        if visits and visits[-1][0] == side:
            if side * v[i] > side * v[visits[-1][1]]:
                visits[-1] = (side, i)
        else:
            visits.append((side, i))
    return visits


def _ascending_crossing(v, start, stop, anchor, tol):
    segment = v[start:stop + 1]
    if not len(segment) or segment[0] > anchor + tol or segment[-1] < anchor - tol:
        return None
    # Select the nearest measured sample on the return through the initial potential.
    return start + int(np.argmin(np.abs(segment - anchor)))


def _last_loop(v, low, high, anchor, tol):
    visits = _cutoffs(v, low, high, tol)
    if abs(anchor - low) <= tol:
        for i in range(len(visits) - 3, -1, -1):
            if visits[i][0] == -1:
                a, b = visits[i][1], visits[i+2][1]
                # Start on departure if adjacent cycles duplicate their
                # shared vertex. An initial hold belongs to the first scan.
                if np.all(v[:a] == v[a]):
                    a = 0
                else:
                    while a+1 < b and v[a+1] == v[a]:
                        a += 1
                while b+1 < len(v) and v[b+1] == v[b]:
                    b += 1
                return a, b
        return None
    # For a scan started inside the window, a full loop passes both limits
    # and then returns to the initial potential in the initial scan direction.
    for i in range(len(visits)-2, -1, -1):
        if visits[i][0] != 1:
            continue
        upper, lower = visits[i][1], visits[i+1][1]
        left = visits[i-1][1] if i else 0
        right = visits[i+2][1] if i+2 < len(visits) else len(v)-1
        start = _ascending_crossing(v, left, upper, anchor, tol)
        end = _ascending_crossing(v, lower, right, anchor, tol)
        if start is not None and end is not None:
            return start, end
    return None


def select_cv(ds, voltage):
    if rust_core.enabled():
        try:
            start, stop = rust_core.calculate('cv', voltage=voltage.tolist(), scan=rust_core.scan_parameters(ds))
        except ValueError as exc:
            raise NeedsInput(f'{ds.path.name} {exc}', ds) from exc
        return slice(start, stop)
    low = ds.metadata.get('low_voltage_V', float(voltage.min()))
    high = ds.metadata.get('high_voltage_V', float(voltage.max()))
    span = high - low
    steps = np.abs(np.diff(voltage))
    steps = steps[steps > 0]
    if span <= 0 or not len(steps):
        raise NeedsInput(f'{ds.path.name} 的 CV 电位没有有效扫描窗口。')
    header = ds.metadata.get('header_text', '')
    interval = re.search(r'Sample Interval \(V\)\s*=\s*([\deE+.\-]+)', header, re.I)
    # CHI can end one acquisition step before the final vertex. For other
    # exports, cap the inferred tolerance so sparse data cannot hide a half-scan.
    step = abs(float(interval[1])) if interval else min(float(np.median(steps)), .01 * span)
    tol = min(step, .05 * span) + 1e-10 * max(1., abs(low), abs(high))
    initial = re.search(r'Init E \(V\)\s*=\s*([\deE+.\-]+)', header, re.I)
    anchor = float(initial[1]) if initial else float(voltage[0])
    polarity = re.search(r'Init P/N\s*=\s*([PN])', header, re.I)
    if polarity:
        positive = polarity[1].upper() == 'P'
    elif abs(anchor - low) <= tol or abs(anchor - high) <= tol:
        positive = abs(anchor - low) <= tol
    else:
        moved = np.flatnonzero(np.abs(voltage - anchor) > tol)
        if not len(moved):
            raise NeedsInput(f'{ds.path.name} 的 CV 初始扫描方向不明确。')
        positive = voltage[moved[0]] > anchor
    if not positive:
        voltage, low, high, anchor = -voltage, -high, -low, -anchor
    for start, stop in reversed(_cycle_blocks(ds)):
        part = voltage[start:stop]
        if len(part) < 3 or np.ptp(part) == 0:
            continue
        limits = _last_loop(part, low, high, anchor, tol)
        if limits is not None:
            a, b = limits
            return slice(int(start + a), int(start + b + 1))
    raise NeedsInput(f'{ds.path.name} 未找到完整 CV 循环。请检查正反向扫描、上下截止电位及循环编号。')
