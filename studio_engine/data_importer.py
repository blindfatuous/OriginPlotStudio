"""Conservative text/Excel importer. Never drops malformed measurement rows."""
from . import bootstrap
from dataclasses import dataclass, field
from pathlib import Path
import re, json, csv, io, hashlib
import numpy as np
import pandas as pd

class NeedsInput(ValueError):
    def __init__(self, message, dataset=None):
        super().__init__(message); self.dataset=dataset

@dataclass
class Dataset:
    path: Path
    frame: pd.DataFrame
    metadata: dict=field(default_factory=dict)
    mapping: dict=field(default_factory=dict)
    kind: str='unknown'
    signature: str=''
    sheet: str=''

SUPPORTED={'.txt','.csv','.tsv','.xy','.dat','.asc','.mpt','.xlsx','.xls'}
PROFILES=bootstrap.ROOT/'import_profiles.json'

def _tokens(line, sep):
    return next(csv.reader([line], delimiter=sep)) if sep != 'whitespace' else re.split(r'\s+',line.strip())

def _numeric(tokens):
    if len(tokens)<2: return False
    try: return all(np.isfinite(float(v.strip().replace('D','E'))) for v in tokens)
    except (ValueError,TypeError): return False

def _measurement_row(tokens):
    numeric=0
    for v in tokens:
        try:
            if np.isfinite(float(v.strip().replace('D','E'))):numeric+=1
        except (ValueError,TypeError):pass
    return numeric>=2

def read_text(path):
    raw=path.read_bytes()
    if raw[:2] not in [b'\xff\xfe',b'\xfe\xff'] and b'\x00' in raw[:8192]:
        raise NeedsInput('检测到二进制数据；需仪器型号及官方格式转换，不能作为 ASCII 导入。')
    for encoding in (['utf-16'] if raw[:2] in [b'\xff\xfe',b'\xfe\xff'] else ['utf-8-sig','gb18030','cp1252']):
        try: text=raw.decode(encoding);break
        except UnicodeDecodeError: continue
    else: raise NeedsInput('无法解码文件，请提供文本编码。')
    lines=text.splitlines()
    found=None
    for i,line in enumerate(lines):
        if not line.strip(): continue
        for sep in ['\t',',',';','whitespace']:
            parts=_tokens(line,sep)
            following=[l for l in lines[i+1:i+6] if l.strip()]
            if _measurement_row(parts) and following and _measurement_row(_tokens(following[0],sep)) and len(parts)==len(_tokens(following[0],sep)):
                found=(i,sep,len(parts)); break
        if found: break
    if found is None: raise NeedsInput('未找到连续的数值表格；请检查仪器导出格式。')
    start,sep,width=found
    preceding=next((l for l in reversed(lines[:start]) if l.strip()),'')
    names=[t.strip() for t in _tokens(preceding,sep)]
    if len(names)!=width or _numeric(names): names=[f'列{i+1}' for i in range(width)]
    if len(set(names))!=len(names): names=[f'{v}_{i+1}' for i,v in enumerate(names)]
    rows=[]; source=[]; invalid=[]
    for i,line in enumerate(lines[start:],start+1):
        if not line.strip(): continue
        vals=_tokens(line,sep)
        if len(vals)!=width or not _measurement_row(vals): invalid.append(i);continue
        parsed=[]
        for token in vals:
            try:parsed.append(float(token.strip().replace('D','E')))
            except ValueError:parsed.append(token.strip())
        rows.append(parsed);source.append(i)
    if invalid: raise NeedsInput(f'数据区第 {invalid[:10]} 行不是完整数值行；请指定数据区或修正导出格式，未静默删除。')
    frame=pd.DataFrame(rows,columns=names)
    frame.insert(0,'source_row',source)
    meta={'encoding':encoding,'delimiter':sep,'header_text':'\n'.join(lines[:start]),'sha256':hashlib.sha256(raw).hexdigest()}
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

