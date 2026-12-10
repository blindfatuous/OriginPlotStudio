"""Conservative text/Excel importer. Never drops malformed measurement rows."""
from . import bootstrap
from . import rust_core
from .units import CAPACITY, SPECIFIC_CAPACITY, IMPEDANCE, SCALE, UNITS, declared_unit
from dataclasses import dataclass, field
from pathlib import Path
import re, json, csv, io, hashlib
import numpy as np
import pandas as pd

class NeedsInput(ValueError):
    def __init__(self, message, dataset=None):
        super().__init__(message); self.dataset=dataset

class DataRegionError(NeedsInput):
    """A text table was found but its original rows need review."""

@dataclass
class Dataset:
    path: Path
    frame: pd.DataFrame
    metadata: dict=field(default_factory=dict)
    mapping: dict=field(default_factory=dict)
    kind: str='unknown'
    signature: str=''
    sheet: str=''

    @property
    def source_path(self):
        # Display metadata only. The actual file is read exclusively via self.path.
        return Path(self.metadata.get('source_path', self.path))

    @property
    def display_frame(self):
        # NDA already exposes the exact first and last record IDs per cycle.
        return self.frame.drop(columns='source_row') if self.metadata.get('rate_axes') else self.frame

SUPPORTED={'.txt','.csv','.tsv','.xy','.dat','.asc','.mpt','.xlsx','.xls','.nda'}
PROFILES=bootstrap.ROOT/'import_profiles.json'

ROLE_PATTERNS = {
    'potential': r'potential|voltage|电位|电压|^Ewe|^E\s*[/\(]',
    'time': r'^(?:(?:elapsed|total|test|step|cycle)[ _-]*)*time(?:\b|_)|时间|时长|^t\s*[/\[(]',
    'current_density': r'current.?density|电流密度|(?:[mµμu]?A)\s*(?:/\s*g|[·⋅ ]*g\s*[\^⁻−-])|^j\s*[/\(]',
    'capacitance': r'capacitance|比电容|(?<![充放])电容|F\s*[/·]?\s*g(?:\b|\^|\+|\-)',
    'cycle': r'^(?:cycle(?:[ _-]*(?:number|no\.?|index|id|count|#))?|(?:仪器)?循环(?:编号|序号|号|次数|圈数)?|圈号|圈数)(?:\s*[\[(](?:#|圈|圈数|-)[\])])?$',
    'current': r'^current|电流|^I\s*[/\(]',
    'sample': r'^sample|样品', 'scan_rate': r'scan.?rate|扫描速率',
    'frequency': r'freq|频率|^f\s*[/\[(]\s*[mkuµμ]?hz',
    'z_real': r"^(?:re\s*\(?z\)?|z\s*re(?:al)?|z[′'](?:\s*[/\(]|$))|实部",
    'z_imag': r'''^\s*[-−－]?\s*(?:im\s*\(?z\)?|z\s*im(?:ag)?|z[″"]|z[′']{2})|虚部''',
    'two_theta': r'2\s*theta|2\s*θ|two.?theta|^angle\b|^position\b|衍射角',
    'intensity': r'intensity|counts|强度',
}
MEASUREMENT_ROLES = set(ROLE_PATTERNS) - {'sample', 'scan_rate', 'cycle'}


def _column_mapping(columns):
    mapping = {}
    for role, pattern in ROLE_PATTERNS.items():
        matches = [name for name in columns if re.search(pattern, name, re.I)]
        if role == 'current':
            matches = [name for name in matches if not re.search(ROLE_PATTERNS['current_density'], name, re.I)]
        if len(matches) == 1:
            mapping[role] = matches[0]
    if '循环序号' in columns:
        mapping['cycle'] = '循环序号'
    if 'cycle' in mapping:
        # Preserve a declared capacitance table; capacity is a separate dimension.
        if 'capacitance' in mapping:
            mapping['rate_value'] = mapping['capacitance']
        else:
            for units in (SPECIFIC_CAPACITY, CAPACITY):
                candidates = [col for col in columns if declared_unit(col) in units]
                discharge = [col for col in candidates if re.search(r'discharg|dchg|放电', col, re.I)]
                if len(discharge or candidates) == 1:
                    mapping['rate_value'] = (discharge or candidates)[0]
                    break
    return mapping


def _tokens(line, sep):
    return next(csv.reader([line], delimiter=sep)) if sep != 'whitespace' else re.split(r'\s+',line.strip())

