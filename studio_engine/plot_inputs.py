"""Column selection and preparation for drawing measured data in Origin templates."""
from dataclasses import dataclass, replace
import re

import numpy as np

from .data_importer import ROLE_PATTERNS, NeedsInput, numeric_series, split_series, unit_factor
from .structural_analysis import process_structural
from .units import CAPACITANCE, SCALE, UNITS, declared_unit, input_unit


TEMPLATES = {
    'cv': 'CV 末圈曲线', 'gcd': 'GCD 末圈充放电', 'gcd_discharge': 'GCD 仅放电', 'capacitance': '比电容对比',
    'rate': '倍率循环图', 'eis': 'EIS 阻抗与局部放大', 'xrd': 'XRD 归一化堆叠',
}
ROLES = {
    'cv': ('potential', 'current'), 'gcd': ('time', 'potential'),
    'gcd_discharge': ('time', 'potential'),
    'capacitance': ('current_density', 'capacitance'), 'rate': ('cycle', 'rate_value'),
    'eis': ('z_real', 'z_imag'), 'xrd': ('two_theta', 'intensity'),
    'custom': ('x', 'y'),
}


@dataclass(frozen=True)
class Columns:
    x: str = ''
    y: str = ''
    x_unit: str = ''
    y_unit: str = ''

    @property
    def ready(self):
        return bool(self.x and self.y and self.x != self.y and self.x_unit and self.y_unit)


def column_names(ds):
    return [str(col) for col in ds.frame if col != 'source_row']


def suggest_unit(ds, role, col):
    if not col:
        return ''
    choices = UNITS[role]
    if role == 'cycle' and re.search(ROLE_PATTERNS['time'], col, re.I):
        return ''
    if role in ('intensity', 'cycle', 'x', 'y'):
        return choices[0]
    detected_role = 'current_density' if role == 'current' and col == ds.mapping.get('current_density') else role
    view = replace(ds, mapping={**ds.mapping, detected_role: col})
    try:
        scale = unit_factor(view, detected_role)
    except NeedsInput:
        return ''
    if role == 'z_imag':
        header = col.lower().replace('−', '-').replace('－', '-')
        if not any(token in header for token in ('im', '″', '′′', "''", '"')):
            return ''
        sign = '-Im(Z)' if header.lstrip().startswith('-') or '-im' in header or 'negative' in header else 'Im(Z)'
        return next((f'{sign} / {u}' for u in UNITS['z_real'] if SCALE[u] == scale), '')
    if detected_role == 'current_density':
        choices = UNITS['current_density']
    declared = declared_unit(col)
    if declared in choices:
        return declared
    return next((u for u in choices if SCALE[u] == scale), '')


def suggest(ds, kind):
    xrole, yrole = ROLES[kind]
    source_roles = ROLES.get(ds.kind, ('x', 'y')) if kind == 'custom' else (xrole, yrole)
    x, y = (ds.mapping.get(role, '') for role in source_roles)
    if source_roles[1] == 'current' and not y:
        y = ds.mapping.get('current_density', '')
    if kind == 'custom' and not (x and y):
        names = {n.strip().casefold():n for n in column_names(ds)}
        x, y = names.get('x', ''), names.get('y', '')
    return Columns(x, y, suggest_unit(ds, xrole, x), suggest_unit(ds, yrole, y))


def _numeric(ds, col, min_points=2):
    data = numeric_series(ds.frame[col]).to_numpy(dtype=float)
    bad = np.flatnonzero(~np.isfinite(data))
    if len(bad):
        row = ds.frame['source_row'].iloc[bad[0]]
        raise ValueError(f'{ds.path.name} 的“{col}”在原始第 {row} 行缺少有效数值。')
    if len(data) < min_points:
        raise ValueError(f'{ds.path.name} 需要至少两个有效数据点。')
    return data


def validate_units(cols, kind):
    for col, role, selected in zip((cols.x, cols.y), ROLES[kind], (cols.x_unit, cols.y_unit)):
        if selected not in UNITS[role]:
            raise NeedsInput(f'「{col}」的单位与模板不匹配。')
        if role in ('x', 'y', 'intensity'):
            continue
        declared = declared_unit(col)
        if role == 'cycle' and re.search(ROLE_PATTERNS['time'], col, re.I):
            raise NeedsInput(f'「{col}」是时间列，请选择实际循环序号。')
        if declared and declared != input_unit(role, selected):
            raise NeedsInput(f'「{col}」标注 {declared}，不能按 {input_unit(role, selected)} 绘图。请核对数据列和原始单位。')
        if role == 'rate_value':
            name = col.casefold()
            if ((('capacitance' in name or '比电容' in name) and selected not in CAPACITANCE)
                    or (('capacity' in name or '比容量' in name or '放电容量' in name) and selected in CAPACITANCE)):
                raise NeedsInput(f'「{col}」的物理量与 {selected} 不符，请核对容量和电容的单位。')


def validate_dataset_columns(ds, cols, kind):
    validate_units(cols, kind)
    axes = ds.metadata.get('rate_axes')
    if axes and kind != 'custom':
        if kind != 'rate':
            raise NeedsInput('新威 NDA 已读取为逐圈放电汇总，请选择「倍率循环图」。')
        if cols.x != axes['x'] or axes['y'].get(cols.y) != cols.y_unit:
            raise NeedsInput('新威倍率图须使用循环序号和文件中的放电容量或放电比容量。')


