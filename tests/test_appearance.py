from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch

from desktop import DesktopServer
from studio_api import StudioAPI


class AppearanceTests(TestCase):
    def test_theme_survives_new_desktop_server_and_port(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            page = root / 'web'
            page.mkdir()
            (page / 'index.html').write_text('<html lang="zh-CN"></html>', encoding='utf-8')
            first = StudioAPI(root / 'results')
            with patch('desktop.WEB_ROOT', page), DesktopServer(first) as first_server:
                self.assertEqual(first.theme, 'light')
                self.assertTrue(first.set_theme('dark')['ok'])
                self.assertFalse(first.set_theme('unavailable')['ok'])
                reopened = StudioAPI(root / 'results')
                with DesktopServer(reopened) as next_server:
                    self.assertNotEqual(first_server.server_port, next_server.server_port)
                    self.assertIn(b'<html lang="zh-CN" class="dark">', self.get_page(next_server))
            reopened.set_theme('light')
            self.assertEqual(StudioAPI(root / 'results').theme, 'light')

    def get_page(self, server):
        worker = Thread(target=server.handle_request, daemon=True)
        worker.start()
        conn = HTTPConnection(*server.server_address, timeout=3)
        try:
            conn.request('GET', server.prefix + 'index.html')
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            return response.read()
        finally:
            conn.close()
            worker.join(timeout=3)