def infer(ds):
    columns=[str(c) for c in ds.frame.columns if c!='source_row']
    roles={
      'potential':r'potential|voltage|电位|电压|^Ewe|^E\s*[/\(]',
      'time':r'^time|时间|^t\s*[/\(]',
      'current_density':r'current.?density|电流密度|(?:mA|A)\s*(?:/\s*g|g\s*\^?\s*-1)|^j\s*[/\(]',
      'capacitance':r'capacitance|比电容|电容|F\s*[/·]?\s*g(?:\b|\^|\+|\-)',
      'cycle':r'cycle|循环|圈数',
      'current':r'^current|电流|^I\s*[/\(]',
      'sample':r'^sample|样品',
      'scan_rate':r'scan.?rate|扫描速率'}
    roles.update({'frequency':r'freq|频率|^f\s*[/\[(]\s*[mkuµμ]?hz',
      'z_real':r"^(?:re\s*\(?z\)?|z\s*re(?:al)?|z[′'](?:\s*[/\(]|$))|实部",
      'z_imag':r'''^\s*[-−－]?\s*(?:im\s*\(?z\)?|z\s*im(?:ag)?|z[″"]|z[′']{2})|虚部''',
      'two_theta':r'2\s*theta|2\s*θ|two.?theta|^angle\b|^position\b|衍射角',
      'intensity':r'intensity|counts|强度'})
    mapping={}
    for role,pattern in roles.items():
        matches=[col for col in columns if re.search(pattern,col,re.I)]
        if role=='current': matches=[col for col in matches if not re.search(roles['current_density'],col,re.I)]
        if len(matches)==1: mapping[role]=matches[0]
    ds.signature=hashlib.sha256(json.dumps({'columns':columns,'delimiter':ds.metadata.get('delimiter'),'instrument':re.findall(r'Instrument Model:.*',ds.metadata.get('header_text',''))},ensure_ascii=False).encode()).hexdigest()
    if PROFILES.exists():
        profile=json.loads(PROFILES.read_text(encoding='utf-8')).get(ds.signature)
        if profile: mapping=profile['mapping']; ds.kind=profile['kind'];ds.metadata['profile_applied']=True
    ds.mapping=mapping
    # Headerless XY needs both an XRD context and a plausible angle grid.
    if not mapping.get('two_theta') and len(columns)==2 and re.search(r'xrd|diffraction',str(ds.path),re.I):
        a=pd.to_numeric(ds.frame[columns[0]],errors='coerce').to_numpy();y=pd.to_numeric(ds.frame[columns[1]],errors='coerce').to_numpy()
        if len(a)>=100 and np.isfinite(a).all() and np.isfinite(y).all() and np.all(np.diff(a)>0) and 0<=a[0]<a[-1]<=180 and np.ptp(a)>=5:
            mapping.update(two_theta=columns[0],intensity=columns[1]);ds.metadata['angle_unit']='deg';ds.metadata['recognition']='XRD-context XY with increasing 0..180 angle grid'
    if ds.kind=='unknown':
        if {'z_real','z_imag'} <= mapping.keys():ds.kind='eis'
        elif {'two_theta','intensity'} <= mapping.keys():ds.kind='xrd'
        elif {'cycle','capacitance'} <= mapping.keys(): ds.kind='rate'
        elif {'current_density','capacitance'} <= mapping.keys(): ds.kind='capacitance'
        elif {'time','potential'} <= mapping.keys(): ds.kind='gcd'
        elif 'potential' in mapping and ('current' in mapping or 'current_density' in mapping): ds.kind='cv'
    if ds.kind=='unknown': ds.metadata['suggestion']='根据波形可预览；无表头及单位的数据必须确认列映射和单位。'
    return ds

def load_file(path):
    path=Path(path).resolve()
    if path.suffix.lower() not in SUPPORTED: raise NeedsInput(f'不支持 {path.suffix}；BIN 需要仪器专用解码器。')
    if path.suffix.lower() in ['.xlsx','.xls']:
        try: sheets=pd.read_excel(path,sheet_name=None,header=None)
        except ImportError as e: raise NeedsInput('读取 XLS 需要 xlrd；可另存为 XLSX。') from e
        datasets=[]
        for name,frame in sheets.items():
            frame = frame.dropna(how='all').dropna(axis=1, how='all')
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
            datasets.append(infer(Dataset(path,frame,{'sha256':hashlib.sha256(path.read_bytes()).hexdigest()},sheet=name)))
        return datasets
    return [infer(read_text(path))]

