"""Open the editable result with the locally registered Origin executable."""
from pathlib import Path
import os
import subprocess
import sys

from .origin_installation import discover_origin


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

    pythoncom.CoInitialize()
    try:
        os.startfile(path, 'open')
    finally:
        pythoncom.CoUninitialize()

