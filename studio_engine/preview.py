"""Bounded detail previews in acquisition order, including narrow peaks and turns."""
import numpy as np

from .curve_styles import reference_colors
from . import rust_core

POINT_BUDGET = 3000


def extrema_indices(x, y, limit=POINT_BUDGET):
    n = len(x)
    if n <= limit:
        return np.arange(n)
    if limit >= 6 and rust_core.enabled():
        return np.asarray(rust_core.calculate('preview', x=x.tolist(), y=y.tolist(), limit=limit))
    # Bucket in acquisition order, never sort by potential on a CV return sweep.
    bins = max(1, (limit - 2) // 4)
    edges = np.linspace(0, n, bins + 1, dtype=int)
    indices = [0, n - 1]
    for start, stop in zip(edges[:-1], edges[1:]):
        for values in (x, y):
            block = values[start:stop]
            indices.extend((start + int(block.argmin()), start + int(block.argmax())))
    return np.unique(indices)


def preview_series(curves, viewport=None):
    if not curves:
        return None
    if viewport is not None:
        limits = np.asarray(viewport, dtype=float)
        if limits.shape != (2,) or not np.isfinite(limits).all() or limits[0] >= limits[1]:
            raise ValueError('预览范围需要两个递增的有限数值。')
    traces = []
    for curve, color in zip(curves, reference_colors(curves)):
        x, y = curve['x'], curve['y']
        indices = extrema_indices(x, y)
        if viewport is not None and len(x) > POINT_BUDGET:
            inside = np.flatnonzero((x >= limits[0]) & (x <= limits[1]))
            if len(inside):
                refined = inside[extrema_indices(x[inside], y[inside])]
                indices = np.union1d(indices, refined)
        rgb = (color & 255, color >> 8 & 255, color >> 16 & 255)
        traces.append({'name': curve['label'], 'color': '#%02x%02x%02x' % rgb, 'total': len(x),
                       'x': x[indices].tolist(), 'y': y[indices].tolist()})
    return {**traces[0], 'traces': traces[1:], 'x_title':curves[0]['x_title'], 'y_title':curves[0]['y_title']}
