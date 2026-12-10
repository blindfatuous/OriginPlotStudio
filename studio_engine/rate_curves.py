"""Cycle axes and contiguous measured current stages for rate performance."""
import numpy as np

from .data_importer import NeedsInput, numeric_series
from .units import CAPACITY, SPECIFIC_CAPACITY, CURRENT_DENSITY, SCALE, declared_unit
from . import rust_core


def rate_title(unit):
    if unit in SPECIFIC_CAPACITY:
        return 'Specific capacity (mAh/g)'
    if unit in CAPACITY:
        return 'Capacity (mAh)'
    return 'Specific capacitance (F/g)'


def prepare_rate(ds, x, y, y_unit, label):
    use_rust = rust_core.enabled()
    if not use_rust and (np.any(x < 0) or np.any(x != np.floor(x)) or np.any(np.diff(x) <= 0)):
        raise NeedsInput('倍率循环图每个样品每圈需要一个数值，循环序号须为递增的非负整数。可导入新威 NDA 或逐圈汇总表。')
    analysis = {}
    current_col = ds.mapping.get('current_density') or ds.mapping.get('rate_current')
    unit = declared_unit(current_col) if current_col else None
    if unit in CURRENT_DENSITY or unit == 'mA':
        values = np.abs(numeric_series(ds.frame[current_col]).to_numpy(dtype=float))
        if not np.all(np.isfinite(values)):
            raise NeedsInput(f'「{current_col}」缺少有效数值，无法识别倍率阶段。')
        if unit in CURRENT_DENSITY:
            values *= SCALE[unit]
            unit = 'A/g'
        # A new program step is a boundary even for two very close currents.
        # Within the same step allow 1% measurement jitter relative to its start.
        steps = ds.frame['放电工步号'].to_numpy() if '放电工步号' in ds.frame else None
        analysis['stage_unit'] = unit
        if use_rust:
            analysis['stages'] = _rust_stages(x, values, steps)
        else:
            starts = [0]
            for i in range(1, len(values)):
                changed_step = steps is not None and steps[i] != steps[i-1]
                if changed_step or abs(values[i] - values[starts[-1]]) > .01 * values[starts[-1]]:
                    starts.append(i)
            bounds = zip(starts, starts[1:] + [len(x)])
            analysis['stages'] = [(int(x[a]), int(x[b-1]), float(np.median(values[a:b]))) for a, b in bounds]
    elif use_rust:
        _rust_stages(x)
    return {'kind':'rate', 'x':x, 'y':y, 'x_title':'Cycle number', 'y_title':rate_title(y_unit),
            'label':label, 'dataset':ds, 'analysis':analysis}


def _rust_stages(x, values=None, steps=None):
    step_ids = None if steps is None else [
        {'missing_step_at': i} if isinstance(step, float) and np.isnan(step) else step
        for i, step in enumerate(steps.tolist())
    ]
    try:
        stages = rust_core.calculate('rate', cycles=x.tolist(), current=values.tolist() if values is not None else None,
                                     steps=step_ids)
    except ValueError as exc:
        raise NeedsInput(str(exc)) from exc
    return [tuple(stage) for stage in stages]


def shared_stages(curves):
    first = curves[0]['analysis']
    stages = first.get('stages', [])
    if not stages:
        return []
    for curve in curves[1:]:
        other = curve['analysis']
        values = other.get('stages', [])
        if (other.get('stage_unit') != first['stage_unit'] or len(values) != len(stages)
                or any((a, b) != (c, d) or not np.isclose(v, w, rtol=.01, atol=0)
                       for (a, b, v), (c, d, w) in zip(stages, values))):
            return []
    return stages


def worksheet_details(curve):
    ds = curve['dataset']
    used = set(curve['analysis']['input_columns'].values()) | {'source_row'}
    if ds.metadata.get('rate_axes'):
        names = [name for name in ds.frame if name not in used]
    else:
        col = ds.mapping.get('current_density')
        names = [col] if col and col not in used and curve['analysis'].get('stages') else []
    for name in names:
        title, sep, unit = name.rpartition(' (')
        yield (title if sep else name, unit[:-1] if sep else declared_unit(name) or '',
               numeric_series(ds.frame[name]).to_numpy(dtype=float))
