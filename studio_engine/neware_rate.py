"""Measured charge-first, constant-current discharge cycles in Neware NDA v29."""
from hashlib import sha256
from struct import unpack_from

import numpy as np
import pandas as pd
from NewareNDA.dicts import multiplier_dict

from .data_importer import Dataset, NeedsInput
from . import rust_core


CYCLE = '循环序号'
SPECIFIC = '放电比容量 (mAh/g)'
CAPACITY = '放电容量 (mAh)'
DENSITY = '放电电流密度 (A/g)'
CURRENT = '放电电流绝对值 (mA)'
MASS = '活性物质质量 (mg)'
DEVICE_CYCLE = '仪器循环号'
STEP = '放电工步号'
FIRST = '放电首记录号'
LAST = '放电末记录号'
DURATION = '放电时长 (s)'

# The header bounds the measurement section. Both point and step-end records
# are needed: a file ending mid-discharge must not acquire an extra cycle.
RECORD = np.dtype({
    'names': ['marker', 'index', 'cycle', 'step', 'status', 'execution', 'time',
              'current', 'discharge', 'range'],
    'formats': ['<u2', '<u4', '<u4', '<u2', 'u1', 'u1', '<u8', '<i4', '<i8', '<i4'],
    'offsets': [0, 2, 6, 10, 12, 13, 14, 26, 46, 78],
    'itemsize': 86,
})
CHARGE = {1, 3, 7, 9, 27}
OTHER_DISCHARGE = {8, 10, 19, 20, 26}
PASSIVE = {4, 5, 6, 13, 21, 22}


