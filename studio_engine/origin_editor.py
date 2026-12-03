"""Open the editable result with the locally registered Origin executable."""
from pathlib import Path
import os
import re
import subprocess
import sys

from .origin_controller import detect_environment


def origin_executable():
    server = detect_environment().get('origin_server') or ''
    match = re.match(r'^"([^"]+)"|^(.*?\.exe)(?:\s|$)', os.path.expandvars(server.strip()), re.I)
    if not match:
        raise RuntimeError('未找到本机 Origin，请先启动一次已安装的 Origin。')
    path = Path(match.group(1) or match.group(2))
    if not path.is_file():
        raise RuntimeError(f'找不到已注册的 Origin 程序：{path}')
    return path


def open_project(path=None):
    exe = origin_executable()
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

