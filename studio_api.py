"""Thread-safe Python API for the desktop workspace."""
from base64 import b64decode, b64encode
from collections import Counter
from dataclasses import asdict
from functools import wraps
from hashlib import file_digest, sha256
from datetime import datetime
from pathlib import Path
from threading import Event, RLock, Thread
from uuid import uuid4
import csv
import io
import json
import logging
import os
import tempfile
import time

from studio_engine.bootstrap import ROOT
from studio_engine import rust_core
from studio_engine.data_importer import DataRegionError, SUPPORTED, load_file
from studio_engine.origin_controller import OriginController
from studio_engine.origin_editor import open_folder, open_project
from studio_engine.origin_installation import discover_origin, executable
from studio_engine.plot_record import RECORD_NAME, portable_record, read_record, stable_identity
from studio_engine.plot_inputs import (Columns, ROLES, TEMPLATES, UNITS, column_names, needs_sample_name,
                                       prepare_curves, suggest, suggest_unit, validate_dataset_columns)
from studio_engine.exchange_csv import write_csv
from studio_engine.plot_manager import ChooseGraph, inspect_template
from studio_engine.preview import preview_series
from studio_engine.result_history import read_recent, with_preview
from studio_engine.runtime_paths import lock_file, write_json
from studio_engine.plot_output import render_plot
from studio_engine.workspace_draft import prune_uploads, read_draft, store_draft

log = logging.getLogger(__name__)
_UPLOAD_LIMIT = 40 * 1024 * 1024