def _number(token):
    try:
        value = float(token.strip().replace('D', 'E').replace('d', 'e'))
    except ValueError:
        return None
    return value if np.isfinite(value) else None


def numeric_series(series):
    """Convert a measurement on demand; leave the original identifiers and cells intact."""
    if not pd.api.types.is_numeric_dtype(series):
        series = series.replace(r'(?<=[\d.])[dD](?=[+\-\d])', 'e', regex=True)
    return pd.to_numeric(series, errors='coerce')


def grouping_values(ds, role):
    series = ds.frame[ds.mapping[role]]
    if role == 'sample' or pd.api.types.is_numeric_dtype(series):
        return series
    # Scan rates and cycle numbers may use 5, 5.0 and 5E0 interchangeably.
    # Named steps remain valid when an instrument uses text instead of numbers.
    numeric = numeric_series(series)
    return series.astype(object).where(numeric.isna(), numeric)


def _separators(line):
    return [sep for sep in ('\t', ',', ';') if sep in line] or ['whitespace']


def _header_tokens(line, sep):
    if sep == 'whitespace':
        # Units separated from the quantity by a space still belong to that
        # column, e.g. "Potential (V)   Current (mA)".
        groups = re.split(r'\s{2,}', line.strip())
        if len(groups) < 2:
            groups = re.findall(r'\S+(?:\s+[\[(][^\])]*[\])])?', line.strip())
        return groups
    return [part.strip() for part in _tokens(line, sep)]


def _table_layout(lines, first_row=None):
    # PANalytical condition records can themselves contain several numbers.
    # Its explicit data section is more reliable than a numeric-row heuristic.
    offset = next((i+1 for i, line in enumerate(lines) if line.strip().casefold() == '[scan points]'), 0)
    keep = [i for i in range(offset, len(lines)) if lines[i].strip()]
    if first_row is not None and (first_row-1 not in keep):
        raise DataRegionError('起始行必须指向文件中实际存在的非空数据行。')
    for pos, i in enumerate(keep):
        if first_row is not None and i >= first_row - 1:
            break
        line = lines[i]
        for sep in _separators(line):
            parts = [p.strip() for p in _tokens(line, sep)]
            if len(parts) < 2:
                continue
            numbers = sum(_number(v) is not None for v in parts)
            if not numbers and '=' not in line:
                headers = _header_tokens(line, sep)
                known = set(_column_mapping(headers).values())
                if len(known) >= 2 or [p.lower() for p in headers] == ['x', 'y']:
                    return (first_row - 1 if first_row else i + 1), sep, headers
            if first_row or numbers < 2 or pos+1 >= len(keep):
                continue
            following = _tokens(lines[keep[pos+1]], sep)
            if len(following) != len(parts) or sum(_number(v) is not None for v in following) < 2:
                continue
            # Recover the beginning, including an early malformed record. A row
            # containing even one measured number cannot serve as a column header.
            start = i
            names = []
            for index in range(pos - 1, -1, -1):
                previous = keep[index]
                values = [v.strip() for v in _tokens(lines[previous], sep)]
                if len(values) == len(parts) and not any(_number(v) is not None for v in values):
                    if index and len(_tokens(lines[keep[index - 1]], sep)) == len(parts):
                        raise DataRegionError(f'无法确定原始第 {previous+1} 行是表头还是损坏的数据。请核对起始行。')
                    names = values
                    break
                if len(values) == 1 and _number(values[0]) is None:
                    break
                start = previous
            return start, sep, names or [f'列{j+1}' for j in range(len(parts))]
    if first_row:
        start = first_row - 1
        sep = _separators(lines[start])[0]
        width = len(_tokens(lines[start], sep))
        return start, sep, [f'列{j+1}' for j in range(width)]
    raise DataRegionError('未找到可确认的数据表头或连续数值行。请核对仪器导出格式或指定原始起始行。')


