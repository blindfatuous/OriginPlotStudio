from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio_api import StudioAPI
from studio_engine.data_importer import load_file
from studio_engine.origin_installation import discover_origin, executable
from studio_engine.plot_inputs import prepare_curves, suggest
from studio_engine.plot_record import RECORD_NAME, make_record
from studio_engine.runtime_paths import write_json


class WorkspaceRecoveryTest(TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.output = self.root / 'workspace'
        self.source = self.root / 'sample.csv'
        self.source.write_text('2theta (deg),Intensity\n10,3\n11,5\n', encoding='utf-8')

    def test_changed_file_can_keep_both_versions_and_undo_clear(self):
        api = StudioAPI(self.output)
        self.assertEqual(api.import_native_files([str(self.source)])['rows'][0]['points'], 2)
        self.source.write_text('2theta (deg),Intensity\n10,3\n11,5\n12,4\n', encoding='utf-8')
        queued = api.import_native_files([str(self.source)])
        self.assertEqual(len(queued['rows']), 1)
        self.assertEqual(len(queued['import_revisions']), 1)
        kept = api.resolve_import_revision(queued['import_revisions'][0]['id'], 'keep')
        self.assertEqual([row['points'] for row in kept['rows']], [2, 3])
        self.assertTrue(api.clear_data()['can_undo_removal'])
        self.assertEqual(len(api.undo_removal()['rows']), 2)

    def test_draft_restores_unmodified_file_and_flags_change(self):
        api = StudioAPI(self.output)
        api.import_paths([str(self.source)])
        saved = StudioAPI(self.output)
        self.assertEqual(saved.get_state()['draft_count'], 1)
        self.assertEqual(len(saved.restore_draft()['rows']), 1)
        self.source.write_text('2theta (deg),Intensity\n10,1\n11,1\n', encoding='utf-8')
        changed = StudioAPI(self.output).restore_draft()
        self.assertEqual(changed['rows'], [])
        self.assertIn('已变化', changed['error'])

    def test_portable_record_and_batch_matching(self):
        dataset, = load_file(self.source)
        entries = [(dataset, suggest(dataset, 'xrd'))]
        curves = prepare_curves(entries, 'xrd')
        template = self.root / 'template.opj'
        template.write_bytes(b'test-template')
        project = self.output / 'graph.opj'
        preview = self.output / 'graph.png'
        record = make_record('xrd', 'Graph1', entries, curves, template, False, project, preview, 9.4)
        write_json(self.output / RECORD_NAME, record)
        project.touch()
        write_json(self.output / 'recent-plots.json', [
            {'id': 'plot', 'project': str(project), 'image': str(preview), 'time': '', 'mode': 'XRD',
             'template': 'template', 'graph': 'Graph1', 'inputs': [str(self.source)], 'has_record': True}
        ])
        api = StudioAPI(self.output)
        portable = api.export_plot_record('plot')['record']['inputs'][0]
        self.assertNotIn('source', portable)
        self.assertNotIn('read_source', portable)
        preset = api.save_preset('plot', '日常 XRD')['presets'][0]
        self.assertIn('未找到', api.use_preset(preset['id'])['issues'][0])
        api.import_paths([str(self.source)])
        self.assertEqual(api.use_preset(preset['id'])['matching'], ['sample.csv'])
        self.assertEqual(len(api.use_preset(preset['id'], True)['plot_ids']), 1)
        self.assertEqual(len(api.replay_plot('plot')['plot_ids']), 1)

    def test_origin_prefers_registered_location_and_uses_manual_fallback(self):
        app = self.root / '自定义目录' / 'Origin64.exe'
        app.parent.mkdir()
        app.touch()
        self.assertTrue(executable(f'"{app}" /Embedding').samefile(app))
        self.assertTrue(executable(f'{app},0').samefile(app))
        with patch('studio_engine.origin_installation.rust_core.enabled', return_value=False), \
             patch('studio_engine.origin_installation._registered', return_value=app):
            found = discover_origin()
            self.assertTrue(found.automation.samefile(app))
        with patch('studio_engine.origin_installation.rust_core.enabled', return_value=False), \
             patch('studio_engine.origin_installation._registered', return_value=None):
            self.assertTrue(discover_origin(str(app)).path.samefile(app))
            self.assertIsNone(discover_origin(str(app)).automation)
