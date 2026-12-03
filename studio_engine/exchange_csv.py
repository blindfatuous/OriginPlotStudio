"""CSV interchange with stable dataset identities and lossless column/row provenance."""
import csv
import json
import re
from pathlib import Path

import pandas as pd

from .data_importer import Dataset, NeedsInput, infer

ID, FILE, SHEET, ROW, INFO = '工作台数据集(v1)', '来源文件', '来源工作表', '原始行号', '工作台元数据'
FIXED = (ID, FILE, SHEET, ROW, INFO)
META_KEYS = ('header_text', 'delimiter', 'sha256', 'sample_label', 'confirmed_start_row', 'angle_unit',
             'format', 'active_mass_mg', 'rate_axes', 'suggestion', 'scan_rate_V_s', 'current_A',
             'anodic_current_A', 'low_voltage_V', 'high_voltage_V', 'data_start_row')


def write_csv(items):
    names = {}
    used = set(FIXED)
    blocks = []
    for index, (ds, mode, columns) in enumerate(items, 1):
        frame = ds.frame.drop(columns='source_row').copy()
        for name in frame:
            if name not in names:
                key = name
                while key in used:
                    key += '_'
                used.add(key)
                names[name] = key
        source = ds.source_path
        numeric = [name for name in frame if pd.api.types.is_numeric_dtype(frame[name])]
        info = {'fields': [[name, names[name]] for name in frame], 'numeric': numeric,
                'folder': source.parent.name, 'kind': ds.kind, 'mapping': ds.mapping, 'mode': mode,
                'columns': vars(columns), 'metadata': {k: ds.metadata[k] for k in META_KEYS if k in ds.metadata}}
        frame.rename(columns=names, inplace=True)
        index_cols = pd.DataFrame({ID: index, FILE: source.name, SHEET: ds.sheet, ROW: ds.frame['source_row'], INFO: ''})
        index_cols.iloc[0, -1] = json.dumps(info, ensure_ascii=False, separators=(',', ':'))
        blocks.append(pd.concat([index_cols, frame], axis=1))
    return '\ufeff' + pd.concat(blocks, ignore_index=True).to_csv(index=False)


def read_exchange(path):
    # Generic measurement files can also have a CSV extension and another encoding.
    with path.open('rb') as stream:
        header = stream.readline(256 * 1024).decode('utf-8-sig', errors='replace')
    names = next(csv.reader([header]), [])
    versioned = names[:1] == [ID]
    if not versioned and not (len(names) > 2 and re.fullmatch(r'来源文件_*', names[0])
                              and re.fullmatch(r'来源工作表_*', names[1])
                              and ('source_row' in names or '循环序号' in names)):
        return None
    table = pd.read_csv(path, dtype=str, keep_default_na=False, encoding='utf-8-sig')
    if versioned and names[:5] != list(FIXED):
        raise NeedsInput('工作台 CSV 来源字段不完整，请重新导出。')
    if table.empty:
        raise NeedsInput('工作台 CSV 没有数据记录。')
    datasets = []
    keys = ID if versioned else names[:2]
    for _, group in table.groupby(keys, sort=False, dropna=False):
        group = group.reset_index(drop=True)
        file_col, sheet_col = (FILE, SHEET) if versioned else names[:2]
        if group[file_col].nunique() != 1 or group[sheet_col].nunique() != 1:
            raise NeedsInput('同一数据集编号对应了不同的文件或工作表，请核对导出文件。')
        filename = Path(group[file_col][0]).name
        if not filename:
            raise NeedsInput('工作台 CSV 缺少来源文件名。')
        sheet = group[sheet_col][0]
        if versioned:
            info_cells = group.loc[group[INFO].ne(''), INFO]
            if len(info_cells) != 1:
                raise NeedsInput('数据集描述缺失或重复，请重新导出 CSV。')
            info = json.loads(info_cells.iat[0])
            fields = dict(info['fields'])
            if len(set(fields.values())) != len(fields) or set(fields.values()) & set(FIXED) or 'source_row' in fields:
                raise NeedsInput('工作台 CSV 数据列与来源字段冲突。')
            frame = group[list(fields.values())].copy()
            frame.columns = list(fields)
            for name in info.get('numeric', []):
                frame[name] = pd.to_numeric(frame[name].replace('', float('nan')), errors='raise')
            row_ids = group[ROW]
            metadata = {k: v for k, v in info.get('metadata', {}).items() if k in META_KEYS}
            metadata['source_path'] = str(Path(Path(info.get('folder') or '').name) / filename)
            ds = Dataset(path, frame, metadata, sheet=sheet)
        else:
            frame = group.drop(columns=names[:2]).copy()
            frame = frame.loc[:, frame.ne('').any()]
            row_ids = frame.pop('source_row') if 'source_row' in frame else frame.get('放电末记录号', pd.Series(range(1, len(frame) + 1)))
            ds = Dataset(path, frame, {'source_path': filename}, sheet=sheet)
        ids = pd.to_numeric(row_ids, errors='raise')
        if ids.isna().any() or (ids % 1 != 0).any() or (ids <= 0).any() or ids.duplicated().any():
            raise NeedsInput('原始行号无效或重复，无法区分来源。请按原文件或工作表分别导出。')
        ds.frame.insert(0, 'source_row', ids.astype('int64'))
        ds.metadata['exchange_id'] = str(group.at[0, ID]) if versioned else str(len(datasets) + 1)
        extra = ds.metadata.get('suggestion')
        infer(ds)
        if versioned:
            ds.mapping.update({k: v for k, v in info.get('mapping', {}).items() if v in fields})
            ds.kind = info.get('kind', ds.kind)
            if extra:
                ds.metadata['suggestion'] = extra
            ds.metadata['exchange_mode'] = info.get('mode', '')
            ds.metadata['exchange_columns'] = info.get('columns', {})
        datasets.append(ds)
    return datasets
