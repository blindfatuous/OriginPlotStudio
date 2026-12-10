"""Versioned provenance for an editable Origin result and its rendered image."""
from dataclasses import asdict
import json
from pathlib import Path

from .origin_controller import sha256


RECORD_NAME = 'plot-record.json'


def stable_identity(dataset):
    path = dataset.source_path
    return [dataset.metadata.get('sample_label') or path.stem,
            path.parent.name if path.stem.casefold() == 'eis' else '',
            dataset.sheet, dataset.metadata.get('exchange_id', '')]


def _row_spans(rows, first, last):
    spans = []
    for row in rows:
        value = int(row)
        if not first <= value <= last:
            continue
        if spans and spans[-1][1] + 1 == value:
            spans[-1][1] = value
        else:
            spans.append([value, value])
    return spans


def make_record(mode, graph, entries, curves, template, custom, project, preview, origin):
    inputs = []
    for dataset, columns in entries:
        inputs.append({
            'name': dataset.source_path.name, 'source': str(dataset.source_path),
            'read_source': str(dataset.path),
            'sha256': dataset.metadata.get('sha256', ''), 'sheet': dataset.sheet,
            'confirmed_start_row': dataset.metadata.get('confirmed_start_row'),
            'identity': stable_identity(dataset), 'columns': asdict(columns),
        })
    traces = []
    for curve in curves:
        dataset = curve['dataset']
        analysis = curve['analysis']
        rows = dataset.frame['source_row']
        first = int(analysis.get('start_source_row', rows.iloc[0]))
        last = int(analysis.get('end_source_row', rows.iloc[-1]))
        traces.append({
            'label': curve['label'], 'source': dataset.source_path.name,
            'sheet': dataset.sheet, 'points': len(curve['x']),
            'source_range': [first, last], 'source_spans': _row_spans(rows, first, last),
            'axes': [curve['x_title'], curve['y_title']],
            'analysis': analysis,
        })
    return {
        'schema': 1, 'mode': mode, 'graph': graph, 'origin_version': origin,
        'project': project.name, 'image': preview.name,
        'template': {'name': template.name, 'sha256': sha256(template), 'custom': custom},
        'inputs': inputs, 'curves': traces,
    }


def read_record(project):
    path = Path(project).parent / RECORD_NAME
    if path.stat().st_size > 4 * 1024**2:
        raise ValueError('绘图记录过大。')
    record = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(record, dict) or record.get('schema') != 1
            or record.get('project') != Path(project).name
            or not isinstance(record.get('inputs'), list)):
        raise ValueError('绘图记录格式不受支持。')
    return record


def portable_record(record):
    """Remove the absolute source path from the exported copy."""
    return {**record, 'inputs': [{key: value for key, value in item.items() if key not in {'source', 'read_source'}}
                                  for item in record['inputs']]}
