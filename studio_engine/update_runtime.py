"""Windows desktop integration around the update service."""
import ctypes
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
from threading import Thread
import time

from .bootstrap import ROOT
from .update_manager import UpdateManager
from .version import read_release_config


HELPER = Path(__file__).resolve().parent.parent / 'packaging' / 'bin' / 'UpdateHandoff.exe'
RECEIPT = ROOT.resolve() / 'updates' / 'install-result.json'
log = logging.getLogger(__name__)


def installed_program(version):
    if sys.platform != 'win32' or not getattr(sys, 'frozen', False) or not HELPER.is_file():
        return None
    program = Path(sys.executable).resolve()
    try:
        installed = json.loads(program.with_name('installed.json').read_text(encoding='utf-8-sig'))
        return program if installed.get('version') == version else None
    except (OSError, ValueError, AttributeError):
        return None


def start_install(program, installer, version, digest):
    helper = RECEIPT.with_name('UpdateHandoff.exe')
    RECEIPT.parent.mkdir(parents=True, exist_ok=True)
    if not helper.is_file() or helper.read_bytes() != HELPER.read_bytes():
        shutil.copyfile(HELPER, helper)
    args = [str(helper), str(os.getppid()), str(program), str(installer),
            digest, version, str(RECEIPT)]
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1')
    kernel32 = ctypes.windll.kernel32
    kernel32.SetDllDirectoryW(None)
    try:
        subprocess.Popen(args, cwd=program.parent, env=env,
                         creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                         close_fds=True)
    finally:
        kernel32.SetDllDirectoryW(sys._MEIPASS)


def report_install_receipt(updates, current_version):
    try:
        receipt = json.loads(RECEIPT.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        log.warning('Invalid update receipt', exc_info=True)
        return False
    if not isinstance(receipt, dict):
        return False
    try:
        RECEIPT.unlink()
    except OSError:
        log.warning('Cannot remove consumed update receipt', exc_info=True)
    if receipt.get('ok') is True and receipt.get('version') == current_version:
        updates.report_install('installed', f'已更新至 {current_version}。')
    else:
        message = '安装未完成，工作台已尝试恢复。'
        if receipt.get('rolled_back') is True:
            message = '安装未完成，已恢复上一版本。'
        if receipt.get('error'):
            log.warning('Update installation failed: %s', receipt['error'])
        updates.report_install('install_error', message)
    return True


def desktop_updates(api, close_for_update, awaiting_receipt=False):
    config = read_release_config()
    version = config['version']
    program = installed_program(version)

    def install(path, new_version, digest):
        api.handoff_update(lambda: start_install(program, path, new_version, digest))
        close_for_update.set()

    updates = UpdateManager(data_root=ROOT, current_version=version, repository=config['repository'],
                            public_key=config['public_key'], install_callback=install if program else None)
    if awaiting_receipt:
        def receive():
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                if report_install_receipt(updates, version):
                    return
                time.sleep(.3)
        Thread(target=receive, daemon=True).start()
    elif not report_install_receipt(updates, version):
        updates.check(automatic=True)
    return updates


def parse_update_launch(args):
    if len(args) == 2 and args[0] == '--update-ready':
        ready = Path(args[1])
        if (ready.is_absolute() and ready.parent.resolve() == RECEIPT.parent
                and ready.name.startswith('update-ready-')):
            return (), ready
        raise ValueError('更新启动确认路径无效。')
    return args, None
