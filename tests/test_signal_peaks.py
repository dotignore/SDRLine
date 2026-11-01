import unittest

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from peak_labels import PeakLabels
from signal_peaks import SignalPeak, detect_peaks, in_band_power


class SignalPeakTests(unittest.TestCase):
    def test_width_uses_first_band_containing_eighty_to_one_hundred_percent(self):
        cases = [(80, 95, 100, 6.25), (100, 100, 100, 6.25),
                 (79.99, 80, 100, 12.5), (70, 79.99, 80, 25),
                 (20, 40, 79.99, None), (None, None, None, None)]
        for narrow, medium, wide, expected in cases:
            with self.subTest(percentages=(narrow, medium, wide)):
                peak = SignalPeak(0, 400, -60, -90, 1, 1, in_band_percent=medium,
                                  in_band_6_25_percent=narrow, in_band_25_percent=wide)
                self.assertEqual(peak.signal_width_khz, expected)

    def setUp(self):
        self.frequency = np.arange(0, 0.03001, 0.00025)
        self.noise = np.zeros(len(self.frequency))
        self.spectrum = np.full(len(self.frequency), -1.0)
        self.spectrum[40] = 8.0  # Пик на 10 кГц (0.010 МГц)
        self.spectrum[80] = 9.0  # Пик на 20 кГц (0.020 МГц)

    def test_both_sides_below_noise_are_rejected(self):
        self.assertEqual(detect_peaks(self.frequency, self.spectrum, self.noise), [])

    def test_one_side_above_noise_is_enough(self):
        self.spectrum[15] = 0.5  # 10 - 6.25 кГц
        peaks = detect_peaks(self.frequency, self.spectrum, self.noise)
        np.testing.assert_allclose([p.frequency_mhz for p in peaks], [0.010])
        self.assertAlmostEqual(peaks[0].snr_db, 8.0)
        self.assertAlmostEqual(peaks[0].left_excess_db, 0.5)
        self.assertAlmostEqual(peaks[0].right_excess_db, -1.0)
        self.assertTrue(0 <= peaks[0].in_band_percent <= 100)

    def test_sides_outside_file_are_not_extrapolated(self):
        spectrum = np.ones(len(self.frequency))
        spectrum[4] = 5.0  # Слева не хватает 6.25 кГц
        self.assertEqual(detect_peaks(self.frequency, spectrum, self.noise), [])

    def test_peak_below_noise_is_not_a_signal(self):
        peaks = detect_peaks(self.frequency, self.spectrum, np.full(len(self.frequency), 10.0))
        self.assertEqual(peaks, [])

    def test_snr_threshold_is_strictly_above_three_db(self):
        self.spectrum[15] = 0.5
        self.spectrum[40] = 3.0
        self.assertEqual(detect_peaks(self.frequency, self.spectrum, self.noise,
                                      minimum_above_noise_db=3.0), [])
        self.spectrum[40] = 3.01
        peaks = detect_peaks(self.frequency, self.spectrum, self.noise,
                             minimum_above_noise_db=3.0)
        self.assertEqual(len(peaks), 1)
        self.assertAlmostEqual(peaks[0].snr_db, 3.01)