def read_text(path, first_row=None):
    raw=path.read_bytes()
    if raw[:2] not in [b'\xff\xfe',b'\xfe\xff'] and b'\x00' in raw[:8192]:
        raise NeedsInput('检测到二进制数据；需仪器型号及官方格式转换，不能作为 ASCII 导入。')
    for encoding in (['utf-16'] if raw[:2] in [b'\xff\xfe',b'\xfe\xff'] else ['utf-8-sig','gb18030','cp1252']):
        try: text=raw.decode(encoding);break
        except UnicodeDecodeError: continue
    else: raise NeedsInput('无法解码文件，请提供文本编码。')
    lines=text.splitlines()
    digest = hashlib.sha256(raw).hexdigest()
    del text, raw
    start, sep, names = _table_layout(lines, first_row)
    if len(set(names)) != len(names):
        names = [f'{v}_{i+1}' for i, v in enumerate(names)]
    if 'source_row' in names:
        alternate = 'source_row_'
        while alternate in names:
            alternate += '_'
        names[names.index('source_row')] = alternate
    mapping = _column_mapping(names)
    numeric_columns = {names.index(col) for role, col in mapping.items() if role in MEASUREMENT_ROLES}
    if rust_core.enabled():
        rows, source = [], []
        try:
            # Bound the size of each JSON transfer to the native reader.
            numeric_indices = sorted(numeric_columns)
            for offset in range(start, len(lines), 12_000):
                table = rust_core.calculate(
                    'table', lines=lines[offset:offset + 12_000], first_row=offset + 1,
                    separator=sep, names=names, numeric_columns=numeric_indices,
                )
                rows.extend(table['rows'])
                source.extend(table['source_rows'])
        except ValueError as exc:
            raise DataRegionError(str(exc)) from exc
    else:
        rows, source = _read_records(lines[start:], start + 1, sep, names, numeric_columns)
    if len(rows) < 2:
        raise DataRegionError('所选数据区少于两行测量数据。')
    frame=pd.DataFrame(rows,columns=names)
    frame.insert(0,'source_row',source)
    meta={'encoding':encoding,'delimiter':sep,'header_text':'\n'.join(lines[:start]),'sha256':digest,
          'data_start_row':source[0]}
    if first_row is not None:
        meta['confirmed_start_row'] = first_row
    for key,pattern in {
        'scan_rate_V_s':r'Scan Rate \(V/s\)\s*=\s*([\deE+.\-]+)',
        'current_A':r'Cathodic Current \(A\)\s*=\s*([\deE+.\-]+)',
        'anodic_current_A':r'Anodic Current \(A\)\s*=\s*([\deE+.\-]+)',
        'low_voltage_V':r'(?:Low E Limit|Low E) \(V\)\s*=\s*([\deE+.\-]+)',
        'high_voltage_V':r'(?:High E Limit|High E) \(V\)\s*=\s*([\deE+.\-]+)'
    }.items():
        m=re.search(pattern,meta['header_text'],re.I)
        if m: meta[key]=float(m.group(1))
    # File names such as GCD1 are NOT treated as current density evidence.
    return Dataset(path,frame,meta)


def _read_records(lines, first_row, sep, names, numeric_columns):
    rows = []
    source = []
    for i,line in enumerate(lines, first_row):
        if not line.strip(): continue
        vals = [v.strip() for v in _tokens(line, sep)]
        if len(vals) != len(names):
            raise DataRegionError(f'原始第 {i} 行有 {len(vals)} 列，表头有 {len(names)} 列。')
        for j in numeric_columns:
            converted = _number(vals[j])
            if converted is None:
                raise DataRegionError(f'原始第 {i} 行「{names[j]}」的值 {vals[j]!r} 不是有限数值。')
            vals[j] = converted
        if len(numeric_columns) < 2:
            other_numbers = sum(_number(v) is not None for j, v in enumerate(vals) if j not in numeric_columns)
            if other_numbers + len(numeric_columns) < 2:
                raise DataRegionError(f'原始第 {i} 行缺少两个有效测量数值。')
        rows.append(vals)
        source.append(i)
    return rows, source

