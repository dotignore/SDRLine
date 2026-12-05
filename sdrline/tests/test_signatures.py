import unittest
import numpy as np

from signatures import (normalize_range, normalize_signature, sort_ranges,
                        level_width_khz, range_for, matches, classify_peaks,
                        matches_range, template_map, xdb_bandwidth_khz,
                        occupied_bandwidth_khz, BUILTIN_TEMPLATES, default_range)


class _Peak:
    def __init__(self, index, frequency_mhz, power_db, noise_db=0.0):
        self.index, self.frequency_mhz, self.power_db, self.noise_db = \
            index, frequency_mhz, power_db, noise_db

    @property
    def snr_db(self):
        return self.power_db - self.noise_db


class SignatureTests(unittest.TestCase):
    def setUp(self):
        self.f = np.linspace(100.0, 100.5, 5000)
        self.floor = np.zeros_like(self.f)
        self.y = self.floor + 0.1
        self.y[(self.f > 100.244) & (self.f < 100.256)] = 8.0  # ~12 кГц выше 6 дБ
        self.center = int(np.argmin(np.abs(self.f - 100.25)))

    def test_normalize_rejects_bad_ranges(self):
        base = dict(name="z", from_mhz=88, to_mhz=108, min_peak_db=6, width_min_khz=5,
                    width_max_khz=25, min_level_db=3, max_level_db=None)
        self.assertIsNotNone(normalize_range(base))
        self.assertIsNone(normalize_range({**base, "width_min_khz": 30}))   # min>max
        self.assertIsNone(normalize_range({**base, "from_mhz": 108, "to_mhz": 88}))
        self.assertIsNone(normalize_range({**base, "min_peak_db": "x"}))

    def test_optional_max_level(self):
        sig = normalize_signature(dict(min_peak_db=6, width_min_khz=1, width_max_khz=10,
                                       min_level_db=3, max_level_db=None))
        self.assertIsNone(sig["max_level_db"])

    def test_sort_by_start_frequency(self):
        ranges = [{"from_mhz": 400}, {"from_mhz": 70}, {"from_mhz": 100}]
        self.assertEqual([r["from_mhz"] for r in sort_ranges(ranges)], [70, 100, 400])

    def test_width_measured_at_level(self):
        width = level_width_khz(self.center, self.f, self.y, self.floor, 6.0)
        self.assertAlmostEqual(width, 12.0, delta=1.0)

    def test_match_pass_and_fail(self):
        narrow = normalize_signature(dict(min_peak_db=6, width_min_khz=8, width_max_khz=18,
                                          min_level_db=6, max_level_db=None))
        wide_only = normalize_signature(dict(min_peak_db=6, width_min_khz=100, width_max_khz=200,
                                             min_level_db=6, max_level_db=None))
        peak = _Peak(self.center, 100.25, 8.0)
        self.assertTrue(matches(peak, self.f, self.y, self.floor, narrow))
        self.assertFalse(matches(peak, self.f, self.y, self.floor, wide_only))

    def test_max_level_upper_bound(self):
        capped = normalize_signature(dict(min_peak_db=3, width_min_khz=1, width_max_khz=50,
                                          min_level_db=3, max_level_db=5))
        self.assertFalse(matches(_Peak(self.center, 100.25, 8.0),
                                 self.f, self.y, self.floor, capped))

    def test_classify_outside_range_is_green(self):
        peak = _Peak(self.center, 100.25, 8.0)
        here = normalize_range(dict(name="z", from_mhz=100, to_mhz=100.5, min_peak_db=6,
                                    width_min_khz=100, width_max_khz=200, min_level_db=6,
                                    max_level_db=None))
        elsewhere = normalize_range(dict(name="x", from_mhz=200, to_mhz=300, min_peak_db=6,
                                         width_min_khz=100, width_max_khz=200, min_level_db=6,
                                         max_level_db=None))
        self.assertEqual(classify_peaks([peak], self.f, self.y, self.floor, [here]), [False])
        self.assertEqual(classify_peaks([peak], self.f, self.y, self.floor, [elsewhere]), [True])
        self.assertEqual(classify_peaks([peak], self.f, self.y, self.floor, []), [True])

    def test_builtin_templates_and_default_valid(self):
        for template in BUILTIN_TEMPLATES:
            self.assertIsNotNone(normalize_signature(template))
        self.assertIsNotNone(normalize_range(default_range()))

    def test_normalize_keeps_filters_and_color(self):
        rng = normalize_range(dict(name="z", from_mhz=88, to_mhz=108, color="#4cc9f0",
                                   filters=["FM-вещание", "", 5, "NFM 12,5 кГц"],
                                   min_peak_db=6, width_min_khz=5, width_max_khz=25,
                                   min_level_db=3, max_level_db=None))
        self.assertEqual(rng["color"], "#4cc9f0")
        self.assertEqual(rng["filters"], ["FM-вещание", "NFM 12,5 кГц"])

    def test_sm328_measurements(self):
        f = np.linspace(100.0, 100.5, 5001)          # шаг 0.1 кГц
        noise = np.full_like(f, -100.0)
        psd = noise.copy()
        psd[(f >= 100.20) & (f <= 100.40)] = -80.0    # плоский верх 200 кГц, 20 дБ над полкой
        idx = int(np.argmin(np.abs(f - 100.30)))
        self.assertAlmostEqual(xdb_bandwidth_khz(idx, f, psd, 10.0), 200.0, delta=2.0)
        self.assertAlmostEqual(occupied_bandwidth_khz(idx, f, psd, noise, 1.0), 198.0, delta=4.0)

    def test_matches_sm328_mask(self):
        f = np.linspace(100.0, 100.5, 5001)
        noise = np.full_like(f, -100.0)
        psd = noise.copy()
        psd[(f >= 100.20) & (f <= 100.40)] = -80.0
        idx = int(np.argmin(np.abs(f - 100.30)))
        peak = _Peak(idx, 100.30, -80.0, -100.0)       # SNR = 20 дБ
        base = dict(min_peak_db=10, width_min_khz=1, width_max_khz=100000,
                    min_level_db=3, max_level_db=None, xdb_level_db=10)
        ok = normalize_signature({**base, "xdb_min_khz": 150, "xdb_max_khz": 260})
        bad = normalize_signature({**base, "xdb_min_khz": 10, "xdb_max_khz": 50})
        self.assertTrue(matches(peak, f, psd, noise, ok))     # 200 кГц ∈ [150,260]
        self.assertFalse(matches(peak, f, psd, noise, bad))   # 200 кГц ∉ [10,50]

    def test_optional_criteria_and(self):
        peak = _Peak(self.center, 100.25, 8.0)   # SNR 8, ширина ~12 кГц
        # Пустая сигнатура — все критерии выключены — пропускает любой сигнал.
        empty = normalize_signature(dict(min_peak_db=None, width_min_khz=None, width_max_khz=None,
                                         min_level_db=None, max_level_db=None))
        self.assertTrue(matches(peak, self.f, self.y, self.floor, empty))
        # Включён только порог пика: 8 ≥ 6 проходит, 8 ≥ 20 — нет; ширина не проверяется.
        only_peak = normalize_signature(dict(min_peak_db=6, width_min_khz=None, width_max_khz=None,
                                             min_level_db=None, max_level_db=None))
        self.assertTrue(matches(peak, self.f, self.y, self.floor, only_peak))
        high_peak = normalize_signature(dict(min_peak_db=20, width_min_khz=None, width_max_khz=None,
                                             min_level_db=None, max_level_db=None))
        self.assertFalse(matches(peak, self.f, self.y, self.floor, high_peak))

    def test_classify_uses_range_criteria(self):
        peak = _Peak(self.center, 100.25, 8.0)   # SNR 8, ширина ~12 кГц
        passes = normalize_range(dict(name="ok", from_mhz=100, to_mhz=100.5, min_peak_db=6,
                                      width_min_khz=8, width_max_khz=18, min_level_db=6,
                                      max_level_db=None))
        fails = normalize_range(dict(name="no", from_mhz=100, to_mhz=100.5, min_peak_db=20,
                                     width_min_khz=8, width_max_khz=18, min_level_db=6,
                                     max_level_db=None))
        self.assertEqual(classify_peaks([peak], self.f, self.y, self.floor, [passes]), [True])
        self.assertEqual(classify_peaks([peak], self.f, self.y, self.floor, [fails]), [False])

    def test_range_filters_are_or(self):
        narrow = dict(name="n", min_peak_db=6, width_min_khz=8, width_max_khz=18,
                      min_level_db=6, max_level_db=None)
        wide = dict(name="w", min_peak_db=6, width_min_khz=100, width_max_khz=200,
                    min_level_db=6, max_level_db=None)
        library = template_map([narrow, wide])
        peak = _Peak(self.center, 100.25, 8.0)   # ~12 кГц → подходит под narrow
        self.assertTrue(matches_range(peak, self.f, self.y, self.floor, {"filters": ["n", "w"]},
                                      library))
        self.assertFalse(matches_range(peak, self.f, self.y, self.floor, {"filters": ["w"]},
                                       library))


if __name__ == "__main__":
    unittest.main()