class InBandPowerTests(unittest.TestCase):
    def triangle(self, half_width):
        f = np.linspace(-0.05, 0.05, 401)
        excess = 4 * np.maximum(1 - np.abs(f) / half_width, 0)
        return f, 10 * np.log10(1 + excess), np.zeros(len(f))

    def test_known_triangle_power_fraction(self):
        f, psd, floor = self.triangle(0.02)
        percent, left, right = in_band_power(f, psd, floor, 200, 0.00625)
        self.assertAlmostEqual(percent, 52.734375, places=5)
        self.assertAlmostEqual(left, -0.02)
        self.assertAlmostEqual(right, 0.02)

    def test_three_full_bandwidths_in_detected_peak(self):
        f, psd, floor = self.triangle(0.02)
        peaks = detect_peaks(f, psd, floor, minimum_above_noise_db=3)
        self.assertEqual(len(peaks), 1)
        self.assertAlmostEqual(peaks[0].in_band_6_25_percent, 28.80859375, places=5)
        self.assertAlmostEqual(peaks[0].in_band_percent, 52.734375, places=5)
        self.assertAlmostEqual(peaks[0].in_band_25_percent, 85.9375, places=5)

    def test_custom_bandwidth_list_changes_measurements_and_classification(self):
        f, psd, floor = self.triangle(0.02)
        peak = detect_peaks(f, psd, floor, bandwidths_khz=[40, 5, 20, 10])[0]
        self.assertEqual(list(peak.band_percentages), [5, 10, 20, 40])
        np.testing.assert_allclose(list(peak.band_percentages.values()),
                                   [23.4375, 43.75, 75, 100], atol=1e-6)
        self.assertEqual(peak.signal_width_khz, 40)

    def test_each_band_has_its_own_lower_and_upper_percent_limit(self):
        f, psd, floor = self.triangle(0.02)
        rules = [{"width_khz": 5, "min_percent": 20, "max_percent": 25},
                 {"width_khz": 10, "min_percent": 40, "max_percent": 50}]
        self.assertEqual(detect_peaks(f, psd, floor, bandwidth_rules=rules)[0].signal_width_khz, 5)
        rules[0]["max_percent"] = 23  # 23.4375% не проходит верхнюю границу.
        self.assertEqual(detect_peaks(f, psd, floor, bandwidth_rules=rules)[0].signal_width_khz, 10)
        rules[1]["min_percent"] = 45  # 43.75% не проходит нижнюю границу.
        self.assertIsNone(detect_peaks(f, psd, floor, bandwidth_rules=rules)[0].signal_width_khz)

    def test_narrow_signal_is_fully_inside(self):
        f, psd, floor = self.triangle(0.005)
        percent, _, _ = in_band_power(f, psd, floor, 200, 0.00625)
        self.assertAlmostEqual(percent, 100.0)

    def test_fraction_does_not_depend_on_gain_or_other_signal(self):
        f, psd, floor = self.triangle(0.02)
        expected = in_band_power(f, psd, floor, 200, 0.00631)[0]
        actual = in_band_power(f, psd + 40, floor + 40, 200, 0.00631)[0]
        self.assertAlmostEqual(actual, expected)
        psd[350] = 60  # Другой сигнал, отделенный участком на уровне медианы.
        self.assertAlmostEqual(in_band_power(f, psd, floor, 200, 0.00631)[0], expected)


class PeakLabelTests(unittest.TestCase):
    def test_font_and_label_bounds_after_zoom_and_resize(self):
        figure, axes = plt.subplots(figsize=(8, 4))
        self.addCleanup(plt.close, figure)
        axes.set(xlim=(400, 461.4), ylim=(-100, -50))
        peaks = [SignalPeak(i, f, power, -95, 1, 1, in_band_percent=72.5) for i, (f, power) in enumerate(
            [(400.001, -99.9), (421.1, -50.1), (421.2, -51), (461.399, -90)])]
        labels = PeakLabels(axes, peaks, font_size=8)
        axes.add_artist(labels)
        for width, limits in [(8, (400, 461.4)), (8, (421.09, 421.11)),
                               (6, (420, 422)), (6, (461.39, 461.4))]:
            figure.set_size_inches(width, 4)
            axes.set_xlim(*limits)
            figure.canvas.draw()
            renderer = figure.canvas.get_renderer()
            visible = [p for p in peaks if limits[0] <= p.frequency_mhz <= limits[1]]
            self.assertEqual(len(labels.labels), len(visible))
            for label in labels.labels:
                self.assertEqual(label.get_fontsize(), 8)
                self.assertEqual(label.get_rotation(), 90)
                self.assertIn("SNR", label.get_text())
                self.assertIn("72.5%", label.get_text())
                box = label.get_bbox_patch().get_window_extent(renderer)
                self.assertGreaterEqual(box.x0, axes.bbox.x0)
                self.assertLessEqual(box.x1, axes.bbox.x1)
                self.assertGreaterEqual(box.y0, axes.bbox.y0)
                self.assertLessEqual(box.y1, axes.bbox.y1)


if __name__ == "__main__":
    unittest.main()
