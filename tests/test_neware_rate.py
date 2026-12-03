"""Synthetic NDA fixtures only. No instrument or user data is redistributed."""
import base64
from pathlib import Path
from struct import pack_into
import tempfile
import unittest

import numpy as np

from studio_api import StudioAPI
from studio_engine.data_importer import NeedsInput, load_file
from studio_engine.neware_rate import CAPACITY, CYCLE, DENSITY, DEVICE_CYCLE, FIRST, LAST, MASS, SPECIFIC, STEP
from studio_engine.plot_inputs import prepare_curves, suggest
from studio_engine.rate_curves import shared_stages


def record(marker, index, counter, step, state, execution, ms, current, capacity, instrument_range):
    data = bytearray(86)
    pack_into('<HIIHBBQii', data, 0, marker, index, counter, step, state, execution, ms, 0, current)
    pack_into('<q', data, 46, capacity)
    pack_into('<i', data, 78, instrument_range)
    return data


def nda(protocol, mass_ug=2000, include_end=True):
    # Each tuple is (instrument loop counter, discharge program step, current range).
    # Two ranges share the same raw counts, but represent 1 and 10 mA.
    points = []
    for i, (loop, step, instrument_range) in enumerate(protocol):
        for k, (state, ms, current, capacity) in enumerate(((1, 0, 100000, 0), (1, 36000, 100000, 0),
                                                           (2, 0, -100000, 0), (2, 36000, -100000, 3600000))):
            points.append(record(0x55, 4*i+k+1, loop, step-1 if state == 1 else step,
                                 state, i*2+state, ms, current, capacity, instrument_range))
    ends = []
    if include_end:
        for end in points[3::4]:
            item = end.copy()
            pack_into('<H', item, 0, 0xffaa)
            ends.append(item)
    header = bytearray(1024)
    header[:6] = b'NEWARE'
    header[14] = 29
    pack_into('<II', header, 64, len(header), 86*(len(points)+len(ends)))
    pack_into('<I', header, 152, mass_ug)
    return bytes(header) + b''.join(ends+points)


class NewareRateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def load(self, payload, name='sample.NDA'):
        path = self.root / name
        path.write_bytes(payload)
        return load_file(path)[0]

    @staticmethod
    def curve(ds):
        return prepare_curves([(ds, suggest(ds,'rate'))], 'rate')[0]

    def test_real_discharge_pairs_ranges_and_measured_recovery(self):
        ds = self.load(nda([(0,2,-5), (0,5,-50), (1,5,-50), (1,8,-5)]))
        curve = self.curve(ds)
        np.testing.assert_equal(curve['x'], [1,2,3,4])
        np.testing.assert_allclose(curve['y'], [5,50,50,5])
        np.testing.assert_allclose(ds.frame[DENSITY], [.5,5,5,.5])
        self.assertEqual(curve['y_title'], 'Specific capacity (mAh/g)')
        np.testing.assert_allclose(shared_stages([curve]), [(1,1,.5),(2,3,5),(4,4,.5)])
        self.assertEqual(ds.frame[DEVICE_CYCLE].tolist(), [1,1,2,2])
        self.assertEqual(ds.frame[STEP].tolist(), [2,5,5,8])
        self.assertEqual(ds.frame[FIRST].tolist(), [3,7,11,15])
        self.assertEqual(ds.frame[LAST].tolist(), [4,8,12,16])

    def test_missing_mass_keeps_absolute_capacity_and_current(self):
        ds = self.load(nda([(0,2,-5)], mass_ug=0))
        curve = self.curve(ds)
        self.assertNotIn(MASS, ds.frame)
        self.assertNotIn(SPECIFIC, ds.frame)
        self.assertEqual(curve['y_title'], 'Capacity (mAh)')
        self.assertEqual(curve['analysis']['stage_unit'], 'mA')
        np.testing.assert_allclose(curve['y'], [.01])
        self.assertIn('未记录', ds.metadata['suggestion'])

    def test_unfinished_tail_keeps_only_preceding_pairs(self):
        ds = self.load(nda([(0,2,-5), (1,2,-5)], include_end=False))
        self.assertEqual(ds.frame[CYCLE].tolist(), [1])
        self.assertIn('末次放电', ds.metadata['suggestion'])
        with self.assertRaisesRegex(NeedsInput,'未找到'):
            self.load(nda([(0,2,-5)], include_end=False))

    def test_bad_sections_unknown_range_or_missing_measurement_fail(self):
        good = nda([(0,2,-5)])
        wrong_version, missing_index = bytearray(good), bytearray(good)
        wrong_version[14] = 130
        pack_into('<I', missing_index, len(good)-86+2, 6)
        for payload, message in [(good[:-1], '不完整'), (b'other', '标识'), (wrong_version, 'v130'),
                                 (nda([(0,2,-777)]),'量程'), (missing_index,'记录号')]:
            with self.subTest(message=message), self.assertRaisesRegex(NeedsInput,message):
                self.load(payload)

    def test_multistep_and_other_discharge_protocols_require_review(self):
        data = bytearray(nda([(0,2,-5), (1,5,-5)]))
        for i in [4,5]:
            data[1024+(2+i)*86+12] = 2
        with self.assertRaisesRegex(NeedsInput,'多段放电'):
            self.load(data)
        data = bytearray(nda([(0,2,-5)]))
        for i in [2,3]:
            data[1024+(1+i)*86+12] = 8
        with self.assertRaisesRegex(NeedsInput,'非恒流'):
            self.load(data)

    def test_desktop_upload_preview_export_and_unit_selection(self):
        api = StudioAPI(output_root=self.root / 'output')
        self.addCleanup(api.clear_data)
        payload = nda([(0,2,-5), (0,5,-50)])
        result = api.import_uploads([{'name':'test.nda','data':base64.b64encode(payload).decode()}])
        self.assertEqual(result['mode'], 'rate')
        self.assertIsNone(result['result'])
        row = result['rows'][0]
        self.assertTrue(row['ready'])
        self.assertEqual(row['points'], 2)
        self.assertIn(SPECIFIC, row['rate_axes']['y'])
        pv = api.preview_rows(row['id'])
        self.assertEqual(pv['columns'][0], CYCLE)
        self.assertNotIn('source_row', pv['columns'])
        np.testing.assert_allclose(pv['series']['y'], [5,50])
        self.assertFalse(api.set_columns(row['id'], CYCLE, SPECIFIC, '圈数', 'F/g')['ok'])
        self.assertFalse(api.set_columns(row['id'], LAST, SPECIFIC, '圈数', 'mAh/g')['ok'])
        self.assertTrue(api.set_columns(row['id'], CYCLE, CAPACITY, '圈数', 'mAh')['ok'])
        np.testing.assert_allclose(api.preview_rows(row['id'])['series']['y'], [.01,.1])
        exported = self.load(api.export_rows([row['id']])['csv'].encode('utf-8'), 'roundtrip.csv')
        self.assertEqual(exported.kind, 'rate')
        np.testing.assert_allclose(self.curve(exported)['y'], [5,50])

    def test_legacy_units_and_overlay_require_matching_dimensions_and_protocols(self):
        ds = self.load(nda([(0,2,-5), (0,5,-50)]))
        other = self.load(b'Cycle,Specific capacitance (mF/g)\n1,1250\n2,1000', 'legacy.csv')
        np.testing.assert_allclose(self.curve(other)['y'], [1.25,1])
        self.assertEqual(self.curve(other)['y_title'], 'Specific capacitance (F/g)')
        with self.assertRaisesRegex(NeedsInput,'同一倍率图'):
            prepare_curves([(ds,suggest(ds,'rate')), (other,suggest(other,'rate'))], 'rate')
        similar = self.load(nda([(0,2,-50), (0,5,-5)]), 'reverse.nda')
        self.assertEqual(shared_stages([self.curve(ds), self.curve(similar)]), [])
        raw = self.load(b'Cycle,Discharge capacity (Ah)\n1,0.001\n2,0.0008', 'capacity.csv')
        np.testing.assert_allclose(self.curve(raw)['y'], [1,.8])
        raw.frame.loc[1, 'Cycle'] = raw.frame.loc[0, 'Cycle']
        with self.assertRaisesRegex(NeedsInput,'递增'):
            self.curve(raw)
