"""Open the editable result with the locally registered Origin executable."""
from pathlib import Path
import logging
import os
import subprocess
import sys

from .origin_installation import discover_origin
from . import rust_core


def origin_executable(manual=''):
    installation = discover_origin(manual)
    if installation.path is None:
        raise RuntimeError(installation.status)
    return installation.path


def open_project(path=None, *, manual=''):
    exe = origin_executable(manual)
    args = [str(exe)]
    if path is not None:
        project = Path(path).resolve()
        if project.suffix.lower() not in ('.opj', '.opju') or not project.is_file():
            raise ValueError('当前结果的 Origin 工程文件不存在。')
        args.append(str(project))
    # A frozen application's DLL directory must not leak into a different program.
    if getattr(sys, 'frozen', False):
        import ctypes
        dll_directory = ctypes.windll.kernel32.SetDllDirectoryW
        dll_directory(None)
        try:
            return subprocess.Popen(args, cwd=exe.parent)
        finally:
            dll_directory(sys._MEIPASS)
    return subprocess.Popen(args, cwd=exe.parent)

def open_folder(path):
    import pythoncom

    directory = Path(path).resolve(strict=True)
    if not directory.is_dir():
        raise NotADirectoryError(str(directory))
    pythoncom.CoInitialize()
    try:
        os.startfile(directory, 'open')
        return
    except OSError:
        pass
    finally:
        pythoncom.CoUninitialize()
    if rust_core.enabled():
        try:
            if rust_core.calculate('open_folder', path=str(directory)):
                return
        except ValueError:
            logging.getLogger(__name__).debug('Windows Runtime could not open folder', exc_info=True)
    system_root = Path(os.environ['SystemRoot'])
    explorer = system_root / 'explorer.exe'
    if not explorer.is_file():
        raise OSError('找不到 Windows 资源管理器。')
    # The explicit system executable also works when the folder verb is broken.
    process = subprocess.Popen([str(explorer), str(directory)], cwd=system_root)
    try:
        status = process.wait(timeout=.5)
    except subprocess.TimeoutExpired:
        return
    if status:
        raise OSError(f'资源管理器启动失败（0x{status & 0xffffffff:08X}）。')