def save_profile(ds,kind,mapping,units=None):
    profiles=json.loads(PROFILES.read_text(encoding='utf-8')) if PROFILES.exists() else {}
    profiles[ds.signature]={'kind':kind,'mapping':mapping,'units':units or {}}
    PROFILES.write_text(json.dumps(profiles,ensure_ascii=False,indent=2),encoding='utf-8')

def split_series(ds):
    """Long-form multi-sample / multi-scan-rate data keep original row IDs."""
    keys=[ds.mapping[r] for r in ['sample','scan_rate'] if r in ds.mapping]
    if not keys:return [ds]
    result=[]
    for key,frame in ds.frame.groupby(keys,sort=False,dropna=False):
        key=key if isinstance(key,tuple) else (key,)
        meta=dict(ds.metadata);meta['series_keys']=dict(zip(keys,[str(k) for k in key]))
        if 'sample' in ds.mapping:meta['sample_name']=str(frame[ds.mapping['sample']].iloc[0])
        result.append(Dataset(ds.path,frame.reset_index(drop=True),meta,dict(ds.mapping),ds.kind,ds.signature,ds.sheet))
    return result

def values(ds,role):
    if role not in ds.mapping: raise NeedsInput('未识别 '+role+' 列，请在预览窗口指定。',ds)
    data=pd.to_numeric(ds.frame[ds.mapping[role]],errors='coerce').to_numpy(dtype=float)
    if not np.isfinite(data).all(): raise NeedsInput(role+' 列存在空白或非数值；原数据未修改。',ds)
    return data

def unit_factor(ds,role):
    col=ds.mapping.get(role,'')
    profile=json.loads(PROFILES.read_text(encoding='utf-8')).get(ds.signature,{}) if PROFILES.exists() else {}
    label=ds.metadata.get('input_units',{}).get(role,profile.get('units',{}).get(role,col))
    if role in ['potential','current','time']:
        options={'potential':[(r'mV\b',.001),(r'(?:/|\(|\[|\b)V(?:\b|\))',1)],
                 'current':[(r'µA|μA|uA',1e-6),(r'mA\b',.001),(r'(?:/|\(|\[|\b)A(?:\b|\))',1)],
                 'time':[(r'\bms\b',.001),(r'\bmin\b',60),(r'\b(?:s|sec|seconds?)\b',1)]}[role]
        for pattern,factor in options:
            if re.search(pattern,label): return factor
        raise NeedsInput(f'请确认 {col} 的单位（{role}），不能猜测。',ds)
    compact=label.lower().replace(' ','').replace('·','').replace('^','').replace('−','-')
    if role in ['z_real','z_imag']:
        if re.search(r'(?<![A-Za-z])M(?:ohm|Ohm|Ω)',label):return 1e6
        if 'kohm' in compact or 'kω' in compact or 'kΩ' in label:return 1000
        if 'mohm' in compact or 'mω' in compact:return .001
        if 'ohm' in compact or 'ω' in compact or 'Ω' in label:return 1
        raise NeedsInput('请确认阻抗列单位为 Ohm、kOhm 或 mOhm。',ds)
    if role=='two_theta':
        if 'rad' in compact:return 180/np.pi
        if 'deg' in compact or '°' in label or ds.metadata.get('angle_unit')=='deg':return 1
        if re.search(r'diffractometer|2Theta|\[Scan points\]',ds.metadata.get('header_text',''),re.I):return 1
        raise NeedsInput('请确认衍射角为 2θ（度），或在列映射中选择 deg。',ds)
    if role=='current_density':
        if 'ma/g' in compact or 'mag-1' in compact: return .001
        if 'a/g' in compact or 'ag-1' in compact: return 1
    if role=='capacitance':
        if 'mah' in compact or 'ah/' in compact: raise NeedsInput('检测到电池比容量单位，不能当作 F/g 比电容。',ds)
        if 'f/g' in compact or 'fg-1' in compact: return 1
    raise NeedsInput(f'请确认 {col} 的质量归一化单位。',ds)
