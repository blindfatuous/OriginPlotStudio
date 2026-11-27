"""Thread-safe Python API for the desktop workspace."""
from base64 import b64decode, b64encode
from functools import wraps
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import RLock, Thread
from uuid import uuid4
import json
import logging
import os
import tempfile
import time

import numpy as np
import pandas as pd
from PIL import Image

from studio_engine.bootstrap import ROOT
from studio_engine.data_importer import SUPPORTED, load_file
from studio_engine.origin_editor import open_project
from studio_engine.plot_inputs import Columns, ROLES, TEMPLATES, UNITS, column_names, prepare_curves, suggest, suggest_unit
from studio_engine.plot_manager import ChooseGraph
from studio_engine.plot_output import render_plot

log = logging.getLogger(__name__)
_UPLOAD_LIMIT = 40 * 1024 * 1024


def _preview_trace(curve):
    x, y = curve['x'], curve['y']
    if len(x) > 3000:
        indices = np.linspace(0, len(x) - 1, 3000, dtype=int)
        x, y = x[indices], y[indices]
    return {'name': curve['label'], 'x': x.tolist(), 'y': y.tolist()}


def bridge_action(method):
    """Return recoverable errors to the UI with one consistent shape."""
    @wraps(method)
    def call(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except Exception as exc:
            log.debug('Desktop operation failed', exc_info=True)
            return {'ok': False, 'error': str(exc) or type(exc).__name__}
    return call


class StudioAPI:
    def __init__(self, output_root=None):
        self._lock = RLock()
        self._datasets = {}
        self._mappings = {}
        self._previews = {}
        self._mode = ''
        self._explicit_mode = False
        self._custom_template = None
        self._graph = None
        self._graphs = []
        self._busy = False
        self._result = None
        self._error = ''
        self._status = '导入实验数据以开始绘图。'
        self._output_root = Path(output_root) if output_root else None
        self._uploads = None
        self._templates = None
        self._uploaded_paths = set()
        self._update_closing = False

    def handoff_update(self, start_installer):
        with self._lock:
            self._ensure_idle()
            start_installer()
            self._update_closing = True

    def wait_until_idle(self):
        while True:
            with self._lock:
                if not self._busy:
                    return
            time.sleep(.25)

    def _ensure_idle(self):
        if self._update_closing:
            raise RuntimeError('正在关闭工作台以安装更新。')
        if self._busy:
            raise RuntimeError('操作进行中，请等待完成。')

    def _invalidate(self, status):
        self._result = None
        self._previews.clear()
        self._error = ''
        self._status = status

    def _auto_mode(self):
        if self._explicit_mode:
            return
        modes = {entry.kind for entry in self._datasets.values()}
        mode = next(iter(modes)) if len(modes) == 1 else ''
        self._mode = mode if mode in TEMPLATES else ''

    def _mapping_key(self, dataset_id):
        mode = 'gcd' if self._mode == 'gcd_discharge' else self._mode
        return mode, dataset_id

    def _mapped(self, dataset_id):
        entry = self._datasets[dataset_id]
        if self._mode not in ROLES:
            return Columns()
        key = self._mapping_key(dataset_id)
        if key not in self._mappings:
            self._mappings[key] = suggest(entry, self._mode)
        return self._mappings[key]

    def _state(self):
        rows = []
        for dataset_id, entry in self._datasets.items():
            cols = self._mapped(dataset_id)
            shown_path = entry.path.name if entry.path in self._uploaded_paths else str(entry.path)
            rows.append({
                'id': dataset_id, 'name': entry.path.name, 'path': shown_path, 'sheet': entry.sheet,
                'kind': entry.kind, 'points': len(entry.frame), 'columns': column_names(entry),
                'x': cols.x, 'y': cols.y, 'x_unit': cols.x_unit, 'y_unit': cols.y_unit, 'ready': cols.ready,
            })
        roles = ROLES.get(self._mode)
        return {
            'ok': True, 'mode': self._mode,
            'modes': [{'id': key, 'label': label} for key, label in TEMPLATES.items()],
            'rows': rows, 'x_units': list(UNITS[roles[0]]) if roles else [],
            'y_units': list(UNITS[roles[1]]) if roles else [],
            'custom_template': str(self._custom_template) if self._custom_template else '',
            'custom_graph': self._graph or '', 'graphs': self._graphs.copy(),
            'busy': self._busy, 'status': self._status, 'error': self._error, 'result': self._result,
        }

    def get_state(self):
        with self._lock:
            return self._state()

    def poll(self):
        return self.get_state()

    def _add_files(self, candidates, transfer=False):
        previous = {entry.path for entry in self._datasets.values()}
        new_paths = [path for path in dict.fromkeys(candidates) if path not in previous]
        loaded = {}
        failures = []
        for path in new_paths:
            try:
                items = load_file(path)
                if not items:
                    raise ValueError('未找到可用工作表。')
                loaded.update((uuid4().hex, entry) for entry in items)
            except Exception as exc:
                failures.append(f'{path.name}：{exc}')
        if loaded:
            self._datasets.update(loaded)
            if transfer:
                self._uploaded_paths.update(entry.path for entry in loaded.values())
            self._auto_mode()
            self._invalidate(f'已导入 {len(loaded)} 个数据集。')
        if failures:
            self._error = '\n'.join(failures)
        return self._state()

    @bridge_action
    def import_paths(self, paths):
        candidates = [Path(p).resolve() for p in paths]
        with self._lock:
            self._ensure_idle()
            return self._add_files(candidates)

    @bridge_action
    def import_uploads(self, files):
        """Read locally selected measurement files."""
        with self._lock:
            self._ensure_idle()
            if self._uploads is None:
                self._uploads = tempfile.TemporaryDirectory(prefix='origin-studio-drop-')
            candidates = []
            for item in files:
                name = Path(str(item['name'])).name
                if not name or Path(name).suffix.casefold() not in SUPPORTED:
                    raise ValueError(f'不支持的数据文件：{name}')
                encoded = str(item['data'])
                if len(encoded) > (_UPLOAD_LIMIT + 2) // 3 * 4:
                    raise ValueError(f'{name} 超过 40 MB 导入上限。可将文件拖到 EXE 图标上导入。')
                content = b64decode(encoded, validate=True)
                if len(content) > _UPLOAD_LIMIT:
                    raise ValueError(f'{name} 超过 40 MB 导入上限。可将文件拖到 EXE 图标上导入。')
                parent = Path(self._uploads.name) / sha256(content).hexdigest()[:16]
                parent.mkdir(exist_ok=True)
                path = (parent / name).resolve()
                path.write_bytes(content)
                candidates.append(path)
            return self._add_files(candidates, transfer=True)

    @bridge_action
    def remove_items(self, ids):
        with self._lock:
            self._ensure_idle()
            removed = set(ids).intersection(self._datasets)
            if removed:
                for dataset_id in removed:
                    del self._datasets[dataset_id]
                self._mappings = {key: value for key, value in self._mappings.items() if key[1] not in removed}
                self._auto_mode()
                self._invalidate(f'已移除 {len(removed)} 个数据集。')
            return self._state()

    @bridge_action
    def clear_data(self):
        with self._lock:
            self._ensure_idle()
            self._datasets.clear()
            self._mappings.clear()
            if self._uploads is not None:
                self._uploads.cleanup()
                self._uploads = None
            self._uploaded_paths.clear()
            self._graphs = []
            self._auto_mode()
            self._invalidate('已清空导入列表。')
            return self._state()

    @bridge_action
    def import_template(self, name, encoded):
        name = Path(str(name)).name
        if not name or Path(name).suffix.casefold() not in ('.opj', '.opju'):
            raise ValueError('请选择可供 Origin 打开的 OPJ 或 OPJU 文件。')
        if len(encoded) > (_UPLOAD_LIMIT + 2) // 3 * 4:
            raise ValueError('Origin 模板超过 40 MB。')
        content = b64decode(encoded, validate=True)
        if not content or len(content) > _UPLOAD_LIMIT:
            raise ValueError('Origin 模板为空或超过 40 MB。')
        with self._lock:
            self._ensure_idle()
            if self._templates is None:
                self._templates = tempfile.TemporaryDirectory(prefix='origin-studio-templates-')
            folder = Path(self._templates.name) / sha256(content).hexdigest()[:16]
            folder.mkdir(exist_ok=True)
            path = folder / name
            path.write_bytes(content)
            self._custom_template = path
            self._graph = None
            self._graphs = []
            self._mode = 'custom'
            self._explicit_mode = True
            self._invalidate('已选择自定义工程。')
            return self._state()

    @bridge_action
    def choose_graph(self, graph):
        with self._lock:
            self._ensure_idle()
            if graph not in self._graphs:
                raise ValueError('请选择一个可用图页。')
            self._graph = graph
            self._graphs = []
            self._invalidate(f'已选择图页 {graph}。')
            return self._state()

    @bridge_action
    def set_mode(self, mode):
        with self._lock:
            self._ensure_idle()
            if mode not in TEMPLATES and not (mode == 'custom' and self._custom_template):
                raise ValueError('请选择可用的绘图模板。')
            if self._mode != mode:
                self._mode = mode
                self._graphs = []
                self._invalidate('已切换绘图模板。')
            self._explicit_mode = True
            return self._state()

    def _entry(self, dataset_id):
        entry = self._datasets.get(dataset_id)
        if entry is None:
            raise ValueError('未找到该数据集，请从列表中重新选择。')
        return entry

    @bridge_action
    def set_columns(self, dataset_id, x, y, x_unit, y_unit):
        with self._lock:
            self._ensure_idle()
            entry = self._entry(dataset_id)
            roles = ROLES.get(self._mode)
            if not roles:
                raise ValueError('请先选择绘图模板。')
            columns = column_names(entry)
            if x not in columns or y not in columns or x == y:
                raise ValueError('请选择两个不同的数据列。')
            x_unit = x_unit or suggest_unit(entry, roles[0], x)
            y_unit = y_unit or suggest_unit(entry, roles[1], y)
            if x_unit not in UNITS[roles[0]] or y_unit not in UNITS[roles[1]]:
                raise ValueError('请为 X 和 Y 列指定正确的单位。')
            self._mappings[self._mapping_key(dataset_id)] = Columns(x, y, x_unit, y_unit)
            self._invalidate('已更新列映射。')
            return self._state()

    @bridge_action
    def preview_rows(self, dataset_id, offset=0, limit=100):
        with self._lock:
            entry = self._entry(dataset_id)
            cols = self._mapped(dataset_id)
            mode = self._mode
            key = (dataset_id, cols, mode)
            cached = self._previews.get(key)
        offset = max(0, int(offset))
        limit = max(1, min(1000, int(limit)))
        columns = list(entry.frame.columns)
        frame = entry.frame.iloc[offset:offset + limit]
        rows = json.loads(frame.to_json(orient='values', date_format='iso', force_ascii=False, double_precision=15))
        if cached is None:
            series, series_error, series_count = None, None, 0
            if cols.ready:
                try:
                    curves = prepare_curves([(entry, cols)], mode)
                    series_count = len(curves)
                    first = curves[0]
                    series = {**_preview_trace(first),
                              'x_title': first['x_title'], 'y_title': first['y_title'],
                              'traces': [_preview_trace(curve) for curve in curves[1:]]}
                except (ValueError, TypeError) as exc:
                    series_error = str(exc)
            cached = {'series': series, 'series_error': series_error, 'series_count': series_count}
            with self._lock:
                if dataset_id in self._datasets and self._mode == mode and self._mapped(dataset_id) == cols:
                    self._previews[key] = cached
        return {'ok': True, 'columns': columns, 'rows': rows, 'total': len(entry.frame), **cached}

    @bridge_action
    def start_plot(self):
        with self._lock:
            self._ensure_idle()
            if not self._datasets or not self._mode:
                raise ValueError('请先导入数据并选择绘图模板。')
            entries = [(entry, self._mapped(dataset_id)) for dataset_id, entry in self._datasets.items()]
            if not all(cols.ready for _, cols in entries):
                raise ValueError('有数据集缺少 X、Y 列或单位，请先在数据列表中修改映射。')
            self._graphs = []
            self._invalidate('正在调用 Origin 绘图并校验工程…')
            self._busy = True
            template = self._custom_template if self._mode == 'custom' else None
            worker = Thread(target=self._plot, args=(entries, self._mode, template, self._graph), daemon=True)
            try:
                worker.start()
            except RuntimeError:
                self._busy = False
                raise
            return self._state()

    def _plot(self, entries, mode, template, graph):
        result = None
        graphs = []
        error = ''
        output = self._output_root
        if not output and entries[0][0].path in self._uploaded_paths:
            output = ROOT / '绘图结果'
        try:
            artifact = render_plot(entries, mode, template, graph, output_root=output)
            with Image.open(artifact.image) as picture, BytesIO() as preview:
                picture.thumbnail((1760, 1320))
                picture.save(preview, 'PNG')
                url = 'data:image/png;base64,' + b64encode(preview.getvalue()).decode('ascii')
            result = {'preview': url, 'project': str(artifact.project), 'image': str(artifact.image)}
            status = '绘图完成，Origin 工程和图片已保存。'
        except ChooseGraph as exc:
            graphs = list(exc.names)
            status = '该工程包含多个可用图页，请选择图页后重新绘制。'
        except Exception as exc:
            log.exception('Origin plotting failed')
            error = str(exc) or type(exc).__name__
            status = '绘图未完成。'
        with self._lock:
            self._result = result
            self._graphs = graphs
            self._error = error
            self._status = status
            self._busy = False

    @bridge_action
    def export_rows(self, ids=None):
        with self._lock:
            self._ensure_idle()
            selected_ids = list(dict.fromkeys(ids)) if ids is not None else list(self._datasets)
            entries = [self._entry(i) for i in selected_ids]
        if not entries:
            raise ValueError('当前列表没有可导出的数据。')
        taken_names = {name for entry in entries for name in entry.frame.columns}
        source_col = '来源文件'
        sheet_col = '来源工作表'
        while source_col in taken_names:
            source_col += '_'
        while sheet_col in taken_names:
            sheet_col += '_'
        blocks = []
        for entry in entries:
            frame = entry.frame.copy()
            frame.insert(0, source_col, entry.path.name)
            frame.insert(1, sheet_col, entry.sheet or '')
            blocks.append(frame)
        payload = pd.concat(blocks, ignore_index=True)
        csv_text = '\ufeff' + payload.to_csv(index=False)
        with self._lock:
            self._status = f'已导出 {len(entries)} 个数据集的 CSV。'
            self._error = ''
            return {**self._state(), 'csv': csv_text}

    @bridge_action
    def open_origin(self):
        with self._lock:
            if not self._result:
                raise ValueError('请先生成 Origin 工程。')
            project = self._result['project']
        open_project(project)
        with self._lock:
            self._status = '已将工程交给 Origin 打开。'
            self._error = ''
            return self._state()

    @bridge_action
    def open_output(self):
        import pythoncom

        with self._lock:
            if not self._result:
                raise ValueError('请先绘图。')
            project = Path(self._result['project'])
            image = Path(self._result['image'])
        directory = project.parent
        if not directory.is_dir():
            raise ValueError(f'输出目录已移动或不存在。\n{directory}')
        folder = None
        pythoncom.CoInitialize()
        try:
            os.startfile(directory, 'open')
        except OSError as exc:
            log.info('Explorer could not open output directory: %s', exc)
            files = []
            for kind, path in [('project', project), ('image', image)]:
                if path.is_file():
                    files.append({'kind': kind, 'name': path.name, 'size': path.stat().st_size})
            folder = {'path': str(directory), 'files': files}
        finally:
            pythoncom.CoUninitialize()
        with self._lock:
            self._status = '已在工作台显示输出目录。' if folder else '已打开绘图结果文件夹。'
            self._error = ''
            return {**self._state(), 'output_folder': folder}
