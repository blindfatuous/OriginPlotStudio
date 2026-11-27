"""Application data and bundled template paths."""
from pathlib import Path
import os
import sys

from .runtime_paths import configure_temp, writable

RESOURCE_ROOT = Path(__file__).resolve().parent
def data_directory():
    override = os.getenv('ORIGIN_PLOT_STUDIO_DATA')
    program = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else RESOURCE_ROOT.parent
    legacy = program / 'OriginPlotStudioData'
    fallback = program.parent / 'OriginPlotStudioData' if (program / 'installed.json').is_file() else legacy
    candidates = [Path(override)] if override else [
        Path(os.getenv('LOCALAPPDATA') or Path.home()) / 'OriginPlotStudio',
        Path(os.getenv('APPDATA') or Path.home()) / 'OriginPlotStudio',
        fallback,
    ]
    for path in dict.fromkeys(candidates):
        try:
            path.mkdir(parents=True, exist_ok=True)
            if writable(path):
                return path.resolve()
        except OSError:
            pass
    raise RuntimeError('无法写入 Origin 绘图工作台的用户数据目录。')


ROOT = data_directory()

TEMP_FALLBACK = configure_temp(ROOT)
