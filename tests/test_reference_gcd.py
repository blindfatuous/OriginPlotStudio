import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio_engine.data_importer import Dataset, NeedsInput, infer
from studio_engine.plot_inputs import prepare_curves, suggest
from studio_engine.curve_styles import reference_colors
import numpy as np
import pandas as pd


def measurement(voltages, folder='0-对照组', name='GCD1', **columns):
    frame = pd.DataFrame({'source_row':np.arange(len(voltages)) + 3,
                          'Time (s)':np.arange(len(voltages)), 'Potential (V)':voltages, **columns})
    return infer(Dataset(Path(folder, name + '.csv'), frame, {'low_voltage_V':0, 'high_voltage_V':1}))


def trace(ds, kind):
    return prepare_curves([(ds, suggest(ds, kind))], kind)[0]


class GCDTests(unittest.TestCase):
    def test_partial_tail_and_ir_drop(self):
        ds = measurement([0, .5, 1, .8, .4, 0, .5, 1, .75, .3, 0, .4, 1, .8, .45])
        full = trace(ds, 'gcd')
        discharge = trace(ds, 'gcd_discharge')
        np.testing.assert_array_equal(full['y'], [0, .5, 1, .75, .3, 0])
        np.testing.assert_array_equal(discharge['y'], [.75, .3, 0])
        np.testing.assert_array_equal(discharge['x'], [0, 1, 2])

    def test_explicit_cycles_allow_time_reset_within_file(self):
        ds = measurement([0,.5,1,.7,0, .01,.5,1,.6,0, 0,.5,1,.7],
                         **{'Cycle':[1]*5+[2]*5+[3]*4, 'Time (s)':[0,1,2,3,4]*2+[0,1,2,3]})
        np.testing.assert_array_equal(trace(ds, 'gcd')['y'], [.01,.5,1,.6,0])
        np.testing.assert_array_equal(trace(ds, 'gcd_discharge')['y'], [.6,0])

    def test_explicit_discharge_can_be_upwards(self):
        ds = measurement([1,.5,0,.15,.7,1], **{'Step Type':['充电']*3+['放电']*3})
        np.testing.assert_array_equal(trace(ds,'gcd_discharge')['y'], [.15,.7,1])

    def test_discharge_only_input_and_incomplete_charge(self):
        ds = measurement([1, .68, .24, 0])
        np.testing.assert_array_equal(trace(ds,'gcd_discharge')['y'], [1,.68,.24,0])
        with self.assertRaises(NeedsInput):
            trace(ds,'gcd')
        with self.assertRaises(NeedsInput):
            trace(measurement([0,.4,1,.5]),'gcd_discharge')


class ReferenceColorsTests(unittest.TestCase):
    def test_order_subset_xrd_filename_and_sweep_number(self):
        curves = [{'dataset':measurement([0,1], folder, name)} for folder,name in
                  [('100','GCD1'), ('others','wp-50'), ('0-对照组','CV100'), ('others','extra')]]
        self.assertEqual(reference_colors(curves), [26298756,17975733,20985391,27091732])

    def test_multiple_rates_of_same_sample_get_separate_colors(self):
        curves = [{'dataset':measurement([0,1], '75', name)} for name in ['CV5','CV25','CV100']]
        self.assertEqual(reference_colors(curves), [20985391,27091732,17975733])
