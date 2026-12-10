"""Recovery of local workspace inputs without copying original measurement files."""
from pathlib import Path
import json
import time
from uuid import UUID

from .runtime_paths import write_json


def read_draft(path):
    try:
        with path.open(encoding='utf-8') as stream:
            saved = json.loads(stream.read(8 * 1024**2))
        if isinstance(saved, dict) and saved.get('schema') == 1 and isinstance(saved.get('rows'), list):
            return saved
    except (OSError, ValueError):
        pass
    return {'rows': []}


def store_draft(path, rows, mode):
    write_json(path, {'schema': 1, 'rows': rows, 'mode': mode})


def prune_uploads(folder, retained):
    cutoff = time.time() - 30 * 86400
    for directory in folder.iterdir() if folder.is_dir() else ():
        try:
            if UUID(directory.name).hex != directory.name or directory.resolve().parent != folder.resolve():
                continue
            for file in directory.iterdir():
                if file.is_file() and not file.is_symlink() and str(file) not in retained and file.stat().st_mtime < cutoff:
                    file.unlink()
            directory.rmdir()
        except (ValueError, OSError):
            continue
