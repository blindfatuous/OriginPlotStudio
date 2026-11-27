"""The desktop package and release tools read the same version.json file."""
import json
from pathlib import Path


RELEASE_CONFIG = Path(__file__).resolve().parent.parent / 'version.json'


def read_release_config():
    return json.loads(RELEASE_CONFIG.read_text(encoding='utf-8'))