def needs_sample_name(ds, duplicate=False):
    generic = ds.source_path.stem.casefold() == 'eis'
    return bool((generic or duplicate) and not (ds.metadata.get('sample_label') or ds.source_path.parent.name
                                                or ds.mapping.get('sample') or ds.sheet))


def prepare_curves(entries, kind):
    curves = []
    stems = {}
    for ds, _ in entries:
        stems.setdefault(ds.source_path.stem.casefold(), set()).add((ds.path, ds.metadata.get('exchange_id', '')))
    for data, cols in entries:
        if not cols.ready:
            raise NeedsInput(f'请选择 {data.path.name} 的 X、Y 列和单位。')
        xrole, yrole = ROLES[kind]
        validate_dataset_columns(data, cols, kind)
        source = data.source_path
        duplicate = len(stems[source.stem.casefold()]) > 1
        if needs_sample_name(data, duplicate):
            raise NeedsInput(f'无法确定 {source.name} 的样品，请在数据列表填写样品名。')
        for ds in split_series(data):
            label = source.stem
            if ds.metadata.get('sample_label'):
                label = ds.metadata['sample_label']
            elif source.parent.name and kind == 'eis' and label.casefold() == 'eis':
                label = source.parent.name
            elif source.parent.name and duplicate:
                label = f'{source.parent.name} / {label}'
            if ds.sheet:
                label += ' / ' + ds.sheet
            if ds.metadata.get('series_keys'):
                label += ' / ' + ' / '.join(ds.metadata['series_keys'].values())
            if ds.metadata.get('revision_suffix'):
                label += ' · ' + ds.metadata['revision_suffix']
            min_points = 1 if kind == 'rate' else 2
            x = _numeric(ds, cols.x, min_points)
            y = _numeric(ds, cols.y, min_points)
            if kind in ('eis', 'xrd'):
                yunit = cols.y_unit.split(' / ')[-1]
                view = replace(ds, mapping={**ds.mapping, xrole:cols.x, yrole:cols.y},
                               metadata={**ds.metadata, 'input_units':{xrole:cols.x_unit, yrole:yunit}})
                params = {'sample':label, 'eis_imaginary':'negative_imaginary' if cols.y_unit.startswith('-') else 'imaginary'}
                curve = process_structural(view, params, kind)
            elif kind in ('gcd', 'gcd_discharge'):
                from .gcd_curves import select_gcd
                time = x * SCALE[cols.x_unit]
                voltage = y * SCALE[cols.y_unit]
                segment = select_gcd(ds, time, voltage, only_discharge=kind == 'gcd_discharge')
                rows = ds.frame['source_row'].to_numpy()[segment]
                curve = {'kind':'gcd', 'x':time[segment] - time[segment.start], 'y':voltage[segment],
                         'x_title':'Time (s)', 'y_title':'Potential (V)', 'label':label, 'dataset':ds,
                         'analysis':{'selection':kind, 'start_source_row':int(rows[0]), 'end_source_row':int(rows[-1]),
                                     'time_zero_s':float(time[segment.start])}}
            elif kind == 'rate':
                from .rate_curves import prepare_rate
                curve = prepare_rate(ds, x, y * SCALE[cols.y_unit], cols.y_unit, label)
            else:
                x = x * SCALE[cols.x_unit]
                y = y * SCALE[cols.y_unit]
                titles = {'cv': ('Potential (V)', 'Current density (A/g)' if '/g' in cols.y_unit else 'Current (A)'),
                          'capacitance': ('Current density (A/g)', 'Specific capacitance (F/g)'),
                          'custom': (cols.x, cols.y)}
                xt, yt = titles[kind]
                curve = {'kind':kind, 'x':x, 'y':y, 'x_title':xt, 'y_title':yt, 'label':label,
                         'dataset':ds, 'analysis':{}}
                if kind == 'cv':
                    from .cv_curves import select_cv
                    section = select_cv(ds, x)
                    rows = ds.frame['source_row'].to_numpy()[section]
                    curve.update(x=x[section], y=y[section], analysis={
                        'selection':'last_complete', 'start_source_row':int(rows[0]), 'end_source_row':int(rows[-1])})
            curve['analysis']['input_units'] = {'x': cols.x_unit, 'y': cols.y_unit}
            curve['analysis']['input_columns'] = {'x': cols.x, 'y': cols.y}
            curve['analysis']['unit_factors'] = {'x': SCALE[input_unit(xrole, cols.x_unit)],
                                                 'y': SCALE[input_unit(yrole, cols.y_unit)]}
            curves.append(curve)
    if not curves:
        raise ValueError('请先导入数据。')
    labels = set()
    for curve in curves:
        if curve['label'] in labels:
            raise NeedsInput(f'多条曲线使用了相同图例「{curve["label"]}」，请在设置中区分样品名。')
        labels.add(curve['label'])
    if len({c['y_title'] for c in curves}) > 1 and kind == 'cv':
        raise ValueError('电流和电流密度的单位不同，请分开绘图。')
    if kind == 'rate' and len({c['y_title'] for c in curves}) > 1:
        raise NeedsInput('同一倍率图需要相同纵轴物理量。请将比容量、容量和比电容分开绘制，或为各样品选择相同口径。')
    if kind == 'xrd':
        span = max(float(np.ptp(p['y'])) for p in curves)
        gap = 1.35 * (span or 1)
        for i, p in enumerate(curves):
            p['analysis']['display_offset'] = i * gap
            p['y'] = p['y'] + i * gap
    return curves