def _electrochemical_method(ds, mapping):
    if 'potential' not in mapping:
        return 'unknown'
    # Two possible current or time columns leave the mapping undecided, but
    # they are still evidence that both experimental methods are possible.
    def present(role):
        return role in mapping or any(re.search(ROLE_PATTERNS[role], str(c), re.I) for c in ds.frame.columns)
    cv = present('current') or present('current_density')
    gcd = present('time')
    methods = set()
    patterns = {
        'cv': r'(?:cyclic voltam(?:metry|mogram)|CV|循环伏安(?:法|测试)?)',
        'gcd': r'(?:chronopotentiometry|galvanostatic charge[/ -]+discharge|GCD|恒流充放电(?:测试)?)',
    }
    for line in ds.metadata.get('header_text', '').splitlines():
        method = re.sub(r'^(?:technique|method|实验方法|测试方法)\s*[:：=]\s*', '', line.strip(), flags=re.I)
        for kind, pattern in patterns.items():
            if re.fullmatch(pattern, method, re.I):
                methods.add(kind)
    if methods == {'cv'} and cv:
        return 'cv'
    if methods == {'gcd'} and gcd:
        return 'gcd'
    if methods:
        ds.metadata['suggestion'] = '仪器实验方法与可用数据列不一致，请确认模板和坐标。'
    elif cv and gcd:
        ds.metadata['suggestion'] = '同时含时间、电位和电流。请确认 CV（电位–电流）或 GCD（时间–电位）。'
    elif cv:
        return 'cv'
    elif gcd:
        return 'gcd'
    return 'unknown'


def infer(ds):
    columns=[str(c) for c in ds.frame.columns if c!='source_row']
    mapping = _column_mapping(columns)
    ds.signature=hashlib.sha256(json.dumps({'columns':columns,'delimiter':ds.metadata.get('delimiter'),'instrument':re.findall(r'Instrument Model:.*',ds.metadata.get('header_text',''))},ensure_ascii=False).encode()).hexdigest()
    if PROFILES.exists():
        profile=json.loads(PROFILES.read_text(encoding='utf-8')).get(ds.signature)
        if profile:
            mapping.update({k: v for k, v in profile['mapping'].items() if v in columns})
            ds.metadata['profile_applied'] = True
    sample = mapping.get('sample')
    if sample and ds.frame[sample].fillna('').astype(str).str.strip().eq('').all():
        del mapping['sample']
    ds.mapping=mapping
    # Headerless XY needs both an XRD context and a plausible angle grid.
    if not mapping.get('two_theta') and len(columns)==2 and re.search(r'xrd|diffraction',str(ds.source_path),re.I):
        a = numeric_series(ds.frame[columns[0]]).to_numpy(dtype=float)
        y = numeric_series(ds.frame[columns[1]]).to_numpy(dtype=float)
        if len(a)>=100 and np.isfinite(a).all() and np.isfinite(y).all() and np.all(np.diff(a)>0) and 0<=a[0]<a[-1]<=180 and np.ptp(a)>=5:
            mapping.update(two_theta=columns[0],intensity=columns[1]);ds.metadata['angle_unit']='deg';ds.metadata['recognition']='XRD-context XY with increasing 0..180 angle grid'
    ds.metadata.pop('suggestion', None)
    if {'z_real','z_imag'} <= mapping.keys():ds.kind='eis'
    elif {'two_theta','intensity'} <= mapping.keys():ds.kind='xrd'
    elif {'cycle','rate_value'} <= mapping.keys() and (
            'capacitance' in mapping or not {'potential','time'} <= mapping.keys()): ds.kind='rate'
    elif {'current_density','capacitance'} <= mapping.keys(): ds.kind='capacitance'
    else:
        ds.kind = _electrochemical_method(ds, mapping)
    if ds.kind == 'unknown':
        ds.metadata.setdefault('suggestion', '请选择实验类型，并确认数据列和单位。')
    return ds

def load_file(path, *, source_path=None, first_row=None):
    path=Path(path).resolve()
    if path.suffix.lower() not in SUPPORTED: raise NeedsInput(f'不支持 {path.suffix}；BIN 需要仪器专用解码器。')
    origin = {'source_path': str(source_path)} if source_path is not None else {}
    if path.suffix.lower() == '.nda':
        from .neware_rate import load_cycles
        return [load_cycles(path, origin)]
    if path.suffix.lower() in ['.xlsx','.xls']:
        raw_sheets = rust_core.calculate('workbook', path=str(path)) if rust_core.enabled() else None
        if raw_sheets is None:
            try: sheets=pd.read_excel(path,sheet_name=None,header=None,dtype=object,keep_default_na=False)
            except ImportError as e: raise NeedsInput('读取 XLS 需要 xlrd；可另存为 XLSX。') from e
        else:
            sheets = {
                sheet['name']: pd.DataFrame(sheet['rows'], dtype=object,
                                            index=range(sheet['start_row'], sheet['start_row'] + len(sheet['rows'])))
                for sheet in raw_sheets
            }
        with path.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        datasets=[]
        for name,frame in sheets.items():
            frame = frame.replace('', np.nan).dropna(how='all').dropna(axis=1, how='all')
            if frame.empty: continue
            first = frame.iloc[0]
            if pd.to_numeric(first, errors='coerce').notna().sum() >= 2:
                names = [f'列{i+1}' for i in range(len(first))]
            else:
                names = [str(v).strip() if pd.notna(v) else f'列{i+1}' for i,v in enumerate(first)]
                frame = frame.iloc[1:].copy()
            if frame.empty: continue
            if len(names) != len(set(names)) or 'source_row' in names:
                names = [f'{n}_{i+1}' for i,n in enumerate(names)]
            frame.columns = names
            frame.insert(0, 'source_row', frame.index.to_numpy()+1)
            frame = frame.reset_index(drop=True)
            datasets.append(infer(Dataset(path,frame,{**origin, 'sha256':digest},sheet=name)))
        return datasets
    if path.suffix.lower() == '.csv' and first_row is None:
        from .exchange_csv import read_exchange
        restored = read_exchange(path)
        if restored is not None:
            with path.open('rb') as stream:
                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            for dataset in restored:
                dataset.metadata['sha256'] = digest
            return restored
    ds = read_text(path, first_row)
    ds.metadata.update(origin)
    return [infer(ds)]

