"""Serve the local React interface for the native WebView2 window."""
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ctypes
import hmac
import json
import logging
from mimetypes import guess_type
from pathlib import Path
from secrets import token_urlsafe
import subprocess
import sys
from threading import Event, Thread
from urllib.parse import unquote, urlsplit

from studio_api import StudioAPI
from studio_engine.bootstrap import ROOT


WINDOW_TITLE = 'Origin 绘图工作台'
WEB_ROOT = Path(__file__).resolve().parent / 'ui' / 'dist'
WINDOW_HOST = Path(__file__).resolve().parent / 'native' / 'bin' / 'WindowHost.exe'
API_METHODS = frozenset({
    'get_state', 'import_uploads', 'retry_import', 'dismiss_import', 'remove_items', 'clear_data',
    'import_template', 'choose_graph', 'set_mode', 'preview_rows', 'set_columns',
    'start_plot', 'plot_plan', 'preview_group', 'export_group', 'poll', 'cancel_plot', 'export_rows', 'open_origin', 'open_output',
    'set_row_mode', 'set_template_source', 'undo_columns', 'select_result', 'set_theme',
    'open_results_directory', 'origin_status', 'set_origin_path', 'launch_origin',
    'import_native_files', 'resolve_import_revision', 'restore_draft', 'discard_draft', 'undo_removal',
    'export_plot_record', 'replay_plot', 'list_presets', 'save_preset', 'delete_preset', 'use_preset',
})
UPDATE_METHODS = {
    'update_state': 'get_state', 'update_check': 'check', 'update_download': 'download',
    'update_cancel': 'cancel', 'update_install': 'install', 'update_package': 'verified_package',
    'update_set_auto_check': 'set_auto_check', 'update_set_channel': 'set_channel',
}
MAX_REQUEST = 144 * 1024 * 1024


class DesktopServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, api, updates=None, ready_file=None):
        self.api = api
        self.updates = updates
        self.ready_file = ready_file
        self.session = token_urlsafe(24)
        super().__init__(('127.0.0.1', 0), DesktopHandler)
        self.host = f'127.0.0.1:{self.server_port}'
        self.address = f'http://{self.host}'
        self.prefix = f'/{self.session}/'


class DesktopHandler(BaseHTTPRequestHandler):
    def _reply(self, kind, body):
        self.send_response(HTTPStatus.OK)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy',
                         "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
                         "form-action 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def _request_path(self):
        path = urlsplit(self.path).path
        if self.headers.get('Host') != self.server.host or not path.startswith(self.server.prefix):
            return None
        return unquote(path[len(self.server.prefix):])

    def do_GET(self):
        relative = self._request_path()
        if relative is None:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        path = (WEB_ROOT / relative).resolve()
        if not path.is_relative_to(WEB_ROOT) or not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        content_type = guess_type(path.name)[0] or 'application/octet-stream'
        body = path.read_bytes()
        if relative == 'index.html' and self.server.api.theme == 'dark':
            body = body.replace(b'<html lang="zh-CN">', b'<html lang="zh-CN" class="dark">', 1)
        self._reply(content_type, body)

    def do_POST(self):
        route = self._request_path()
        if not route or not route.startswith('api/') or self.headers.get('Origin') != self.server.address:
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        if not hmac.compare_digest(self.headers.get('X-Studio-Session', ''), self.server.session):
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        method = route.removeprefix('api/')
        if method in API_METHODS:
            action = getattr(self.server.api, method)
        elif self.server.updates is not None and method in UPDATE_METHODS:
            action = getattr(self.server.updates, UPDATE_METHODS[method])
        else:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if length < 2 or length > MAX_REQUEST:
                self.send_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
                return
            args = json.loads(self.rfile.read(length))
            if not isinstance(args, list):
                raise ValueError('无效的请求参数。')
            result = action(*args)
        except (ValueError, TypeError, RuntimeError, OSError) as exc:
            result = {'ok': False, 'error': str(exc)}
        self._reply('application/json; charset=utf-8', json.dumps(result, ensure_ascii=False).encode('utf-8'))
        ready = self.server.ready_file
        if method == 'get_state' and result.get('ok') and ready:
            try:
                ready.touch(exist_ok=False)
                self.server.ready_file = None
            except FileExistsError:
                self.server.ready_file = None
            except OSError:
                logging.exception('Could not acknowledge successful update startup')

    def log_message(self, *_):
        pass


def close_workbench_window(process):
    from ctypes import wintypes

    user32 = ctypes.WinDLL('user32', use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]

    @callback_type
    def visit(handle, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        if pid.value == process.pid and user32.IsWindowVisible(handle):
            user32.PostMessageW(handle, 0x0010, 0, 0)  # WM_CLOSE
        return True

    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.EnumWindows(visit, 0)


def launch(paths=()):
    if not (WEB_ROOT / 'index.html').is_file():
        raise RuntimeError('找不到前端文件。请先在 ui 目录构建界面。')
    if not WINDOW_HOST.is_file():
        raise RuntimeError('找不到 Windows 窗口组件。请重新获取完整 EXE，或运行 native/build.ps1。')
    api = StudioAPI()
    from studio_engine.update_runtime import desktop_updates, parse_update_launch

    paths, ready_file = parse_update_launch(paths)
    close_for_update = Event()
    updates = desktop_updates(api, close_for_update, awaiting_receipt=bool(ready_file))
    if paths:
        reply = api.import_paths(list(paths))
        if not reply['ok']:
            ctypes.windll.user32.MessageBoxW(None, reply['error'], '导入未完成', 0x30)
    with DesktopServer(api, updates, ready_file) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            address = f'{server.address}{server.prefix}index.html'
            frozen = getattr(sys, 'frozen', False)
            if frozen:
                ctypes.windll.kernel32.SetDllDirectoryW(None)
            try:
                window = subprocess.Popen([str(WINDOW_HOST), address, str(ROOT.resolve() / 'webview2')],
                                          cwd=WINDOW_HOST.parent)
            finally:
                if frozen:
                    ctypes.windll.kernel32.SetDllDirectoryW(sys._MEIPASS)
            while True:
                try:
                    result = window.wait(timeout=.25)
                    break
                except subprocess.TimeoutExpired:
                    if close_for_update.is_set():
                        close_workbench_window(window)
            if result:
                logging.warning('Workbench window closed with exit code %s', result)
            api.request_shutdown()
            if not api.wait_until_idle(timeout=8):
                logging.warning('Workbench closed while Origin was returning from a plotting call.')
        finally:
            server.shutdown()


if __name__ == '__main__':
    logging.basicConfig(filename=ROOT / 'desktop.log', encoding='utf-8', level=logging.WARNING)
    try:
        launch(sys.argv[1:])
    except Exception as exc:
        logging.exception('Desktop startup failed')
        ctypes.windll.user32.MessageBoxW(None, str(exc), f'{WINDOW_TITLE}启动失败', 0x10)
        raise SystemExit(1) from None
