"""Load the Rust calculation library in a migration build."""
from ctypes import CDLL, Structure, c_char_p, c_size_t, c_void_p, string_at
from functools import lru_cache
import json
import os
from pathlib import Path
import re
from threading import get_ident


class _Buffer(Structure):
    _fields_ = [('data', c_void_p), ('length', c_size_t)]


@lru_cache(maxsize=1)
def _library():
    configured = os.environ.get('ORIGIN_STUDIO_RUST_CORE')
    path = Path(configured) if configured else Path(__file__).with_name('origin_studio_core.dll')
    if not configured and not path.is_file():
        return None
    library = CDLL(str(path.resolve()))
    for function in (library.origin_studio_core_run, library.origin_studio_core_nda):
        function.argtypes = (c_char_p, c_size_t)
        function.restype = _Buffer
    library.origin_studio_core_free.argtypes = (_Buffer,)
    library.origin_studio_core_free.restype = None
    return library


def enabled():
    return _library() is not None


def _request(endpoint, payload):
    library = _library()
    if library is None:
        raise RuntimeError('未找到 Rust 绘图计算库。')
    buffer = getattr(library, endpoint)(payload, len(payload))
    try:
        result = json.loads(string_at(buffer.data, buffer.length))
    finally:
        library.origin_studio_core_free(buffer)
    if 'error' in result:
        raise ValueError(result['error'])
    return result['value']


def calculate(operation, **payload):
    message = json.dumps({'operation': operation, **payload}, ensure_ascii=False, allow_nan=False)
    return _request('origin_studio_core_run', message.encode('utf-8'))


def read_nda(raw):
    return _request('origin_studio_core_nda', raw)


def _origin(action, **arguments):
    return _origin_value(calculate('origin', command={'action': action, **arguments}))


def _origin_value(item):
    if isinstance(item, dict) and 'object' in item:
        return OriginDispatch(item['object'])
    if isinstance(item, list):
        return [_origin_value(value) for value in item]
    return item


class OriginDispatch:
    """Proxy for a COM interface owned by the Rust calculation worker thread."""

    _METHODS = frozenset(('Execute', 'Load', 'Save', 'Exit', 'NewProject', 'PutWorksheet',
                          'GetWorksheet', 'FindWorksheet', 'LTStr', 'LTVar'))

    def __init__(self, object_id):
        object.__setattr__(self, '_id', object_id)
        object.__setattr__(self, '_thread', get_ident())

    @classmethod
    def start(cls):
        return _origin('start')

    def close(self):
        _origin('close')

    def _invoke(self, name, access, *args):
        return _origin('invoke', object=self._id, name=name, access=access, args=args)

    def set_indexed(self, name, index, value):
        self._invoke(name, 'put', index, value)

    def __getattr__(self, name):
        if name.startswith('_'):
            raise AttributeError(name)
        if name in self._METHODS:
            return lambda *args: self._invoke(name, 'call', *args)
        return self._invoke(name, 'get')

    def __setattr__(self, name, value):
        self._invoke(name, 'put', value)

    def __iter__(self):
        return iter(_origin('enumerate', object=self._id))

    def __del__(self):
        if self._id and self._thread == get_ident():
            try:
                _origin('release', object=self._id)
            except (ValueError, RuntimeError):
                pass


def scan_parameters(dataset):
    from .data_importer import grouping_values

    header = dataset.metadata.get('header_text', '')
    anchor = re.search(r'Init E \(V\)\s*=\s*([\deE+.\-]+)', header, re.I)
    polarity = re.search(r'Init P/N\s*=\s*([PN])', header, re.I)
    step = re.search(r'Sample Interval \(V\)\s*=\s*([\deE+.\-]+)', header, re.I)
    cycles = None
    if dataset.mapping.get('cycle'):
        column = grouping_values(dataset, 'cycle')
        cycles = column.astype(object).where(column.notna(), None).tolist()
    return {
        'low': dataset.metadata.get('low_voltage_V'),
        'high': dataset.metadata.get('high_voltage_V'),
        'anchor': float(anchor[1]) if anchor else None,
        'positive': polarity[1].upper() == 'P' if polarity else None,
        'interval': float(step[1]) if step else None,
        'cycles': cycles,
    }
