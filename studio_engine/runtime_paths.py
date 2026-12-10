"""Writable paths and atomic configuration files for the desktop application."""
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4


@contextmanager
def lock_file(path):
    """Serialize local settings updates across desktop instances."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as stream:
        stream.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX)
        # Closing the file also releases the lock after an exceptional exit.
        yield


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as stream:
        pending = Path(stream.name)
        try:
            json.dump(data, stream, ensure_ascii=False)
            stream.close()
            os.replace(pending, path)
        finally:
            stream.close()
            pending.unlink(missing_ok=True)


def writable(directory):
    if not directory:
        return False
    probe = Path(directory) / ('autoplot_probe_' + uuid4().hex + '.tmp')
    try:
        with probe.open('xb') as stream:
            stream.write(b'write check')
        probe.unlink()
        return True
    except OSError:
        return False


def configure_temp(data_root):
    """Keep usable TEMP/TMP; otherwise use app data without changing Windows."""
    if all(writable(os.environ.get(key)) for key in ('TEMP', 'TMP')):
        return None
    fallback = Path(data_root).resolve() / 'runtime_temp'
    fallback.mkdir(parents=True, exist_ok=True)
    if not writable(fallback):
        raise RuntimeError('临时目录不可写，请将程序放到可写文件夹：' + str(fallback))
    os.environ['TEMP'] = os.environ['TMP'] = str(fallback)
    tempfile.tempdir = str(fallback)
    return str(fallback)
