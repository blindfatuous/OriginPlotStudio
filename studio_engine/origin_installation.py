"""Locate the local Origin automation server and editor without changing Windows registration."""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import winreg

from . import rust_core


_EXE = re.compile(r'origin(?:pro)?(?:\d{2,4}[a-z]?)?(?:_?64)?\.exe', re.I)
_PROGID = r'Origin.Application\CLSID'
_APP_PATHS = r'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths'
_UNINSTALL = r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'


@dataclass(frozen=True)
class Installation:
    path: Path | None
    source: str
    automation: Path | None

    @property
    def status(self):
        if self.automation:
            return '已找到 Origin 自动绘图服务。实际连接状态以启动后为准。'
        if self.path:
            return '已找到 Origin 程序。请启动一次并完成初始设置。自动绘图需要有效的 Origin COM 注册。'
        return '未找到本机 Origin。请安装并启动 Origin，或在此指定 Origin 程序位置。'


def _value(root, key, name='', view=0):
    try:
        with winreg.OpenKey(root, key, 0, winreg.KEY_READ | view) as handle:
            value, _ = winreg.QueryValueEx(handle, name)
            return value if isinstance(value, str) else ''
    except OSError:
        return ''


def _children(root, key, view=0):
    try:
        with winreg.OpenKey(root, key, 0, winreg.KEY_READ | view) as handle:
            count = winreg.QueryInfoKey(handle)[0]
            for index in range(count):
                yield winreg.EnumKey(handle, index)
    except OSError:
        return


def executable(command):
    """Extract an existing absolute Origin EXE from a path or registry command."""
    if rust_core.enabled():
        path = rust_core.calculate('origin_executable', path=command)
        return Path(path) if path else None
    expanded = os.path.expandvars(command.strip())
    match = re.match(r'^"([^"]+)"|^(.*?\.exe)(?=\s|,|$)', expanded, re.I)
    if not match:
        return None
    path = Path(match[1] or match[2])
    if path.is_absolute() and _EXE.fullmatch(path.name) and path.is_file():
        return path.resolve()
    return None


def _in_directory(value):
    folder = Path(os.path.expandvars(value.strip().strip('"')))
    if not folder.is_absolute():
        return None
    try:
        files = sorted(folder.iterdir(), key=lambda p: ('64' not in p.stem[-3:], p.name.casefold()))
    except OSError:
        return None
    return next((path for candidate in files if (path := executable(str(candidate)))), None)


def _registered(view=0):
    root = winreg.HKEY_CLASSES_ROOT
    clsid = _value(root, _PROGID, view=view)
    return executable(_value(root, rf'CLSID\{clsid}\LocalServer32', view=view)) if clsid else None


def discover_origin(manual=''):
    if rust_core.enabled():
        found = rust_core.calculate('origin_installation', manual=manual)
        return Installation(Path(found['path']) if found['path'] else None, found['source'],
                            Path(found['automation']) if found['automation'] else None)
    automation = _registered()
    if automation:
        return Installation(automation, 'Windows COM 注册', automation)
    if path := executable(manual):
        return Installation(path, '手动指定', None)
    for extension in ('.opju', '.opj'):
        user_key = rf'Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\{extension}\UserChoice'
        for progid in (_value(winreg.HKEY_CURRENT_USER, user_key, 'ProgId'),
                       _value(winreg.HKEY_CLASSES_ROOT, extension)):
            if progid and (path := executable(_value(winreg.HKEY_CLASSES_ROOT, rf'{progid}\shell\open\command'))):
                return Installation(path, f'{extension.upper()} 文件关联', None)
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        if path := _registered(view):
            return Installation(path, '其他注册表视图', None)
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for name in _children(root, _APP_PATHS, view):
                if _EXE.fullmatch(name) and (path := executable(_value(root, rf'{_APP_PATHS}\{name}', view=view))):
                    return Installation(path, 'Windows 应用路径', None)
            for name in _children(root, _UNINSTALL, view):
                key = rf'{_UNINSTALL}\{name}'
                title = _value(root, key, 'DisplayName', view)
                publisher = _value(root, key, 'Publisher', view)
                if 'originlab' in publisher.casefold() and re.match(r'^Origin(?:Pro)?\b', title, re.I):
                    path = executable(_value(root, key, 'DisplayIcon', view)) or _in_directory(
                        _value(root, key, 'InstallLocation', view))
                    if path:
                        return Installation(path, 'Origin 安装记录', None)
    for root in dict.fromkeys(filter(None, (os.environ.get(name) for name in (
            'ProgramW6432', 'ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA')))):
        vendor = Path(root) / 'OriginLab'
        try:
            folders = sorted(vendor.glob('Origin*'), reverse=True)
        except OSError:
            continue
        for folder in folders:
            if path := _in_directory(str(folder)):
                return Installation(path, 'OriginLab 安装目录', None)
    return Installation(None, '', None)