def _records(raw):
    if len(raw) < 15 or raw[:6] != b'NEWARE':
        raise NeedsInput('文件缺少新威 NDA 标识，请核对原文件。')
    if raw[14] != 29:
        raise NeedsInput(f'这是新威 NDA v{raw[14]}。当前直接读取 v29，可在 BTSDA 导出逐圈放电容量表后导入。')
    if len(raw) < 156:
        raise NeedsInput('NDA 文件头不完整，请重新复制或导出原文件。')
    start, length = unpack_from('<II', raw, 64)
    if start < 156 or length == 0 or length % RECORD.itemsize or start + length > len(raw):
        raise NeedsInput('NDA 记录区不完整，请从仪器重新复制或导出完整文件。')
    records = np.frombuffer(raw, RECORD, count=length // RECORD.itemsize, offset=start)
    points = records[records['marker'] == 0x0055]
    if not len(points):
        raise NeedsInput('NDA 文件没有实测记录。')
    indices = points['index'].astype(np.int64)
    if indices[0] < 1 or np.any(np.diff(indices) != 1):
        raise NeedsInput('NDA 实测记录号缺失、重复或乱序，无法核对每一圈。请重新导出完整文件。')
    ends = records[(records['marker'] == 0xffaa) & (records['status'] == 2)]
    endpoints = {_endpoint(end) for end in ends}
    return points, endpoints


def _endpoint(record):
    return tuple(int(record[key]) for key in ('index', 'cycle', 'step', 'execution', 'time', 'discharge', 'range'))


def _summarize_step(points, cycle):
    first, last = points[0], points[-1]
    start_id, end_id = int(first['index']), int(last['index'])
    ranges, inverse = np.unique(points['range'], return_inverse=True)
    try:
        factors = np.array([multiplier_dict[int(code)] for code in ranges])[inverse]
    except KeyError as exc:
        raise NeedsInput(f'放电记录 {start_id}–{end_id} 含未知电流量程 {exc.args[0]}。') from exc
    if (factors <= 0).any():
        raise NeedsInput(f'放电记录 {start_id}–{end_id} 缺少有效电流量程。')
    currents = points['current'] * factors
    duration = float(last['time']) / 1000
    capacities = points['discharge'] * factors / 3600
    if (duration <= 0 or (np.diff(points['time'].astype(np.int64)) < 0).any()
            or (capacities < 0).any() or (np.diff(capacities) < -1e-9).any()
            or (currents > 0).any() or not (currents < 0).any()):
        raise NeedsInput(f'放电记录 {start_id}–{end_id} 的工步时间、电流或容量计数异常，请在 BTSDA 核对。')
    return {
        CYCLE: cycle, CAPACITY: float(capacities[-1]), CURRENT: float(np.median(-currents[currents < 0])),
        DURATION: duration, DEVICE_CYCLE: int(last['cycle']) + 1, STEP: int(last['step']),
        FIRST: start_id, LAST: end_id,
    }


def _summarize(raw):
    points, endpoints = _records(raw)
    mass = unpack_from('<I', raw, 152)[0] / 1000  # header µg to mg
    # Instrument loop counters can repeat at a program boundary. Count real
    # charge -> discharge pairs, retaining the original counters alongside.
    changed = np.zeros(len(points) - 1, dtype=bool)
    for key in ('cycle', 'step', 'status', 'execution'):
        changed |= points[key][1:] != points[key][:-1]
    starts = np.r_[0, np.flatnonzero(changed) + 1, len(points)]
    rows, notices = [], []
    charged, discharged = False, False
    for start, stop in zip(starts[:-1], starts[1:]):
        step = points[start:stop]
        status = int(step[0]['status'])
        if status in CHARGE:
            charged, discharged = True, False
        elif status == 2:
            if discharged:
                raise NeedsInput('一次充电后含多段放电。请在 BTSDA 核对各段并导出逐圈放电容量表。')
            discharged = True
            if not charged:
                notices.append('已略过文件开头未配对的放电。')
            elif stop == len(points) and _endpoint(step[-1]) not in endpoints:
                notices.append('末次放电缺少工步结束记录，已略过。')
            else:
                rows.append(_summarize_step(step, len(rows) + 1))
            charged = False
        elif status in OTHER_DISCHARGE:
            raise NeedsInput('此程序包含非恒流放电。请从 BTSDA 导出逐圈容量和实测倍率表。')
        elif status not in PASSIVE:
            raise NeedsInput(f'记录 {int(step[0]["index"])} 的工步类型 {status} 无法按恒流倍率循环解释。')
    if charged:
        notices.append('文件末尾的充电尚未配对到放电。')
    if not rows:
        raise NeedsInput('未找到可核对的完整充电—恒流放电循环。' + ''.join(notices))
    return rows, mass, len(points), notices


def load_cycles(path, source):
    raw = path.read_bytes()
    if rust_core.enabled():
        try:
            summary = rust_core.read_nda(raw)
        except ValueError as exc:
            raise NeedsInput(str(exc)) from exc
        rows = [
            {CYCLE: row['index'], CAPACITY: row['capacity_mah'], CURRENT: row['current_ma'],
             DURATION: row['duration_s'], DEVICE_CYCLE: row['device_cycle'], STEP: row['step'],
             FIRST: row['first_record'], LAST: row['last_record']}
            for row in summary['cycles']
        ]
        mass, count, notices = summary['mass_mg'], summary['record_count'], summary['notices']
    else:
        rows, mass, count, notices = _summarize(raw)
    frame = pd.DataFrame(rows)
    mapping = {'cycle': CYCLE, 'rate_value': CAPACITY, 'rate_current': CURRENT}
    if mass:
        frame.insert(1, SPECIFIC, frame[CAPACITY] * (1000 / mass))
        frame.insert(3, DENSITY, frame[CURRENT] / mass)
        frame[MASS] = mass
        mapping.update(rate_value=SPECIFIC, current_density=DENSITY)
    frame.insert(0, 'source_row', frame[LAST])
    mass_note = f'文件记录的活性物质质量为 {mass:g} mg。' if mass else '文件未记录活性物质质量，按 mAh 和 mA 显示。'
    detail = f'{count} 条测量记录，{len(frame)} 次配对放电。{mass_note}' + ''.join(notices)
    available_y = {SPECIFIC: 'mAh/g', CAPACITY: 'mAh'} if mass else {CAPACITY: 'mAh'}
    meta = {**source, 'format': 'neware-nda-29', 'rate_axes': {'x': CYCLE, 'y': available_y},
            'sha256': sha256(raw).hexdigest(),
            'active_mass_mg': mass, 'suggestion': detail}
    return Dataset(path, frame, meta, mapping=mapping, kind='rate')
