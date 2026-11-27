import sys,unittest
from pathlib import Path
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio_engine.eis_inset import segment_hits_rect,choose_placement,zoom_limits,parse_limits,equal_scale_axes
from studio_engine.data_importer import NeedsInput

class InsetTests(unittest.TestCase):
    def test_sparse_segment_crossing_not_only_endpoints(self):
        self.assertTrue(segment_hits_rect([0,1],[0,1],[.4,.4,.6,.6]))
        self.assertFalse(segment_hits_rect([0,1],[0,1],[.6,.1,.9,.3]))
    def test_right_bottom_preferred_when_clear(self):
        curves=[{'x':np.array([0,.3,.6,1]),'y':np.array([0,.1,.6,1])}]
        p=choose_placement(curves,[0,1,0,1]);self.assertEqual(p['position'],'bottom_right');self.assertFalse(p['main_curve_overlap'])
    def test_occupied_preferred_corner_moves(self):
        curves=[{'x':np.array([0,1]),'y':np.array([.3,.3])}]
        self.assertEqual(choose_placement(curves,[0,1,0,1])['position'],'top_left')
    def test_crowded_plot_uses_outside_column(self):
        curves=[{'x':np.array([0,1]),'y':np.array([v,v])} for v in np.linspace(0,1,31)]
        self.assertTrue(choose_placement(curves,[0,1,0,1])['outside_main'])
    def test_legend_is_reserved(self):
        curves=[{'x':np.array([0,0]),'y':np.array([0,1])}]
        self.assertNotEqual(choose_placement(curves,[0,1,0,1],[.5,0,1,.6])['position'],'bottom_right')
    def test_manual_ranges_preserve_negative_branch(self):
        curves=[{'x':np.array([1.,2,10]),'y':np.array([-2.,3,100])}]
        before=curves[0]['y'].copy();z=zoom_limits(curves,{'eis_inset_x':[0,3],'eis_inset_y':[-3,5]})
        self.assertEqual(z['points_inside'],[2]);np.testing.assert_array_equal(curves[0]['y'],before)
    def test_empty_zoom_rejected(self):
        with self.assertRaises(NeedsInput):zoom_limits([{'x':np.array([1.,2]),'y':np.array([1.,2])}],{'eis_inset_x':[10,20]})
    def test_shared_frequency_window_excludes_low_f_at_identical_impedance(self):
        a = np.array([1e6, 1e5, 1e4, 1e3, 100, 1., .01])
        b = np.array([1., 100, 1e5, .01, 1e3, 1e4])
        curves = [dict(x=np.ones_like(f), y=np.zeros_like(f), frequency_hz=f) for f in (a,b)]
        z = zoom_limits(curves, {}, aspect=1.45)
        self.assertEqual(z['frequency_band_hz'], [100, 1e5])
        self.assertEqual(z['source_indices'], [[1,2,3,4],[1,2,4,5]])
        self.assertEqual(z['points_inside'], [4,4])
        self.assertAlmostEqual(np.ptp(z['x']) / np.ptp(z['y']), 1.45)

    def test_local_zoom_is_not_labelled_high_frequency_when_no_band_is_known(self):
        p = dict(x=np.array([2.,3.]), y=np.array([-.2,.5]))
        for curves in ([p], [dict(p, frequency_hz=np.array([.01,1.])),dict(p, frequency_hz=np.array([10.,100.]))]):
            zoom = zoom_limits(curves,{})
            self.assertIsNone(zoom['frequency_band_hz'])
            self.assertIsNone(zoom['source_indices'])
            self.assertIn('local', zoom['selection'])

    def test_measured_negative_and_positive_quadrants_at_physical_scale(self):
        x, y = np.array([-.5,.8,13.]), np.array([-.7,0.,89.])
        for aspect in (.76, 1, 1.54):
            axes = equal_scale_axes(x,y,aspect,full=True)
            self.assertAlmostEqual(np.ptp(axes['x'][:2])/np.ptp(axes['y'][:2]),aspect)
            for axis,values in [('x', x),('y', y)]:
                self.assertLessEqual(axes[axis][0], values.min())
                self.assertGreaterEqual(axes[axis][1], values.max())
    def test_range_validation(self):
        self.assertEqual(parse_limits('0，10'),[0,10])
        for bad in ['10,0','0,nan','0,1,2']:
            with self.assertRaises(NeedsInput):parse_limits(bad)

if __name__=='__main__':unittest.main()
