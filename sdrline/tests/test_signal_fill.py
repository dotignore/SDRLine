import unittest

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from signal_fill import create_signal_fills
from signal_peaks import SignalPeak


class SignalFillTests(unittest.TestCase):
    def test_fill_is_inside_band_above_noise_and_below_spectrum(self):
        figure, axes = plt.subplots()
        self.addCleanup(plt.close, figure)
        frequency = np.array([-.002, -.001, 0, .001, .002])
        spectrum = np.array([-2., 3., 8., 4., -1.])
        noise = np.zeros(5)
        peak = SignalPeak(2, 0, 8, 0, 3, 4)
        fills = create_signal_fills(axes, frequency, spectrum, noise, [peak], half_width_khz=1.5)
        self.assertEqual(len(fills), 1)
        for path in fills[0].get_paths():
            x, y = path.vertices.T
            self.assertTrue(np.all(x >= -.0015 - 1e-12))
            self.assertTrue(np.all(x <= .0015 + 1e-12))
            self.assertTrue(np.all(y >= -1e-12))
            self.assertTrue(np.all(y <= np.interp(x, frequency, spectrum) + 1e-12))
            self.assertTrue(np.all(y <= peak.power_db))

    def test_fill_visibility_can_be_disabled(self):
        figure, axes = plt.subplots()
        self.addCleanup(plt.close, figure)
        peak = SignalPeak(1, 0, 5, 0, 1, 1, in_band_percent=90)
        fills = create_signal_fills(axes, [-.01, 0, .01], [0, 5, 0], [0, 0, 0],
                                    [peak], visible=False)
        self.assertFalse(fills[0].get_visible())
        fills[0].set_visible(True)
        self.assertTrue(fills[0].get_visible())

    def test_classified_full_width_controls_fill(self):
        figure, axes = plt.subplots()
        self.addCleanup(plt.close, figure)
        for narrow, medium, wide, expected in [(90, 95, 100, 6.25),
                                                (70, 90, 100, 12.5), (40, 70, 90, 25)]:
            peak = SignalPeak(1, 0, 5, 0, 1, 1, in_band_percent=medium,
                              in_band_6_25_percent=narrow, in_band_25_percent=wide)
            fills = create_signal_fills(axes, [-.05, 0, .05], [1, 5, 1], [0, 0, 0], [peak])
            vertices = np.concatenate([p.vertices for p in fills[0].get_paths()])
            self.assertAlmostEqual(np.ptp(vertices[:, 0]) * 1000, expected)

    def test_unclassified_signal_has_no_fill(self):
        figure, axes = plt.subplots()
        self.addCleanup(plt.close, figure)
        peak = SignalPeak(1, 0, 5, 0, 1, 1, in_band_percent=50,
                          in_band_6_25_percent=30, in_band_25_percent=70)
        self.assertEqual(create_signal_fills(axes, [-.05, 0, .05], [1, 5, 1], [0, 0, 0], [peak]), [])
