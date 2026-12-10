"""Select measured GCD branches without smoothing or changing potentials."""
import re

import numpy as np

from .data_importer import NeedsInput, grouping_values
from .electrochem_analysis import turning_points
from . import rust_core


def _sweeps(ds, time):
    """Within a cycle time may repeat due to rounding, but it must not run backwards."""
    cycle = ds.mapping.get('cycle')
    if cycle:
        ids = grouping_values(ds, 'cycle')
        if ids.isna().any():
            raise NeedsInput(f'{ds.path.name} 的循环编号有空值。')
        cuts = np.flatnonzero(ids.to_numpy()[1:] != ids.to_numpy()[:-1]) + 1
        starts = np.r_[0, cuts]
        if ids.iloc[starts].duplicated().any():
            raise NeedsInput(f'{ds.path.name} 的同一循环编号出现在不连续的区间。')
    else:
        cuts = []
    for indices in np.split(np.arange(len(time)), cuts):
        if np.any(np.diff(time[indices]) < 0):
            raise NeedsInput(f'{ds.path.name} 的时间发生回跳，请提供循环编号及每圈连续的时间列。')
        yield indices


def _cutoff_visits(v, low, high):
    # Coalesce small reversals at each cutoff into one measured turning point.
    # A 3% window accommodates discretely sampled CHI switching voltages.
    tolerance = (high - low) * .03
    visits = []
    for i in turning_points(v):
        side = 1 if abs(v[i] - high) <= tolerance else -1 if abs(v[i] - low) <= tolerance else 0
        if not side:
            continue
        if visits and visits[-1][0] == side:
            if side * v[i] >= side * v[visits[-1][1]]:
                visits[-1] = (side, i)
        else:
            visits.append((side, i))
    return visits


def _step_phases(ds):
    for name in ds.frame:
        if not re.search(r'status|state|step\s*type|mode|工步类型|工步状态|充放电状态|阶段', str(name), re.I):
            continue
        labels = ds.frame[name].astype(str).str.strip().str.casefold()
        discharge = labels.str.contains(r'discharge|discharging|^dchg$|放电').to_numpy()
        charge = labels.str.contains(r'charge|charging|^chg$|充电').to_numpy() & ~discharge
        if discharge.any() or charge.any():
            return np.where(discharge, -1, np.where(charge, 1, 0))
    return None


def _marked_interval(v, phase, low, high, only_discharge):
    runs = np.split(np.arange(len(v)), np.flatnonzero(np.diff(phase)) + 1)
    steps = []
    for run in runs:
        direction = phase[run[0]]
        if not direction or len(run) < 2:
            continue
        a, b = int(run[0]), int(run[-1])
        gain = v[b] - v[a]
        start_limit, end_limit = (low, high) if gain > 0 else (high, low)
        tol = .03 * (high - low)
        # A recorded polarity change may put the first sample below the cutoff
        # after an IR drop. The preceding step supplies that boundary evidence.
        starts_at_limit = abs(v[a] - start_limit) <= tol or (a > 0 and abs(v[a-1] - start_limit) <= tol)
        complete = starts_at_limit and abs(v[b] - end_limit) <= tol
        steps.append((direction, a, b, complete))
    if only_discharge:
        return next(((a,b) for sign,a,b,ok in reversed(steps) if sign == -1 and ok), None)
    if len(steps) >= 2:
        first_phase = steps[0][0]
        for first, second in reversed(list(zip(steps, steps[1:]))):
            if first[0] == first_phase and second[0] == -first_phase and first[3] and second[3]:
                return first[1], second[2]
    return None


def select_gcd(ds, time, voltage, only_discharge):
    if rust_core.enabled():
        phase = _step_phases(ds)
        try:
            start, stop = rust_core.calculate(
                'gcd', voltage=voltage.tolist(), time=time.tolist(), discharge_only=only_discharge,
                phases=phase.tolist() if phase is not None else None, scan=rust_core.scan_parameters(ds),
            )
        except ValueError as exc:
            raise NeedsInput(f'{ds.path.name} {exc}', ds) from exc
        return slice(start, stop)
    low = ds.metadata.get('low_voltage_V', float(np.min(voltage)))
    high = ds.metadata.get('high_voltage_V', float(np.max(voltage)))
    if high <= low:
        raise NeedsInput(f'{ds.path.name} 的 GCD 电位窗口无效。')
    phase = _step_phases(ds)
    polarity = re.search(r'Init P/N\s*=\s*([PN])', ds.metadata.get('header_text',''), re.I)
    for indices in reversed(list(_sweeps(ds, time))):
        v = voltage[indices]
        if len(v) < 2 or np.ptp(v) == 0:
            continue
        interval = None
        if phase is not None:
            interval = _marked_interval(v, phase[indices], low, high, only_discharge)
        else:
            visits = _cutoff_visits(v, low, high)
            if only_discharge:
                for (side, a), (_, b) in reversed(list(zip(visits, visits[1:]))):
                    if side == 1:
                        # For a preceding charge, peak is its last sample. The
                        # first following measurement is the discharge time zero.
                        start = a + 1 if a > 0 else a
                        if start < b:
                            interval = (start, b)
                            break
            elif len(visits) >= 3:
                first_side = visits[0][0]
                first_limit = high if first_side == 1 else low
                start_side = first_side if abs(v[0] - first_limit) <= .03 * (high - low) else -first_side
                if polarity:
                    start_side = -1 if polarity[1].upper() == 'P' else 1
                for i in range(len(visits)-3, -1, -1):
                    if visits[i][0] == start_side:
                        interval = (visits[i][1], visits[i+2][1])
                        break
        if interval is not None:
            a, b = indices[list(interval)]
            if time[b] > time[a]:
                return slice(int(a), int(b)+1)
    required = '完整放电段' if only_discharge else '完整充放电循环'
    raise NeedsInput(f'{ds.path.name} 未找到{required}。请检查时间、电位、循环编号及电位是否达到上下截止值。')
