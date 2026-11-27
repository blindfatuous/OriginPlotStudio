import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio_engine.data_importer import Dataset, NeedsInput, infer
from studio_engine.plot_inputs import prepare_curves, suggest
import numpy as np
import pandas as pd


def measurement(voltage, **extras):
    n = len(voltage)
    frame = pd.DataFrame({'source_row':np.arange(n)+5, 'Potential (V)':voltage,
                          'Current (mA)':np.arange(n), **extras})
    return infer(Dataset(Path('CV.csv'), frame, {'low_voltage_V':0., 'high_voltage_V':1.}))


def curves(ds):
    return prepare_curves([(ds, suggest(ds, 'cv'))], 'cv')


class FinalCVTest(unittest.TestCase):
    def test_last_loop_before_an_unfinished_scan(self):
        ds = measurement([0,.5,1,.5,0, .5,1,.5,0, .5,1,.5])
        plot, = curves(ds)
        np.testing.assert_array_equal(plot['x'], [0,.5,1,.5,0])
        np.testing.assert_allclose(plot['y'], np.arange(4,9)*.001)

    def test_starts_negative_and_preserves_plateaus(self):
        ds = measurement([1,1,.5,0,0,.5,1,1,.5])
        plot, = curves(ds)
        np.testing.assert_array_equal(plot['x'], ds.frame['Potential (V)'].iloc[:8])

    def test_start_inside_window(self):
        ds = measurement([.5,.75,1,.5,0,.25,.5,.75,1,.5,0,.25,.5,.75,1,.5])
        plot, = curves(ds)
        self.assertEqual((plot['analysis']['start_source_row'],plot['analysis']['end_source_row']), (11,17))

    def test_cycle_column_prevents_stitching_half_cycles(self):
        ds = measurement([0,.5,1,.5,0,0,.5,1,1,.5,0], Cycle=[4]*5+[5]*3+[6]*3)
        plot, = curves(ds)
        self.assertEqual(plot['analysis']['end_source_row'],9)

    def test_series_and_units_checked_before_slicing(self):
        ds = measurement([0,.5,1,.5,0]*4, Sample=['A']*10+['B']*10)
        ds.frame['Potential (mV)'] = 1000*ds.frame.pop('Potential (V)')
        a,b = curves(infer(ds))
        np.testing.assert_array_equal(a['x'], [0,.5,1,.5,0])
        np.testing.assert_allclose(b['y'],np.arange(15,20)*.001)

    def test_chi_allows_one_step_endpoint_but_not_two(self):
        loop = np.r_[np.arange(0,1,.001), np.arange(1,0,-.001)].round(3)
        ds = measurement(loop)
        ds.metadata['header_text'] = 'Init E (V) = 0\nInit P/N = P\nSample Interval (V) = .001'
        self.assertEqual(len(curves(ds)[0]['x']),2000)
        ds.frame = ds.frame.iloc[:-1]
        with self.assertRaisesRegex(NeedsInput, '完整 CV'):
            curves(ds)

    def test_single_sweep_or_reused_cycle_number(self):
        with self.assertRaisesRegex(NeedsInput, '完整 CV'):
            curves(measurement([0,.5,1]))
        with self.assertRaisesRegex(NeedsInput, '不连续'):
            curves(measurement([0,.5,1,.5,0],Cycle=[1,1,2,2,1]))
