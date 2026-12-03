"""Public import, mapping and preview regressions for scientific correctness."""
import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from openpyxl import Workbook

from studio_api import StudioAPI
from studio_engine import data_importer
from studio_engine.curve_styles import REFERENCE_RGB, origin_color, reference_colors
from studio_engine.plot_inputs import prepare_curves, suggest


def upload(name, content, source=None):
    item = {'name': name, 'data': base64.b64encode(content.encode()).decode()}
    if source:
        item['source_path'] = str(source)
    return item


class MeasurementImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        profile = patch.object(data_importer, 'PROFILES', self.root / 'profiles.json')
        profile.start()
        self.addCleanup(profile.stop)
        self.api = StudioAPI(self.root / 'results')
        self.addCleanup(self.api.clear_data)

    def preview(self, state, index=0):
        entry = state['rows'][index]
        return self.api.preview_rows(entry['id'])

    def test_capacitance_prefixes_and_density(self):
        for prefix, base in [('mF/g', 1e-3), ('µF g⁻¹', 1e-6), ('F/g', 1)]:
            with self.subTest(unit=prefix):
                self.api.clear_data()
                text = f'Current density (mA/g),Specific capacitance ({prefix})\n500,1200\n1000,800\n2000,650'
                state = self.api.import_uploads([upload('results.csv', text)])
                self.assertEqual(state['mode'], 'capacitance')
                result = self.preview(state)
                np.testing.assert_allclose(result['series']['x'], [.5, 1, 2])
                np.testing.assert_allclose(result['series']['y'], np.array([1200, 800, 650]) * base)
                self.assertEqual(result['rows'][0][-1], 1200)
                self.assertIn('F/g', result['series']['y_title'])

    def test_capacity_and_unrecognized_prefixes(self):
        for unit in ('mAh/g', 'nF/g', 'F/cm²', 'mF/g or F/g'):
            with self.subTest(unit=unit):
                self.api.clear_data()
                state = self.api.import_uploads([upload('cap.csv', f'Current density (A/g),Specific capacitance ({unit})\n1,1200\n2,800')])
                row, = state['rows']
                self.assertFalse(row['ready'])
                self.assertFalse(self.api.start_plot()['ok'])
                if unit == 'mAh/g':
                    reply = self.api.set_columns(row['id'], row['x'], row['y'], 'A/g', 'F/g')
                    self.assertFalse(reply['ok'])
                    self.assertIn('mAh/g', reply['error'])

    def test_unknown_units_can_be_confirmed_without_changing_source(self):
        state = self.api.import_uploads([upload('cap.csv', 'Current density,Specific capacitance\n1,1200\n2,800')])
        row, = state['rows']
        updated = self.api.set_columns(row['id'], row['x'], row['y'], 'A/g', 'mF/g')
        np.testing.assert_allclose(self.preview(updated)['series']['y'], [1.2, .8])
        self.assertEqual(self.preview(updated)['rows'][0][-1], 1200)

    def test_impedance_prefixes_and_imaginary_sign(self):
        for unit, factor in [('µΩ', 1e-6), ('μΩ', 1e-6), ('uOhm', 1e-6), ('mΩ', 1e-3),
                             ('Ω', 1), ('kOhm', 1e3), ('MΩ', 1e6)]:
            with self.subTest(unit=unit):
                self.api.clear_data()
                state = self.api.import_uploads([upload('25.csv', f"Re(Z) ({unit}),-Im(Z) ({unit})\n2,3\n4,5")])
                self.assertTrue(state['rows'][0]['ready'])
                series = self.preview(state)['series']
                np.testing.assert_allclose(series['x'], np.array([2, 4]) * factor)
                np.testing.assert_allclose(series['y'], np.array([3, 5]) * factor)
        self.api.clear_data()
        state = self.api.import_uploads([upload('25.csv', 'Re(Z)/µΩ,Im(Z)/µΩ\n2,-3\n4,5')])
        np.testing.assert_allclose(self.preview(state)['series']['y'], [3e-6, -5e-6])

    def test_spaced_impedance_unit_never_drops_its_prefix(self):
        for expression, expected in [('Re(Z) µ Ω', 'µOhm'), ('Re(Z)/μ Ω', 'µOhm'),
                                     ('Re(Z) n Ω', ''), ('Re(Z) nano Ω', '')]:
            with self.subTest(expression=expression):
                self.api.clear_data()
                state = self.api.import_uploads([upload('25.csv', expression + ',-Im(Z)/Ohm\n2,3\n4,5')])
                self.assertEqual(state['rows'][0]['x_unit'], expected)

    def test_text_sample_ids_and_final_cycles_stay_separate(self):
        ids = ['001', '1', '90071992547409931', '90071992547409932']
        lines = ['Sample,Potential (V),Current (mA)']
        for n, sample in enumerate(ids, 1):
            lines.extend(f'{sample},{v},{n*10+j}' for j, v in enumerate([0,.5,1,.5,0,.5,1,.5,0,.5]))
        state = self.api.import_uploads([upload('test.csv', '\n'.join(lines))])
        result = self.preview(state)
        self.assertEqual(result['series_count'], 4)
        for i, trace in enumerate([result['series'], *result['series']['traces']]):
            self.assertTrue(trace['name'].endswith(' / ' + ids[i]))
            np.testing.assert_allclose(trace['y'], (np.arange(4, 9) + (i+1)*10) / 1000)
        self.assertEqual(result['rows'][0][1], '001')

    def test_excel_text_sample_ids_keep_leading_zeroes(self):
        book = Workbook()
        sheet = book.active
        sheet.append(['Sample', 'Potential (V)', 'Current (mA)'])
        for sample in ('001', '1', 'NA'):
            for v in [0, .5, 1, .5, 0]:
                sheet.append([sample, v, 1])
        path = self.root / 'samples.xlsx'
        book.save(path)
        state = self.api.import_paths([str(path)])
        result = self.preview(state)
        self.assertEqual(result['series_count'], 3)
        self.assertEqual(result['rows'][0][1], '001')

    def test_scan_and_cycle_numeric_spellings_do_not_split_text_samples(self):
        data = ['Sample,Scan rate,Cycle,Potential/V,Current/mA']
        for sample in ('001', '1'):
            data.extend(f'{sample},{rate},{cycle},{voltage},2' for rate, cycle, voltage in
                        zip(['5', '5.0', '5E0', '5', '5'], ['1', '1.0', '1E0', '1', '1'], [0,.5,1,.5,0]))
        state = self.api.import_uploads([upload('cv.csv','\n'.join(data))])
        result = self.preview(state)
        self.assertEqual(result['series_count'], 2)
        self.assertEqual(result['series']['x'], [0,.5,1,.5,0])
        self.assertIn('001',result['series']['name'])
        self.assertEqual(result['rows'][1][2], '5.0')

    def test_partial_sample_id_reports_the_original_row(self):
        text = 'Sample,Potential/V,Current/mA\n001,0,2\n,.5,3\n001,1,4\n001,.5,3\n001,0,2'
        state = self.api.import_uploads([upload('cv.csv', text)])
        result = self.preview(state)
        self.assertIsNone(result['series'])
        self.assertIn('原始第 3 行缺少样品名', result['series_error'])

    def test_malformed_rows_report_their_original_position(self):
        for rows, number in [(['10,BAD', '11,8', '12,9'], 2), (['10,4', '11,BAD', '12,8', '13,9'], 3),
                             (['BAD,BAD', '11,8', '12,9'], 2), (['10,4', '11,8', '12,BAD'], 4)]:
            with self.subTest(rows=rows):
                self.api.clear_data()
                state = self.api.import_uploads([upload('scan.csv', '\n'.join(['2theta (deg),Intensity', *rows]))])
                self.assertEqual(state['rows'], [])
                issue, = state['import_issues']
                self.assertIn(f'原始第 {number} 行', issue['error'])
                self.assertFalse(self.api.start_plot()['ok'])
                self.assertFalse(self.api.retry_import(issue['id'], 0)['ok'])
                self.assertFalse(self.api.dismiss_import(issue['id'])['import_issues'])

    def test_confirmed_start_retains_header_and_original_row_numbers(self):
        text = '2theta (deg),Intensity\n10,BAD\n11,8\n12,9'
        state = self.api.import_uploads([upload('scan.csv', text)])
        key = state['import_issues'][0]['id']
        self.assertEqual(self.api.retry_import(key, 2)['import_issues'][0]['id'], key)
        done = self.api.retry_import(key, 3)
        self.assertFalse(done['import_issues'])
        row, = done['rows']
        self.assertEqual((row['confirmed_start_row'], row['mode_hint'], row['x']), (3, '', '2theta (deg)'))
        self.assertEqual(self.preview(done)['rows'], [[3, 11, 8], [4, 12, 9]])

    def test_instrument_preamble_and_headerless_data(self):
        text = '[Measurement conditions]\nScan range,10,20\nVoltage,45\n[Scan points]\nAngle,TimePerStep,Intensity,ESD\n10,1,8,0\n11,1,9,0'
        state = self.api.import_uploads([upload('scan.csv', text)])
        self.assertEqual((state['mode'], state['rows'][0]['x_unit']), ('xrd', 'deg'))
        self.assertEqual(self.preview(state)['rows'][0][0], 6)
        self.api.clear_data()
        raw = '\n'.join(f'{i/10+10} {i+1}' for i in range(120))
        state = self.api.import_uploads([upload('scan.xy', raw, Path('xrd') / 'scan.xy')])
        self.assertEqual((state['mode'], state['rows'][0]['points']), ('xrd', 120))

    def test_scientific_notation_with_fortran_exponents_in_headerless_xy(self):
        raw = '\n'.join(f'{10+i/10:.1f}D0 {i+1}d+0' for i in range(120))
        state = self.api.import_uploads([upload('scan.xy',raw,Path('xrd')/'scan.xy')])
        self.assertEqual(state['mode'],'xrd')
        series = self.preview(state)['series']
        np.testing.assert_allclose(series['x'],10+np.arange(120)/10)
        np.testing.assert_allclose(series['y'],np.arange(1,121)/120)

    def test_whitespace_units_and_ambiguous_generic_headers(self):
        state = self.api.import_uploads([upload('v.txt', 'Potential (V)   Current (mA)\n0 1\n1 2\n0 1')])
        self.assertEqual(state['mode'], 'cv')
        self.assertEqual(state['rows'][0]['columns'], ['Potential (V)', 'Current (mA)'])
        self.api.clear_data()
        for leading in ('Reading,Signal', '10,1'):
            state = self.api.import_uploads([upload('export.csv', leading + '\nBAD,BAD\n11,8\n12,9')])
            self.assertEqual(state['rows'], [])
            self.assertIn('第 2 行', state['import_issues'][0]['error'])
            self.api.clear_data()

    def test_corrected_upload_replaces_pending_issue_for_exact_source(self):
        path = self.root / 'sample' / 'scan.csv'
        bad = '2theta (deg),Intensity\n10,BAD\n11,8\n12,9'
        state = self.api.import_uploads([upload(path.name,bad,path)])
        self.assertEqual(len(state['import_issues']), 1)
        state = self.api.import_uploads([upload(path.name,bad.replace('BAD','7'),path)])
        self.assertFalse(state['import_issues'])
        self.assertEqual(self.preview(state)['rows'][0], [2,10,7])

    def test_method_needed_for_three_column_data_but_instrument_marker_resolves(self):
        data = 'Time (s),Potential (V),Current (mA)\n' + '\n'.join(
            f'{i},{v},{i+1}' for i, v in enumerate([0,.5,1,.5,0,.5,1,.5,0]))
        unknown = self.api.import_uploads([upload('CV.csv', data)])
        self.assertEqual(unknown['mode'], '')
        self.assertIn('CV', unknown['rows'][0]['mode_hint'])
        self.assertFalse(self.api.start_plot()['ok'])
        cv = self.api.set_mode('cv')
        self.assertEqual(self.preview(cv)['series']['x'], [0,.5,1,.5,0])
        self.assertEqual(self.api.set_mode('auto')['mode'], '')
        for hint, mode in [('Method: Cyclic Voltammetry', 'cv'), ('Chronopotentiometry', 'gcd')]:
            self.api.clear_data()
            state = self.api.import_uploads([upload('other.txt', hint + '\n' + data)])
            self.assertEqual(state['mode'], mode)

    def test_clear_releases_batch_mode_lock(self):
        self.api.set_mode('gcd_discharge')
        self.assertTrue(self.api.clear_data()['auto_mode'])
        state = self.api.import_uploads([upload('75.csv', 'Re(Z)/Ohm,-Im(Z)/Ohm\n1,2\n2,4')])
        self.assertEqual(state['mode'], 'eis')

    def test_same_eis_names_and_bytes_are_independent_in_both_import_paths(self):
        text = 'Re(Z)/Ohm,-Im(Z)/Ohm\n1,2\n2,4'
        groups = [('100',4), ('0-对照组',0), ('75',3), ('25',1), ('50',2)]
        paths = []
        for name, _ in groups:
            path = self.root / name / 'EIS.txt'
            path.parent.mkdir()
            path.write_text(text, encoding='utf-8')
            paths.append(path)
        for window in (True, False):
            self.api.clear_data()
            state = (self.api.import_uploads([upload(p.name,text,p) for p in paths]) if window else
                     self.api.import_paths(list(map(str, paths))))
            self.assertEqual(len(state['rows']), 5)
            for row, (label, index) in zip(state['rows'], groups):
                trace = self.api.preview_rows(row['id'])['series']
                self.assertEqual(trace['name'], label)
                self.assertEqual(trace['color'], '#%02x%02x%02x' % REFERENCE_RGB[index])
            ds = list(self.api._datasets.values())
            subset = prepare_curves([(d,suggest(d,'eis')) for d in (ds[3], ds[0])], 'eis')
            self.assertEqual([c['label'] for c in subset], ['25','100'])
            self.assertEqual(reference_colors(subset), [origin_color(REFERENCE_RGB[i]) for i in [1,4]])
            again = self.api.import_paths([str(paths[0])])
            self.assertEqual(len(again['rows']), 5)
        self.assertTrue(all(path.read_text(encoding='utf-8') == text for path in paths))

    def test_anonymous_same_name_files_require_labels_and_can_be_recovered(self):
        item = upload('EIS.txt','Re(Z)/Ohm,-Im(Z)/Ohm\n1,2\n2,4')
        state = self.api.import_uploads([item, item])
        self.assertEqual(len(state['rows']), 2)
        self.assertTrue(all(row['needs_sample'] for row in state['rows']))
        self.assertFalse(self.api.start_plot()['ok'])
        for row, label in zip(state['rows'], ['25', '100']):
            state = self.api.set_columns(row['id'], row['x'], row['y'], row['x_unit'], row['y_unit'], label)
        self.assertTrue(all(row['ready'] for row in state['rows']))
        self.assertEqual(self.preview(state, 1)['series']['name'], '100')
        self.assertEqual(self.preview(state, 1)['series']['color'], '#844991')
