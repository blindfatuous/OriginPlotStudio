"""Keep the last successful plots available independently of the current input list."""
from base64 import b64encode
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from PIL import Image


def _valid(item):
    keys = ('id', 'project', 'image', 'time', 'mode', 'template', 'graph')
    if not isinstance(item, dict) or not all(isinstance(item.get(key), str) for key in keys):
        return False
    if not isinstance(item.get('inputs'), list) or not all(isinstance(value, str) for value in item['inputs']):
        return False
    project, image = Path(item['project']), Path(item['image'])
    return (project.suffix.lower() in ('.opj', '.opju') and image.suffix.lower() == '.png'
            and (project.is_file() or image.is_file()))


def read_recent(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data, list):
            return []
        return [item for item in data if _valid(item)][:20]
    except (ValueError, OSError):
        return []


def write_recent(path, items):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as stream:
        pending = Path(stream.name)
        try:
            json.dump(items, stream, ensure_ascii=False)
            stream.close()
            os.replace(pending, path)
        finally:
            stream.close()
            pending.unlink(missing_ok=True)


def with_preview(item):
    result = dict(item, preview='')
    try:
        with Image.open(item['image']) as picture, BytesIO() as stream:
            picture.thumbnail((1760, 1320))
            picture.save(stream, 'PNG')
            result['preview'] = 'data:image/png;base64,' + b64encode(stream.getvalue()).decode('ascii')
    except (OSError, ValueError):
        pass
    return result
