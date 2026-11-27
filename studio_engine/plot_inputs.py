"""Column selection and preparation for drawing measured data in Origin templates."""
from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from .data_importer import NeedsInput, split_series, unit_factor
from .structural_analysis import process_structural


TEMPLATES = {
    'cv': 'CV 末圈曲线', 'gcd': 'GCD 末圈充放电', 'gcd_discharge': 'GCD 仅放电', 'capacitance': '比电容对比',
    'rate': '倍率性能', 'eis': 'EIS 阻抗与局部放大', 'xrd': 'XRD 归一化堆叠',
}
ROLES = {
    'cv': ('potential', 'current'), 'gcd': ('time', 'potential'),
    'gcd_discharge': ('time', 'potential'),
    'capacitance': ('current_density', 'capacitance'), 'rate': ('cycle', 'capacitance'),
    'eis': ('z_real', 'z_imag'), 'xrd': ('two_theta', 'intensity'),
    'custom': ('x', 'y'),
}
UNITS = {
    'potential': ('V', 'mV'), 'current': ('A', 'mA', 'µA', 'A/g', 'mA/g'),
    'time': ('s', 'ms', 'min'), 'current_density': ('A/g', 'mA/g'),
    'capacitance': ('F/g',), 'cycle': ('圈数',), 'two_theta': ('deg', 'rad'),
    'intensity': ('原始强度',), 'z_real': ('Ohm', 'kOhm', 'mOhm'),
    'z_imag': tuple(f'{sign} / {u}' for sign in ('Im(Z)', '-Im(Z)') for u in ('Ohm', 'kOhm', 'mOhm')),
    'x': ('原始数值',), 'y': ('原始数值',),
}
SCALE = {'V':1, 'mV':.001, 'A':1, 'mA':.001, 'µA':1e-6, 'A/g':1, 'mA/g':.001,
         's':1, 'ms':.001, 'min':60, 'F/g':1, 'deg':1, 'rad':180/np.pi,
         'Ohm':1, 'kOhm':1000, 'mOhm':.001, '圈数':1, '原始强度':1, '原始数值':1}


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


def _numeric(ds, col):
    data = pd.to_numeric(ds.frame[col], errors='coerce').to_numpy(dtype=float)
    bad = np.flatnonzero(~np.isfinite(data))
    if len(bad):
        row = ds.frame['source_row'].iloc[bad[0]]
        raise ValueError(f'{ds.path.name} 的“{col}”在原始第 {row} 行缺少有效数值。')
    if len(data) < 2:
        raise ValueError(f'{ds.path.name} 需要至少两个有效数据点。')
    return data


def prepare_curves(entries, kind):
    curves = []
    stems = {}
    for ds, _ in entries:
        stems.setdefault(ds.path.stem, set()).add(ds.path)
    for data, cols in entries:
        if not cols.ready:
            raise NeedsInput(f'请选择 {data.path.name} 的 X、Y 列和单位。')
        xrole, yrole = ROLES[kind]
        if cols.x_unit not in UNITS[xrole] or cols.y_unit not in UNITS[yrole]:
            raise NeedsInput(f'{data.path.name} 的单位和模板不匹配。')
        for ds in split_series(data):
            label = ds.path.stem
            if len(stems[label]) > 1:
                label = (ds.path.parent.name if kind == 'eis' and label.casefold() == 'eis'
                         else f'{ds.path.parent.name} / {label}')
            if ds.sheet:
                label += ' / ' + ds.sheet
            if ds.metadata.get('series_keys'):
                label += ' / ' + ' / '.join(ds.metadata['series_keys'].values())
            x = _numeric(ds, cols.x)
            y = _numeric(ds, cols.y)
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
            else:
                x = x * SCALE[cols.x_unit]
                y = y * SCALE[cols.y_unit]
                titles = {'cv': ('Potential (V)', 'Current density (A/g)' if '/g' in cols.y_unit else 'Current (A)'),
                          'capacitance': ('Current density (A/g)', 'Specific capacitance (F/g)'),
                          'rate': ('Cycle number', 'Specific capacitance (F/g)'),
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
            curves.append(curve)
    if not curves:
        raise ValueError('请先导入数据。')
    if len({c['y_title'] for c in curves}) > 1 and kind == 'cv':
        raise ValueError('电流和电流密度的单位不同，请分开绘图。')
    if kind == 'xrd':
        span = max(float(np.ptp(p['y'])) for p in curves)
        gap = 1.35 * (span or 1)
        for i, p in enumerate(curves):
            p['analysis']['display_offset'] = i * gap
            p['y'] = p['y'] + i * gap
    return curves