def save_profile(ds,kind,mapping,units=None):
    profiles=json.loads(PROFILES.read_text(encoding='utf-8')) if PROFILES.exists() else {}
    profiles[ds.signature]={'kind':kind,'mapping':mapping,'units':units or {}}
    PROFILES.write_text(json.dumps(profiles,ensure_ascii=False,indent=2),encoding='utf-8')

def split_series(ds):
    """Long-form multi-sample / multi-scan-rate data keep original row IDs."""
    keys = [grouping_values(ds, role) for role in ('sample', 'scan_rate') if role in ds.mapping]
    if not keys:return [ds]
    if 'sample' in ds.mapping:
        missing = keys[0].fillna('').astype(str).str.strip().eq('')
        if missing.any():
            row = ds.frame.loc[missing, 'source_row'].iloc[0]
            raise NeedsInput(f'原始第 {row} 行缺少样品名，请核对来源后补全。', ds)
    result=[]
    for key,frame in ds.frame.groupby(keys,sort=False,dropna=False):
        key=key if isinstance(key,tuple) else (key,)
        meta=dict(ds.metadata);meta['series_keys']={column.name: str(value) for column, value in zip(keys, key)}
        if 'sample' in ds.mapping:meta['sample_name']=str(frame[ds.mapping['sample']].iloc[0])
        result.append(Dataset(ds.path,frame.reset_index(drop=True),meta,dict(ds.mapping),ds.kind,ds.signature,ds.sheet))
    return result

def values(ds,role):
    if role not in ds.mapping: raise NeedsInput('未识别 '+role+' 列，请在预览窗口指定。',ds)
    data=numeric_series(ds.frame[ds.mapping[role]]).to_numpy(dtype=float)
    if not np.isfinite(data).all(): raise NeedsInput(role+' 列存在空白或非数值；原数据未修改。',ds)
    return data

def unit_factor(ds, role):
    col = ds.mapping.get(role, '')
    override = ds.metadata.get('input_units', {}).get(role)
    unit = declared_unit(col)
    allowed = IMPEDANCE if role == 'z_imag' else UNITS.get(role, ())
    if unit and unit not in allowed:
        raise NeedsInput(f'「{col}」的 {unit} 与该坐标的物理量不兼容。', ds)
    if override:
        chosen = declared_unit(override)
        if unit and unit != chosen:
            raise NeedsInput(f'「{col}」标注 {unit}，与所选 {override} 不一致。', ds)
        unit = chosen
    if not unit and PROFILES.exists():
        profile = json.loads(PROFILES.read_text(encoding='utf-8')).get(ds.signature, {})
        if profile.get('mapping', {}).get(role) == col:
            unit = declared_unit(profile.get('units', {}).get(role, ''))
    if not unit and role == 'two_theta' and col.strip().casefold() in ('angle', '2theta', '2θ', 'position', '列1'):
        header = ds.metadata.get('header_text', '')
        if ds.metadata.get('angle_unit') == 'deg' or re.search(r'diffractometer|\[Scan points\]', header, re.I):
            unit = 'deg'
    if unit not in allowed:
        raise NeedsInput(f'请确认「{col}」的单位。', ds)
    return SCALE[unit]
