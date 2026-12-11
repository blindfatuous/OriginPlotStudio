from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from studio_api import StudioAPI


class OutputDirectoryTests(unittest.TestCase):
    def test_settings_opens_default_directory_without_a_plot(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder).resolve() / '绘图结果'
            api = StudioAPI(directory)
            self.assertIsNone(api.get_state()['result'])
            self.assertEqual(api.get_state()['results_directory'], str(directory))
            self.assertFalse(directory.exists())
            with patch('studio_api.open_folder') as open_folder:
                self.assertIsNone(api.open_results_directory()['output_folder'])
                open_folder.assert_called_once_with(directory)
            self.assertTrue(directory.is_dir())
            with patch('studio_api.open_folder', side_effect=PermissionError('拒绝访问')):
                self.assertEqual(api.open_results_directory()['output_folder'], {'path': str(directory)})

    def test_shell_denial_still_returns_saved_files(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder) / '绘图结果'
            directory.mkdir()
            project = directory / '样品.opj'
            image = directory / '样品.png'
            project.write_bytes(b'project')
            image.write_bytes(b'png')
            api = StudioAPI()
            api._result = {'project': str(project), 'image': str(image)}
            failed = Mock()
            failed.wait.return_value = 0xC0000142
            with patch('studio_api.os.startfile', side_effect=PermissionError('拒绝访问')) as start, \
                 patch('studio_engine.origin_editor.rust_core.enabled', return_value=False), \
                 patch('studio_engine.origin_editor.subprocess.Popen', return_value=failed):
                reply = api.open_output()
            start.assert_called_once_with(directory.resolve(), 'open')
            self.assertTrue(reply['ok'])
            self.assertEqual(reply['output_folder'], {
                'path': str(directory),
                'files': [
                    {'name': project.name, 'kind': 'project', 'size': 7},
                    {'name': image.name, 'kind': 'image', 'size': 3},
                ],
            })
            with patch('studio_api.os.startfile'):
                self.assertIsNone(api.open_output()['output_folder'])

    def test_direct_explorer_is_tried_when_folder_verb_is_denied(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder).resolve()
            api = StudioAPI(directory)
            opened = Mock()
            opened.wait.return_value = 0
            with patch('studio_api.os.startfile', side_effect=PermissionError), \
                 patch('studio_engine.origin_editor.rust_core.enabled', return_value=False), \
                 patch('studio_engine.origin_editor.subprocess.Popen', return_value=opened) as launch:
                self.assertIsNone(api.open_results_directory()['output_folder'])
            command, = launch.call_args.args
            self.assertEqual(Path(command[0]).name.casefold(), 'explorer.exe')
            self.assertEqual(Path(command[1]), directory)

    def test_windows_runtime_opens_folder_when_shell_verb_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder).resolve()
            api = StudioAPI(directory)
            with patch('studio_api.os.startfile', side_effect=PermissionError), \
                 patch('studio_engine.origin_editor.rust_core.enabled', return_value=True), \
                 patch('studio_engine.origin_editor.rust_core.calculate', return_value=True) as winrt, \
                 patch('studio_engine.origin_editor.subprocess.Popen') as launch:
                self.assertIsNone(api.open_results_directory()['output_folder'])
            winrt.assert_called_once_with('open_folder', path=str(directory))
            launch.assert_not_called()