class PlotCancelled(Exception):
    pass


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
        self._source_aliases = {}
        self._import_issues = {}
        self._import_revisions = {}
        self._revision_retries = {}
        self._mappings = {}
        self._row_modes = {}
        self._undo_mapping = None
        self._undo_removal = None
        self._previews = {}
        self._plan_request = 0
        self._planned = None
        self._mode = ''
        self._explicit_mode = False
        self._custom_template = None
        self._use_custom_template = False
        self._template_graphs = None
        self._graph = None
        self._graphs = []
        self._busy = False
        self._task = None
        self._cancel = Event()
        self._idle = Event()
        self._idle.set()
        self._revision = 0
        self._result_revision = -1
        self._error = ''
        self._status = '导入实验数据以开始绘图。'
        self._output_root = Path(output_root).resolve() if output_root else None
        self._results_directory = self._output_root or ROOT / '绘图结果'
        self._history_path = (self._output_root or ROOT) / 'recent-plots.json'
        self._appearance_path = self._history_path.with_name('appearance.json')
        self._origin_path = self._history_path.with_name('origin-settings.json')
        self._draft_path = self._history_path.with_name('workspace-draft.json')
        self._preset_path = self._history_path.with_name('plot-presets.json')
        self._upload_folder = self._history_path.parent / 'workspace-uploads'
        self._pending_draft = read_draft(self._draft_path)
        try:
            prune_uploads(self._upload_folder, {item.get('path') for item in self._pending_draft['rows']
                                                if isinstance(item, dict)})
        except OSError:
            log.warning('Could not clean expired workspace uploads', exc_info=True)
        self._theme = self._read_theme()
        self._recent = read_recent(self._history_path)
        self._result = with_preview(self._recent[0]) if self._recent else None
        self._templates = None
        self._uploaded_paths = set()
        self._window_paths = set()
        self._update_closing = False

    def _read_theme(self):
        try:
            config = json.loads(self._appearance_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return 'light'
        return 'dark' if isinstance(config, dict) and config.get('theme') == 'dark' else 'light'

    @property
    def theme(self):
        return self._theme

    @bridge_action
    def set_theme(self, theme):
        if theme not in ('light', 'dark'):
            raise ValueError('请选择浅色或深色主题。')
        with self._lock:
            write_json(self._appearance_path, {'theme': theme})
            self._theme = theme
        return {'ok': True, 'theme': theme}

    def _manual_origin(self):
        try:
            data = json.loads(self._origin_path.read_text(encoding='utf-8'))
            return data.get('executable', '') if isinstance(data, dict) and isinstance(data.get('executable'), str) else ''
        except (OSError, ValueError):
            return ''

    @bridge_action
    def origin_status(self):
        manual = self._manual_origin()
        found = discover_origin(manual)
        return {'ok': True, 'path': str(found.path or ''), 'source': found.source, 'status': found.status,
                'automation': bool(found.automation), 'manual': manual}

    @bridge_action
    def set_origin_path(self, value):
        if not isinstance(value, str):
            raise ValueError('请输入 Origin EXE 的完整路径。')
        value = value.strip().strip('"')
        if value and not executable(value):
            raise ValueError('请指定现有的 Origin EXE 文件。')
        write_json(self._origin_path, {'executable': value})
        return self.origin_status()

    @bridge_action
    def launch_origin(self):
        open_project(manual=self._manual_origin())
        return self.origin_status()

    def handoff_update(self, start_installer):
        with self._lock:
            self._ensure_idle()
            start_installer()
            self._update_closing = True

    def wait_until_idle(self, timeout=None):
        return self._idle.wait(timeout)

    def request_shutdown(self):
        with self._lock:
            if self._busy:
                self._cancel.set()

    def _ensure_idle(self):
        if self._update_closing:
            raise RuntimeError('正在关闭工作台以安装更新。')
        if self._busy:
            raise RuntimeError('操作进行中，请等待完成。')

    def _invalidate(self, status):
        self._revision += 1
        self._previews.clear()
        self._planned = None
        self._error = ''
        self._status = status
        self._save_draft()

    def _save_draft(self):
        if self._pending_draft['rows']:
            return
        rows = []
        for key, dataset in self._datasets.items():
            data = dataset.metadata
            rows.append({'path': str(dataset.path), 'source': str(dataset.source_path), 'sheet': dataset.sheet,
                         'exchange_id': data.get('exchange_id', ''),
                         'sha256': data.get('sha256', ''), 'first_row': data.get('confirmed_start_row'),
                         'label': data.get('sample_label'), 'revision': data.get('revision_suffix'),
                         'mode': self._row_modes.get(key), 'uploaded': dataset.path in self._uploaded_paths,
                         'window': dataset.path in self._window_paths,
                         'mappings': {mode: asdict(cols) for (mode, entry), cols in self._mappings.items() if entry == key}})
        try:
            store_draft(self._draft_path, rows, self._mode if self._explicit_mode else '')
        except OSError:
            log.warning('Could not save workspace recovery state', exc_info=True)

    @bridge_action
    def discard_draft(self):
        with self._lock:
            self._ensure_idle()
            self._pending_draft = {'rows': []}
            self._save_draft()
            return self._state()

    @bridge_action
    def restore_draft(self):
        with self._lock:
            self._ensure_idle()
            old = self._pending_draft
            loaded, errors = {}, []
            documents = {}
            current = {(str(ds.path), ds.sheet, ds.metadata.get('sha256'), ds.metadata.get('exchange_id', ''))
                       for ds in self._datasets.values()}
            for config in old['rows']:
                if not isinstance(config, dict) or not all(isinstance(config.get(k), str) for k in ('path','source','sheet')):
                    continue
                path = Path(config['path'])
                source = Path(config['source'])
                identity = (config['path'], config['sheet'], config.get('sha256'), config.get('exchange_id', ''))
                if identity in current:
                    continue
                token = (path, source, config.get('first_row'))
                try:
                    if token not in documents:
                        documents[token] = load_file(path, source_path=source, first_row=token[2])
                    dataset = next((ds for ds in documents[token] if ds.sheet == config['sheet']
                                    and ds.metadata.get('exchange_id', '') == config.get('exchange_id', '')), None)
                    if dataset is None or config.get('sha256') != dataset.metadata.get('sha256'):
                        raise ValueError('原文件版本或工作表已变化，请重新导入。')
                    key = uuid4().hex
                    if config.get('uploaded') and dataset.path.is_relative_to(self._upload_folder):
                        self._uploaded_paths.add(dataset.path)
                    if config.get('window'):
                        self._window_paths.add(dataset.path)
                    dataset.metadata['import_source'] = str(source)
                    if config.get('label'):
                        dataset.metadata['sample_label'] = config['label']
                    if config.get('revision'):
                        dataset.metadata['revision_suffix'] = config['revision']
                    if config.get('mode') in ROLES:
                        self._row_modes[key] = config['mode']
                    for mode, fields in config.get('mappings', {}).items():
                        columns = Columns(**fields)
                        if mode in ROLES and columns.ready and {columns.x, columns.y} <= set(column_names(dataset)):
                            validate_dataset_columns(dataset, columns, mode)
                            self._mappings[self._mapping_key(key, mode)] = columns
                    loaded[key] = dataset
                    current.add(identity)
                except (OSError, ValueError, TypeError) as exc:
                    errors.append(f'{source.name}：{exc}')
            if not self._datasets and old.get('mode') in TEMPLATES:
                self._mode, self._explicit_mode = old['mode'], True
            self._pending_draft = {'rows': []}
            self._datasets.update(loaded)
            self._auto_mode()
            self._invalidate(f'已恢复 {len(loaded)} 个草稿数据集。')
            if errors:
                self._error = '\n'.join(dict.fromkeys(errors))
            return self._state()

    def _auto_mode(self):
        if not self._explicit_mode:
            modes = {self._row_mode(key) for key in self._datasets}
            self._mode = next(iter(modes)) if len(modes) == 1 else ''

    def _row_mode(self, dataset_id):
        if self._explicit_mode:
            return self._mode
        kind = self._row_modes.get(dataset_id, self._datasets[dataset_id].kind)
        return kind if kind in ROLES else ''

    @staticmethod
    def _mapping_key(dataset_id, mode):
        return ('gcd' if mode == 'gcd_discharge' else mode), dataset_id

    def _mapped(self, dataset_id):
        mode = self._row_mode(dataset_id)
        if mode not in ROLES:
            return Columns()
        key = self._mapping_key(dataset_id, mode)
        return self._mappings.get(key) or suggest(self._datasets[dataset_id], mode)

    def _structure_key(self, dataset_id):
        entry = self._datasets[dataset_id]
        roles = entry.metadata.get('rate_axes')
        return (self._row_mode(dataset_id), entry.kind, entry.signature, tuple(column_names(entry)),
                entry.metadata.get('format'), tuple(roles['y'].items()) if roles else ())

    def _sample_requirements(self, ids):
        sources = {}
        for key in ids:
            entry = self._datasets[key]
            sources.setdefault(entry.source_path.stem.casefold(), set()).add(
                (entry.path, entry.metadata.get('exchange_id', '')))
        return {key: needs_sample_name(self._datasets[key], len(sources[self._datasets[key].source_path.stem.casefold()]) > 1)
                for key in ids}

    def _state(self):
        rows = []
        missing_names = self._sample_requirements(self._datasets)
        structures = Counter(self._structure_key(key) for key in self._datasets)
        for dataset_id, entry in self._datasets.items():
            cols = self._mapped(dataset_id)
            source = entry.source_path
            missing_name = missing_names[dataset_id]
            mode = self._row_mode(dataset_id)
            roles = ROLES.get(mode)
            rows.append({
                'id': dataset_id, 'name': source.name, 'path': str(source), 'sheet': entry.sheet,
                'sample_label': entry.metadata.get('sample_label', ''), 'source_folder': source.parent.name,
                'needs_sample': missing_name, 'mode_hint': entry.metadata.get('suggestion', ''),
                'rate_axes': entry.metadata.get('rate_axes'),
                'confirmed_start_row': entry.metadata.get('confirmed_start_row'),
                'kind': entry.kind, 'mode': mode, 'points': len(entry.frame), 'columns': column_names(entry),
                'x': cols.x, 'y': cols.y, 'x_unit': cols.x_unit, 'y_unit': cols.y_unit,
                'ready': cols.ready and not missing_name,
                'compatible': structures[self._structure_key(dataset_id)] - 1,
                'x_units': list(UNITS[roles[0]]) if roles else [],
                'y_units': list(UNITS[roles[1]]) if roles else [],
            })
        roles = ROLES.get(self._mode)
        task = dict(self._task) if self._task else None
        if task and (task['revision'] != self._revision or task['outcome'] not in ('failed', 'cancelled')):
            task.pop('remaining_ids', None)
        if task and self._busy:
            task.update(elapsed=round(time.monotonic() - task['started']),
                        stage_seconds=round(time.monotonic() - task['stage_started']))
        return {
            'ok': True, 'mode': self._mode, 'auto_mode': not self._explicit_mode,
            'results_directory': str(self._results_directory),
            'calculation_engine': 'rust' if rust_core.enabled() else 'python',
            'import_issues': [{'id': key, 'name': str(source or path), 'error': error}
                              for key, (path, source, error) in self._import_issues.items()],
            'import_revisions': [{'id': key, 'name': str(item[1]), 'results': item[4]}
                                 for key, item in self._import_revisions.items()],
            'draft_count': len(self._pending_draft['rows']), 'can_undo_removal': self._undo_removal is not None,
            'modes': [{'id': key, 'label': label} for key, label in TEMPLATES.items()],
            'rows': rows, 'x_units': list(UNITS[roles[0]]) if roles else [],
            'y_units': list(UNITS[roles[1]]) if roles else [],
            'custom_template': str(self._custom_template) if self._custom_template else '',
            'custom_graph': self._graph or '', 'graphs': self._graphs.copy(),
            'use_custom_template': self._use_custom_template, 'can_undo_mapping': self._undo_mapping is not None,
            'task': task, 'recent': self._recent[:], 'result_current': self._result_revision == self._revision,
            'busy': self._busy, 'status': self._status, 'error': self._error, 'result': self._result,
        }

    def get_state(self):
        with self._lock:
            return self._state()

    def poll(self):
        return self.get_state()

    def _add_files(self, candidates, sources=None, first_row=None, revision_policy='ask', expected=''):
        previous = {}
        for key, entry in self._datasets.items():
            identity = self._source_identity(Path(entry.metadata.get('import_source', entry.source_path)))
            previous.setdefault(identity, []).append(key)
        loaded = {}
        failures = []
        for path in dict.fromkeys(candidates):
            source = sources[path] if sources is not None else None
            original = source or path
            identity = self._source_identity(original)
            identified = original.parent != Path('.')
            old_ids = previous.get(identity, []) if identified else []
            existing_issue = next((key for key, (old, hint, _) in self._import_issues.items()
                                   if old == path or (identified and self._source_identity(hint or old) == identity)),
                                  None)
            try:
                digest = ''
                if old_ids or expected:
                    with path.open('rb') as stream:
                        digest = file_digest(stream, 'sha256').hexdigest()
                    if expected and digest != expected:
                        raise ValueError('文件在确认后又发生了变化，请重新导入。')
                    if any((self._datasets.get(key) or loaded[key]).metadata.get('sha256') == digest for key in old_ids):
                        continue
                    if old_ids and revision_policy == 'ask':
                        old_sources = {str(self._datasets[key].source_path) for key in old_ids if key in self._datasets}
                        affected = [Path(record['project']).name for record in self._recent if any(
                            value == source or value.startswith(source + ' / ') for value in record['inputs'] for source in old_sources)]
                        self._import_revisions[uuid4().hex] = (path, original, source, digest, affected)
                        continue
                items = load_file(path, source_path=source, first_row=first_row)
                if not items:
                    raise ValueError('未找到可用工作表。')
                if expected and any(item.metadata.get('sha256') not in ('', None, expected) for item in items):
                    raise ValueError('文件读取期间发生了变化，请重新导入。')
                transfer = {}
                if old_ids and revision_policy == 'replace':
                    transfer = {self._datasets[key].sheet: (key, self._datasets[key]) for key in old_ids}
                new_ids = []
                for entry in items:
                    entry.metadata['import_source'] = str(original)
                    if digest:
                        entry.metadata['sha256'] = entry.metadata.get('sha256') or digest
                    if old_ids and revision_policy == 'keep':
                        entry.metadata['revision_suffix'] = digest[:8]
                    key = uuid4().hex
                    loaded[key] = entry
                    new_ids.append(key)
                    if entry.sheet in transfer:
                        old_key, old_entry = transfer[entry.sheet]
                        if entry.signature == old_entry.signature:
                            if old_entry.metadata.get('sample_label'):
                                entry.metadata['sample_label'] = old_entry.metadata['sample_label']
                            if old_key in self._row_modes:
                                self._row_modes[key] = self._row_modes[old_key]
                            self._mappings.update({(mode, key): cols for (mode, ds), cols in self._mappings.items()
                                                   if ds == old_key})
                if revision_policy == 'replace' and old_ids:
                    self._remove_data(old_ids)
                if revision_policy == 'keep' and old_ids:
                    for key in old_ids:
                        old = self._datasets[key]
                        old.metadata['revision_suffix'] = old.metadata['sha256'][:8]
                previous[identity] = new_ids + (old_ids if revision_policy == 'keep' else [])
                if existing_issue:
                    del self._import_issues[existing_issue]
                    self._revision_retries.pop(existing_issue, None)
            except DataRegionError as exc:
                issue_id = existing_issue or uuid4().hex
                self._import_issues[issue_id] = (path, source, str(exc))
                if expected:
                    self._revision_retries[issue_id] = (revision_policy, expected)
                failures.append(f'{original.name}：{exc}')
            except Exception as exc:
                failures.append(f'{path.name}：{exc}')
        if loaded:
            self._datasets.update(loaded)
            for key, entry in loaded.items():
                self._restore_mapping(key, entry)
            if sources is not None:
                self._uploaded_paths.update(entry.path for entry in loaded.values())
            self._auto_mode()
            self._invalidate(f'已导入 {len(loaded)} 个数据集。')
        if failures:
            self._error = '\n'.join(failures)
        return self._state()

    def _source_identity(self, source):
        return self._source_aliases.get(source, source)

    @bridge_action
    def import_paths(self, paths, in_window=False):
        candidates = {Path(p).absolute(): Path(p).resolve() for p in paths}
        with self._lock:
            self._ensure_idle()
            # Remember aliases of files explicitly opened on disk. Uploaded
            # source hints remain display-only and are never resolved on disk.
            self._source_aliases.update(candidates)
            if in_window:
                self._window_paths.update(candidates.values())
            return self._add_files(candidates.values())

    @bridge_action
    def import_native_files(self, paths):
        if not isinstance(paths, list) or not all(isinstance(path, str) and Path(path).is_absolute() for path in paths):
            raise ValueError('请通过文件选择窗口导入本地数据。')
        return self.import_paths(paths, in_window=True)

    @bridge_action
    def resolve_import_revision(self, issue_id, action):
        with self._lock:
            self._ensure_idle()
            item = self._import_revisions.pop(issue_id, None)
            if item is None or action not in {'replace', 'keep', 'dismiss'}:
                raise ValueError('请选择有效的文件版本处理方式。')
            if action == 'dismiss':
                return self._state()
            path, _, source, digest, _ = item
            return self._add_files([path], {path: source} if source is not None else None,
                                   revision_policy=action, expected=digest)

    @bridge_action
    def import_uploads(self, files):
        """Read locally selected measurement files."""
        with self._lock:
            self._ensure_idle()
            sources = {}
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
                # A content digest is evidence of equal bytes, not sample identity.
                # The optional source hint is never used for filesystem access.
                original = Path(item.get('source_path') or name)
                if original.name != name:
                    raise ValueError('来源路径与所选文件名不一致。')
                parent = self._upload_folder / uuid4().hex
                parent.mkdir(parents=True)
                path = parent / name
                path.write_bytes(content)
                sources[path] = original
            return self._add_files(sources, sources=sources)

    @bridge_action
    def retry_import(self, issue_id, first_row):
        with self._lock:
            self._ensure_idle()
            if type(first_row) is not int or first_row < 1:
                raise ValueError('请输入从 1 开始的原始行号。')
            if issue_id not in self._import_issues:
                raise ValueError('请重新选择待处理的文件。')
            path, source, _ = self._import_issues[issue_id]
            policy, digest = self._revision_retries.get(issue_id, ('ask', ''))
            return self._add_files([path], {path: source} if source is not None else None,
                                   first_row, revision_policy=policy, expected=digest)

    @bridge_action
    def dismiss_import(self, issue_id):
        with self._lock:
            self._ensure_idle()
            self._import_issues.pop(issue_id, None)
            self._revision_retries.pop(issue_id, None)
            self._error = ''
            return self._state()

    @bridge_action
    def remove_items(self, ids):
        with self._lock:
            self._ensure_idle()
            removed = set(ids).intersection(self._datasets)
            if removed:
                self._remember_removal()
                self._remove_data(removed)
                if not self._datasets:
                    self._explicit_mode = False
                self._auto_mode()
                self._invalidate(f'已移除 {len(removed)} 个数据集。')
            return self._state()

    @bridge_action
    def clear_data(self):
        with self._lock:
            self._ensure_idle()
            self._remember_removal()
            self._datasets.clear()
            self._source_aliases.clear()
            self._mappings.clear()
            self._row_modes.clear()
            self._undo_mapping = None
            self._import_issues.clear()
            self._import_revisions.clear()
            self._explicit_mode = False
            self._auto_mode()
            self._invalidate('已清空导入列表。')
            return self._state()

    def _remove_data(self, ids):
        for key in ids:
            self._datasets.pop(key, None)
            self._row_modes.pop(key, None)
        self._mappings = {key: value for key, value in self._mappings.items() if key[1] not in ids}
        self._undo_mapping = None

    def _remember_removal(self):
        self._undo_removal = (dict(self._datasets), dict(self._mappings), dict(self._row_modes),
                              dict(self._import_issues), dict(self._source_aliases), self._mode, self._explicit_mode)

    @bridge_action
    def undo_removal(self):
        with self._lock:
            self._ensure_idle()
            if self._undo_removal is None:
                raise ValueError('当前没有可撤销的移除。')
            rows, mappings, modes, issues, aliases, mode, explicit = self._undo_removal
            self._undo_removal = None
            self._datasets = {**rows, **self._datasets}
            self._mappings = {**mappings, **self._mappings}
            self._row_modes = {**modes, **self._row_modes}
            self._import_issues = {**issues, **self._import_issues}
            self._source_aliases.update(aliases)
            if explicit:
                self._mode, self._explicit_mode = mode, True
            self._auto_mode()
            self._invalidate('已撤销上次移除。')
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
            self._use_custom_template = True
            self._template_graphs = None
            self._invalidate('已选择自定义工程。')
            return self._state()

    @bridge_action
    def choose_graph(self, graph):
        with self._lock:
            self._ensure_idle()
            if graph not in (self._template_graphs or self._graphs):
                raise ValueError('请选择一个可用图页。')
            self._graph = graph
            self._graphs = list(self._template_graphs or self._graphs)
            self._invalidate(f'已选择图页 {graph}。')
            return self._state()

    @bridge_action
    def set_mode(self, mode):
        with self._lock:
            self._ensure_idle()
            if mode == 'auto':
                self._explicit_mode = False
                self._auto_mode()
                self._invalidate('已恢复按导入数据自动识别模板。')
                return self._state()
            if mode not in TEMPLATES and not (mode == 'custom' and self._custom_template):
                raise ValueError('请选择可用的绘图模板。')
            if self._mode != mode:
                self._mode = mode
                self._invalidate('已切换数据处理方式。')
            self._explicit_mode = True
            if mode == 'custom':
                self._use_custom_template = True
            return self._state()

    @bridge_action
    def set_row_mode(self, dataset_id, mode):
        with self._lock:
            self._ensure_idle()
            self._entry(dataset_id)
            if self._explicit_mode or mode not in TEMPLATES:
                raise ValueError('请选择自动识别模式，再确认该数据集的处理方式。')
            self._row_modes[dataset_id] = mode
            self._auto_mode()
            self._invalidate('已确认该数据集的处理方式。')
            return self._state()

    @bridge_action
    def set_template_source(self, use_custom):
        with self._lock:
            self._ensure_idle()
            if use_custom and not self._custom_template:
                raise ValueError('请先选择自定义 Origin 工程。')
            if not use_custom and self._mode == 'custom':
                self._explicit_mode = False
                self._auto_mode()
            self._use_custom_template = bool(use_custom)
            self._invalidate('已切换外观模板。')
            return self._state()

    def _entry(self, dataset_id):
        entry = self._datasets.get(dataset_id)
        if entry is None:
            raise ValueError('未找到该数据集，请从列表中重新选择。')
        return entry

    def _restore_mapping(self, dataset_id, entry):
        mode = entry.metadata.get('exchange_mode')
        if mode not in TEMPLATES:
            return
        # CSV records the previously selected processing, even for ambiguous headers.
        self._row_modes[dataset_id] = mode
        try:
            columns = Columns(**entry.metadata.get('exchange_columns', {}))
            if columns.ready and {columns.x, columns.y} <= set(column_names(entry)):
                validate_dataset_columns(entry, columns, mode)
                self._mappings[self._mapping_key(dataset_id, mode)] = columns
        except (TypeError, ValueError):
            pass

    @bridge_action
    def set_columns(self, dataset_id, x, y, x_unit, y_unit, sample_label=None, apply_matching=False):
        with self._lock:
            self._ensure_idle()
            entry = self._entry(dataset_id)
            mode = self._row_mode(dataset_id)
            if mode not in ROLES:
                raise ValueError('请先确认数据处理方式。')
            if x not in column_names(entry) or y not in column_names(entry) or x == y:
                raise ValueError('请选择两个不同的数据列。')
            roles = ROLES[mode]
            columns = Columns(x, y, x_unit or suggest_unit(entry, roles[0], x),
                              y_unit or suggest_unit(entry, roles[1], y))
            label = None if sample_label is None else str(sample_label).strip()
            if label is not None and ('\n' in label or '\r' in label):
                raise ValueError('样品名必须在一行内。')
            targets = [dataset_id]
            if apply_matching:
                signature = self._structure_key(dataset_id)
                targets.extend(key for key in self._datasets if key != dataset_id and self._structure_key(key) == signature)
            for key in targets:
                validate_dataset_columns(self._datasets[key], columns, mode)
            keys = [self._mapping_key(key, mode) for key in targets]
            self._undo_mapping = (dataset_id, entry.metadata.get('sample_label'), {key: self._mappings.get(key) for key in keys})
            if label is not None:
                entry.metadata['sample_label'] = label
            self._mappings.update(dict.fromkeys(keys, columns))
            self._invalidate(f'已更新 {len(targets)} 个数据集的列映射。')
            return self._state()

    @bridge_action
    def undo_columns(self):
        with self._lock:
            self._ensure_idle()
            if not self._undo_mapping:
                raise ValueError('当前没有可撤销的列映射。')
            dataset_id, label, mappings = self._undo_mapping
            self._undo_mapping = None
            entry = self._entry(dataset_id)
            if label is None:
                entry.metadata.pop('sample_label', None)
            else:
                entry.metadata['sample_label'] = label
            for key, previous in mappings.items():
                if previous is None:
                    self._mappings.pop(key, None)
                else:
                    self._mappings[key] = previous
            self._invalidate(f'已撤销 {len(mappings)} 个数据集的列映射更改。')
            return self._state()

    @bridge_action
    def preview_rows(self, dataset_id, offset=0, limit=100, viewport=None):
        with self._lock:
            entry = self._entry(dataset_id)
            cols = self._mapped(dataset_id)
            mode = self._row_mode(dataset_id)
            key = (dataset_id, cols, mode)
            revision = self._revision
            cached = self._previews.get(key)
        offset = max(0, int(offset))
        limit = max(1, min(1000, int(limit)))
        table = entry.display_frame
        frame = table.iloc[offset:offset + limit]
        rows = json.loads(frame.to_json(orient='values', date_format='iso', force_ascii=False, double_precision=15))
        if cached is None:
            curves, series_error = [], None
            if cols.ready:
                try:
                    curves = prepare_curves([(entry, cols)], mode)
                except (ValueError, TypeError) as exc:
                    series_error = str(exc)
            cached = curves, preview_series(curves), series_error
            with self._lock:
                if self._revision == revision:
                    if len(self._previews) >= 8:
                        self._previews.pop(next(iter(self._previews)))
                    self._previews[key] = cached
        curves, overview, series_error = cached
        series = overview if viewport is None else preview_series(curves, viewport)
        return {'ok': True, 'columns': list(table.columns), 'rows': rows, 'total': len(entry.frame),
                'series': series, 'series_error': series_error, 'series_count': len(curves)}

    def _ids(self, ids):
        selected = list(self._datasets) if ids is None else list(dict.fromkeys(ids))
        if not selected:
            raise ValueError('请先选择数据。')
        for key in selected:
            self._entry(key)
        return selected

    def _groups(self, ids):
        groups, unresolved = {}, []
        missing_names = self._sample_requirements(ids)
        for key in ids:
            entry = self._datasets[key]
            mode = self._row_mode(key)
            name = str(entry.source_path) + (' / ' + entry.sheet if entry.sheet else '')
            columns = self._mapped(key)
            reason = ('请确认处理方式' if not mode else '请填写样品名' if missing_names[key] else
                      '请确认数据列与单位' if not columns.ready else '')
            if reason:
                unresolved.append(f'{name} · {reason}')
            else:
                groups.setdefault(mode, []).append((entry, columns))
        return groups, unresolved

    @bridge_action
    def plot_plan(self, ids=None):
        with self._lock:
            self._ensure_idle()
            revision = self._revision
            self._plan_request += 1
            request = self._plan_request
            selected = self._ids(ids)
            groups, unresolved = self._groups(selected)
            if self._import_issues and ids is None:
                unresolved.append('有待确认的数据区，请先确认或跳过。')
            template = self._custom_template if self._use_custom_template else None
            candidates = self._template_graphs
            graph = self._graph if template else None
        if template and candidates is None and groups:
            candidates = inspect_template(template)
        with self._lock:
            if revision != self._revision or self._busy:
                raise ValueError('数据或模板已更改，请重新查看绘图范围。')
            if candidates:
                self._template_graphs = candidates
                graph = graph or (candidates[0] if len(candidates) == 1 else None)
                self._graph = graph
                self._graphs = list(candidates) if len(candidates) > 1 else []
        if template and candidates and not graph:
            unresolved.append('自定义工程有多个可用图页，请选择图页。')
        plans, prepared = [], []
        for mode, entries in groups.items():
            try:
                curves = prepare_curves(entries, mode)
            except (ValueError, TypeError) as exc:
                unresolved.append(f'{TEMPLATES.get(mode, "原始 XY")} · {exc}')
                continue
            prepared.append((mode, entries, curves))
            plans.append({'mode': mode, 'name': TEMPLATES.get(mode, '原始 XY'), 'count': len(curves),
                          'labels': [curve['label'] for curve in curves],
                          'axes': [curves[0]['x_title'], curves[0]['y_title']]})
        with self._lock:
            if revision != self._revision or self._busy:
                raise ValueError('数据或模板已更改，请重新查看绘图范围。')
            if not unresolved and request == self._plan_request:
                self._planned = (revision, selected, prepared)
        return {'ok': True, 'revision': revision, 'groups': plans, 'unresolved': unresolved,
                'template': template.name if template else '', 'graph': graph or '',
                'graphs': list(candidates or ())}

    def _planned_curves(self, ids, revision, mode):
        with self._lock:
            if not self._planned or self._planned[:2] != (revision, ids) or self._revision != revision:
                raise ValueError('方案已变化，请返回后重新确认绘图顺序。')
            for kind, _, curves in self._planned[2]:
                if mode == kind:
                    return curves
        raise ValueError('当前方案中没有该组曲线。')

    @bridge_action
    def preview_group(self, ids, revision, mode, viewport=None):
        curves = self._planned_curves(ids, revision, mode)
        return {'ok': True, 'series': preview_series(curves, viewport),
                'ranges': [[c['analysis'].get('start_source_row'), c['analysis'].get('end_source_row')]
                           for c in curves]}

    @bridge_action
    def export_group(self, ids, revision, mode):
        curves = self._planned_curves(ids, revision, mode)
        def text(value):
            return "'" + value if value.lstrip().startswith(('=', '+', '-', '@')) else value
        output = io.StringIO(newline='')
        output.write('\ufeff')
        writer = csv.writer(output)
        writer.writerow(['曲线序号', '图例', '点序号', 'X 轴', 'Y 轴', 'X', 'Y', 'Y 显示偏移'])
        for index, curve in enumerate(curves, 1):
            label, xt, yt = map(text, (curve['label'], curve['x_title'], curve['y_title']))
            offset = curve['analysis'].get('display_offset', 0)
            writer.writerows((index, label, i, xt, yt, x, y, offset)
                             for i, (x, y) in enumerate(zip(curve['x'], curve['y'], strict=True), 1))
        return {'ok': True, 'csv': output.getvalue()}

    @bridge_action
    def start_plot(self, ids=None, revision=None):
        with self._lock:
            self._ensure_idle()
            if revision is not None and revision != self._revision:
                raise ValueError('数据或模板已更改，请重新确认绘图方案。')
            if self._import_issues and ids is None:
                raise ValueError('有文件的数据区尚待确认，请先处理或选择本次不导入。')
            selected = self._ids(ids)
            groups, unresolved = self._groups(selected)
            if unresolved:
                raise ValueError('\n'.join(unresolved))
            self._error = ''
            self._cancel.clear()
            self._idle.clear()
            self._result_revision = -1
            self._busy = True
            now = time.monotonic()
            self._task = {'id': uuid4().hex, 'stage': '准备绘图', 'started': now, 'stage_started': now,
                          'remaining_ids': selected, 'group': 0, 'groups': len(groups), 'cancel_requested': False,
                          'outcome': 'running', 'published': 0, 'revision': self._revision, 'result_ids': []}
            self._status = '正在准备绘图。'
            template = self._custom_template if self._use_custom_template else None
            prepared = (self._planned[2] if self._planned and self._planned[:2] == (revision, selected) else None)
            self._planned = None
            worker = Thread(target=self._plot, args=(groups, template, self._graph if template else None, prepared),
                            daemon=True, name='origin-plot')
            try:
                worker.start()
            except RuntimeError:
                self._busy = False
                self._task = None
                self._idle.set()
                raise
            return self._state()

    @bridge_action
    def cancel_plot(self, task_id):
        with self._lock:
            if self._busy and self._task['id'] == task_id:
                self._cancel.set()
                self._task['cancel_requested'] = True
                self._status = '已请求停止。当前步骤返回后将停止。'
            return self._state()

    def _checkpoint(self, stage, group, label):
        with self._lock:
            if self._cancel.is_set():
                raise PlotCancelled()
            self._task.update(stage=stage, stage_started=time.monotonic(), group=group, mode=label)
            self._status = f'{group}/{self._task["groups"]} · {label} · {stage}'

    def _remember(self, artifact, entries, mode, template):
        label = TEMPLATES.get(mode, '原始 XY')
        item = {'id': uuid4().hex, 'project': str(artifact.project), 'image': str(artifact.image),
                'time': datetime.now().astimezone().isoformat(timespec='seconds'), 'mode': label,
                'template': template.name if template else '内置 · ' + label, 'graph': artifact.graph,
                'inputs': [str(ds.source_path) + (' / ' + ds.sheet if ds.sheet else '') for ds, _ in entries]}
        item['has_record'] = (artifact.project.parent / RECORD_NAME).is_file()
        preview = with_preview(item)
        with self._lock:
            disk = read_recent(self._history_path)
            previous = {record['project']: record for record in [*self._recent, *disk]}
            self._recent = [item, *previous.values()][:20]
            self._result = preview
            self._result_revision = self._revision
            self._task['published'] += 1
            self._task['remaining_ids'] = [key for key in self._task['remaining_ids']
                                           if self._row_mode(key) != mode]
            self._task['result_ids'].append(item['id'])
            try:
                write_json(self._history_path, self._recent)
            except OSError:
                log.exception('Could not store recent Origin plots')
                return '已生成文件，但无法保存最近结果列表。请在结果页查看保存位置。'
        return ''

    def _plot(self, groups, template, graph, prepared):
        outcome = 'success'
        errors = []
        try:
            # Validate the whole batch before calling Origin on any group.
            if prepared is None:
                prepared = []
                for index, (mode, entries) in enumerate(groups.items(), 1):
                    self._checkpoint('检查数据与单位', index, TEMPLATES.get(mode, '原始 XY'))
                    prepared.append((mode, entries, prepare_curves(entries, mode)))
            first_mode = prepared[0][0]
            self._checkpoint('连接 Origin', 1, TEMPLATES.get(first_mode, '原始 XY'))
            with OriginController() as controller:
                for index, (mode, entries, curves) in enumerate(prepared, 1):
                    label = TEMPLATES.get(mode, '原始 XY')
                    output = self._output_root
                    if not output and (entries[0][0].path in self._uploaded_paths or
                                       entries[0][0].path in self._window_paths):
                        output = self._results_directory
                    def checkpoint(stage):
                        self._checkpoint(stage, index, label)
                    artifact = render_plot(entries, mode, template, graph, output_root=output,
                                           checkpoint=checkpoint, curves=curves, controller=controller)
                    issue = self._remember(artifact, entries, mode, template)
                    if issue:
                        errors.append(issue)
        except PlotCancelled:
            outcome = 'cancelled'
        except ChooseGraph as exc:
            outcome = 'choose_graph'
            with self._lock:
                self._graphs = list(exc.names)
                self._template_graphs = self._graphs
        except Exception as exc:
            outcome = 'failed'
            log.exception('Origin plotting failed')
            errors.append(str(exc) or type(exc).__name__)
        finally:
            with self._lock:
                n = self._task['published']
                if outcome == 'success':
                    self._status = f'绘图完成，已保存 {n} 组 Origin 工程和图片。'
                elif outcome == 'cancelled':
                    self._status = f'任务已停止。已保存 {n} 组结果。'
                elif outcome == 'choose_graph':
                    self._status = '请为自定义工程选择图页，再开始绘制。'
                else:
                    self._status = f'绘图未完成。已保存 {n} 组结果。'
                self._task.update(outcome=outcome, elapsed=round(time.monotonic() - self._task['started']))
                self._error = '\n'.join(dict.fromkeys(errors))
                self._busy = False
                self._idle.set()

    @bridge_action
    def select_result(self, result_id):
        with self._lock:
            self._ensure_idle()
            item = next((r for r in self._recent if r.get('id') == result_id), None)
            if item is None:
                raise ValueError('未找到该次绘图。')
            if not Path(item['project']).is_file() and not Path(item['image']).is_file():
                raise ValueError('本次结果的工程与图片已移动或删除。')
            if self._result is None or self._result.get('id') != result_id:
                self._result = with_preview(item)
                self._result_revision = (self._task['revision'] if self._task and
                                         result_id in self._task['result_ids'] else -1)
            return self._state()

    def _result_record(self, result_id):
        item = next((record for record in self._recent if record['id'] == result_id), None)
        if item is None:
            raise ValueError('未找到该绘图记录。')
        try:
            return read_record(item['project'])
        except FileNotFoundError as exc:
            raise ValueError('这次绘图没有可用的记录文件。') from exc

    @bridge_action
    def export_plot_record(self, result_id):
        return {'ok': True, 'record': portable_record(self._result_record(result_id))}

    def _presets(self):
        try:
            saved = json.loads(self._preset_path.read_text(encoding='utf-8'))
            return saved if isinstance(saved, dict) else {}
        except (ValueError, OSError):
            return {}

    @bridge_action
    def list_presets(self):
        return {'ok': True, 'presets': [{'id': key, 'name': value['name'], 'count': len(value['record']['inputs'])}
                                       for key, value in self._presets().items()]}

    @bridge_action
    def save_preset(self, result_id, name):
        with self._lock:
            self._ensure_idle()
            name = str(name).strip()
            if not name or len(name) > 80:
                raise ValueError('请输入 1 至 80 字的预设名称。')
            record = portable_record(self._result_record(result_id))
            with lock_file(self._preset_path.with_suffix('.lock')):
                presets = self._presets()
                if any(item['name'] == name for item in presets.values()):
                    raise ValueError('这个预设名称已被使用。')
                presets[uuid4().hex] = {'name': name, 'record': record}
                write_json(self._preset_path, presets)
            return self.list_presets()

    @bridge_action
    def delete_preset(self, preset_id):
        with self._lock, lock_file(self._preset_path.with_suffix('.lock')):
            presets = self._presets()
            if presets.pop(preset_id, None) is not None:
                write_json(self._preset_path, presets)
        return self.list_presets()

    def _preset_matches(self, record):
        targets, issues = [], []
        used = set()
        for item in record['inputs']:
            options = [key for key, ds in self._datasets.items()
                       if stable_identity(ds) == item['identity']]
            label = ' / '.join(part for part in item['identity'][:3] if part)
            reasons = ('未找到匹配样品' if not options else '有多个匹配样品' if len(options) > 1
                       or options[0] in used else '')
            if reasons:
                issues.append(f'{label} · {reasons}')
                continue
            key = options[0]
            dataset = self._datasets[key]
            columns = Columns(**item['columns'])
            try:
                if not {columns.x, columns.y} <= set(column_names(dataset)):
                    raise ValueError('原预设的数据列已变化。')
                validate_dataset_columns(dataset, columns, record['mode'])
            except (ValueError, KeyError) as exc:
                issues.append(f'{label} · {exc}')
                continue
            targets.append((key, columns))
            used.add(key)
        return targets, issues

    def _check_replay_template(self, record):
        template = record['template']
        if not template['custom']:
            return
        if not self._custom_template or not self._custom_template.is_file():
            raise ValueError(f'请先导入原自选模板 {template["name"]}。')
        with self._custom_template.open('rb') as stream:
            if file_digest(stream, 'sha256').hexdigest() != template['sha256']:
                raise ValueError('当前自选模板与记录中的版本不一致。')

    def _apply_recipe(self, record, targets):
        self._explicit_mode = False
        self._use_custom_template = record['template']['custom']
        if self._use_custom_template:
            self._graph = record['graph']
        for key, columns in targets:
            mode = record['mode']
            self._row_modes[key] = mode
            self._mappings[self._mapping_key(key, mode)] = columns
        self._auto_mode()
        self._invalidate('已按记录准备绘图，请核对样品顺序和单位。')
        return {**self._state(), 'plot_ids': [key for key, _ in targets]}

    @bridge_action
    def use_preset(self, preset_id, apply=False):
        with self._lock:
            self._ensure_idle()
            recipe = self._presets().get(preset_id)
            if recipe is None:
                raise ValueError('找不到此批处理预设。')
            record = recipe['record']
            targets, issues = self._preset_matches(record)
            try:
                self._check_replay_template(record)
            except ValueError as exc:
                issues.append(str(exc))
            if not apply:
                return {'ok': True, 'matching': [self._datasets[key].source_path.name for key, _ in targets],
                        'issues': issues}
            if issues or not targets:
                raise ValueError('\n'.join(issues) or '没有可绘制的样品。')
            return self._apply_recipe(record, targets)

    @bridge_action
    def replay_plot(self, result_id):
        with self._lock:
            self._ensure_idle()
            record = self._result_record(result_id)
            self._check_replay_template(record)
            data, targets, documents = {}, [], {}
            for source in record['inputs']:
                path = Path(source.get('read_source') or source['source'])
                if not path.is_file():
                    raise ValueError(f'{source["name"]} 已移动。请重新导入原文件后从批处理预设匹配。')
                token = (path, source.get('confirmed_start_row'))
                if token not in documents:
                    documents[token] = load_file(path, source_path=Path(source['source']), first_row=token[1])
                dataset = next((ds for ds in documents[token] if ds.sheet == source['sheet']
                                and ds.metadata.get('exchange_id', '') == source['identity'][3]), None)
                if dataset is None or dataset.metadata.get('sha256') != source['sha256']:
                    raise ValueError(f'{source["name"]} 的内容与原图不同。')
                label = source['identity'][0]
                if label != dataset.source_path.stem:
                    dataset.metadata['sample_label'] = label
                columns = Columns(**source['columns'])
                validate_dataset_columns(dataset, columns, record['mode'])
                key = next((key for key, old in self._datasets.items()
                            if old.path == dataset.path and old.sheet == dataset.sheet
                            and old.metadata.get('sha256') == source['sha256']
                            and stable_identity(old) == source['identity']), uuid4().hex)
                if key not in self._datasets:
                    data[key] = dataset
                targets.append((key, columns))
            self._datasets.update(data)
            self._uploaded_paths.update(ds.path for ds in data.values() if ds.path.is_relative_to(self._upload_folder))
            return self._apply_recipe(record, targets)

    @bridge_action
    def export_rows(self, ids=None):
        with self._lock:
            self._ensure_idle()
            keys = self._ids(ids)
            items = [(self._datasets[key], self._row_mode(key), self._mapped(key)) for key in keys]
            csv_text = write_csv(items)
            self._status = f'已导出 {len(items)} 个数据集的 CSV。'
            self._error = ''
            return {**self._state(), 'csv': csv_text}

    @bridge_action
    def open_origin(self):
        with self._lock:
            if not self._result:
                raise ValueError('请先生成 Origin 工程。')
            project = self._result['project']
        open_project(project, manual=self._manual_origin())
        with self._lock:
            self._status = '已将工程交给 Origin 打开。'
            self._error = ''
            return self._state()

    @bridge_action
    def open_results_directory(self):
        directory = self._results_directory
        directory.mkdir(parents=True, exist_ok=True)
        return self._open_output_directory(directory)

    @bridge_action
    def open_output(self):
        with self._lock:
            if not self._result:
                raise ValueError('请先绘图。')
            project = Path(self._result['project'])
            image = Path(self._result['image'])
        directory = project.parent
        if not directory.is_dir():
            raise ValueError(f'输出目录已移动或不存在。\n{directory}')
        return self._open_output_directory(directory, [('project', project), ('image', image),
                                                       ('record', directory / RECORD_NAME)])

    def _open_output_directory(self, directory, result_files=None):
        folder = None
        try:
            open_folder(directory)
        except OSError as exc:
            log.info('Explorer could not open output directory: %s', exc)
            folder = {'path': str(directory)}
            if result_files is not None:
                folder['files'] = [{'kind': kind, 'name': path.name, 'size': path.stat().st_size}
                                   for kind, path in result_files if path.is_file()]
        with self._lock:
            self._status = '已在工作台显示输出目录。' if folder else '已打开绘图结果文件夹。'
            self._error = ''
            return {**self._state(), 'output_folder': folder}
