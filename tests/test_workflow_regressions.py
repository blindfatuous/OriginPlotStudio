import base64
import csv
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from studio_api import StudioAPI
from studio_engine.data_importer import load_file
from studio_engine.plot_output import PlotResult
from studio_engine.preview import extrema_indices


CV = ('Cyclic Voltammetry\nLow E (V) = 0\nHigh E (V) = 1\n'
      'Potential (V),Current (mA)\n0,1\n.5,2\n1,3\n.5,4\n0,5\n.5,6\n1,7\n.5,8\n0,9\n.5,10\n1,11\n')
CAP = 'Current density (A/g),Specific capacitance (mF/g)\n1,1250\n2,1000\n'
RATE = 'Cycle,Discharge capacity (mAh/g)\n1,125\n2,100\n'


def file(name, contents, source=None):
    return {'name': name, 'data': base64.b64encode(contents.encode()).decode(), 'source_path': source}


class StudioWorkflowTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.api = StudioAPI(self.root)
        self.addCleanup(self.api.clear_data)
        origin = patch('studio_api.OriginController')
        self.origin = origin.start()
        self.addCleanup(origin.stop)

    def test_review_matches_cv_and_invalidates_on_change(self):
        row, = self.api.import_uploads([file('cv.csv', CV)])['rows']
        ids = [row['id']]
        rev = self.api.plot_plan(ids)['revision']
        review = self.api.preview_group(ids, rev, 'cv')
        self.assertEqual(review['series']['x'], [0, .5, 1, .5, 0])
        self.assertEqual(review['ranges'][0][1] - review['ranges'][0][0], 4)
        rows = list(csv.reader(io.StringIO(self.api.export_group(ids, rev, 'cv')['csv'])))
        self.assertEqual([float(row[6]) for row in rows[1:]], review['series']['y'])
        self.assertFalse(self.api.preview_group(ids, rev, 'xrd')['ok'])
        self.api.clear_data()
        self.assertFalse(self.api.export_group(ids, rev, 'cv')['ok'])
        self.origin.assert_not_called()

    def test_review_uses_full_stacked_values_and_checks_order(self):
        scan = '2θ (deg),Intensity\n' + ''.join(f'{10+i*.001},{int(i==2033)}\n' for i in range(4000))
        items = self.api.import_uploads([file(name, scan) for name in ('wp25.csv', 'wp0.csv')])['rows']
        ids = [item['id'] for item in items]
        rev = self.api.plot_plan(ids)['revision']
        series = self.api.preview_group(ids, rev, 'xrd')['series']
        self.assertLess(len(series['x']), 4000)
        rows = list(csv.reader(io.StringIO(self.api.export_group(ids, rev, 'xrd')['csv'])))
        self.assertEqual(len(rows), 8001)
        self.assertGreater(float(rows[-1][-1]), 0)
        self.assertEqual(float(rows[-1][6]), series['traces'][0]['y'][-1])
        self.api.plot_plan(ids[::-1])
        self.assertFalse(self.api.preview_group(ids, rev, 'xrd')['ok'])
        self.assertEqual(self.api.preview_group(ids[::-1], rev, 'xrd')['series']['name'], 'wp0')

    def test_retry_only_unpublished_groups_in_original_order(self):
        items = self.api.import_uploads([file('c.csv', CAP), file('a.csv', RATE), file('b.csv', RATE)])['rows']
        ids = [item['id'] for item in items]
        order = [ids[0], ids[2], ids[1]]
        rev = self.api.plot_plan(order)['revision']
        project, image = self.root / 'test.opj', self.root / 'test.png'
        project.write_bytes(b'editable')
        Image.new('RGB', (10, 10)).save(image)
        with self.assertLogs('studio_api', level='ERROR'), patch('studio_api.render_plot', side_effect=[
                PlotResult(project, image, 'Graph1'), RuntimeError('interrupted')]):
            self.api.start_plot(order, rev)
            self.assertTrue(self.api.wait_until_idle(5))
        task = self.api.get_state()['task']
        self.assertEqual(task['remaining_ids'], order[1:])
        self.assertEqual(task['published'], 1)
        self.assertEqual(self.api.plot_plan(task['remaining_ids'])['groups'][0]['labels'], ['b', 'a'])
        self.api.remove_items([ids[1]])
        self.assertNotIn('remaining_ids', self.api.get_state()['task'])

    def test_elapsed_time_and_multiple_current_columns_stay_ambiguous(self):
        cv_headers = ['Elapsed Time (s),Potential (V),Current (mA)',
                      'Time (s),Potential (V),Current (mA),Current (µA)']
        for index, header in enumerate(cv_headers):
            row = ',0.1' if index else ''
            state = self.api.import_uploads([file(f'cv{index}.csv', f'{header}\n1,0,.1{row}\n2,1,.2{row}\n')])
            self.assertEqual(state['rows'][-1]['kind'], 'unknown')
            self.assertIn('CV', state['rows'][-1]['mode_hint'])
        self.assertEqual(self.api.set_row_mode(state['rows'][0]['id'], 'cv')['rows'][0]['mode'], 'cv')
        self.assertEqual(self.api.get_state()['rows'][1]['mode'], '')

    def test_cycle_time_cannot_be_used_as_cycle_number(self):
        for unit in ('s', 'h'):
            name = f'Cycle time ({unit})'
            state = self.api.import_uploads([file(f'rate-{unit}.csv', f'{name},Specific capacitance (F/g)\n1,1\n2,2')])
            self.assertEqual(state['rows'][-1]['kind'], 'unknown')
            row = self.api.set_mode('rate')['rows'][-1]
            reply = self.api.set_columns(row['id'], name, 'Specific capacitance (F/g)', '圈数', 'F/g')
            self.assertFalse(reply['ok'])
            self.assertIn('实际循环序号', reply['error'])
            self.api.clear_data()

    def test_extrema_preview_preserves_peak_and_cv_turn(self):
        x = np.r_[np.arange(50000), np.arange(50000, 0, -1)]
        y = np.zeros(100000)
        y[43157], y[45009] = 1, -1
        shown = extrema_indices(x, y)
        self.assertTrue({0, 43157, 45009, 50000, len(x) - 1}.issubset(shown))
        self.assertLessEqual(len(shown), 3000)
        self.assertTrue(np.all(np.diff(shown) > 0))
        source = '2θ (deg),Intensity\n' + ''.join(f'{10+i*.001},{int(i==2033)}\n' for i in range(8000))
        row, = self.api.import_uploads([file('scan.csv', source)])['rows']
        overview = self.api.preview_rows(row['id'])['series']
        detail = self.api.preview_rows(row['id'], viewport=[12., 12.05])['series']
        self.assertIn(1, overview['y'])
        self.assertEqual(overview['total'], 8000)
        self.assertGreater(len(detail['x']), len(overview['x']))
        self.assertIn(12.031, detail['x'])

    def test_csv_roundtrip_is_source_preserving_and_restores_mapping(self):
        raw = ('Method: Cyclic Voltammetry\nLow E (V) = 0\nHigh E (V) = 1\n'
               'Sample,Potential (mV),Current,来源文件,工作台数据集(v1)\n'
               + ''.join(f'001,{v},{i},lab,keep\n' for i, v in enumerate([0,500,1000,500,0])))
        state = self.api.import_uploads([file('samples.csv', raw, f'C:/lab/{name}/samples.csv') for name in ('A','B')])
        first, second = state['rows']
        self.assertEqual(first['compatible'], 1)
        updated = self.api.set_columns(first['id'], 'Potential (mV)', 'Current', 'mV', 'mA', 'Ref', True)
        self.assertTrue(updated['ok'])
        self.assertEqual(updated['rows'][1]['sample_label'], '')
        exported = self.api.export_rows([first['id'], second['id']])['csv']
        path = self.root / 'exchange.csv'
        path.write_text(exported, encoding='utf-8')
        restored = load_file(path)
        self.assertEqual([item.source_path.parent.name for item in restored], ['A', 'B'])
        self.assertEqual([item.frame['source_row'].tolist() for item in restored], [list(range(5,10))]*2)
        self.assertEqual(restored[0].frame.iloc[0]['Sample'], '001')
        self.assertEqual(restored[0].frame.iloc[0]['工作台数据集(v1)'], 'keep')
        self.assertEqual(restored[0].frame.iloc[0]['来源文件'], 'lab')
        undone = self.api.undo_columns()
        self.assertEqual([item['y_unit'] for item in undone['rows']], ['', ''])
        reread = StudioAPI(self.root / 'other').import_paths([path])
        self.assertEqual([item['y_unit'] for item in reread['rows']], ['mA', 'mA'])
        self.assertEqual(reread['rows'][0]['sample_label'], 'Ref')

    def test_legacy_export_splits_sources_and_preserves_rows(self):
        path = self.root / 'old.csv'
        path.write_text('来源文件,来源工作表,source_row,Potential (V),Current (mA)\n'
                        'one.xls,a,21,0,1\none.xls,a,23,1,2\n'
                        'one.xls,b,11,0,1\none.xls,b,12,1,2\n', encoding='utf-8-sig')
        sheets = load_file(path)
        self.assertEqual([s.sheet for s in sheets], ['a', 'b'])
        self.assertEqual([s.frame['source_row'].tolist() for s in sheets], [[21,23], [11,12]])

    def test_mixed_selection_order_and_durable_last_result(self):
        entries = [file('a.csv', CV), file('b.csv', CAP), file('c.csv', RATE), file('d.csv', CAP)]
        a, b, c, d = self.api.import_uploads(entries)['rows']
        ids = [d['id'], c['id'], b['id']]
        plan = self.api.plot_plan(ids)
        self.assertEqual([group['mode'] for group in plan['groups']], ['capacitance','rate'])
        self.assertEqual(plan['groups'][0]['labels'], ['d','b'])
        self.assertEqual(plan['unresolved'], [])
        calls = []

        def fake_render(items, mode, template, graph, **kwargs):
            kwargs['checkpoint']('保存工程')
            calls.append((mode, [ds.path.stem for ds, _ in items]))
            project, image = self.root / f'{mode}.opj', self.root / f'{mode}.png'
            project.write_bytes(b'editable')
            Image.new('RGB', (80, 60)).save(image)
            return PlotResult(project, image, 'Graph1')

        with patch('studio_api.render_plot', side_effect=fake_render):
            self.assertTrue(self.api.start_plot(ids, plan['revision'])['ok'])
            self.assertTrue(self.api.wait_until_idle(5))
        success = self.api.get_state()
        self.assertEqual(calls, [('capacitance',['d','b']), ('rate',['c'])])
        self.origin.assert_called_once_with()
        self.assertEqual(success['task']['published'], 2)
        self.assertEqual(len(success['recent']), 2)
        self.assertTrue(success['result_current'])
        other = self.api.select_result(success['recent'][1]['id'])
        self.assertTrue(other['result_current'])
        self.api.set_mode('xrd')
        self.assertFalse(self.api.get_state()['result_current'])
        self.api.set_mode('cv')
        with self.assertLogs('studio_api', level='ERROR'), patch('studio_api.render_plot', side_effect=RuntimeError('Origin test failure')):
            self.api.start_plot([a['id']])
            self.assertTrue(self.api.wait_until_idle(5))
            self.assertEqual(self.api.get_state()['task']['outcome'], 'failed')
        reopen = StudioAPI(self.root).get_state()
        self.assertTrue(reopen['result']['preview'].startswith('data:image/png'))
        self.assertEqual(len(reopen['recent']), 2)
        self.assertIn('c.csv', reopen['result']['inputs'][0])

    def test_custom_template_preserves_cv_processing_and_exposes_raw_xy(self):
        row, = self.api.import_uploads([file('cv.csv', CV)])['rows']
        selected = self.api.import_template('my.opj', base64.b64encode(b'test template').decode())
        self.addCleanup(self.api._templates.cleanup)
        self.assertEqual(selected['mode'], 'cv')
        self.assertTrue(selected['use_custom_template'])
        with patch('studio_api.inspect_template', return_value=['PageA','PageB']):
            plan = self.api.plot_plan([row['id']])
        self.assertEqual(plan['graphs'], ['PageA', 'PageB'])
        self.assertTrue(plan['unresolved'])
        self.assertTrue(self.api.choose_graph('PageB')['ok'])
        plan = self.api.plot_plan([row['id']])
        self.assertEqual(plan['graph'], 'PageB')
        self.assertEqual(plan['groups'][0]['axes'], ['Potential (V)', 'Current (A)'])
        self.assertEqual(len(self.api.preview_rows(row['id'])['series']['x']), 5)
        self.assertTrue(self.api.set_mode('custom')['ok'])
        self.assertEqual(len(self.api.preview_rows(row['id'])['series']['x']), 11)
        self.assertEqual(self.api.set_template_source(False)['mode'], 'cv')

    def test_cancel_waits_for_origin_step_and_rejects_duplicate_start(self):
        row, = self.api.import_uploads([file('rate.csv', RATE)])['rows']
        entered, resume = Event(), Event()

        def fake_render(*args, **kwargs):
            kwargs['checkpoint']('等待 Origin')
            entered.set()
            self.assertTrue(resume.wait(5))
            kwargs['checkpoint']('发布结果')
            self.fail('A cancelled render must exit before publish')

        with patch('studio_api.render_plot', side_effect=fake_render):
            job = self.api.start_plot([row['id']])['task']
            try:
                self.assertTrue(entered.wait(5))
                self.assertFalse(self.api.start_plot([row['id']])['ok'])
                still_busy = self.api.cancel_plot(job['id'])
                self.assertTrue(still_busy['busy'])
                self.assertTrue(still_busy['task']['cancel_requested'])
            finally:
                resume.set()
                self.assertTrue(self.api.wait_until_idle(5))
        self.assertEqual(self.api.get_state()['task']['outcome'], 'cancelled')
        self.assertEqual(self.api.get_state()['task']['remaining_ids'], [row['id']])
